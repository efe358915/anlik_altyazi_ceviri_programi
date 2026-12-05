"""
Aşama 2: RAM'den okuma + değişim algılama + gecikme ölçümü.

C# aracı artık PNG yerine bolge.json (x, y, w, h) yazar.
Ekran görüntüsünü bu süreç kendisi alır (dosya yok, süreçler arası piksel aktarımı yok).

Gerekli paketler:
    pip install mss numpy rapidocr_onnxruntime pytesseract
(opencv, rapidocr_onnxruntime ile zaten gelir)
"""
import json
import shutil
import time
from pathlib import Path
from typing import Callable, Optional

import cv2
import mss
import numpy as np
import pytesseract
from rapidocr_onnxruntime import RapidOCR

from metin import kararli_ocr_metni, metni_incele

# ---------------- Ayarlar ----------------
BOLGE_DOSYASI = (
    Path(__file__).resolve().parent
    / "SubtitleOverlay" / "bin" / "Debug" / "net11.0-windows" / "bolge.json"
)
POLL_ARALIGI = 0.05        # sn. 0.05 = saniyede 20 kontrol
YAZI_ESIGI = 200           # Bu parlaklıktan açık pikseller "harf adayı" sayılır (beyaz yazı için)
GEVSEK_ESIGI = 150         # Harfin yanındaki noktalama/ince kenarlar için daha düşük eşik
KOYU_ESIGI = 110           # Harfin çevresindeki "koyu" sayılacak parlaklık sınırı
KOYU_ORAN = 0.6            # Harf çevresinin en az bu kadarı koyu olmalı (kutu/kontur/gölge)
MIN_BILESEN = 2            # En az bu kadar harf benzeri parça yoksa bölge "altyazı yok" sayılır
MAX_BILESEN = 150          # Bundan fazla parlak parça = gürültülü sahne, altyazı değil
MIN_HARF_YUK = 6           # Harf adayının en az piksel yüksekliği
DEGISIM_ESIGI = 25         # Maskede bu kadar piksel değişirse "değişti" say
MIN_YAZI_PIKSELI = 25      # Bundan az yazı pikseli varsa bölge boş sayılır
EN_FAZLA_BEKLEME = 0.25    # sn. Yazı oturmasa bile en fazla bu kadar bekle
TEK_SATIR = False          # Altyazılar hep tek satırsa True yap (daha hızlı)
OCR_HIZLI_GUVEN_ESIGI = 75.0
OCR_MAKS_DOGRULAMA = 2
ACIK_ZEMIN_PARLAKLIK_ESIGI = 160
ADAPTIF_ESIK_BLOK = 31
MASKE_DEGISIM_ORANI = 0.15


def tesseract_bul():
    bulunan_yol = shutil.which("tesseract")
    if bulunan_yol:
        return bulunan_yol

    varsayilan_yollar = (
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
    )
    for yol in varsayilan_yollar:
        if yol.exists():
            return str(yol)
    return None


def bolge_oku(yol: Optional[Path] = None):
    with open(yol or BOLGE_DOSYASI, encoding="utf-8") as f:
        b = json.load(f)
    return {"left": b["x"], "top": b["y"], "width": b["w"], "height": b["h"]}


_K7 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
_KYAKIN = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 9))


def _bilesen_maskesi(gri, adaylar, koyu_cevre, min_bilesen):
    bos = np.zeros_like(gri)
    if cv2.countNonZero(adaylar) < MIN_YAZI_PIKSELI:
        return bos

    n, etiket, stat, _ = cv2.connectedComponentsWithStats(adaylar, connectivity=8)
    if n > MAX_BILESEN:
        return bos

    yuk, gen = gri.shape
    w = stat[:, cv2.CC_STAT_WIDTH]
    h = stat[:, cv2.CC_STAT_HEIGHT]
    alan = stat[:, cv2.CC_STAT_AREA]
    uygun = (h >= MIN_HARF_YUK) & (w <= 0.5 * gen) & (alan >= 6) & (alan <= 0.05 * yuk * gen)
    uygun[0] = False

    temiz = bos.copy()
    gecen = 0
    for i in np.flatnonzero(uygun):
        x, y, bw, bh = stat[i, 0], stat[i, 1], stat[i, 2], stat[i, 3]
        y0, y1 = max(0, y - 4), min(yuk, y + bh + 4)
        x0, x1 = max(0, x - 4), min(gen, x + bw + 4)
        kendi = (etiket[y0:y1, x0:x1] == i).astype(np.uint8)
        halka = (cv2.dilate(kendi, _K7) > 0) & (adaylar[y0:y1, x0:x1] == 0)
        if not halka.any():
            continue

        halka_gri = gri[y0:y1, x0:x1][halka]
        if koyu_cevre:
            uygun_cevre = (halka_gri < KOYU_ESIGI).mean() >= KOYU_ORAN
        else:
            uygun_cevre = (halka_gri > GEVSEK_ESIGI).mean() >= KOYU_ORAN
        if not uygun_cevre:
            continue

        temiz[y0:y1, x0:x1][kendi > 0] = 255
        gecen += 1

    if gecen < min_bilesen:
        return bos
    if not koyu_cevre:
        return temiz

    yakin = cv2.dilate(temiz, _KYAKIN)
    _, gevsek = cv2.threshold(gri, GEVSEK_ESIGI, 255, cv2.THRESH_BINARY)
    return cv2.bitwise_and(gevsek, yakin)


def yazi_maskesi(bgra):
    """Altyazı benzeri parçaları seçer; parlak zeminde koyu harf kenarlarına döner.

    Koyu sahnede parlak ve koyu çevreli harfleri seçer. Açık sahnede yerel eşikleme
    koyu harfleri/konturları bulur; tek OCR akışını ve mevcut gürültü filtrelerini korur.
    """
    gri = cv2.cvtColor(bgra, cv2.COLOR_BGRA2GRAY)

    if cv2.mean(gri)[0] >= ACIK_ZEMIN_PARLAKLIK_ESIGI:
        blok = min(ADAPTIF_ESIK_BLOK, min(gri.shape))
        if blok % 2 == 0:
            blok -= 1
        if blok >= 3:
            koyu_adaylar = cv2.adaptiveThreshold(
                gri,
                255,
                cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                cv2.THRESH_BINARY_INV,
                blok,
                7,
            )
            koyu_maske = _bilesen_maskesi(gri, koyu_adaylar, False, 1)
            if cv2.countNonZero(koyu_maske) >= MIN_YAZI_PIKSELI:
                return koyu_maske

    _, parlak = cv2.threshold(gri, YAZI_ESIGI, 255, cv2.THRESH_BINARY)
    return _bilesen_maskesi(gri, parlak, True, MIN_BILESEN)


def altyazi_maskesi_degisti(a, b):
    """Ortak altyazı piksellerini karşılaştırıp yeni arka plan gürültüsünü yok sayar."""
    if a.shape != b.shape:
        return True
    piksel_a = cv2.countNonZero(a)
    piksel_b = cv2.countNonZero(b)
    ortak_esik = min(piksel_a, piksel_b)
    if ortak_esik < MIN_YAZI_PIKSELI:
        return max(piksel_a, piksel_b) >= MIN_YAZI_PIKSELI

    ortak = cv2.countNonZero(cv2.bitwise_and(a, b))
    return ortak < ortak_esik * (1.0 - MASKE_DEGISIM_ORANI)


def altyazi_kararli_maskesi(maske, onceki):
    """Ardışık karelerde ortak kalan altyazı piksellerini OCR için kullanır."""
    if cv2.countNonZero(onceki) < MIN_YAZI_PIKSELI:
        return maske
    if altyazi_maskesi_degisti(maske, onceki):
        return maske
    ortak = cv2.bitwise_and(maske, onceki)
    if cv2.countNonZero(ortak) < MIN_YAZI_PIKSELI:
        return maske
    return ortak


def ocr_icin_hazirla(maske):
    ters = cv2.bitwise_not(maske)  # beyaz zemin, siyah yazı (OCR motorları sever)
    buyuk = cv2.resize(ters, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    return cv2.copyMakeBorder(buyuk, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=255)


def ocr_yap(hazir, tesseract_var, rapid):
    """(metin, tesseract_ms, rapid_ms, güven) döndürür."""
    metin, t_ms, r_ms, guven = "", 0.0, 0.0, None

    if tesseract_var:
        t0 = time.perf_counter()
        veri = pytesseract.image_to_data(
            hazir,
            lang="eng",
            config=f"--psm {'7' if TEK_SATIR else '6'}",
            output_type=pytesseract.Output.DICT,
        )
        t_ms = (time.perf_counter() - t0) * 1000
        kelimeler = [s.strip() for s in veri["text"] if s and s.strip()]
        metin = " ".join(kelimeler)
        puanlar = []
        for puan in veri["conf"]:
            try:
                deger = float(puan)
            except (TypeError, ValueError):
                continue
            if deger >= 0:
                puanlar.append(deger)
        if puanlar:
            guven = sum(puanlar) / len(puanlar)

    if not metin:
        t0 = time.perf_counter()
        sonuc, _ = rapid(cv2.cvtColor(hazir, cv2.COLOR_GRAY2BGR))
        r_ms = (time.perf_counter() - t0) * 1000
        if sonuc:
            metin = " ".join(s[1].strip() for s in sonuc if len(s) > 1 and s[1].strip()).strip()
            puanlar = []
            for satir in sonuc:
                if len(satir) > 2:
                    try:
                        puanlar.append(float(satir[2]) * 100)
                    except (TypeError, ValueError):
                        continue
            if puanlar:
                guven = sum(puanlar) / len(puanlar)

    return metin, t_ms, r_ms, guven


def kararli_ocr_oku(maske, bolge, sct, tesseract_var, rapid, min_guven):
    """Yüksek güvenli sonucu hemen kabul eder; belirsizse ikinci okumayla doğrular."""
    okumalar = []
    t_tes_toplam = 0.0
    t_rap_toplam = 0.0
    son_maske = maske

    for deneme in range(OCR_MAKS_DOGRULAMA):
        if deneme:
            time.sleep(POLL_ARALIGI)
            kare = np.asarray(sct.grab(bolge))
            son_maske = yazi_maskesi(kare)
            if altyazi_maskesi_degisti(maske, son_maske):
                print("[OCR] Doğrulama sırasında görüntü değişti; bu okuma iptal edildi.")
                return None, 0.0, 0.0, None, son_maske, True

        metin, t_tes, t_rap, guven = ocr_yap(
            ocr_icin_hazirla(son_maske), tesseract_var, rapid
        )
        t_tes_toplam += t_tes
        t_rap_toplam += t_rap
        okumalar.append((metin, guven))

        inceleme = metni_incele(metin, guven, min_guven)
        if inceleme.kabul and guven is not None and guven >= OCR_HIZLI_GUVEN_ESIGI:
            print(f"[OCR] Tek yüksek güvenli okuma kabul edildi | güven: {guven:.0f}")
            return metin, t_tes_toplam, t_rap_toplam, guven, son_maske, False

        onayli, onay_guveni = kararli_ocr_metni(okumalar, min_guven)
        if onayli:
            if onay_guveni is None:
                print(f"[OCR] {len(okumalar)} tutarlı okuma onaylandı.")
            else:
                print(f"[OCR] {len(okumalar)} tutarlı okuma onaylandı | güven: {onay_guveni:.0f}")
            return onayli, t_tes_toplam, t_rap_toplam, onay_guveni, son_maske, False

        if not metin:
            print("[OCR] Okunabilir metin bulunamadı; çeviri kuyruğuna gönderilmedi.")
            return None, t_tes_toplam, t_rap_toplam, None, son_maske, False
        if not inceleme.kabul:
            print(f"[OCR] Gürültülü okuma atlandı: {'; '.join(inceleme.nedenler)}")

    print("[OCR] İki denemede tutarlı ve geçerli okuma alınamadı; çeviri kuyruğuna gönderilmedi.")
    return None, t_tes_toplam, t_rap_toplam, None, son_maske, False


def main(
    on_metin: Optional[Callable[[str, float, float, int, float], None]] = None,
    on_bos: Optional[Callable[[], None]] = None,
    bolge_dosyasi: Optional[Path] = None,
    calisiyor: Optional[Callable[[], bool]] = None,
    min_ocr_guven: float = 55.0,
):
    bolge_dosyasi = bolge_dosyasi or BOLGE_DOSYASI
    try:
        bolge = bolge_oku(bolge_dosyasi)
    except FileNotFoundError:
        print(f"[HATA] '{bolge_dosyasi}' bulunamadı! Önce C# aracıyla ekran bölgesini seçin.")
        return

    tesseract_yolu = tesseract_bul()
    if tesseract_yolu:
        pytesseract.pytesseract.tesseract_cmd = tesseract_yolu
    tesseract_var = bool(tesseract_yolu)

    # Modeller BİR KEZ yüklenir (döngü içinde değil)
    rapid = RapidOCR(use_text_det=not TEK_SATIR)

    # Isınma turu: ilk gerçek OCR çağrısı yavaş olmasın
    ocr_yap(np.full((40, 200), 255, dtype=np.uint8), tesseract_var, rapid)

    print(f"[BİLGİ] Bölge: {bolge} | Tesseract: {'var' if tesseract_var else 'yok'} | Çıkış: Ctrl+C")

    sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
    onceki = None      # bir önceki karenin maskesi
    okunan = None      # en son OCR'a giden maske
    ilk_degisim = None # değişimi ilk fark ettiğimiz an
    son_metin = None

    try:
        while calisiyor is None or calisiyor():
            t0 = time.perf_counter()

            ham = np.asarray(sct.grab(bolge))  # RAM'den, dosya yok (BGRA)
            t1 = time.perf_counter()

            maske = yazi_maskesi(ham)
            if okunan is None:  # ilk kare: boş ekranla kıyasla
                okunan = np.zeros_like(maske)
                onceki = np.zeros_like(maske)
            kararli_maske = altyazi_kararli_maskesi(maske, onceki)
            fark_okunan = cv2.countNonZero(cv2.bitwise_xor(kararli_maske, okunan))
            fark_onceki = altyazi_maskesi_degisti(maske, onceki)
            onceki = maske
            t2 = time.perf_counter()

            if fark_okunan > DEGISIM_ESIGI:
                if ilk_degisim is None:
                    ilk_degisim = t0

                oturdu = not fark_onceki
                zaman_asimi = (t0 - ilk_degisim) > EN_FAZLA_BEKLEME

                if oturdu or zaman_asimi:
                    bolge_bos = cv2.countNonZero(maske) < MIN_YAZI_PIKSELI
                    if bolge_bos:
                        metin, t_tes, t_rap = "", 0.0, 0.0  # bölge boş, OCR çalıştırma
                        goruntu_degisti = False
                    else:
                        metin, t_tes, t_rap, _, _, goruntu_degisti = kararli_ocr_oku(
                            kararli_maske, bolge, sct, tesseract_var, rapid, min_ocr_guven
                        )
                    t3 = time.perf_counter()
                    t_algi = ilk_degisim if ilk_degisim is not None else t0
                    toplam_ms = (t3 - t_algi) * 1000
                    if not goruntu_degisti:
                        okunan = kararli_maske

                    if metin and metin != son_metin:
                        son_metin = metin
                        print("-" * 40)
                        print(f"Okunan Metin : {metin}")
                        print("-" * 40)
                        print(f"Yakalama      : {(t1 - t0) * 1000:.1f} ms")
                        print(f"Maske + fark  : {(t2 - t1) * 1000:.1f} ms")
                        if tesseract_var:
                            print(f"Tesseract     : {t_tes:.1f} ms")
                        if t_rap > 0:
                            print(f"RapidOCR      : {t_rap:.1f} ms")
                        print(f"Değişimi görmekten metne: {toplam_ms:.1f} ms")

                    if metin and on_metin:
                        kaynak_suresi = t_tes + t_rap
                        on_metin(metin, kaynak_suresi, toplam_ms, 1, t_algi)
                    elif bolge_bos and not goruntu_degisti and on_bos:
                        on_bos()

                    ilk_degisim = None

            kalan = POLL_ARALIGI - (time.perf_counter() - t0)
            if kalan > 0:
                time.sleep(kalan)

    except KeyboardInterrupt:
        print("\n[BİLGİ] Durduruldu.")
    finally:
        sct.close()


if __name__ == "__main__":
    main()

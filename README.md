# anlık altyazı çeviri programı
oyunlardaki ingilizce altyazıları ekrandan anlık okuyup bilgisayarı yormadan türkçeye çeviren,C# ve python ile geliştirilmiş masaüstü uygulaması

## Çalıştırma

VS Code'da `calistir.py` dosyasını açıp **Run Python File (▶)** düğmesine basın. C# overlay otomatik derlenir ve uygulamayla birlikte başlatılır. İsterseniz PowerShell'den proje kökünde şu komutla da çalıştırabilirsiniz:

```powershell
python .\calistir.py
```

C# penceresinde her başlatmada önce oyun altyazısının, sonra Türkçe çevirinin gösterileceği bölgeyi yeniden seçin. Başlatıcı eski overlay örneklerini kapatıp güncel sürümü derler. Uygulama OCR, çeviri motoru ve overlay'i birlikte başlatır; çıkmak için konsolda `Ctrl+C` kullanın. Ollama/TranslateGemma kullanılabilir değilse kurulu CT2 modeliyle çalışır.

OCR, önce görüntünün kareler arasında sabitlenmesini bekler. Güveni en az 75 olan temiz okumayı tek Tesseract çağrısıyla kabul eder; daha düşük güvenli okumalar için iki tutarlı OCR sonucu ister. Açık sahnelerde koyu harf/kontur için yerel eşikleme kullanır. Çok kısa veya bozuk harf dizilimli okumalar atlanır. Cümleler yalnızca önceki parça dilbilgisel olarak yarım kaldığında birleştirilir; altyazı bölgesi boşalınca birleştirme belleği sıfırlanır.

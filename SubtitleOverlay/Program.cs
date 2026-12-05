using System;
using System.Drawing;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Windows.Forms;

namespace OyunCeviriAraci
{
    public partial class Form1 : Form
    {
        [STAThread]
        static void Main()
        {
            using var appMutex = new Mutex(true, @"Local\OyunCeviriAraciOverlay", out bool yeniOrnek);
            if (!yeniOrnek)
            {
                MessageBox.Show(
                    "Overlay zaten çalışıyor. Yeni bir örnek açmadan önce eski uygulamayı kapatın.",
                    "Altyazı Çeviri",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Information
                );
                return;
            }

            Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            Rectangle? ocrBolgesi = BolgeSec("1/2: OCR (İngilizce altyazı) bölgesini sürükleyip seçin. (ESC: İptal)");
            if (ocrBolgesi == null) return;

            File.WriteAllText(
                "bolge.json",
                $"{{\"x\":{ocrBolgesi.Value.X},\"y\":{ocrBolgesi.Value.Y},\"w\":{ocrBolgesi.Value.Width},\"h\":{ocrBolgesi.Value.Height}}}"
            );

            Rectangle? overlayBolgesi = BolgeSec("2/2: Çeviri (Türkçe overlay) bölgesini seçin. (ESC: İptal)");
            if (overlayBolgesi == null) return;

            File.WriteAllText(
                "overlay_bolge.json",
                $"{{\"x\":{overlayBolgesi.Value.X},\"y\":{overlayBolgesi.Value.Y},\"w\":{overlayBolgesi.Value.Width},\"h\":{overlayBolgesi.Value.Height}}}"
            );

            Application.Run(new CeviriOverlayForm(overlayBolgesi.Value));
        }

        private static Rectangle? BolgeSec(string bilgilendirme)
        {
            using var secici = new SecimFormu(bilgilendirme);
            return secici.ShowDialog() == DialogResult.OK ? secici.SecilenEkranBolgesi : null;
        }
    }

    internal sealed class SecimFormu : Form
    {
        private readonly string _bilgiMetni;
        private Point _baslangicNoktasi;
        private Rectangle _secilenAlan;
        private bool _cizimYapiliyor;

        public Rectangle SecilenEkranBolgesi { get; private set; }

        public SecimFormu(string bilgiMetni)
        {
            _bilgiMetni = bilgiMetni;

            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            Bounds = GetSanalMasaustu();
            TopMost = true;
            BackColor = Color.Black;
            Opacity = 0.35;
            Cursor = Cursors.Cross;
            DoubleBuffered = true;
            AutoScaleMode = AutoScaleMode.Dpi;

            MouseDown += Ekran_MouseDown;
            MouseMove += Ekran_MouseMove;
            MouseUp += Ekran_MouseUp;
            Paint += Ekran_Paint;
            KeyDown += (s, e) =>
            {
                if (e.KeyCode == Keys.Escape)
                {
                    DialogResult = DialogResult.Cancel;
                    Close();
                }
            };
        }

        private static Rectangle GetSanalMasaustu()
        {
            int sol = 0, ust = 0, sag = 0, alt = 0;
            foreach (Screen ekran in Screen.AllScreens)
            {
                sol = Math.Min(sol, ekran.Bounds.Left);
                ust = Math.Min(ust, ekran.Bounds.Top);
                sag = Math.Max(sag, ekran.Bounds.Right);
                alt = Math.Max(alt, ekran.Bounds.Bottom);
            }
            return Rectangle.FromLTRB(sol, ust, sag, alt);
        }

        private void Ekran_MouseDown(object? sender, MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Left)
            {
                _cizimYapiliyor = true;
                _baslangicNoktasi = e.Location;
                _secilenAlan = new Rectangle(e.Location, Size.Empty);
                Invalidate();
            }
        }

        private void Ekran_MouseMove(object? sender, MouseEventArgs e)
        {
            if (_cizimYapiliyor)
            {
                int x = Math.Min(_baslangicNoktasi.X, e.X);
                int y = Math.Min(_baslangicNoktasi.Y, e.Y);
                _secilenAlan = new Rectangle(
                    x, y,
                    Math.Abs(_baslangicNoktasi.X - e.X),
                    Math.Abs(_baslangicNoktasi.Y - e.Y)
                );
                Invalidate();
            }
        }

        private void Ekran_Paint(object? sender, PaintEventArgs e)
        {
            using var bilgiFont = new Font("Segoe UI", 13, FontStyle.Bold);
            using var bilgiFirca = new SolidBrush(Color.White);
            e.Graphics.DrawString(_bilgiMetni, bilgiFont, bilgiFirca, new PointF(24, 24));

            if (_secilenAlan.Width > 0 && _secilenAlan.Height > 0)
            {
                using var firca = new SolidBrush(Color.FromArgb(60, Color.White));
                using var kalem = new Pen(Color.Red, 2);
                e.Graphics.FillRectangle(firca, _secilenAlan);
                e.Graphics.DrawRectangle(kalem, _secilenAlan);
            }
        }

        private void Ekran_MouseUp(object? sender, MouseEventArgs e)
        {
            if (!_cizimYapiliyor) return;
            _cizimYapiliyor = false;

            int x = Math.Min(_baslangicNoktasi.X, e.X);
            int y = Math.Min(_baslangicNoktasi.Y, e.Y);
            Rectangle yerel = new Rectangle(
                x, y,
                Math.Abs(_baslangicNoktasi.X - e.X),
                Math.Abs(_baslangicNoktasi.Y - e.Y)
            );

            if (yerel.Width > 10 && yerel.Height > 10)
            {
                Point solUst = PointToScreen(yerel.Location);
                Point sagAlt = PointToScreen(new Point(yerel.Right, yerel.Bottom));
                SecilenEkranBolgesi = Rectangle.FromLTRB(
                    Math.Min(solUst.X, sagAlt.X),
                    Math.Min(solUst.Y, sagAlt.Y),
                    Math.Max(solUst.X, sagAlt.X),
                    Math.Max(solUst.Y, sagAlt.Y)
                );
                DialogResult = DialogResult.OK;
                Close();
            }
        }
    }

    internal sealed class CeviriOverlayForm : Form
    {
        private const int WS_EX_LAYERED = 0x00080000;
        private const int WS_EX_TRANSPARENT = 0x00000020;
        private const int WS_EX_NOACTIVATE = 0x08000000;
        private const uint WDA_EXCLUDEFROMCAPTURE = 0x00000011;
        private static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
        private const uint SWP_NOSIZE = 0x0001;
        private const uint SWP_NOMOVE = 0x0002;
        private const uint SWP_NOACTIVATE = 0x0010;

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SetWindowDisplayAffinity(IntPtr hWnd, uint dwAffinity);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SetWindowPos(
            IntPtr hWnd, IntPtr hWndInsertAfter, int x, int y, int cx, int cy, uint uFlags
        );

        private readonly Label _altyaziLabel;
        private readonly CancellationTokenSource _cts = new();
        private long _sonId = 0;

        public CeviriOverlayForm(Rectangle hedefBolge)
        {
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            Bounds = hedefBolge;
            TopMost = true;
            ShowInTaskbar = false;
            BackColor = Color.Black;
            TransparencyKey = Color.Black;
            AutoScaleMode = AutoScaleMode.Dpi;

            _altyaziLabel = new Label
            {
                Dock = DockStyle.Fill,
                Text = string.Empty,
                ForeColor = Color.White,
                BackColor = Color.FromArgb(175, 18, 18, 18),
                Font = new Font("Segoe UI", 16, FontStyle.Bold),
                TextAlign = ContentAlignment.MiddleCenter,
                Padding = new Padding(12, 6, 12, 6),
                Visible = false
            };

            Controls.Add(_altyaziLabel);

            Task.Run(() => PipeDinleAsync(_cts.Token));
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            SetWindowDisplayAffinity(Handle, WDA_EXCLUDEFROMCAPTURE);
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE;
                return cp;
            }
        }

        private async Task PipeDinleAsync(CancellationToken token)
        {
            while (!token.IsCancellationRequested)
            {
                try
                {
                    using var server = new NamedPipeServerStream(
                        "OyunCeviriAraci",
                        PipeDirection.In,
                        1,
                        PipeTransmissionMode.Byte,
                        PipeOptions.Asynchronous
                    );

                    await server.WaitForConnectionAsync(token);
                    using var reader = new StreamReader(server, Encoding.UTF8);

                    while (!token.IsCancellationRequested && server.IsConnected)
                    {
                        string? satir = await reader.ReadLineAsync(token);
                        if (string.IsNullOrWhiteSpace(satir)) break;
                        MesajIsle(satir);
                    }
                }
                catch (OperationCanceledException)
                {
                    break;
                }
                catch
                {
                    await Task.Delay(500, token);
                }
            }
        }

        private void MesajIsle(string jsonSatir)
        {
            try
            {
                using JsonDocument doc = JsonDocument.Parse(jsonSatir);
                JsonElement root = doc.RootElement;

                string tur = root.TryGetProperty("t", out var tProp) ? tProp.GetString() ?? "" : "";
                long id = root.TryGetProperty("id", out var idProp) && idProp.TryGetInt64(out var vId) ? vId : 0;

                if (id > 0 && id < _sonId) return;
                if (id > 0) _sonId = id;

                if (tur == "goster")
                {
                    string metin = root.TryGetProperty("metin", out var mProp) ? mProp.GetString() ?? "" : "";
                    MetinGuncelle(metin);
                }
                else if (tur == "temizle")
                {
                    MetinGuncelle(string.Empty);
                }
            }
            catch
            {
                // Bozuk JSON satırlarını yoksay
            }
        }

        private void MetinGuncelle(string metin)
        {
            if (IsDisposed || !IsHandleCreated) return;
            if (InvokeRequired)
            {
                BeginInvoke(() => MetinGuncelle(metin));
                return;
            }

            if (string.IsNullOrWhiteSpace(metin))
            {
                _altyaziLabel.Text = string.Empty;
                _altyaziLabel.Visible = false;
            }
            else
            {
                _altyaziLabel.Text = metin;
                _altyaziLabel.Visible = true;
                SetWindowPos(
                    Handle, HWND_TOPMOST, 0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
                );
            }
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            _cts.Cancel();
            _cts.Dispose();
            base.OnFormClosing(e);
        }
    }
}

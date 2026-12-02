"""OCR- und Umwandeln-Dialog: Ablauf über die Oberfläche (ohne Dateiwähler: Quelle und Ziel werden direkt gesetzt)."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.withdraw()
    _root.destroy()
    HAVE_TK = True
except Exception:  # kein Bildschirm
    HAVE_TK = False

from translator import ocr
from translator.config import Config

TESSDATA = Path(__file__).resolve().parent.parent / "tessdata"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d4944415478da63f8ffff3f0005fe02fea7d6a4c50000000049454e44ae426082")


@unittest.skipUnless(HAVE_TK, "Tk nicht verfügbar")
class DialogTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.config = Config()
        self.config.save = lambda *a, **k: None

    def pump(self, until, timeout=120.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.root.update()
            if until():
                return
            time.sleep(0.05)
        self.fail("Zeitüberschreitung")

    def test_convert_dialog_strips_images_and_saves(self):
        from translator.ocr_dialog import ConvertDialog

        (self.dir / "bild.png").write_bytes(PNG)
        (self.dir / "text.md").write_text("# Titel\n\nEin Absatz.\n\n![](bild.png)\n\nNoch einer.", encoding="utf-8")
        dialog = ConvertDialog(self.root, "de")
        dialog.load(self.dir / "text.md")
        self.assertIn("1 Bild", dialog.info.get())
        self.assertEqual(str(tk.NORMAL), str(dialog.strip_btn["state"]))
        dialog.strip_images()
        self.assertNotIn("[[Bild", dialog.text)
        self.assertEqual(str(tk.DISABLED), str(dialog.strip_btn["state"]))
        target = self.dir / "out.txt"
        with mock.patch("translator.ocr_dialog.filedialog.asksaveasfilename", return_value=str(target)):
            dialog.save()
        self.assertEqual("Titel\n\nEin Absatz.\n\nNoch einer.", target.read_text(encoding="utf-8").strip())

    @unittest.skipUnless((TESSDATA / "deu.traineddata").is_file(), "tessdata/deu.traineddata fehlt")
    def test_ocr_dialog_recognizes_saves_and_hands_over_for_translation(self):
        from test_ocr import _scanned_pdf
        from translator.ocr_dialog import OcrDialog

        _scanned_pdf(self.dir / "scan.pdf")
        handed = []
        self.config.ocr_languages = ["de"]
        with mock.patch.object(ocr, "TESSDATA_DIR", TESSDATA), \
                mock.patch.object(ocr.OcrOptions, "__init__", _options_with(TESSDATA)):
            dialog = OcrDialog(self.root, self.config, on_translate=lambda *args: handed.append(args))
            dialog._set_source(self.dir / "scan.pdf")
            dialog.start()
            self.pump(lambda: not dialog.busy and dialog.text())
        self.assertIn("seine Schwester", dialog.text())
        self.assertIn("Fertig", dialog.info.get())
        if "[[Bild" in dialog.text():
            dialog.strip_images()
            self.assertNotIn("[[Bild", dialog.text())
        target = self.dir / "erkannt.md"
        with mock.patch("translator.ocr_dialog.filedialog.asksaveasfilename", return_value=str(target)):
            dialog.save()
        self.assertIn("seine Schwester", target.read_text(encoding="utf-8"))
        dialog.translate()
        self.assertEqual(1, len(handed))
        self.assertIn("seine Schwester", handed[0][0])


def _options_with(tessdata):
    original = ocr.OcrOptions.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.tessdata = tessdata
    return init


if __name__ == "__main__":
    unittest.main()

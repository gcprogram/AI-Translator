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

    def test_folder_convert_dialog_runs_and_reports(self):
        from translator.ocr_dialog import FolderConvertDialog

        src = self.dir / "quelle"
        (src / "unter").mkdir(parents=True)
        (src / "a.md").write_text("# A\n\nText.\n\n![](fehlt.png)", encoding="utf-8")
        (src / "unter" / "b.html").write_text("<h1>B</h1><p>Mehr.</p>", encoding="utf-8")
        (src / "kaputt.epub").write_bytes(b"kein epub")
        dialog = FolderConvertDialog(self.root, "de")
        dialog.source.set(str(src))
        dialog.format.set("TXT")
        dialog._suggest_target(force=True)
        self.assertEqual(dialog.target.get(), str(self.dir / "quelle (TXT)"))
        dialog.start()
        self.pump(lambda: dialog.result is not None)
        self.assertTrue((self.dir / "quelle (TXT)" / "unter" / "b.txt").is_file())
        report = dialog.report.get("1.0", tk.END)
        self.assertIn("2 umgewandelt, 0 übersprungen, 1 Fehler", report)
        self.assertIn("kaputt.epub", report)
        self.assertIn("fehlt.png", report)
        self.assertEqual(str(tk.NORMAL), str(dialog.start_btn["state"]))
        dialog.close()

    def test_batch_dialog_translates_folder_and_reports(self):
        from test_batch import FakeClient, english
        from translator.batch_dialog import BatchDialog
        from translator.pipeline import TranslationPipeline

        src = self.dir / "quelle"
        (src / "unter").mkdir(parents=True)
        (src / "a.md").write_text(english(1, 2), encoding="utf-8")
        (src / "unter" / "b.txt").write_text(english(3), encoding="utf-8")
        (src / "leer.txt").write_text(" ", encoding="utf-8")
        config = Config(model="google.translategemma-4b-it", lang_source="en", lang_target="de",
                        glossary_path=str(self.dir / "glossar.txt")).sanitize()
        prepared = []
        dialog = BatchDialog(self.root, lambda: config,
                             lambda cfg, cancel, status: prepared.append(cfg) or cfg,
                             lambda cfg, retry: TranslationPipeline(FakeClient(), cfg, on_retry=retry, sleep=lambda _s: None))
        self.assertIn("English (en) → German (de)", dialog.languages.get())
        dialog.source.set(str(src))
        dialog.format.set("TXT")
        dialog._suggest_target(force=True)
        self.assertEqual(dialog.target.get(), str(self.dir / "quelle (de)"))
        dialog.start()
        self.pump(lambda: dialog.result is not None)
        self.assertEqual(len(prepared), 1)
        self.assertIn("Ü3.", (self.dir / "quelle (de)" / "unter" / "b (de).txt").read_text(encoding="utf-8"))
        report = dialog.report.get("1.0", tk.END)
        self.assertIn("2 übersetzt, 1 übersprungen, 0 Fehler", report)
        self.assertIn("leer.txt", report)
        self.assertEqual(str(tk.NORMAL), str(dialog.start_btn["state"]))
        self.assertFalse(dialog.running())
        dialog.close()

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


@unittest.skipUnless(HAVE_TK, "Tk nicht verfügbar")
class ReviewPanelTests(unittest.TestCase):
    def setUp(self):
        import pymupdf

        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        doc = pymupdf.open()
        page = doc.new_page(width=200, height=100)
        jpeg = page.get_pixmap(dpi=72).tobytes("jpeg")
        from translator.ocr_check import PageView
        self.views = [PageView(jpeg, 200, 100, [(10, 10, 190, 20, "Das Haus stand leer")]),
                      PageView(jpeg, 200, 100, [(10, 30, 190, 40, "Der Mann Ecsamten kam")])]

    def panel(self):
        from translator import ocr
        from translator.ocr_check import WordChecker
        from translator.ocr_dialog import OcrReviewPanel

        config = Config()
        panel = OcrReviewPanel(self.root, config)
        panel.pack()
        with mock.patch("translator.ocr_dialog.WordChecker.load",
                        return_value=WordChecker({"das", "haus", "stand", "leer", "der", "mann", "kam"})):
            panel.show(ocr.OcrResult("Das Haus stand leer.\n\nDer Mann Ecsamten kam.", 2, "de", self.views))
        self.root.update()
        return panel

    def test_unknown_words_are_marked_and_jump_shows_the_page(self):
        panel = self.panel()
        self.assertEqual(["Ecsamten"], [w for _s, _e, w in panel.problems])
        self.assertIn("Qualität: 88 %", panel.quality.get())
        panel.jump(1)
        self.assertEqual(1, panel.page)
        self.assertEqual((10, 30, 190, 40), panel.marked)
        self.assertEqual("Ecsamten", panel.text.get("sel.first", "sel.last"))

    def test_add_word_and_replace_all(self):
        panel = self.panel()
        user = Path(self.tmp.name) / "woerter.txt"
        panel.jump(1)
        with mock.patch("translator.ocr_dialog.add_user_word") as add:
            panel.add_word()
        add.assert_called_once_with("Ecsamten")
        self.assertEqual([], panel.problems)
        with mock.patch("translator.ocr_dialog.simpledialog.askstring", side_effect=["Mann", "Herr"]), \
                mock.patch("translator.ocr_dialog.messagebox.showinfo"):
            panel.replace_all()
        self.assertIn("Der Herr Ecsamten kam.", panel.content())
        self.assertFalse(user.exists())


def _options_with(tessdata):
    original = ocr.OcrOptions.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.tessdata = tessdata
    return init


if __name__ == "__main__":
    unittest.main()

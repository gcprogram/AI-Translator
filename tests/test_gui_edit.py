"""Handarbeit im Übersetzungstext darf nie verloren gehen."""
import unittest

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.withdraw()
    _root.destroy()
    HAVE_TK = True
except Exception:  # kein Bildschirm
    HAVE_TK = False

from translator.pipeline import ChunkResult

TEXT = ("Absatz mit Text. " * 20 + "\n\n") * 4


@unittest.skipUnless(HAVE_TK, "Tk nicht verfügbar")
class EditTest(unittest.TestCase):
    def setUp(self):
        from translator import gui
        self.root = tk.Tk()
        self.root.geometry("1100x700")
        self.app = gui.TranslatorApp(self.root)
        self.app.config.save = lambda: None
        self.root.update()
        self.addCleanup(self.root.destroy)

    def result(self, n, text=None):
        self.app.pending = []
        self.app._on_result(ChunkResult(n, f"src {n}", text if text is not None else f"Abschnitt {n}\n\n" + TEXT), 100)
        self.root.update()

    def delta(self, n, text):
        self.app._on_delta(n, f"src {n}", text, 100)
        self.root.update()

    def output(self) -> str:
        return self.app.output.get("1.0", "end")

    def notes(self) -> list[str]:
        return list(self.app.warnings.get(0, tk.END))

    def test_edit_in_a_finished_section_survives_new_sections(self):
        for n in range(1, 31):
            self.result(n)
        self.app.output.edit_modified(False)
        self.app.output.yview_moveto(0.4)
        self.app.output.insert(self.app.output.index("@0,200"), "[[MEINE ÄNDERUNG]]")
        for n in range(31, 34):
            self.result(n)
        self.assertIn("[[MEINE ÄNDERUNG]]", self.output())
        self.assertTrue(self.app.output.edit_modified())

    def test_edit_in_the_streaming_section_wins_over_the_final_text(self):
        self.delta(1, "Gestreamter Text ")
        self.app.output.insert("end-1c", "[[HANDARBEIT]]")
        self.result(1, "Gestreamter Text und die Endfassung.")
        self.assertIn("[[HANDARBEIT]]", self.output())
        self.assertNotIn("Endfassung", self.output())
        self.assertTrue(any("von Hand geändert" in n for n in self.notes()))

    def test_untouched_streaming_section_gets_the_final_text(self):
        self.delta(1, "Gestreamter Text ")
        self.delta(1, "wird ersetzt.")
        self.result(1, "# Überschrift\n\nEndfassung des Modells.")
        self.assertIn("Endfassung des Modells.", self.output())
        self.assertNotIn("wird ersetzt", self.output())
        self.assertEqual(self.notes(), [])

    def test_edit_that_matches_nothing_streamed_is_also_kept_when_final_is_identical(self):
        self.delta(1, "Gleicher Text.")
        self.app.output.insert("end-1c", " [[ZUSATZ]]")
        self.result(1, "Gleicher Text.")
        self.assertIn("[[ZUSATZ]]", self.output())


if __name__ == "__main__":
    unittest.main()

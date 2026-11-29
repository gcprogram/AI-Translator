"""Die Anzeige darf dem Benutzer beim Lesen nicht wegspringen, wenn unten neue Abschnitte ankommen."""
import unittest

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.withdraw()
    _root.destroy()
    HAVE_TK = True
except Exception:  # kein Bildschirm (z. B. Server)
    HAVE_TK = False

from translator.pipeline import ChunkResult

TEXT = ("Das ist ein Absatz mit einigem Text, damit das Fenster bald voll ist. " * 6 + "\n\n") * 4


@unittest.skipUnless(HAVE_TK, "Tk nicht verfügbar")
class ScrollTest(unittest.TestCase):
    def setUp(self):
        from translator import gui
        self.root = tk.Tk()
        self.root.geometry("1100x700")
        self.app = gui.TranslatorApp(self.root)
        self.app.config.save = lambda: None
        self.root.update()
        self.addCleanup(self.root.destroy)
        for n in range(1, 41):
            self.result(n)

    def result(self, n, text=None):
        self.app.pending = []
        self.app._on_result(ChunkResult(n, f"src {n}\n\n" + TEXT, text if text is not None else f"Abschnitt {n}\n\n" + TEXT), 100)
        self.root.update()

    def delta(self, n, text):
        self.app._on_delta(n, f"src {n}", text, 100)
        self.root.update()

    def test_reading_in_the_middle_stays_put(self):
        app = self.app
        app.output.yview_moveto(0.4)
        app.source_view.yview_moveto(0.4)
        self.root.update()
        top, source_top = app.output.index("@0,0"), app.source_view.index("@0,0")
        self.result(41)  # fertiger Abschnitt ohne Streaming
        self.delta(42, "Erster Teil ")  # neuer Abschnitt beginnt
        self.delta(42, "zweiter Teil.")
        self.result(42, "Etwas ganz anderes.")  # endgültiger Text weicht vom Streamtext ab
        self.assertEqual(app.output.index("@0,0"), top)
        self.assertEqual(app.source_view.index("@0,0"), source_top)
        self.assertFalse(app._at_end(app.output))

    def test_at_the_end_the_view_follows(self):
        app = self.app
        app.output.see(tk.END)
        app.source_view.see(tk.END)
        self.root.update()
        self.delta(41, "Neuer Abschnitt beginnt")
        self.delta(41, " und läuft weiter.")
        self.assertTrue(app._at_end(app.output))
        self.result(41, "Neuer Abschnitt beginnt und läuft weiter.")
        self.result(42)
        self.assertTrue(app._at_end(app.output))


if __name__ == "__main__":
    unittest.main()

"""Gespeicherte Übersetzung (MD) neu einlesen und in anderen Formaten speichern."""
import tempfile
import unittest
import zipfile
from pathlib import Path

from translator.convert import convert_file
from translator.documents import read_document

MD = "# Das Buch\n\n## Kapitel 1\n\nEs war einmal ein *kleines* Wort.\n\nZweiter Absatz mit „Anführungszeichen“.\n\n## Kapitel 2\n\nEnde.\n"


class ConvertTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.source = self.dir / "uebersetzung.md"
        self.source.write_text(MD, encoding="utf-8")

    def test_to_docx_keeps_headings_and_text(self):
        target = self.dir / "a.docx"
        convert_file(self.source, target)
        text = read_document(target)
        for needle in ("Das Buch", "Kapitel 1", "kleines", "„Anführungszeichen“", "Ende."):
            self.assertIn(needle, text)
        with zipfile.ZipFile(target) as z:
            self.assertIn('w:pStyle w:val="Heading1"', z.read("word/document.xml").decode("utf-8").replace("'", '"'))

    def test_to_epub_and_pdf_and_plain_text(self):
        for name in ("a.epub", "a.pdf"):
            convert_file(self.source, self.dir / name, "de")
            self.assertGreater((self.dir / name).stat().st_size, 1000, name)
        convert_file(self.source, self.dir / "a.txt")
        plain = (self.dir / "a.txt").read_text(encoding="utf-8")
        self.assertIn("Es war einmal ein kleines Wort.", plain)
        self.assertNotIn("#", plain)

    def test_to_markdown_round_trips_after_an_outside_edit(self):
        self.source.write_text(MD.replace("kleines", "winziges"), encoding="utf-8")  # Bearbeitung außerhalb des Programms
        convert_file(self.source, self.dir / "b.md")
        out = (self.dir / "b.md").read_text(encoding="utf-8")
        self.assertIn("winziges", out)
        self.assertIn("## Kapitel 1", out)

    def test_windows_file_with_cp1252_and_crlf(self):
        self.source.write_bytes("# Titel\r\n\r\nÄpfel und Birnen.\r\n".encode("cp1252"))
        convert_file(self.source, self.dir / "c.txt")
        self.assertIn("Äpfel und Birnen.", (self.dir / "c.txt").read_text(encoding="utf-8"))

    def test_empty_file_is_a_clear_error(self):
        self.source.write_text("  \n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "leer"):
            convert_file(self.source, self.dir / "d.docx")


if __name__ == "__main__":
    unittest.main()

"""Gespeicherte Übersetzung (MD) neu einlesen und in anderen Formaten speichern."""
import tempfile
import unittest
import zipfile
from pathlib import Path

from translator.convert import FolderResult, convert_file, convert_folder, default_target_folder, find_documents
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


class ConvertFolderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.src = self.root / "Bücher"
        (self.src / "unter").mkdir(parents=True)
        (self.src / ".versteckt").mkdir()
        (self.src / "a.md").write_text("# A\n\nText A.", encoding="utf-8")
        (self.src / "a.html").write_text("<h1>A</h1><p>HTML A.</p>", encoding="utf-8")
        (self.src / "b.txt").write_text("Text B.", encoding="utf-8")
        (self.src / "notiz.xyz").write_text("nichts", encoding="utf-8")
        (self.src / "~$sperre.docx").write_bytes(b"x")
        (self.src / ".versteckt" / "c.md").write_text("C", encoding="utf-8")
        (self.src / "unter" / "d.md").write_text("Text D.\n\n![](fehlt.png)", encoding="utf-8")
        (self.src / "unter" / "kaputt.pdf").write_bytes(b"kein pdf")

    def test_default_target_lies_next_to_the_source(self):
        self.assertEqual(default_target_folder(self.src, ".docx"), self.root / "Bücher (DOCX)")

    def test_finds_readable_documents_with_and_without_subfolders(self):
        names = lambda files: [str(f.relative_to(self.src)).replace("\\", "/") for f in files]
        self.assertEqual(names(find_documents(self.src)), ["a.html", "a.md", "b.txt", "unter/d.md", "unter/kaputt.pdf"])
        self.assertEqual(names(find_documents(self.src, recursive=False)), ["a.html", "a.md", "b.txt"])

    def test_converts_mirrors_subfolders_and_reports_errors_and_missing_images(self):
        target = default_target_folder(self.src, "txt")
        progress = []
        result = convert_folder(self.src, target, "txt", on_progress=lambda i, n, f: progress.append((i, n)))
        self.assertEqual((target / "a.txt").read_text(encoding="utf-8").strip(), "A\n\nHTML A.")  # a.html zuerst (sortiert)
        self.assertIn("Text A.", (target / "a (md).txt").read_text(encoding="utf-8"))
        self.assertTrue((target / "unter" / "d.txt").is_file())
        self.assertEqual(len(result.converted), 4)
        self.assertEqual([p.name for p, _ in result.errors], ["kaputt.pdf"])
        self.assertEqual(result.missing_images, [(self.src / "unter" / "d.md", ["fehlt.png"])])
        self.assertEqual(progress[0], (0, 5))
        self.assertEqual(progress[-1], (5, 5))
        report = result.report(self.src)
        self.assertIn("4 umgewandelt, 0 übersprungen, 1 Fehler", report)
        self.assertIn("fehlt.png", report)

    def test_existing_files_are_skipped_unless_overwrite(self):
        target = self.root / "ziel"
        (target).mkdir()
        (target / "b.txt").write_text("alt", encoding="utf-8")
        result = convert_folder(self.src, target, "txt", recursive=False)
        self.assertEqual((target / "b.txt").read_text(encoding="utf-8"), "alt")
        self.assertEqual(result.skipped, [(self.src / "b.txt", "Zieldatei vorhanden")])
        convert_folder(self.src, target, "txt", recursive=False, overwrite=True)
        self.assertEqual((target / "b.txt").read_text(encoding="utf-8").strip(), "Text B.")

    def test_target_inside_the_source_is_not_read_again(self):
        target = self.src / "umgewandelt"
        convert_folder(self.src, target, "md")
        result = convert_folder(self.src, target, "md", overwrite=True)
        self.assertFalse(any("umgewandelt" in str(p) for p, _ in result.converted + result.errors))

    def test_same_folder_never_overwrites_the_source(self):
        result = convert_folder(self.src, self.src, "txt", recursive=False, overwrite=True)
        self.assertEqual((self.src / "b.txt").read_text(encoding="utf-8"), "Text B.")
        self.assertIn((self.src / "b.txt", "Quelle und Ziel sind dieselbe Datei"), result.skipped)

    def test_cancel_stops_before_the_next_file(self):
        calls = []

        def fake_convert(source, target, language):
            calls.append(source.name)
            return []

        result = convert_folder(self.src, self.root / "z", "docx", cancelled=lambda: len(calls) >= 2, convert=fake_convert)
        self.assertTrue(result.cancelled)
        self.assertEqual(calls, ["a.html", "a.md"])
        self.assertIn("abgebrochen", result.report())

    def test_unknown_target_format(self):
        with self.assertRaises(ValueError):
            convert_folder(self.src, self.root / "z", "html")


if __name__ == "__main__":
    unittest.main()

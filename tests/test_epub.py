"""EPUB-Aufbau: Spine unvollständig, Text ohne <p>, schlampiges HTML (spiegelt EpubStructureTest der Android-Apps)."""
import tempfile
import unittest
from pathlib import Path

from ebooklib import epub

from translator.documents import read_document
from translator.images import ImageCollector
from tests.test_images import png


def build(path, files, spine, cover_image=False, media_type="application/xhtml+xml"):
    """files: [(Dateiname, Inhalt)] alle im Manifest; spine: Dateinamen, die im Spine stehen."""
    book = epub.EpubBook()
    book.set_identifier("x"), book.set_title("T"), book.set_language("fr")
    chapters = {}
    for name, content in files:
        chapter = epub.EpubHtml(title=name, file_name=name, lang="fr", media_type=media_type)
        chapter.content = content
        book.add_item(chapter)
        chapters[name] = chapter
    if cover_image:
        book.add_item(epub.EpubItem(uid="img", file_name="cover.png", media_type="image/png", content=png()))
    book.toc = []
    book.spine = [chapters[n] for n in spine]
    book.add_item(epub.EpubNcx()), book.add_item(epub.EpubNav())
    epub.write_epub(str(path), book)


class EpubStructureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def read(self, images=None):
        return read_document(self.dir / "b.epub", images)

    def test_chapters_only_in_the_manifest_are_read_after_the_spine(self):
        build(self.dir / "b.epub", [
            ("couv.html", '<p><img src="cover.png"/></p>'),
            ("contenu_1.html", "<h1>Un</h1><p>Premier chapitre.</p>"),
            ("contenu_2.html", "<p>Deuxième chapitre.</p>"),
        ], spine=["couv.html"], cover_image=True)
        collector = ImageCollector()
        text = self.read(collector)
        self.assertEqual(text, "[[Bild 1]]\n\n# Un\n\nPremier chapitre.\n\nDeuxième chapitre.")

    def test_spine_order_wins_and_nothing_is_read_twice(self):
        build(self.dir / "b.epub", [("a.html", "<p>A.</p>"), ("b.html", "<p>B.</p>"), ("c.html", "<p>C.</p>")], spine=["c.html", "a.html", "b.html"])
        self.assertEqual(self.read(), "C.\n\nA.\n\nB.")

    def test_unlisted_table_of_contents_is_not_translated_twice(self):
        build(self.dir / "b.epub", [("texte.html", "<p>Le livre.</p>"), ("toc.html", "<p>Sommaire</p>"),
                                    ("sommaire.html", "<p>Table</p>"), ("suite.html", "<p>La suite.</p>")], spine=["texte.html"])
        self.assertEqual(self.read(), "Le livre.\n\nLa suite.")

    def test_text_in_divs_without_paragraph_tags(self):
        build(self.dir / "b.epub", [("c.html", '<div class="t"><div>Il était une fois <i>une</i> reine.</div><div>Elle partit.</div></div>')], spine=["c.html"])
        self.assertEqual(self.read(), "Il était une fois une reine.\n\nElle partit.")

    def test_text_in_a_div_with_br_paragraphs(self):
        build(self.dir / "b.epub", [("c.html", "<div>Premier.<br/><br/>Deuxième ligne<br/>suite.</div>")], spine=["c.html"])
        self.assertEqual(self.read(), "Premier.\n\nDeuxième ligne suite.")

    def test_br_inside_a_paragraph_separates_words(self):
        build(self.dir / "b.epub", [("c.html", "<p>Un<br/>deux</p>")], spine=["c.html"])
        self.assertEqual(self.read(), "Un deux")

    def test_sloppy_html_does_not_lose_the_rest_of_the_chapter(self):
        # &nbsp; ist in XML nicht definiert, <br> nicht geschlossen: ein strenger XML-Parser bricht dort ab
        build(self.dir / "b.epub", [("c.html", "<p>Avant.</p><p>Un&nbsp;mot<br>fin.</p><p>Après tout.</p>")], spine=["c.html"])
        text = self.read()
        self.assertIn("Avant.", text)
        self.assertIn("Après tout.", text)

    def test_html_files_declared_as_text_html_are_read(self):
        build(self.dir / "b.epub", [("c.html", "<h1>Chapitre</h1><p>Un.</p>"), ("d.html", "<p>Deux.</p>")], spine=["c.html"], media_type="text/html")
        self.assertEqual(self.read(), "# Chapitre\n\nUn.\n\nDeux.")

    def test_ordinary_book_is_unchanged(self):
        build(self.dir / "b.epub", [("c.html", "<h1>Chapitre</h1><p>Un.</p><p>Deux.</p>")], spine=["c.html"])
        self.assertEqual(self.read(), "# Chapitre\n\nUn.\n\nDeux.")


if __name__ == "__main__":
    unittest.main()

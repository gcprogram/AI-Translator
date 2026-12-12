"""HTML-Seiten lesen (spiegelt HtmlReaderTest der Android-Apps): Überschriften, Absätze, Listen, Seitenrahmen, Bilder."""
import base64
import tempfile
import unittest
from pathlib import Path

from translator.convert import convert_file
from translator.documents import read_document
from translator.images import ImageCollector
from tests.test_images import png


class HtmlReaderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def write(self, body: str, name="seite.html", head="", encoding="utf-8") -> Path:
        path = self.dir / name
        path.write_bytes(f"<!DOCTYPE html><html><head>{head}<title>Titel</title></head><body>{body}</body></html>".encode(encoding))
        return path

    def test_headings_paragraphs_and_line_breaks(self):
        path = self.write("<h1>Das Buch</h1><p>Erster <b>Absatz</b>\n  mit Umbruch.</p><h2>Kapitel 1</h2><p>Zeile eins<br>Zeile zwei</p>")
        self.assertEqual(read_document(path), "# Das Buch\n\nErster Absatz mit Umbruch.\n\n## Kapitel 1\n\nZeile eins Zeile zwei")

    def test_htm_extension_and_windows_encoding(self):
        path = self.write("<p>Grüße aus Köln.</p>", name="alt.htm", head='<meta charset="windows-1252">', encoding="cp1252")
        self.assertEqual(read_document(path), "Grüße aus Köln.")

    def test_scripts_navigation_and_page_frame_are_dropped(self):
        path = self.write("<header><a href='/'>Startseite</a></header><nav><ul><li>Menü</li></ul></nav>"
                          "<script>var x = 1;</script><style>p { color: red }</style>"
                          "<p>Inhalt.</p><aside><p>Werbung</p></aside><form><p>Suche</p></form><footer><p>Impressum</p></footer>")
        self.assertEqual(read_document(path), "Inhalt.")

    def test_only_main_counts_when_present(self):
        path = self.write("<div><p>Seitenkopf</p></div><main><article><header><h1>Titel</h1></header><p>Text.</p></article></main>"
                          "<div><p>Fußtext</p></div>")
        self.assertEqual(read_document(path), "# Titel\n\nText.")

    def test_lists_are_not_doubled(self):
        path = self.write("<ul><li>Eins<ul><li>Eins-a</li></ul></li><li><p>Zwei</p></li></ul>")
        self.assertEqual(read_document(path), "Eins\n\nEins-a\n\nZwei")

    def test_hidden_parts_roles_and_pure_link_lists_are_dropped(self):
        path = self.write('<main><header><h1>Fuchs</h1><div><ul><li><a href="/af">Afrikaans</a></li><li><a href="/ru">Русский</a></li></ul></div>'
                          '</header><div role="navigation"><p>Menü</p></div><p hidden>Versteckt</p><div aria-hidden="true"><p>Auch</p></div>'
                          '<p style="display: none">Weg</p><p>Der Fuchs.</p>'
                          '<ul><li><a href="/a">Hund</a> – ein Verwandter</li><li>Wolf</li></ul>'
                          '<ul><li><a href="/k1">Hunde</a></li><li><a href="/k2">Raubwild</a></li></ul></main>')
        self.assertEqual(read_document(path), "# Fuchs\n\nDer Fuchs.\n\nHund – ein Verwandter\n\nWolf")

    def test_text_without_paragraph_tags(self):
        path = self.write("Erster Absatz<br>noch erster.<br><br>Zweiter Absatz.")
        self.assertEqual(read_document(path), "Erster Absatz noch erster.\n\nZweiter Absatz.")

    def test_local_and_embedded_images_are_read_remote_ones_skipped_silently(self):
        (self.dir / "seite_files").mkdir()
        (self.dir / "seite_files" / "bild eins.png").write_bytes(png(color="red"))
        uri = "data:image/png;base64," + base64.b64encode(png(color="blue")).decode()
        path = self.write('<p>Vorher.</p><figure><img src="seite_files/bild%20eins.png"></figure>'
                          f'<p><img src="{uri}"> Mitte.</p><img src="https://example.org/fern.png"><img src="//cdn.example.org/x.png">'
                          '<img src="fehlt.png"><p>Nachher.</p>')
        fetched = []
        collector = ImageCollector(fetch=lambda url: fetched.append(url))
        text = read_document(path, collector)
        self.assertEqual(text, "Vorher.\n\n[[Bild 1]]\n\nMitte.\n\n[[Bild 2]]\n\nNachher.")
        self.assertEqual(fetched, [])  # nichts aus dem Netz geladen
        self.assertEqual(collector.failed, ["fehlt.png"])  # nur die fehlende Datei, nicht die Netzbilder
        self.assertEqual(len(collector.images), 2)

    def test_without_collector_images_disappear(self):
        (self.dir / "a.png").write_bytes(png())
        path = self.write('<p>Text.</p><img src="a.png"><p>Mehr.</p>')
        self.assertEqual(read_document(path), "Text.\n\nMehr.")

    def test_jpeg_with_color_profile_first_lands_in_docx(self):
        import io
        import zipfile

        from PIL import Image

        out = io.BytesIO()
        Image.new("RGB", (40, 30), "green").save(out, "JPEG")
        jfif = out.getvalue()
        assert jfif[2:4] == b"\xff\xe0"
        length = int.from_bytes(jfif[4:6], "big")
        icc_first = jfif[:2] + b"\xff\xe2\x00\x0eICC_PROFILE\x00" + jfif[4 + length:]  # APP0 durch ein (leeres) APP2 ersetzt
        (self.dir / "a.jpg").write_bytes(icc_first)
        path = self.write('<p>Text.</p><img src="a.jpg">')
        convert_file(path, self.dir / "out.docx")
        with zipfile.ZipFile(self.dir / "out.docx") as z:
            self.assertEqual(len([n for n in z.namelist() if n.startswith("word/media/")]), 1)

    def test_convert_html_to_docx_and_markdown_with_images(self):
        (self.dir / "a.png").write_bytes(png())
        path = self.write('<h1>Titel</h1><p>Text.</p><img src="a.png"><img src="http://example.org/b.png">')
        self.assertEqual(convert_file(path, self.dir / "out.docx"), [])
        collector = ImageCollector()
        self.assertEqual(read_document(self.dir / "out.docx", collector), "# Titel\n\nText.\n\n[[Bild 1]]")
        convert_file(path, self.dir / "out.md")
        self.assertTrue((self.dir / "out_bilder" / "bild-1.png").is_file())


if __name__ == "__main__":
    unittest.main()

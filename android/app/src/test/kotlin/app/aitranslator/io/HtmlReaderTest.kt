package app.aitranslator.io

import app.aitranslator.core.ImageCollector
import app.aitranslator.core.fakePng
import org.junit.Assert.assertEquals
import org.junit.Test
import java.util.Base64

/** HTML-Seiten lesen (spiegelt tests/test_html.py): Überschriften, Absätze, Listen, Seitenrahmen, Bilder. */
class HtmlReaderTest {
    private fun page(body: String, head: String = "") = "<!DOCTYPE html><html><head>$head<title>Titel</title></head><body>$body</body></html>"
    private fun read(body: String, images: ImageCollector? = null, name: String = "seite.html") =
        DocumentReader.read(name, page(body).toByteArray(Charsets.UTF_8), images)

    @Test
    fun headingsParagraphsAndLineBreaks() {
        assertEquals(
            "# Das Buch\n\nErster Absatz mit Umbruch.\n\n## Kapitel 1\n\nZeile eins Zeile zwei",
            read("<h1>Das Buch</h1><p>Erster <b>Absatz</b>\n  mit Umbruch.</p><h2>Kapitel 1</h2><p>Zeile eins<br>Zeile zwei</p>"),
        )
    }

    @Test
    fun htmExtensionAndWindowsEncoding() {
        val bytes = page("<p>Grüße aus Köln.</p>", head = "<meta charset=\"windows-1252\">").toByteArray(charset("windows-1252"))
        assertEquals("Grüße aus Köln.", DocumentReader.read("alt.htm", bytes))
    }

    @Test
    fun scriptsNavigationAndPageFrameAreDropped() {
        assertEquals("Inhalt.", read(
            "<header><a href='/'>Startseite</a></header><nav><ul><li>Menü</li></ul></nav>" +
                "<script>var x = 1;</script><style>p { color: red }</style>" +
                "<p>Inhalt.</p><aside><p>Werbung</p></aside><form><p>Suche</p></form><footer><p>Impressum</p></footer>",
        ))
    }

    @Test
    fun onlyMainCountsWhenPresent() {
        assertEquals("# Titel\n\nText.", read(
            "<div><p>Seitenkopf</p></div><main><article><header><h1>Titel</h1></header><p>Text.</p></article></main><div><p>Fußtext</p></div>",
        ))
    }

    @Test
    fun listsAreNotDoubled() {
        assertEquals("Eins\n\nEins-a\n\nZwei", read("<ul><li>Eins<ul><li>Eins-a</li></ul></li><li><p>Zwei</p></li></ul>"))
    }

    @Test
    fun hiddenPartsRolesAndPureLinkListsAreDropped() {
        assertEquals("# Fuchs\n\nDer Fuchs.\n\nHund – ein Verwandter\n\nWolf", read(
            "<main><header><h1>Fuchs</h1><div><ul><li><a href=\"/af\">Afrikaans</a></li><li><a href=\"/ru\">Русский</a></li></ul></div>" +
                "</header><div role=\"navigation\"><p>Menü</p></div><p hidden>Versteckt</p><div aria-hidden=\"true\"><p>Auch</p></div>" +
                "<p style=\"display: none\">Weg</p><p>Der Fuchs.</p>" +
                "<ul><li><a href=\"/a\">Hund</a> – ein Verwandter</li><li>Wolf</li></ul>" +
                "<ul><li><a href=\"/k1\">Hunde</a></li><li><a href=\"/k2\">Raubwild</a></li></ul></main>",
        ))
    }

    @Test
    fun textWithoutParagraphTags() {
        assertEquals("Erster Absatz noch erster.\n\nZweiter Absatz.", read("Erster Absatz<br>noch erster.<br><br>Zweiter Absatz."))
    }

    @Test
    fun embeddedImagesAreReadRemoteOnesSkippedSilentlyFilesCannotBeResolved() {
        val uri = "data:image/png;base64," + Base64.getEncoder().encodeToString(fakePng(30, 20))
        val fetched = mutableListOf<String>()
        val collector = ImageCollector(fetch = { fetched += it; null })
        val text = read(
            "<p>Vorher.</p><figure><img src=\"seite_files/bild%20eins.png\"></figure><p><img src=\"$uri\"> Mitte.</p>" +
                "<img src=\"https://example.org/fern.png\"><img src=\"//cdn.example.org/x.png\"><p>Nachher.</p>",
            collector,
        )
        assertEquals("Vorher.\n\nMitte.\n\n[[Bild 1]]\n\nNachher.", text) // Bild im Absatz steht dahinter
        assertEquals(emptyList<String>(), fetched) // nichts aus dem Netz geladen
        assertEquals(listOf("seite_files/bild%20eins.png"), collector.failed) // Dateiwähler: Nachbardateien unerreichbar
        assertEquals(1, collector.images.size)
    }

    @Test
    fun withoutCollectorImagesDisappear() {
        assertEquals("Text.\n\nMehr.", read("<p>Text.</p><img src=\"a.png\"><p>Mehr.</p>"))
    }
}

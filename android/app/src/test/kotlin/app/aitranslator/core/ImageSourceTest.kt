package app.aitranslator.core

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okio.Buffer
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Base64

/** Eingebettete (data:) und verlinkte Bilder; das Netz wird durch einen Fake-Lader und einen lokalen Server ersetzt. */
class ImageSourceTest {
    private val png = fakePng(120, 80, 1)

    private fun dataUri(bytes: ByteArray = png) = "data:image/png;base64," + Base64.getEncoder().encodeToString(bytes)

    @Test
    fun dataUriIsBase64WithOptionalWhitespace() {
        val uri = dataUri()
        val plain = decodeDataUri(uri)!!
        assertArrayEquals(png, plain.bytes)
        assertEquals("image/png", plain.mime)
        assertArrayEquals(png, decodeDataUri(uri.replace("base64,", "base64,\n  ") + "\n")!!.bytes)
        assertEquals("image/png", decodeDataUri("data:;base64," + uri.substringAfter(','))!!.mime) // Angabe fehlt: am Inhalt erkannt
    }

    @Test
    fun dataUriPercentEncodedSvg() {
        val asset = decodeDataUri("data:image/svg+xml,%3Csvg%20xmlns='http://www.w3.org/2000/svg'%3E%3C/svg%3E")!!
        assertEquals("image/svg+xml", asset.mime)
        assertTrue(String(asset.bytes).startsWith("<svg"))
    }

    @Test
    fun brokenDataUriIsNull() {
        listOf("data:image/png;base64,", "data:image/png;base64,@@@@", "data:nur-text", "kein-data").forEach {
            assertNull(it, decodeDataUri(it))
        }
    }

    @Test
    fun collectorLoadsEachUrlOnceAndNotesFailures() {
        val calls = mutableListOf<String>()
        val collector = ImageCollector(fetch = { url ->
            calls += url
            if ("gut" in url) ImageAsset(png, "image/png") else null
        })
        val a = collector.addSource("https://example.test/gut.png")
        assertEquals(a, collector.addSource("https://example.test/gut.png"))
        assertEquals(a, collector.addSource("//example.test/gut2.png")) // gleiches Bild, andere Adresse: gleiche Nummer
        assertNull(collector.addSource("https://example.test/weg.png"))
        assertNull(collector.addSource("https://example.test/weg.png"))
        assertEquals(3, calls.size) // gut.png, gut2.png, weg.png: nie doppelt
        assertEquals(listOf("https://example.test/weg.png"), collector.failed)
        assertNull(collector.addSource("file:///etc/passwd")) // nur data:, http und https
        assertEquals(1, collector.failed.size)
    }

    @Test
    fun downloadCanBeSwitchedOff() {
        val collector = ImageCollector(fetch = { error("darf nicht laden") }, download = false)
        assertNull(collector.addSource("https://example.test/a.png"))
        assertEquals(1, collector.addSource(dataUri())) // eingebettete Bilder gehen trotzdem
    }

    @Test
    fun downloadImageFromALocalServer() {
        val server = MockWebServer().apply { start() }
        try {
            server.enqueue(MockResponse().setHeader("Content-Type", "application/octet-stream").setBody(Buffer().write(png))) // falsche Angabe
            server.enqueue(MockResponse().setHeader("Content-Type", "text/html").setBody("<html>kein Bild</html>"))
            server.enqueue(MockResponse().setResponseCode(404))
            val ok = downloadImage(server.url("/ok.png").toString())!!
            assertArrayEquals(png, ok.bytes)
            assertEquals("image/png", ok.mime) // am Inhalt erkannt
            assertNull(downloadImage(server.url("/seite.html").toString())) // kein Bild
            assertNull(downloadImage(server.url("/fehlt.png").toString())) // 404
            assertNull(downloadImage("ftp://example.test/a.png"))
        } finally {
            server.shutdown()
        }
        assertNull(downloadImage("http://127.0.0.1:1/x.png")) // nichts hört zu
    }
}

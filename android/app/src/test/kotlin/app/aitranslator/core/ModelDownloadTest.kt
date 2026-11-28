package app.aitranslator.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class ModelDownloadTest {
    @get:Rule val folder = TemporaryFolder()
    private lateinit var server: MockWebServer
    private val payload = ByteArray(1_000_000) { (it % 251).toByte() }

    @Before
    fun setUp() {
        server = MockWebServer().apply { start() }
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private fun url() = server.url("/m.gguf").toString()

    private fun body(bytes: ByteArray) = Buffer().write(bytes)

    @Test
    fun downloadsWithProgress() = runBlocking {
        server.enqueue(MockResponse().setBody(body(payload)))
        val dest = folder.newFile("m.gguf").also { it.delete() }
        var last = 0L to 0L
        downloadFile(url(), dest) { done, total -> last = done to total }
        assertArrayEquals(payload, dest.readBytes())
        assertEquals(payload.size.toLong() to payload.size.toLong(), last)
        assertFalse(java.io.File(dest.path + ".part").exists())
    }

    @Test
    fun resumesAPartialFile() = runBlocking {
        val dest = folder.newFile("m.gguf").also { it.delete() }
        java.io.File(dest.path + ".part").writeBytes(payload.copyOf(300_000))
        server.enqueue(MockResponse().setResponseCode(206).setBody(body(payload.copyOfRange(300_000, payload.size))))
        downloadFile(url(), dest)
        assertEquals("bytes=300000-", server.takeRequest().getHeader("Range"))
        assertArrayEquals(payload, dest.readBytes())
    }

    @Test
    fun serverWithoutRangeRestartsFromTheBeginning() = runBlocking {
        val dest = folder.newFile("m.gguf").also { it.delete() }
        java.io.File(dest.path + ".part").writeBytes(ByteArray(5000) { 7 })
        server.enqueue(MockResponse().setResponseCode(200).setBody(body(payload)))
        downloadFile(url(), dest)
        assertArrayEquals(payload, dest.readBytes())
    }

    @Test
    fun aCutOffDownloadNeverGetsTheRealName() {
        val dest = folder.newFile("m.gguf").also { it.delete() }
        server.enqueue(MockResponse().setBody(body(payload)).setSocketPolicy(SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY))
        assertThrows(DownloadException::class.java) { runBlocking { downloadFile(url(), dest) } }
        assertFalse(dest.exists())
    }

    @Test
    fun missingFileIsAClearError() {
        server.enqueue(MockResponse().setResponseCode(404))
        val error = assertThrows(DownloadException::class.java) { runBlocking { downloadFile(url(), folder.root.resolve("x.gguf")) } }
        assertTrue(error.message!!.contains("404"))
    }

    @Test
    fun cancelKeepsThePartialFileForLater() {
        val dest = folder.newFile("m.gguf").also { it.delete() }
        server.enqueue(MockResponse().setBody(body(payload)))
        assertThrows(CancellationException::class.java) {
            runBlocking {
                val job = kotlinx.coroutines.currentCoroutineContext()[kotlinx.coroutines.Job]!!
                downloadFile(url(), dest) { _, _ -> job.cancel() } // bricht nach dem ersten Stück ab
            }
        }
        assertFalse(dest.exists())
        assertTrue(java.io.File(dest.path + ".part").exists())
    }

    @Test
    fun catalogMatchesTheDesktopProgram() {
        assertEquals(listOf("translategemma-4b", "translategemma-12b"), ModelCatalog.all.map { it.id })
        assertEquals(listOf("translategemma-4b"), ModelCatalog.forPhone.map { it.id }) // 12B ist für das Handy zu groß
        ModelCatalog.all.forEach {
            assertTrue(it.url.startsWith("https://huggingface.co/") && it.filename in it.url)
            assertTrue(it.filename.endsWith(".gguf") && "translategemma" in it.filename)
        }
    }

    @Test
    fun freeSpaceCheckRefusesAHugeModel() {
        assertThrows(DownloadException::class.java) { checkFreeSpace(folder.root, Long.MAX_VALUE / 4) }
        checkFreeSpace(folder.root, 1)
    }

    @Test
    fun serverUrlIsForgiving() {
        assertEquals("http://192.168.0.10:1234", normalizeServerUrl("192.168.0.10:1234"))
        assertEquals("http://pc:1234", normalizeServerUrl("http://pc:1234/v1/"))
        assertEquals("https://server.example", normalizeServerUrl("  https://server.example/api/v1 "))
        assertEquals(DEFAULT_SERVER_URL, normalizeServerUrl(""))
        assertEquals("http://pc.local", normalizeServerUrl("pc.local"))
    }

    @Test
    fun oldIpAndPortBecomeTheServerUrl() {
        val config = Config(ip = "192.168.0.7", port = "4321").sanitized()
        assertEquals("http://192.168.0.7:4321", config.serverUrl)
        assertEquals("http://192.168.0.7:4321", config.baseUrl)
        assertEquals("" to "", config.ip to config.port)
        assertEquals("http://192.168.0.7:1234", Config(ip = "192.168.0.7", port = "").sanitized().serverUrl)
        assertNull(null) // Platzhalter, damit der Import genutzt bleibt
    }
}

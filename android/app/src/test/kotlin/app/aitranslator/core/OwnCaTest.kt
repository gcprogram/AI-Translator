package app.aitranslator.core

import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.net.InetAddress
import java.security.KeyStore
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLServerSocket

/**
 * Server mit eigener Zertifizierungsstelle (llm-server, `./llm.sh cert`): Der Client vertraut zusätzlich zum System der eingetragenen CA,
 * prüft die Adresse und erklärt Zertifikatsfehler (spiegelt tests/test_llm_tls.py). Testzertifikate: src/test/resources/tls.
 */
class OwnCaTest {
    private fun res(name: String) = javaClass.getResourceAsStream("/tls/$name")!!
    private val ca get() = res("ca.crt").readBytes().toString(Charsets.UTF_8)
    private val foreign get() = res("other-ca.crt").readBytes().toString(Charsets.UTF_8)
    private lateinit var server: SSLServerSocket
    private val port get() = server.localPort

    @Before
    fun start() {
        val keys = KeyStore.getInstance("PKCS12").apply { res("server.p12").use { load(it, "test".toCharArray()) } }
        val kmf = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm()).apply { init(keys, "test".toCharArray()) }
        val ctx = SSLContext.getInstance("TLS").apply { init(kmf.keyManagers, null, null) }
        server = ctx.serverSocketFactory.createServerSocket(0, 5, InetAddress.getByName("127.0.0.1")) as SSLServerSocket
        Thread {
            while (!server.isClosed) {
                try {
                    server.accept().use { sock ->
                        val input = sock.getInputStream().bufferedReader()
                        while (input.readLine().orEmpty().isNotEmpty()) { /* Kopfzeilen lesen */ }
                        val body = """{"data":[{"id":"m1"}]}"""
                        sock.getOutputStream().write(
                            ("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${body.length}\r\nConnection: close\r\n\r\n$body").toByteArray(),
                        )
                    }
                } catch (_: Exception) {
                    // Handshake abgelehnt (Test mit falscher CA) oder Server beendet
                }
            }
        }.apply { isDaemon = true }.start()
    }

    @After
    fun stop() = server.close()

    private fun models(pem: String, host: String = "127.0.0.1"): List<String> =
        runBlocking { LmStudioBackend("https://$host:$port", "t", serverClient(pem)).listModels() }

    private fun failure(pem: String, host: String = "127.0.0.1"): LlmException = try {
        models(pem, host); throw AssertionError("erwartet: LlmException")
    } catch (e: LlmException) {
        e
    }

    @Test
    fun serverWithOurCaIsTrusted() {
        assertEquals(listOf("m1"), models(ca))
    }

    @Test
    fun withoutOrWithAForeignCaTheMessageSaysWhatToDo() {
        for (pem in listOf("", foreign)) {
            val e = failure(pem)
            assertTrue(e.message, e.message.orEmpty().contains("nicht vertraut") && e.message.orEmpty().contains("llm-ca.crt"))
            assertFalse("ein neuer Versuch ändert am Zertifikat nichts", e.transient)
        }
    }

    @Test
    fun wrongAddressNamesLlmShCert() {
        val e = failure(ca, "localhost") // steht nicht im Zertifikat
        assertTrue(e.message, e.message.orEmpty().contains("gilt nicht für localhost") && e.message.orEmpty().contains("./llm.sh cert"))
    }

    @Test
    fun brokenCaTextIsRejectedWithAClearMessage() {
        assertTrue(failure("kein zertifikat").message.orEmpty().contains("kein Zertifikat"))
    }

    @Test
    fun caIsParsedAndFingerprintMatchesOpenSsl() {
        val certs = OwnCa.parse(ca)
        assertEquals(1, certs.size)
        assertEquals("89:E7:6C:BC:10:4A:04:61:D2:A4:E0:6D:2C:71:39:58:60:0C:2B:98:49:E6:A8:B0:53:66:87:49:D6:D0:C5:63", OwnCa.fingerprint(certs[0]))
        assertNotNull(OwnCa.describe(ca))
        assertTrue(OwnCa.parse("müll").isEmpty() && OwnCa.describe("") == null)
    }

    @Test
    fun configKeepsTheCaText() {
        assertEquals(ca.trim(), Config(caPem = "  $ca ").sanitized().caPem)
        assertEquals("", Config().sanitized().caPem)
    }

    /** Die eigene CA kommt zu den Zertifikaten des Systems dazu: öffentliche Anbieter bleiben mit eingetragener CA erreichbar. */
    @Test
    fun ownCaIsAddedToSystemCertificates() {
        val own = OwnCa.parse(ca)
        val issuers = OwnCa.trustManager(own).acceptedIssuers.map { it.subjectX500Principal }
        assertTrue(own.all { it.subjectX500Principal in issuers })
        assertTrue(issuers.size > own.size + 10)
    }
}

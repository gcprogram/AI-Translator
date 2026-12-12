package app.aitranslator.core

import okhttp3.OkHttpClient
import java.io.ByteArrayInputStream
import java.io.IOException
import java.net.Socket
import java.net.URI
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.CertificateExpiredException
import java.security.cert.CertificateFactory
import java.security.cert.CertificateNotYetValidException
import java.security.cert.X509Certificate
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLException
import javax.net.ssl.SSLEngine
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509ExtendedTrustManager

/**
 * Eigene Zertifizierungsstelle (CA) für einen Server im eigenen Netz (llm-server: `./llm.sh cert`, Datei llm-ca.crt).
 * Mit eingetragener CA vertraut der Client ihr ZUSÄTZLICH zu den Zertifikaten des Systems (nur in dieser App, nichts im
 * Zertifikatsspeicher des Handys); öffentliche Anbieter bleiben so erreichbar.
 * Name bzw. IP des Servers werden weiter geprüft. Ändert sich die IP, stellt der Server das Zertifikat mit derselben CA neu aus.
 */
object OwnCa {
    /** Alle Zertifikate in einem PEM-Text; leer, wenn er keines enthält. */
    fun parse(pem: String): List<X509Certificate> = try {
        CertificateFactory.getInstance("X.509").generateCertificates(ByteArrayInputStream(pem.trim().toByteArray()))
            .filterIsInstance<X509Certificate>()
    } catch (_: Exception) {
        emptyList()
    }

    /** SHA-256-Fingerabdruck (AB:CD:...), zum Vergleichen mit der Ausgabe von `./llm.sh cert`. */
    fun fingerprint(cert: X509Certificate): String =
        MessageDigest.getInstance("SHA-256").digest(cert.encoded).joinToString(":") { "%02X".format(it) }

    /** Kurzbeschreibung für die Anzeige: Name und Fingerabdruck der ersten CA; null bei leerem oder unlesbarem Text. */
    fun describe(pem: String): String? = parse(pem).firstOrNull()?.let { "${it.subjectX500Principal.name}\nSHA-256: ${fingerprint(it)}" }

    /** Der Builder vertraut dem System und der CA aus [pem]; bei leerem Text bleibt er unverändert (nur Zertifikate des Systems). */
    fun apply(builder: OkHttpClient.Builder, pem: String): OkHttpClient.Builder {
        if (pem.isBlank()) return builder
        val certs = parse(pem)
        if (certs.isEmpty()) throw LlmException("Die CA-Datei enthält kein Zertifikat. Gebraucht wird llm-ca.crt vom Server (./llm.sh cert).")
        val manager = trustManager(certs)
        val context = SSLContext.getInstance("TLS").apply { init(null, arrayOf(manager), null) }
        return builder.sslSocketFactory(context.socketFactory, manager)
    }

    fun client(base: OkHttpClient, pem: String): OkHttpClient = if (pem.isBlank()) base else apply(base.newBuilder(), pem).build()

    /**
     * Vertraut den Zertifikaten des Systems UND der eigenen CA aus [certs]. So bleiben öffentliche Anbieter (Anthropic, OpenAI …)
     * mit eingetragener CA erreichbar. Geprüft wird zuerst der passende Speicher (eigene CA, wenn sie die Kette ausgestellt hat),
     * dann der andere; schlagen beide fehl, gilt die Fehlermeldung des passenden. Name bzw. IP prüft die Verbindung weiter.
     */
    fun trustManager(certs: List<X509Certificate>): X509ExtendedTrustManager {
        val store = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
            load(null, null)
            certs.forEachIndexed { i, c -> setCertificateEntry("ca$i", c) }
        }
        val own = managerFor(store)
        val system = managerFor(null)
        val ownNames = certs.map { it.subjectX500Principal }.toSet()
        fun check(chain: Array<X509Certificate>, call: (X509ExtendedTrustManager) -> Unit) {
            val ownFirst = chain.any { it.issuerX500Principal in ownNames || it.subjectX500Principal in ownNames }
            val (first, second) = if (ownFirst) own to system else system to own
            try {
                call(first)
            } catch (e: CertificateException) {
                try { call(second) } catch (_: CertificateException) { throw e }
            }
        }
        return object : X509ExtendedTrustManager() {
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) = system.checkClientTrusted(chain, authType)
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String, socket: Socket?) =
                system.checkClientTrusted(chain, authType, socket)
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String, engine: SSLEngine?) =
                system.checkClientTrusted(chain, authType, engine)
            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) =
                check(chain) { it.checkServerTrusted(chain, authType) }
            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String, socket: Socket?) =
                check(chain) { it.checkServerTrusted(chain, authType, socket) }
            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String, engine: SSLEngine?) =
                check(chain) { it.checkServerTrusted(chain, authType, engine) }
            override fun getAcceptedIssuers(): Array<X509Certificate> = system.acceptedIssuers + own.acceptedIssuers
        }
    }

    /** Trust-Manager für [store]; null = Zertifikate des Systems. */
    private fun managerFor(store: KeyStore?): X509ExtendedTrustManager =
        TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm()).apply { init(store) }
            .trustManagers.filterIsInstance<X509ExtendedTrustManager>().first()

    /** Verständliche Meldung, wenn die Ursache ein Zertifikatsproblem ist; sonst null (dann gilt die allgemeine Meldung). */
    fun explain(e: IOException, url: String): String? {
        val chain = generateSequence<Throwable>(e) { it.cause }.toList()
        if (chain.none { it is SSLException || it is CertificateException }) return null
        val host = runCatching { URI(url).host }.getOrNull() ?: url
        val text = chain.joinToString(" | ") { it.message.orEmpty() }
        return when {
            chain.any { it is CertificateExpiredException || it is CertificateNotYetValidException } ->
                "Das Zertifikat des Servers ist abgelaufen oder noch nicht gültig. Uhrzeit prüfen, sonst auf dem Server ./llm.sh cert ausführen."
            "not verified" in text || "No subject alternative" in text || "No name matching" in text || "doesn't match" in text ->
                "Das Zertifikat des Servers gilt nicht für $host. Hat sich die IP des Servers geändert? Auf dem Server ./llm.sh cert ausführen; " +
                    "die CA-Datei hier bleibt gültig."
            chain.any { it is CertificateException } || "Trust anchor" in text || "PKIX" in text ->
                "Dem Zertifikat von $host wird nicht vertraut. In den Einstellungen die CA-Datei des Servers (llm-ca.crt, ./llm.sh cert) eintragen."
            else -> null
        }
    }
}

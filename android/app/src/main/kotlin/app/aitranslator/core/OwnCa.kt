package app.aitranslator.core

import okhttp3.OkHttpClient
import java.io.ByteArrayInputStream
import java.io.IOException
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
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/**
 * Eigene Zertifizierungsstelle (CA) für einen Server im eigenen Netz (llm-server: `./llm.sh cert`, Datei llm-ca.crt).
 * Mit eingetragener CA vertraut der Client NUR ihr (und nur für diese Verbindung, nichts im Zertifikatsspeicher des Handys);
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

    /** Der Builder vertraut nur der CA aus [pem]; bei leerem Text bleibt er unverändert (Zertifikate des Systems). */
    fun apply(builder: OkHttpClient.Builder, pem: String): OkHttpClient.Builder {
        if (pem.isBlank()) return builder
        val certs = parse(pem)
        if (certs.isEmpty()) throw LlmException("Die CA-Datei enthält kein Zertifikat. Gebraucht wird llm-ca.crt vom Server (./llm.sh cert).")
        val store = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
            load(null, null)
            certs.forEachIndexed { i, c -> setCertificateEntry("ca$i", c) }
        }
        val factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm()).apply { init(store) }
        val manager = factory.trustManagers.filterIsInstance<X509TrustManager>().first()
        val context = SSLContext.getInstance("TLS").apply { init(null, arrayOf(manager), null) }
        return builder.sslSocketFactory(context.socketFactory, manager)
    }

    fun client(base: OkHttpClient, pem: String): OkHttpClient = if (pem.isBlank()) base else apply(base.newBuilder(), pem).build()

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

package app.aitranslator.core

import java.io.File
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.util.concurrent.TimeUnit
import kotlin.coroutines.coroutineContext

/** Modelle, die die App selbst herunterlädt (Hugging Face, GGUF). Dieselbe Liste wie im PC-Programm (translator/catalog.py). */
data class ModelEntry(
    val id: String,
    val title: String,
    /** Kurzbeschreibung (die Oberfläche zeigt sie unverändert). */
    val note: String,
    val filename: String,
    val url: String,
    /** Ungefähre Größe: für die Platzprüfung und den Fortschritt; geprüft wird gegen die Größe, die der Server meldet. */
    val bytes: Long,
    /** Läuft das Modell auf einem Handy? (12 GB Arbeitsspeicher reichen für 12B nicht.) */
    val onPhone: Boolean,
)

object ModelCatalog {
    private const val MB = 1_000_000L

    private fun hf(repo: String, file: String) = "https://huggingface.co/$repo/resolve/main/$file?download=true"

    val all = listOf(
        ModelEntry(
            "translategemma-4b", "TranslateGemma 4B",
            "Googles Übersetzungsmodell (55 Sprachen). Braucht rund 3 GB Arbeitsspeicher, am Handy etwa 4 Zeichen pro Sekunde.",
            "translategemma-4b-it.Q4_K_S.gguf", hf("mradermacher/translategemma-4b-it-GGUF", "translategemma-4b-it.Q4_K_S.gguf"),
            2378 * MB, onPhone = true,
        ),
        ModelEntry(
            "translategemma-12b", "TranslateGemma 12B",
            "Dasselbe Modell in groß: übersetzt besser, braucht aber 16 GB Arbeitsspeicher und ist etwa dreimal langsamer. Nur für den PC.",
            "translategemma-12b-it.Q4_K_S.gguf", hf("mradermacher/translategemma-12b-it-GGUF", "translategemma-12b-it.Q4_K_S.gguf"),
            6935 * MB, onPhone = false,
        ),
    )

    val forPhone: List<ModelEntry> get() = all.filter { it.onPhone }
}

/** Download fehlgeschlagen; der Text ist für den Benutzer bestimmt. */
class DownloadException(message: String, cause: Throwable? = null) : IOException(message, cause)

/** Reserve, die nach dem Download noch frei sein soll. */
const val DOWNLOAD_RESERVE_BYTES = 500_000_000L

fun checkFreeSpace(dir: File, needed: Long) {
    dir.mkdirs()
    val free = dir.usableSpace
    if (free < needed + DOWNLOAD_RESERVE_BYTES) {
        throw DownloadException("Zu wenig Speicherplatz: %.1f GB nötig, %.1f GB frei.".format(needed / 1e9, free / 1e9))
    }
}

/**
 * Lädt [url] nach [dest]. Geschrieben wird in `<dest>.part`; erst die vollständige Datei bekommt ihren Namen, ein Abbruch
 * hinterlässt die Teildatei, und der nächste Aufruf setzt dort fort (Range). Abbrechen = Coroutine abbrechen.
 * [sizeHint] (0 = unbekannt) dient nur dem Fortschritt; geprüft wird gegen die Größe, die der Server meldet.
 */
suspend fun downloadFile(
    url: String, dest: File, sizeHint: Long = 0,
    client: OkHttpClient = OkHttpClient.Builder().connectTimeout(15, TimeUnit.SECONDS).readTimeout(60, TimeUnit.SECONDS).build(),
    onProgress: (done: Long, total: Long) -> Unit = { _, _ -> },
): File = withContext(Dispatchers.IO) {
    dest.parentFile?.mkdirs()
    val part = File(dest.path + ".part")
    var done = if (part.exists()) part.length() else 0L
    val request = Request.Builder().url(url).header("User-Agent", "AI-Translator")
        .apply { if (done > 0) header("Range", "bytes=$done-") }.build()
    try {
        client.newCall(request).execute().use { response ->
            if (response.code == 416) { // die Teildatei ist schon alles (oder größer): neu anfangen
                part.delete()
                return@withContext downloadFile(url, dest, sizeHint, client, onProgress)
            }
            if (response.code != 200 && response.code != 206) throw DownloadException("Download fehlgeschlagen (${response.code}): $url")
            if (response.code == 200) done = 0 // der Server kennt Range nicht: von vorn
            val length = response.body?.contentLength() ?: -1L
            val serverTotal = if (length > 0) done + length else 0L
            val total = if (serverTotal > 0) serverTotal else sizeHint
            val body = response.body ?: throw DownloadException("Leere Antwort vom Server.")
            java.io.FileOutputStream(part, response.code == 206).use { out ->
                val buffer = ByteArray(256 * 1024)
                body.byteStream().use { input ->
                    while (true) {
                        coroutineContext.ensureActive()
                        val n = input.read(buffer)
                        if (n < 0) break
                        out.write(buffer, 0, n)
                        done += n
                        onProgress(done, total)
                    }
                }
            }
            if (serverTotal > 0 && part.length() != serverTotal) {
                part.delete()
                throw DownloadException("Die Datei ist unvollständig (${part.length()} statt $serverTotal Bytes). Bitte erneut laden.")
            }
        }
    } catch (e: DownloadException) {
        throw e
    } catch (e: IOException) {
        throw DownloadException("Verbindung abgebrochen: ${e.message}. „Laden“ setzt den Download fort.", e)
    }
    if (dest.exists()) dest.delete()
    if (!part.renameTo(dest)) throw DownloadException("Die Datei lässt sich nicht speichern: ${dest.name}")
    dest
}

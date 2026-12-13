package app.aitranslator.core

import kotlinx.coroutines.CancellationException

/**
 * Stapelübersetzung: eine Datei oder alle lesbaren Dokumente eines Ordners nacheinander übersetzen und speichern, ohne Eingriff
 * je Datei. 1:1 wie `translator/batch.py` im AI-Translator (Tests `BatchTest` ↔ `tests/test_batch.py`). Dateien sind hier Pfade
 * relativ zur gewählten Quelle mit „/“ („unter/b.txt“); Lesen und Schreiben übernimmt der Aufrufer (Android: Storage Access Framework).
 *
 * Festlegungen: Zieldatei „Name (de).docx“; Ordner: Unterordner gespiegelt; vorhandene Ziele bleiben ohne `overwrite` stehen;
 * Dateien, deren Name schon auf „(de)“ endet, gelten als Übersetzung; Dokumente ohne Text oder schon in der Zielsprache werden mit
 * Hinweis übersprungen (keine OCR-Rückfrage); Glossar nur das gespeicherte; ein Fehler hält den Lauf nicht an, ein nach allen
 * Wiederholungen nicht erreichbarer Server schon.
 */
object Batch {
    val TARGET_EXTENSIONS = listOf("txt", "md", "docx", "pdf", "epub")
    const val MAX_NOTES_PER_FILE = 20

    /** „ (de)“: hängt an den Dateinamen der Übersetzung. */
    fun languageSuffix(language: String): String = " (${Languages.normalizeCode(language)})"

    private fun stem(path: String): String = path.substringAfterLast('/').let { name ->
        if ('.' in name.drop(1)) name.substringBeforeLast('.') else name
    }

    private fun extension(path: String): String = path.substringAfterLast('/').let { name ->
        if ('.' in name.drop(1)) name.substringAfterLast('.').lowercase() else ""
    }

    /** Endet der Name auf „(de)“, ist die Datei vermutlich eine frühere Übersetzung. */
    fun isTranslationName(path: String, language: String): Boolean =
        stem(path).lowercase().endsWith(languageSuffix(language).lowercase())

    /** Name des Zielordners für einen Quellordner: „Ordner (de)“. */
    fun defaultFolderName(folderName: String, language: String): String = folderName + languageSuffix(language)

    /**
     * Alle lesbaren Dokumente aus [paths] (relativ, mit „/“), sortiert. Ausgelassen werden versteckte Dateien und Ordner
     * (Punkt am Anfang), Word-Sperrdateien (`~$…`), Dateien in Unterordnern ohne [recursive] und alles unter [exclude]
     * (der Zielordner, falls er in der Quelle liegt).
     */
    fun findDocuments(paths: List<String>, supported: Collection<String>, recursive: Boolean = true, exclude: String? = null): List<String> {
        val types = supported.map { it.lowercase().removePrefix(".") }.toSet()
        val prefix = exclude?.trim('/')?.lowercase()?.let { "$it/" }
        return paths.filter { path ->
            val parts = path.split('/')
            extension(path) in types &&
                (recursive || parts.size == 1) &&
                parts.none { it.startsWith(".") } && !parts.last().startsWith("~$") &&
                (prefix == null || !path.lowercase().startsWith(prefix))
        }.sortedWith { a, b ->
            val x = a.lowercase().split('/')
            val y = b.lowercase().split('/')
            x.zip(y).map { (p, q) -> p.compareTo(q) }.firstOrNull { it != 0 } ?: x.size.compareTo(y.size)
        }
    }

    /**
     * (Quelle, Ziel) je Dokument, Unterordner gespiegelt, Ziel „Name (de).ext“. Ergäben zwei Quellen dieselbe Zieldatei
     * („a.md“ und „a.html“), bekommt die spätere die alte Endung in den Namen: „a (html) (de).docx“.
     */
    fun planTargets(files: List<String>, extension: String, language: String): List<Pair<String, String>> {
        val ext = "." + extension.lowercase().removePrefix(".")
        val suffix = languageSuffix(language)
        val taken = mutableSetOf<String>()
        return files.map { source ->
            val folder = source.substringBeforeLast('/', "").let { if (it.isEmpty()) "" else "$it/" }
            var target = folder + stem(source) + suffix + ext
            if (target.lowercase() in taken) target = folder + stem(source) + " (${extension(source)})" + suffix + ext
            taken += target.lowercase()
            source to target
        }
    }
}

/** Das Dokument wird nicht übersetzt; [message] ist der Grund für den Bericht. */
class SkipDocumentException(message: String) : Exception(message)

class DocumentTranslation(val text: String, val language: String, val images: ImageCollector, val notes: List<String>)

class BatchResult {
    val translated = mutableListOf<Pair<String, String>>()
    val skipped = mutableListOf<Pair<String, String>>()
    val errors = mutableListOf<Pair<String, String>>()
    val notes = mutableListOf<Pair<String, List<String>>>()
    var cancelled = false
    /** Beim Abbrechen halb übersetzt, nicht gespeichert. */
    var unfinished: String? = null
    /** Grund, wenn der Lauf vorzeitig endete (Server nicht erreichbar). */
    var stopped = ""

    /** Zusammenfassung: Zahlen, danach Fehler, Hinweise je Datei und Übersprungenes (Text wie im AI-Translator). */
    fun report(): String {
        val end = if (cancelled) " – abgebrochen." else if (stopped.isNotEmpty()) " – angehalten." else "."
        val lines = mutableListOf("${translated.size} übersetzt, ${skipped.size} übersprungen, ${errors.size} Fehler$end")
        if (stopped.isNotEmpty()) lines += "Lauf angehalten: $stopped"
        unfinished?.let { lines += "Nicht fertig (nicht gespeichert): $it" }
        if (errors.isNotEmpty()) lines += listOf("", "Fehler:") + errors.map { (p, reason) -> "  $p: $reason" }
        if (notes.isNotEmpty()) {
            lines += listOf("", "Hinweise (bitte prüfen):")
            for ((p, list) in notes) {
                lines += "  $p:"
                lines += list.take(Batch.MAX_NOTES_PER_FILE).map { "    $it" }
                if (list.size > Batch.MAX_NOTES_PER_FILE) lines += "    … und ${list.size - Batch.MAX_NOTES_PER_FILE} weitere"
            }
        }
        if (skipped.isNotEmpty()) lines += listOf("", "Übersprungen:") + skipped.map { (p, reason) -> "  $p: $reason" }
        return lines.joinToString("\n")
    }
}

/**
 * Übersetzt einen gelesenen Text mit der normalen Pipeline (Spracherkennung, Glossar, Kontext, Prüfen und Reparieren, Bilder).
 * Wirft [SkipDocumentException], wenn es nichts zu übersetzen gibt. [onChunk] (fertig, gesamt) nach jedem Abschnitt.
 */
suspend fun translateDocument(
    text: String, images: ImageCollector, config: Config, glossary: Map<String, String>,
    makePipeline: (Config) -> TranslationPipeline, onChunk: ((Int, Int) -> Unit)? = null,
): DocumentTranslation {
    try {
        LanguageDetector.checkHasText(text)
    } catch (e: IllegalStateException) { // kein Text
        throw SkipDocumentException("kein lesbarer Text (gescannt? → einzeln mit Texterkennung übersetzen)")
    }
    val source = try {
        LanguageDetector.resolveSource(text, config.langSource, config.langTarget, config.detectLanguage)
    } catch (e: IllegalStateException) { // schon in der Zielsprache
        throw SkipDocumentException("schon in der Zielsprache (${Languages.displayName(config.langTarget)})")
    }
    val run = config.copy(langSource = source)
    val chunks = splitIntoChunks(text, run.maxChunkChars)
    val parts = mutableListOf<String>()
    val notes = mutableListOf<String>()
    var done = 0
    makePipeline(run).translate(chunks, glossary).collect { result ->
        parts += result.translation
        notes += result.warnings.filter(::isOpenNote).map { "Abschnitt ${result.index}: $it" }
        onChunk?.invoke(++done, chunks.size)
    }
    if (images.failed.isNotEmpty()) notes += "${images.failed.size} Bild(er) aus dem Original nicht ladbar, fehlen"
    return DocumentTranslation(parts.joinToString("\n\n"), source, images, notes)
}

/**
 * Übersetzt die Dokumente aus [plan] (Quelle, Ziel) nacheinander. [read] liefert Text und Bilder einer Quelle, [write] speichert
 * eine Übersetzung, [targetExists] fragt nach einer vorhandenen Zieldatei. [fromFolder]: Quelle ist ein Ordner (dann gelten
 * Dateien „… (de)“ als frühere Übersetzungen). [onProgress] (nr, anzahl, datei) vor jeder Datei und am Ende (nr = anzahl).
 *
 * Abbrechen über die Coroutine: der Bericht kommt trotzdem zurück (`cancelled`, die halbe Datei in `unfinished`). Danach ist die
 * Coroutine abgebrochen; der Aufrufer darf nur noch ohne Unterbrechung (oder in `NonCancellable`) weiterarbeiten.
 */
suspend fun runBatch(
    plan: List<Pair<String, String>>, config: Config, glossary: Map<String, String>,
    makePipeline: (Config) -> TranslationPipeline,
    read: suspend (String) -> Pair<String, ImageCollector>,
    write: suspend (String, DocumentTranslation) -> Unit,
    targetExists: suspend (String) -> Boolean,
    fromFolder: Boolean = true, overwrite: Boolean = false,
    onProgress: ((Int, Int, String) -> Unit)? = null, onChunk: ((Int, Int) -> Unit)? = null,
): BatchResult {
    val result = BatchResult()
    for ((index, entry) in plan.withIndex()) {
        val (path, target) = entry
        onProgress?.invoke(index, plan.size, path)
        if (fromFolder && Batch.isTranslationName(path, config.langTarget)) {
            result.skipped += path to "ist schon eine Übersetzung (Name endet auf „${Batch.languageSuffix(config.langTarget).trim()}“)"
            continue
        }
        if (target.equals(path, ignoreCase = true)) {
            result.skipped += path to "Quelle und Ziel sind dieselbe Datei"
            continue
        }
        try {
            if (targetExists(target) && !overwrite) {
                result.skipped += path to "Zieldatei vorhanden"
                continue
            }
            val (text, images) = read(path)
            val doc = translateDocument(text, images, config, glossary, makePipeline, onChunk)
            write(target, doc)
            result.translated += path to target
            if (doc.notes.isNotEmpty()) result.notes += path to doc.notes
        } catch (e: CancellationException) {
            result.cancelled = true
            result.unfinished = path
            return result
        } catch (e: SkipDocumentException) {
            result.skipped += path to (e.message ?: "")
        } catch (e: LlmException) {
            result.errors += path to (e.message ?: e.toString())
            if (e.transient) { // Server weg: die übrigen Dateien hätten dasselbe Schicksal
                result.stopped = "Server nicht erreichbar"
                return result
            }
        } catch (e: Exception) { // jede Datei für sich: ein kaputtes PDF hält die übrigen nicht auf
            result.errors += path to (e.message ?: e.javaClass.simpleName)
        }
    }
    onProgress?.invoke(plan.size, plan.size, "")
    return result
}

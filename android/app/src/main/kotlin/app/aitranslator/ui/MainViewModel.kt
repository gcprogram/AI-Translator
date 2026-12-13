package app.aitranslator.ui

import android.app.Application
import android.net.Uri
import android.graphics.BitmapFactory
import android.provider.OpenableColumns
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import app.aitranslator.core.BACKEND_DEVICE
import app.aitranslator.core.Chunk
import app.aitranslator.core.ModelEntry
import app.aitranslator.core.checkFreeSpace
import app.aitranslator.core.downloadFile
import app.aitranslator.core.normalizeServerUrl
import app.aitranslator.core.serverClient
import app.aitranslator.TranslationService
import app.aitranslator.core.CONNECTION_RETRY_DELAYS_MS
import app.aitranslator.core.Config
import app.aitranslator.core.Context
import app.aitranslator.core.GlossaryReview
import app.aitranslator.core.ImageCollector
import app.aitranslator.core.LanguageDetector
import app.aitranslator.core.etaText
import app.aitranslator.core.LmStudioBackend
import app.aitranslator.core.Languages
import app.aitranslator.core.TranslationPipeline
import app.aitranslator.core.Batch
import app.aitranslator.core.runBatch
import app.aitranslator.core.dropLegacyNotes
import app.aitranslator.core.isOpenNote
import app.aitranslator.core.translationProblems
import app.aitranslator.io.TreeFiles
import app.aitranslator.core.buildContext
import app.aitranslator.core.parseGlossary
import app.aitranslator.core.splitIntoChunks
import app.aitranslator.ondevice.OnDeviceBackend
import app.aitranslator.ondevice.OnDeviceEngine
import app.aitranslator.data.ChunkData
import app.aitranslator.data.ConfigStore
import app.aitranslator.data.GlossaryStore
import app.aitranslator.data.ImageStore
import app.aitranslator.data.SectionData
import app.aitranslator.data.SessionData
import app.aitranslator.data.SessionStore
import app.aitranslator.io.DocumentReader
import app.aitranslator.io.ExportFormat
import app.aitranslator.io.Exporters
import app.aitranslator.core.OcrLanguages
import app.aitranslator.core.OcrLayout
import app.aitranslator.core.OcrProblem
import app.aitranslator.core.OcrWordLists
import app.aitranslator.core.PageLine
import app.aitranslator.core.PageView
import app.aitranslator.core.WordChecker
import app.aitranslator.core.imageIds
import app.aitranslator.ocr.OcrCancelled
import app.aitranslator.ocr.OcrDocuments
import app.aitranslator.ocr.OcrEngine
import app.aitranslator.ocr.OcrResult
import app.aitranslator.ocr.PdfPages
import android.provider.DocumentsContract
import kotlinx.coroutines.isActive
import kotlin.coroutines.coroutineContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/** Ein Abschnitt in der Oberfläche. [live] = wird gerade übersetzt und ist noch nicht bearbeitbar. */
data class SectionUi(
    val index: Int,
    val source: String,
    val translation: String,
    val warnings: List<String> = emptyList(),
    val live: Boolean = false,
)

data class UiState(
    val config: Config = Config(),
    val documentName: String = "",
    val sections: List<SectionUi> = emptyList(),
    val total: Int = 0,
    val running: Boolean = false,
    val status: String = "Bereit",
    val progress: Float = 0f,
    /** Es gibt eine Übersetzung, die noch nicht exportiert wurde. */
    val dirty: Boolean = false,
    /** Glossar-Vorschlag der KI, den der Benutzer prüfen soll (nur Chat-Modelle). */
    val glossaryReview: Map<String, String>? = null,
    val modelsLoading: Boolean = false,
    /** Einmalige Meldung für die Snackbar. */
    val message: String? = null,
    /** Noch nicht übersetzte Abschnitte (nach Abbruch, Fehler oder Neustart): lassen sich fortsetzen. */
    val pending: List<Chunk> = emptyList(),
    /** Letzter Fehler im Wortlaut; bleibt stehen (und gespeichert), bis fortgesetzt oder neu begonnen wird. */
    val error: String? = null,
    /** Läuft gerade ein Modell-Download? */
    val download: DownloadUi? = null,
    /** Zählt hoch, wenn sich die Modelldateien auf dem Gerät ändern (Liste in den Einstellungen neu lesen). */
    val modelsVersion: Int = 0,
    /** Bildschirm „Texterkennung“. */
    val ocr: OcrUi = OcrUi(),
    /** Rückfrage während des Übersetzens: Dokument ohne Text mit Texterkennung lesen? */
    val ocrQuestion: String? = null,
    /** Zählt hoch, wenn sich die Sprachdateien der Texterkennung ändern. */
    val ocrVersion: Int = 0,
    /** Zählt hoch, wenn ein Übersetzungslauf nach der Texterkennung zum Prüfen in den OCR-Bildschirm wechseln soll. */
    val ocrReview: Int = 0,
    /** Stellen mit offenem Hinweis im Export als „[PRÜFEN …]“ markieren. */
    val markSuspect: Boolean = true,
    /** Bildschirm „Stapel übersetzen“. */
    val batch: BatchUi = BatchUi(),
)

/** Stapelübersetzung: Quellordner oder Dateien, Zielordner (ohne Wahl beim Ordner der Unterordner „Ordner (de)“ darin), Format, Bericht. */
data class BatchUi(
    val folder: Uri? = null,
    val folderName: String = "",
    val files: List<Uri> = emptyList(),
    val target: Uri? = null,
    val targetName: String = "",
    val format: ExportFormat = ExportFormat.DOCX,
    val recursive: Boolean = true,
    val overwrite: Boolean = false,
    val report: String = "",
)

/** Ergebnis der Texterkennung (im Bildschirm korrigierbar). */
data class OcrUi(
    val text: String = "",
    val sourceName: String = "",
    val pages: Int = 0,
    val language: String? = null,
    val info: String = "",
    /** Prüfschritt: unbekannte Wörter im Text, geschätzte Qualität, gezeigte Seite und die umrahmte Zeile darauf. */
    val problems: List<OcrProblem> = emptyList(),
    val quality: String = "",
    val views: Int = 0,
    val page: Int = 0,
    val mark: PageLine? = null,
    /** Für die erkannte Sprache gibt es eine Wörterliste, sie ist aber nicht geladen (Knopf „Wörterliste laden“). */
    val wordsMissing: Boolean = false,
)

data class DownloadUi(val id: String, val title: String, val done: Long, val total: Long)

class MainViewModel(application: Application) : AndroidViewModel(application) {
    private val configStore = ConfigStore(application)
    val glossaries = GlossaryStore(File(application.filesDir, "glossaries"))
    private val sessionStore = SessionStore(File(application.filesDir, "session.json"))
    private val images = ImageStore(File(application.filesDir, "images"))

    private val _state = MutableStateFlow(UiState(config = configStore.load()))
    val state: StateFlow<UiState> = _state

    private var job: Job? = null
    private var saveJob: Job? = null
    private var reviewReply: CompletableDeferred<Map<String, String>>? = null
    private var ocrReply: CompletableDeferred<Boolean>? = null
    /** Bilder des Texterkennungs-Ergebnisses (ausgeschnittene Abbildungen). */
    private var ocrImages = ImageCollector()
    /** Seitenbilder und Zeilen der letzten Erkennung (Prüfansicht) und das Wörterbuch für die Markierungen. */
    private var ocrViews: List<PageView> = emptyList()
    private var checker = WordChecker(emptyList())
    private var checkJob: Job? = null

    // Restzeit-Schätzung: bisheriges Tempo (Zeichen pro Zeit) auf den Rest hochgerechnet
    private var etaStartNanos = 0L
    private var etaTotalChars = 0L
    private var etaDoneChars = 0L

    @Volatile
    private var etaSuffix = ""

    init {
        sessionStore.load()?.takeIf { it.sections.isNotEmpty() || it.pending.isNotEmpty() }?.let { session ->
            val total = session.total.takeIf { it > 0 } ?: (session.sections.size + session.pending.size)
            _state.update {
                it.copy(
                    documentName = session.documentName,
                    sections = session.sections.map { s -> SectionUi(s.index, s.source, s.translation, s.warnings) },
                    pending = session.pending.map { c -> Chunk(c.index, c.text) },
                    total = total,
                    progress = session.sections.size.toFloat() / total.coerceAtLeast(1),
                    dirty = true,
                    error = session.error.ifEmpty { null },
                    status = "Letzte Sitzung wiederhergestellt",
                )
            }
        }
    }

    // --- Einstellungen -----------------------------------------------------------------------

    fun saveConfig(config: Config) {
        val clean = config.sanitized()
        configStore.save(clean)
        _state.update { it.copy(config = clean) }
    }

    fun setLanguages(source: String, target: String) = saveConfig(_state.value.config.copy(langSource = source, langTarget = target))

    fun loadModels(url: String, apiKey: String, caPem: String = "") {
        _state.update { it.copy(modelsLoading = true, status = "Lade Modellliste…") }
        viewModelScope.launch {
            try {
                val models = LmStudioBackend(normalizeServerUrl(url), apiKey, serverClient(caPem)).listModels()
                val current = _state.value.config
                saveConfig(current.copy(models = models, model = current.model.ifEmpty { models.firstOrNull().orEmpty() }))
                _state.update { it.copy(status = "${models.size} Modelle geladen") }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(message = "Modelle laden fehlgeschlagen: ${e.message}") }
            } finally {
                _state.update { it.copy(modelsLoading = false) }
            }
        }
    }

    // --- Modelle auf dem Gerät ----------------------------------------------------------------------

    private var downloadJob: Job? = null

    /** Ordner der heruntergeladenen Modelle (app-eigener Speicher, keine Berechtigung nötig, wird mit der App gelöscht). */
    fun modelsDir(): File = getApplication<Application>().getExternalFilesDir("models") ?: File(getApplication<Application>().filesDir, "models")

    fun localModels(): List<File> = modelsDir().listFiles { f -> f.name.endsWith(".gguf") && "mmproj" !in f.name.lowercase() }.orEmpty().sortedBy { it.name }

    fun hasPartialDownload(entry: ModelEntry): Boolean = File(modelsDir(), entry.filename + ".part").exists()

    /** Lädt ein Modell aus dem Katalog; danach wird es gleich als Modell auf dem Gerät gewählt. */
    fun downloadModel(entry: ModelEntry) {
        val s = _state.value
        if (s.running || s.download != null) return
        val dest = File(modelsDir(), entry.filename)
        downloadJob = viewModelScope.launch {
            _state.update { it.copy(download = DownloadUi(entry.id, entry.title, 0, entry.bytes)) }
            TranslationService.start(getApplication()) // Vordergrunddienst: der Download läuft auch bei gesperrtem Bildschirm weiter
            try {
                checkFreeSpace(modelsDir(), entry.bytes)
                var lastPercent = -1
                downloadFile(entry.url, dest, entry.bytes) { done, total ->
                    _state.update { it.copy(download = DownloadUi(entry.id, entry.title, done, total)) }
                    val percent = if (total > 0) (done * 100 / total).toInt() else -1
                    if (percent != lastPercent) {
                        lastPercent = percent
                        TranslationService.update(getApplication(), "${entry.title}: Download", percent.takeIf { it >= 0 })
                    }
                }
                chooseDeviceModel(dest)
                _state.update { it.copy(message = "${entry.title} ist geladen und als Modell auf dem Gerät gewählt.") }
            } catch (e: CancellationException) {
                _state.update { it.copy(message = "Download abgebrochen. „Fortsetzen“ macht später dort weiter.") }
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(message = e.message ?: e.toString()) }
            } finally {
                TranslationService.stop(getApplication())
                _state.update { it.copy(download = null, modelsVersion = it.modelsVersion + 1) }
            }
        }
    }

    fun cancelDownload() {
        downloadJob?.cancel()
    }

    /** Wählt eine heruntergeladene Datei als Modell auf dem Gerät (und schaltet auf „Modell auf dem Gerät“). */
    fun chooseDeviceModel(file: File) {
        saveConfig(_state.value.config.copy(backend = BACKEND_DEVICE, deviceModelUri = Uri.fromFile(file).toString(), deviceModelName = file.name))
    }

    fun deleteModel(file: File) {
        if (_state.value.download != null) return
        val config = _state.value.config
        if (config.deviceModelUri == Uri.fromFile(file).toString()) saveConfig(config.copy(deviceModelUri = "", deviceModelName = ""))
        file.delete()
        File(file.path + ".part").delete()
        _state.update { it.copy(modelsVersion = it.modelsVersion + 1) }
    }

    fun showMessage(text: String) = _state.update { it.copy(message = text) }

    fun consumeMessage() = _state.update { it.copy(message = null) }

    // --- Übersetzung -------------------------------------------------------------------------

    fun translateDocument(uri: Uri) {
        if (_state.value.running) return
        if (_state.value.download != null) {
            _state.update { it.copy(message = "Es läuft gerade ein Download. Bitte warten oder ihn in den Einstellungen abbrechen.") }
            return
        }
        val config = _state.value.config
        if (!config.isConfigured) {
            _state.update { it.copy(message = "Bitte zuerst in den Einstellungen ein Modell wählen.") }
            return
        }
        job = viewModelScope.launch { runDocument(uri, config) }
    }

    fun cancel() {
        job?.cancel()
    }

    /** Neue Pipeline; bei einer Verbindungsstörung wird der halb angezeigte Text des Abschnitts zurückgesetzt. */
    private fun newPipeline(config: Config) = TranslationPipeline(
        if (config.isOnDevice) OnDeviceBackend(getApplication(), Uri.parse(config.deviceModelUri))
        else LmStudioBackend(config.baseUrl, config.apiKey, serverClient(config.caPem)),
        config,
        onRetry = { attempt, reason ->
            _state.update { s ->
                s.copy(
                    status = "Verbindung gestört (Wiederholung $attempt/${CONNECTION_RETRY_DELAYS_MS.size}): $reason",
                    sections = s.sections.map { if (it.live) it.copy(translation = "") else it },
                )
            }
        },
    )

    /** Führt einen Übersetzungslauf aus und sorgt für Statusanzeige, Fehlertext, Sicherung und Aufräumen. */
    private suspend fun guarded(startStatus: String, doneStatus: (() -> String)? = null, block: suspend () -> Unit) {
        _state.update { it.copy(running = true, status = startStatus, error = null) }
        TranslationService.start(getApplication()) // Vordergrunddienst: läuft auch bei gesperrtem Bildschirm weiter
        try {
            block()
            _state.update { it.copy(status = doneStatus?.invoke() ?: "Übersetzung abgeschlossen.$imageNote") }
            imageNote = ""
        } catch (e: CancellationException) {
            markLiveIncomplete("unvollständig (abgebrochen)")
            _state.update { it.copy(status = "Abgebrochen.") }
            throw e
        } catch (e: OcrReviewRequested) {
            _state.update { it.copy(status = "Texterkennung fertig – bitte prüfen, dann „Übersetzen“.", ocrReview = it.ocrReview + 1) }
        } catch (e: Exception) {
            val section = _state.value.pending.firstOrNull()?.index
            val detail = (if (section != null) "Abschnitt $section: " else "") + (e.message ?: e.toString())
            markLiveIncomplete("unvollständig (Fehler)")
            _state.update { it.copy(status = "Fehler", error = detail, message = detail) }
        } finally {
            _state.update { it.copy(running = false, glossaryReview = null) }
            reviewReply = null
            TranslationService.stop(getApplication())
            withContext(NonCancellable) {
                saveNow()
                if (_state.value.config.isOnDevice) OnDeviceEngine.releaseWhenIdle() // Arbeitsspeicher zurückgeben
            }
        }
    }

    /** Setzt eine unterbrochene Übersetzung beim ersten noch offenen Abschnitt fort. */
    fun resume() {
        val s = _state.value
        if (s.running || s.pending.isEmpty()) return
        val config = s.config
        if (!config.isConfigured) {
            _state.update { it.copy(message = "Bitte zuerst in den Einstellungen ein Modell wählen.") }
            return
        }
        job = viewModelScope.launch {
            guarded("Setze Übersetzung fort…") {
                val previous = s.sections.lastOrNull { it.index < s.pending.first().index }
                val context = if (config.useContext && previous != null) buildContext(previous.source, previous.translation) else null
                translateChunks(newPipeline(config), s.pending, glossaries.load(config.glossaryName), context)
            }
        }
    }

    private suspend fun translateChunks(
        pipeline: TranslationPipeline, chunks: List<Chunk>, glossary: Map<String, String>, initialContext: Context?,
    ) {
        val config = _state.value.config
        val onDelta: ((Chunk, String) -> Unit)? = if (config.stream) { chunk, delta -> appendDelta(chunk, delta) } else null
        etaStartNanos = System.nanoTime()
        etaTotalChars = chunks.sumOf { it.text.length.toLong() }
        etaDoneChars = 0
        etaSuffix = ""
        pipeline.translate(chunks, glossary, initialContext, onDelta).collect { result ->
            etaDoneChars += result.source.length
            val elapsedMs = (System.nanoTime() - etaStartNanos) / 1_000_000
            etaSuffix = etaText(elapsedMs, etaDoneChars, etaTotalChars)?.let { " · $it" }.orEmpty()
            _state.update { s ->
                val section = SectionUi(result.index, result.source, result.translation, result.warnings)
                val position = s.sections.indexOfFirst { it.index == result.index }
                val done = s.sections.count { it.index != result.index } + 1
                s.copy(
                    sections = if (position < 0) s.sections + section else s.sections.toMutableList().also { it[position] = section },
                    pending = s.pending.filter { it.index != result.index },
                    progress = done.toFloat() / s.total.coerceAtLeast(1),
                    status = "Abschnitt ${result.index}/${s.total} übersetzt$etaSuffix",
                    dirty = true,
                )
            }
            _state.value.let { TranslationService.update(getApplication(), it.status, (it.progress * 100).toInt()) }
            scheduleSave()
        }
    }

    /** Hinweis für das Ende des Laufs: verlinkte oder eingebettete Bilder, die nicht zu holen waren. */
    private var imageNote = ""

    private suspend fun runDocument(uri: Uri, chosen: Config) = guarded("Extrahiere Text (verlinkte Bilder werden geladen)…") {
        val (name, text, collected) = readWithOcr(uri, chosen)
        translateText(name, text, collected, chosen)
    }

    private suspend fun translateText(name: String, text: String, collected: ImageCollector, chosen: Config) {
        imageNote = if (collected.failed.isEmpty()) "" else " ${collected.failed.size} Bild(er) aus dem Original waren nicht ladbar und fehlen."
        if (text.isEmpty()) throw IllegalStateException("Die Datei konnte nicht gelesen werden oder ist leer.")
        LanguageDetector.checkHasText(text)
        // Die Sprache steht im Dokument, nicht in der Auswahl: eine französische Datei bei „Englisch“ wurde sonst falsch übersetzt
        val source = LanguageDetector.resolveSource(text, chosen.langSource, chosen.langTarget, chosen.detectLanguage)
        val config = if (source == chosen.langSource) chosen else chosen.copy(langSource = source)
        if (config !== chosen) {
            saveConfig(_state.value.config.copy(langSource = source))
            _state.update { it.copy(status = "Originalsprache erkannt: ${Languages.displayName(source)}") }
        }
        val chunks = splitIntoChunks(text, config.maxChunkChars)
        // Erst jetzt ist sicher, dass es etwas Neues gibt: die bisherige Übersetzung wird ersetzt
        _state.update {
            it.copy(documentName = name, total = chunks.size, sections = emptyList(), pending = chunks, progress = 0f, dirty = false)
        }
        withContext(Dispatchers.IO) { images.replaceAll(collected.images) }

        val pipeline = newPipeline(config)
        val stored = glossaries.load(config.glossaryName)
        if (!config.isTranslateGemma) _state.update { it.copy(status = "KI analysiert Begriffe…") }
        val review: GlossaryReview? = if (config.isTranslateGemma) null else { proposal -> awaitGlossaryReview(proposal) }
        val glossary = pipeline.buildGlossary(chunks, stored, review)
        if (!config.isTranslateGemma) withContext(Dispatchers.IO) { glossaries.save(config.glossaryName, glossary) }
        _state.update { it.copy(status = "Glossar: ${glossary.size} Begriffe") }

        translateChunks(pipeline, chunks, glossary, initialContext = null)
    }

    private fun readBytes(uri: Uri): Pair<String, ByteArray> {
        val resolver = getApplication<Application>().contentResolver
        val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst()) cursor.getString(0) else null
        } ?: uri.lastPathSegment.orEmpty()
        val bytes = resolver.openInputStream(uri)?.use { it.readBytes() } ?: throw IllegalStateException("Datei kann nicht geöffnet werden.")
        return name to bytes
    }

    /**
     * Dokument lesen; gescannte Seiten nach Rückfrage mit Texterkennung, Bilder (JPG/PNG) direkt. Gemischte PDFs nur, wenn das in
     * den Einstellungen eingeschaltet ist.
     */
    private suspend fun readWithOcr(uri: Uri, config: Config): Triple<String, String, ImageCollector> {
        val (name, bytes) = withContext(Dispatchers.IO) { readBytes(uri) }
        val ext = DocumentReader.extensionOf(name)
        if (OcrDocuments.isImage(name)) return recognizeForTranslation(name, bytes, config)
        if (ext == "pdf" && config.ocrMixed) {
            val empty = withContext(Dispatchers.IO) {
                PdfPages(bytes, getApplication<Application>().cacheDir).use { OcrDocuments.pdfPagesNeedingOcr(bytes, it.pageCount, mixed = true) }
            }
            if (empty > 0 && askOcr("$empty Seite(n) des PDFs enthalten keinen Text (gescannt?). Mit Texterkennung lesen?")) {
                return recognizeForTranslation(name, bytes, config)
            }
        }
        val collector = ImageCollector()
        val text = withContext(Dispatchers.IO) { DocumentReader.read(name, bytes, collector) }
        if (ext in OcrDocuments.OCR_EXTENSIONS && runCatching { LanguageDetector.checkHasText(text) }.isFailure &&
            askOcr("Das Dokument enthält keinen lesbaren Text, vermutlich gescannte Seiten. Texterkennung starten?")
        ) return recognizeForTranslation(name, bytes, config)
        return Triple(name, text, collector)
    }

    /** Erkennt das Dokument und beendet den Lauf mit dem Prüfschritt: das Ergebnis geht in den OCR-Bildschirm, übersetzt wird danach. */
    private suspend fun recognizeForTranslation(name: String, bytes: ByteArray, config: Config): Triple<String, String, ImageCollector> {
        val collector = ImageCollector()
        val result = recognize(config, collector) { engine, progress ->
            OcrDocuments.recognize(name, bytes, engine, getApplication<Application>().cacheDir, collector, config.ocrMixed, progress)
        }
        showOcrResult(name, collector, result)
        throw OcrReviewRequested()
    }

    // --- Texterkennung -----------------------------------------------------------------------

    /** Ordner mit den Sprachdateien (enthält `tessdata/`). */
    fun ocrDataDir(): File = File(getApplication<Application>().filesDir, "tesseract")

    fun installedOcrLanguages(): Set<String> =
        OcrLanguages.ALL.filter { File(ocrDataDir(), "tessdata/${it.fileName}").isFile }.map { it.code }.toSet()

    fun setOcrLanguage(code: String, selected: Boolean) {
        val config = _state.value.config
        val languages = if (selected) (config.ocrLanguages + code).distinct() else config.ocrLanguages - code
        saveConfig(config.copy(ocrLanguages = languages))
    }

    /** Lädt die gewählten, noch fehlenden Sprachdateien nacheinander. */
    fun downloadOcrLanguages() {
        val s = _state.value
        if (s.running || s.download != null) return
        val missing = s.config.ocrLanguages.filter { it !in installedOcrLanguages() }.mapNotNull { OcrLanguages.byCode(it) }
        // auch die Liste der gerade erkannten Sprache, falls sie nicht (mehr) gewählt ist
        val lists = (s.config.ocrLanguages + listOfNotNull(s.ocr.language).filter { s.ocr.text.isNotBlank() }).distinct()
            .filter { OcrWordLists.has(it) && !wordListFile(it).isFile }
        if (missing.isEmpty() && lists.isEmpty()) {
            _state.update { it.copy(message = "Alle gewählten Sprachen und Wörterlisten sind vorhanden.") }
            return
        }
        downloadJob = viewModelScope.launch {
            try {
                for (lang in missing) {
                    _state.update { it.copy(download = DownloadUi("ocr", "Texterkennung ${lang.title}", 0, lang.sizeBytes)) }
                    downloadFile(lang.url, File(ocrDataDir(), "tessdata/${lang.fileName}"), lang.sizeBytes) { done, total ->
                        _state.update { it.copy(download = DownloadUi("ocr", "Texterkennung ${lang.title}", done, total)) }
                    }
                }
                for (code in lists) { // Wörterliste für den Prüfschritt (unbekannte Wörter markieren)
                    val title = "Wörterliste ${OcrLanguages.byCode(code)?.title ?: code}"
                    val size = OcrWordLists.SIZES.getValue(code)
                    val raw = File(ocrDataDir(), "words_$code.raw")
                    _state.update { it.copy(download = DownloadUi("ocr", title, 0, size)) }
                    downloadFile(OcrWordLists.url(code), raw, size) { done, total -> _state.update { it.copy(download = DownloadUi("ocr", title, done, total)) } }
                    withContext(Dispatchers.IO) {
                        val words = raw.bufferedReader().useLines { OcrWordLists.filter(it) }
                        wordListFile(code).writeText(words.joinToString("\n"))
                        raw.delete()
                    }
                }
                _state.update { it.copy(message = "${missing.size} Sprache(n), ${lists.size} Wörterliste(n) für die Texterkennung geladen.") }
            } catch (e: CancellationException) {
                _state.update { it.copy(message = "Download abgebrochen.") }
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(message = e.message ?: e.toString()) }
            } finally {
                _state.update { it.copy(download = null, ocrVersion = it.ocrVersion + 1) }
                if (_state.value.ocr.text.isNotBlank()) reloadOcrChecker() // neue Liste gleich im Prüfschritt verwenden
            }
        }
    }

    /** Fehlt eine Wörterliste zu den gewählten Sprachen (der Knopf „Fehlende Sprachen laden“ lädt auch sie)? */
    fun ocrWordListsMissing(): Boolean = _state.value.config.ocrLanguages.any { OcrWordLists.has(it) && !wordListFile(it).isFile }

    fun deleteOcrLanguage(code: String) {
        val lang = OcrLanguages.byCode(code) ?: return
        File(ocrDataDir(), "tessdata/${lang.fileName}").delete()
        _state.update { it.copy(ocrVersion = it.ocrVersion + 1) }
    }

    /** Erkennung mit Fortschritt in der Statuszeile; Abbrechen = Coroutine abbrechen. */
    private suspend fun recognize(
        config: Config, collector: ImageCollector,
        work: (OcrEngine, (Int, Int, String) -> Unit) -> OcrResult,
    ): OcrResult = withContext(Dispatchers.IO) {
        val languages = OcrLanguages.ordered(config.ocrLanguages, installedOcrLanguages(), config.langSource)
        val context = coroutineContext
        try {
            OcrEngine(ocrDataDir(), languages, collector, config.ocrKeepImages, isCancelled = { !context.isActive }).use { engine ->
                work(engine) { done, total, text ->
                    _state.update { it.copy(status = "Texterkennung: $text", progress = if (total > 0) done.toFloat() / total else 0f) }
                    TranslationService.update(getApplication(), "Texterkennung: $text", if (total > 0) done * 100 / total else null)
                }
            }
        } catch (e: OcrCancelled) {
            throw CancellationException("Abgebrochen.")
        }
    }

    private suspend fun askOcr(question: String): Boolean {
        val reply = CompletableDeferred<Boolean>()
        ocrReply = reply
        _state.update { it.copy(ocrQuestion = question) }
        return try {
            reply.await()
        } finally {
            ocrReply = null
            _state.update { it.copy(ocrQuestion = null) }
        }
    }

    fun answerOcr(yes: Boolean) {
        ocrReply?.complete(yes)
    }

    /** Bildschirm „Texterkennung“: Datei erkennen, ohne gleich zu übersetzen. */
    fun recognizeFile(uri: Uri) = startOcr { config ->
        val (name, bytes) = withContext(Dispatchers.IO) { readBytes(uri) }
        if (DocumentReader.extensionOf(name) !in OcrDocuments.OCR_EXTENSIONS) throw IllegalArgumentException("Bitte ein PDF, EPUB, DOCX oder JPG/PNG wählen.")
        val collector = ImageCollector()
        name to (collector to recognize(config, collector) { engine, progress ->
            OcrDocuments.recognize(name, bytes, engine, getApplication<Application>().cacheDir, collector, config.ocrMixed, progress)
        })
    }

    /** Bildschirm „Texterkennung“: alle JPG/PNG eines Ordners (Dateiwähler für Ordner) in natürlicher Reihenfolge. */
    fun recognizeFolder(tree: Uri) = startOcr { config ->
        val resolver = getApplication<Application>().contentResolver
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        val found = mutableMapOf<String, String>() // Name → Dokument-ID
        withContext(Dispatchers.IO) {
            resolver.query(children, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME), null, null, null)?.use { c ->
                while (c.moveToNext()) {
                    val name = c.getString(1) ?: continue
                    if (OcrDocuments.isImage(name)) found[name] = c.getString(0)
                }
            }
        }
        val names = OcrDocuments.naturalOrder(found.keys.toList())
        val collector = ImageCollector()
        val folderName = DocumentsContract.getTreeDocumentId(tree).substringAfterLast('/').substringAfterLast(':').ifEmpty { "Bilder" }
        folderName to (collector to recognize(config, collector) { engine, progress ->
            OcrDocuments.recognizeImages(names, { i ->
                val uri = DocumentsContract.buildDocumentUriUsingTree(tree, found.getValue(names[i]))
                resolver.openInputStream(uri)?.use { it.readBytes() } ?: throw IllegalStateException("${names[i]} lässt sich nicht öffnen.")
            }, engine, progress)
        })
    }

    fun wordListFile(code: String): File = File(ocrDataDir(), OcrWordLists.fileName(code))

    private fun userWordsFile(): File = File(ocrDataDir(), "eigene_woerter.txt")

    /** Ergebnis der Erkennung in den Prüfschritt: Text, Seitenbilder, Wörterbuch (Liste, Glossar, eigene Wörter), Markierungen. */
    private suspend fun showOcrResult(name: String, collector: ImageCollector, result: OcrResult) {
        ocrImages = collector
        ocrViews = result.views
        checker = buildChecker(result.language)
        val figures = imageIds(result.text).size
        _state.update {
            it.copy(ocr = OcrUi(result.text, name, result.pages, result.language,
                if (result.text.isBlank()) "Es wurde kein Text erkannt."
                else "${result.pages} Seite(n) erkannt, ${result.text.length} Zeichen, $figures Abbildung(en). Markierte Wörter kennt das Wörterbuch nicht.",
                views = result.views.size, wordsMissing = wordsMissing(result.language)))
        }
        refreshOcrCheck()
    }

    private fun wordsMissing(language: String?): Boolean {
        val codes = language?.let { listOf(it) } ?: _state.value.config.ocrLanguages
        return codes.any { OcrWordLists.has(it) && !wordListFile(it).isFile }
    }

    /** Wörterbuch für den Prüfschritt: Liste der erkannten Sprache (sonst der gewählten), Glossar, eigene Wörter. */
    private suspend fun buildChecker(language: String?): WordChecker = withContext(Dispatchers.IO) {
        val config = _state.value.config
        val codes = language?.let { listOf(it) } ?: config.ocrLanguages
        val words = codes.flatMap { code -> wordListFile(code).takeIf { it.isFile }?.readLines().orEmpty() }
        val extra = (runCatching { userWordsFile().readLines() }.getOrDefault(emptyList()) +
            glossaries.load(config.glossaryName).keys.flatMap { term -> WordChecker.TOKEN.findAll(term).map { it.value }.toList() })
            .map { it.trim().lowercase() }.filter { it.isNotEmpty() }.toMutableSet()
        WordChecker(words, extra, compounds = "de" in codes)
    }

    /** Nach dem Laden einer Wörterliste: Prüfschritt mit der neuen Liste wiederholen. */
    private fun reloadOcrChecker() {
        viewModelScope.launch {
            val language = _state.value.ocr.language
            checker = buildChecker(language)
            _state.update { it.copy(ocr = it.ocr.copy(wordsMissing = wordsMissing(language))) }
            refreshOcrCheck()
        }
    }

    /** Markierungen und Qualität neu berechnen (nach Änderungen am Text, verzögert). */
    private fun refreshOcrCheck(delayMs: Long = 0) {
        checkJob?.cancel()
        checkJob = viewModelScope.launch {
            if (delayMs > 0) delay(delayMs)
            val ocr = _state.value.ocr
            val text = ocr.text
            val (problems, quality) = withContext(Dispatchers.Default) {
                if (!checker.available) return@withContext emptyList<OcrProblem>() to
                    if (ocr.wordsMissing) "Wörterliste fehlt: ohne sie wird nichts markiert und keine Qualität geschätzt."
                    else "Für diese Sprache gibt es keine Wörterliste: es wird nichts markiert."
                val (known, total) = checker.quality(text)
                var line = WordChecker.qualityText(known, total)
                ocrViews.getOrNull(ocr.page)?.let { view ->
                    val (pk, pt) = checker.quality(view.lines.joinToString(" ") { it.text })
                    if (pt > 0) line += " · Seite ${ocr.page + 1}: ${Math.round(100.0 * pk / pt)} %"
                }
                val found = checker.problems(text)
                found to "$line · ${found.size} markiert"
            }
            _state.update { if (it.ocr.text == text) it.copy(ocr = it.ocr.copy(problems = problems, quality = quality)) else it }
        }
    }

    /** Vorschaubild einer Seite für die Prüfansicht (Breite/Höhe in Seiteneinheiten über [ocrView]). */
    suspend fun ocrPreview(index: Int): ImageBitmap? = withContext(Dispatchers.IO) {
        ocrViews.getOrNull(index)?.image?.let { BitmapFactory.decodeByteArray(it, 0, it.size)?.asImageBitmap() }
    }

    fun ocrView(index: Int): PageView? = ocrViews.getOrNull(index)

    fun ocrShowPage(index: Int) = _state.update {
        val page = index.coerceIn(0, maxOf(ocrViews.size - 1, 0))
        it.copy(ocr = it.ocr.copy(page = page, mark = if (page == it.ocr.page) it.ocr.mark else null))
    }.also { refreshOcrCheck() }

    /** Zeigt im Seitenbild die Zeile, in der das Wort an [cursor] steht. */
    fun ocrFollow(cursor: Int) {
        val text = _state.value.ocr.text
        val word = WordChecker.TOKEN.findAll(text).firstOrNull { cursor in it.range.first..it.range.last + 1 } ?: return
        locateInImage(text, word.range.first, word.range.last + 1)
    }

    private fun locateInImage(text: String, start: Int, end: Int) {
        val found = WordChecker.locate(ocrViews, text.substring(start, end), text.substring(maxOf(0, start - 40), minOf(text.length, end + 40)), _state.value.ocr.page)
            ?: return
        val (page, line) = found
        _state.update { it.copy(ocr = it.ocr.copy(page = page, mark = ocrViews[page].lines[line])) }
    }

    /** Nächstes (1) oder voriges (−1) markiertes Wort ab [cursor]; zeigt es im Seitenbild. Liefert den Bereich zum Auswählen. */
    fun ocrJump(direction: Int, cursor: Int): IntRange? {
        val problems = _state.value.ocr.problems
        if (problems.isEmpty()) return null
        val target = if (direction > 0) problems.firstOrNull { it.start > cursor } ?: problems.first()
        else problems.lastOrNull { it.start < cursor - 1 } ?: problems.last()
        locateInImage(_state.value.ocr.text, target.start, target.end)
        return target.start until target.end
    }

    /** Wort (Teile, die unbekannt sind) ins eigene Wörterbuch: gilt künftig als bekannt. */
    fun addOcrWord(word: String) {
        val parts = word.split('-', '‐', ' ').filter { it.isNotBlank() && !checker.isKnown(it) }
        if (parts.isEmpty()) return
        viewModelScope.launch(Dispatchers.IO) {
            val file = userWordsFile()
            val words = (runCatching { file.readLines() }.getOrDefault(emptyList()) + parts.map { it.lowercase() }).map { it.trim() }.filter { it.isNotEmpty() }.toSortedSet()
            file.parentFile?.mkdirs()
            file.writeText(words.joinToString("\n"))
        }
        parts.forEach { checker.extra += it.lowercase() }
        val known = word.lowercase()
        _state.update { it.copy(ocr = it.ocr.copy(problems = it.ocr.problems.filter { p -> p.word.lowercase() != known })) }
        refreshOcrCheck()
    }

    /** Ersetzt genau eine Stelle (das geprüfte Wort), wenn dort noch [expected] steht. */
    fun replaceOcrRange(start: Int, end: Int, expected: String, replacement: String) {
        val text = _state.value.ocr.text
        if (end > text.length || text.substring(start, end) != expected) return
        val shift = replacement.length - (end - start)
        _state.update {
            // Markierungen sofort nachführen (die neue Prüfung läuft nebenher): die korrigierte fällt weg, spätere rücken
            val problems = it.ocr.problems.filter { p -> p.start != start }.map { p -> if (p.start > start) p.copy(start = p.start + shift, end = p.end + shift) else p }
            it.copy(ocr = it.ocr.copy(text = text.substring(0, start) + replacement + text.substring(end), problems = problems))
        }
        refreshOcrCheck()
    }

    /** Ersetzt ein Wort (nur ganze Wörter) im ganzen Text; liefert die Zahl der Stellen. */
    fun replaceOcrWord(old: String, new: String): Int {
        if (old.isBlank()) return 0
        val pattern = Regex("(?<![\\p{L}\\p{N}_])" + Regex.escape(old) + "(?![\\p{L}\\p{N}_])")
        val text = _state.value.ocr.text
        val count = pattern.findAll(text).count()
        if (count > 0) {
            _state.update { it.copy(ocr = it.ocr.copy(text = pattern.replace(text, Regex.escapeReplacement(new)))) }
            refreshOcrCheck()
        }
        return count
    }

    private fun startOcr(work: suspend (Config) -> Pair<String, Pair<ImageCollector, OcrResult>>) {
        val s = _state.value
        if (s.running) return
        if (installedOcrLanguages().isEmpty()) {
            _state.update { it.copy(message = "Zuerst eine Sprache für die Texterkennung laden (Einstellungen → Texterkennung).") }
            return
        }
        job = viewModelScope.launch {
            _state.update { it.copy(running = true, status = "Texterkennung startet…", progress = 0f) }
            TranslationService.start(getApplication())
            try {
                val (name, outcome) = work(_state.value.config)
                val (collector, result) = outcome
                showOcrResult(name, collector, result)
                _state.update { it.copy(status = "Texterkennung abgeschlossen.", progress = 1f) }
            } catch (e: CancellationException) {
                _state.update { it.copy(status = "Abgebrochen.") }
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(status = "Fehler", message = e.message ?: e.toString()) }
            } finally {
                _state.update { it.copy(running = false) }
                TranslationService.stop(getApplication())
            }
        }
    }

    fun editOcrText(text: String) {
        if (text == _state.value.ocr.text) return
        _state.update { it.copy(ocr = it.ocr.copy(text = text)) }
        refreshOcrCheck(delayMs = 600)
    }

    fun stripOcrImages() {
        _state.update {
            val count = imageIds(it.ocr.text).size
            it.copy(ocr = it.ocr.copy(text = OcrLayout.stripImages(it.ocr.text), info = "$count Bild(er) entfernt."))
        }
        refreshOcrCheck()
    }

    fun suggestedOcrFileName(format: ExportFormat): String =
        "${_state.value.ocr.sourceName.substringBeforeLast('.').ifEmpty { "Texterkennung" }}.${format.extension}"

    fun exportOcr(format: ExportFormat, uri: Uri) {
        val ocr = _state.value.ocr
        if (ocr.text.isBlank()) return
        val lookup = ocrImages.images
        viewModelScope.launch {
            val message = withContext(Dispatchers.IO) {
                try {
                    val out = getApplication<Application>().contentResolver.openOutputStream(uri, "w")
                        ?: throw IllegalStateException("Ziel kann nicht geschrieben werden.")
                    out.use {
                        Exporters.export(format, ocr.text.trim(), ocr.sourceName.substringBeforeLast('.').ifEmpty { "Texterkennung" },
                            ocr.language ?: _state.value.config.langSource, it) { id -> lookup[id] }
                    }
                    "Gespeichert."
                } catch (e: Exception) {
                    "Speichern fehlgeschlagen: ${e.message ?: e}"
                }
            }
            _state.update { it.copy(message = message) }
        }
    }

    /** Erkannten Text übersetzen (wie ein gelesenes Dokument). */
    fun translateOcr() {
        val s = _state.value
        if (s.running || s.ocr.text.isBlank()) return
        val config = s.config
        if (!config.isConfigured) {
            _state.update { it.copy(message = "Bitte zuerst in den Einstellungen ein Modell wählen.") }
            return
        }
        val collector = ocrImages
        val chosen = if (s.ocr.language != null && s.ocr.language != config.langSource) config.copy(langSource = s.ocr.language) else config
        job = viewModelScope.launch {
            guarded("Übersetze erkannten Text…") { translateText(s.ocr.sourceName, s.ocr.text, collector, chosen) }
        }
    }

    /** Vorschaubild zu einer Bild-Nummer (kleiner dekodiert), oder null, wenn es sich nicht darstellen lässt. */
    suspend fun loadThumbnail(id: Int): ImageBitmap? = withContext(Dispatchers.IO) {
        val asset = images.load(id) ?: return@withContext null
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(asset.bytes, 0, asset.bytes.size, bounds)
        if (bounds.outWidth <= 0) return@withContext null
        var sample = 1
        while (bounds.outWidth / sample > THUMBNAIL_PIXELS) sample *= 2
        BitmapFactory.decodeByteArray(asset.bytes, 0, asset.bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })?.asImageBitmap()
    }

    /** Neues Textstück der laufenden Übersetzung ans Ende des Abschnitts hängen (Abschnitt entsteht beim ersten Stück). */
    private fun appendDelta(chunk: Chunk, delta: String) = _state.update { s ->
        val position = s.sections.indexOfFirst { it.index == chunk.index }
        if (position < 0) {
            s.copy(
                sections = s.sections + SectionUi(chunk.index, chunk.text, delta, live = true),
                status = "Abschnitt ${chunk.index}/${s.total} wird übersetzt…$etaSuffix",
            )
        } else {
            s.copy(sections = s.sections.toMutableList().also { it[position] = it[position].copy(translation = it[position].translation + delta) })
        }
    }

    /** Ein unterbrochener Abschnitt bleibt stehen, wird aber in den Hinweisen markiert. */
    private fun markLiveIncomplete(reason: String) = _state.update { s ->
        s.copy(sections = s.sections.map { if (it.live) it.copy(live = false, warnings = it.warnings + reason) else it })
    }

    /** Einen einzelnen Abschnitt neu übersetzen; der Vorgänger aus dem aktuellen Text dient als Kontext. */
    fun retranslate(index: Int) {
        val s = _state.value
        val config = s.config
        val section = s.sections.firstOrNull { it.index == index } ?: return
        if (s.running || !config.isConfigured) return
        val previous = s.sections.firstOrNull { it.index == index - 1 }
        val context = if (config.useContext && previous != null) buildContext(previous.source, previous.translation) else null
        job = viewModelScope.launch {
            _state.update { st ->
                st.copy(running = true, status = "Abschnitt $index wird neu übersetzt…",
                    sections = st.sections.map { if (it.index == index) it.copy(translation = "", warnings = emptyList(), live = true) else it })
            }
            TranslationService.start(getApplication())
            try {
                val pipeline = newPipeline(config)
                val glossary = glossaries.load(config.glossaryName)
                val onDelta: ((String) -> Unit)? = if (config.stream) { delta -> appendDelta(Chunk(index, section.source), delta) } else null
                val result = pipeline.translateChunk(Chunk(index, section.source), glossary, context, onDelta)
                _state.update { st ->
                    st.copy(status = "Abschnitt $index neu übersetzt", dirty = true,
                        sections = st.sections.map { if (it.index == index) SectionUi(index, result.source, result.translation, result.warnings) else it })
                }
            } catch (e: CancellationException) {
                restoreSection(section, "Abgebrochen.")
                throw e
            } catch (e: Exception) {
                restoreSection(section, "Fehler")
                _state.update { it.copy(message = e.message ?: e.toString()) }
            } finally {
                _state.update { it.copy(running = false) }
                TranslationService.stop(getApplication())
                withContext(NonCancellable) {
                    saveNow()
                    if (_state.value.config.isOnDevice) OnDeviceEngine.releaseWhenIdle()
                }
            }
        }
    }

    private fun restoreSection(original: SectionUi, status: String) = _state.update { st ->
        st.copy(status = status, sections = st.sections.map { if (it.index == original.index) original else it })
    }

    // --- Glossar-Prüfung (Chat-Modelle) -------------------------------------------------------

    private suspend fun awaitGlossaryReview(proposal: Map<String, String>): Map<String, String> {
        val reply = CompletableDeferred<Map<String, String>>()
        reviewReply = reply
        _state.update { it.copy(glossaryReview = proposal, status = "Glossar prüfen…") }
        return reply.await()
    }

    fun confirmGlossaryReview(text: String?) {
        val proposal = _state.value.glossaryReview ?: return
        _state.update { it.copy(glossaryReview = null) }
        reviewReply?.complete(if (text == null) proposal else parseGlossary(text))
    }

    // --- Bearbeiten --------------------------------------------------------------------------

    fun editSection(index: Int, text: String) {
        _state.update { s -> s.copy(dirty = true, sections = s.sections.map { if (it.index == index && !it.live) it.copy(translation = text) else it }) }
        scheduleSave()
    }

    /** Ersetzt in allen Abschnitten; Rückgabe = Anzahl der Ersetzungen. */
    fun replaceAll(find: String, replacement: String, matchCase: Boolean): Int {
        if (find.isEmpty()) return 0
        val regex = Regex(Regex.escape(find), if (matchCase) emptySet() else setOf(RegexOption.IGNORE_CASE))
        var count = 0
        _state.update { s ->
            count = 0
            s.copy(dirty = true, sections = s.sections.map { section ->
                if (section.live) section else {
                    count += regex.findAll(section.translation).count()
                    section.copy(translation = regex.replace(section.translation, Regex.escapeReplacement(replacement)))
                }
            })
        }
        if (count > 0) scheduleSave()
        return count
    }

    // --- Prüfen und reparieren -----------------------------------------------------------------

    /**
     * Die offenen Hinweise eines Abschnitts: gespeicherte (ohne den früheren Fehlalarm beim Satzende) plus das, was die
     * Prüfung jetzt am Text findet. Reparaturmeldungen („Repariert: …“) zählen nicht.
     */
    fun notesFor(section: SectionUi): List<String> =
        if (section.live) emptyList()
        else (dropLegacyNotes(section.warnings, section.source, section.translation).filter(::isOpenNote) +
            translationProblems(section.source, section.translation)).distinct()

    /** Abschnitte mit offenen Hinweisen (Nummer, Hinweise); nicht während eines Laufs aufrufen, die Prüfung kostet etwas. */
    fun noteList(): List<Pair<Int, List<String>>> =
        _state.value.sections.mapNotNull { s -> notesFor(s).takeIf { it.isNotEmpty() }?.let { s.index to it } }

    fun changeMarkSuspect(value: Boolean) = _state.update { it.copy(markSuspect = value) }

    /**
     * Prüfen und reparieren: Abschnitte, bei denen Absatzzahl, Länge oder Satzende nicht zum Original passen, werden in
     * kleinen Absatzgruppen neu übersetzt (mit dem Vorgänger als Kontext). Was dann noch nicht stimmt, bleibt als Hinweis stehen.
     */
    fun repair() {
        val s = _state.value
        if (s.running || s.sections.isEmpty()) return
        val config = s.config
        if (!config.isConfigured) {
            _state.update { it.copy(message = "Bitte zuerst in den Einstellungen ein Modell wählen.") }
            return
        }
        job = viewModelScope.launch {
            var fixed = 0
            var open = 0
            var checked = 0
            guarded("Prüfe die Übersetzung…", doneStatus = {
                if (checked == 0) "Nichts Auffälliges gefunden." else "$checked Abschnitte geprüft: $fixed repariert, $open brauchen noch einen Blick."
            }) {
                _state.update { st -> st.copy(sections = st.sections.map { it.copy(warnings = dropLegacyNotes(it.warnings, it.source, it.translation)) }) }
                val todo = _state.value.sections.filter { translationProblems(it.source, it.translation).isNotEmpty() }.map { it.index }
                val terms = glossaries.load(config.glossaryName)
                val pipeline = newPipeline(config)
                checked = todo.size
                try {
                    todo.forEachIndexed { n, index ->
                        val sections = _state.value.sections
                        val section = sections.firstOrNull { it.index == index } ?: return@forEachIndexed
                        _state.update { it.copy(progress = n.toFloat() / todo.size, status = "Repariere Abschnitt $index (${n + 1}/${todo.size})…") }
                        val previous = sections.lastOrNull { it.index < index }
                        val context = if (config.useContext && previous != null) buildContext(previous.source, previous.translation) else null
                        val result = pipeline.repairChunk(Chunk(index, section.source), terms, context)
                        val repaired = SectionUi(index, section.source, result.translation, result.warnings)
                        _state.update { st -> st.copy(dirty = true, sections = st.sections.map { if (it.index == index) repaired else it }) }
                        if (repaired.warnings.any(::isOpenNote)) open++ else fixed++
                        scheduleSave()
                    }
                } finally {
                    _state.update { st -> st.copy(progress = st.sections.size.toFloat() / st.total.coerceAtLeast(1)) }
                }
            }
        }
    }

    /** Text für den Export; mit [UiState.markSuspect] steht vor Abschnitten mit offenen Hinweisen „[PRÜFEN – Abschnitt n: …]“. */
    private fun exportContent(s: UiState): String {
        if (!s.markSuspect) return s.sections.joinToString("\n\n") { it.translation }.trim()
        return s.sections.joinToString("\n\n") { section ->
            val notes = notesFor(section)
            if (notes.isEmpty()) section.translation else "[PRÜFEN – Abschnitt ${section.index}: ${notes.joinToString("; ")}]\n\n${section.translation}"
        }.trim()
    }

    // --- Stapelübersetzung: mehrere Dateien oder ein ganzer Ordner, ohne Eingriff je Datei -------------------------

    fun chooseBatchFolder(uri: Uri) {
        val name = runCatching { TreeFiles(getApplication<Application>().contentResolver, uri).rootName() }.getOrDefault("")
        _state.update { it.copy(batch = it.batch.copy(folder = uri, folderName = name, files = emptyList(), report = "")) }
    }

    fun chooseBatchFiles(uris: List<Uri>) {
        if (uris.isEmpty()) return
        _state.update { it.copy(batch = it.batch.copy(files = uris, folder = null, folderName = "", report = "")) }
    }

    fun chooseBatchTarget(uri: Uri?) {
        val name = uri?.let { runCatching { TreeFiles(getApplication<Application>().contentResolver, it).rootName() }.getOrDefault("") }.orEmpty()
        _state.update { it.copy(batch = it.batch.copy(target = uri, targetName = name)) }
    }

    fun changeBatch(format: ExportFormat? = null, recursive: Boolean? = null, overwrite: Boolean? = null) = _state.update {
        it.copy(batch = it.batch.copy(format = format ?: it.batch.format, recursive = recursive ?: it.batch.recursive, overwrite = overwrite ?: it.batch.overwrite))
    }

    /** Wohin die Übersetzungen kommen (für die Anzeige). */
    fun batchTargetText(): String {
        val s = _state.value
        val b = s.batch
        return when {
            b.target != null -> "Ziel: Ordner „${b.targetName}“"
            b.folder != null -> "Ziel: Unterordner „${Batch.defaultFolderName(b.folderName, s.config.langTarget)}“ im gewählten Ordner"
            b.files.isNotEmpty() -> "Bitte einen Zielordner wählen."
            else -> ""
        }
    }

    fun startBatch() {
        val s = _state.value
        val b = s.batch
        if (s.running || (b.folder == null && b.files.isEmpty())) return
        val config = s.config
        if (!config.isConfigured) {
            _state.update { it.copy(message = "Bitte zuerst in den Einstellungen ein Modell wählen.") }
            return
        }
        if (b.folder == null && b.target == null) {
            _state.update { it.copy(message = "Bitte einen Zielordner wählen.") }
            return
        }
        val language = Languages.normalizeCode(config.langTarget)
        val resolver = getApplication<Application>().contentResolver
        _state.update { it.copy(batch = it.batch.copy(report = "")) }
        job = viewModelScope.launch {
            var summary = ""
            guarded("Stapelübersetzung: suche Dokumente…", doneStatus = { summary }) {
                val terms = glossaries.load(config.glossaryName) // nur das gespeicherte Glossar, keine Rückfrage
                val target: TreeFiles
                val base: String
                val plan: List<Pair<String, String>>
                val read: suspend (String) -> Pair<String, ImageCollector>
                if (b.folder != null) {
                    val source = TreeFiles(resolver, b.folder)
                    target = if (b.target != null) TreeFiles(resolver, b.target) else source
                    base = if (b.target != null) "" else Batch.defaultFolderName(source.rootName(), language)
                    val all = withContext(Dispatchers.IO) { source.listFiles(b.recursive) }
                    // Liegt das Ziel im Quellordner, wird es beim Suchen ausgelassen (ein zweiter Lauf läse sonst die Ergebnisse)
                    val docs = Batch.findDocuments(all.keys.toList(), DocumentReader.SUPPORTED_EXTENSIONS, b.recursive, exclude = base.ifEmpty { null })
                    plan = Batch.planTargets(docs, b.format.extension, language)
                    read = { path ->
                        withContext(Dispatchers.IO) {
                            val collector = ImageCollector()
                            DocumentReader.read(path.substringAfterLast('/'), source.read(all.getValue(path)), collector) to collector
                        }
                    }
                } else {
                    target = TreeFiles(resolver, b.target!!)
                    base = ""
                    val named = withContext(Dispatchers.IO) { b.files.associateBy { uri -> readName(uri) } }
                    plan = Batch.planTargets(named.keys.filter { DocumentReader.extensionOf(it) in DocumentReader.SUPPORTED_EXTENSIONS }, b.format.extension, language)
                    read = { name ->
                        withContext(Dispatchers.IO) {
                            val collector = ImageCollector()
                            DocumentReader.read(name, readBytes(named.getValue(name)).second, collector) to collector
                        }
                    }
                }
                fun where(path: String) = if (base.isEmpty()) path else "$base/$path"
                var current = ""
                val result = runBatch(
                    plan, config, terms, { newPipeline(it) }, read,
                    write = { path, doc ->
                        val title = path.substringAfterLast('/').substringBeforeLast('.').removeSuffix(Batch.languageSuffix(language))
                        withContext(Dispatchers.IO) {
                            target.write(where(path), b.format.mimeType) { out -> Exporters.export(b.format, doc.text, title, language, out) { doc.images.images[it] } }
                        }
                    },
                    targetExists = { path -> withContext(Dispatchers.IO) { target.find(where(path)) != null } },
                    fromFolder = b.folder != null, overwrite = b.overwrite,
                    onProgress = { index, count, path ->
                        current = if (index < count) "Datei ${index + 1}/$count: $path" else ""
                        _state.update { it.copy(progress = index.toFloat() / count.coerceAtLeast(1), status = current.ifEmpty { it.status }) }
                        TranslationService.update(getApplication(), _state.value.status, (_state.value.progress * 100).toInt())
                    },
                    onChunk = { done, count -> _state.update { it.copy(status = "$current – Abschnitt $done/$count") } },
                )
                summary = result.report().lineSequence().first()
                _state.update { st -> st.copy(batch = st.batch.copy(report = result.report()), progress = st.sections.size.toFloat() / st.total.coerceAtLeast(1)) }
            }
        }
    }

    private fun readName(uri: Uri): String =
        getApplication<Application>().contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst()) cursor.getString(0) else null
        } ?: uri.lastPathSegment.orEmpty()

    // --- Export ------------------------------------------------------------------------------

    fun suggestedFileName(format: ExportFormat): String {
        val base = _state.value.documentName.substringBeforeLast('.').ifEmpty { "Übersetzung" }
        return "$base (${Languages.normalizeCode(_state.value.config.langTarget)}).${format.extension}"
    }

    fun export(format: ExportFormat, uri: Uri) {
        val s = _state.value
        val content = exportContent(s)
        if (content.isEmpty()) {
            _state.update { it.copy(message = "Es gibt noch keine Übersetzung.") }
            return
        }
        viewModelScope.launch {
            val message = withContext(Dispatchers.IO) {
                try {
                    val out = getApplication<Application>().contentResolver.openOutputStream(uri, "w")
                        ?: throw IllegalStateException("Ziel kann nicht geschrieben werden.")
                    out.use {
                        Exporters.export(format, content, s.documentName.substringBeforeLast('.').ifEmpty { "Übersetzung" }, s.config.langTarget, it, images::load)
                    }
                    null
                } catch (e: Exception) {
                    "Speichern fehlgeschlagen: ${e.message ?: e}"
                }
            }
            _state.update { it.copy(message = message ?: "Gespeichert.", dirty = if (message == null) false else it.dirty) }
        }
    }

    // --- Sitzung sichern ---------------------------------------------------------------------

    private fun scheduleSave() {
        saveJob?.cancel()
        saveJob = viewModelScope.launch {
            delay(SAVE_DELAY_MS)
            saveNow()
        }
    }

    private suspend fun saveNow() = withContext(Dispatchers.IO) {
        val s = _state.value
        if (s.sections.isEmpty() && s.pending.isEmpty()) {
            sessionStore.clear()
            images.clear()
        } else {
            sessionStore.save(
                SessionData(
                    documentName = s.documentName,
                    sections = s.sections.map { SectionData(it.index, it.source, it.translation, it.warnings) },
                    pending = s.pending.map { ChunkData(it.index, it.text) },
                    total = s.total,
                    error = s.error.orEmpty(),
                ),
            )
        }
    }

    private companion object {
        const val SAVE_DELAY_MS = 600L
        const val THUMBNAIL_PIXELS = 480
    }
}

/** Die Texterkennung im Übersetzungslauf ist fertig: der Lauf endet, das Ergebnis wartet im OCR-Bildschirm auf die Prüfung. */
class OcrReviewRequested : Exception("Texterkennung fertig")

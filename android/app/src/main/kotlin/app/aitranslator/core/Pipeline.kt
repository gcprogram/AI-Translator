package app.aitranslator.core

import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow

/** Übersetzungs-Pipeline ohne UI-Abhängigkeit: Glossar erstellen, Abschnitte übersetzen, Qualität prüfen. */
const val MAX_OUTPUT_TOKENS = 4096
private const val MAX_SPLIT_DEPTH = 2
private const val MIN_SPLITTABLE_CHARS = 400
private const val RETRY_TEMPERATURE = 0.3

/** Wartezeiten vor den Wiederholungen bei vorübergehenden Verbindungsfehlern (WLAN-Aussetzer, Server beschäftigt). */
val CONNECTION_RETRY_DELAYS_MS = listOf(3_000L, 10_000L, 30_000L)

/** Umfang des Vorgängertextes, der als Kontext mitgeschickt wird. */
const val CONTEXT_CHARS = 1200
/** Schlusszeichen eines Satzes; „“ und ‚‘ gehören dazu (deutsche Anführungszeichen enden mit “ bzw. ‘). */
private const val TERMINAL_PUNCTUATION = ".!?;:…»«\"“”‘’)。！？」』"
private const val GROUP_MAX_PARAGRAPHS = 5
private const val GROUP_MAX_CHARS = 900
private const val MIN_RATIO_CHARS = 80
private const val MIN_LENGTH_RATIO = 0.35
private const val MAX_LENGTH_RATIO = 3.0
private const val REFERENCE_CHARS = 40

/** Vorsilbe eines Hinweises, der eine erfolgreiche automatische Reparatur meldet (kein offener Mangel). */
const val REPAIRED_PREFIX = "Repariert: "

/** Offene Hinweise sind die, die noch geprüft werden müssen (nicht die Reparaturmeldungen). */
fun isOpenNote(note: String): Boolean = !note.startsWith(REPAIRED_PREFIX)

/** Hinweis der alten Prüfung, der bei deutschen Anführungszeichen fälschlich auslöste. */
private const val LEGACY_TERMINAL_NOTE = "Übersetzung endet ohne Satzzeichen"

private fun String.endsTerminal(): Boolean =
    trimEnd().trimEnd('*', '_').lastOrNull()?.let { it in TERMINAL_PUNCTUATION } ?: false

/** „Anfang …“ bis „… Ende“ eines Textes: Anhaltspunkt, um die Stelle im Original wiederzufinden. */
fun passageReference(source: String): String {
    val paragraphs = splitParagraphs(removeImageTokens(source))
    if (paragraphs.isEmpty()) return ""
    fun shorten(text: String, start: Boolean) = text.replace(Regex("\\s+"), " ").let {
        if (it.length <= REFERENCE_CHARS) it else if (start) it.take(REFERENCE_CHARS) + "…" else "…" + it.takeLast(REFERENCE_CHARS)
    }
    return "„${shorten(paragraphs.first(), true)}“ … „${shorten(paragraphs.last(), false)}“"
}

/**
 * Zuordnungsfehler: Original und Übersetzung haben nicht gleich viele Absätze (Absätze verschluckt, verschoben oder
 * dazuerfunden). Dann stimmen die Stellen nicht mehr überein, auch wenn die Übersetzung flüssig klingt.
 */
internal fun structureProblem(source: String, translation: String): String? {
    val src = splitParagraphs(removeImageTokens(source))
    val out = splitParagraphs(removeImageTokens(translation))
    if (src.isEmpty() || src.size == out.size) return null
    return "Absatzzahl weicht ab (Original ${src.size}, Übersetzung ${out.size}) - Original ${passageReference(source)}"
}

/**
 * Prüft eine fertige Übersetzung gegen ihr Original: leer, Absatzzahl, auffällige Absatzlängen, Satzende.
 * Die Liste ist leer, wenn nichts auffällt.
 */
fun translationProblems(source: String, translation: String): List<String> {
    if (translation.isBlank()) return listOf("Leere Antwort")
    val problems = mutableListOf<String>()
    structureProblem(source, translation)?.let { problems += it }
    if (problems.isEmpty()) {
        val src = splitParagraphs(removeImageTokens(source))
        val out = splitParagraphs(removeImageTokens(translation))
        val odd = src.indices.firstOrNull { i ->
            src[i].length >= MIN_RATIO_CHARS && (out[i].length.toDouble() / src[i].length).let { it < MIN_LENGTH_RATIO || it > MAX_LENGTH_RATIO }
        }
        if (odd != null) {
            problems += "Absatz ${odd + 1} hat eine auffällige Länge (Original ${src[odd].length}, Übersetzung ${out[odd].length} Zeichen) - Original „${src[odd].take(REFERENCE_CHARS)}…“"
        }
    }
    if (source.endsTerminal() && !translation.endsTerminal()) problems += "Übersetzung endet ohne Satzzeichen - evtl. unvollständig"
    return problems
}

/** Alte Hinweise bereinigen: der frühere „endet ohne Satzzeichen“-Alarm war bei deutschen Anführungszeichen falsch. */
fun dropLegacyNotes(notes: List<String>, source: String, translation: String): List<String> =
    if (source.endsTerminal() && !translation.endsTerminal()) notes else notes.filterNot { it.startsWith(LEGACY_TERMINAL_NOTE) }

/** Ergebnis eines Abschnitts. [warnings] sind für den Benutzer bestimmt (Hinweisliste). */
data class ChunkResult(
    val index: Int,
    val source: String,
    val translation: String,
    val warnings: List<String> = emptyList(),
)

/**
 * Die letzten Absätze von Original und Übersetzung als Paar. Nur wenn beide gleich viele Absätze haben,
 * sonst ließe sich nicht sagen, welcher Satz zu welchem gehört - dann lieber kein Kontext.
 */
fun buildContext(source: String, translation: String, budget: Int = CONTEXT_CHARS): Context? {
    val src = splitParagraphs(removeImageTokens(source)) // Bildplatzhalter gehören nicht in den Kontext
    val out = splitParagraphs(removeImageTokens(translation))
    if (src.isEmpty() || src.size != out.size) return null
    var taken = 0
    var size = 0
    for (paragraph in src.asReversed()) {
        if (taken > 0 && size + paragraph.length > budget) break
        taken++
        size += paragraph.length
    }
    return src.takeLast(taken).joinToString("\n\n") to out.takeLast(taken).joinToString("\n\n")
}

/**
 * Manche Modelle übersetzen den Kontext erneut mit; dann steht er vorn in der Ausgabe.
 * Bleibt nach dem Abschneiden nichts übrig, war es keine Wiederholung und die Ausgabe bleibt.
 */
internal fun stripContextEcho(text: String, contextTranslation: String): String {
    val echo = contextTranslation.trim()
    if (echo.isNotEmpty() && text.startsWith(echo)) {
        return text.substring(echo.length).trimStart().ifEmpty { text }
    }
    return text
}

/** Prüft, ob der Review-Dialog das Glossar noch ändern soll (nur bei Chat-Modellen mit KI-Vorschlag). */
typealias GlossaryReview = suspend (Map<String, String>) -> Map<String, String>

/**
 * [onRetry] meldet eine Wiederholung nach einem vorübergehenden Verbindungsfehler (Versuch, Grund). Ein begonnener
 * Stream wird dabei verworfen: der Aufrufer sollte den bisher angezeigten Text des Abschnitts zurücksetzen.
 */
class TranslationPipeline(
    private val backend: LlmBackend,
    private val config: Config,
    private val onRetry: ((attempt: Int, reason: String) -> Unit)? = null,
) {

    /**
     * Bei Chat-Modellen: gespeichertes Glossar plus KI-Vorschlag aus dem ersten Abschnitt, den [review]
     * korrigieren darf. TranslateGemma ist kein Chat-Modell und schlägt nichts vor - dort pflegt der Benutzer
     * das Glossar selbst, es wird unverändert zurückgegeben.
     */
    suspend fun buildGlossary(chunks: List<Chunk>, stored: Map<String, String>, review: GlossaryReview? = null): Map<String, String> {
        if (config.isTranslateGemma || chunks.isEmpty()) return stored
        val proposal = try {
            val reply = backend.chat(
                config.model, listOf(ChatMessage("user", glossaryRequest(chunks[0].text, config.langTarget))),
                maxTokens = 1024,
            )
            parseGlossary(reply.text)
        } catch (e: LlmException) {
            emptyMap()
        }
        val merged = mergeGlossary(stored, proposal)
        return review?.invoke(merged) ?: merged
    }

    /**
     * Mit [onDelta] wird gestreamt: jedes neue Textstück des ersten Übersetzungsversuchs geht sofort an
     * onDelta(chunk, text). Das endgültige Ergebnis kann davon abweichen (Wiederholung, Teilung,
     * Überschriften-Korrektur) und ersetzt den Streamtext. Abbrechen (Coroutine) wirkt auch mitten im Abschnitt.
     * [initialContext] ist der Kontext für den ersten Abschnitt, wenn eine Übersetzung fortgesetzt wird.
     */
    fun translate(
        chunks: List<Chunk>, glossary: Map<String, String> = emptyMap(),
        initialContext: Context? = null, onDelta: ((Chunk, String) -> Unit)? = null, // onDelta zuletzt: Lambda am Ende bleibt möglich
    ): Flow<ChunkResult> = flow {
        var previous: ChunkResult? = null
        for (chunk in chunks) {
            val context = when {
                !config.useContext -> null
                previous != null -> buildContext(previous.source, previous.translation)
                else -> initialContext
            }
            val stream = onDelta?.let { callback -> { delta: String -> callback(chunk, delta) } }
            val result = translateChunk(chunk, glossary, context, stream)
            previous = result
            emit(result)
        }
    }

    suspend fun translateChunk(
        chunk: Chunk, glossary: Map<String, String>, context: Context? = null,
        onDelta: ((String) -> Unit)? = null,
    ): ChunkResult {
        // Bildplatzhalter sieht das Modell nie: heraus vor dem Übersetzen, danach an dieselbe Stelle zurück
        val split = extractImages(chunk.text)
        if (split.text.isBlank()) return ChunkResult(chunk.index, chunk.text, reinsertImages("", split)) // nur Bilder
        val (translated, translatedWarnings) = translateText(split.text, glossary, context, depth = 0, onDelta = onDelta)
        val (text, warnings) = withPronounsFixed(split.text, translated, translatedWarnings)
        return ChunkResult(chunk.index, chunk.text, reinsertImages(restoreHeadings(split.text, text), split), warnings)
    }

    /** Englisch → Deutsch: „she“ nie als „er“ (siehe Pronouns.kt). */
    private fun withPronounsFixed(source: String, text: String, warnings: List<String>): Pair<String, List<String>> {
        if (!config.checkPronouns) return text to warnings
        val (fixed, count) = fixPronouns(source, text, config.langSource, config.langTarget)
        return if (count == 0) text to warnings else fixed to (warnings + (REPAIRED_PREFIX + "$count Pronomen angepasst (er → sie)"))
    }

    /**
     * Übersetzt einen Abschnitt neu und sichert die Zuordnung: in kleinen Absatzgruppen, jede Gruppe mit dem Ergebnis
     * der vorigen als Kontext. Stimmt eine Gruppe nicht, wird sie Absatz für Absatz übersetzt. Für den Knopf
     * „Prüfen und reparieren“; [context] ist der Kontext vom Vorgängerabschnitt (oder null).
     */
    suspend fun repairChunk(chunk: Chunk, glossary: Map<String, String>, context: Context? = null): ChunkResult {
        val split = extractImages(chunk.text)
        if (split.text.isBlank()) return ChunkResult(chunk.index, chunk.text, reinsertImages("", split))
        val text = translateInGroups(split.text, glossary, context)
        val warnings = check(split.text, Completion(text, "stop"), relevantTerms(glossary, split.text)).toMutableList()
        if (warnings.none { it.startsWith("Absatzzahl") }) warnings.add(0, REPAIRED_PREFIX + "Abschnitt in kleinen Gruppen neu übersetzt")
        val (fixedText, allWarnings) = withPronounsFixed(split.text, text, warnings)
        return ChunkResult(chunk.index, chunk.text, reinsertImages(restoreHeadings(split.text, fixedText), split), allWarnings)
    }

    /** Teilt die Absätze in Gruppen (höchstens [GROUP_MAX_PARAGRAPHS] Absätze und etwa [GROUP_MAX_CHARS] Zeichen). */
    private fun paragraphGroups(paragraphs: List<String>): List<List<String>> {
        val groups = mutableListOf<MutableList<String>>()
        var size = 0
        for (paragraph in paragraphs) {
            val current = groups.lastOrNull()
            if (current == null || current.size >= GROUP_MAX_PARAGRAPHS || size + paragraph.length > GROUP_MAX_CHARS) {
                groups.add(mutableListOf(paragraph))
                size = paragraph.length
            } else {
                current.add(paragraph)
                size += paragraph.length
            }
        }
        return groups
    }

    private suspend fun translateInGroups(text: String, glossary: Map<String, String>, context: Context?): String {
        var rolling = context
        val outputs = mutableListOf<String>()
        for (group in paragraphGroups(splitParagraphs(text))) {
            val source = group.joinToString("\n\n")
            var out = generate(source, relevantTerms(glossary, source), rolling, temperature = 0.0).text
            if (group.size > 1 && structureProblem(source, out) != null) {
                // Die Gruppe passt nicht: Absatz für Absatz, dann ist die Zuordnung gesichert
                val single = mutableListOf<String>()
                var inner = rolling
                for (paragraph in group) {
                    val one = generate(paragraph, relevantTerms(glossary, paragraph), inner, temperature = 0.0).text
                    single.add(one)
                    inner = if (config.useContext) buildContext(paragraph, one) else null
                }
                out = single.joinToString("\n\n")
            }
            outputs.add(out)
            rolling = if (config.useContext) buildContext(source, out) else null
        }
        return outputs.joinToString("\n\n")
    }

    private suspend fun translateText(
        text: String, glossary: Map<String, String>, context: Context?, depth: Int,
        onDelta: ((String) -> Unit)? = null,
    ): Pair<String, List<String>> {
        val terms = relevantTerms(glossary, text)
        val completion = generate(text, terms, context, temperature = 0.0, onDelta = onDelta)

        // Abgeschnitten: eine Wiederholung mit identischen Parametern lieferte dasselbe Ergebnis,
        // deshalb den Text halbieren und die Hälften einzeln übersetzen.
        if (completion.finishReason == "length" && depth < MAX_SPLIT_DEPTH && text.length > MIN_SPLITTABLE_CHARS) {
            val parts = splitIntoChunks(text, text.length / 2 + 100)
            if (parts.size > 1) {
                val outputs = mutableListOf<String>()
                val warnings = mutableListOf("Abschnitt wegen Token-Limit geteilt und neu übersetzt")
                var partContext = context
                for (part in parts) {
                    val (out, partWarnings) = translateText(part.text, glossary, partContext, depth + 1)
                    outputs.add(out)
                    partContext = if (config.useContext) buildContext(part.text, out) else null
                    warnings.addAll(partWarnings.filter { it !in warnings })
                }
                return outputs.joinToString("\n\n") to warnings
            }
        }

        // Absätze verschluckt/verschoben: eine Wiederholung hilft selten, gezielt in kleinen Gruppen neu übersetzen
        val structure = structureProblem(text, completion.text)
        if (structure != null && completion.finishReason != "length") {
            val repaired = translateInGroups(text, glossary, context)
            val rest = check(text, Completion(repaired, "stop"), terms)
            return repaired to if (rest.any { it.startsWith("Absatzzahl") }) rest else listOf(REPAIRED_PREFIX + structure) + rest
        }
        val warnings = check(text, completion, terms)
        if (warnings.isNotEmpty() && completion.finishReason != "length") {
            val retry = generate(text, terms, context, temperature = RETRY_TEMPERATURE)
            val retryWarnings = check(text, retry, terms)
            if (retryWarnings.size < warnings.size) return retry.text to retryWarnings
        }
        return completion.text to warnings
    }

    private suspend fun generate(
        text: String, terms: Map<String, String>, context: Context?, temperature: Double,
        onDelta: ((String) -> Unit)? = null,
    ): Completion {
        val cfg = config
        var completion = retryingOnConnectionErrors {
            if (cfg.translateGemmaChat) {
                backend.chat(
                    cfg.model, gemmaMessages(text, cfg.langSource, cfg.langTarget, terms, context, cfg.checkPronouns, cfg.address),
                    maxTokens = MAX_OUTPUT_TOKENS, temperature = temperature, onDelta = onDelta,
                )
            } else if (cfg.isTranslateGemma) {
                backend.complete(
                    cfg.model, gemmaPrompt(text, cfg.langSource, cfg.langTarget, terms, context, cfg.checkPronouns, cfg.address),
                    maxTokens = MAX_OUTPUT_TOKENS, temperature = temperature, stop = GEMMA_STOP, onDelta = onDelta,
                )
            } else {
                val system = chatSystemPrompt(cfg.translationPrompt, cfg.langSource, cfg.langTarget, terms, cfg.address)
                backend.chat(
                    cfg.model, chatMessages(system, text, context),
                    maxTokens = MAX_OUTPUT_TOKENS, temperature = temperature, onDelta = onDelta,
                )
            }
        }
        if (context != null) completion = completion.copy(text = stripContextEcho(completion.text, context.second))
        return completion
    }

    /** Wiederholt nur vorübergehende Verbindungsfehler; alles andere (und der letzte Fehlschlag) geht nach oben. */
    private suspend fun <T> retryingOnConnectionErrors(call: suspend () -> T): T {
        var attempt = 0
        while (true) {
            try {
                return call()
            } catch (e: LlmException) {
                if (!e.transient || attempt >= CONNECTION_RETRY_DELAYS_MS.size) throw e
                onRetry?.invoke(attempt + 1, e.message.orEmpty())
                delay(CONNECTION_RETRY_DELAYS_MS[attempt])
                attempt++
            }
        }
    }

    private fun check(source: String, completion: Completion, terms: Map<String, String>): List<String> {
        val warnings = mutableListOf<String>()
        if (completion.finishReason == "length") warnings.add("Ausgabe abgeschnitten (Token-Limit)")
        warnings += translationProblems(source, completion.text)
        if (completion.text.isNotEmpty()) {
            warnings += missingTerms(terms, completion.text).map { "Glossar nicht eingehalten: $it → ${terms.getValue(it)}" }
        }
        return warnings
    }
}

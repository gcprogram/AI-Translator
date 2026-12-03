package app.aitranslator.core

import kotlin.math.abs

/**
 * Prüfschritt nach der Texterkennung: unbekannte Wörter finden, Qualität schätzen, eine Textstelle auf der Seite wiederfinden.
 * Gegenstück zu translator/ocr_check.py, die Tests spiegeln sich.
 *
 * Wörterlisten: FrequencyWords (Häufigkeitslisten aus Untertiteln, Inhalt CC-BY-SA 4.0), volle Liste, nur Wörter mit mindestens drei
 * Vorkommen. Deutsche Komposita werden zerlegt, Glossar und eigenes Wörterbuch zählen als bekannt. Ohne Liste (ja, zh, ko) wird nichts
 * markiert. Die Liste liegt als sortiertes Array vor (Binärsuche): spart am Handy gegenüber einer Menge viel Arbeitsspeicher.
 */
object OcrWordLists {
    const val MIN_COUNT = 3
    val SIZES: Map<String, Long> = mapOf("de" to 17_479_451L, "en" to 19_977_552L, "fr" to 10_161_151L, "es" to 14_547_688L)

    fun url(code: String) = "https://raw.githubusercontent.com/hermitdave/FrequencyWords/master/content/2018/$code/${code}_full.txt"
    fun fileName(code: String) = "words_$code.txt"
    fun has(code: String) = code in SIZES

    /** Zeilen „wort anzahl“ → Wörter (klein geschrieben) mit mindestens [minCount] Vorkommen. */
    fun filter(lines: Sequence<String>, minCount: Int = MIN_COUNT): List<String> = lines.mapNotNull { line ->
        val trimmed = line.trim()
        val cut = trimmed.lastIndexOf(' ')
        if (cut <= 0) return@mapNotNull null
        val count = trimmed.substring(cut + 1).toIntOrNull() ?: return@mapNotNull null
        if (count >= minCount) trimmed.substring(0, cut).lowercase() else null
    }.toList()
}

/** Eine erkannte Seite für die Prüfansicht: Vorschaubild (JPEG, schon gedreht) und die Zeilen mit Lage (Einheiten wie [width]/[height]). */
class PageView(val image: ByteArray, val width: Double, val height: Double, val lines: List<PageLine>)

data class PageLine(val x0: Double, val y0: Double, val x1: Double, val y1: Double, val text: String)

/** Ein verdächtiges Wort im Text: [start] bis [end] (exklusiv). */
data class OcrProblem(val start: Int, val end: Int, val word: String)

class WordChecker(words: Collection<String>, val extra: MutableSet<String> = mutableSetOf(), private val compounds: Boolean = false) {
    private val sorted: Array<String> = words.toTypedArray().also { it.sort() }

    val available: Boolean get() = sorted.isNotEmpty()

    private fun contains(word: String) = sorted.binarySearch(word) >= 0 || word in extra

    fun isKnown(word: String, depth: Int = 0): Boolean {
        val lower = word.lowercase()
        if (contains(lower)) return true
        if (!compounds || depth > 2 || lower.length < 6) return false
        for (i in 3..lower.length - 3) {
            val head = lower.substring(0, i)
            val tail = lower.substring(i)
            for (part in listOf(head, if (head.endsWith("s")) head.dropLast(1) else "")) { // Fugen-s: „Arbeits|zimmer“
                if (part.length >= 3 && contains(part) && (contains(tail) || (tail.length >= 6 && isKnown(tail, depth + 1)))) return true
            }
        }
        return false
    }

    /** true = bekannt, false = verdächtig, null = zählt nicht (Zahl, Einbuchstabenwort). */
    fun checkToken(token: String): Boolean? {
        val parts = token.replace(APOSTROPHE, "").split('-', '‐').filter { it.isNotEmpty() }
        val withNumber = parts.any { DIGITS.matches(it) } // „D-53489“: Buchstabe vor einer Nummer
        var verdict: Boolean? = null
        for (part in parts) {
            if (DIGITS.matches(part) || NUMBER_SUFFIX.matches(part.lowercase())) continue
            if (!LETTERS.matches(part)) return false // Ziffern mitten im Wort: „1SSt“
            if (part.length < 2) {
                if (!withNumber && part !in SINGLE_LETTERS && part.lowercase() !in SINGLE_LETTERS) return false
                continue
            }
            if (!isKnown(part)) return false
            verdict = true
        }
        return verdict
    }

    fun problems(text: String): List<OcrProblem> {
        if (!available) return emptyList()
        return TOKEN.findAll(text).filter { !inUrl(text, it.range.first, it.range.last + 1) && checkToken(it.value) == false }
            .map { OcrProblem(it.range.first, it.range.last + 1, it.value) }.toList()
    }

    /** (bekannte, geprüfte) Wörter. */
    fun quality(text: String): Pair<Int, Int> {
        if (!available) return 0 to 0
        var known = 0
        var total = 0
        for (m in TOKEN.findAll(text)) {
            if (inUrl(text, m.range.first, m.range.last + 1)) continue
            val verdict = checkToken(m.value) ?: continue
            total++
            if (verdict) known++
        }
        return known to total
    }

    companion object {
        val TOKEN = Regex("[\\p{L}\\p{N}](?:[\\p{L}\\p{N}'’\\-]*[\\p{L}\\p{N}])?")
        private val LETTERS = Regex("\\p{L}+")
        private val DIGITS = Regex("[0-9]+")
        private val NUMBER_SUFFIX = Regex("[0-9]+[a-zäöüß]{1,2}")
        private val APOSTROPHE = Regex("['’](?:s|n|t|re|ll|ve|d|m)$", RegexOption.IGNORE_CASE)
        private val URLISH = Regex("(?:://|www\\.|@|\\.(?:de|com|org|net|at|ch)(?![\\p{L}]))", RegexOption.IGNORE_CASE)
        const val SINGLE_LETTERS = "aàáeéiíoóuúyI"

        private fun inUrl(text: String, start: Int, end: Int): Boolean {
            var left = start
            while (left > 0 && !text[left - 1].isWhitespace()) left--
            var right = end
            while (right < text.length && !text[right].isWhitespace()) right++
            return URLISH.containsMatchIn(text.substring(left, right))
        }

        fun qualityText(known: Int, total: Int): String =
            if (total == 0) "Qualität: nicht schätzbar (keine Wörterliste oder kein Text)"
            else "Qualität: ${Math.round(100.0 * known / total)} % ($known von $total Wörtern bekannt)"

        private fun squash(text: String) = text.lowercase().filter { it.isLetterOrDigit() }

        /** Seite und Zeile, auf der [word] mit dem umgebenden Text [context] steht; Seiten nahe [start] gewinnen bei Gleichstand. */
        fun locate(pages: List<PageView>, word: String, context: String, start: Int = 0): Pair<Int, Int>? {
            val key = squash(word)
            if (key.isEmpty()) return null
            val around = squash(context)
            val grams = (0 until maxOf(around.length - 3, 1)).map { around.substring(it, minOf(it + 4, around.length)) }.toSet()
            var best: Triple<Double, Int, Int>? = null
            pages.forEachIndexed { p, page ->
                page.lines.forEachIndexed { i, line ->
                    val flat = squash(line.text)
                    if (key !in flat) return@forEachIndexed
                    val score = grams.count { it.isNotEmpty() && it in flat } - 0.01 * abs(p - start)
                    if (best == null || score > best!!.first) best = Triple(score, p, i)
                }
            }
            return best?.let { it.second to it.third }
        }
    }
}

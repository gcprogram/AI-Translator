package app.aitranslator.core

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * Aus erkannten Textzeilen (mit Lage auf der Seite) Fließtext machen. Gegenstück zu translator/ocr_layout.py, die Tests spiegeln sich.
 *
 * Je Seite: Störzeilen weg (Striche am Bundsteg, einzelne Zeichen), Seitenzahlen und wiederkehrende Kopfzeilen weg, Fußnoten
 * abtrennen, Lesereihenfolge (OCR-Seiten: die von Tesseract, sonst eigene Spaltenerkennung), Stücke einer Zeile verbinden.
 * Über alle Seiten: Absätze (Einzug, Abstand, kurze Zeile mit Satzende), Trennungen, Fortsetzung über Seiten- und Spaltengrenzen,
 * große Zeilen als Überschrift (`#`). Abbildungen sind Zeilen mit [OcrLine.image] und werden zu `[[Bild n]]`.
 */
class OcrLine(
    var x0: Double, var y0: Double, var x1: Double, var y1: Double,
    var text: String = "",
    val image: Int? = null,
    /** Endet am Rand des Originalbildes (abgeschnitten, meist die Nachbarseite auf einem Foto). */
    var cut: Boolean = false,
) {
    var group = 0
    var left = 0.0
    var right = 0.0
    val h: Double get() = max(y1 - y0, 0.1)
    val cy: Double get() = (y0 + y1) / 2
}

class OcrPage(
    var lines: MutableList<OcrLine>,
    val width: Double,
    val height: Double,
    /** Zeilen stehen schon in Lesereihenfolge (Tesseract erkennt Spalten selbst). */
    val ordered: Boolean = false,
) {
    var footnotes: List<OcrLine> = emptyList()
    /** Gedruckte Seitenzahl (nur bei Bildordnern gesucht, zum Sortieren). */
    var number: Int? = null
}

object OcrLayout {
    /** Satzende (auch deutsche Anführungen »…« und „…“, Klammer, CJK). */
    private const val TERMINAL = ".!?…:;»«\"”“’)]。！？」』"
    private val WORD = Regex("\\p{L}+")
    private val PAGE_NUMBER = Regex("^[-–—. ]*(?:[0-9]{1,4}|[ivxlcIVXLC]{1,7})[-–—. ]*$")
    private val DIGITS = Regex("[0-9]+")
    private val SPACES = Regex("$WS+")
    private const val JUNK = "|{}[]<>_~^\\/©®¥§"

    const val INDENT = 0.8
    const val GAP = 1.6
    const val SHORT_LINE = 0.12
    const val HEADING = 1.5
    const val HEADING_TOP = 2.0
    const val FOOTNOTE = 0.85
    const val TABLE_GAP = 2.5
    const val EDGE = 0.12
    /** Zeilenhöhe (in üblichen Zeilenhöhen), ab der eine Zeile am Absatzanfang eine Initiale enthalten kann. */
    const val INITIAL = 1.4

    /** Leerraum vereinheitlichen; allein stehende Striche „|“ fallen weg (Seiten- oder Fotorand: „| MINDSET“). */
    fun cleanText(text: String): String =
        text.replace('­', '-').split(SPACES).filter { w -> w.isNotEmpty() && w.any { it != '|' && it != '¦' } }.joinToString(" ")

    fun letters(text: String): Int = WORD.findAll(text).sumOf { it.value.length }

    fun median(values: List<Double>, default: Double = 0.0): Double {
        if (values.isEmpty()) return default
        val sorted = values.sorted()
        val mid = sorted.size / 2
        return if (sorted.size % 2 == 1) sorted[mid] else (sorted[mid - 1] + sorted[mid]) / 2
    }

    fun bodyHeight(lines: List<OcrLine>): Double {
        val text = lines.filter { it.image == null }
        val long = text.filter { it.text.length >= 10 }.map { it.h }
        return median(long.ifEmpty { text.map { it.h } }, 10.0)
    }

    /** Sieht die Zeile nach echtem Text aus (nicht nach Zeichen, die die OCR in einem Bild „gesehen“ hat)? */
    fun isGoodLine(text: String): Boolean {
        val words = WORD.findAll(text).map { it.value }.toList()
        val total = words.sumOf { it.length }
        if (total < 5) return false
        val real = words.filter { it.length >= 2 }.sumOf { it.length }
        if (words.none { it.length >= 3 }) return false // „x ur. vo“, „al g DA“
        return real >= 0.6 * total && total >= 0.5 * text.replace(" ", "").length
    }

    // --- Störzeilen, Seitenzahlen, Kopfzeilen, Fußnoten -----------------------------------------

    private fun textHull(lines: List<OcrLine>): Pair<Double, Double>? {
        val long = lines.filter { it.image == null && it.text.length >= 20 }
        if (long.isEmpty()) return null
        return long.minOf { it.x0 } to long.maxOf { it.x1 }
    }

    fun removeNoise(lines: List<OcrLine>): MutableList<OcrLine> {
        val raw = lines.associateWith { it.text } // mit Strichen: „| az“ ist ein Fetzen vom Rand, auch wenn „|“ beim Säubern wegfällt
        lines.forEach { it.text = cleanText(it.text) }
        val hull = textHull(lines)
        val h = bodyHeight(lines)
        val kept = mutableListOf<OcrLine>()
        for (ln in lines) {
            if (ln.image != null) { kept += ln; continue }
            val text = ln.text
            val n = letters(text)
            val digitsOnly = text.isNotEmpty() && PAGE_NUMBER.matches(text)
            val visible = text.replace(" ", "").length
            when {
                text.isEmpty() || (n == 0 && !digitsOnly) -> continue
                !digitsOnly && text.length <= 3 && n < 2 -> continue
                n <= 3 && raw.getValue(ln).any { it in JUNK } -> continue // „| az“: Striche und Klammern von Rändern und Schatten
                !digitsOnly && text.length < 12 && n < 0.5 * visible -> continue
                hull != null && text.length < 15 && (ln.x1 < hull.first - 1.5 * h || ln.x0 > hull.second + 1.5 * h) -> continue
            }
            kept += ln
        }
        return kept
    }

    /**
     * Spalten aus abgeschnittenen Zeilen fallen weg: Fotos zeigen oft einen Streifen der Nachbarseite, deren Zeilen am Bildrand
     * enden. Die Spalte mit dem meisten Text bleibt immer (auch wenn sie knapp fotografiert wurde).
     */
    fun removeCutColumns(lines: List<OcrLine>): MutableList<OcrLine> {
        val text = lines.filter { it.image == null }
        if (text.none { it.cut }) return lines.toMutableList()
        val parent = IntArray(text.size) { it }
        fun find(i: Int): Int {
            var n = i
            while (parent[n] != n) { parent[n] = parent[parent[n]]; n = parent[n] }
            return n
        }
        for (i in text.indices) for (j in i + 1 until text.size) {
            val a = text[i]
            val b = text[j]
            if (min(a.x1, b.x1) - max(a.x0, b.x0) > 0.3 * min(a.x1 - a.x0, b.x1 - b.x0)) parent[find(j)] = find(i)
        }
        val columns = text.indices.groupBy { find(it) }.values.map { ids -> ids.map { text[it] } }
        val main = columns.maxBy { col -> col.sumOf { letters(it.text) } }
        val dropped = columns.filter { it !== main && it.count { ln -> ln.cut } * 2 >= it.size }.flatten().toSet()
        return lines.filterNot { it in dropped }.toMutableList()
    }

    fun removePageNumbers(page: OcrPage) {
        val h = bodyHeight(page.lines)
        val top = page.height * EDGE
        val bottom = page.height * (1 - EDGE)
        val text = page.lines.filter { it.image == null }.sortedBy { it.y0 }
        val edge = (text.take(2) + text.takeLast(2)).toSet()
        page.lines = page.lines.filterNot { ln ->
            ln.image == null && ln in edge && PAGE_NUMBER.matches(ln.text) && (ln.y1 <= top || ln.y0 >= bottom) && ln.h < HEADING * h
        }.toMutableList()
    }

    private val ARABIC = Regex("^[^\\p{L}\\p{N}_]*(\\d{1,4})[^\\p{L}\\p{N}_]*$") // Striche/Punkte/Ränder („– 63 –“, „64|“) drumherum
    const val MAX_GAP_SEARCH = 1000

    /** Text, der nur aus einer Seitenzahl besteht („63“, „– 63 –“), als Zahl. */
    fun parsePageNumber(text: String): Int? =
        ARABIC.matchEntire(text.trim())?.groupValues?.get(1)?.toInt()?.takeIf { it > 0 }

    /**
     * Nur Android: Tesseract4Android liest im Seitenzusammenhang (PSM_AUTO) Ziffern manchmal falsch („3. Kapitel“ → „5. Kapitel“),
     * einzeln gelesen stimmt die Zeile. Übernommen wird aus der einzeln gelesenen Zeile [again] nur, was an derselben Stelle wieder
     * eine Ziffer ist; alles andere muss gleich sein (sonst wird aus einer Müllzeile anderer Müll). Null = nichts zu ändern.
     */
    fun fixDigits(text: String, again: String): String? {
        val old = text.trim().split(WS_RUN)
        val new = again.trim().split(WS_RUN)
        if (old.size != new.size) return null
        var changed = false
        for ((a, b) in old.zip(new)) {
            if (a == b) continue
            if (a.length != b.length) return null
            for (i in a.indices) if (a[i] != b[i] && !(a[i].isDigit() && b[i].isDigit())) return null
            changed = true
        }
        return if (changed) new.joinToString(" ") else null
    }
    private val WS_RUN = Regex("[\\s\\p{Z}]+")

    /** Gedruckte Seitenzahl (arabisch) aus den Zeilen oben oder unten auf der Seite, wie [removePageNumbers] sie findet. */
    fun pageNumber(page: OcrPage): Int? {
        val h = bodyHeight(page.lines)
        val top = page.height * EDGE
        val bottom = page.height * (1 - EDGE)
        val text = page.lines.filter { it.image == null && cleanText(it.text).isNotEmpty() }.sortedBy { it.y0 }
        for (ln in text.takeLast(2) + text.take(2)) {
            val number = parsePageNumber(cleanText(ln.text)) ?: continue
            if ((ln.y1 <= top || ln.y0 >= bottom) && ln.h < HEADING * h) return number
        }
        return null
    }

    /**
     * Reihenfolge der Seiten (Indizes) nach gedruckter Seitenzahl. Seiten ohne Zahl (Kapitelanfänge, nicht gelesen) bekommen, je Lauf
     * zwischen zwei Seiten mit Zahl, freie Nummern: zuerst dazwischen, dann davor (absteigend), dann danach (am Ende nur danach). Ein
     * Kapitelanfang ohne Zahl, der beim Fotografieren hinter Seite 63 geriet, obwohl 64 folgt, wird so 62. Mit weniger als zwei
     * Seitenzahlen bleibt alles, wie es ist; gleiche Zahlen behalten ihre Reihenfolge. Zahlen weit weg von den übrigen (mehr als
     * dreimal so viele Seiten wie Bilder vom Median) gelten als verlesen („76“ aus einem Inhaltsverzeichnis) und fallen weg.
     */
    fun pageOrder(input: List<Int?>): List<Int> {
        val known = input.filterNotNull().sorted()
        val numbers = if (known.isEmpty()) input else {
            val mid = known[known.size / 2]
            input.map { n -> n?.takeIf { abs(it - mid) <= 3 * input.size + 5 } }
        }
        if (numbers.count { it != null } < 2) return input.indices.toList()
        val keys = numbers.toMutableList()
        val taken = numbers.filterNotNull().toMutableSet()
        var i = 0
        while (i < numbers.size) {
            if (numbers[i] != null) { i++; continue }
            var end = i
            while (end < numbers.size && numbers[end] == null) end++
            val prev = (i - 1 downTo 0).firstNotNullOfOrNull { numbers[it] }
            val next = if (end < numbers.size) numbers[end] else null
            val need = end - i
            val free = mutableListOf<Int>()
            if (prev != null && next != null) free += (prev + 1 until next).filter { it !in taken }.take(need)
            val low = prev ?: next!!
            var k = low - 1
            while (next != null && free.size < need && low - k < MAX_GAP_SEARCH) { // am Ende: nur danach; Schlüssel ≤ 0 sind erlaubt
                if (k !in taken) free += k
                k--
            }
            k = (next ?: prev!!) + 1
            while (free.size < need) {
                if (k !in taken) free += k
                k++
            }
            for ((j, n) in (i until end).zip(free.sorted())) {
                keys[j] = n
                taken += n
            }
            i = end
        }
        return numbers.indices.sortedWith(compareBy({ keys[it]!! }, { it }))
    }

    private fun headerKey(text: String): String = text.replace(DIGITS, "").trim(' ', '-', '–', '—', '.', '|').lowercase()

    fun removeRunningHeaders(pages: List<OcrPage>) {
        if (pages.size < 3) return
        val candidates = mutableListOf<Triple<OcrPage, OcrLine, String>>()
        for (page in pages) {
            val text = page.lines.filter { it.image == null }.sortedBy { it.y0 }
            for (ln in (text.take(1) + text.takeLast(1)).distinct()) {
                val inEdge = ln.y1 <= page.height * EDGE || ln.y0 >= page.height * (1 - EDGE)
                val key = headerKey(ln.text)
                if (inEdge && ln.text.length in 1..70 && key.length >= 3) candidates += Triple(page, ln, key)
            }
        }
        val counts = candidates.groupingBy { it.third }.eachCount()
        val limit = max(3, (pages.size * 0.3).toInt())
        for ((page, ln, key) in candidates) if ((counts[key] ?: 0) >= limit) page.lines.remove(ln)
    }

    fun splitFootnotes(page: OcrPage) {
        val text = page.lines.filter { it.image == null }.sortedBy { it.y0 }
        if (text.size < 3) return
        val h = bodyHeight(text)
        val pitch = pitch(text, h)
        val limit = page.height * 0.65
        for (i in text.size - 1 downTo 1) {
            val upper = text[i - 1]
            val lower = text[i]
            if (lower.y0 < limit) break
            if (lower.y0 - upper.y1 > max(pitch - h, 0.0) + 0.8 * h) {
                val notes = text.subList(i, text.size).toList()
                if (median(notes.map { it.h }) < FOOTNOTE * h && notes.size < text.size / 2.0) {
                    page.footnotes = notes
                    page.lines = page.lines.filterNot { it in notes }.toMutableList()
                }
                return
            }
        }
    }

    private fun pitch(lines: List<OcrLine>, h: Double): Double {
        val steps = lines.zipWithNext { a, b -> b.y0 - a.y0 }.filter { it > 0.5 * h && it < 2.5 * h }
        return median(steps, 1.3 * h)
    }

    // --- Spalten und Lesereihenfolge --------------------------------------------------------------

    private fun sameRow(a: OcrLine, b: OcrLine): Boolean = min(a.y1, b.y1) - max(a.y0, b.y0) > 0.5 * min(a.h, b.h)

    private fun findGutter(lines: List<OcrLine>): Double? {
        val text = lines.filter { it.image == null }
        if (text.size < 6) return null
        val left = text.minOf { it.x0 }
        val right = text.maxOf { it.x1 }
        val width = right - left
        if (width <= 0) return null
        val h = bodyHeight(text)
        val steps = 100
        val xs = (0..steps).map { k -> left + width * (0.25 + 0.5 * k / steps) }
        val counts = xs.map { x -> text.count { it.x0 < x - 1 && it.x1 > x + 1 } }
        val fewest = counts.min()
        if (fewest > max(1, (0.15 * text.size).toInt())) return null
        var bestStart = 0
        var bestLen = 0
        var run = 0
        counts.forEachIndexed { k, count ->
            run = if (count == fewest) run + 1 else 0
            if (run > bestLen) { bestStart = k - run + 1; bestLen = run }
        }
        val gutter = xs[bestStart + (bestLen - 1) / 2]
        val lefts = text.filter { it.x1 <= gutter + 1 }
        val rights = text.filter { it.x0 >= gutter - 1 }
        if (lefts.size < 3 || rights.size < 3) return null
        val sideBySide = lefts.count { a -> rights.any { b -> abs(a.cy - b.cy) < h } }
        if (sideBySide < 2) return null
        val gap = rights.minOf { it.x0 } - lefts.maxOf { it.x1 }
        return if (gap > -0.5 * h) gutter else null
    }

    /** Lesereihenfolge für Seiten mit echtem Text: Spalten links nach rechts, Zeilen über die ganze Breite trennen Bänder. */
    fun orderLines(lines: List<OcrLine>, counter: IntArray = intArrayOf(0), depth: Int = 0): MutableList<OcrLine> {
        val sorted = lines.sortedWith(compareBy({ it.y0 }, { it.x0 }))
        val gutter = if (depth < 2) findGutter(sorted) else null
        if (gutter == null) {
            counter[0]++
            val long = sorted.filter { it.image == null && it.text.length >= 10 }
                .ifEmpty { sorted.filter { it.image == null } }.ifEmpty { sorted }
            val left = long.minOfOrNull { it.x0 } ?: 0.0
            val right = long.maxOfOrNull { it.x1 } ?: 0.0
            for (ln in sorted) { ln.group = counter[0]; ln.left = left; ln.right = right }
            return mergeRows(sorted)
        }
        val ordered = mutableListOf<OcrLine>()
        val bandLeft = mutableListOf<OcrLine>()
        val bandRight = mutableListOf<OcrLine>()
        fun flush() {
            if (bandLeft.isNotEmpty()) ordered += orderLines(bandLeft, counter, depth + 1)
            if (bandRight.isNotEmpty()) ordered += orderLines(bandRight, counter, depth + 1)
            bandLeft.clear()
            bandRight.clear()
        }
        for (ln in sorted) {
            when {
                ln.x0 < gutter - 1 && ln.x1 > gutter + 1 -> {
                    flush()
                    counter[0]++
                    ln.group = counter[0]; ln.left = ln.x0; ln.right = ln.x1
                    ordered += ln
                }
                (ln.x0 + ln.x1) / 2 < gutter -> bandLeft += ln
                else -> bandRight += ln
            }
        }
        flush()
        return ordered
    }

    private fun mergeRows(lines: List<OcrLine>): MutableList<OcrLine> {
        val rows = mutableListOf<MutableList<OcrLine>>()
        for (ln in lines) {
            val last = rows.lastOrNull()
            if (ln.image == null && last != null && last[0].image == null && sameRow(last[0], ln)) last += ln else rows += mutableListOf(ln)
        }
        val merged = mutableListOf<OcrLine>()
        for (row in rows) {
            if (row.size == 1) { merged += row[0]; continue }
            row.sortBy { it.x0 }
            val h = median(row.map { it.h })
            val text = StringBuilder(row[0].text)
            for ((a, b) in row.zipWithNext()) text.append(if (b.x0 - a.x1 > TABLE_GAP * h) " | " else " ").append(b.text)
            val first = row[0]
            merged += OcrLine(first.x0, row.minOf { it.y0 }, row.maxOf { it.x1 }, row.maxOf { it.y1 }, text.toString()).also {
                it.group = first.group; it.left = first.left; it.right = first.right
            }
        }
        return merged
    }

    /**
     * OCR-Seiten: Reihenfolge der Erkennung behalten (eine Sortierung nach Höhe würde gewölbte Zeilen vermischen). Direkt
     * aufeinanderfolgende Stücke einer Zeile werden verbunden, Fetzen daneben fallen weg, Abbildungen kommen an ihre Stelle.
     */
    fun followOrder(lines: List<OcrLine>): MutableList<OcrLine> {
        val texts = lines.filter { it.image == null }
        val figures = lines.filter { it.image != null }
        val merged = mutableListOf<OcrLine>()
        for (ln in texts) {
            val prev = merged.lastOrNull()
            if (prev != null && sameRow(prev, ln) && ln.x0 >= prev.x1 - 0.5 * min(prev.h, ln.h)) {
                if (!isGoodLine(ln.text) && letters(ln.text) < 4) continue
                if (!isGoodLine(prev.text) && letters(prev.text) < 4) { merged[merged.size - 1] = ln; continue }
                val h = min(prev.h, ln.h)
                val joint = if (ln.x0 - prev.x1 > TABLE_GAP * h) " | " else " "
                merged[merged.size - 1] = OcrLine(prev.x0, min(prev.y0, ln.y0), ln.x1, max(prev.y1, ln.y1), prev.text + joint + ln.text)
            } else {
                merged += ln
            }
        }
        val h = bodyHeight(merged)
        val long = merged.filter { it.text.length >= 20 }
        var group = 1
        merged.forEachIndexed { i, ln ->
            if (i > 0) {
                val p = merged[i - 1]
                if (ln.y0 < p.y0 - 2 * h || ln.x0 > p.x1 || ln.x1 < p.x0) group++ // Sprung nach oben oder zur Seite: nächste Spalte
            }
            ln.group = group
            val column = long.filter { o -> min(o.x1, ln.x1) - max(o.x0, ln.x0) > 0.5 * min(o.x1 - o.x0, ln.x1 - ln.x0) }
            val reference = column.ifEmpty { long }.ifEmpty { listOf(ln) }
            ln.left = reference.minOf { it.x0 }
            ln.right = reference.maxOf { it.x1 }
        }
        for (figure in figures.sortedBy { it.y0 }) {
            val at = merged.indexOfFirst { ln ->
                ln.image == null && ln.y0 >= figure.y1 - 0.5 * h && min(ln.x1, figure.x1) > max(ln.x0, figure.x0)
            }.let { if (it < 0) merged.size else it }
            merged.add(at, figure)
        }
        return merged
    }

    // --- Initialen --------------------------------------------------------------------------------

    /**
     * Eine Initiale (großer Anfangsbuchstabe über mehrere Zeilen): Tesseract liest die erste Zeile samt Initiale als eine hohe Zeile
     * und verliert dabei die kleinen Buchstaben direkt daneben („»W|as in aller Welt“ → „y) Ws in aller Welt“). Der Bereich rechts der
     * Initiale ([x0]…[y1], Seiteneinheiten) wird deshalb noch einmal allein erkannt, der Buchstabe kommt aus der hohen Zeile.
     * [quote]: vor dem Buchstaben stand etwas (meist ein Anführungszeichen, oft als „))“ oder „y)“ gelesen).
     */
    data class InitialSpot(
        val index: Int, val followers: List<Int>,
        val x0: Double, val y0: Double, val x1: Double, val y1: Double,
        val letter: Char, val quote: Boolean,
    )

    /**
     * Großbuchstabe der Initiale aus den ersten zwei Wörtern der hohen Zeile; true, wenn davor noch etwas stand. Das Wort mit dem Buchstaben
     * ist kurz („WW“, „Ws“: die Initiale, höchstens ein Zeichen daneben); ein ganzes Wort („Passives“) heißt eher, dass Tesseract gewölbte
     * Zeilen zu einer hohen verschmolzen hat.
     */
    private fun initialLetter(text: String): Pair<Char, Boolean>? {
        text.split(Regex("[\\s\\p{Z}]+")).filter { it.isNotEmpty() }.take(2).forEachIndexed { k, token ->
            token.forEachIndexed { i, ch ->
                if (ch.isLetter() && ch.isUpperCase()) return if (token.count { it.isLetterOrDigit() } <= 2) ch to (k > 0 || i > 0) else null
            }
        }
        return null
    }

    /**
     * Hohe Zeilen am Absatzanfang mit Zeilen daneben (Mitte in ihrer Höhe, weiter rechts beginnend): dort steht eine Initiale.
     * Tesseract liefert entweder eine hohe Zeile mit der ersten Textzeile und die zweite eingerückt darunter oder (auf entzerrten
     * Seiten) zwei hohe Zeilen nebeneinander: links „» We Gaoshun.“, rechts „as in aller Welt …“.
     */
    fun findInitials(lines: List<OcrLine>): List<InitialSpot> {
        val h = bodyHeight(lines)
        if (h <= 0) return emptyList()
        val spots = mutableListOf<InitialSpot>()
        lines.forEachIndexed { i, line ->
            if (line.image != null || line.h < INITIAL * h || letters(line.text) < 6) return@forEachIndexed
            val (letter, quote) = initialLetter(line.text) ?: return@forEachIndexed
            val followers = lines.indices.filter { j ->
                val o = lines[j]
                j != i && o.image == null && o.cy > line.y0 + 0.3 * h && o.cy < line.y1 + 0.2 * h &&
                    o.x0 > line.x0 + 1.5 * h && o.x0 < line.x1
            }
            if (followers.isEmpty()) return@forEachIndexed
            // nicht weiter nach links: sonst liest die Erkennung den Rand der Initiale mit
            val x0 = followers.minOf { lines[it].x0 } - 0.1 * h
            val x1 = max(line.x1, followers.maxOf { lines[it].x1 }) + 0.3 * h
            val y1 = followers.maxOf { lines[it].y1 } + 0.2 * h
            spots += InitialSpot(i, followers, x0, line.y0 - 0.2 * h, x1, y1, letter, quote)
        }
        return spots
    }

    private fun openingQuote(text: String): String {
        for ((closing, opening) in listOf("«" to "»", "“" to "„", "»" to "«", "”" to "“", "\"" to "\"")) {
            if (closing in text) return opening
        }
        return ""
    }

    private val INITIAL_REST = Regex("^[^\\p{L}\\p{N}_\\s]{1,2}(?=\\p{L})|^\\p{L}?[\\d/|\\\\]{1,2}(?=[a-zäöüßàâçéèêëîïôûùüÿñæœ])")

    /**
     * Ersetzt die hohe Zeile und ihre Nachbarn durch die neu erkannten Zeilen rechts der Initiale, mit dem Buchstaben davor.
     * Unverändert, wenn die neue Erkennung weniger Text liefert als die alte (dann war es wohl keine Initiale).
     */
    fun applyInitial(lines: List<OcrLine>, spot: InitialSpot, found: List<OcrLine>): List<OcrLine> {
        val right = found.filter { it.text.isNotBlank() }.sortedBy { it.y0 }
        if (right.isEmpty()) return lines
        val old = listOf(lines[spot.index]) + spot.followers.map { lines[it] }
        if (letters(right.joinToString(" ") { it.text }) < 0.8 * (letters(old.joinToString(" ") { it.text }) - 2)) return lines
        var first = right[0].text.trim()
        val parts = first.split(Regex("[\\s\\p{Z}]+"), limit = 2)
        first = if (parts.size == 2 && parts[0].length == 1 && !parts[0][0].isLetterOrDigit()) parts[1] // Rest der Initiale („|“, „)“)
        else first.replace(INITIAL_REST, "") // „7/as“ → „as“
        val quote = if (spot.quote) openingQuote(right.joinToString(" ") { it.text }) else ""
        val top = lines[spot.index]
        val replaced = listOf(OcrLine(top.x0, right[0].y0, max(right[0].x1, top.x0), right[0].y1, quote + spot.letter + first, cut = top.cut)) +
            right.drop(1).map { OcrLine(top.x0, it.y0, it.x1, it.y1, it.text, cut = it.cut) }
        val drop = spot.followers.toSet() + spot.index
        return lines.flatMapIndexed { i, ln -> if (i == spot.index) replaced else if (i in drop) emptyList() else listOf(ln) }
    }

    // --- Absätze ----------------------------------------------------------------------------------

    private fun endsHyphen(text: String): Boolean = text.length >= 2 && text.last() in "-‐" && text[text.length - 2].isLetter()

    /**
     * „seuf-“ + „Zend“: Der Wortteil vor dem Strich ist klein (mindestens zwei Buchstaben), die Zeile beginnt groß und klein weiter –
     * die Erkennung hat einen Kleinbuchstaben groß gelesen (z/Z, s/S, w/W sehen gleich aus). Echte Bindestrichwörter haben einen
     * großen ersten Teil („One-Night-Stand“) oder sind ein einzelner Buchstabe („x-Achse“).
     */
    private fun misreadCapital(text: String, line: String): Boolean {
        val part = text.dropLast(1).split(Regex("[\\s\\-‐»«„“\"'(]")).last()
        return part.length >= 2 && part.all { it.isLetter() && it.isLowerCase() } &&
            line.length >= 2 && line[0].isUpperCase() && line[1].isLowerCase()
    }

    private fun join(text: String, line: String): String = when {
        text.isEmpty() -> line
        endsHyphen(text) -> when {
            line.firstOrNull()?.isLowerCase() == true -> text.dropLast(1) + line
            misreadCapital(text, line) -> text.dropLast(1) + line[0].lowercaseChar() + line.substring(1)
            else -> text + line
        }
        else -> "$text $line"
    }

    private fun isFull(line: OcrLine): Boolean {
        val width = max(line.right - line.left, 1.0)
        return line.x1 >= line.right - SHORT_LINE * width
    }

    private fun centeredPair(prev: OcrLine, line: OcrLine, h: Double): Boolean =
        abs((line.x0 + line.x1) - (prev.x0 + prev.x1)) / 2 < 0.5 * h && line.x1 < prev.x1 - INDENT * h

    private fun endsTerminal(text: String) = text.isNotEmpty() && text.last() in TERMINAL

    private fun newParagraph(prev: OcrLine, line: OcrLine, h: Double, pitch: Double): Boolean {
        if (line.text.startsWith("|") || " | " in line.text || " | " in prev.text) return true
        if (max(line.h, prev.h) >= HEADING * h && abs(line.h - prev.h) > 0.3 * h) return true
        if (line.y0 - prev.y0 > GAP * pitch) return true
        if (endsHyphen(prev.text)) return false
        if (line.x0 > prev.x0 + INDENT * h && !centeredPair(prev, line, h)) return true
        return !isFull(prev) && endsTerminal(prev.text)
    }

    private fun continues(prev: OcrLine, line: OcrLine, h: Double): Boolean {
        if (line.x0 > line.left + INDENT * h) return false
        if (endsHyphen(prev.text)) return true
        if (endsTerminal(prev.text)) return false
        return isFull(prev) || line.text.firstOrNull()?.isLowerCase() == true
    }

    private class Paragraph(val image: Int? = null, val reference: Double = 0.0) {
        var text = ""
        val heights = mutableListOf<Double>()
        fun add(line: OcrLine) { text = join(text, line.text); heights += line.h }
    }

    private fun headingLevel(par: Paragraph, docH: Double): Int {
        val text = par.text.trim()
        if (par.image != null || text.isEmpty() || par.heights.size > 2 || text.length > 80 || text.split(' ').size > 10) return 0
        if (!text.all { it.isDigit() }) {
            val first = text[0]
            if (text.last() in ".,;-" || !(first.isUpperCase() || first.isDigit()) ||
                (!isGoodLine(text) && letters(text) >= 5) || letters(text) < 2) return 0
        }
        val h = max(docH, par.reference)
        val size = median(par.heights)
        return when {
            size >= HEADING_TOP * h -> 1
            size >= HEADING * h -> 2
            else -> 0
        }
    }

    /** Seiten zu Markdown-Fließtext; Abbildungen als `[[Bild n]]`. */
    fun buildText(pages: List<OcrPage>): String {
        for (page in pages) {
            page.lines = removeNoise(removeCutColumns(page.lines))
            removePageNumbers(page)
        }
        removeRunningHeaders(pages)
        for (page in pages) {
            splitFootnotes(page)
            page.lines = if (page.ordered) followOrder(page.lines) else orderLines(page.lines)
            if (page.footnotes.isNotEmpty()) page.footnotes = if (page.ordered) followOrder(page.footnotes) else orderLines(page.footnotes)
        }
        val h = median(pages.flatMap { p -> p.lines.filter { it.image == null && it.text.length >= 10 }.map { it.h } }, 10.0)

        val out = mutableListOf<Paragraph>()
        val deferred = mutableListOf<Paragraph>() // Fußnoten und Bilder: kommen hinter den laufenden Absatz
        var current: Paragraph? = null
        var prev: OcrLine? = null
        fun close() {
            current?.let { if (it.text.isNotEmpty()) out += it }
            current = null
            out += deferred
            deferred.clear()
        }
        for (page in pages) {
            val pageLines = page.lines.filter { it.image == null }
            val pageH = if (pageLines.isNotEmpty()) bodyHeight(pageLines) else h
            val pagePitch = pitch(pageLines, pageH)
            var firstOnPage = true
            for (ln in page.lines) {
                if (ln.image != null) {
                    if (current == null) out += Paragraph(image = ln.image) else deferred += Paragraph(image = ln.image)
                    continue
                }
                val p = prev
                val start = when {
                    current == null || p == null -> true
                    firstOnPage || ln.group != p.group -> !continues(p, ln, pageH)
                    else -> newParagraph(p, ln, pageH, pagePitch)
                }
                if (start) {
                    close()
                    current = Paragraph(reference = pageH)
                }
                current!!.add(ln)
                prev = ln
                firstOnPage = false
            }
            deferred += footnoteParagraphs(page.footnotes)
        }
        close()
        return out.joinToString("\n\n") { par ->
            if (par.image != null) imageToken(par.image) else {
                val level = headingLevel(par, h)
                if (level > 0) "#".repeat(level) + " " + par.text else par.text
            }
        }
    }

    private fun footnoteParagraphs(lines: List<OcrLine>): List<Paragraph> {
        if (lines.isEmpty()) return emptyList()
        val h = bodyHeight(lines)
        val pitch = pitch(lines, h)
        val result = mutableListOf<Paragraph>()
        var prev: OcrLine? = null
        for (ln in lines) {
            if (ln.image != null) continue
            if (prev == null || newParagraph(prev, ln, h, pitch)) result += Paragraph()
            result.last().add(ln)
            prev = ln
        }
        return result
    }

    /** Alle Bild-Absätze `[[Bild n]]` entfernen (Knopf „Bilder entfernen“). */
    fun stripImages(text: String): String = text.split("\n\n").filter { imageIdOfLine(it) == null }.joinToString("\n\n")
}

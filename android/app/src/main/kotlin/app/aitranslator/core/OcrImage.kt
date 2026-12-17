package app.aitranslator.core

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * Bildlogik der Texterkennung ohne Android-Klassen (testbar auf der JVM). Gegenstück zu den Funktionen in translator/ocr.py:
 * Hintergrund ausgleichen, Papierhelligkeit, Abbildungen suchen, Lage der Seite bewerten. Graubilder sind [ByteArray] mit
 * einem Byte je Punkt (0 = schwarz), Zeile für Zeile ohne Rand.
 */
object OcrImage {
    const val BACKGROUND_INCH = 0.16
    const val PAPER = 200
    const val NO_PAPER = 110
    const val DARK_SHARE = 0.8
    const val MIN_FIGURE_INCH = 0.4
    const val MIN_FIGURE_AREA = 0.3
    const val MIN_FIGURE_DENSITY = 0.08
    const val MIN_ORIENTATION = 0.08

    private val WORD = Regex("\\p{L}+")

    /**
     * Ungleichmäßige Beleuchtung ausgleichen: jeder Punkt wird durch die Papierhelligkeit seiner Umgebung geteilt (hellster Wert
     * im Feld und in den Nachbarfeldern). Felder, die selbst dunkel sind (Scannerdeckel, tiefer Schatten), werden weiß:
     * sonst würde dort Rauschen zu „Text“.
     */
    fun normalizeBackground(gray: ByteArray, width: Int, height: Int, dpi: Int): ByteArray {
        val k = max(4, (BACKGROUND_INCH * dpi).toInt())
        val bw = (width + k - 1) / k
        val bh = (height + k - 1) / k
        val blocks = IntArray(bw * bh)
        for (y in 0 until height) {
            val row = y * width
            val brow = (y / k) * bw
            for (x in 0 until width) {
                val v = gray[row + x].toInt() and 0xFF
                val b = brow + x / k
                if (v > blocks[b]) blocks[b] = v
            }
        }
        val grown = IntArray(bw * bh)
        for (by in 0 until bh) for (bx in 0 until bw) {
            var m = 0
            for (dy in -1..1) for (dx in -1..1) {
                val yy = (by + dy).coerceIn(0, bh - 1)
                val xx = (bx + dx).coerceIn(0, bw - 1)
                m = max(m, blocks[yy * bw + xx])
            }
            grown[by * bw + bx] = m
        }
        val out = ByteArray(width * height)
        for (y in 0 until height) {
            val row = y * width
            val brow = (y / k) * bw
            for (x in 0 until width) {
                val b = brow + x / k
                val value = if (blocks[b] < NO_PAPER) 255 else {
                    val v = (gray[row + x].toInt() and 0xFF) * 255 / max(grown[b], 1)
                    if (v > PAPER) 255 else min(v, 255)
                }
                out[row + x] = value.toByte()
            }
        }
        return out
    }

    /** Helligkeit des Papiers: 95. Perzentil (Papier ist das Hellste, auch wenn der Scannerrand überwiegt). */
    fun paperLevel(gray: ByteArray): Int {
        if (gray.isEmpty()) return 255
        val histogram = IntArray(256)
        for (b in gray) histogram[b.toInt() and 0xFF]++
        var seen = 0
        for (v in 255 downTo 0) {
            seen += histogram[v]
            if (seen >= gray.size * 0.05) return v
        }
        return 0
    }

    /** Rechteck in Pixeln (x1/y1 exklusiv). */
    data class Box(val x0: Int, val y0: Int, val x1: Int, val y1: Int)

    /**
     * Rechtecke mit Druckerschwärze außerhalb der Textzeilen [textBoxes] (Pixel): Zeichnungen, Fotos, Zierelemente.
     * Flächen am Bildrand (Scannerrand, Schatten) zählen nicht; „dunkel“ ist relativ zur Papierhelligkeit.
     */
    fun findFigures(gray: ByteArray, width: Int, height: Int, textBoxes: List<Box>, dpi: Double): List<Box> {
        val limit = (paperLevel(gray) * DARK_SHARE).toInt()
        val dark = ByteArray(width * height)
        for (i in gray.indices) if ((gray[i].toInt() and 0xFF) < limit) dark[i] = 1
        for (b in textBoxes) {
            val xa = max(b.x0 - 1, 0); val xb = min(b.x1 + 2, width)
            val ya = max(b.y0 - 1, 0); val yb = min(b.y1 + 2, height)
            for (y in ya until yb) for (x in xa until xb) dark[y * width + x] = 0
        }
        val regions = mutableListOf<IntArray>()
        val minSide = MIN_FIGURE_INCH * dpi
        val minArea = MIN_FIGURE_AREA * dpi * dpi
        for (c in components(dark, width, height)) {
            val (x0, y0, x1, y1, count) = c
            if (x0 == 0 || y0 == 0 || x1 >= width - 1 || y1 >= height - 1) continue
            val w = x1 - x0 + 1
            val h = y1 - y0 + 1
            if (w < minSide || h < minSide || w.toDouble() * h < minArea || count < MIN_FIGURE_DENSITY * w * h) continue
            val margin = max(1, (0.05 * dpi).toInt())
            regions += intArrayOf(max(x0 - margin, 0), max(y0 - margin, 0), min(x1 + 1 + margin, width), min(y1 + 1 + margin, height))
        }
        val gap = (0.2 * dpi).toInt()
        var merged = true
        while (merged) {
            merged = false
            loop@ for (i in regions.indices) for (j in i + 1 until regions.size) {
                val a = regions[i]
                val b = regions[j]
                if (a[0] - gap <= b[2] && b[0] - gap <= a[2] && a[1] - gap <= b[3] && b[1] - gap <= a[3]) {
                    regions[i] = intArrayOf(min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    regions.removeAt(j)
                    merged = true
                    break@loop
                }
            }
        }
        return regions.sortedWith(compareBy({ it[1] }, { it[0] })).map { Box(it[0], it[1], it[2], it[3]) }
    }

    internal data class Component(val x0: Int, val y0: Int, val x1: Int, val y1: Int, val count: Int)

    const val MIN_SKEW_POINTS = 20

    /**
     * Winkel der Textzeilen (Grad, −90…90; 0 = waagrecht, 90 = senkrecht) aus einem ausgeglichenen Graubild ([gray], [dpi]).
     * Gemessen an den Mittelpunkten buchstabengroßer Flecken: entlang der richtigen Richtung fallen die Mittelpunkte einer Zeile in
     * dasselbe Fach (Projektionsprofil, Summe der Quadrate). Ränder, Schatten und Abbildungen stören so kaum. null ohne genug Text.
     * Drehen um −Winkel legt die Zeilen waagrecht (auf dem Kopf oder nicht). Gegenstück zu `estimate_skew` in translator/ocr.py.
     */
    fun estimateSkew(gray: ByteArray, width: Int, height: Int, dpi: Double): Double? {
        val dark = ByteArray(width * height)
        for (i in gray.indices) if ((gray[i].toInt() and 0xFF) < 128) dark[i] = 1
        val comps = components(dark, width, height).filter { it.count >= 3 }
        val limit = 0.4 * dpi
        val heights = comps.filter { c ->
            val h = c.y1 - c.y0 + 1
            val w = c.x1 - c.x0 + 1
            h in 2..limit.toInt() && w in 2..limit.toInt()
        }.map { it.y1 - it.y0 + 1 }.sorted()
        if (heights.size < MIN_SKEW_POINTS) return null
        val mh = heights[heights.size / 2].toDouble()
        val xs = ArrayList<Double>()
        val ys = ArrayList<Double>()
        for (c in comps) {
            val h = c.y1 - c.y0 + 1
            val w = c.x1 - c.x0 + 1
            if (h >= 0.5 * mh && h <= 2 * mh && w >= 0.3 * mh && w <= 3 * mh) {
                xs += (c.x0 + c.x1) / 2.0
                ys += (c.y0 + c.y1) / 2.0
            }
        }
        if (xs.size < MIN_SKEW_POINTS) return null
        val step = max(1.0, mh / 2)
        fun score(angle: Double): Long {
            val r = Math.toRadians(angle)
            val c = Math.cos(r)
            val s = Math.sin(r)
            val bins = HashMap<Int, Int>()
            for (i in xs.indices) {
                val k = Math.floor((ys[i] * c - xs[i] * s) / step).toInt()
                bins[k] = (bins[k] ?: 0) + 1
            }
            return bins.values.sumOf { it.toLong() * it }
        }
        val coarse = (0 until 180 step 3).maxBy { score(it.toDouble()) }.toDouble()
        val fine = (-12..12).map { coarse + it / 4.0 }.maxBy { score(it) }
        return ((fine + 90) % 180 + 180) % 180 - 90
    }

    /** Zusammenhängende dunkle Flächen über Lauflängen; Lücken bis 2 Punkte gelten als verbunden. */
    internal fun components(dark: ByteArray, width: Int, height: Int): List<Component> {
        val parent = ArrayList<Int>()
        val boxes = ArrayList<IntArray>() // x0, y0, x1, y1, Anzahl
        fun find(i: Int): Int {
            var n = i
            while (parent[n] != n) { parent[n] = parent[parent[n]]; n = parent[n] }
            return n
        }
        fun union(a: Int, b: Int) {
            val ra = find(a)
            val rb = find(b)
            if (ra == rb) return
            parent[rb] = ra
            val ba = boxes[ra]
            val bb = boxes[rb]
            ba[0] = min(ba[0], bb[0]); ba[1] = min(ba[1], bb[1]); ba[2] = max(ba[2], bb[2]); ba[3] = max(ba[3], bb[3]); ba[4] += bb[4]
        }
        var previous = emptyList<IntArray>() // Anfang, Ende, Nummer
        for (y in 0 until height) {
            val base = y * width
            val runs = ArrayList<IntArray>()
            var x = 0
            while (x < width) {
                if (dark[base + x].toInt() == 0) { x++; continue }
                val start = x
                var count = 0
                var end = x
                var gapLen = 0
                while (x < width) {
                    if (dark[base + x].toInt() != 0) { count++; end = x; gapLen = 0 } else {
                        gapLen++
                        if (gapLen > 2) break
                    }
                    x++
                }
                val index = parent.size
                parent += index
                boxes += intArrayOf(start, y, end, y, count)
                runs += intArrayOf(start, end, index)
                x = end + 1
            }
            for (r in runs) for (p in previous) if (p[0] <= r[1] + 2 && r[0] <= p[1] + 2) union(p[2], r[2])
            previous = runs
        }
        val roots = LinkedHashMap<Int, IntArray>()
        for (i in parent.indices) { val r = find(i); roots[r] = boxes[r] }
        return roots.values.map { Component(it[0], it[1], it[2], it[3], it[4]) }
    }

    /**
     * Lage-Bewertung: Anteil der Funktionswörter [words] im erkannten Text (aufrecht ~0,2–0,4, auf dem Kopf erkannter Unsinn ~0).
     * Ohne Wortliste (Japanisch, Chinesisch, Koreanisch): Anteil sinnvoller Zeilen.
     */
    fun orientationScore(lines: List<String>, words: Set<String>): Double {
        val all = lines.flatMap { line -> WORD.findAll(line).map { it.value.lowercase() }.toList() }
        if (all.isEmpty()) return 0.0
        if (words.isEmpty()) return lines.count { OcrLayout.isGoodLine(it) }.toDouble() / max(lines.size, 1) * 0.2
        return all.count { it in words }.toDouble() / all.size
    }

    const val PAGE_NUMBER_BAND = 0.12
    const val DIGIT_MIN_INCH = 0.07
    const val DIGIT_MAX_INCH = 0.2
    const val DIGIT_GAP_INCH = 0.06
    const val NUMBER_MAX_INCH = 0.6
    const val NUMBER_ALONE_INCH = 0.35
    const val NUMBER_DARK = 90
    const val NUMBER_RELATIVE = 0.65

    /** Schwarzweißbild (0 = schwarz, 255 = weiß), 1 Byte je Punkt. */
    class Crop(val width: Int, val height: Int, val pixels: ByteArray)

    /** Maximum über ein Quadrat mit Kantenlänge 2·radius+1 (getrennt nach Richtungen, Verschiebungen 1, 2, 4, …). */
    private fun maxFilter(a: IntArray, w: Int, h: Int, radius: Int): IntArray {
        var out = a.copyOf()
        for (axis in 0..1) {
            var done = 0
            var step = 1
            while (done < radius) {
                val s = min(step, radius - done)
                val moved = out.copyOf()
                for (y in 0 until h) for (x in 0 until w) {
                    val i = y * w + x
                    if (axis == 0) {
                        if (y >= s) moved[i] = max(moved[i], out[i - s * w])
                        if (y + s < h) moved[i] = max(moved[i], out[i + s * w])
                    } else {
                        if (x >= s) moved[i] = max(moved[i], out[i - s])
                        if (x + s < w) moved[i] = max(moved[i], out[i + s])
                    }
                }
                out = moved
                done += s
                step *= 2
            }
        }
        return out
    }

    /**
     * Frei stehende Zifferngruppen im oberen und unteren Randstreifen eines ausgeglichenen Graubilds, jeweils eng ausgeschnitten mit
     * weißem Rand, unten zuerst: dort steht eine Seitenzahl, die Tesseract im ganzen Bild oft übergeht. [relative]: Schwelle relativ zur
     * Umgebung (Ziffern im Schatten am Seitenrand), sonst feste Schwelle (Ziffern direkt auf einem Schattenrand). Gegenstück zu
     * `page_number_boxes` in translator/ocr.py.
     */
    fun pageNumberBoxes(gray: ByteArray, w: Int, h: Int, dpi: Int, relative: Boolean): List<Crop> {
        val bandH = (PAGE_NUMBER_BAND * h).toInt()
        val found = mutableListOf<Crop>()
        for (y0 in listOf(h - bandH, 0)) {
            val band = IntArray(w * bandH) { gray[y0 * w + it].toInt() and 0xFF }
            val bg = if (relative) maxFilter(band, w, bandH, (0.05 * dpi).toInt()) else null
            val mask = ByteArray(w * bandH) { i ->
                val dark = if (bg != null) band[i] < NUMBER_RELATIVE * bg[i] else band[i] < NUMBER_DARK
                if (dark) 1 else 0
            }
            val comps = components(mask, w, bandH).filter { it.count >= 20 }
            val digits = comps.filter {
                val ch = it.y1 - it.y0 + 1
                ch >= DIGIT_MIN_INCH * dpi && ch <= DIGIT_MAX_INCH * dpi && it.x1 - it.x0 + 1 <= DIGIT_MAX_INCH * dpi
            }.sortedWith(compareBy({ it.x0 }, { it.y0 }, { it.x1 }, { it.y1 }, { it.count }))
            val groups = mutableListOf<IntArray>() // x0, y0, x1, y1, Anzahl
            for (c in digits) {
                val g = groups.lastOrNull()
                if (g != null && c.x0 - g[2] < DIGIT_GAP_INCH * dpi && abs(c.y0 - g[1]) < 0.05 * dpi) {
                    groups[groups.size - 1] = intArrayOf(g[0], min(g[1], c.y0), max(g[2], c.x1), max(g[3], c.y1), g[4] + 1)
                } else {
                    groups += intArrayOf(c.x0, c.y0, c.x1, c.y1, 1)
                }
            }
            val m = NUMBER_ALONE_INCH * dpi
            for ((x0, gy0, x1, gy1, count) in groups.map { it.toList() }) {
                // zu breit für eine Zahl, oder ein dünner Strich (Seitenrand, liest sich als „1“)
                if (count > 4 || x1 - x0 > NUMBER_MAX_INCH * dpi || x1 - x0 + 1 < 0.3 * (gy1 - gy0 + 1)) continue
                val near = comps.any { c ->
                    !(c.x0 >= x0 && c.x1 <= x1 && c.y0 >= gy0 - 2 && c.y1 <= gy1 + 2) &&
                        c.x1 > x0 - m && c.x0 < x1 + m && c.y1 > gy0 - m / 2 && c.y0 < gy1 + m / 2
                }
                if (near) continue
                val pad = 20
                val cw = x1 - x0 + 1 + 2 * pad
                val chh = gy1 - gy0 + 1 + 2 * pad
                val pixels = ByteArray(cw * chh) { 255.toByte() }
                for (y in gy0..gy1) for (x in x0..x1) {
                    if (mask[y * w + x].toInt() != 0) pixels[(y - gy0 + pad) * cw + (x - x0 + pad)] = 0
                }
                found += Crop(cw, chh, pixels)
            }
        }
        return found
    }
}

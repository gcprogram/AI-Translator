package app.aitranslator.core

import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min

/**
 * Gewölbte Buchseiten geraderücken (Handyfotos: die Zeilen biegen sich zum Bundsteg hin). Gegenstück zu translator/dewarp.py
 *, die Tests spiegeln sich.
 *
 * 1. Die Seite wird in senkrechte Streifen geteilt; in jedem Streifen liegen die Textzeilen an den Maxima des Profils der dunklen
 *    Punkte je Bildzeile.
 * 2. Ausgehend vom Streifen mit den meisten Zeilen wird jede Zeile nach links und rechts verfolgt.
 * 3. Die senkrechte Verschiebung wird über die Seite durch ein glattes Polynom in x und y beschrieben (kleinste Quadrate, falsch
 *    verfolgte Punkte fallen weg); es gilt nur im gemessenen Bereich.
 * 4. Jede Bildspalte wird um diese Verschiebung zurückgeschoben (auch Seitenbild und Bild für Abbildungen).
 */
object OcrDewarp {
    const val STRIPS = 24
    const val SMOOTH_INCH = 0.04
    const val MIN_PITCH_INCH = 0.08
    const val MAX_PITCH_INCH = 0.5
    const val MATCH = 0.35
    const val MIN_POINTS = 4
    const val MIN_BEND = 0.15
    const val DARK = 128
    const val DEG_X = 4
    const val DEG_Y = 2
    const val OUTLIER = 0.3

    /** Ergebnis der Messung: Verschiebung (Quellhöhe − Zielhöhe) als Polynom über die Seite, gültig im Bereich [box]. */
    class Bend(
        val centers: DoubleArray, val coef: DoubleArray, val box: DoubleArray, val width: Int, val height: Int,
        val lines: Int, val maxShift: Double,
    )

    private fun peaks(profile: DoubleArray, minDist: Int, threshold: Double): List<Int> {
        val n = profile.size
        val cand = (1 until n - 1).filter { y ->
            profile[y] >= threshold && profile[y] >= profile[y - 1] && profile[y] > profile[y + 1]
        }.sortedByDescending { profile[it] }
        val taken = mutableListOf<Int>()
        for (y in cand) if (taken.all { abs(y - it) >= minDist }) taken += y
        return taken.sorted()
    }

    private fun percentile(values: DoubleArray, q: Double): Double {
        val sorted = values.sortedArray()
        val pos = q * (sorted.size - 1)
        val i = floor(pos).toInt()
        return if (i + 1 < sorted.size) sorted[i] + (sorted[i + 1] - sorted[i]) * (pos - i) else sorted[i]
    }

    private fun median(values: List<Double>): Double {
        val s = values.sorted()
        return if (s.size % 2 == 1) s[s.size / 2] else (s[s.size / 2 - 1] + s[s.size / 2]) / 2
    }

    /** Zeilenverlauf messen; null bei zu wenig Zeilen oder flacher Seite. [gray]: 1 Byte je Punkt, Zeile für Zeile. */
    fun measure(gray: ByteArray, w: Int, h: Int, dpi: Int): Bend? {
        val sw = w.toDouble() / STRIPS
        val k = max((SMOOTH_INCH * dpi).toInt(), 1)
        val minDist = max((MIN_PITCH_INCH * dpi * 0.8).toInt(), 2)
        val peaks = (0 until STRIPS).map { s ->
            val xa = (s * sw).toInt()
            val xb = ((s + 1) * sw).toInt()
            val raw = DoubleArray(h)
            for (y in 0 until h) {
                var c = 0
                val row = y * w
                for (x in xa until xb) if ((gray[row + x].toInt() and 0xFF) < DARK) c++
                raw[y] = c.toDouble()
            }
            // gleitender Mittelwert wie numpy.convolve(mode="same")
            val p = DoubleArray(h)
            val shift = (k - 1) / 2
            for (y in 0 until h) {
                var sum = 0.0
                for (m in 0 until k) {
                    val j = y + shift - m
                    if (j in 0 until h) sum += raw[j]
                }
                p[y] = sum / k
            }
            val top = percentile(p, 0.95)
            if (top > 0) peaks(p, minDist, max(0.3 * top, 0.04 * sw)) else emptyList()
        }
        val diffs = peaks.flatMap { found ->
            found.zipWithNext { a, b -> (b - a).toDouble() }.filter { it >= MIN_PITCH_INCH * dpi && it <= MAX_PITCH_INCH * dpi }
        }
        if (diffs.size < 10) return null
        val pitch = median(diffs)
        val centers = DoubleArray(STRIPS) { (it + 0.5) * sw }
        var ref = 0
        for (s in 1 until STRIPS) {
            val better = peaks[s].size > peaks[ref].size ||
                (peaks[s].size == peaks[ref].size && abs(s - STRIPS / 2.0) < abs(ref - STRIPS / 2.0))
            if (better) ref = s
        }
        if (peaks[ref].size < 3) return null

        fun follow(startY: Double, step: Int, seen: MutableMap<Int, Double>) {
            seen[ref] = startY
            var s = ref
            var y = startY
            var slope = 0.0
            var misses = 0
            while (s + step in 0 until STRIPS && misses < 2) {
                s += step
                val guess = y + slope
                val best = peaks[s].filter { abs(it - guess) <= MATCH * pitch }.minByOrNull { abs(it - guess) }
                if (best != null) {
                    slope = if (misses == 0) 0.5 * slope + 0.5 * (best - y) else (best - y) / (misses + 1)
                    y = best.toDouble()
                    seen[s] = y
                    misses = 0
                } else {
                    y = guess
                    misses++
                }
            }
        }

        val obs = mutableListOf<DoubleArray>() // x, Zielhöhe, Verschiebung
        var count = 0
        for (start in peaks[ref]) {
            val pts = mutableMapOf<Int, Double>()
            follow(start.toDouble(), 1, pts)
            follow(start.toDouble(), -1, pts)
            if (pts.size < MIN_POINTS) continue
            count++
            for ((s, y) in pts) obs += doubleArrayOf(centers[s], start.toDouble(), y - start)
        }
        if (count < 3) return null
        val coef = fit(obs, w, h, pitch) ?: return null
        val box = doubleArrayOf(obs.minOf { it[0] }, obs.minOf { it[1] }, obs.maxOf { it[0] }, obs.maxOf { it[1] })
        val maxShift = obs.maxOf { abs(model(coef, it[0], it[1], w, h)) } / pitch
        if (maxShift < MIN_BEND) return null
        return Bend(centers, coef, box, w, h, count, maxShift)
    }

    private fun terms(x: Double, y: Double, w: Int, h: Int): DoubleArray {
        val u = 2 * x / w - 1
        val v = 2 * y / h - 1
        val t = DoubleArray((DEG_X + 1) * (DEG_Y + 1))
        var k = 0
        var ui = 1.0
        for (i in 0..DEG_X) {
            var vj = 1.0
            for (j in 0..DEG_Y) {
                t[k++] = ui * vj
                vj *= v
            }
            ui *= u
        }
        return t
    }

    private fun model(coef: DoubleArray, x: Double, y: Double, w: Int, h: Int): Double {
        val t = terms(x, y, w, h)
        var sum = 0.0
        for (i in t.indices) sum += coef[i] * t[i]
        return sum
    }

    /** Lineares Gleichungssystem (Gauß mit Pivotsuche); null, wenn es singulär ist. */
    private fun solve(a: Array<DoubleArray>, b: DoubleArray): DoubleArray? {
        val n = b.size
        val m = Array(n) { i -> a[i].copyOf(n + 1).also { it[n] = b[i] } }
        for (col in 0 until n) {
            val piv = (col until n).maxByOrNull { abs(m[it][col]) }!!
            if (abs(m[piv][col]) < 1e-12) return null
            val tmp = m[col]; m[col] = m[piv]; m[piv] = tmp
            for (r in 0 until n) {
                if (r == col) continue
                val f = m[r][col] / m[col][col]
                if (f != 0.0) for (c in 0..n) m[r][c] -= f * m[col][c]
            }
        }
        return DoubleArray(n) { m[it][n] / m[it][it] }
    }

    private fun fit(obs: List<DoubleArray>, w: Int, h: Int, pitch: Double): DoubleArray? {
        var keep = obs
        var coef: DoubleArray? = null
        val n = (DEG_X + 1) * (DEG_Y + 1)
        repeat(4) {
            if (keep.size < 3 * n) return coef
            val ata = Array(n) { DoubleArray(n) }
            val atb = DoubleArray(n)
            for (o in keep) {
                val t = terms(o[0], o[1], w, h)
                for (i in 0 until n) {
                    atb[i] += t[i] * o[2]
                    for (j in 0 until n) ata[i][j] += t[i] * t[j]
                }
            }
            for (i in 0 until n) ata[i][i] += 1e-6 * keep.size
            val c = solve(ata, atb) ?: return null
            coef = c
            keep = obs.filter { abs(model(c, it[0], it[1], w, h) - it[2]) <= OUTLIER * pitch }
        }
        return coef
    }

    /** Je Bildspalte die Quellhöhe jeder Zielzeile (Pixel dieses Bildes); [scale]: Pixel dieses Bildes je Pixel des gemessenen. */
    private fun forEachColumn(w: Int, h: Int, bend: Bend, scale: Double, action: (x: Int, src: DoubleArray) -> Unit) {
        val (bx0, by0, bx1, by1) = bend.box.toList()
        val offsets = Array(bend.centers.size) { s ->
            val x = min(max(bend.centers[s], bx0), bx1)
            DoubleArray(h) { y -> model(bend.coef, x, min(max(y / scale, by0), by1), bend.width, bend.height) * scale }
        }
        val centers = DoubleArray(bend.centers.size) { bend.centers[it] * scale }
        val src = DoubleArray(h)
        for (x in 0 until w) {
            var i = 0
            while (i < centers.size - 2 && centers[i + 1] <= x) i++
            val t = ((x - centers[i]) / (centers[i + 1] - centers[i])).coerceIn(0.0, 1.0)
            for (y in 0 until h) src[y] = y + offsets[i][y] * (1 - t) + offsets[i + 1][y] * t
            action(x, src)
        }
    }

    /** Quellzeile und Anteil der nächsten; über den Rand hinaus gilt der Randpunkt (weiße Füllung würde im nicht ausgeglichenen
     *  Bild die geschätzte Papierhelligkeit verfälschen und Text zu Abbildungen machen). */
    private fun source(y: Double, h: Int): Pair<Int, Double> {
        val top = floor(y).toInt()
        return when {
            top < 0 -> 0 to 0.0
            top > h - 2 -> max(h - 2, 0) to 1.0
            else -> top to (y - top)
        }
    }

    /** Graubild (1 Byte je Punkt) geraderücken. */
    fun apply(gray: ByteArray, w: Int, h: Int, bend: Bend, scale: Double = 1.0): ByteArray {
        val out = ByteArray(w * h)
        forEachColumn(w, h, bend, scale) { x, src ->
            for (y in 0 until h) {
                val (top, f) = source(src[y], h)
                val a = gray[top * w + x].toInt() and 0xFF
                val b = gray[(top + 1) * w + x].toInt() and 0xFF
                out[y * w + x] = (a * (1 - f) + b * f + 0.5).toInt().coerceIn(0, 255).toByte()
            }
        }
        return out
    }

    /** Farbbild (ARGB, ein Int je Punkt) geraderücken. */
    fun applyArgb(pixels: IntArray, w: Int, h: Int, bend: Bend, scale: Double = 1.0): IntArray {
        val out = IntArray(w * h)
        forEachColumn(w, h, bend, scale) { x, src ->
            for (y in 0 until h) {
                val (top, f) = source(src[y], h)
                val a = pixels[top * w + x]
                val b = pixels[(top + 1) * w + x]
                var c = 0xFF shl 24
                for (sh in intArrayOf(16, 8, 0)) {
                    val v = ((a shr sh and 0xFF) * (1 - f) + (b shr sh and 0xFF) * f + 0.5).toInt().coerceIn(0, 255)
                    c = c or (v shl sh)
                }
                out[y * w + x] = c
            }
        }
        return out
    }
}

package app.aitranslator.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Random
import kotlin.math.abs

/** Spiegelt tests/test_dewarp.py (AI-Translator). */
class OcrDewarpTest {
    private val dpi = 300
    private val w = 1800
    private val h = 2400

    /** Künstliche Buchseite: Zeilen aus „Wörtern“, zum rechten Rand hin um bis zu [bend] Pixel nach unten gebogen. */
    private fun page(bend: Double): ByteArray {
        val img = ByteArray(w * h) { 255.toByte() }
        val rng = Random(1)
        for (row in 0 until 24) {
            val base = 200 + row * 80
            var x = 150
            while (x < w - 150) {
                val length = 40 + rng.nextInt(120)
                for (xx in x until minOf(x + length, w - 150)) {
                    val y = (base + bend * (xx.toDouble() / w) * (xx.toDouble() / w)).toInt()
                    for (yy in y until y + 26) img[yy * w + xx] = 30
                }
                x += length + 22
            }
        }
        return img
    }

    private fun lineCenters(img: ByteArray, width: Int, height: Int, x0: Int, x1: Int): List<Double> {
        val centers = mutableListOf<Double>()
        var start = -1
        for (y in 0 until height) {
            val dark = (x0 until x1).any { (img[y * width + it].toInt() and 0xFF) < 128 }
            if (dark && start < 0) start = y
            else if (!dark && start >= 0) { centers += (start + y - 1) / 2.0; start = -1 }
        }
        return centers
    }

    private fun maxGap(a: List<Double>, b: List<Double>) = a.zip(b).maxOf { abs(it.first - it.second) }

    @Test
    fun flatPageStays() {
        assertNull(OcrDewarp.measure(page(0.0), w, h, dpi))
    }

    @Test
    fun curvedLinesBecomeStraight() {
        val img = page(60.0)
        val bend = OcrDewarp.measure(img, w, h, dpi)
        assertNotNull(bend)
        assertTrue(bend!!.lines > 15)
        assertTrue(bend.maxShift > 0.3)
        assertTrue(maxGap(lineCenters(img, w, h, 300, 360), lineCenters(img, w, h, 1500, 1560)) > 30)
        val out = OcrDewarp.apply(img, w, h, bend)
        val left = lineCenters(out, w, h, 300, 360)
        val right = lineCenters(out, w, h, 1500, 1560)
        assertEquals(left.size, right.size)
        assertTrue(maxGap(left, right) < 6)
        assertNull(OcrDewarp.measure(out, w, h, dpi))
    }

    @Test
    fun otherResolutionAndColour() {
        val img = page(60.0)
        val bend = OcrDewarp.measure(img, w, h, dpi)!!
        val sw = w / 3
        val sh = h / 3
        val argb = IntArray(sw * sh) { i ->
            val v = img[(i / sw) * 3 * w + (i % sw) * 3].toInt() and 0xFF
            (0xFF shl 24) or (v shl 16) or (v shl 8) or v
        }
        val out = OcrDewarp.applyArgb(argb, sw, sh, bend, 1.0 / 3)
        val gray = ByteArray(out.size) { (out[it] and 0xFF).toByte() }
        val left = lineCenters(gray, sw, sh, 100, 120)
        val right = lineCenters(gray, sw, sh, 500, 520)
        assertEquals(left.size, right.size)
        assertTrue(maxGap(left, right) < 3)
    }
}

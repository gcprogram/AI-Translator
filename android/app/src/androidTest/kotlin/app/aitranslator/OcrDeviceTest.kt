package app.aitranslator

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.pdf.PdfDocument
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import app.aitranslator.core.ImageCollector
import app.aitranslator.core.OcrLayout
import app.aitranslator.core.imageIds
import app.aitranslator.ocr.ImagePageSource
import app.aitranslator.ocr.OcrDocuments
import app.aitranslator.ocr.OcrEngine
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.ByteArrayOutputStream
import java.io.File

/**
 * Echte Texterkennung mit Tesseract auf dem Gerät/Emulator. Braucht die Sprachdatei, die vorher per adb abgelegt wird:
 * `adb push tessdata/deu.traineddata /data/local/tmp/` (sonst wird der Test übersprungen).
 */
@RunWith(AndroidJUnit4::class)
class OcrDeviceTest {
    private val context = InstrumentationRegistry.getInstrumentation().targetContext

    private val sample = listOf(
        "Kapitel Eins",
        "",
        "Der alte Mann ging langsam die Straße hinunter und dachte an die Zeit, als er noch jung war und",
        "die Welt ihm offen stand. Er hatte viele Pläne gehabt, aber nur wenige davon hatte er verwirklicht.",
        "Nun war es zu spät, und das wusste er auch.",
        "    Am Ende der Straße stand ein kleines Haus mit einem roten Dach. Dort wohnte seine Schwester,",
        "die er seit vielen Jahren nicht mehr gesehen hatte. Er klopfte an die Tür und wartete geduldig.",
    )

    /** Kopiert /data/local/tmp/deu.traineddata (per adb abgelegt) über die Shell der Instrumentierung in den App-Cache. */
    private fun dataDir(): File? {
        val dir = File(context.cacheDir, "tess-test")
        val target = File(dir, "tessdata/deu.traineddata")
        target.parentFile!!.mkdirs()
        val pipe = InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("cat /data/local/tmp/deu.traineddata")
        android.os.ParcelFileDescriptor.AutoCloseInputStream(pipe).use { input -> target.outputStream().use { input.copyTo(it) } }
        return if (target.length() > 1_000_000) dir else null
    }

    /** Eine A4-Seite mit 200 dpi wie ein Scan: Text in Serifenschrift und eine dunkle Abbildung. */
    private fun scan(rotate: Boolean = false): Bitmap {
        val scale = 200f / 72f
        val bitmap = Bitmap.createBitmap((595 * scale).toInt(), (842 * scale).toInt(), Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        canvas.drawColor(Color.WHITE)
        if (rotate) canvas.rotate(180f, bitmap.width / 2f, bitmap.height / 2f)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.BLACK; typeface = Typeface.SERIF }
        var y = 90f
        for (line in sample) {
            val heading = line.startsWith("Kapitel")
            paint.textSize = (if (heading) 20f else 11f) * scale
            canvas.drawText(line, 72 * scale, y * scale, paint)
            y += if (heading) 30f else 16f
        }
        paint.color = Color.rgb(50, 50, 50)
        canvas.drawRect(200 * scale, 400 * scale, 330 * scale, 520 * scale, paint)
        return bitmap
    }

    private fun png(bitmap: Bitmap): ByteArray = ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()

    @Test
    fun recognizesAScannedImageWithFigure() {
        val dir = dataDir()
        assumeTrue("deu.traineddata fehlt auf dem Gerät", dir != null)
        val images = ImageCollector()
        val page = OcrEngine(dir!!, listOf("de"), images).use { it.recognize(ImagePageSource(png(scan()))) }
        val text = OcrLayout.buildText(listOf(page))
        assertTrue(text, "seine Schwester" in text)
        assertTrue(text, "Er hatte viele Pläne gehabt" in text)
        assertTrue(text, imageIds(text).isNotEmpty())
    }

    /** Optional: ein echter Scan unter /data/local/tmp/scan.pdf (nicht im Repo); das Ergebnis steht im Logcat (Tag OcrDeviceTest). */
    @Test
    fun recognizesARealScanIfPresent() {
        val dir = dataDir()
        val pipe = InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand("cat /data/local/tmp/scan.pdf")
        val bytes = android.os.ParcelFileDescriptor.AutoCloseInputStream(pipe).use { it.readBytes() }
        assumeTrue("kein echter Scan abgelegt", dir != null && bytes.size > 1000)
        val started = System.nanoTime()
        val images = ImageCollector()
        val result = OcrEngine(dir!!, listOf("de"), images).use { engine ->
            OcrDocuments.recognize("scan.pdf", bytes, engine, context.cacheDir, images, mixed = false)
        }
        val seconds = (System.nanoTime() - started) / 1e9
        android.util.Log.i("OcrDeviceTest", "Seiten ${result.pages}, ${"%.0f".format(seconds)} s, Abbildungen ${images.images.size}")
        result.text.chunked(3000).forEach { android.util.Log.i("OcrDeviceTest", it) }
        assertTrue(result.text.length > 500)
    }

    /** Bild um [angle] Grad gedreht auf weißem Grund (wie ein quer oder schief aufgenommenes Foto). */
    private fun turned(bitmap: Bitmap, angle: Double): Bitmap {
        val (matrix, w, h) = app.aitranslator.ocr.rotationMatrix(bitmap.width.toDouble(), bitmap.height.toDouble(), angle)
        val out = Bitmap.createBitmap(w.toInt(), h.toInt(), Bitmap.Config.ARGB_8888)
        out.eraseColor(Color.WHITE)
        Canvas(out).drawBitmap(bitmap, matrix, Paint(Paint.FILTER_BITMAP_FLAG))
        return out
    }

    @Test
    fun sidewaysAndSlantedPhotosAreTurnedUpright() {
        val dir = dataDir()
        assumeTrue("deu.traineddata fehlt auf dem Gerät", dir != null)
        for (angle in listOf(90.0, 266.0, 6.0)) {
            val page = OcrEngine(dir!!, listOf("de"), null, keepImages = false).use { it.recognize(ImagePageSource(png(turned(scan(), angle)))) }
            val text = OcrLayout.buildText(listOf(page))
            assertTrue("Drehung $angle: $text", "seine Schwester" in text)
            assertTrue("Drehung $angle: $text", "Er hatte viele Pläne gehabt" in text)
        }
    }

    /** Optional: echte Fotos (JPG) im Ordner /data/local/tmp/photos (nicht im Repo); Ergebnis im Logcat (Tag OcrDeviceTest). */
    @Test
    fun recognizesRealPhotosIfPresent() {
        val dir = dataDir()
        val automation = InstrumentationRegistry.getInstrumentation().uiAutomation
        fun shell(command: String): ByteArray =
            android.os.ParcelFileDescriptor.AutoCloseInputStream(automation.executeShellCommand(command)).use { it.readBytes() }
        val names = String(shell("ls /data/local/tmp/photos")).lines().map { it.trim() }.filter { it.endsWith(".jpg", true) }
        assumeTrue("keine Fotos abgelegt", dir != null && names.isNotEmpty())
        val started = System.nanoTime()
        val images = ImageCollector()
        val sorted = OcrDocuments.naturalOrder(names)
        val result = OcrEngine(dir!!, listOf("de"), images).use { engine ->
            OcrDocuments.recognizeImages(sorted, { i -> shell("cat /data/local/tmp/photos/${sorted[i]}") }, engine)
        }
        val seconds = (System.nanoTime() - started) / 1e9
        android.util.Log.i("OcrDeviceTest", "Fotos ${result.pages}, ${"%.0f".format(seconds)} s, Abbildungen ${images.images.size}")
        result.text.chunked(3000).forEach { android.util.Log.i("OcrDeviceTest", it) }
        assertTrue(result.text.length > 500)
    }

    @Test
    fun recognizesAScannedPdfWithAnUpsideDownPage() {
        val dir = dataDir()
        assumeTrue("deu.traineddata fehlt auf dem Gerät", dir != null)
        val document = PdfDocument()
        for ((i, rotate) in listOf(false, true).withIndex()) {
            val page = document.startPage(PdfDocument.PageInfo.Builder(595, 842, i + 1).create())
            val bitmap = scan(rotate)
            page.canvas.drawBitmap(bitmap, null, android.graphics.Rect(0, 0, 595, 842), null)
            document.finishPage(page)
        }
        val bytes = ByteArrayOutputStream().also { document.writeTo(it); document.close() }.toByteArray()
        val result = OcrEngine(dir!!, listOf("de"), ImageCollector(), keepImages = false).use { engine ->
            OcrDocuments.recognize("scan.pdf", bytes, engine, context.cacheDir, null, mixed = false)
        }
        assertEquals(2, result.pages)
        assertEquals(result.text, 2, Regex("seine Schwester").findAll(result.text).count())
        assertEquals("de", result.language)
    }
}

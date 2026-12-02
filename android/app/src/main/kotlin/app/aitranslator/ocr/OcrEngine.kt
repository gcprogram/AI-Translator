package app.aitranslator.ocr

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import app.aitranslator.core.ImageCollector
import app.aitranslator.core.LanguageDetector
import app.aitranslator.core.OcrImage
import app.aitranslator.core.OcrLanguages
import app.aitranslator.core.OcrLayout
import app.aitranslator.core.OcrLine
import app.aitranslator.core.OcrPage
import com.googlecode.tesseract.android.TessBaseAPI
import java.io.ByteArrayOutputStream
import java.io.Closeable
import java.io.File
import kotlin.math.max
import kotlin.math.roundToInt

/** Text ist für den Benutzer bestimmt. */
class OcrException(message: String) : Exception(message)

class OcrCancelled : Exception("Abgebrochen.")

/**
 * Eine Seite als Bild, in beliebiger Auflösung und Drehung renderbar. Koordinaten der Erkennung sind Punkte (1/72 Zoll)
 * der gedrehten Seite, wie in der Desktop-Fassung.
 */
interface PageSource {
    /** Breite und Höhe der ungedrehten Seite in Punkten. */
    val widthPt: Double
    val heightPt: Double
    fun render(dpi: Int, rotation: Int): Bitmap
}

/** PDF-Seite über Androids eingebauten [PdfRenderer] (weißer Hintergrund, sonst wäre er durchsichtig). */
class PdfPageSource(private val renderer: PdfRenderer, private val index: Int) : PageSource {
    override val widthPt: Double
    override val heightPt: Double

    init {
        renderer.openPage(index).use { widthPt = it.width.toDouble(); heightPt = it.height.toDouble() }
    }

    override fun render(dpi: Int, rotation: Int): Bitmap {
        val scale = dpi / 72f
        val bitmap = Bitmap.createBitmap(max(1, (widthPt * scale).roundToInt()), max(1, (heightPt * scale).roundToInt()), Bitmap.Config.ARGB_8888)
        bitmap.eraseColor(Color.WHITE)
        renderer.openPage(index).use { page ->
            page.render(bitmap, null, Matrix().apply { setScale(scale, scale) }, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
        }
        return rotate(bitmap, rotation)
    }
}

/** Bilddatei (JPG/PNG); ohne Auflösungsangabe wird eine A4-Seite angenommen. */
class ImagePageSource(private val bytes: ByteArray) : PageSource {
    private val pixelWidth: Int
    private val pixelHeight: Int
    private val pixelsPerInch: Double

    init {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) throw OcrException("Das Bild lässt sich nicht lesen.")
        pixelWidth = bounds.outWidth
        pixelHeight = bounds.outHeight
        pixelsPerInch = max(max(pixelWidth, pixelHeight) / A4_LONG_INCH, 50.0)
    }

    override val widthPt: Double get() = pixelWidth * 72 / pixelsPerInch
    override val heightPt: Double get() = pixelHeight * 72 / pixelsPerInch

    override fun render(dpi: Int, rotation: Int): Bitmap {
        val scale = dpi / pixelsPerInch
        val options = BitmapFactory.Options()
        var sample = 1
        while (scale * sample * 2 <= 1.0) sample *= 2 // kleiner dekodieren, wenn ohnehin verkleinert wird
        options.inSampleSize = sample
        val decoded = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options) ?: throw OcrException("Das Bild lässt sich nicht lesen.")
        val w = max(1, (pixelWidth * scale).roundToInt())
        val h = max(1, (pixelHeight * scale).roundToInt())
        val scaled = if (decoded.width == w && decoded.height == h) decoded else Bitmap.createScaledBitmap(decoded, w, h, true).also {
            if (it !== decoded) decoded.recycle()
        }
        return rotate(flattenAlpha(scaled), rotation)
    }

    companion object {
        const val A4_LONG_INCH = 11.69
    }
}

private fun flattenAlpha(bitmap: Bitmap): Bitmap {
    if (!bitmap.hasAlpha()) return bitmap
    val out = Bitmap.createBitmap(bitmap.width, bitmap.height, Bitmap.Config.ARGB_8888)
    Canvas(out).apply { drawColor(Color.WHITE); drawBitmap(bitmap, 0f, 0f, null) }
    bitmap.recycle()
    return out
}

private fun rotate(bitmap: Bitmap, rotation: Int): Bitmap {
    if (rotation % 360 == 0) return bitmap
    val rotated = Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, Matrix().apply { postRotate(rotation.toFloat()) }, true)
    if (rotated !== bitmap) bitmap.recycle()
    return rotated
}

/** Graustufen (1 Byte je Punkt) eines Bitmaps. */
fun grayOf(bitmap: Bitmap): ByteArray {
    val w = bitmap.width
    val h = bitmap.height
    val pixels = IntArray(w)
    val gray = ByteArray(w * h)
    for (y in 0 until h) {
        bitmap.getPixels(pixels, 0, w, 0, y, w, 1)
        for (x in 0 until w) {
            val c = pixels[x]
            gray[y * w + x] = (((c shr 16 and 0xFF) * 299 + (c shr 8 and 0xFF) * 587 + (c and 0xFF) * 114) / 1000).toByte()
        }
    }
    return gray
}

/**
 * Texterkennung einer Seite mit Tesseract (Tesseract4Android). Entspricht `OcrEngine` in translator/ocr.py: 300 dpi, Hintergrund
 * ausgleichen, Lage über Funktionswörter prüfen, Sprache an der ersten Seite bestimmen und danach allein benutzen (mit mehreren
 * Sprachen zugleich verliert Tesseract die Umlaute), Abbildungen mit höchstens 100 dpi ausschneiden.
 * [dataDir] ist der Ordner, der `tessdata/` enthält.
 */
class OcrEngine(
    private val dataDir: File,
    languages: List<String>,
    private val images: ImageCollector?,
    private val keepImages: Boolean = true,
    private val dpi: Int = OCR_DPI,
    private val isCancelled: () -> Boolean = { false },
) : Closeable {
    private val codes: List<String> = languages.filter { code ->
        OcrLanguages.byCode(code)?.let { File(dataDir, "tessdata/${it.fileName}").isFile } == true
    }
    var rotation = 0
        private set
    var detected: String? = null
        private set
    private var lang: String
    private var decided: Boolean
    private var words: Set<String>
    private var api: TessBaseAPI? = null
    private var apiLang = ""

    init {
        if (codes.isEmpty()) throw OcrException("Für die Texterkennung fehlt eine Sprachdatei. Bitte in den Einstellungen unter „Texterkennung“ eine Sprache laden.")
        lang = codes.joinToString("+") { OcrLanguages.byCode(it)!!.tess }
        decided = codes.size == 1
        if (decided) detected = codes[0]
        words = codes.flatMap { LanguageDetector.functionWords(it) }.toSet()
    }

    private fun tess(): TessBaseAPI {
        api?.let { if (apiLang == lang) return it }
        api?.recycle()
        val created = TessBaseAPI()
        if (!created.init(dataDir.absolutePath, lang, TessBaseAPI.OEM_LSTM_ONLY)) {
            created.recycle()
            throw OcrException("Tesseract ließ sich nicht starten (Sprachdatei $lang defekt?). Bitte die Sprache neu laden.")
        }
        created.pageSegMode = TessBaseAPI.PageSegMode.PSM_AUTO
        api = created
        apiLang = lang
        return created
    }

    private fun checkCancel() {
        if (isCancelled()) throw OcrCancelled()
    }

    /** Erkannte Zeilen in Punkten der gedrehten Seite, in der Lesereihenfolge von Tesseract. */
    private fun ocrLines(source: PageSource, rotation: Int, dpi: Int): List<OcrLine> {
        val bitmap = source.render(dpi, rotation)
        val w = bitmap.width
        val h = bitmap.height
        val gray = OcrImage.normalizeBackground(grayOf(bitmap), w, h, dpi)
        bitmap.recycle()
        val api = tess()
        api.setVariable("user_defined_dpi", dpi.toString())
        api.setImage(gray, w, h, 1, w)
        api.utF8Text // startet die Erkennung
        val factor = 72.0 / dpi
        val lines = mutableListOf<OcrLine>()
        val iterator = api.resultIterator ?: return lines
        try {
            iterator.begin()
            do {
                val text = iterator.getUTF8Text(TessBaseAPI.PageIteratorLevel.RIL_TEXTLINE)?.trim().orEmpty()
                if (text.isNotEmpty()) {
                    val r = iterator.getBoundingRect(TessBaseAPI.PageIteratorLevel.RIL_TEXTLINE)
                    lines += OcrLine(r.left * factor, r.top * factor, r.right * factor, r.bottom * factor, text)
                }
            } while (iterator.next(TessBaseAPI.PageIteratorLevel.RIL_TEXTLINE))
        } finally {
            iterator.delete()
            api.clear()
        }
        return lines
    }

    private fun score(lines: List<OcrLine>) = OcrImage.orientationScore(lines.map { it.text }, words)

    private fun decideLanguage(lines: List<OcrLine>): Boolean {
        if (decided) return false
        val text = lines.joinToString("\n") { it.text }
        if (OcrLayout.letters(text) < MIN_DETECT_LETTERS) return false
        decided = true
        val found = LanguageDetector.detect(text)
        val code = when {
            found != null && found in codes -> found
            found == null -> codes[0]
            else -> return false // erkannte Sprache ist nicht geladen: bei allen bleiben
        }
        detected = code
        lang = OcrLanguages.byCode(code)!!.tess
        words = LanguageDetector.functionWords(code)
        return true
    }

    fun recognize(source: PageSource): OcrPage {
        checkCancel()
        var rot = rotation
        var lines = ocrLines(source, rot, dpi)
        if (score(lines) < OcrImage.MIN_ORIENTATION) {
            var best = rot
            var bestScore = score(lines)
            for (other in listOf(0, 180, 90, 270)) {
                if (other == rot) continue
                checkCancel()
                val s = score(ocrLines(source, other, PROBE_DPI))
                if (s > bestScore + 0.03) { best = other; bestScore = s }
            }
            if (best != rot) {
                rot = best
                lines = ocrLines(source, rot, dpi)
            }
        }
        rotation = rot
        if (decideLanguage(lines)) lines = ocrLines(source, rot, dpi)
        val (width, height) = if (rot % 180 == 0) source.widthPt to source.heightPt else source.heightPt to source.widthPt
        val figures = if (keepImages && images != null) figures(source, rot, lines) else emptyList()
        if (figures.isNotEmpty()) {
            lines = lines.filter { ln -> OcrLayout.isGoodLine(ln.text) || figures.none { f -> inside(ln, f) } }
        }
        return OcrPage((lines + figures).toMutableList(), width, height, ordered = true)
    }

    private fun inside(line: OcrLine, figure: OcrLine): Boolean {
        val cx = (line.x0 + line.x1) / 2
        return cx in figure.x0..figure.x1 && line.cy in figure.y0..figure.y1
    }

    private fun figures(source: PageSource, rotation: Int, lines: List<OcrLine>): List<OcrLine> {
        val collector = images ?: return emptyList()
        val mask = source.render(MASK_DPI, rotation)
        val gray = grayOf(mask)
        val w = mask.width
        val h = mask.height
        mask.recycle()
        val scale = MASK_DPI / 72.0
        val boxes = lines.filter { OcrLayout.isGoodLine(it.text) }.map {
            OcrImage.Box((it.x0 * scale).toInt(), (it.y0 * scale).toInt(), (it.x1 * scale).toInt(), (it.y1 * scale).toInt())
        }
        val regions = OcrImage.findFigures(gray, w, h, boxes, MASK_DPI.toDouble())
        if (regions.isEmpty()) return emptyList()
        val page = source.render(IMAGE_DPI, rotation)
        val crop = IMAGE_DPI.toDouble() / MASK_DPI
        val result = regions.mapNotNull { r ->
            val x0 = (r.x0 * crop).toInt().coerceIn(0, page.width - 1)
            val y0 = (r.y0 * crop).toInt().coerceIn(0, page.height - 1)
            val x1 = (r.x1 * crop).toInt().coerceIn(x0 + 1, page.width)
            val y1 = (r.y1 * crop).toInt().coerceIn(y0 + 1, page.height)
            val part = Bitmap.createBitmap(page, x0, y0, x1 - x0, y1 - y0)
            val jpeg = ByteArrayOutputStream().also { part.compress(Bitmap.CompressFormat.JPEG, 75, it) }.toByteArray()
            if (part !== page) part.recycle()
            OcrLine(r.x0 / scale, r.y0 / scale, r.x1 / scale, r.y1 / scale, image = collector.add(jpeg, "image/jpeg"))
        }
        page.recycle()
        return result
    }

    override fun close() {
        api?.recycle()
        api = null
    }

    companion object {
        const val OCR_DPI = 300
        const val PROBE_DPI = 150
        const val IMAGE_DPI = 100
        const val MASK_DPI = 36
        const val MIN_DETECT_LETTERS = 150
    }
}

/** Öffnet ein PDF (Bytes) für [PdfRenderer]; die Datei im Cache wird beim Schließen gelöscht. */
class PdfPages(bytes: ByteArray, cacheDir: File) : Closeable {
    private val file = File.createTempFile("ocr", ".pdf", cacheDir).apply { writeBytes(bytes) }
    private val descriptor = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
    val renderer = try {
        PdfRenderer(descriptor)
    } catch (e: Exception) {
        descriptor.close()
        file.delete()
        throw OcrException("Das PDF lässt sich nicht öffnen (verschlüsselt oder beschädigt?).")
    }
    val pageCount: Int get() = renderer.pageCount
    fun page(index: Int) = PdfPageSource(renderer, index)

    override fun close() {
        renderer.close()
        descriptor.close()
        file.delete()
    }
}

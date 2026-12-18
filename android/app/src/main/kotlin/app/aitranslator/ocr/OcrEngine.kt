package app.aitranslator.ocr

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import app.aitranslator.core.ImageCollector
import app.aitranslator.core.LanguageDetector
import app.aitranslator.core.OcrImage
import app.aitranslator.core.OcrLanguages
import app.aitranslator.core.OcrDewarp
import app.aitranslator.core.OcrLayout
import app.aitranslator.core.OcrLine
import app.aitranslator.core.OcrPage
import app.aitranslator.core.PageLine
import app.aitranslator.core.PageView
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

    /** Seite mit [dpi] rendern und um [rotation] Grad (im Uhrzeigersinn, beliebiger Winkel) drehen; Ecken werden weiß. */
    fun render(dpi: Int, rotation: Double): Bitmap
}

/**
 * Abbildung für eine Drehung um [rotation] Grad (im Uhrzeigersinn) samt Verschiebung, damit das umschließende Rechteck bei 0,0
 * beginnt; dazu dessen Breite und Höhe. Gilt für Pixel wie für Punkte (die Drehung hängt nicht vom Maßstab ab).
 */
fun rotationMatrix(width: Double, height: Double, rotation: Double): Triple<Matrix, Double, Double> {
    val m = Matrix().apply { postRotate(rotation.toFloat()) }
    val corners = floatArrayOf(0f, 0f, width.toFloat(), 0f, 0f, height.toFloat(), width.toFloat(), height.toFloat())
    m.mapPoints(corners)
    val xs = corners.filterIndexed { i, _ -> i % 2 == 0 }
    val ys = corners.filterIndexed { i, _ -> i % 2 == 1 }
    m.postTranslate(-xs.min(), -ys.min())
    return Triple(m, (xs.max() - xs.min()).toDouble(), (ys.max() - ys.min()).toDouble())
}

/** PDF-Seite über Androids eingebauten [PdfRenderer] (weißer Hintergrund, sonst wäre er durchsichtig). */
class PdfPageSource(private val renderer: PdfRenderer, private val index: Int) : PageSource {
    override val widthPt: Double
    override val heightPt: Double

    init {
        renderer.openPage(index).use { widthPt = it.width.toDouble(); heightPt = it.height.toDouble() }
    }

    override fun render(dpi: Int, rotation: Double): Bitmap {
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

    override fun render(dpi: Int, rotation: Double): Bitmap {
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

private fun rotate(bitmap: Bitmap, rotation: Double): Bitmap {
    if (rotation % 360.0 == 0.0) return bitmap
    val (matrix, w, h) = rotationMatrix(bitmap.width.toDouble(), bitmap.height.toDouble(), rotation)
    val out = Bitmap.createBitmap(max(1, w.roundToInt()), max(1, h.roundToInt()), Bitmap.Config.ARGB_8888)
    out.eraseColor(Color.WHITE) // sonst wären die Ecken schiefer Seiten durchsichtig, also schwarz für die Erkennung
    Canvas(out).drawBitmap(bitmap, matrix, Paint(Paint.FILTER_BITMAP_FLAG))
    bitmap.recycle()
    return out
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
    /** Seitenbilder für die Prüfansicht behalten ([views]). */
    private val previews: Boolean = true,
    /** Gewölbte Seiten (Handyfotos) geraderücken, siehe [OcrDewarp]. */
    private val dewarp: Boolean = true,
) : Closeable {
    /** Erkannte Seiten für die Prüfansicht: Vorschaubild (JPEG, aufgerichtet) und Zeilen mit Lage. */
    val views = mutableListOf<PageView>()

    private val codes: List<String> = languages.filter { code ->
        OcrLanguages.byCode(code)?.let { File(dataDir, "tessdata/${it.fileName}").isFile } == true
    }
    /** Drehung der letzten Seite (Grad, im Uhrzeigersinn). */
    var rotation = 0.0
        private set
    /** Die letzte Seite lag auf dem Kopf (gegenüber der gemessenen Zeilenlage). */
    private var flipped = false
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

    /** Erkannte Zeilen (Einheiten der gedrehten Seite); mit [region] (x0, y0, x1, y1 in denselben Einheiten) nur dieser Ausschnitt. */
    private fun ocrLines(source: PageSource, rotation: Double, dpi: Int, region: DoubleArray? = null): List<OcrLine> {
        val bitmap = source.render(dpi, rotation)
        val w = bitmap.width
        val h = bitmap.height
        var gray = OcrImage.normalizeBackground(grayOf(bitmap), w, h, dpi)
        bitmap.recycle()
        if (dpi == this.dpi) gray = straighten(gray, w, h, rotation, dpi)
        val api = tess()
        api.setVariable("user_defined_dpi", dpi.toString())
        api.setImage(gray, w, h, 1, w)
        if (region != null) {
            // Tesseract liefert die Lage danach weiter im ganzen Bild, der Ausschnitt muss nicht herausgerechnet werden
            val scale = dpi / 72.0
            val left = (region[0] * scale).toInt().coerceIn(0, w)
            val top = (region[1] * scale).toInt().coerceIn(0, h)
            val right = (region[2] * scale).toInt().coerceIn(0, w)
            val bottom = (region[3] * scale).toInt().coerceIn(0, h)
            if (right - left < 8 || bottom - top < 8) { api.clear(); return emptyList() }
            api.setRectangle(left, top, right - left, bottom - top)
        }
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
        }
        try {
            if (region == null) rereadDigits(api, lines, w, h, factor)
        } finally {
            api.clear()
        }
        return lines
    }

    /**
     * Zeilen mit Ziffern einzeln nachlesen (Bild ist noch gesetzt): Tesseract4Android liest im Seitenzusammenhang „3. Kapitel“
     * als „5. Kapitel“, als einzelne Zeile richtig (am PC tritt das nicht auf). Übernommen werden nur Ziffern ([OcrLayout.fixDigits]).
     */
    private fun rereadDigits(api: TessBaseAPI, lines: List<OcrLine>, w: Int, h: Int, factor: Double) {
        val candidates = lines.filter { line -> line.text.any { it.isDigit() } }
        if (candidates.isEmpty()) return
        api.pageSegMode = TessBaseAPI.PageSegMode.PSM_SINGLE_LINE
        try {
            for (line in candidates) {
                checkCancel()
                val pad = (line.y1 - line.y0) / factor * 0.25
                val left = ((line.x0 / factor) - pad).toInt().coerceIn(0, w)
                val top = ((line.y0 / factor) - pad).toInt().coerceIn(0, h)
                val right = ((line.x1 / factor) + pad).toInt().coerceIn(0, w)
                val bottom = ((line.y1 / factor) + pad).toInt().coerceIn(0, h)
                if (right - left < 8 || bottom - top < 8) continue
                api.setRectangle(left, top, right - left, bottom - top)
                OcrLayout.fixDigits(line.text, api.utF8Text.orEmpty())?.let { line.text = it }
            }
        } finally {
            api.pageSegMode = TessBaseAPI.PageSegMode.PSM_AUTO
        }
    }

    /** Je Drehung der aktuellen Seite: Wölbung (null = flach) und Auflösung der Messung. */
    private val bends = mutableMapOf<Double, Pair<OcrDewarp.Bend?, Int>>()

    /** Gewölbte Seite geraderücken (siehe [OcrDewarp]); einmal je Seite und Drehung gemessen, am ausgeglichenen Bild. */
    private fun straighten(gray: ByteArray, w: Int, h: Int, rotation: Double, dpi: Int): ByteArray {
        if (!dewarp) return gray
        val bend = bends.getOrPut(rotation) { OcrDewarp.measure(gray, w, h, dpi) to dpi }.first ?: return gray
        return OcrDewarp.apply(gray, w, h, bend, dpi.toDouble() / bends.getValue(rotation).second)
    }

    /** Bild derselben Seite (andere Auflösung) so geraderücken wie die erkannte Seite; gibt das alte frei, wenn es ersetzt wird. */
    private fun followBend(bitmap: Bitmap, rotation: Double, dpi: Int): Bitmap {
        val (bend, measuredDpi) = bends[rotation] ?: return bitmap
        if (bend == null) return bitmap
        val w = bitmap.width
        val h = bitmap.height
        val pixels = IntArray(w * h).also { bitmap.getPixels(it, 0, w, 0, 0, w, h) }
        bitmap.recycle()
        return Bitmap.createBitmap(OcrDewarp.applyArgb(pixels, w, h, bend, dpi.toDouble() / measuredDpi), w, h, Bitmap.Config.ARGB_8888)
    }

    /** Gedruckte Seitenzahl suchen ([OcrPage.number]); bei Bildordnern, um die Seiten danach zu sortieren. */
    var pageNumbers = false

    /**
     * Seitenzahl, die Tesseract im ganzen Bild übergangen hat (allein stehend, oft im Schatten am Seitenrand): frei stehende
     * Zifferngruppen im oberen und unteren Randstreifen eng ausschneiden und einzeln lesen ([OcrImage.pageNumberBoxes]).
     */
    private fun findPageNumber(source: PageSource, rotation: Double): Int? {
        val bitmap = source.render(dpi, rotation)
        val w = bitmap.width
        val h = bitmap.height
        val gray = straighten(OcrImage.normalizeBackground(grayOf(bitmap), w, h, dpi), w, h, rotation, dpi)
        bitmap.recycle()
        val api = tess()
        // als ein Wort lesen: mit der Seitenaufteilung (PSM_AUTO) liest Tesseract4Android eine klare „63“ als „65“ (am PC nicht)
        api.pageSegMode = TessBaseAPI.PageSegMode.PSM_SINGLE_WORD
        try {
            for (relative in listOf(true, false)) {
                for (crop in OcrImage.pageNumberBoxes(gray, w, h, dpi, relative)) {
                    checkCancel()
                    api.setVariable("user_defined_dpi", dpi.toString())
                    api.setImage(crop.pixels, crop.width, crop.height, 1, crop.width)
                    val text = api.utF8Text.orEmpty()
                    api.clear()
                    OcrLayout.parsePageNumber(text)?.let { return it }
                }
            }
            return null
        } finally {
            api.pageSegMode = TessBaseAPI.PageSegMode.PSM_AUTO
        }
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

    /** Drehung, die die Zeilen waagrecht legt (auf dem Kopf oder nicht), gemessen an einem kleinen Bild; null ohne genug Text. */
    private fun measure(source: PageSource): Double? {
        val bitmap = source.render(SKEW_DPI, 0.0)
        val w = bitmap.width
        val h = bitmap.height
        val gray = OcrImage.normalizeBackground(grayOf(bitmap), w, h, SKEW_DPI)
        bitmap.recycle()
        val phi = OcrImage.estimateSkew(gray, w, h, SKEW_DPI.toDouble()) ?: return null
        return if (Math.abs(phi) < MIN_SKEW) 0.0 else -phi
    }

    private fun norm(angle: Double) = ((angle % 360) + 360) % 360

    /**
     * Text und Abbildungen einer Seite. Lage und Schräglage werden vorher gemessen (Handyfotos liegen oft quer oder schief, die
     * Kamera merkt das bei Aufnahmen senkrecht nach unten nicht); ob die Seite auf dem Kopf steht, entscheidet die Erkennung.
     */
    fun recognize(source: PageSource): OcrPage {
        checkCancel()
        bends.clear()
        val measured = measure(source)
        val candidates = if (measured == null) {
            listOf(rotation) + listOf(0.0, 180.0, 90.0, 270.0).filter { it != rotation }
        } else {
            val upright = norm(measured)
            val turned = norm(measured + 180)
            (if (flipped) listOf(turned, upright) else listOf(upright, turned)) + listOf(norm(measured + 90), norm(measured - 90))
        }
        var rot = candidates[0]
        var lines = ocrLines(source, rot, dpi)
        if (score(lines) < OcrImage.MIN_ORIENTATION) {
            var best = rot
            var bestScore = score(lines)
            for (other in candidates.drop(1)) {
                checkCancel()
                val s = score(ocrLines(source, other, PROBE_DPI))
                if (s > bestScore + 0.03) { best = other; bestScore = s }
                if (bestScore >= OcrImage.MIN_ORIENTATION) break
            }
            if (best != rot) {
                rot = best
                lines = ocrLines(source, rot, dpi)
            }
        }
        rotation = rot
        if (measured != null) flipped = Math.abs(norm(rot - measured) - 180) < 1
        if (decideLanguage(lines)) lines = ocrLines(source, rot, dpi)
        // Initialen: den Bereich rechts davon allein erkennen (OcrLayout.InitialSpot); von unten nach oben, damit die Nummern stimmen
        for (spot in OcrLayout.findInitials(lines).sortedByDescending { it.index }) {
            checkCancel()
            lines = OcrLayout.applyInitial(lines, spot, ocrLines(source, rot, dpi, doubleArrayOf(spot.x0, spot.y0, spot.x1, spot.y1)))
        }
        markCut(source, rot, lines)
        val (_, width, height) = rotationMatrix(source.widthPt, source.heightPt, rot)
        val figures = if (keepImages && images != null) figures(source, rot, lines) else emptyList()
        if (figures.isNotEmpty()) {
            lines = lines.filter { ln -> OcrLayout.isGoodLine(ln.text) || figures.none { f -> inside(ln, f) } }
        }
        if (previews) views += preview(source, rot, lines, width, height)
        val page = OcrPage((lines + figures).toMutableList(), width, height, ordered = true)
        if (pageNumbers) page.number = OcrLayout.pageNumber(page) ?: findPageNumber(source, rot)
        return page
    }

    /** Kleines Bild der aufgerichteten Seite (JPEG) mit den erkannten Zeilen, für die Prüfansicht. */
    private fun preview(source: PageSource, rotation: Double, lines: List<OcrLine>, width: Double, height: Double): PageView {
        val bitmap = followBend(source.render(PREVIEW_DPI, rotation), rotation, PREVIEW_DPI) // Zeilen stammen aus der geraderückten Seite
        val jpeg = ByteArrayOutputStream().also { bitmap.compress(Bitmap.CompressFormat.JPEG, 70, it) }.toByteArray()
        bitmap.recycle()
        return PageView(jpeg, width, height, lines.filter { it.text.isNotBlank() }.map { PageLine(it.x0, it.y0, it.x1, it.y1, it.text) })
    }

    /** Zeilen, die am Rand des Originalbildes enden (links oder rechts), als abgeschnitten markieren. */
    private fun markCut(source: PageSource, rotation: Double, lines: List<OcrLine>) {
        val inverse = Matrix().also { rotationMatrix(source.widthPt, source.heightPt, rotation).first.invert(it) }
        val tolerance = EDGE_SHARE * minOf(source.widthPt, source.heightPt)
        for (ln in lines) {
            val ends = floatArrayOf(ln.x0.toFloat(), ln.cy.toFloat(), ln.x1.toFloat(), ln.cy.toFloat())
            inverse.mapPoints(ends)
            ln.cut = (0 until 2).any { i ->
                val x = ends[2 * i].toDouble()
                val y = ends[2 * i + 1].toDouble()
                minOf(minOf(x, source.widthPt - x), minOf(y, source.heightPt - y)) < tolerance
            }
        }
    }

    private fun inside(line: OcrLine, figure: OcrLine): Boolean {
        val cx = (line.x0 + line.x1) / 2
        return cx in figure.x0..figure.x1 && line.cy in figure.y0..figure.y1
    }

    private fun figures(source: PageSource, rotation: Double, lines: List<OcrLine>): List<OcrLine> {
        val collector = images ?: return emptyList()
        val mask = followBend(source.render(MASK_DPI, rotation), rotation, MASK_DPI)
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
        val page = followBend(source.render(IMAGE_DPI, rotation), rotation, IMAGE_DPI)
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
        const val PREVIEW_DPI = 110
        const val MIN_DETECT_LETTERS = 150
        const val SKEW_DPI = 100
        const val MIN_SKEW = 0.4
        const val EDGE_SHARE = 0.015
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

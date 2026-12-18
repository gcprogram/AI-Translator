package app.aitranslator.ocr

import app.aitranslator.core.ImageCollector
import app.aitranslator.core.OcrLayout
import app.aitranslator.core.OcrPage
import app.aitranslator.core.PageView
import app.aitranslator.core.imageIdOfLine
import app.aitranslator.core.imageToken
import app.aitranslator.core.sniffImageSize
import app.aitranslator.io.DocumentReader
import java.io.File

data class OcrResult(val text: String, val pages: Int, val language: String?, val views: List<PageView> = emptyList())

/** Fortschritt: erledigte Seiten, Seiten gesamt, Text für die Anzeige. */
typealias OcrProgress = (done: Int, total: Int, text: String) -> Unit

/**
 * Texterkennung ganzer Dokumente (Gegenstück zu `ocr_document` in translator/ocr.py): gescannte PDFs, EPUB/DOCX mit Seitenbildern,
 * einzelne JPG/PNG und eine Folge von Bildern (Ordner). Gemischte PDFs: Seiten mit Text liest der normale PDF-Leser.
 */
object OcrDocuments {
    val IMAGE_EXTENSIONS = listOf("jpg", "jpeg", "png")
    val OCR_EXTENSIONS = listOf("pdf", "epub", "docx") + IMAGE_EXTENSIONS
    const val MIN_PAGE_LETTERS = 20
    const val MIN_PAGE_IMAGE_PIXELS = 700

    fun isImage(fileName: String) = DocumentReader.extensionOf(fileName) in IMAGE_EXTENSIONS

    /** Seiten eines PDF, die erkannt werden müssten (0 = alles hat Text). Ohne [mixed]: alle oder keine. */
    fun pdfPagesNeedingOcr(bytes: ByteArray, pageCount: Int, mixed: Boolean): Int {
        val letters = DocumentReader.pdfLettersPerPage(bytes)
        val empty = (1..pageCount).count { (letters[it] ?: 0) < MIN_PAGE_LETTERS }
        if (mixed) return empty
        val total = letters.values.sum()
        return if (total < MIN_PAGE_LETTERS * maxOf(1, pageCount) / 4) pageCount else 0
    }

    fun recognize(
        fileName: String, bytes: ByteArray, engine: OcrEngine, cacheDir: File, images: ImageCollector?,
        mixed: Boolean, progress: OcrProgress = { _, _, _ -> },
    ): OcrResult = when (DocumentReader.extensionOf(fileName)) {
        in IMAGE_EXTENSIONS -> {
            progress(0, 1, fileName)
            val page = engine.recognize(ImagePageSource(bytes))
            progress(1, 1, "Fertig")
            OcrResult(OcrLayout.buildText(listOf(page)), 1, engine.detected, engine.views.toList())
        }
        "pdf" -> recognizePdf(bytes, engine, cacheDir, images, mixed, progress)
        "epub", "docx" -> recognizeEmbedded(fileName, bytes, engine, images, progress)
        else -> throw OcrException("Texterkennung für diese Datei wird nicht unterstützt.")
    }

    /** Bilder in der gegebenen Reihenfolge (Ordner); [load] liest ein Bild erst, wenn es dran ist. */
    fun recognizeImages(names: List<String>, load: (Int) -> ByteArray, engine: OcrEngine, progress: OcrProgress = { _, _, _ -> }): OcrResult {
        if (names.isEmpty()) throw OcrException("Der Ordner enthält keine JPG- oder PNG-Bilder.")
        engine.pageNumbers = true
        val pages = names.mapIndexed { i, name ->
            progress(i, names.size, "Bild ${i + 1}/${names.size}: $name")
            engine.recognize(ImagePageSource(load(i)))
        }
        progress(names.size, names.size, "Fertig")
        // Fotos geraten beim Zuschneiden oder mit zwei Kameras leicht durcheinander: nach gedruckter Seitenzahl sortieren
        val order = OcrLayout.pageOrder(pages.map { it.number })
        android.util.Log.i("AiTranslatorOcr", "Seitenzahlen ${names.zip(pages.map { it.number })} → Reihenfolge ${order.map { names[it] }}")
        val views = engine.views.toList().let { v -> if (v.size == order.size) order.map { v[it] } else v }
        return OcrResult(OcrLayout.buildText(order.map { pages[it] }), names.size, engine.detected, views)
    }

    /** Dateinamen in natürlicher Reihenfolge (Seite2 vor Seite10). */
    fun naturalOrder(names: List<String>): List<String> {
        val token = Regex("\\d+|\\D+")
        return names.sortedWith { a, b ->
            val ta = token.findAll(a.lowercase()).map { it.value }.toList()
            val tb = token.findAll(b.lowercase()).map { it.value }.toList()
            for (i in 0 until minOf(ta.size, tb.size)) {
                val x = ta[i]
                val y = tb[i]
                val c = if (x[0].isDigit() && y[0].isDigit()) x.toBigInteger().compareTo(y.toBigInteger()) else x.compareTo(y)
                if (c != 0) return@sortedWith c
            }
            ta.size - tb.size
        }
    }

    private fun recognizePdf(
        bytes: ByteArray, engine: OcrEngine, cacheDir: File, images: ImageCollector?, mixed: Boolean, progress: OcrProgress,
    ): OcrResult = PdfPages(bytes, cacheDir).use { pdf ->
        val total = pdf.pageCount
        val textPages = if (mixed) {
            val letters = DocumentReader.pdfLettersPerPage(bytes)
            (1..total).filter { (letters[it] ?: 0) >= MIN_PAGE_LETTERS }.toSet()
        } else emptySet()
        val parts = mutableListOf<String>()
        val run = mutableListOf<OcrPage>()   // aufeinanderfolgende Scanseiten: gemeinsam, damit Absätze weiterlaufen
        val textRun = mutableSetOf<Int>()
        var recognized = 0
        fun flushScans() { if (run.isNotEmpty()) { parts += OcrLayout.buildText(run); run.clear() } }
        fun flushText() { if (textRun.isNotEmpty()) { parts += DocumentReader.readPdfPages(bytes, textRun.toSet(), images); textRun.clear() } }
        for (i in 0 until total) {
            if (i + 1 in textPages) {
                flushScans()
                textRun += i + 1
                continue
            }
            flushText()
            progress(i, total, "Seite ${i + 1}/$total wird erkannt…")
            run += engine.recognize(pdf.page(i))
            recognized++
        }
        flushScans()
        flushText()
        progress(total, total, "Fertig")
        OcrResult(parts.filter { it.isNotBlank() }.joinToString("\n\n"), recognized, engine.detected, engine.views.toList())
    }

    /** EPUB/DOCX, deren Seiten Bilder sind: große Bilder werden erkannt und durch ihren Text ersetzt, kleine bleiben Bilder. */
    private fun recognizeEmbedded(fileName: String, bytes: ByteArray, engine: OcrEngine, images: ImageCollector?, progress: OcrProgress): OcrResult {
        val collector = ImageCollector()
        val paragraphs = DocumentReader.read(fileName, bytes, collector).split("\n\n")
        val ids = paragraphs.map { imageIdOfLine(it) }
        val scans = ids.filterNotNull().filter { id ->
            val size = collector.images[id]?.let { sniffImageSize(it.bytes) }
            size != null && minOf(size.first, size.second) >= MIN_PAGE_IMAGE_PIXELS
        }.toSet()
        if (scans.isEmpty()) throw OcrException("Das Dokument enthält keine Seitenbilder, die erkannt werden könnten.")
        val out = mutableListOf<String>()
        val run = mutableListOf<OcrPage>()
        var done = 0
        fun flush() {
            if (run.isNotEmpty()) {
                OcrLayout.buildText(run).takeIf { it.isNotBlank() }?.let { out += it }
                run.clear()
            }
        }
        paragraphs.zip(ids).forEach { (paragraph, id) ->
            if (id != null && id in scans) {
                progress(done, scans.size, "Seitenbild ${done + 1}/${scans.size} wird erkannt…")
                run += engine.recognize(ImagePageSource(collector.images.getValue(id).bytes))
                done++
                return@forEach
            }
            flush()
            if (id == null) out += paragraph
            else if (images != null) collector.images[id]?.let { out += imageToken(images.add(it.bytes, it.mime)) }
        }
        flush()
        progress(scans.size, scans.size, "Fertig")
        return OcrResult(out.joinToString("\n\n"), scans.size, engine.detected, engine.views.toList())
    }
}

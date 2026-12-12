package app.aitranslator.io

import app.aitranslator.core.ImageCollector
import app.aitranslator.core.OcrLayout
import app.aitranslator.core.WS
import app.aitranslator.core.imageToken
import app.aitranslator.core.isRemoteSource
import app.aitranslator.core.mimeForExtension
import app.aitranslator.core.sniffMime
import app.aitranslator.core.joinParagraphs
import app.aitranslator.core.markHeadings
import app.aitranslator.core.markPdfHeadings
import app.aitranslator.core.groupPdfLines
import org.jsoup.Jsoup
import org.jsoup.nodes.Element
import org.jsoup.parser.Parser
import org.w3c.dom.Node
import java.io.ByteArrayInputStream
import java.net.URLDecoder
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import javax.xml.parsers.DocumentBuilderFactory

/** Liest TXT, MD, PDF, DOCX, EPUB und HTML und liefert Text mit Markdown-artiger Absatzstruktur. */
object DocumentReader {
    val SUPPORTED_EXTENSIONS = listOf("txt", "md", "pdf", "docx", "epub", "html", "htm")
    private val SPACES = Regex("$WS+")

    fun extensionOf(fileName: String): String = fileName.substringAfterLast('.', "").lowercase()

    /**
     * [fileName] bestimmt das Format (nur die Endung zählt). Wirft [IllegalArgumentException] bei unbekanntem Format.
     * Mit [images] werden Bilder aus EPUB, DOCX, HTML und Markdown gesammelt und stehen als Absatz `[[Bild n]]` an ihrer Stelle im Text;
     * ohne bleiben sie unberücksichtigt. Aus PDF kommen Bilder ab einer Mindestgröße (keine Linien, Masken, Zierpunkte).
     */
    fun read(fileName: String, bytes: ByteArray, images: ImageCollector? = null): String {
        val text = when (val ext = extensionOf(fileName)) {
            "txt" -> readText(bytes)
            "md" -> readMarkdown(readText(bytes), images)
            "pdf" -> readPdf(bytes, images)
            "docx" -> readDocx(bytes, images)
            "epub" -> readEpub(bytes, images)
            "html", "htm" -> readHtml(bytes, images)
            else -> throw IllegalArgumentException("Dateiformat ${if (ext.isEmpty()) "(ohne Endung)" else ".$ext"} wird nicht unterstützt.")
        }
        return markHeadings(text.trim())
    }

    fun readText(bytes: ByteArray): String {
        val withoutBom = if (bytes.size >= 3 && bytes[0] == 0xEF.toByte() && bytes[1] == 0xBB.toByte() && bytes[2] == 0xBF.toByte()) {
            bytes.copyOfRange(3, bytes.size)
        } else bytes
        val text = try {
            Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(withoutBom)).toString()
        } catch (e: CharacterCodingException) {
            charset("windows-1252").decode(ByteBuffer.wrap(withoutBom)).toString()
        }
        // Windows-Zeilenenden (\r\n) und alte Mac-Enden (\r) zu \n: Absätze erkennt der Rest nur an Leerzeilen (\n\n)
        return text.replace("\r\n", "\n").replace('\r', '\n')
    }

    // --- Markdown-Bilder -----------------------------------------------------------------------

    // ![Text](Adresse "Titel"), mit Verweis darum ([![Text](Bild)](Ziel)) oder als HTML <img src="…">; Gruppen 1–6 = Adresse
    private const val MD_TITLE = """(?:\s+(?:"[^"]*"|'[^']*'))?"""
    private val MD_IMAGE = Regex(
        """\[\s*!\[[^\]]*\]\(\s*(?:<([^>]*)>|([^)\s]*))$MD_TITLE\s*\)\s*\]\([^)]*\)""" +
            """|!\[[^\]]*\]\(\s*(?:<([^>]*)>|([^)\s]*))$MD_TITLE\s*\)""" +
            """|<img\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)')[^>]*>""",
        RegexOption.IGNORE_CASE,
    )

    /**
     * Wie Text; Bilder werden zu eigenen Absätzen `[[Bild n]]` (ein Bild mitten im Absatz steht dahinter). Eingebettete (`data:`)
     * und verlinkte Bilder kommen mit; Dateiverweise neben der Datei lassen sich über den Dateiwähler nicht auflösen und stehen in
     * `failed`. Ohne [images] entfallen die Verweise, damit das Sprachmodell keine Dateipfade übersetzt.
     */
    private fun readMarkdown(text: String, images: ImageCollector?): String {
        val out = mutableListOf<String>()
        for (paragraph in text.split(Regex("\n[ \t]*\n"))) {
            val sources = mutableListOf<String>()
            val replaced = MD_IMAGE.replace(paragraph) { match ->
                sources += (1..6).firstNotNullOfOrNull { match.groupValues[it].ifEmpty { null } } ?: ""
                ""
            }
            val cleaned = replaced.lines().filter { it.isNotBlank() }.joinToString("\n")
            if (cleaned.isNotBlank()) out.add(cleaned)
            if (images == null) continue
            for (raw in sources) {
                val source = raw.trim()
                if (source.isEmpty()) continue
                val loadable = source.startsWith("data:") || source.startsWith("http://") || source.startsWith("https://") || source.startsWith("//")
                val id = if (loadable) images.addSource(source) else { images.failed += source.take(200); null }
                if (id != null) out.add(imageToken(id))
            }
        }
        return out.joinToString("\n\n")
    }

    // --- PDF ---------------------------------------------------------------------------------

    private fun readPdf(bytes: ByteArray, images: ImageCollector?): String =
        joinParagraphs(markPdfHeadings(groupPdfLines(PdfTextExtractor.extractLines(bytes, images))))

    /** Nur die Seiten [pages] (ab 1 gezählt) eines PDF: für gemischte PDFs, deren übrige Seiten die Texterkennung liest. */
    fun readPdfPages(bytes: ByteArray, pages: Set<Int>, images: ImageCollector?): String =
        markHeadings(joinParagraphs(markPdfHeadings(groupPdfLines(PdfTextExtractor.extractLines(bytes, images).filter { it.page in pages }))).trim())

    /** Buchstaben je Seite (ab 1 gezählt): Seiten mit (fast) keinem Text sind gescannt. */
    fun pdfLettersPerPage(bytes: ByteArray): Map<Int, Int> =
        PdfTextExtractor.extractLines(bytes).groupBy { it.page }.mapValues { (_, lines) -> lines.sumOf { OcrLayout.letters(it.text) } }

    // --- DOCX --------------------------------------------------------------------------------

    private const val W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    private const val R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

    /** Bild aus dem Archiv in die Sammlung übernehmen; liefert den Platzhalter oder null, wenn die Datei fehlt. */
    private fun addImage(images: ImageCollector, path: String, entries: Map<String, ByteArray>): String? {
        val bytes = entries[path]?.takeIf { it.isNotEmpty() } ?: return null
        return imageToken(images.add(bytes, sniffMime(bytes) ?: mimeForExtension(extensionOf(path))))
    }

    internal fun parseXml(bytes: ByteArray): org.w3c.dom.Document {
        val factory = DocumentBuilderFactory.newInstance()
        factory.isNamespaceAware = true
        try {
            factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true) // keine externen Entitäten
        } catch (e: Exception) {
            // Android-Parser kennt das Feature nicht und löst Entitäten ohnehin nicht auf
        }
        return factory.newDocumentBuilder().parse(ByteArrayInputStream(bytes))
    }

    private fun children(node: Node): List<Node> = (0 until node.childNodes.length).map { node.childNodes.item(it) }

    private fun styleNames(entries: Map<String, ByteArray>): Map<String, String> {
        val bytes = entries["word/styles.xml"] ?: return emptyMap()
        val styles = parseXml(bytes).getElementsByTagNameNS(W, "style")
        val names = mutableMapOf<String, String>()
        for (i in 0 until styles.length) {
            val style = styles.item(i) as org.w3c.dom.Element
            val id = style.getAttributeNS(W, "styleId")
            val name = (children(style).firstOrNull { it.localName == "name" } as? org.w3c.dom.Element)?.getAttributeNS(W, "val")
            if (id.isNotEmpty() && !name.isNullOrEmpty()) names[id] = name
        }
        return names
    }

    private fun paragraphText(paragraph: Node): String {
        val sb = StringBuilder()
        fun walk(node: Node) {
            for (child in children(node)) {
                if (child.nodeType != Node.ELEMENT_NODE) continue
                when (child.localName) {
                    "t" -> sb.append(child.textContent)
                    "tab" -> sb.append('\t')
                    "br", "cr" -> sb.append('\n')
                    "pPr", "rPr" -> Unit
                    else -> walk(child)
                }
            }
        }
        walk(paragraph)
        return sb.toString()
    }

    /** Beziehungs-Nummer -> Zielpfad (z. B. rId5 -> word/media/image1.png). */
    private fun docxRelationships(entries: Map<String, ByteArray>): Pair<Map<String, String>, Map<String, String>> {
        val bytes = entries["word/_rels/document.xml.rels"] ?: return emptyMap<String, String>() to emptyMap()
        val nodes = parseXml(bytes).getElementsByTagName("Relationship")
        val rels = mutableMapOf<String, String>()
        val external = mutableMapOf<String, String>() // verlinkte Bilder: Nummer -> Adresse
        for (i in 0 until nodes.length) {
            val rel = nodes.item(i) as org.w3c.dom.Element
            if (rel.getAttribute("TargetMode") != "External") rels[rel.getAttribute("Id")] = resolve("word/", rel.getAttribute("Target"))
            else external[rel.getAttribute("Id")] = rel.getAttribute("Target")
        }
        return rels to external
    }

    /** Beziehungs-Nummern der Bilder in einem Absatz (DrawingML und älteres VML). */
    private fun embeddedImageIds(paragraph: Node): List<String> {
        val element = paragraph as org.w3c.dom.Element
        val ids = mutableListOf<String>()
        val blips = element.getElementsByTagNameNS("*", "blip")
        for (i in 0 until blips.length) {
            val blip = blips.item(i) as org.w3c.dom.Element
            // eingebettet (embed) oder nur verlinkt (link)
            listOf("embed", "link").firstNotNullOfOrNull { blip.getAttributeNS(R, it).takeIf { id -> id.isNotEmpty() } }?.let(ids::add)
        }
        val vml = element.getElementsByTagNameNS("*", "imagedata")
        for (i in 0 until vml.length) (vml.item(i) as org.w3c.dom.Element).getAttributeNS(R, "id").takeIf { it.isNotEmpty() }?.let(ids::add)
        return ids
    }

    private fun headingPrefix(paragraph: Node, styles: Map<String, String>): String {
        val pPr = children(paragraph).firstOrNull { it.localName == "pPr" } ?: return ""
        val pStyle = children(pPr).firstOrNull { it.localName == "pStyle" } as? org.w3c.dom.Element ?: return ""
        val id = pStyle.getAttributeNS(W, "val")
        val name = (styles[id] ?: id).lowercase()
        if (name == "title") return "# "
        if (name.startsWith("heading")) {
            val level = Regex("""\d+""").find(name)?.value?.toIntOrNull() ?: 1
            return "#".repeat(level.coerceIn(1, 6)) + " "
        }
        return ""
    }

    private fun readDocx(bytes: ByteArray, images: ImageCollector?): String {
        val entries = unzip(bytes)
        val (relationships, externalLinks) = if (images != null) docxRelationships(entries) else emptyMap<String, String>() to emptyMap()
        val documentXml = entries["word/document.xml"] ?: throw IllegalArgumentException("Keine gültige DOCX-Datei (word/document.xml fehlt).")
        val styles = styleNames(entries)
        val body = parseXml(documentXml).getElementsByTagNameNS(W, "body").item(0)
        val blocks = mutableListOf<String>()
        for (item in children(body)) {
            when (item.localName) {
                "tbl" -> for (row in children(item).filter { it.localName == "tr" }) {
                    val cells = children(row).filter { it.localName == "tc" }.map { cell ->
                        children(cell).filter { it.localName == "p" }.joinToString("\n") { paragraphText(it) }.trim()
                    }
                    if (cells.any { it.isNotEmpty() }) blocks.add(cells.joinToString(" | "))
                }
                "p" -> {
                    val text = paragraphText(item).trim()
                    if (text.isNotEmpty()) blocks.add(headingPrefix(item, styles) + text)
                    if (images != null) {
                        for (id in embeddedImageIds(item)) {
                            val token = relationships[id]?.let { path -> addImage(images, path, entries) }
                                ?: externalLinks[id]?.let { link -> images.addSource(link)?.let(::imageToken) }
                            if (token != null) blocks.add(token)
                        }
                    }
                }
            }
        }
        return blocks.joinToString("\n\n")
    }

    // --- EPUB --------------------------------------------------------------------------------

    private fun resolve(baseDir: String, href: String): String {
        val decoded = URLDecoder.decode(href.substringBefore('#').replace("+", "%2B"), "UTF-8")
        val parts = mutableListOf<String>()
        for (segment in ((if (decoded.startsWith("/")) "" else baseDir) + decoded).split('/')) { // '/x' ist ab Archivwurzel
            when (segment) {
                "", "." -> Unit
                ".." -> if (parts.isNotEmpty()) parts.removeAt(parts.lastIndex)
                else -> parts.add(segment)
            }
        }
        return parts.joinToString("/")
    }

    private val TOC_NAME = Regex("^(?:toc|nav|ncx|contents?|sommaire|table[-_ ]?(?:des[-_ ]?mati[eè]res|of[-_ ]?contents))\\b", RegexOption.IGNORE_CASE)
    private val BLANK_LINE = Regex("\\n\\s*\\n")
    private const val BLOCK_TAGS = "div, p, h1, h2, h3, h4, h5, h6, li, ul, ol, table, blockquote, section"

    /** Absatz- und Bild-Tags eines Kapitels; ohne <p>/<h*> steht der Text in <div>s oder direkt im <body>. */
    private fun epubTags(soup: org.jsoup.nodes.Document): List<Element> {
        for (br in soup.select("br")) br.replaceWith(org.jsoup.nodes.TextNode("\n")) // sonst klebt „Wort<br>Wort“ zusammen
        val tags = soup.select("h1, h2, h3, h4, h5, h6, p, li, blockquote, img, image")
        fun hasText(list: List<Element>) = list.any { it.tagName() != "img" && it.tagName() != "image" && it.text().isNotBlank() }
        if (hasText(tags)) return tags
        val leaves = soup.select("div, img, image").filter { it.tagName() != "div" || it.children().none { child -> child.select(BLOCK_TAGS).isNotEmpty() } }
        if (hasText(leaves)) return leaves
        return if (soup.body().text().isNotBlank()) listOf(soup.body()) else leaves
    }

    /** Text eines Listenpunkts ohne darin verschachtelte Listen: deren Punkte stehen als eigene Absätze dahinter. */
    private fun listItemText(li: Element): String {
        val out = StringBuilder()
        fun walk(node: org.jsoup.nodes.Node) {
            for (child in node.childNodes()) {
                if (child is org.jsoup.nodes.TextNode) out.append(child.wholeText)
                else if (child is Element && child.tagName() != "li") walk(child)
            }
        }
        walk(li)
        return out.toString()
    }

    /**
     * Absätze aus den Tags eines Kapitels (EPUB) oder einer HTML-Seite. Überschriften werden zu `#`; Bilder stehen in
     * Dokumentreihenfolge als `[[Bild n]]` zwischen den Absätzen. [imageFor] liefert zu einem src den Platzhalter oder null
     * (ohne [imageFor] entfallen die Bilder).
     */
    private fun htmlBlocks(tags: List<Element>, imageFor: ((String) -> String?)?): List<String> {
        val blocks = mutableListOf<String>()
        for (tag in tags) {
            if (tag.tagName() == "img" || tag.tagName() == "image") {
                val source = listOf("src", "xlink:href", "href").firstNotNullOfOrNull { tag.attr(it).trim().ifEmpty { null } }
                if (imageFor != null && source != null) imageFor(source)?.let { blocks.add(it) }
                continue
            }
            if ((tag.tagName() == "blockquote" || tag.tagName() == "li") && tag.selectFirst("p") != null) continue // Inhalt kommt über die <p>
            if (tag.tagName() == "div" || tag.tagName() == "body") { // Text ohne Absatz-Tags: Leerzeile = neuer Absatz, einfacher Umbruch = Leerzeichen
                for (part in tag.wholeText().split(BLANK_LINE)) part.replace(SPACES, " ").trim().let { if (it.isNotEmpty()) blocks.add(it) }
                continue
            }
            val text = (if (tag.tagName() == "li") listItemText(tag) else tag.text()).replace(SPACES, " ").trim()
            if (text.isEmpty()) continue
            blocks.add(if (tag.tagName().startsWith("h")) "${"#".repeat(tag.tagName().substring(1).toInt())} $text" else text)
        }
        return blocks
    }

    private fun readEpub(bytes: ByteArray, images: ImageCollector?): String {
        val entries = unzip(bytes)
        val container = entries["META-INF/container.xml"] ?: throw IllegalArgumentException("Keine gültige EPUB-Datei (container.xml fehlt).")
        val opfPath = Jsoup.parse(String(container, Charsets.UTF_8), "", Parser.xmlParser()).selectFirst("rootfile[full-path]")
            ?.attr("full-path") ?: throw IllegalArgumentException("Keine gültige EPUB-Datei (kein Paketdokument).")
        val opf = Jsoup.parse(String(entries[opfPath] ?: throw IllegalArgumentException("Paketdokument $opfPath fehlt."), Charsets.UTF_8), "", Parser.xmlParser())
        val baseDir = opfPath.substringBeforeLast('/', "").let { if (it.isEmpty()) "" else "$it/" }

        val manifest = opf.select("manifest > item").associateBy { it.attr("id") }
        fun isDocument(item: Element) = item.attr("media-type").lowercase().let { it == "application/xhtml+xml" || it == "text/html" } ||
            item.attr("href").substringBefore('#').substringAfterLast('.').lowercase() in listOf("xhtml", "html", "htm")
        fun isNav(item: Element) = "nav" in item.attr("properties").split(' ')
        // Erst in Lesereihenfolge (Spine), danach alle weiteren Textdateien aus dem Manifest: manche Bücher führen im Spine nur
        // das Titelblatt, die Kapitel stehen nur im Manifest. Verzeichnisseiten außerhalb des Spine würden doppelt übersetzt.
        val items = opf.select("spine > itemref").mapNotNull { manifest[it.attr("idref")] }.filter { isDocument(it) && !isNav(it) }.toMutableList()
        val listed = items.map { resolve(baseDir, it.attr("href")) }.toMutableSet()
        for (item in manifest.values) {
            val path = resolve(baseDir, item.attr("href"))
            if (isDocument(item) && !isNav(item) && path !in listed && !TOC_NAME.containsMatchIn(path.substringAfterLast('/'))) {
                items.add(item)
                listed.add(path)
            }
        }

        val blocks = mutableListOf<String>()
        for (item in items) {
            val chapterPath = resolve(baseDir, item.attr("href"))
            val content = entries[chapterPath] ?: continue
            val chapterDir = chapterPath.substringBeforeLast('/', "").let { if (it.isEmpty()) "" else "$it/" }
            val soup = Jsoup.parse(String(content, Charsets.UTF_8))
            blocks += htmlBlocks(epubTags(soup), images?.let { collector ->
                { source: String ->
                    if (isRemoteSource(source)) collector.addSource(source)?.let { imageToken(it) } // data:-Bild (Base64) oder Link ins Netz
                    else addImage(collector, resolve(chapterDir, source), entries)
                }
            })
        }
        return blocks.joinToString("\n\n")
    }

    // --- HTML --------------------------------------------------------------------------------

    // Teile einer Webseite, die nicht zum Inhalt gehören (Navigation, Formulare, Skripte)
    private const val HTML_NOISE = "script, style, noscript, template, nav, aside, form, button, select, iframe, object"
    private val URI_SCHEME = Regex("^[a-z][a-z0-9+.-]*:", RegexOption.IGNORE_CASE)
    private val HTML_NOISE_ROLES = setOf("navigation", "banner", "contentinfo", "complementary", "search", "menu", "menubar", "toolbar")
    private val NOT_LETTERS = Regex("[^\\p{L}\\p{N}]+")

    /** Verborgen (`hidden`, `aria-hidden`, `display:none`) oder als Navigation, Kopf-/Fußbereich, Suche ausgezeichnet (`role`). */
    private fun isHtmlNoise(tag: Element): Boolean =
        tag.hasAttr("hidden") || tag.attr("aria-hidden").equals("true", ignoreCase = true) ||
            "display:none" in tag.attr("style").lowercase().replace(SPACES, "") || tag.attr("role").lowercase() in HTML_NOISE_ROLES

    private fun letters(text: String) = text.replace(NOT_LETTERS, "")

    /**
     * Eine Liste nur aus Links (Menü, Sprachauswahl, Kategorien, Inhaltsverzeichnis): mindestens zwei Punkte mit Text, und jeder
     * Punkt mit Text besteht nur aus Linktext.
     */
    private fun isLinkList(tag: Element): Boolean {
        val items = tag.children().filter { it.tagName() == "li" && letters(it.text()).isNotEmpty() }
        return items.size >= 2 && items.all { li -> letters(li.text()) == letters(li.select("a").joinToString("") { it.text() }) }
    }

    /**
     * Der Inhalt einer Webseite ohne Navigation, verborgene Teile und reine Linklisten (Menüs, Kategorien); gibt es `<main>` (sonst genau ein `<article>`), zählt nur dieser
     * Teil; sonst fallen Kopf- und Fußzeilen der Seite (`<header>`/`<footer>` außerhalb eines Artikels) weg.
     */
    private fun htmlContent(soup: org.jsoup.nodes.Document): org.jsoup.nodes.Document {
        soup.select(HTML_NOISE).remove()
        for (tag in soup.select("*")) {
            if (tag.parent() != null && (isHtmlNoise(tag) || ((tag.tagName() == "ul" || tag.tagName() == "ol") && isLinkList(tag)))) tag.remove()
        }
        val root = soup.selectFirst("main") ?: soup.select("article").singleOrNull()
        if (root != null) return Jsoup.parse("<html><body>${root.outerHtml()}</body></html>")
        for (tag in soup.select("header, footer")) if (tag.parents().none { it.tagName() == "article" }) tag.remove()
        return soup
    }

    /**
     * Eine Webseite (z. B. „Webseite speichern“): Absätze und Überschriften wie ein EPUB-Kapitel. Eingebettete Bilder (`data:`)
     * kommen mit; Bilder aus dem Netz werden bewusst nicht geladen und still übergangen. Dateiverweise neben der Seite lassen sich
     * über den Dateiwähler nicht auflösen (wie bei Markdown) und stehen in `failed`.
     */
    private fun readHtml(bytes: ByteArray, images: ImageCollector?): String {
        val soup = htmlContent(Jsoup.parse(ByteArrayInputStream(bytes), null, "")) // Kodierung aus BOM oder <meta charset>
        return htmlBlocks(epubTags(soup), images?.let { collector ->
            { source: String ->
                when {
                    source.startsWith("data:") -> collector.addSource(source)?.let { imageToken(it) }
                    isRemoteSource(source) || URI_SCHEME.containsMatchIn(source) -> null // http(s), //…, file:, javascript: usw.
                    else -> { collector.failed += source.take(200); null }
                }
            }
        }).joinToString("\n\n")
    }
}

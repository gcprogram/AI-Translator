package app.aitranslator.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Entspricht LayoutTests und FigureTests in tests/test_ocr.py des Desktop-Programms. */
class OcrLayoutTest {
    private val h = 12.0
    private val pitch = 16.0

    private fun body(lines: List<Pair<Double, String>>, xRight: Double = 500.0, top: Double = 100.0, left: Double = 72.0): MutableList<OcrLine> =
        lines.mapIndexed { i, (indent, text) ->
            val y = top + i * pitch
            val right = if (text.length > 40) xRight else left + indent + text.length * 5.5
            OcrLine(left + indent, y, right, y + h, text)
        }.toMutableList()

    private fun page(lines: MutableList<OcrLine>) = OcrPage(lines, 595.0, 842.0)

    @Test
    fun paragraphsFromIndentAndHyphenation() {
        val lines = body(listOf(
            15.0 to "Wir wurden vom grünen Zimmer direkt in einen langen golde-",
            0.0 to "nen Korridor teleportiert, der an den Gang erinnerte, den wir",
            0.0 to "bei unserer Ankunft betreten hatten.",
            15.0 to "Donut hob den Blick. »Carl, schau nur! Wir sind im Freien!«",
            0.0 to "Neben ihr stieß Mongo ein verunsichertes Krächzen aus.",
            15.0 to "»Wie enttäuschend«, sagte Donut.",
            15.0 to "Wände und Boden bestanden aus goldfarbenen Ziegeln. Ein Teppich",
            0.0 to "führte zu einer Tür am Ende des One-Night-",
            0.0 to "Stand-Gangs, und wir drei blieben stehen und sahen uns um, lange.",
        ))
        val paragraphs = OcrLayout.buildText(listOf(page(lines))).split("\n\n")
        assertEquals(paragraphs.toString(), 4, paragraphs.size)
        assertTrue("goldenen Korridor" in paragraphs[0])
        assertEquals("»Wie enttäuschend«, sagte Donut.", paragraphs[2])
        assertTrue("One-Night-Stand-Gangs" in paragraphs[3])
    }

    @Test
    fun pageOrder() {
        assertEquals(listOf(1, 2, 0), OcrLayout.pageOrder(listOf(3, 1, 2)))
        // Kapitelanfang ohne Zahl, hinter Seite 63 fotografiert, obwohl 64 folgt: wird 62
        assertEquals(listOf(1, 0, 2, 3), OcrLayout.pageOrder(listOf(63, null, 64, 65)))
        assertEquals(listOf(0, 1, 2), OcrLayout.pageOrder(listOf(10, null, 12)))
        assertEquals(listOf(1, 2, 0, 3), OcrLayout.pageOrder(listOf(5, null, null, 6)))
        assertEquals(listOf(0, 1, 2), OcrLayout.pageOrder(listOf(3, 4, null)))
        assertEquals(listOf(0, 1, 2, 3), OcrLayout.pageOrder(listOf(null, null, 1, 2)))
        assertEquals(listOf(0, 1, 2), OcrLayout.pageOrder(listOf(7, null, null)))
        // verlesene Zahl weit weg (Inhaltsverzeichnis) zählt nicht
        assertEquals((0 until 9).toList(), OcrLayout.pageOrder(listOf(null, null, null, 76, 5, null, 7, null, 9)))
    }

    @Test
    fun fixDigitsTakesOnlyDigits() {
        assertEquals("3. Kapitel", OcrLayout.fixDigits("5. Kapitel", "3. Kapitel"))
        assertNull(OcrLayout.fixDigits("64", "64"))
        // Müllzeilen und andere Buchstaben bleiben, wie sie waren
        assertNull(OcrLayout.fixDigits("000", "O0O@O"))
        assertNull(OcrLayout.fixDigits("7", "LS"))
        assertNull(OcrLayout.fixDigits("8 Die anderen Eunuchen", "ru ‘Die anderen Eunuchen"))
        assertNull(OcrLayout.fixDigits("Seite 5a", "Seite 3b"))
        assertEquals("im Jahr 1836 und 7", OcrLayout.fixDigits("im Jahr 1856 und 7", " im  Jahr 1836 und 7\n"))
    }

    @Test
    fun pageNumberFromLines() {
        val body = (0 until 20).map { OcrLine(50.0, 100.0 + 22 * it, 600.0, 120.0 + 22 * it, "Sie befanden sich vor einem Auditorium im Inneren") }
        fun page(extra: List<OcrLine>) = OcrPage((body + extra).toMutableList(), 700.0, 900.0)
        assertEquals(63, OcrLayout.pageNumber(page(listOf(OcrLine(300.0, 860.0, 330.0, 880.0, "63")))))
        assertEquals(12, OcrLayout.pageNumber(page(listOf(OcrLine(300.0, 20.0, 340.0, 40.0, "– 12 –")))))
        assertEquals(64, OcrLayout.parsePageNumber("64|"))
        assertNull(OcrLayout.pageNumber(page(listOf(OcrLine(300.0, 860.0, 330.0, 880.0, "XII")))))
        assertNull(OcrLayout.pageNumber(page(listOf(OcrLine(300.0, 600.0, 330.0, 620.0, "63")))))
        assertNull(OcrLayout.pageNumber(page(emptyList())))
    }

    @Test
    fun pageNumberBoxes() {
        val w = 2000
        val h = 3000
        val img = ByteArray(w * h) { 255.toByte() }
        fun fill(y0: Int, y1: Int, x0: Int, x1: Int, v: Int) { for (y in y0 until y1) for (x in x0 until x1) img[y * w + x] = v.toByte() }
        for (row in 0 until 20) fill(600 + row * 80, 626 + row * 80, 200, 1800, 30) // Fließtext
        fill(2850, 2880, 960, 978, 30)   // „6“
        fill(2850, 2880, 984, 1002, 30)  // „3“
        fill(2800, 2860, 20, 23, 30)     // Strich am Seitenrand
        fill(2840, 2900, 1600, 1617, 30) // Ziffer neben einer Zeile …
        fill(2850, 2870, 1650, 1900, 30) // … ist keine Seitenzahl
        val boxes = OcrImage.pageNumberBoxes(img, w, h, 300, true)
        assertEquals(1, boxes.size)
        assertEquals(listOf(42 + 40, 30 + 40), listOf(boxes[0].width, boxes[0].height))
        assertEquals(0, boxes[0].pixels[25 * boxes[0].width + 25].toInt())
        // direkt auf einem Schattenrand: mit fester Schwelle gefunden
        fill(2885, 3000, 0, w, 150)
        assertEquals(1, OcrImage.pageNumberBoxes(img, w, h, 300, false).size)
    }

    @Test
    fun initialSpanningTwoLines() {
        // Tesseract las „»W|as in aller Welt“ als eine hohe Zeile „)) WW in aller Welt“; rechts davon wird neu erkannt
        val lines = listOf(
            OcrLine(50.0, 300.0, 600.0, 340.0, ")) WW in aller Welt geht da nur vor sich?«, wunderte"),
            OcrLine(110.0, 322.0, 400.0, 340.0, "sich Gaoshun."),
        ) + (0 until 6).map { OcrLine(50.0, 345.0 + 22 * it, 600.0, 365.0 + 22 * it, "Sie befanden sich vor einem Auditorium im Inneren") }
        val spots = OcrLayout.findInitials(lines)
        assertEquals(1, spots.size)
        val spot = spots[0]
        assertEquals(listOf(0, 1), listOf(spot.index) + spot.followers)
        assertEquals('W', spot.letter)
        assertTrue(spot.quote)
        val right = listOf(OcrLine(108.0, 302.0, 600.0, 320.0, "7/as in aller Welt geht da nur vor sich?«, wunderte"), OcrLine(110.0, 322.0, 400.0, 340.0, "sich Gaoshun."))
        val out = OcrLayout.applyInitial(lines, spot, right)
        assertEquals("»Was in aller Welt geht da nur vor sich?«, wunderte", out[0].text)
        assertEquals("sich Gaoshun.", out[1].text)
        assertEquals(50.0, out[1].x0, 0.001)
        assertEquals(lines.size, out.size)
        val text = OcrLayout.buildText(listOf(OcrPage(out.toMutableList(), 700.0, 900.0)))
        assertTrue(text, text.startsWith("»Was in aller Welt geht da nur vor sich?«, wunderte sich Gaoshun."))
        // liefert die neue Erkennung kaum Text, bleibt alles, wie es war
        assertTrue(lines === OcrLayout.applyInitial(lines, spot, listOf(OcrLine(108.0, 302.0, 200.0, 320.0, "as"))))
    }

    @Test
    fun initialBesideTallLine() {
        // entzerrte Seite: zwei hohe Zeilen nebeneinander, links Initiale samt zweiter Zeile, rechts die erste ohne „W“
        val body = (0 until 6).map { OcrLine(50.0, 400.0 + 22 * it, 600.0, 420.0 + 22 * it, "Sie befanden sich vor einem Auditorium im Inneren") }
        val lines = listOf(
            OcrLine(120.0, 300.0, 400.0, 342.0, "as in aller Welt geht da nur vor sich?«, wunderte"),
            OcrLine(50.0, 300.0, 260.0, 345.0, "» We Gaoshun."),
        ) + body
        val spots = OcrLayout.findInitials(lines)
        assertEquals(1, spots.size)
        assertEquals(listOf(1, 0), listOf(spots[0].index) + spots[0].followers)
        assertEquals('W', spots[0].letter)
        assertTrue(spots[0].quote)
        val right = listOf(
            OcrLine(118.0, 302.0, 600.0, 320.0, "as in aller Welt geht da nur vor sich?«, wunderte"),
            OcrLine(118.0, 322.0, 400.0, 340.0, "sich Gaoshun."),
        )
        val out = OcrLayout.applyInitial(lines, spots[0], right)
        assertEquals(listOf("»Was in aller Welt geht da nur vor sich?«, wunderte", "sich Gaoshun."), out.take(2).map { it.text })
    }

    @Test
    fun tallHeadingIsNoInitial() {
        val lines = listOf(OcrLine(50.0, 100.0, 600.0, 160.0, "Lehrstunde im Inneren Palast")) +
            (0 until 6).map { OcrLine(50.0, 200.0 + 22 * it, 600.0, 220.0 + 22 * it, "Sie befanden sich vor einem Auditorium im Inneren") }
        assertTrue(OcrLayout.findInitials(lines).isEmpty())
        // gewölbte Zeilen, zu einer hohen verschmolzen: ganzes Wort statt Initiale
        val merged = listOf(OcrLine(50.0, 300.0, 600.0, 340.0, "Passives Einkommen ist keine Lösung EL"), OcrLine(110.0, 322.0, 400.0, 340.0, "sich Gaoshun.")) + lines.drop(1)
        assertTrue(OcrLayout.findInitials(merged).isEmpty())
    }

    @Test
    fun hyphenationWithMisreadCapital() {
        // „seuf-“ + „Zend“: Tesseract las das z groß; ein kleiner Wortteil vor dem Strich heißt Trennung, nicht Bindestrichwort
        val lines = body(listOf(
            15.0 to "Maomao resignierte also und beschloss, wenngleich seuf-",
            0.0 to "Zend, einen Brief nach Hause zu schicken. Eine x-",
            0.0 to "Achse und das E-",
            0.0 to "Mail blieben, wie sie waren, auch am Ende der langen Zeile.",
        ))
        val text = OcrLayout.buildText(listOf(page(lines)))
        assertTrue(text, "wenngleich seufzend, einen Brief" in text)
        assertTrue(text, "x-Achse" in text)
        assertTrue(text, "E-Mail" in text)
    }

    @Test
    fun shortLineWithSentenceEndClosesParagraphWithoutIndent() {
        val lines = body(listOf(
            0.0 to "Der erste Absatz hat keinen Einzug, aber eine kurze letzte",
            0.0 to "Zeile am Ende.",
            0.0 to "Der zweite Absatz beginnt ebenfalls ganz links und läuft weiter",
            0.0 to "bis hierher.",
        ))
        assertEquals(2, OcrLayout.buildText(listOf(page(lines))).split("\n\n").size)
    }

    @Test
    fun centeredMottoStaysTogetherAndGapSeparatesAuthor() {
        val lines = mutableListOf(
            OcrLine(99.0, 129.0, 460.0, 152.0, "Wer eine Katze am Schwanz hochhebt, lernt etwas,"),
            OcrLine(117.0, 155.0, 440.0, 175.0, "das man auf keine andere Weise lernen kann."),
            OcrLine(212.0, 207.0, 348.0, 222.0, "MARK TWAIN"),
        )
        assertEquals(
            listOf("Wer eine Katze am Schwanz hochhebt, lernt etwas, das man auf keine andere Weise lernen kann.", "MARK TWAIN"),
            OcrLayout.buildText(listOf(page(lines))).split("\n\n"),
        )
    }

    @Test
    fun paragraphContinuesOverPageBreakAndPageNumbersVanish() {
        val first = body(listOf(15.0 to "Der Mann trug einen Smoking und wartete auf uns. Seine Haut war dunkel-"))
        first += OcrLine(500.0, 790.0, 507.0, 801.0, "7")
        val second = mutableListOf(OcrLine(500.0, 30.0, 507.0, 41.0, "8"))
        second += body(listOf(
            0.0 to "grau, aus seiner Stirn ragten zwei kurze Hörner und er lächelte breit.",
            15.0 to "Ein neuer Absatz beginnt hier mit Einzug und geht noch etwas weiter.",
        ))
        val text = OcrLayout.buildText(listOf(page(first), page(second)))
        val paragraphs = text.split("\n\n")
        assertEquals(text, 2, paragraphs.size)
        assertTrue("dunkelgrau, aus seiner Stirn" in paragraphs[0])
        assertFalse("7" in text)
        assertFalse("8" in text)
    }

    @Test
    fun runningHeadersAreRemoved() {
        val pages = (0 until 4).map { n ->
            val lines = mutableListOf(OcrLine(200.0, 30.0, 400.0, 40.0, "DUNGEON CRAWLER CARL ${n + 10}"))
            lines += body(listOf(15.0 to "Seite $n: Dieser Absatz ist lang genug, um als Fließtext zu gelten, wirklich.", 0.0 to "Und hier endet er."))
            page(lines)
        }
        val text = OcrLayout.buildText(pages)
        assertFalse("DUNGEON" in text)
        assertEquals(4, text.split("\n\n").size)
    }

    @Test
    fun twoColumnsAreReadLeftThenRight() {
        val lines = mutableListOf<OcrLine>()
        for (i in 0 until 8) {
            val y = 100 + i * pitch
            lines += OcrLine(300.0, y, 520.0, y + h, "rechts $i mit genug Text für eine Zeile")
            lines += OcrLine(72.0, y, 290.0, y + h, "links $i mit genug Text für eine Zeile")
        }
        lines += OcrLine(72.0, 60.0, 520.0, 80.0, "Ein Titel über beide Spalten hinweg, recht lang")
        val texts = OcrLayout.orderLines(lines).map { it.text }
        assertTrue(texts[0].startsWith("Ein Titel"))
        assertEquals((0 until 8).map { "links $it" }, texts.subList(1, 9).map { it.take(7) })
        assertEquals((0 until 8).map { "rechts $it" }, texts.subList(9, 17).map { it.take(8) })
    }

    @Test
    fun singleColumnWithShortDialogueLinesIsNotSplit() {
        val lines = body(listOf(15.0 to "»Hallo«, sagte er.", 15.0 to "»Hallo«, sagte sie und lachte.", 15.0 to "»Na?«",
            15.0 to "Dann gingen beide weiter, ohne noch ein Wort zu sagen, bis zum Tor.", 0.0 to "Ende."))
        assertEquals(1, OcrLayout.orderLines(lines).map { it.group }.toSet().size)
    }

    @Test
    fun footnotesFollowTheRunningParagraph() {
        val lines = body(listOf(15.0 to "Der Text läuft hier¹ und endet nicht auf dieser Seite, sondern geht",
            0.0 to "weiter auf der nächsten Seite, so wie es bei Büchern oft vorkommt, und"))
        lines += OcrLine(72.0, 700.0, 400.0, 708.0, "¹ Eine Fußnote in kleiner Schrift.")
        val second = body(listOf(0.0 to "hier ist der Absatz zu Ende.", 15.0 to "Neuer Absatz nach der Fußnote, lang genug für eine Zeile."))
        val text = OcrLayout.buildText(listOf(page(lines), page(second)))
        val paragraphs = text.split("\n\n")
        assertEquals(text, 3, paragraphs.size)
        assertTrue(paragraphs[0].endsWith("hier ist der Absatz zu Ende."))
        assertEquals("¹ Eine Fußnote in kleiner Schrift.", paragraphs[1])
    }

    @Test
    fun noiseFromGutterAndBordersIsRemoved() {
        val lines = body(listOf(0.0 to "Ein ganz normaler Satz, der lang genug ist, um als Text zu zählen.",
            0.0 to "Noch ein langer Satz, damit der Textbereich klar erkennbar ist."))
        lines += listOf(OcrLine(20.0, 100.0, 25.0, 112.0, "|"), OcrLine(20.0, 120.0, 30.0, 132.0, "4 A"), OcrLine(15.0, 140.0, 30.0, 152.0, "ue"),
            OcrLine(300.0, 300.0, 330.0, 312.0, "| az"), OcrLine(300.0, 320.0, 310.0, 332.0, "::"))
        assertEquals(2, OcrLayout.removeNoise(lines).size)
    }

    @Test
    fun borderBarsNextToWordsAreDropped() {
        assertEquals("MINDSET", OcrLayout.cleanText("|   MINDSET"))
        assertEquals("MILLIONÄR", OcrLayout.cleanText("MILLIONÄR | ||"))
        assertEquals("Was bedeutet", OcrLayout.cleanText("Was bedeutet | ¦"))
        assertEquals("", OcrLayout.cleanText(" | "))
        assertEquals("a|b", OcrLayout.cleanText("a|b"))
    }

    @Test
    fun largeLineBecomesHeadingButCurvedPhotoLineDoesNot() {
        val lines = mutableListOf(OcrLine(72.0, 60.0, 200.0, 90.0, "Kapitel Eins"))
        lines += body(listOf(15.0 to "Der Fließtext beginnt hier und ist lang genug, um als solcher zu gelten.",
            0.0 to "Er geht noch eine Zeile weiter und endet dann.",
            15.0 to "Noch ein Absatz, damit die übliche Zeilenhöhe klar ist, lang genug.", 0.0 to "Ende."), top = 110.0)
        lines += OcrLine(72.0, 200.0, 500.0, 240.0, "us seiner Stirn ragten zwei kurze Hörner er war")
        val text = OcrLayout.buildText(listOf(page(lines)))
        assertTrue(text, text.startsWith("# Kapitel Eins\n\n"))
        assertFalse("# us seiner" in text)
    }

    @Test
    fun tableRowsKeepCellsApart() {
        val lines = body(listOf(15.0 to "Vor der Tabelle steht ein normaler Absatz, der lang genug ist, gut."))
        listOf("Stufe" to "Bonus", "1" to "5 %", "2" to "10 %").forEachIndexed { i, (a, b) ->
            val y = 140 + i * pitch
            lines += OcrLine(72.0, y, 110.0, y + h, a)
            lines += OcrLine(300.0, y, 340.0, y + h, b)
        }
        assertTrue("Stufe | Bonus" in OcrLayout.buildText(listOf(page(lines))).split("\n\n"))
    }

    @Test
    fun followOrderMergesPiecesDropsFragmentsAndPlacesFigures() {
        val lines = listOf(
            OcrLine(92.0, 346.0, 240.0, 364.0, "Neben ihr stieß Mongo"), OcrLine(254.0, 346.0, 470.0, 364.0, "ein Krächzen aus."),
            OcrLine(61.0, 304.0, 268.0, 346.0, "Mordecai - Inkubus."), OcrLine(368.0, 304.0, 400.0, 337.0, "I A ?"),
            OcrLine(92.0, 400.0, 470.0, 416.0, "Nach dem Bild geht der Text weiter, ganz normal."),
            OcrLine(150.0, 368.0, 300.0, 395.0, image = 7),
        )
        val texts = OcrLayout.followOrder(lines).map { if (it.image == null) it.text else "[${it.image}]" }
        assertEquals(listOf("Neben ihr stieß Mongo ein Krächzen aus.", "Mordecai - Inkubus.", "[7]",
            "Nach dem Bild geht der Text weiter, ganz normal."), texts)
    }

    @Test
    fun goodLine() {
        assertTrue(OcrLayout.isGoodLine("Willkommen auf Ebene 3"))
        for (junk in listOf("wur v", "Ad v", "| az", "4 A", "©. ;", "?x ur. vo", "al g DA")) assertFalse(junk, OcrLayout.isGoodLine(junk))
    }

    @Test
    fun imagesAppearAsTokens() {
        val lines = body(listOf(15.0 to "Ein Absatz vor dem Bild, lang genug, um Fließtext zu sein, ja.", 0.0 to "Ende."))
        lines += OcrLine(100.0, 200.0, 300.0, 400.0, image = 3)
        assertEquals(listOf(3), imageIds(OcrLayout.buildText(listOf(page(lines)))))
    }

    @Test
    fun cutColumnOfTheNeighbourPageIsDropped() {
        val lines = body(listOf(15.0 to "Der Haupttext der fotografierten Seite steht hier und ist lang genug.",
            0.0 to "Er geht über mehrere Zeilen weiter, so wie man es erwartet, gut.", 0.0 to "Und endet hier."), xRight = 400.0)
        lines += (0 until 3).map { OcrLine(450.0, 100 + it * pitch, 595.0, 112 + it * pitch, "Warum Selbstständige schei $it", cut = true) }
        val kept = OcrLayout.removeCutColumns(lines)
        assertEquals(3, kept.size)
        assertFalse(kept.any { "Warum" in it.text })
    }

    @Test
    fun mainColumnStaysEvenWhenItTouchesTheEdge() {
        val lines = (0 until 4).map { OcrLine(0.0, 100 + it * pitch, 500.0, 112 + it * pitch, "Knapp fotografierte Hauptspalte, Zeile $it mit Text", cut = true) }
        assertEquals(4, OcrLayout.removeCutColumns(lines).size)
    }

    /** Synthetische Seite: 25 Zeilen aus buchstabengroßen Flecken, um [angle] Grad gedreht (Bildkoordinaten, y nach unten). */
    private fun textBlobs(angle: Double): ByteArray {
        val w = 700
        val h = 900
        val img = ByteArray(w * h) { 255.toByte() }
        val r = Math.toRadians(angle)
        for (line in 0 until 25) for (letter in 0 until 40) {
            if ((line * 7 + letter * 3) % 11 == 0) continue // Wortlücken
            val x = letter * 11.0 - 220
            val y = line * 24.0 - 300
            val cx = w / 2 + x * Math.cos(r) - y * Math.sin(r)
            val cy = h / 2 + x * Math.sin(r) + y * Math.cos(r)
            for (dy in -4..4) for (dx in -3..3) {
                val px = (cx + dx).toInt()
                val py = (cy + dy).toInt()
                if (px in 0 until w && py in 0 until h) img[py * w + px] = 0
            }
        }
        return img
    }

    @Test
    fun skewOfTextLinesIsMeasured() {
        for (angle in listOf(0.0, 5.0, -8.0, 30.0, 88.0)) {
            val measured = OcrImage.estimateSkew(textBlobs(angle), 700, 900, 100.0)!!
            val diff = Math.abs(((measured - angle) + 90 + 360) % 180 - 90)
            assertTrue("Winkel $angle: gemessen $measured", diff < 1.0)
        }
        assertEquals(null, OcrImage.estimateSkew(ByteArray(10000) { 255.toByte() }, 100, 100, 100.0))
    }

    @Test
    fun stripImages() {
        assertEquals("A\n\nB", OcrLayout.stripImages("A\n\n[[Bild 1]]\n\nB\n\n[[Bild 2]]"))
    }

    // --- Abbildungen, Hintergrund, Lage --------------------------------------------------------

    private val w = 200
    private val hh = 280
    private fun canvas() = ByteArray(w * hh) { 255.toByte() }
    private fun ByteArray.fill(x0: Int, y0: Int, x1: Int, y1: Int, value: Int = 0, step: Int = 1) {
        for (y in y0 until y1) for (x in x0 until x1 step step) this[y * w + x] = value.toByte()
    }

    @Test
    fun drawingIsFoundTextAndBorderAreNot() {
        val img = canvas()
        img.fill(60, 50, 110, 100, step = 2)
        img.fill(20, 150, 180, 156)
        img.fill(0, 200, 40, 280)
        img.fill(120, 200, 170, 201)
        val regions = OcrImage.findFigures(img, w, hh, listOf(OcrImage.Box(20, 150, 180, 156)), 36.0)
        assertEquals(1, regions.size)
        val r = regions[0]
        assertTrue(r.toString(), r.x0 <= 60 && r.y0 <= 50 && r.x1 >= 110 && r.y1 >= 100)
    }

    @Test
    fun frameWithoutContentIsNoFigure() {
        val img = canvas()
        img.fill(40, 40, 160, 41); img.fill(40, 120, 160, 121); img.fill(40, 40, 41, 121); img.fill(159, 40, 160, 121)
        assertTrue(OcrImage.findFigures(img, w, hh, emptyList(), 36.0).isEmpty())
    }

    @Test
    fun nearbyPartsAreMerged() {
        val img = canvas()
        img.fill(40, 40, 70, 80); img.fill(74, 40, 104, 80)
        assertEquals(1, OcrImage.findFigures(img, w, hh, emptyList(), 36.0).size)
    }

    @Test
    fun darkScannerAreaTurnsWhiteAndTextStays() {
        val width = 300
        val height = 200
        val data = ByteArray(width * height) { 215.toByte() }
        for (y in 0 until height) for (x in 0 until 60) data[y * width + x] = (20 + (x * 7 + y * 13) % 30).toByte()
        for (y in 100 until 104) for (x in 120 until 260) data[y * width + x] = 40
        val out = OcrImage.normalizeBackground(data, width, height, 300)
        assertEquals(255, out[50 * width + 30].toInt() and 0xFF)
        assertEquals(255, out[50 * width + 200].toInt() and 0xFF)
        assertTrue((out[101 * width + 200].toInt() and 0xFF) < 100)
    }

    @Test
    fun orientationScoreSeparatesUprightFromGarbage() {
        val words = LanguageDetector.functionWords("de")
        val upright = OcrImage.orientationScore(listOf("Wer eine Katze am Schwanz hochhebt, lernt etwas,", "das man auf keine andere Weise lernen kann."), words)
        val garbage = OcrImage.orientationScore(listOf("NIVML Sav", "UUDY Uau1a] astayy 240puv 9194 fnv ur"), words)
        assertTrue(upright > OcrImage.MIN_ORIENTATION)
        assertTrue(garbage < OcrImage.MIN_ORIENTATION)
    }

    @Test
    fun languageOrderPutsTheChosenSourceFirst() {
        assertEquals(listOf("en", "de"), OcrLanguages.ordered(listOf("de", "en", "fr"), setOf("de", "en"), "en"))
        assertEquals(listOf("de"), OcrLanguages.ordered(listOf("ko"), setOf("de"), "en"))
        assertEquals("chi_sim.traineddata", OcrLanguages.byCode("zh")!!.fileName)
    }
}

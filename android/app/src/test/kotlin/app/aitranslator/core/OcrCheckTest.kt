package app.aitranslator.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Entspricht tests/test_ocr_check.py des Desktop-Programms. */
class OcrCheckTest {
    private val words = setOf("der", "die", "das", "und", "haus", "garten", "arbeit", "zimmer", "agentur", "dienstleistungen", "wahl",
        "seite", "hab", "verlag", "kapitel", "mythos", "millionär", "one", "night", "stand", "a")
    private val checker = WordChecker(words, mutableSetOf("mordecai"), compounds = true)
    private fun unknown(text: String) = checker.problems(text).map { it.word }

    @Test
    fun knownWordsCompoundsAndHyphens() {
        assertEquals(emptyList<String>(), unknown("Das Haus und der Garten. Agenturdienstleistungen, Arbeitszimmer, One-Night-Stand."))
    }

    @Test
    fun ocrErrorsAreMarked() {
        assertEquals(listOf("Ecsamten", "Tootzdem"), unknown("Das Haus Ecsamten und Tootzdem."))
    }

    @Test
    fun digitsInsideWordsAndStrayLettersAreMarkedNumbersAreNot() {
        assertEquals(listOf("1SSt", "7rainingslevel", "Sa", "nn"), unknown("Der 1SSt 7rainingslevel, 2022 Sa nn"))
        assertEquals(emptyList<String>(), unknown("Seite 7, Kapitel 12, D-53489, 3er"))
    }

    @Test
    fun glossaryNamesUserWordsAndApostrophes() {
        assertEquals(emptyList<String>(), unknown("Mordecai hab’s"))
    }

    @Test
    fun addressesAreSkipped() {
        assertEquals(emptyList<String>(), unknown("https://www.business.de/millionaer-bonus und mail@verlag.de"))
    }

    @Test
    fun qualityCountsKnownAndCheckedWords() {
        val (known, total) = checker.quality("Das Haus Ecsamten 2022")
        assertEquals(2 to 3, known to total)
        assertTrue("67 %" in WordChecker.qualityText(known, total))
        assertTrue("nicht schätzbar" in WordChecker.qualityText(0, 0))
    }

    @Test
    fun withoutWordListNothingIsMarked() {
        val empty = WordChecker(emptyList())
        assertFalse(empty.available)
        assertEquals(emptyList<OcrProblem>(), empty.problems("Ecsamten"))
        assertEquals(0 to 0, empty.quality("Ecsamten"))
    }

    @Test
    fun compoundsOnlyForGerman() {
        assertFalse(WordChecker(words, compounds = false).isKnown("Arbeitszimmer"))
    }

    @Test
    fun filterKeepsFrequentWordsLowercase() {
        assertEquals(listOf("ich", "haus"), OcrWordLists.filter(sequenceOf("ich 5000", "Haus 3", "Hauss 2", "kaputt")))
    }

    @Test
    fun wordIsFoundOnTheRightPageAndLine() {
        val pages = listOf(
            PageView(ByteArray(0), 100.0, 100.0, listOf(PageLine(0.0, 0.0, 90.0, 10.0, "Der Mann ging nach Hause"), PageLine(0.0, 12.0, 90.0, 22.0, "und trank Tee."))),
            PageView(ByteArray(0), 100.0, 100.0, listOf(PageLine(0.0, 0.0, 90.0, 10.0, "Das Haus stand leer"), PageLine(0.0, 12.0, 90.0, 22.0, "Der Mann kam zurück"))),
        )
        assertEquals(1 to 1, WordChecker.locate(pages, "Mann", "Der Mann kam zurück und", 0))
        assertEquals(0 to 0, WordChecker.locate(pages, "Mann", "Der Mann ging nach Hause", 1))
        assertNull(WordChecker.locate(pages, "Elefant", "ein Elefant", 0))
    }
}

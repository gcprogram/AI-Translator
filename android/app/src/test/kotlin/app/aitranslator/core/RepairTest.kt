package app.aitranslator.core

import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private fun repairConfig() = Config(model = "google.translategemma-4b-it", langSource = "en", langTarget = "de").sanitized()

/** Absätze „P1.“ … „Pn.“ als ein Abschnitt. */
private fun sectionOf(count: Int) = (1..count).joinToString("\n\n") { "P$it." }

/** Ersatzmodell: übersetzt „P3.“ zu „Ü3.“; [mangle] darf die Absatzliste einer Anfrage verderben (Absätze verschlucken usw.). */
private fun translator(mangle: (List<String>) -> List<String> = { it }) = FakeBackend { prompt, _ ->
    val request = prompt.substringAfterLast("<start_of_turn>user")
    val paragraphs = Regex("P(\\d+)\\.").findAll(request).map { "Ü${it.groupValues[1]}." }.toList()
    Completion(mangle(paragraphs).joinToString("\n\n"), "stop")
}

private fun requestParagraphs(prompt: String) =
    Regex("P(\\d+)\\.").findAll(prompt.substringAfterLast("<start_of_turn>user")).count()

class RepairTest {
    @Test
    fun germanClosingQuoteIsNotMissingPunctuation() = runTest {
        val backend = FakeBackend { _, _ -> Completion("„Hallo“, sagte sie. „Wie geht es dir?“", "stop") }
        val chunk = Chunk(1, "“Hello,” she said. “How are you?”")
        val result = TranslationPipeline(backend, repairConfig()).translateChunk(chunk, emptyMap())
        assertEquals(emptyList<String>(), result.warnings)
        assertEquals(1, backend.calls.size) // keine überflüssige zweite Übersetzung
    }

    @Test
    fun lostParagraphIsRepairedByTranslatingInGroups() = runTest {
        // Das Modell verschluckt bei langen Eingaben den letzten Absatz; in Gruppen von höchstens 5 passiert das nicht
        val backend = translator { if (it.size >= 6) it.dropLast(1) else it }
        val result = TranslationPipeline(backend, repairConfig()).translateChunk(Chunk(1, sectionOf(8)), emptyMap())
        assertEquals((1..8).joinToString("\n\n") { "Ü$it." }, result.translation)
        assertEquals(1, result.warnings.size)
        assertTrue(result.warnings[0].startsWith(REPAIRED_PREFIX))
        assertTrue(result.warnings.none(::isOpenNote))
        assertTrue(backend.calls.drop(1).all { requestParagraphs(it.prompt) <= 5 })
    }

    @Test
    fun failingGroupFallsBackToParagraphByParagraph() = runTest {
        // Gruppen mit mehreren Absätzen kommen immer zu kurz zurück, einzelne Absätze nie
        val backend = translator { if (it.size > 1) it.take(1) else it }
        val result = TranslationPipeline(backend, repairConfig()).translateChunk(Chunk(1, sectionOf(7)), emptyMap())
        assertEquals((1..7).joinToString("\n\n") { "Ü$it." }, result.translation)
        assertTrue(result.warnings.none(::isOpenNote))
    }

    @Test
    fun unfixableMismatchStaysAsOpenNoteWithReference() = runTest {
        val backend = translator { list -> list.flatMap { if (it == "Ü3.") listOf("Ü3.", "Zusatz.") else listOf(it) } }
        val result = TranslationPipeline(backend, repairConfig()).translateChunk(Chunk(1, sectionOf(4)), emptyMap())
        val open = result.warnings.filter(::isOpenNote)
        assertEquals(1, open.size)
        assertTrue(open[0].startsWith("Absatzzahl weicht ab (Original 4, Übersetzung 5)"))
        assertTrue("„P1.“ … „P4.“" in open[0])
    }

    @Test
    fun repairChunkTranslatesInSmallGroupsWithRollingContext() = runTest {
        val backend = translator()
        val result = TranslationPipeline(backend, repairConfig()).repairChunk(Chunk(7, sectionOf(12)), emptyMap(), context = "Vorher." to "Davor.")
        assertEquals((1..12).joinToString("\n\n") { "Ü$it." }, result.translation)
        assertEquals(3, backend.calls.size) // 5 + 5 + 2 Absätze
        assertTrue("Vorher." in backend.calls[0].prompt) // Kontext des Vorgängerabschnitts
        assertTrue("Ü5." in backend.calls[1].prompt) // Ergebnis der ersten Gruppe als Kontext der zweiten
        assertEquals(listOf(REPAIRED_PREFIX + "Abschnitt in kleinen Gruppen neu übersetzt"), result.warnings)
    }

    @Test
    fun repairChunkKeepsImagesAndHeadings() = runTest {
        val backend = FakeBackend { _, _ -> Completion("Kapitel\n\nText.", "stop") }
        val result = TranslationPipeline(backend, repairConfig()).repairChunk(Chunk(1, "# Chapter\n\n[[Bild 3]]\n\nText."), emptyMap())
        assertEquals("# Kapitel\n\n[[Bild 3]]\n\nText.", result.translation)
    }

    @Test
    fun problemsFindCountLengthAndEnding() {
        assertEquals(emptyList<String>(), translationProblems("Eins.\n\nZwei.", "Uno.\n\nDos."))
        assertTrue(translationProblems("Eins.\n\nZwei.", "Uno.").single().startsWith("Absatzzahl weicht ab (Original 2, Übersetzung 1)"))
        val long = "Das ist ein ziemlich langer Absatz, der mindestens achtzig Zeichen hat, damit die Längenprüfung greift."
        assertTrue(translationProblems(long, "Kurz.").single().startsWith("Absatz 1 hat eine auffällige Länge"))
        assertTrue(translationProblems("Es endet.", "Es endet nicht").single().startsWith("Übersetzung endet ohne Satzzeichen"))
        assertEquals(listOf("Leere Antwort"), translationProblems("Text.", "  "))
        assertEquals(emptyList<String>(), translationProblems("Er sagte *hallo.*", "Er sagte *hallo.*")) // Markdown am Ende zählt nicht
    }

    @Test
    fun bildplatzhalterZaehlenNichtAlsAbsatz() {
        assertNull(structureProblem("Eins.\n\n[[Bild 1]]\n\nZwei.", "Uno.\n\nDos."))
    }

    @Test
    fun legacyNoteIsDroppedWhenEndingIsFine() {
        val notes = listOf("Übersetzung endet ohne Satzzeichen - evtl. unvollständig", "Glossar nicht eingehalten: a → b")
        assertEquals(listOf("Glossar nicht eingehalten: a → b"), dropLegacyNotes(notes, "He said, “hi.”", "Er sagte: „Hallo.“"))
        assertEquals(notes, dropLegacyNotes(notes, "He said.", "Er sagte"))
    }

    @Test
    fun passageReferenceNamesStartAndEnd() {
        val text = "Erster Absatz.\n\n" + "x".repeat(100) + "\n\nLetzter Absatz."
        assertEquals("„Erster Absatz.“ … „Letzter Absatz.“", passageReference(text))
        assertTrue(passageReference("a".repeat(100)).contains("…"))
        assertFalse(isOpenNote(REPAIRED_PREFIX + "x"))
    }
}

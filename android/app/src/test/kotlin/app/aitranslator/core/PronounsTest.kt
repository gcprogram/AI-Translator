package app.aitranslator.core

import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

private fun fix(source: String, translation: String, src: String = "en", tgt: String = "de") = fixPronouns(source, translation, src, tgt)

private fun pronounConfig(check: Boolean = true) =
    Config(model = "google.translategemma-4b-it", langSource = "en", langTarget = "de", checkPronouns = check).sanitized()

/** Entspricht tests/test_pronouns.py des Desktop-Programms. */
class PronounsTest {
    @Test
    fun onlyFemaleNeedsWholeWords() {
        assertTrue(onlyFemale("She left."))
        assertFalse(onlyFemale("He gave HER the book.")) // he und her: gemischt
        assertFalse(onlyFemale("The shell, the sheep and the shed.")) // she nur als Wortanfang
        assertFalse(onlyFemale("Here is a hero and a herd.")) // her nur als Wortanfang
        assertFalse(onlyFemale("He said hello."))
        assertTrue(onlyFemale("Anna took her coat and herself out."))
    }

    @Test
    fun appliesOnlyToEnglishToGerman() {
        assertTrue(pronounsApply("en", "de"))
        assertTrue(pronounsApply("en-US", "de-AT"))
        assertFalse(pronounsApply("en", "fr"))
        assertFalse(pronounsApply("de", "en"))
    }

    @Test
    fun hintOnlyForFemaleOnlyTextInTheRightDirection() {
        assertEquals(PRONOUN_HINT, pronounHint("She left.", "en", "de"))
        assertEquals("", pronounHint("She and he left.", "en", "de"))
        assertEquals("", pronounHint("The shell.", "en", "de"))
        assertEquals("", pronounHint("She left.", "en", "fr"))
    }

    @Test
    fun hintStandsInTheInstructionTextAndOnlyWhenEnabled() {
        val on = gemmaPrompt("She left.", "en", "de", pronouns = true)
        val off = gemmaPrompt("She left.", "en", "de")
        assertTrue(PRONOUN_HINT in on)
        assertFalse(PRONOUN_HINT in off)
        assertTrue(on.indexOf(PRONOUN_HINT) < on.indexOf("Please translate the following"))
        assertTrue(on.endsWith("<start_of_turn>model\n"))
    }

    @Test
    fun eachTurnGetsItsOwnHint() {
        val prompt = gemmaPrompt("He left.", "en", "de", context = "She left." to "Sie ging.", pronouns = true)
        assertEquals(1, prompt.split(PRONOUN_HINT).size - 1) // nur der Gesprächszug mit „She“
        assertTrue(prompt.indexOf(PRONOUN_HINT) < prompt.indexOf("Sie ging."))
    }

    @Test
    fun erBecomesSieWithVerbsUnchanged() {
        assertEquals("Sie ging.", fix("She left.", "Er ging.").first)
        assertEquals("Sie nahm ihren Hut.", fix("She took her hat.", "Er nahm seinen Hut.").first)
    }

    @Test
    fun allFormsAndCase() {
        val source = "She said it to her. Her friends, her brother and her cat."
        val translation = "Er sagte es ihm. Seine Freunde, sein Bruder und seine Katze. Er gab ihn seiner Mutter, seinem Vater, seines Vaters. ER ging."
        val (fixed, count) = fix(source, translation)
        assertEquals("Sie sagte es ihr. Ihre Freunde, ihr Bruder und ihre Katze. Sie gab sie ihrer Mutter, ihrem Vater, ihres Vaters. SIE ging.", fixed)
        assertEquals(11, count)
    }

    @Test
    fun seinAsAVerbIsNeverTouched() {
        assertEquals("Sie wollte glücklich sein.", fix("She wanted to be happy.", "Er wollte glücklich sein.").first)
        assertEquals("Sie wollte ihr Haus verkaufen.", fix("She wanted to sell her house.", "Er wollte sein Haus verkaufen.").first)
        // Possessiv vor kleingeschriebenem Wort bleibt bewusst unverändert (nicht vom Verb zu unterscheiden)
        assertEquals("Sie verkaufte sein neues Auto.", fix("She sold her new car.", "Er verkaufte sein neues Auto.").first)
    }

    @Test
    fun unchangedWhenTheTranslationAlreadyHasAFemininePronoun() {
        val translation = "Sie sah den Hund an. Er bellte." // „Er“ ist hier der Hund
        assertEquals(translation to 0, fix("She watched the dog. It barked.", translation))
    }

    @Test
    fun unchangedWhenTheOriginalHasMalePronouns() {
        assertEquals("Er sah ihn an." to 0, fix("She looked at him.", "Er sah ihn an."))
    }

    @Test
    fun paragraphByParagraphWhenTheCountsMatch() {
        val source = "She left.\n\nHe stayed.\n\nShe came back."
        val translation = "Er ging.\n\nEr blieb.\n\nEr kam zurück."
        assertEquals("Sie ging.\n\nEr blieb.\n\nSie kam zurück.", fix(source, translation).first)
    }

    @Test
    fun wholeTextWhenTheParagraphCountsDiffer() {
        assertEquals("Sie ging. Sie weinte. Sie schlief.", fix("She left. She cried.\n\nShe slept.", "Er ging. Er weinte. Er schlief.").first)
    }

    @Test
    fun otherDirectionsAreUntouched() {
        assertEquals("Il est parti." to 0, fix("She left.", "Il est parti.", "en", "fr"))
        assertEquals("He left." to 0, fix("Sie ging.", "He left.", "de", "en"))
    }

    @Test
    fun pipelineFixesAndReports() = runTest {
        val backend = FakeBackend { _, _ -> Completion("Er ging nach Hause.", "stop") }
        val result = TranslationPipeline(backend, pronounConfig()).translateChunk(Chunk(1, "She went home."), emptyMap())
        assertEquals("Sie ging nach Hause.", result.translation)
        assertEquals(1, result.warnings.size)
        assertTrue("1 Pronomen" in result.warnings[0])
        assertTrue(PRONOUN_HINT in backend.calls[0].prompt)
    }

    @Test
    fun switchedOffThereIsNoHintAndNoChange() = runTest {
        val backend = FakeBackend { _, _ -> Completion("Er ging nach Hause.", "stop") }
        val result = TranslationPipeline(backend, pronounConfig(check = false)).translateChunk(Chunk(1, "She went home."), emptyMap())
        assertEquals("Er ging nach Hause.", result.translation)
        assertEquals(emptyList<String>(), result.warnings)
        assertFalse(PRONOUN_HINT in backend.calls[0].prompt)
    }

    @Test
    fun correctTranslationStaysAsItIs() = runTest {
        val backend = FakeBackend { _, _ -> Completion("Sie ging nach Hause.", "stop") }
        val result = TranslationPipeline(backend, pronounConfig()).translateChunk(Chunk(1, "She went home."), emptyMap())
        assertEquals("Sie ging nach Hause.", result.translation)
        assertEquals(emptyList<String>(), result.warnings)
    }
}

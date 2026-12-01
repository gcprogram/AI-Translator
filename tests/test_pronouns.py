"""Pronomen-Prüfung Englisch → Deutsch (spiegelt PronounsTest der Android-Apps)."""
import unittest

from translator.chunking import Chunk
from translator.config import Config
from translator.llm_client import Completion
from translator.pipeline import REPAIRED_PREFIX, TranslationPipeline, is_open_note
from translator.prompts import gemma_prompt
from translator.pronouns import HINT, applies, fix_pronouns, only_female, pronoun_hint


def fix(source, translation, src="en", tgt="de"):
    return fix_pronouns(source, translation, src, tgt)


class DetectionTest(unittest.TestCase):
    def test_only_female_needs_whole_words(self):
        self.assertTrue(only_female("She left."))
        self.assertTrue(only_female("He gave HER the book.") is False)  # he und her: gemischt
        self.assertFalse(only_female("The shell, the sheep and the shed."))  # she nur als Wortanfang
        self.assertFalse(only_female("Here is a hero and a herd."))  # her nur als Wortanfang
        self.assertFalse(only_female("He said hello."))
        self.assertTrue(only_female("Anna took her coat and herself out."))

    def test_applies_only_to_english_to_german(self):
        self.assertTrue(applies("en", "de"))
        self.assertTrue(applies("en-US", "de-AT"))
        self.assertFalse(applies("en", "fr"))
        self.assertFalse(applies("de", "en"))

    def test_hint_only_for_female_only_text_in_the_right_direction(self):
        self.assertEqual(pronoun_hint("She left.", "en", "de"), HINT)
        self.assertEqual(pronoun_hint("She and he left.", "en", "de"), "")
        self.assertEqual(pronoun_hint("The shell.", "en", "de"), "")
        self.assertEqual(pronoun_hint("She left.", "en", "fr"), "")


class PromptTest(unittest.TestCase):
    def test_hint_stands_in_the_instruction_text_and_only_when_enabled(self):
        on = gemma_prompt("She left.", "en", "de", pronouns=True)
        off = gemma_prompt("She left.", "en", "de")
        self.assertIn(HINT, on)
        self.assertNotIn(HINT, off)
        self.assertLess(on.index(HINT), on.index("Please translate the following"))
        self.assertTrue(on.endswith("<start_of_turn>model\n"))

    def test_each_turn_gets_its_own_hint(self):
        prompt = gemma_prompt("He left.", "en", "de", context=("She left.", "Sie ging."), pronouns=True)
        self.assertEqual(prompt.count(HINT), 1)  # nur der Gesprächszug mit „She“
        self.assertLess(prompt.index(HINT), prompt.index("Sie ging."))


class FixTest(unittest.TestCase):
    def test_er_becomes_sie_with_verbs_unchanged(self):
        self.assertEqual(fix("She left.", "Er ging.")[0], "Sie ging.")
        self.assertEqual(fix("She took her hat.", "Er nahm seinen Hut.")[0], "Sie nahm ihren Hut.")

    def test_all_forms_and_case(self):
        source = "She said it to her. Her friends, her brother and her cat."
        translation = "Er sagte es ihm. Seine Freunde, sein Bruder und seine Katze. Er gab ihn seiner Mutter, seinem Vater, seines Vaters. ER ging."
        fixed, count = fix(source, translation)
        self.assertEqual(fixed, "Sie sagte es ihr. Ihre Freunde, ihr Bruder und ihre Katze. Sie gab sie ihrer Mutter, ihrem Vater, ihres Vaters. SIE ging.")
        self.assertEqual(count, 11)

    def test_sein_as_a_verb_is_never_touched(self):
        self.assertEqual(fix("She wanted to be happy.", "Er wollte glücklich sein.")[0], "Sie wollte glücklich sein.")
        self.assertEqual(fix("She wanted to sell her house.", "Er wollte sein Haus verkaufen.")[0], "Sie wollte ihr Haus verkaufen.")
        # Possessiv vor kleingeschriebenem Wort bleibt bewusst unverändert (nicht vom Verb zu unterscheiden)
        self.assertEqual(fix("She sold her new car.", "Er verkaufte sein neues Auto.")[0], "Sie verkaufte sein neues Auto.")

    def test_unchanged_when_the_translation_already_has_a_feminine_pronoun(self):
        # „Er“ ist hier der Hund: kein Eingriff, sobald irgendwo „Sie“ steht
        source = "She watched the dog. It barked."
        translation = "Sie sah den Hund an. Er bellte."
        self.assertEqual(fix(source, translation), (translation, 0))

    def test_unchanged_when_the_original_has_male_pronouns(self):
        self.assertEqual(fix("She looked at him.", "Er sah ihn an."), ("Er sah ihn an.", 0))

    def test_paragraph_by_paragraph_when_the_counts_match(self):
        source = "She left.\n\nHe stayed.\n\nShe came back."
        translation = "Er ging.\n\nEr blieb.\n\nEr kam zurück."
        self.assertEqual(fix(source, translation)[0], "Sie ging.\n\nEr blieb.\n\nSie kam zurück.")

    def test_whole_text_when_the_paragraph_counts_differ(self):
        self.assertEqual(fix("She left. She cried.\n\nShe slept.", "Er ging. Er weinte. Er schlief.")[0], "Sie ging. Sie weinte. Sie schlief.")

    def test_other_directions_are_untouched(self):
        self.assertEqual(fix("She left.", "Il est parti.", "en", "fr"), ("Il est parti.", 0))
        self.assertEqual(fix("Sie ging.", "He left.", "de", "en"), ("He left.", 0))


class PipelineTest(unittest.TestCase):
    @staticmethod
    def pipeline(reply, **config):
        class Client:
            prompts = []

            def complete(self, model, prompt, **kw):
                self.prompts.append(prompt)
                return Completion(reply, "stop")

        client = Client()
        client.prompts = []
        cfg = Config(model="google.translategemma-4b-it", lang_source="en", lang_target="de", **config).sanitize()
        return TranslationPipeline(client, cfg), client

    def test_pipeline_fixes_and_reports_it_as_done(self):
        pipeline, client = self.pipeline("Er ging nach Hause.")
        result = pipeline.translate_chunk(Chunk(1, "She went home."), {})
        self.assertEqual(result.translation, "Sie ging nach Hause.")
        self.assertEqual(len(result.warnings), 1)
        self.assertTrue(result.warnings[0].startswith(REPAIRED_PREFIX) and "1 Pronomen" in result.warnings[0])
        self.assertFalse(any(is_open_note(w) for w in result.warnings))
        self.assertIn(HINT, client.prompts[0])

    def test_switched_off_there_is_no_hint_and_no_change(self):
        pipeline, client = self.pipeline("Er ging nach Hause.", check_pronouns=False)
        result = pipeline.translate_chunk(Chunk(1, "She went home."), {})
        self.assertEqual((result.translation, result.warnings), ("Er ging nach Hause.", []))
        self.assertNotIn(HINT, client.prompts[0])

    def test_correct_translation_stays_as_it_is(self):
        pipeline, _ = self.pipeline("Sie ging nach Hause.")
        result = pipeline.translate_chunk(Chunk(1, "She went home."), {})
        self.assertEqual((result.translation, result.warnings), ("Sie ging nach Hause.", []))

    def test_config_default_and_old_files(self):
        self.assertTrue(Config().check_pronouns)
        self.assertTrue(Config.load("gibt-es-nicht.json").check_pronouns)


if __name__ == "__main__":
    unittest.main()

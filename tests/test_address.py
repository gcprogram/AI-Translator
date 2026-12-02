"""Anrede „du“/„Sie“ in deutschen Übersetzungen (spiegelt AddressTest der Android-Apps)."""
import json
import tempfile
import unittest
from pathlib import Path

from translator.address import ADDRESS_AUTO, ADDRESS_DU, ADDRESS_SIE, HINTS, address_hint, normalize_address
from translator.chunking import Chunk
from translator.config import Config
from translator.llm_client import Completion
from translator.pipeline import TranslationPipeline
from translator.prompts import chat_system_prompt, gemma_prompt

DU, SIE = HINTS[ADDRESS_DU], HINTS[ADDRESS_SIE]


class HintTest(unittest.TestCase):
    def test_hint_only_for_german_target_and_a_chosen_address(self):
        self.assertEqual(address_hint("Do you know?", "en", "de", ADDRESS_DU), DU)
        self.assertEqual(address_hint("Do you know?", "en", "de-AT", ADDRESS_SIE), SIE)
        self.assertEqual(address_hint("Do you know?", "en", "de", ADDRESS_AUTO), "")
        self.assertEqual(address_hint("Do you know?", "en", "fr", ADDRESS_DU), "")

    def test_english_text_needs_a_you(self):
        for text in ("Is this yours?", "Help yourself.", "YOUR turn.", "Behave yourselves!"):
            self.assertEqual(address_hint(text, "en", "de", ADDRESS_DU), DU, text)
        for text in ("The young man left.", "Bayou country.", "She left."):
            self.assertEqual(address_hint(text, "en", "de", ADDRESS_DU), "", text)

    def test_other_source_languages_and_system_prompt_always_get_it(self):
        self.assertEqual(address_hint("Tu viens ?", "fr", "de", ADDRESS_SIE), SIE)
        self.assertEqual(address_hint("Il pleut.", "fr", "de", ADDRESS_SIE), SIE)
        self.assertEqual(address_hint(None, "en", "de", ADDRESS_DU), DU)

    def test_normalize(self):
        self.assertEqual(normalize_address("Sie"), ADDRESS_SIE)
        self.assertEqual(normalize_address(" DU "), ADDRESS_DU)
        for value in ("", None, "ihr", 3):
            self.assertEqual(normalize_address(value), ADDRESS_AUTO)


class PromptTest(unittest.TestCase):
    def test_hint_stands_in_the_instruction_text_of_each_turn(self):
        prompt = gemma_prompt("Are you there?", "en", "de", context=("Where are you?", "Wo bist du?"), address=ADDRESS_DU)
        self.assertEqual(prompt.count(DU), 2)
        self.assertLess(prompt.rindex(DU), prompt.rindex("Please translate the following"))
        self.assertNotIn(DU, gemma_prompt("Are you there?", "en", "de"))

    def test_turn_without_you_gets_no_hint(self):
        prompt = gemma_prompt("Are you there?", "en", "de", context=("It rained.", "Es regnete."), address=ADDRESS_SIE)
        self.assertEqual(prompt.count(SIE), 1)
        self.assertGreater(prompt.index(SIE), prompt.index("Es regnete."))

    def test_chat_system_prompt(self):
        prompt = chat_system_prompt("Translate from {source} to {target}.", "en", "de", {"Potion": "Trank"}, ADDRESS_SIE)
        self.assertIn(SIE.strip(), prompt)
        self.assertLess(prompt.index(SIE.strip()), prompt.index("glossary"))
        self.assertNotIn("Sie", chat_system_prompt("Translate from {source} to {target}.", "en", "de", {}))


class PipelineConfigTest(unittest.TestCase):
    def test_pipeline_sends_the_hint(self):
        class Client:
            prompts = []

            def complete(self, model, prompt, **kw):
                self.prompts.append(prompt)
                return Completion("Kommst du?", "stop")

        client = Client()
        cfg = Config(model="google.translategemma-4b-it", lang_source="en", lang_target="de", address="du").sanitize()
        TranslationPipeline(client, cfg).translate_chunk(Chunk(1, "Are you coming?"), {})
        self.assertIn(DU, client.prompts[0])

    def test_config_default_unknown_values_and_round_trip(self):
        self.assertEqual(Config().address, ADDRESS_AUTO)
        self.assertEqual(Config(address="formal").sanitize().address, ADDRESS_AUTO)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"lang_target": "de"}), encoding="utf-8")
            self.assertEqual(Config.load(path).address, ADDRESS_AUTO)  # alte Datei ohne das Feld
            cfg = Config.load(path)
            cfg.address = ADDRESS_SIE
            cfg.save(path)
            self.assertEqual(Config.load(path).address, ADDRESS_SIE)


if __name__ == "__main__":
    unittest.main()

"""Prüfung und Reparatur von Abschnitten (spiegelt RepairTest der Android-App)."""
import re
import unittest

from translator.chunking import Chunk
from translator.config import Config
from translator.llm_client import Completion
from translator.pipeline import (REPAIRED_PREFIX, TranslationPipeline, drop_legacy_notes, is_open_note, passage_reference,
                                 structure_problem, translation_problems)


def gemma_config():
    return Config(model="google.translategemma-4b-it", lang_source="en", lang_target="de").sanitize()


def section_of(count):
    return "\n\n".join(f"P{i}." for i in range(1, count + 1))


class FakeClient:
    def __init__(self, handler):
        self.handler, self.prompts = handler, []

    def complete(self, model, prompt, **kw):
        self.prompts.append(prompt)
        return self.handler(prompt)


def translator(mangle=lambda paragraphs: paragraphs):
    """Übersetzt „P3.“ zu „Ü3.“; mangle darf die Absatzliste einer Anfrage verderben."""
    def handler(prompt):
        request = prompt.rsplit("<start_of_turn>user", 1)[-1]
        paragraphs = [f"Ü{n}." for n in re.findall(r"P(\d+)\.", request)]
        return Completion("\n\n".join(mangle(paragraphs)), "stop")
    return FakeClient(handler)


def request_paragraphs(prompt):
    return len(re.findall(r"P(\d+)\.", prompt.rsplit("<start_of_turn>user", 1)[-1]))


class RepairTest(unittest.TestCase):
    def test_german_closing_quote_is_not_missing_punctuation(self):
        client = FakeClient(lambda p: Completion("„Hallo“, sagte sie. „Wie geht es dir?“", "stop"))
        result = TranslationPipeline(client, gemma_config()).translate_chunk(Chunk(1, "“Hello,” she said. “How are you?”"), {})
        self.assertEqual(result.warnings, [])
        self.assertEqual(len(client.prompts), 1)  # keine überflüssige zweite Übersetzung

    def test_lost_paragraph_is_repaired_by_translating_in_groups(self):
        client = translator(lambda p: p[:-1] if len(p) >= 6 else p)
        result = TranslationPipeline(client, gemma_config()).translate_chunk(Chunk(1, section_of(8)), {})
        self.assertEqual(result.translation, "\n\n".join(f"Ü{i}." for i in range(1, 9)))
        self.assertEqual(len(result.warnings), 1)
        self.assertTrue(result.warnings[0].startswith(REPAIRED_PREFIX))
        self.assertFalse(any(is_open_note(w) for w in result.warnings))
        self.assertTrue(all(request_paragraphs(p) <= 5 for p in client.prompts[1:]))

    def test_failing_group_falls_back_to_paragraph_by_paragraph(self):
        client = translator(lambda p: p[:1] if len(p) > 1 else p)
        result = TranslationPipeline(client, gemma_config()).translate_chunk(Chunk(1, section_of(7)), {})
        self.assertEqual(result.translation, "\n\n".join(f"Ü{i}." for i in range(1, 8)))
        self.assertFalse(any(is_open_note(w) for w in result.warnings))

    def test_unfixable_mismatch_stays_open_with_reference(self):
        client = translator(lambda p: [x for q in p for x in ([q, "Zusatz."] if q == "Ü3." else [q])])
        result = TranslationPipeline(client, gemma_config()).translate_chunk(Chunk(1, section_of(4)), {})
        open_notes = [w for w in result.warnings if is_open_note(w)]
        self.assertEqual(len(open_notes), 1)
        self.assertTrue(open_notes[0].startswith("Absatzzahl weicht ab (Original 4, Übersetzung 5)"))
        self.assertIn("„P1.“ … „P4.“", open_notes[0])

    def test_repair_chunk_uses_small_groups_with_rolling_context(self):
        client = translator()
        result = TranslationPipeline(client, gemma_config()).repair_chunk(Chunk(7, section_of(12)), {}, ("Vorher.", "Davor."))
        self.assertEqual(result.translation, "\n\n".join(f"Ü{i}." for i in range(1, 13)))
        self.assertEqual(len(client.prompts), 3)  # 5 + 5 + 2 Absätze
        self.assertIn("Vorher.", client.prompts[0])
        self.assertIn("Ü5.", client.prompts[1])
        self.assertEqual(result.warnings, [REPAIRED_PREFIX + "Abschnitt in kleinen Gruppen neu übersetzt"])

    def test_repair_chunk_keeps_images_and_headings(self):
        client = FakeClient(lambda p: Completion("Kapitel\n\nText.", "stop"))
        result = TranslationPipeline(client, gemma_config()).repair_chunk(Chunk(1, "# Chapter\n\n[[Bild 3]]\n\nText."), {})
        self.assertEqual(result.translation, "# Kapitel\n\n[[Bild 3]]\n\nText.")

    def test_problems_find_count_length_and_ending(self):
        self.assertEqual(translation_problems("Eins.\n\nZwei.", "Uno.\n\nDos."), [])
        self.assertTrue(translation_problems("Eins.\n\nZwei.", "Uno.")[0].startswith("Absatzzahl weicht ab (Original 2, Übersetzung 1)"))
        long = "Das ist ein ziemlich langer Absatz, der mindestens achtzig Zeichen hat, damit die Längenprüfung greift."
        self.assertTrue(translation_problems(long, "Kurz.")[0].startswith("Absatz 1 hat eine auffällige Länge"))
        self.assertTrue(translation_problems("Es endet.", "Es endet nicht")[0].startswith("Übersetzung endet ohne Satzzeichen"))
        self.assertEqual(translation_problems("Text.", "  "), ["Leere Antwort"])
        self.assertEqual(translation_problems("Er sagte *hallo.*", "Er sagte *hallo.*"), [])

    def test_image_tokens_are_not_paragraphs(self):
        self.assertIsNone(structure_problem("Eins.\n\n[[Bild 1]]\n\nZwei.", "Uno.\n\nDos."))

    def test_legacy_note_is_dropped_when_ending_is_fine(self):
        notes = ["Übersetzung endet ohne Satzzeichen - evtl. unvollständig", "Glossar nicht eingehalten: a → b"]
        self.assertEqual(drop_legacy_notes(notes, "He said, “hi.”", "Er sagte: „Hallo.“"), ["Glossar nicht eingehalten: a → b"])
        self.assertEqual(drop_legacy_notes(notes, "He said.", "Er sagte"), notes)

    def test_passage_reference_names_start_and_end(self):
        text = "Erster Absatz.\n\n" + "x" * 100 + "\n\nLetzter Absatz."
        self.assertEqual(passage_reference(text), "„Erster Absatz.“ … „Letzter Absatz.“")
        self.assertIn("…", passage_reference("a" * 100))
        self.assertFalse(is_open_note(REPAIRED_PREFIX + "x"))


if __name__ == "__main__":
    unittest.main()

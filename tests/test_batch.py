"""Stapelübersetzung (translator/batch.py) mit einem Fake-Modell; gespiegelt in Kotlin `BatchTest` (AI-Chat-MCP und android/)."""
import re
import tempfile
import threading
import unittest
from pathlib import Path

from translator.batch import BatchResult, batch_translate, default_batch_target, is_translation_name, plan_batch
from translator.config import Config
from translator.llm_client import Completion, LLMError
from translator.pipeline import TranslationPipeline

ENGLISH = "The fox and the dog went to the house with all of their friends, and they were happy there P{n}."
GERMAN = "Der Fuchs und der Hund gingen mit allen ihren Freunden zum Haus, und sie waren dort glücklich Ü{n}."


def english(*numbers: int) -> str:
    return "\n\n".join(ENGLISH.format(n=n) for n in numbers)


class FakeClient:
    """Übersetzt jeden Absatz „… P3.“ zu „… Ü3.“; `drop` lässt Absätze weg, `fail` wirft für Absätze einen Fehler."""

    def __init__(self, drop=(), fail=None, on_call=None):
        self.drop, self.fail, self.on_call, self.calls = set(drop), fail, on_call, 0

    def complete(self, model, prompt, **kw):
        self.calls += 1
        if self.on_call is not None:
            self.on_call(self.calls)
        request = prompt.rsplit("<start_of_turn>user", 1)[-1]
        numbers = [int(n) for n in re.findall(r"P(\d+)\.", request)]
        if self.fail is not None and any(n in self.fail[0] for n in numbers):
            raise self.fail[1]
        out = "\n\n".join(GERMAN.format(n=n) for n in numbers if n not in self.drop)
        if kw.get("on_delta"):
            kw["on_delta"](out)
        return Completion(out, "stop")


class BatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "Bücher"
        (self.src / "unter").mkdir(parents=True)
        (self.src / "a.md").write_text("# The Fox P0.\n\n" + english(1, 2), encoding="utf-8")
        (self.src / "unter" / "b.txt").write_text(english(3, 4, 5), encoding="utf-8")
        (self.src / "leer.txt").write_text("   \n", encoding="utf-8")
        (self.src / "deutsch.txt").write_text(
            "Der Fuchs und der Hund gingen mit allen ihren Freunden zu dem Haus, und sie waren dort sehr glücklich, "
            "denn es war ein schöner Tag und die Sonne schien über dem Garten, in dem die Kinder spielten.", encoding="utf-8")
        (self.src / "alt (de).txt").write_text(english(9), encoding="utf-8")
        self.config = Config(model="google.translategemma-4b-it", lang_source="en", lang_target="de",
                             glossary_path=str(self.root / "glossar.txt")).sanitize()

    def run_batch(self, client, source=None, target=None, **kw):
        source = source or self.src
        target = target or default_batch_target(source, "de")
        return batch_translate(source, target, kw.pop("extension", "txt"), self.config,
                               lambda cfg: TranslationPipeline(client, cfg, sleep=lambda _s: None), **kw), target

    def test_targets_and_names(self):
        self.assertEqual(default_batch_target(self.src, "de"), self.root / "Bücher (de)")
        self.assertEqual(default_batch_target(self.src / "a.md", "de"), self.src)
        self.assertTrue(is_translation_name("x/Roman (de).docx", "de"))
        self.assertFalse(is_translation_name("x/Roman (en).docx", "de"))
        plan = plan_batch(self.src, self.root / "Ziel", "docx", "de")
        names = [(str(s.relative_to(self.src)).replace("\\", "/"), str(t.relative_to(self.root / "Ziel")).replace("\\", "/"))
                 for s, t in plan]
        self.assertIn(("a.md", "a (de).docx"), names)
        self.assertIn(("unter/b.txt", "unter/b (de).docx"), names)
        self.assertEqual(plan_batch(self.src / "a.md", self.src, ".pdf", "de"), [(self.src / "a.md", self.src / "a (de).pdf")])

    def test_translates_folder_and_skips_what_needs_no_translation(self):
        progress = []
        result, target = self.run_batch(FakeClient(), on_progress=lambda i, n, f: progress.append((i, n)))
        self.assertEqual(len(result.translated), 2, result.report())
        a = (target / "a (de).txt").read_text(encoding="utf-8")
        self.assertIn("Ü1.", a)
        self.assertIn("Ü2.", a)
        self.assertNotIn("P1", a)
        self.assertIn("Ü5.", (target / "unter" / "b (de).txt").read_text(encoding="utf-8"))
        skipped = {p.name: reason for p, reason in result.skipped}
        self.assertIn("kein lesbarer Text", skipped["leer.txt"])
        self.assertIn("schon in der Zielsprache", skipped["deutsch.txt"])
        self.assertIn("schon eine Übersetzung", skipped["alt (de).txt"])
        self.assertEqual(progress[-1], (5, 5))
        report = result.report(self.src)
        self.assertTrue(report.startswith("2 übersetzt, 3 übersprungen, 0 Fehler."), report)

    def test_existing_targets_are_kept_unless_overwrite(self):
        target = self.root / "Ziel"
        (target / "unter").mkdir(parents=True)
        (target / "unter" / "b (de).txt").write_text("alt", encoding="utf-8")
        result, _ = self.run_batch(FakeClient(), target=target)
        self.assertIn((self.src / "unter" / "b.txt", "Zieldatei vorhanden"), result.skipped)
        self.assertEqual((target / "unter" / "b (de).txt").read_text(encoding="utf-8"), "alt")
        result, _ = self.run_batch(FakeClient(), target=target, overwrite=True)
        self.assertIn("Ü3.", (target / "unter" / "b (de).txt").read_text(encoding="utf-8"))

    def test_single_file_lands_next_to_it_and_second_run_in_same_folder_skips_results(self):
        result, target = self.run_batch(FakeClient(), source=self.src / "a.md", extension="md")
        self.assertEqual(result.translated, [(self.src / "a.md", self.src / "a (de).md")])
        translated = (self.src / "a (de).md").read_text(encoding="utf-8")
        self.assertTrue(translated.startswith("# ") and "Ü0." in translated and "Ü2." in translated, translated)
        result, _ = self.run_batch(FakeClient(), target=self.src, recursive=False, extension="md")
        skipped = {p.name: reason for p, reason in result.skipped}
        self.assertIn("schon eine Übersetzung", skipped["a (de).md"])
        self.assertIn("Zieldatei vorhanden", skipped["a.md"])

    def test_open_notes_are_reported_per_file(self):
        result, _ = self.run_batch(FakeClient(drop={4}))
        self.assertEqual(len(result.translated), 2)
        notes = dict(result.notes)
        self.assertIn(self.src / "unter" / "b.txt", notes)
        self.assertTrue(any("Absatzzahl" in n for n in notes[self.src / "unter" / "b.txt"]), notes)
        self.assertNotIn(self.src / "a.md", notes)
        self.assertIn("Hinweise (bitte prüfen):", result.report(self.src))

    def test_error_in_one_file_does_not_stop_the_run(self):
        (self.src / "kaputt.pdf").write_bytes(b"kein pdf")
        result, target = self.run_batch(FakeClient(fail=({3}, LLMError("Anfrage zu groß"))))
        self.assertEqual([p.name for p, _ in result.translated], ["a.md"])
        errors = {p.name: reason for p, reason in result.errors}
        self.assertIn("kaputt.pdf", errors)
        self.assertEqual(errors["b.txt"], "Anfrage zu groß")
        self.assertFalse(result.stopped)

    def test_unreachable_server_stops_the_run(self):
        result, _ = self.run_batch(FakeClient(fail=({1, 2, 3}, LLMError("Verbindung abgelehnt", transient=True))))
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(result.stopped, "Server nicht erreichbar")
        self.assertIn("Lauf angehalten", result.report())

    def test_cancel_mid_file_keeps_nothing_half_done(self):
        cancel = threading.Event()
        result, target = self.run_batch(FakeClient(on_call=lambda n: cancel.set()), cancel=cancel)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.unfinished, self.src / "a.md")
        self.assertFalse((target / "a (de).txt").exists())
        self.assertIn("abgebrochen", result.report())

    def test_empty_report(self):
        self.assertEqual(BatchResult().report(), "0 übersetzt, 0 übersprungen, 0 Fehler.")


if __name__ == "__main__":
    unittest.main()

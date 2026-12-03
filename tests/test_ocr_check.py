"""Prüfschritt nach der Texterkennung: unbekannte Wörter, Qualität, Textstelle auf der Seite, Wörterlisten."""
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from translator import ocr_check
from translator.ocr_check import PageView, WordChecker, filter_word_list, locate, quality_text

WORDS = {"der", "die", "das", "und", "haus", "garten", "arbeit", "zimmer", "agentur", "dienstleistungen", "wahl", "seite",
         "hab", "verlag", "kapitel", "mythos", "millionär", "one", "night", "stand", "a"}


class CheckerTests(unittest.TestCase):
    def setUp(self):
        self.checker = WordChecker(set(WORDS), {"mordecai"}, compounds=True)

    def unknown(self, text):
        return [w for _s, _e, w in self.checker.problems(text)]

    def test_known_words_compounds_and_hyphens(self):
        self.assertEqual([], self.unknown("Das Haus und der Garten. Agenturdienstleistungen, Arbeitszimmer, One-Night-Stand."))

    def test_ocr_errors_are_marked(self):
        self.assertEqual(["Ecsamten", "Tootzdem"], self.unknown("Das Haus Ecsamten und Tootzdem."))

    def test_digits_inside_words_and_stray_letters_are_marked_numbers_are_not(self):
        self.assertEqual(["1SSt", "7rainingslevel", "Sa", "nn"], self.unknown("Der 1SSt 7rainingslevel, 2022 Sa nn"))
        self.assertEqual([], self.unknown("Seite 7, Kapitel 12, D-53489, 3er"))

    def test_glossary_names_user_words_and_apostrophes(self):
        self.assertEqual([], self.unknown("Mordecai hab’s"))

    def test_addresses_are_skipped(self):
        self.assertEqual([], self.unknown("https://www.business.de/millionaer-bonus und mail@verlag.de"))

    def test_quality_counts_known_and_checked_words(self):
        known, total = self.checker.quality("Das Haus Ecsamten 2022")
        self.assertEqual((2, 3), (known, total))
        self.assertIn("67 %", quality_text(known, total))
        self.assertIn("nicht schätzbar", quality_text(0, 0))

    def test_without_word_list_nothing_is_marked(self):
        empty = WordChecker(set())
        self.assertFalse(empty.available)
        self.assertEqual([], empty.problems("Ecsamten"))
        self.assertEqual((0, 0), empty.quality("Ecsamten"))

    def test_compounds_only_for_german(self):
        english = WordChecker(set(WORDS), compounds=False)
        self.assertFalse(english.is_known("Arbeitszimmer"))


class FileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_filter_keeps_frequent_words_lowercase(self):
        self.assertEqual(["ich", "haus"], filter_word_list(["ich 5000\n", "Haus 3\n", "Hauss 2\n", "kaputt\n"]))

    def test_user_words_and_load(self):
        user = self.dir / "eigene.txt"
        ocr_check.add_user_word("Baulig", user)
        ocr_check.add_user_word("NekroBarde", user)
        self.assertEqual({"baulig", "nekrobarde"}, ocr_check.load_user_words(user))
        ocr_check.words_path("de", self.dir).write_text("haus\nund", encoding="utf-8")
        checker = WordChecker.load(["de"], self.dir, user, glossary={"Crawler": "Crawler"})
        self.assertTrue(checker.is_known("Baulig"))
        self.assertTrue(checker.is_known("crawler"))
        self.assertTrue(checker.is_known("Haustür") is False)
        self.assertTrue(checker.compounds)

    def test_download_filters_the_list(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = "ich 900\nhaus 12\nhauss 1\n".encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            with mock.patch.object(ocr_check, "WORDS_URL", f"http://127.0.0.1:{http.server_address[1]}/{{code}}.txt"):
                path = ocr_check.download_word_list("de", self.dir)
        finally:
            http.shutdown()
            http.server_close()
        self.assertEqual("ich\nhaus", path.read_text(encoding="utf-8"))
        self.assertFalse((self.dir / "words_de.raw").exists())


class LocateTests(unittest.TestCase):
    def test_word_is_found_on_the_right_page_and_line(self):
        pages = [
            PageView(b"", 100, 100, [(0, 0, 90, 10, "Der Mann ging nach Hause"), (0, 12, 90, 22, "und trank Tee.")]),
            PageView(b"", 100, 100, [(0, 0, 90, 10, "Das Haus stand leer"), (0, 12, 90, 22, "Der Mann kam zurück")]),
        ]
        self.assertEqual((1, 1), locate(pages, "Mann", "Der Mann kam zurück und", 0))
        self.assertEqual((0, 0), locate(pages, "Mann", "Der Mann ging nach Hause", 1))
        self.assertIsNone(locate(pages, "Elefant", "ein Elefant", 0))


if __name__ == "__main__":
    unittest.main()

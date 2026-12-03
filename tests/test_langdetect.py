"""Spracherkennung und Prüfung auf Dokumente ohne Text (spiegelt LanguageDetectorTest der Android-Apps)."""
import tempfile
import unittest
from pathlib import Path

from translator.config import Config
from translator.images import image_token
from translator.langdetect import check_has_text, detect_language, resolve_source

SAMPLES = {
    "fr": "Elle ne savait pas ce qu'il voulait dire, mais elle sentit que quelque chose avait changé dans la maison. Les enfants dormaient encore et le vent soufflait contre les fenêtres.",
    "en": "She did not know what he meant, but she felt that something had changed in the house. The children were still asleep and the wind was blowing against the windows.",
    "de": "Sie wusste nicht, was er meinte, aber sie spürte, dass sich etwas im Haus verändert hatte. Die Kinder schliefen noch und der Wind blies gegen die Fenster.",
    "es": "Ella no sabía lo que quería decir, pero sintió que algo había cambiado en la casa. Los niños todavía dormían y el viento soplaba contra las ventanas.",
    "it": "Lei non sapeva che cosa volesse dire, ma sentì che qualcosa era cambiato nella casa. I bambini dormivano ancora e il vento soffiava contro le finestre.",
    "pt": "Ela não sabia o que ele queria dizer, mas sentiu que algo tinha mudado na casa. As crianças ainda dormiam e o vento soprava contra as janelas.",
    "nl": "Ze wist niet wat hij bedoelde, maar ze voelde dat er iets was veranderd in het huis. De kinderen sliepen nog en de wind blies tegen de ramen.",
    "sv": "Hon visste inte vad han menade, men hon kände att något hade förändrats i huset. Barnen sov fortfarande och vinden blåste mot fönstren.",
    "da": "Hun vidste ikke, hvad han mente, men hun følte, at noget havde ændret sig i huset. Børnene sov stadig, og vinden blæste mod vinduerne.",
    "pl": "Nie wiedziała, co miał na myśli, ale czuła, że coś się zmieniło w domu. Dzieci jeszcze spały, a wiatr dmuchał w okna.",
    "ru": "Она не знала, что он имел в виду, но чувствовала, что в доме что-то изменилось. Дети еще спали, а ветер дул в окна.",
    "uk": "Вона не знала, що він мав на увазі, але відчувала, що в домі щось змінилося. Діти ще спали, а вітер дув у вікна їхньої хати.",
    "zh": "她不知道他是什么意思，但她感觉到房子里有些东西发生了变化。孩子们还在睡觉，风吹打着窗户。",
    "ja": "彼女は彼が何を言いたいのか分からなかったが、家の中で何かが変わったと感じた。子供たちはまだ眠っていて、風が窓に吹きつけていた。",
    "tr": "Ne demek istediğini bilmiyordu ama evde bir şeylerin değiştiğini hissetti. Çocuklar hâlâ uyuyordu ve rüzgâr pencerelere çarpıyordu.",
    "el": "Δεν ήξερε τι εννοούσε, αλλά ένιωσε ότι κάτι είχε αλλάξει στο σπίτι. Τα παιδιά κοιμόνταν ακόμα και ο άνεμος φυσούσε στα παράθυρα.",
    "ko": "그녀는 그가 무슨 뜻으로 말했는지 몰랐지만 집 안에서 무언가 달라졌다고 느꼈다. 아이들은 아직 자고 있었고 바람이 창문에 불고 있었다.",
}


class DetectTest(unittest.TestCase):
    def test_languages_are_recognised(self):
        for code, text in SAMPLES.items():
            with self.subTest(code=code):
                self.assertEqual(detect_language(text), code)

    def test_markdown_headings_and_image_tokens_do_not_matter(self):
        text = f"# Chapitre premier\n\n{image_token(1)}\n\n{SAMPLES['fr']}\n\n{image_token(2)}"
        self.assertEqual(detect_language(text), "fr")

    def test_long_book_uses_the_middle_not_the_english_front_matter(self):
        text = SAMPLES["en"] + "\n\n" + "\n\n".join([SAMPLES["fr"]] * 400) + "\n\n" + SAMPLES["en"]
        self.assertEqual(detect_language(text), "fr")

    def test_too_short_or_unclear_text_gives_none(self):
        self.assertIsNone(detect_language(""))
        self.assertIsNone(detect_language("Bonjour"))
        self.assertIsNone(detect_language(f"{image_token(1)}\n\n{image_token(2)}"))
        self.assertIsNone(detect_language("Xkcd qwrt zzzz plmn vbnm " * 20))  # Wörter, die keine Sprache sind

    def test_mixed_text_without_a_clear_winner_gives_none(self):
        self.assertIsNone(detect_language(SAMPLES["en"] + " " + SAMPLES["fr"] + " " + SAMPLES["de"] + " " + SAMPLES["es"]))


class NoTextTest(unittest.TestCase):
    def test_only_images_is_an_error_that_names_the_images(self):
        with self.assertRaises(ValueError) as ctx:
            check_has_text(f"{image_token(1)}\n\n{image_token(2)}\n\n{image_token(3)}")
        self.assertIn("3 Bild", str(ctx.exception))
        self.assertIn("OCR", str(ctx.exception))

    def test_page_numbers_only_is_no_text(self):
        with self.assertRaises(ValueError):
            check_has_text(f"{image_token(1)}\n\n12\n\n{image_token(2)}\n\n13")

    def test_whitespace_is_no_text(self):
        with self.assertRaises(ValueError):
            check_has_text(" \n\n ")

    def test_normal_text_passes(self):
        check_has_text(f"{image_token(1)}\n\nEin kurzer Satz.")


class ResolveSourceTest(unittest.TestCase):
    def test_detected_language_wins_over_the_chosen_one(self):
        self.assertEqual(resolve_source(SAMPLES["fr"], "en", "de"), "fr")

    def test_switched_off_the_chosen_language_stays(self):
        self.assertEqual(resolve_source(SAMPLES["fr"], "en", "de", detect=False), "en")

    def test_unclear_text_keeps_the_chosen_language(self):
        self.assertEqual(resolve_source("Bonjour", "en", "de"), "en")

    def test_document_already_in_the_target_language_is_an_error(self):
        with self.assertRaises(ValueError) as ctx:
            resolve_source(SAMPLES["de"], "en", "de")
        self.assertIn("Zielsprache", str(ctx.exception))

    def test_regional_target_codes_count_as_the_same_language(self):
        with self.assertRaises(ValueError):
            resolve_source(SAMPLES["de"], "en", "de-AT")


class ConfigTest(unittest.TestCase):
    def test_default_on_and_old_files_get_it(self):
        self.assertTrue(Config().detect_language)
        self.assertTrue(Config.load("gibt-es-nicht.json").detect_language)


try:
    import tkinter as tk
    _root = tk.Tk()
    _root.withdraw()
    _root.destroy()
    HAVE_TK = True
except Exception:  # kein Bildschirm
    HAVE_TK = False


def _epub(path, body):
    from ebooklib import epub
    from tests.test_images import png
    book = epub.EpubBook()
    book.set_identifier("x"), book.set_title("T"), book.set_language("fr")
    chapter = epub.EpubHtml(title="K", file_name="text/k.xhtml", lang="fr")
    chapter.content = body
    book.add_item(chapter)
    book.add_item(epub.EpubItem(uid="img", file_name="images/a.png", media_type="image/png", content=png()))
    book.toc, book.spine = [chapter], [chapter]
    book.add_item(epub.EpubNcx()), book.add_item(epub.EpubNav())
    epub.write_epub(str(path), book)


@unittest.skipUnless(HAVE_TK, "Tk nicht verfügbar")
class GuiFlowTest(unittest.TestCase):
    """Der Lauf im Programm: vorher meldete ein Buch aus lauter Bildseiten sofort „abgeschlossen“."""

    def setUp(self):
        from translator import gui
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = gui.TranslatorApp(self.root)
        self.app.config.save = lambda: None
        self.events = []
        self.app._emit = lambda kind, *payload: self.events.append((kind, *payload))
        self.addCleanup(self.root.destroy)
        self.addCleanup(self.tmp.cleanup)

    def config(self, **kw):
        return Config(model="google.translategemma-4b-it", lang_source="en", lang_target="de", **kw).sanitize()

    def test_book_of_page_images_is_reported_instead_of_finishing_at_once(self):
        _epub(self.dir / "scan.epub", "".join('<p><img src="../images/a.png"/></p>' for _ in range(5)))
        asked = []
        self.app._ask = lambda question: asked.append(question) or False  # Texterkennung abgelehnt
        with self.assertRaises(ValueError) as ctx:
            self.app._load_and_translate(str(self.dir / "scan.epub"), self.config())
        self.assertIn("5 Bild", str(ctx.exception))
        self.assertEqual(1, len(asked))
        self.assertFalse([e for e in self.events if e[0] in ("plan", "result")])

    def test_book_of_page_images_is_recognized_when_the_user_agrees(self):
        from unittest import mock

        from translator import ocr
        from translator.llm_client import Completion
        from translator.pipeline import TranslationPipeline

        _epub(self.dir / "scan.epub", "".join('<p><img src="../images/a.png"/></p>' for _ in range(5)))
        self.app._ask = lambda question: True

        class Client:
            def complete(self, model, prompt, **kw):
                return Completion("Sie wusste es nicht.", "stop")

        self.app._make_pipeline = lambda config: TranslationPipeline(Client(), config)
        recognized = ocr.OcrResult(SAMPLES["fr"], 5, "fr")
        with mock.patch("translator.gui.ocr_options", return_value=ocr.OcrOptions(languages=["fr"])), \
                mock.patch.object(ocr, "ocr_document", return_value=recognized) as run:
            self.app._guarded(self.app._load_and_translate, str(self.dir / "scan.epub"), self.config())
        run.assert_called_once()
        self.assertIn(("language", "fr"), self.events)
        # erst der Prüfschritt: das Ergebnis geht ins OCR-Fenster, übersetzt wird noch nicht
        review = [e for e in self.events if e[0] == "ocr_review"]
        self.assertEqual(1, len(review))
        self.assertIs(recognized, review[0][1])
        self.assertFalse([e for e in self.events if e[0] == "result"])
        # „Übersetzen“ im OCR-Fenster: der (geprüfte) Text wird übersetzt
        self.events.clear()
        self.app._load_and_translate(None, self.config(), review[0][1].text)
        self.assertTrue([e for e in self.events if e[0] == "result"])

    def test_french_book_with_english_selected_is_translated_as_french(self):
        from translator.llm_client import Completion
        _epub(self.dir / "fr.epub", f"<p>{SAMPLES['fr']}</p>")
        prompts = []

        class Client:
            def complete(self, model, prompt, **kw):
                prompts.append(prompt)
                return Completion("Sie wusste es nicht.", "stop")

        from translator.pipeline import TranslationPipeline
        self.app._make_pipeline = lambda config: TranslationPipeline(Client(), config)
        self.app._load_and_translate(str(self.dir / "fr.epub"), self.config())
        self.assertIn(("language", "fr"), self.events)
        self.assertIn("French", prompts[0])
        self.assertNotIn("English", prompts[0])

    def test_document_in_the_target_language_stops_with_a_message(self):
        _epub(self.dir / "de.epub", f"<p>{SAMPLES['de']}</p>")
        with self.assertRaises(ValueError) as ctx:
            self.app._load_and_translate(str(self.dir / "de.epub"), self.config())
        self.assertIn("Zielsprache", str(ctx.exception))

    def test_language_event_updates_the_selection(self):
        self.app._on_language("fr")
        self.assertEqual(self.app.config.lang_source, "fr")
        self.assertIn("(fr)", self.app.source_combo.get())


if __name__ == "__main__":
    unittest.main()

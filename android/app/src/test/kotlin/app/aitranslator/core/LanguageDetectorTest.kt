package app.aitranslator.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** Entspricht tests/test_langdetect.py des Desktop-Programms. */
class LanguageDetectorTest {
    private val samples: Map<String, String> = mapOf(
        "fr" to "Elle ne savait pas ce qu'il voulait dire, mais elle sentit que quelque chose avait changé dans la maison. Les enfants dormaient encore et le vent soufflait contre les fenêtres.",
        "en" to "She did not know what he meant, but she felt that something had changed in the house. The children were still asleep and the wind was blowing against the windows.",
        "de" to "Sie wusste nicht, was er meinte, aber sie spürte, dass sich etwas im Haus verändert hatte. Die Kinder schliefen noch und der Wind blies gegen die Fenster.",
        "es" to "Ella no sabía lo que quería decir, pero sintió que algo había cambiado en la casa. Los niños todavía dormían y el viento soplaba contra las ventanas.",
        "it" to "Lei non sapeva che cosa volesse dire, ma sentì che qualcosa era cambiato nella casa. I bambini dormivano ancora e il vento soffiava contro le finestre.",
        "pt" to "Ela não sabia o que ele queria dizer, mas sentiu que algo tinha mudado na casa. As crianças ainda dormiam e o vento soprava contra as janelas.",
        "nl" to "Ze wist niet wat hij bedoelde, maar ze voelde dat er iets was veranderd in het huis. De kinderen sliepen nog en de wind blies tegen de ramen.",
        "sv" to "Hon visste inte vad han menade, men hon kände att något hade förändrats i huset. Barnen sov fortfarande och vinden blåste mot fönstren.",
        "da" to "Hun vidste ikke, hvad han mente, men hun følte, at noget havde ændret sig i huset. Børnene sov stadig, og vinden blæste mod vinduerne.",
        "pl" to "Nie wiedziała, co miał na myśli, ale czuła, że coś się zmieniło w domu. Dzieci jeszcze spały, a wiatr dmuchał w okna.",
        "ru" to "Она не знала, что он имел в виду, но чувствовала, что в доме что-то изменилось. Дети еще спали, а ветер дул в окна.",
        "uk" to "Вона не знала, що він мав на увазі, але відчувала, що в домі щось змінилося. Діти ще спали, а вітер дув у вікна їхньої хати.",
        "zh" to "她不知道他是什么意思，但她感觉到房子里有些东西发生了变化。孩子们还在睡觉，风吹打着窗户。",
        "ja" to "彼女は彼が何を言いたいのか分からなかったが、家の中で何かが変わったと感じた。子供たちはまだ眠っていて、風が窓に吹きつけていた。",
        "tr" to "Ne demek istediğini bilmiyordu ama evde bir şeylerin değiştiğini hissetti. Çocuklar hâlâ uyuyordu ve rüzgâr pencerelere çarpıyordu.",
        "el" to "Δεν ήξερε τι εννοούσε, αλλά ένιωσε ότι κάτι είχε αλλάξει στο σπίτι. Τα παιδιά κοιμόνταν ακόμα και ο άνεμος φυσούσε στα παράθυρα.",
        "ko" to "그녀는 그가 무슨 뜻으로 말했는지 몰랐지만 집 안에서 무언가 달라졌다고 느꼈다. 아이들은 아직 자고 있었고 바람이 창문에 불고 있었다.",
    )

    private fun noText(text: String): IllegalStateException {
        try {
            LanguageDetector.checkHasText(text)
        } catch (e: IllegalStateException) {
            return e
        }
        fail("kein Fehler")
        throw IllegalStateException()
    }

    @Test
    fun languagesAreRecognised() {
        for ((code, text) in samples) assertEquals(code, code, LanguageDetector.detect(text))
    }

    @Test
    fun headingsAndImageTokensDoNotMatter() {
        assertEquals("fr", LanguageDetector.detect("# Chapitre premier\n\n[[Bild 1]]\n\n${samples["fr"]}\n\n[[Bild 2]]"))
    }

    @Test
    fun longBookUsesTheMiddleNotTheEnglishFrontMatter() {
        val text = samples["en"] + "\n\n" + List(400) { samples["fr"] }.joinToString("\n\n") + "\n\n" + samples["en"]
        assertEquals("fr", LanguageDetector.detect(text))
    }

    @Test
    fun tooShortOrUnclearTextGivesNull() {
        assertNull(LanguageDetector.detect(""))
        assertNull(LanguageDetector.detect("Bonjour"))
        assertNull(LanguageDetector.detect("[[Bild 1]]\n\n[[Bild 2]]"))
        assertNull(LanguageDetector.detect("Xkcd qwrt zzzz plmn vbnm ".repeat(20)))
    }

    @Test
    fun mixedTextWithoutAClearWinnerGivesNull() {
        assertNull(LanguageDetector.detect(listOf("en", "fr", "de", "es").joinToString(" ") { samples[it]!! }))
    }

    @Test
    fun onlyImagesIsAnError() {
        val error = noText("[[Bild 1]]\n\n[[Bild 2]]\n\n[[Bild 3]]")
        assertTrue("3 Bild" in error.message!!)
        assertTrue("OCR" in error.message!!)
    }

    @Test
    fun pageNumbersOnlyIsNoText() {
        noText("[[Bild 1]]\n\n12\n\n[[Bild 2]]\n\n13")
        noText(" \n\n ")
    }

    @Test
    fun normalTextPasses() = LanguageDetector.checkHasText("[[Bild 1]]\n\nEin kurzer Satz.")

    @Test
    fun detectedLanguageWinsOverTheChosenOne() = assertEquals("fr", LanguageDetector.resolveSource(samples["fr"]!!, "en", "de"))

    @Test
    fun switchedOffTheChosenLanguageStays() =
        assertEquals("en", LanguageDetector.resolveSource(samples["fr"]!!, "en", "de", enabled = false))

    @Test
    fun unclearTextKeepsTheChosenLanguage() = assertEquals("en", LanguageDetector.resolveSource("Bonjour", "en", "de"))

    @Test
    fun documentAlreadyInTheTargetLanguageIsAnError() {
        for (target in listOf("de", "de-AT")) {
            try {
                LanguageDetector.resolveSource(samples["de"]!!, "en", target)
                fail("kein Fehler")
            } catch (e: IllegalStateException) {
                assertTrue("Zielsprache" in e.message!!)
            }
        }
    }
}

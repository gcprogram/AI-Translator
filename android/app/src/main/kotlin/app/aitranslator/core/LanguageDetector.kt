package app.aitranslator.core

/**
 * Erkennt die Sprache eines Textes ohne Zusatzpaket (Gegenstück zu translator/langdetect.py, die Tests spiegeln sich).
 * Zuerst entscheidet die Schrift, bei lateinischer Schrift zählen häufige Funktionswörter. Ohne klaren Sieger: null,
 * dann bleibt die gewählte Sprache.
 */
object LanguageDetector {
    private const val SAMPLE_CHARS = 21000
    private const val MIN_LETTERS = 40
    private const val MIN_TEXT_LETTERS = 10
    private const val MIN_SHARE = 0.05
    private const val MIN_LEAD = 1.35

    // [\p{L}] statt (?U): Androids Regex (ICU) kennt die JVM-Flags nicht
    private val WORD = Regex("\\p{L}+")

    private val STOPWORDS: Map<String, Set<String>> = mapOf(
        "en" to "the of and to in is that it was for with as his her he she you they this are be on at by have from not but had which or an were their",
        "de" to "der die das und ist nicht ein eine zu den mit von auf für sich dem auch es sie er ich als aber wie nach wenn war hat oder noch nur im am bei aus über",
        "fr" to "le la les des et est un une du que qui dans pour pas sur au avec il elle ne se ce son sa ses nous vous ils elles mais comme plus par était être cette aux",
        "es" to "el la los las de que y en un una es por con no se su para al lo como más pero sus le ya o este sí porque esta entre cuando muy sin sobre también me hasta hay donde",
        "it" to "il lo la i gli le di che e un una è per con non si su da come ma più suo sua anche al del della nel nella sono ha era questo quella perché dei delle",
        "pt" to "o a os as de que e em um uma é por com não se seu sua para ao como mais mas dos das no na foi ele ela já também ou isso muito quando pelo pela",
        "nl" to "de het een en van ik te dat die in is niet zijn op aan met als voor had er maar om hij zij ze dan ook nog bij wel naar dit wat uit door over",
        "sv" to "och att det som en på är av för med inte har den till jag om var han hon de ett men så sig från vid kan efter eller",
        "da" to "og at det som en på er af for med ikke har den til jeg om var han hun de et men så sig fra ved kan efter eller hvad blev været noget",
        "no" to "og å det som en på er av for med ikke har den til jeg om var han hun de et men så seg fra ved kan etter eller hva ble vært noe",
        "pl" to "i w nie na to się z że do jest jak ale po co tak za od przez dla czy tylko był była są ich go już być może jego",
        "cs" to "a se na je že to s v o do ale jako by ne z pro k si tak jsem byl byla jsou který která co když už jeho jen",
        "ro" to "și în de la nu o un a pe cu să este că care mai se din pentru au fost ca dar sau ce el ea lui sale foarte această",
        "hu" to "a az és hogy nem is egy de meg volt ez van csak már mint ki még el vagy akkor én te ő mi ti ők nagyon ahol",
        "fi" to "ja on ei että se oli en mutta kun hän he ovat tämä joka niin kuin jos vain nyt mitä ole tai myös kanssa yli",
        "tr" to "ve bir bu da de için ile ne ama çok daha gibi var o ben sen biz kadar sonra olarak değil her bunu şey olan",
        "id" to "yang dan di ke dari ini itu dengan untuk tidak akan pada adalah juga ada saya dia mereka atau tetapi telah sudah oleh",
        "ca" to "el la els les de que i en un una és per amb no es seu per al com més però dels del va ha això molt quan",
    ).mapValues { (_, words) -> words.split(' ').toSet() }

    private val SCRIPTS: List<Pair<IntRange, String>> = listOf(
        0x0370..0x03ff to "el", 0x1f00..0x1fff to "el", 0x0590..0x05ff to "he", 0x0e00..0x0e7f to "th",
        0xac00..0xd7af to "ko", 0x1100..0x11ff to "ko", 0x0531..0x058f to "hy", 0x10a0..0x10ff to "ka",
        0x0980..0x09ff to "bn", 0x0b80..0x0bff to "ta", 0x0c00..0x0c7f to "te", 0x0c80..0x0cff to "kn",
        0x0d00..0x0d7f to "ml", 0x0a00..0x0a7f to "pa", 0x0a80..0x0aff to "gu", 0x1780..0x17ff to "km", 0x1000..0x109f to "my",
    )

    private fun count(text: String, vararg ranges: IntRange): Int = text.count { c -> ranges.any { c.code in it } }

    private fun sample(text: String): String {
        val plain = removeImageTokens(text).lines().joinToString("\n") { it.replace(Regex("^#+\\s*"), "") }
        if (plain.length <= SAMPLE_CHARS) return plain
        val piece = SAMPLE_CHARS / 3
        val starts = listOf(plain.length / 4, plain.length / 2, plain.length * 3 / 4 - piece)
        return starts.joinToString("\n") { plain.substring(it, minOf(it + piece, plain.length)) }
    }

    private fun byScript(text: String, letters: Int): String? {
        for ((range, code) in SCRIPTS) if (count(text, range) * 2 >= letters) return code
        val cyrillic = count(text, 0x0400..0x04ff)
        if (cyrillic * 2 >= letters) {
            if (text.any { it in "іїєґІЇЄҐ" }) return "uk"
            if (text.count { it == 'ъ' || it == 'Ъ' } * 40 >= cyrillic && text.none { it in "ыэЫЭ" }) return "bg"
            return "ru"
        }
        if (count(text, 0x0600..0x06ff, 0x0750..0x077f) * 2 >= letters) return if (text.any { it in "پچژگ" }) "fa" else "ar"
        if (count(text, 0x0900..0x097f) * 2 >= letters) return "hi"
        if (count(text, 0x3040..0x30ff) * 10 >= letters) return "ja"
        if (count(text, 0x4e00..0x9fff) * 2 >= letters) return "zh"
        return null
    }

    /** Funktionswörter einer Sprache (leer, wenn es keine Liste gibt); die Texterkennung prüft damit die Lage der Seite. */
    fun functionWords(code: String): Set<String> = STOPWORDS[code] ?: emptySet()

    /** Sprachcode ("fr", "de", …) oder null, wenn der Text zu kurz oder nicht eindeutig ist. */
    fun detect(text: String): String? {
        val sample = sample(text)
        val words = WORD.findAll(sample).map { it.value }.toList()
        val letters = words.sumOf { it.length }
        if (letters < MIN_LETTERS) return null
        byScript(sample, letters)?.let { return it }
        val latin = sample.count { it in 'A'..'Z' || it in 'a'..'z' || it.code in 0x00c0..0x024f }
        if (latin * 2 < letters) return null
        val lowered = words.map { it.lowercase() }
        val ranked = STOPWORDS.map { (code, stop) -> code to lowered.count { it in stop }.toDouble() / lowered.size }
            .sortedByDescending { it.second }
        val (best, share) = ranked[0]
        val second = ranked[1].second
        if (share < MIN_SHARE || share < second * MIN_LEAD) return null
        return best
    }

    /** Wirft IllegalStateException, wenn das Dokument nur aus Bildern besteht (gescannte Seiten, Bilderbuch, Comic). */
    fun checkHasText(text: String) {
        val letters = WORD.findAll(removeImageTokens(text)).sumOf { it.value.length }
        if (letters >= MIN_TEXT_LETTERS) return
        val images = imageIds(text).size
        if (images > 0) {
            throw IllegalStateException(
                "Das Dokument enthält keinen lesbaren Text, nur $images Bild(er): vermutlich gescannte Seiten oder ein Bilderbuch. " +
                    "Dafür ist eine Texterkennung (OCR) nötig: Menü → Texterkennung.",
            )
        }
        throw IllegalStateException("Das Dokument enthält keinen lesbaren Text.")
    }

    /**
     * Originalsprache für den Lauf: die erkannte (falls [enabled] und eindeutig), sonst die gewählte.
     * Wirft IllegalStateException, wenn das Original schon in der Zielsprache vorliegt.
     */
    fun resolveSource(text: String, chosen: String, target: String, enabled: Boolean = true): String {
        val found = if (enabled) detect(text) else null
        if (found == null) return chosen
        if (Languages.normalizeCode(found) == Languages.normalizeCode(target)) {
            throw IllegalStateException(
                "Das Dokument ist anscheinend schon in der Zielsprache (${Languages.displayName(found)}). " +
                    "Bitte eine andere Zielsprache wählen (oder die automatische Erkennung in den Einstellungen ausschalten).",
            )
        }
        return found
    }
}

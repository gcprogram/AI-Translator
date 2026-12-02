package app.aitranslator.core

/**
 * Sprachdateien der Texterkennung (Tesseract, tessdata_best). Gleiche Liste wie `ocr.LANGUAGES` in translator/ocr.py.
 * Die Dateien lädt die App einmalig in ihren eigenen Speicher (`filesDir/tesseract/tessdata`).
 */
data class OcrLanguage(val code: String, val tess: String, val title: String, val sizeBytes: Long) {
    val fileName: String get() = "$tess.traineddata"
    val url: String get() = "https://github.com/tesseract-ocr/tessdata_best/raw/main/$fileName"
    val sizeText: String get() = "${(sizeBytes + 500_000) / 1_000_000} MB"
}

object OcrLanguages {
    val ALL: List<OcrLanguage> = listOf(
        OcrLanguage("de", "deu", "Deutsch", 8_628_461),
        OcrLanguage("en", "eng", "Englisch", 15_400_601),
        OcrLanguage("fr", "fra", "Französisch", 3_972_885),
        OcrLanguage("es", "spa", "Spanisch", 13_570_187),
        OcrLanguage("ja", "jpn", "Japanisch", 14_330_109),
        OcrLanguage("zh", "chi_sim", "Chinesisch (vereinfacht)", 13_077_423),
        OcrLanguage("ko", "kor", "Koreanisch", 12_528_128),
    )

    fun byCode(code: String): OcrLanguage? = ALL.firstOrNull { it.code == code }

    /** Reihenfolge für die Erkennung: gewählte Originalsprache zuerst (gilt, wenn die Spracherkennung unsicher ist). */
    fun ordered(chosen: List<String>, installed: Set<String>, preferred: String): List<String> {
        val usable = chosen.filter { it in installed }.ifEmpty { ALL.map { it.code }.filter { it in installed } }
        return if (preferred in usable) listOf(preferred) + usable.filter { it != preferred } else usable
    }
}

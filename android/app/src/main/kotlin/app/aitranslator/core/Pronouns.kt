package app.aitranslator.core

/**
 * Pronomen-Prüfung für Englisch → Deutsch. Kleine Modelle (TranslateGemma 4B) übersetzen „she“ gelegentlich mit „er“.
 *
 * Zwei Maßnahmen, beide nur in dieser Sprachrichtung und abschaltbar (`checkPronouns`):
 * - [pronounHint]: Hat der Text weibliche, aber keine männlichen Pronomen, steht ein kurzer Satz im Anweisungstext.
 * - [fixPronouns]: Hat ein Absatz im Original nur weibliche und in der Übersetzung nur männliche Pronomen, werden diese
 *   deterministisch ersetzt (er → sie, ihn → sie, ihm → ihr, seine… → ihre…). Verben und Reflexivpronomen sind bei er/sie
 *   gleich; „sein“ als Verb wird nie angefasst. Gibt es in der Übersetzung irgendein weibliches Pronomen, bleibt der Absatz
 *   unverändert (dann ist „er“ vermutlich ein männliches Substantiv wie „der Hund“).
 * (entspricht translator/pronouns.py)
 */

private const val NOT_WORD_BEFORE = """(?<![\p{L}\p{N}_])"""
private const val NOT_WORD_AFTER = """(?![\p{L}\p{N}_])"""
private val FEMALE_SOURCE = Regex("""$NOT_WORD_BEFORE(?i:she|her|hers|herself)$NOT_WORD_AFTER""")
private val MALE_SOURCE = Regex("""$NOT_WORD_BEFORE(?i:he|him|his|himself)$NOT_WORD_AFTER""")
// Bei „sein“ ohne Endung unterscheidet nur das folgende Hauptwort das Possessivpronomen vom Verb („sein Haus“, aber „glücklich sein“).
private val MALE_TARGET = Regex(
    """$NOT_WORD_BEFORE(?:(?i:er|ihn|ihm|seine|seinen|seinem|seiner|seines)|(?i:sein)(?=[ \t]+[A-ZÄÖÜ]))$NOT_WORD_AFTER""",
)
private val FEMALE_TARGET = Regex("""$NOT_WORD_BEFORE(?i:sie|ihr|ihre|ihren|ihrem|ihrer|ihres)$NOT_WORD_AFTER""")
private val TO_FEMALE = mapOf(
    "er" to "sie", "ihn" to "sie", "ihm" to "ihr", "sein" to "ihr", "seine" to "ihre", "seinen" to "ihren",
    "seinem" to "ihrem", "seiner" to "ihrer", "seines" to "ihres",
)

const val PRONOUN_HINT = "The text refers to a woman or girl (she, her): use the feminine German pronouns sie and ihr for her, " +
    "never er, ihn, ihm or sein. "

/** Die Prüfung gibt es für Englisch → Deutsch. */
fun pronounsApply(sourceCode: String, targetCode: String): Boolean =
    Languages.normalizeCode(sourceCode).substringBefore('-') == "en" && Languages.normalizeCode(targetCode).substringBefore('-') == "de"

/** Weibliche Pronomen im Original, keine männlichen. */
fun onlyFemale(source: String): Boolean = FEMALE_SOURCE.containsMatchIn(source) && !MALE_SOURCE.containsMatchIn(source)

/** Satz für den Anweisungstext (mit Leerzeichen am Ende) oder leer. */
fun pronounHint(text: String, sourceCode: String, targetCode: String): String =
    if (pronounsApply(sourceCode, targetCode) && onlyFemale(text)) PRONOUN_HINT else ""

private fun matchCase(word: String, replacement: String): String = when {
    word.length > 1 && word.all { it.isUpperCase() } -> replacement.uppercase()
    word.first().isUpperCase() -> replacement.replaceFirstChar { it.uppercase() }
    else -> replacement
}

private fun toFemale(text: String): Pair<String, Int> {
    var count = 0
    val result = MALE_TARGET.replace(text) { match ->
        count++
        matchCase(match.value, TO_FEMALE.getValue(match.value.lowercase()))
    }
    return result to count
}

/**
 * (korrigierte Übersetzung, Anzahl ersetzter Pronomen). Absatzweise, wenn beide Texte gleich viele Absätze haben,
 * sonst über den ganzen Text.
 */
fun fixPronouns(source: String, translation: String, sourceCode: String, targetCode: String): Pair<String, Int> {
    if (!pronounsApply(sourceCode, targetCode)) return translation to 0
    var originals = splitParagraphs(source)
    var translated = splitParagraphs(translation)
    if (originals.size != translated.size) {
        originals = listOf(source)
        translated = listOf(translation)
    }
    var total = 0
    val result = originals.zip(translated).map { (original, text) ->
        if (onlyFemale(original) && MALE_TARGET.containsMatchIn(text) && !FEMALE_TARGET.containsMatchIn(text)) {
            val (fixed, count) = toFemale(text)
            total += count
            fixed
        } else text
    }
    return (if (total > 0) result.joinToString("\n\n") else translation) to total
}

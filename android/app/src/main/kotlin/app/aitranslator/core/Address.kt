package app.aitranslator.core

/**
 * Anrede in deutschen Übersetzungen: „you“ als „du“ oder „Sie“ (Einstellung `address`, Standard „auto“ = das Modell entscheidet).
 *
 * Nur ein Satz im Anweisungstext (TranslateGemma-Prompt je Gesprächszug, sonst im System-Prompt), keine Korrektur danach: Beim Wechsel
 * zwischen „Sie“ und „du“ ändern sich auch die Verbformen („Sie haben“ → „du hast“), ein Ersetzen von Wörtern reicht dafür nicht.
 * Bei englischem Original kommt der Satz nur, wenn der Abschnitt „you/your/yours/yourself/yourselves“ enthält (hält den Prompt klein);
 * bei anderen Ausgangssprachen immer. (entspricht translator/address.py)
 */

const val ADDRESS_AUTO = "auto"
const val ADDRESS_DU = "du"
const val ADDRESS_SIE = "sie"
val ADDRESS_CHOICES = listOf(ADDRESS_AUTO, ADDRESS_DU, ADDRESS_SIE)

private val YOU = Regex("""(?<![\p{L}\p{N}_])(?i:you|your|yours|yourself|yourselves)(?![\p{L}\p{N}_])""")

val ADDRESS_HINTS = mapOf(
    ADDRESS_DU to "Address people with the informal German 'du' (dich, dir, dein; for several people 'ihr', euch, euer), " +
        "never with the formal 'Sie'. ",
    ADDRESS_SIE to "Address people with the formal German 'Sie' (Sie, Ihnen, Ihr, always capitalized), " +
        "never with the informal 'du' or 'ihr'. ",
)

/** Unbekannte oder fehlende Werte → „auto“. */
fun normalizeAddress(value: String?): String = value.orEmpty().trim().lowercase().takeIf { it in ADDRESS_CHOICES } ?: ADDRESS_AUTO

/** Satz für den Anweisungstext (mit Leerzeichen am Ende) oder leer. text = null: ohne Blick auf den Text (System-Prompt). */
fun addressHint(text: String?, sourceCode: String, targetCode: String, address: String): String {
    val chosen = normalizeAddress(address)
    if (chosen == ADDRESS_AUTO || Languages.normalizeCode(targetCode).substringBefore('-') != "de") return ""
    if (text != null && Languages.normalizeCode(sourceCode).substringBefore('-') == "en" && !YOU.containsMatchIn(text)) return ""
    return ADDRESS_HINTS.getValue(chosen)
}

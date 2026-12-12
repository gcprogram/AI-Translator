package app.aitranslator.core

import kotlinx.serialization.Serializable

/** Wo übersetzt wird: LM Studio im Netzwerk oder ein Modell auf dem Gerät (llama.cpp). */
const val BACKEND_LMSTUDIO = "lmstudio"
const val BACKEND_DEVICE = "device"

const val DEFAULT_SERVER_URL = "http://192.168.0.10:1234"

/**
 * Server-Adresse aus der Eingabe: "192.168.0.10:1234", "http://pc:1234/v1" oder "https://server.example" werden zu
 * Schema + Host (+ Port) ohne Schrägstrich und ohne /v1 am Ende (das hängt der Client selbst an).
 */
fun normalizeServerUrl(text: String): String {
    var url = text.trim()
    if (url.isEmpty()) return DEFAULT_SERVER_URL
    if ("://" !in url) url = "http://$url"
    url = url.trimEnd('/')
    for (suffix in listOf("/api/v1", "/v1")) {
        if (url.lowercase().endsWith(suffix)) url = url.dropLast(suffix.length).trimEnd('/')
    }
    return url
}

const val MIN_CHUNK_CHARS = 500
const val MAX_CHUNK_CHARS = 20000
const val DEFAULT_CHUNK_CHARS = 3500

/** {source}/{target} werden beim Senden ersetzt. Wird nur für Nicht-TranslateGemma-Modelle benutzt. */
const val DEFAULT_PROMPT = "Translate the following text from {source} to {target}. " +
    "Output only the translation, without comments. Preserve Markdown formatting."

/** Einstellungen. Unvollständige oder kaputte Werte führen nie zum Absturz, sondern zu Defaults ([sanitized]). */
@Serializable
data class Config(
    val serverUrl: String = DEFAULT_SERVER_URL,
    /** Frühere Fassung: IP und Port getrennt. [sanitized] übernimmt sie in [serverUrl] und leert sie. */
    val ip: String = "",
    val port: String = "",
    val apiKey: String = "",
    /** Eigene Zertifizierungsstelle (PEM-Text, llm-ca.crt des llm-server) für einen Server mit selbst ausgestelltem Zertifikat; leer = Zertifikate des Systems. */
    val caPem: String = "",
    val model: String = "",
    val models: List<String> = emptyList(),
    val langSource: String = "en",
    val langTarget: String = "de",
    val translationPrompt: String = DEFAULT_PROMPT,
    val maxChunkChars: Int = DEFAULT_CHUNK_CHARS,
    val stream: Boolean = true,
    val useContext: Boolean = true,
    /** Englisch → Deutsch: „she“ nie als „er“ (Hinweis im Prompt, sonst Ersetzung). */
    val checkPronouns: Boolean = true,
    /** Anrede im Deutschen: „auto“ (Modell entscheidet), „du“ oder „sie“ (Address.kt). */
    val address: String = ADDRESS_AUTO,
    /** Originalsprache aus dem Dokument erkennen statt der gewählten zu vertrauen. */
    val detectLanguage: Boolean = true,
    val glossaryName: String = DEFAULT_GLOSSARY,
    val backend: String = BACKEND_LMSTUDIO,
    /** Gewählte GGUF-Datei für das Backend auf dem Gerät (Adresse des Dateiwählers) und ihr Anzeigename. */
    val deviceModelUri: String = "",
    val deviceModelName: String = "",
    /** Texterkennung: diese Sprachen kommen infrage (die passende wird an der ersten Seite erkannt). */
    val ocrLanguages: List<String> = listOf("de", "en"),
    /** PDF Seite für Seite prüfen (Seiten mit und ohne Text); sonst gilt: ganzes Dokument Text oder Bild. */
    val ocrMixed: Boolean = false,
    /** Abbildungen aus Scans ausschneiden (höchstens 100 dpi). */
    val ocrKeepImages: Boolean = true,
) {
    val baseUrl: String get() = normalizeServerUrl(serverUrl)
    val isOnDevice: Boolean get() = backend == BACKEND_DEVICE

    /** Modellname des aktiven Backends; daran erkennt die Pipeline TranslateGemma. */
    val activeModel: String get() = if (isOnDevice) deviceModelName else model

    /** Ist alles gewählt, was zum Übersetzen nötig ist (Modell bzw. Modelldatei)? */
    val isConfigured: Boolean get() = if (isOnDevice) deviceModelUri.isNotBlank() else model.isNotBlank()
    val isTranslateGemma: Boolean get() = "translategemma" in activeModel.lowercase()

    /**
     * TranslateGemma über die Chat-Schnittstelle statt mit dem Roh-Prompt: Ollama (Namen mit Tag wie `translategemma:12b` oder `hf.co/...`, auch
     * hinter dem llm-server) wendet das Template selbst an; LM Studio (`google.translategemma-4b-it`) nicht.
     */
    val translateGemmaChat: Boolean get() {
        val m = activeModel.lowercase()
        return isTranslateGemma && !isOnDevice && (":" in m || m.startsWith("hf.co/"))
    }

    fun sanitized(): Config = copy(
        serverUrl = normalizeServerUrl(if (ip.isNotBlank()) "http://${ip.trim()}:${port.trim().ifEmpty { "1234" }}" else serverUrl),
        ip = "",
        port = "",
        caPem = caPem.trim(),
        langSource = Languages.normalizeCode(langSource).ifEmpty { "en" },
        langTarget = Languages.normalizeCode(langTarget).ifEmpty { "de" },
        maxChunkChars = maxChunkChars.coerceIn(MIN_CHUNK_CHARS, MAX_CHUNK_CHARS),
        translationPrompt = translationPrompt.ifBlank { DEFAULT_PROMPT },
        glossaryName = glossaryName.trim().ifEmpty { DEFAULT_GLOSSARY },
        address = normalizeAddress(address),
        backend = if (backend == BACKEND_DEVICE) BACKEND_DEVICE else BACKEND_LMSTUDIO,
        ocrLanguages = ocrLanguages.map { Languages.normalizeCode(it) }.filter { it.isNotEmpty() }.distinct(),
    )

    companion object {
        const val DEFAULT_GLOSSARY = "Standard"
    }
}

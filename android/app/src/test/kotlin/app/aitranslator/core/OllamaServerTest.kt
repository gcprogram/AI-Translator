package app.aitranslator.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** TranslateGemma hinter Ollama (z. B. über den llm-server) und Qwen3.5: Chat statt Roh-Prompt, Nachdenken aus (spiegelt tests/test_ollama_server.py). */
class OllamaServerTest {
    @Test
    fun onlyOllamaStyleNamesUseTheChatInterface() {
        for (model in listOf("translategemma:12b", "hf.co/mradermacher/translategemma-4b-it-GGUF:Q4_K_S"))
            assertTrue(model, Config(model = model).translateGemmaChat)
        for (model in listOf("google.translategemma-4b-it", "qwen3:8b", "OpenVINO/Qwen3.5-9B-int4-ov"))
            assertFalse(model, Config(model = model).translateGemmaChat)
    }

    @Test
    fun messagesHoldTheSameInstructionAsTheRawPrompt() {
        val glossary = mapOf("Potion" to "Trank")
        val context = Context("Where are you?", "Wo bist du?")
        val raw = gemmaPrompt("Are you there?", "en", "de", glossary, context, pronouns = true, address = "du")
        val m = gemmaMessages("Are you there?", "en", "de", glossary, context, pronouns = true, address = "du")
        assertEquals(listOf("user", "assistant", "user"), m.map { it.role })
        assertEquals(
            "<start_of_turn>user\n${m[0].content}<end_of_turn>\n<start_of_turn>model\n${m[1].content}<end_of_turn>\n" +
                "<start_of_turn>user\n${m[2].content}<end_of_turn>\n<start_of_turn>model\n",
            raw,
        )
        assertFalse("<start_of_turn>" in m[2].content)
        assertTrue(m[2].content.endsWith("\n\n\nAre you there?")) // zwei Leerzeilen vor dem Text verlangt das Modell
    }

    @Test
    fun thinkingIsSwitchedOffOnlyForNewQwen() {
        for (model in listOf("OpenVINO/Qwen3.5-9B-int4-ov", "qwen3.5:9b", "qwen4b", "qwen3", "OpenVINO/Qwen3-14B-int4-ov", "qwen3:8b", "qwen14b")) assertTrue(model, thinkingSwitch(model))
        for (model in listOf("qwen3-4b-instruct-2507", "Qwen3-Coder-30B", "translategemma:12b", "google.translategemma-4b-it"))
            assertFalse(model, thinkingSwitch(model))
    }
}

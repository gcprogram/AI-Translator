"""TranslateGemma hinter Ollama (z. B. über den llm-server) und Qwen3.5: Chat statt Roh-Prompt, Nachdenken aus."""
import unittest
from unittest import mock

from translator.chunking import Chunk
from translator.config import Config
from translator.llm_client import Completion, LLMClient, thinking_switch
from translator.pipeline import TranslationPipeline
from translator.prompts import gemma_messages, gemma_prompt


class ChatModeTest(unittest.TestCase):
    def test_only_ollama_style_names_use_the_chat_interface(self):
        for model in ("translategemma:12b", "hf.co/mradermacher/translategemma-4b-it-GGUF:Q4_K_S"):
            self.assertTrue(Config(model=model).sanitize().translategemma_chat, model)
        for model in ("google.translategemma-4b-it", "qwen3:8b", "OpenVINO/Qwen3.5-9B-int4-ov"):
            self.assertFalse(Config(model=model).sanitize().translategemma_chat, model)
        local = Config(model="x", backend="local", local_model="translategemma-4b-it.Q4_K_S.gguf").sanitize()
        self.assertFalse(local.translategemma_chat)

    def test_messages_hold_the_same_instruction_as_the_raw_prompt(self):
        args = ("Are you there?", "en", "de", {"Potion": "Trank"})
        context = ("Where are you?", "Wo bist du?")
        raw = gemma_prompt(*args, context=context, pronouns=True, address="du")
        messages = gemma_messages(*args, context=context, pronouns=True, address="du")
        self.assertEqual([m["role"] for m in messages], ["user", "assistant", "user"])
        self.assertEqual(raw, f"<start_of_turn>user\n{messages[0]['content']}<end_of_turn>\n"
                              f"<start_of_turn>model\n{messages[1]['content']}<end_of_turn>\n"
                              f"<start_of_turn>user\n{messages[2]['content']}<end_of_turn>\n<start_of_turn>model\n")
        self.assertNotIn("<start_of_turn>", messages[2]["content"])
        self.assertTrue(messages[2]["content"].endswith("\n\n\nAre you there?"))  # zwei Leerzeilen vor dem Text verlangt das Modell

    def test_pipeline_uses_chat_for_ollama_and_complete_for_lm_studio(self):
        class Client:
            def __init__(self):
                self.calls = []

            def chat(self, model, messages, **kw):
                self.calls.append(("chat", model, messages))
                return Completion("Kommst du?", "stop")

            def complete(self, model, prompt, **kw):
                self.calls.append(("complete", model, prompt))
                return Completion("Kommst du?", "stop")

        for model, kind in (("translategemma:12b", "chat"), ("google.translategemma-4b-it", "complete")):
            client = Client()
            cfg = Config(model=model, lang_source="en", lang_target="de").sanitize()
            TranslationPipeline(client, cfg).translate_chunk(Chunk(1, "Are you coming?"), {})
            self.assertEqual(client.calls[0][0], kind, model)
        self.assertEqual(client.calls[0][1], "google.translategemma-4b-it")


class ThinkingTest(unittest.TestCase):
    def test_switch_only_for_new_qwen(self):
        for model in ("OpenVINO/Qwen3.5-9B-int4-ov", "qwen3.5:9b", "qwen4b", "qwen3", "OpenVINO/Qwen3-14B-int4-ov", "qwen3:8b", "qwen14b"):
            self.assertTrue(thinking_switch(model), model)
        for model in ("qwen3-4b-instruct-2507", "Qwen3-Coder-30B", "translategemma:12b", "google.translategemma-4b-it"):
            self.assertFalse(thinking_switch(model), model)

    def test_chat_payload_carries_the_switch(self):
        for model, expected in (("OpenVINO/Qwen3.5-9B-int4-ov", {"enable_thinking": False}), ("qwen3:8b", {"enable_thinking": False}), ("translategemma:12b", None)):
            client = LLMClient("http://x")
            with mock.patch.object(client, "_completion", return_value=Completion("ok", "stop")) as completion:
                client.chat(model, [{"role": "user", "content": "hi"}], max_tokens=10)
            payload = completion.call_args.args[1]
            self.assertEqual(payload.get("chat_template_kwargs"), expected, model)


if __name__ == "__main__":
    unittest.main()

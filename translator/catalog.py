"""Modelle, die das Programm selbst herunterlädt (ohne LM Studio). Quelle: Hugging Face, Dateien im GGUF-Format."""
from __future__ import annotations

from dataclasses import dataclass

MB = 1_000_000


@dataclass(frozen=True)
class ModelEntry:
    id: str
    title: str
    note: str
    filename: str
    url: str
    size_bytes: int
    ram_gb: int  # grob: so viel Arbeitsspeicher sollte der Rechner haben

    @property
    def size_text(self) -> str:
        return f"{self.size_bytes / 1e9:.1f} GB"


def _hf(repo: str, filename: str) -> str:
    return f"https://huggingface.co/{repo}/resolve/main/{filename}?download=true"


MODELS: tuple[ModelEntry, ...] = (
    ModelEntry(
        "translategemma-4b", "TranslateGemma 4B",
        "Googles Übersetzungsmodell (55 Sprachen). Läuft auf jedem Rechner, ist schnell und gut genug für die meisten Bücher.",
        "translategemma-4b-it.Q4_K_S.gguf", _hf("mradermacher/translategemma-4b-it-GGUF", "translategemma-4b-it.Q4_K_S.gguf"),
        2378 * MB, 8),
    ModelEntry(
        "translategemma-12b", "TranslateGemma 12B",
        "Dasselbe Modell in groß: übersetzt spürbar besser, braucht aber 16 GB Arbeitsspeicher und ist etwa dreimal langsamer.",
        "translategemma-12b-it.Q4_K_S.gguf", _hf("mradermacher/translategemma-12b-it-GGUF", "translategemma-12b-it.Q4_K_S.gguf"),
        6935 * MB, 16),
)


def entry_for_file(filename: str) -> ModelEntry | None:
    return next((m for m in MODELS if m.filename == filename), None)

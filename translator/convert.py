"""Eine gespeicherte Übersetzung (MD oder TXT, z. B. außerhalb des Programms bearbeitet) in ein anderes Format umwandeln."""
from __future__ import annotations

from pathlib import Path

from .documents import read_document
from .exporters import save_document
from .images import ImageCollector


def convert_file(source: Path | str, target: Path | str, language: str = "de", title: str | None = None) -> list[str]:
    """Liest `source` (Markdown oder Text, Überschriften mit `#`) und schreibt es im Format der Endung von `target`
    (TXT, MD, DOCX, PDF, EPUB). `language` kommt in die Metadaten (EPUB). Bilder aus Markdown (Dateien neben der Datei,
    `data:`, Links) kommen mit, wenn das Zielformat sie kennt. Liefert die Bildverweise, die nicht zu laden waren."""
    images = ImageCollector()
    text = read_document(Path(source), images)
    if not text.strip():
        raise ValueError("Die Datei ist leer oder lässt sich nicht lesen.")
    save_document(text, target, language, title, images=images.images.get)
    return images.failed

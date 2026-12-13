"""Stapelübersetzung: eine Datei oder alle lesbaren Dokumente eines Ordners nacheinander übersetzen und speichern, ohne Eingriff
je Datei. Ordnersuche und Zielplanung wie bei „Ordner umwandeln“ (`convert.py`). Ohne GUI, damit testbar.

Festlegungen (siehe CLAUDE.md, „Stapelübersetzung“):
- Zieldatei „Name (de).docx“ (Zielsprache in Klammern), Format wählbar (TXT/MD/DOCX/PDF/EPUB).
- Ordner: Ziel neben dem Quellordner „Ordner (de)“, Unterordner gespiegelt; eine Datei: Ziel im selben Ordner.
- Vorhandene Zieldateien bleiben ohne `overwrite` stehen; Dateien, deren Name schon auf „(de)“ endet, gelten als Übersetzung.
- Dokumente ohne Text (gescannt) oder schon in der Zielsprache werden mit Hinweis übersprungen (keine OCR-Rückfrage).
- Glossar nur aus der Glossardatei (kein KI-Vorschlag, keine Rückfrage).
- Ein Fehler in einer Datei hält den Lauf nicht an; ist der Server nach allen Wiederholungen nicht erreichbar, endet der Lauf.
"""
from __future__ import annotations

import dataclasses
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .chunking import split_into_chunks
from .config import Config
from .convert import TARGET_EXTENSIONS, find_documents, plan_targets
from .documents import SUPPORTED_EXTENSIONS, read_document
from .exporters import save_document
from .glossary import load_glossary
from .images import ImageCollector
from .langdetect import check_has_text, resolve_source
from .languages import display_name, normalize_code
from .llm_client import LLMError
from .pipeline import Cancelled, TranslationPipeline, is_open_note

MAX_NOTES_PER_FILE = 20  # mehr Hinweise je Datei stehen nur als Zahl im Bericht


class SkipDocument(Exception):
    """Das Dokument wird nicht übersetzt (kein Text, schon in der Zielsprache); der Text ist der Grund für den Bericht."""


@dataclass
class DocumentTranslation:
    text: str
    language: str  # Originalsprache, mit der übersetzt wurde (erkannt oder gewählt)
    images: ImageCollector
    notes: list[str] = field(default_factory=list)


@dataclass
class BatchResult:
    translated: list[tuple[Path, Path]] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    errors: list[tuple[Path, str]] = field(default_factory=list)
    notes: list[tuple[Path, list[str]]] = field(default_factory=list)  # Hinweise je übersetzter Datei
    cancelled: bool = False
    unfinished: Path | None = None  # beim Abbrechen oder Anhalten halb übersetzt, nicht gespeichert
    stopped: str = ""  # Grund, wenn der Lauf vorzeitig endete (Server nicht erreichbar)

    def report(self, source_dir: Path | None = None) -> str:
        """Zusammenfassung: Zahlen, danach Fehler, Hinweise je Datei und Übersprungenes."""
        def name(path: Path) -> str:
            try:
                return str(path.relative_to(source_dir)) if source_dir else str(path)
            except ValueError:
                return str(path)

        end = " – abgebrochen." if self.cancelled else " – angehalten." if self.stopped else "."
        lines = [f"{len(self.translated)} übersetzt, {len(self.skipped)} übersprungen, {len(self.errors)} Fehler" + end]
        if self.stopped:
            lines.append(f"Lauf angehalten: {self.stopped}")
        if self.unfinished is not None:
            lines.append(f"Nicht fertig (nicht gespeichert): {name(self.unfinished)}")
        if self.errors:
            lines += ["", "Fehler:"] + [f"  {name(p)}: {reason}" for p, reason in self.errors]
        if self.notes:
            lines += ["", "Hinweise (bitte prüfen):"]
            for p, notes in self.notes:
                lines.append(f"  {name(p)}:")
                lines += [f"    {n}" for n in notes[:MAX_NOTES_PER_FILE]]
                if len(notes) > MAX_NOTES_PER_FILE:
                    lines.append(f"    … und {len(notes) - MAX_NOTES_PER_FILE} weitere")
        if self.skipped:
            lines += ["", "Übersprungen:"] + [f"  {name(p)}: {reason}" for p, reason in self.skipped]
        return "\n".join(lines)


def language_suffix(language: str) -> str:
    """„ (de)“: hängt an den Dateinamen der Übersetzung."""
    return f" ({normalize_code(language)})"


def is_translation_name(path: Path | str, language: str) -> bool:
    """Endet der Name auf „(de)“, ist die Datei vermutlich eine frühere Übersetzung (liegt das Ziel im Quellordner)."""
    return Path(path).stem.lower().endswith(language_suffix(language).lower())


def default_batch_target(source: Path | str, language: str) -> Path:
    """Zielordner: bei einem Ordner daneben „Ordner (de)“ (nicht darin, ein zweiter Lauf läse sonst die Ergebnisse),
    bei einer Datei derselbe Ordner (die Übersetzung heißt ja anders)."""
    source = Path(source)
    if source.is_dir():
        return source.parent / (source.name + language_suffix(language))
    return source.parent


def plan_batch(source: Path | str, target_dir: Path | str, extension: str, language: str,
               recursive: bool = True) -> list[tuple[Path, Path]]:
    """(Quelle, Ziel) je Dokument. Eine Datei oder alle lesbaren Dokumente eines Ordners (Unterordner gespiegelt)."""
    source, target_dir = Path(source), Path(target_dir)
    extension = "." + extension.lstrip(".").lower()
    suffix = language_suffix(language)
    if source.is_file():
        return [(source, target_dir / (source.stem + suffix + extension))]
    if not source.is_dir():
        raise ValueError(f"Datei oder Ordner nicht gefunden: {source}")
    exclude = target_dir if target_dir.resolve() != source.resolve() else None
    return plan_targets(find_documents(source, recursive, exclude), source, target_dir, extension, suffix)


def translate_document(path: Path | str, config: Config, make_pipeline: Callable[[Config], TranslationPipeline],
                       cancel: threading.Event | None = None,
                       on_chunk: Callable[[int, int], None] | None = None) -> DocumentTranslation:
    """Liest ein Dokument und übersetzt es mit der normalen Pipeline (Spracherkennung, Glossar, Kontext, Prüfen und Reparieren,
    Bilder). Wirft `SkipDocument`, wenn es nichts zu übersetzen gibt. `on_chunk(fertig, gesamt)` nach jedem Abschnitt."""
    images = ImageCollector()
    text = read_document(Path(path), images)
    try:
        check_has_text(text)
    except ValueError:
        raise SkipDocument("kein lesbarer Text (gescannt? → einzeln mit Texterkennung übersetzen)") from None
    try:
        source = resolve_source(text, config.lang_source, config.lang_target, config.detect_language)
    except ValueError:
        raise SkipDocument(f"schon in der Zielsprache ({display_name(config.lang_target)})") from None
    config = dataclasses.replace(config, lang_source=source)
    chunks = split_into_chunks(text, config.max_chunk_chars)
    pipeline = make_pipeline(config)
    glossary = load_glossary(pipeline.glossary_path)
    # Mit Streaming wirkt Abbrechen auch mitten im Abschnitt (angezeigt wird hier nichts)
    on_delta = (lambda _chunk, _delta: None) if config.stream and cancel is not None else None
    parts, notes = [], []
    for done, result in enumerate(pipeline.translate(chunks, glossary, cancel, on_delta), start=1):
        parts.append(result.translation)
        notes += [f"Abschnitt {result.index}: {w}" for w in result.warnings if is_open_note(w)]
        if on_chunk is not None:
            on_chunk(done, len(chunks))
    if images.failed:
        notes.append(f"{len(images.failed)} Bild(er) aus dem Original nicht ladbar, fehlen")
    return DocumentTranslation("\n\n".join(parts), source, images, notes)


def batch_translate(source: Path | str, target_dir: Path | str, extension: str, config: Config,
                    make_pipeline: Callable[[Config], TranslationPipeline], recursive: bool = True, overwrite: bool = False,
                    cancel: threading.Event | None = None,
                    on_progress: Callable[[int, int, Path], None] | None = None,
                    on_chunk: Callable[[int, int], None] | None = None,
                    translate: Callable[..., DocumentTranslation] = translate_document) -> BatchResult:
    """Übersetzt eine Datei oder alle lesbaren Dokumente eines Ordners und speichert jede Übersetzung im Format `extension`.
    `on_progress(nr, anzahl, datei)` vor jeder Datei (nr ab 0) und am Ende (nr = anzahl). `cancel` beendet den Lauf (auch mitten
    in einer Datei, die dann nicht gespeichert wird). Ein Fehler in einer Datei hält den Lauf nicht an, ein nicht erreichbarer
    Server schon (sonst warteten alle übrigen Dateien die Wiederholungen ab)."""
    source, target_dir = Path(source), Path(target_dir)
    extension = "." + extension.lstrip(".").lower()
    if extension not in TARGET_EXTENSIONS:
        raise ValueError(f"Zielformat {extension} wird nicht unterstützt.")
    if source.is_file() and source.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Dateityp {source.suffix} wird nicht unterstützt.")
    plan = plan_batch(source, target_dir, extension, config.lang_target, recursive)
    result = BatchResult()
    for index, (path, target) in enumerate(plan):
        if cancel is not None and cancel.is_set():
            result.cancelled = True
            break
        if on_progress is not None:
            on_progress(index, len(plan), path)
        if source.is_dir() and is_translation_name(path, config.lang_target):
            result.skipped.append((path, "ist schon eine Übersetzung (Name endet auf "
                                         f"„{language_suffix(config.lang_target).strip()}“)"))
            continue
        if target.resolve() == path.resolve():
            result.skipped.append((path, "Quelle und Ziel sind dieselbe Datei"))
            continue
        if target.exists() and not overwrite:
            result.skipped.append((path, "Zieldatei vorhanden"))
            continue
        try:
            doc = translate(path, config, make_pipeline, cancel, on_chunk)
            target.parent.mkdir(parents=True, exist_ok=True)
            save_document(doc.text, target, config.lang_target, title=path.stem, images=doc.images.images.get)
        except Cancelled:
            result.cancelled = True
            result.unfinished = path
            break
        except SkipDocument as skip:
            result.skipped.append((path, str(skip)))
            continue
        except LLMError as exc:
            result.errors.append((path, str(exc) or type(exc).__name__))
            if exc.transient:  # Server weg: die übrigen Dateien hätten dasselbe Schicksal
                result.stopped = "Server nicht erreichbar"
                break
            continue
        except Exception as exc:  # jede Datei für sich: ein kaputtes PDF hält die übrigen nicht auf
            result.errors.append((path, str(exc) or type(exc).__name__))
            continue
        result.translated.append((path, target))
        if doc.notes:
            result.notes.append((path, doc.notes))
    if on_progress is not None and not result.cancelled and not result.stopped:
        on_progress(len(plan), len(plan), source)
    return result

"""Dokumente in ein anderes Format umwandeln: eine Datei (z. B. eine gespeicherte, außerhalb bearbeitete Übersetzung) oder
alle lesbaren Dokumente eines Ordners."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .documents import SUPPORTED_EXTENSIONS, read_document
from .exporters import save_document
from .images import ImageCollector

TARGET_EXTENSIONS = (".txt", ".md", ".docx", ".pdf", ".epub")


def convert_file(source: Path | str, target: Path | str, language: str = "de", title: str | None = None) -> list[str]:
    """Liest `source` (Markdown oder Text mit `#`-Überschriften, aber auch PDF, DOCX, EPUB, HTML) und schreibt es im Format
    der Endung von `target` (TXT, MD, DOCX, PDF, EPUB). `language` kommt in die Metadaten (EPUB). Bilder (Dateien neben der
    Datei, `data:`, bei MD/EPUB/DOCX auch Links) kommen mit, wenn das Zielformat sie kennt. Liefert die Bildverweise, die nicht
    zu laden waren."""
    images = ImageCollector()
    text = read_document(Path(source), images)
    if not text.strip():
        raise ValueError("Die Datei ist leer oder enthält keinen Text (gescannt? → Texterkennung).")
    save_document(text, target, language, title, images=images.images.get)
    return images.failed


# --- Ganzer Ordner -----------------------------------------------------------------------------

@dataclass
class FolderResult:
    converted: list[tuple[Path, Path]] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)  # (Quelle, Grund): Ziel vorhanden, Quelle = Ziel
    errors: list[tuple[Path, str]] = field(default_factory=list)
    missing_images: list[tuple[Path, list[str]]] = field(default_factory=list)
    cancelled: bool = False

    def report(self, source_dir: Path | None = None) -> str:
        """Zusammenfassung für den Benutzer: Zahlen, danach Fehler, fehlende Bilder und Übersprungenes je Datei."""
        def name(path: Path) -> str:
            try:
                return str(path.relative_to(source_dir)) if source_dir else str(path)
            except ValueError:
                return str(path)

        lines = [f"{len(self.converted)} umgewandelt, {len(self.skipped)} übersprungen, {len(self.errors)} Fehler"
                 + (" – abgebrochen." if self.cancelled else ".")]
        if self.errors:
            lines += ["", "Fehler:"] + [f"  {name(p)}: {reason}" for p, reason in self.errors]
        if self.missing_images:
            lines += ["", "Nicht gefundene Bilder:"]
            for p, sources in self.missing_images:
                lines.append(f"  {name(p)}: {len(sources)} Bild(er)")
                lines += [f"    {s}" for s in sources[:20]]
                if len(sources) > 20:
                    lines.append(f"    … und {len(sources) - 20} weitere")
        if self.skipped:
            lines += ["", "Übersprungen:"] + [f"  {name(p)}: {reason}" for p, reason in self.skipped]
        return "\n".join(lines)


def default_target_folder(source_dir: Path | str, extension: str) -> Path:
    """Vorschlag für den Zielordner: neben dem Quellordner, z. B. „Bücher (DOCX)“. Nicht im Quellordner, damit ein erneuter
    Lauf die Ergebnisse nicht wieder einliest."""
    source_dir = Path(source_dir)
    return source_dir.parent / f"{source_dir.name} ({extension.lstrip('.').upper()})"


def find_documents(source_dir: Path | str, recursive: bool = True, exclude: Path | str | None = None) -> list[Path]:
    """Alle lesbaren Dokumente (MD/TXT/PDF/DOCX/EPUB/HTML) im Ordner, sortiert. Ausgelassen werden versteckte Dateien und
    Ordner (Punkt am Anfang), Word-Sperrdateien (`~$…`) und alles unter `exclude` (der Zielordner, falls er darin liegt)."""
    source_dir = Path(source_dir)
    exclude = Path(exclude).resolve() if exclude is not None else None
    pattern = "**/*" if recursive else "*"
    found = []
    for path in source_dir.glob(pattern):
        relative = path.relative_to(source_dir)
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        if any(part.startswith(".") for part in relative.parts) or path.name.startswith("~$"):
            continue
        if exclude is not None and path.resolve().is_relative_to(exclude):
            continue
        found.append(path)
    return sorted(found, key=lambda p: [part.lower() for part in p.relative_to(source_dir).parts])


def plan_targets(files: list[Path], source_dir: Path | str, target_dir: Path | str, extension: str,
                 suffix: str = "") -> list[tuple[Path, Path]]:
    """Zieldatei je Quelle, Unterordner gespiegelt. Ergäben zwei Quellen dieselbe Zieldatei („a.md“ und „a.html“), bekommt die
    spätere die alte Endung in den Namen: „a (html).docx“. `suffix` kommt hinter den Namen (Übersetzung: „a (de).docx“)."""
    source_dir, target_dir = Path(source_dir), Path(target_dir)
    extension = "." + extension.lstrip(".").lower()
    taken: set[str] = set()
    plan = []
    for source in files:
        folder = target_dir / source.parent.relative_to(source_dir)
        target = folder / (source.stem + suffix + extension)
        if str(target).lower() in taken:
            target = folder / f"{source.stem} ({source.suffix.lstrip('.').lower()}){suffix}{extension}"
        taken.add(str(target).lower())
        plan.append((source, target))
    return plan


def convert_folder(source_dir: Path | str, target_dir: Path | str, extension: str, recursive: bool = True, overwrite: bool = False,
                   language: str = "de", on_progress: Callable[[int, int, Path], None] | None = None,
                   cancelled: Callable[[], bool] | None = None, convert: Callable[..., list[str]] = convert_file) -> FolderResult:
    """Wandelt alle lesbaren Dokumente in `source_dir` (mit `recursive` auch in Unterordnern, Aufbau wird gespiegelt) in das Format
    `extension` um und schreibt sie nach `target_dir`. Vorhandene Zieldateien bleiben ohne `overwrite` unangetastet.
    `on_progress(nr, anzahl, datei)` kommt vor jeder Datei (nr ab 0) und am Ende (nr = anzahl); `cancelled()` wird vor jeder Datei
    gefragt (eine laufende Datei wird fertig umgewandelt). Ein Fehler in einer Datei hält den Lauf nicht an."""
    source_dir, target_dir = Path(source_dir), Path(target_dir)
    extension = "." + extension.lstrip(".").lower()
    if extension not in TARGET_EXTENSIONS:
        raise ValueError(f"Zielformat {extension} wird nicht unterstützt.")
    if not source_dir.is_dir():
        raise ValueError(f"Ordner nicht gefunden: {source_dir}")
    exclude = target_dir if target_dir.resolve() != source_dir.resolve() else None
    plan = plan_targets(find_documents(source_dir, recursive, exclude), source_dir, target_dir, extension)
    result = FolderResult()
    for index, (source, target) in enumerate(plan):
        if cancelled is not None and cancelled():
            result.cancelled = True
            break
        if on_progress is not None:
            on_progress(index, len(plan), source)
        if target.resolve() == source.resolve():
            result.skipped.append((source, "Quelle und Ziel sind dieselbe Datei"))
            continue
        if target.exists() and not overwrite:
            result.skipped.append((source, "Zieldatei vorhanden"))
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            failed = convert(source, target, language)
        except Exception as exc:  # jede Datei für sich: ein kaputtes PDF hält die übrigen nicht auf
            result.errors.append((source, str(exc) or type(exc).__name__))
            continue
        result.converted.append((source, target))
        if failed:
            result.missing_images.append((source, list(failed)))
    if on_progress is not None and not result.cancelled:
        on_progress(len(plan), len(plan), source_dir)
    return result

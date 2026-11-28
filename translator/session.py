"""Sicherungsdatei einer Übersetzung (gleiches Format wie die Android-Apps).

Eine ZIP-Datei mit `session.json` (Abschnitte, offene Abschnitte, Sprachen, Glossar) und `images/<Nummer>.<Endung>`.
So lässt sich eine Übersetzung vom Handy am PC fortsetzen und umgekehrt.
"""
from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .chunking import Chunk
from .images import ImageAsset, extension_for_mime, mime_for_extension

SESSION_FORMAT = "ai-translator-session"
SESSION_VERSION = 1
SESSION_FILE_SUFFIX = ".aitrans.zip"
_SESSION_ENTRY = "session.json"
_IMAGE_DIR = "images/"
_MAX_ENTRY_BYTES = 300 * 1024 * 1024


class SessionFileError(ValueError):
    """Fremde, beschädigte oder zu neue Sicherungsdatei (Text ist für den Benutzer bestimmt)."""


@dataclass
class SessionSection:
    index: int
    source: str
    translation: str
    warnings: list[str] = field(default_factory=list)


@dataclass
class SessionData:
    document_name: str = ""
    lang_source: str = "en"
    lang_target: str = "de"
    total: int = 0
    glossary: str = ""
    sections: list[SessionSection] = field(default_factory=list)
    pending: list[Chunk] = field(default_factory=list)
    images: dict[int, ImageAsset] = field(default_factory=dict)


def write_session(path: str | Path, data: SessionData) -> None:
    document = {
        "format": SESSION_FORMAT, "version": SESSION_VERSION,
        "documentName": data.document_name, "langSource": data.lang_source, "langTarget": data.lang_target,
        "total": data.total, "glossary": data.glossary,
        "sections": [{"index": s.index, "source": s.source, "translation": s.translation, "warnings": list(s.warnings)}
                     for s in data.sections],
        "pending": [{"index": c.index, "text": c.text} for c in data.pending],
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(_SESSION_ENTRY, json.dumps(document, ensure_ascii=False))
        for image_id, asset in data.images.items():
            archive.writestr(f"{_IMAGE_DIR}{image_id}.{extension_for_mime(asset.mime)}", asset.data)


def read_session(path: str | Path) -> SessionData:
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise SessionFileError("Das ist keine Sicherungsdatei einer Übersetzung.") from exc
    with archive:
        if _SESSION_ENTRY not in archive.namelist():
            raise SessionFileError("Das ist keine Sicherungsdatei einer Übersetzung.")
        if any(info.file_size > _MAX_ENTRY_BYTES for info in archive.infolist()):
            raise SessionFileError("Die Datei ist zu groß.")
        try:
            root = json.loads(archive.read(_SESSION_ENTRY).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise SessionFileError("Die Sicherungsdatei ist beschädigt.") from exc
        if not isinstance(root, dict) or root.get("format") != SESSION_FORMAT:
            raise SessionFileError("Das ist keine Sicherungsdatei einer Übersetzung.")
        if int(root.get("version") or 0) > SESSION_VERSION:
            raise SessionFileError("Die Sicherungsdatei stammt aus einer neueren Version. Bitte das Programm aktualisieren.")
        try:
            images: dict[int, ImageAsset] = {}
            for name in archive.namelist():
                if name.startswith(_IMAGE_DIR) and not name.endswith("/"):
                    stem, _, extension = name[len(_IMAGE_DIR):].rpartition(".")
                    if stem.isdigit():
                        images[int(stem)] = ImageAsset(archive.read(name), mime_for_extension(extension))
            return SessionData(
                document_name=str(root.get("documentName") or ""), lang_source=str(root.get("langSource") or "en"),
                lang_target=str(root.get("langTarget") or "de"), total=int(root.get("total") or 0),
                glossary=str(root.get("glossary") or ""),
                sections=[SessionSection(int(s["index"]), str(s["source"]), str(s["translation"]), [str(w) for w in s.get("warnings", [])])
                          for s in root.get("sections", [])],
                pending=[Chunk(int(c["index"]), str(c["text"])) for c in root.get("pending", [])],
                images=images,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise SessionFileError("Die Sicherungsdatei ist beschädigt.") from exc

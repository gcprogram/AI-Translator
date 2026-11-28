"""Datei-Download mit Fortschritt, Abbruch und Fortsetzen (Range). Geschrieben wird in `<Ziel>.part`, erst die vollständige
Datei bekommt ihren Namen: ein abgebrochener Download hinterlässt nie eine halbe Modelldatei unter dem echten Namen."""
from __future__ import annotations

import shutil
import threading
from pathlib import Path
from typing import Callable

import requests

CHUNK = 1024 * 256
RESERVE_BYTES = 500_000_000  # so viel soll nach dem Download noch frei sein


class DownloadCancelled(Exception):
    pass


class DownloadError(Exception):
    """Text ist für den Benutzer bestimmt."""


def check_free_space(directory: Path, needed: int) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(directory).free
    if free < needed + RESERVE_BYTES:
        raise DownloadError(f"Zu wenig Speicherplatz: {needed / 1e9:.1f} GB nötig, {free / 1e9:.1f} GB frei auf {directory.anchor or directory}.")


def download_file(url: str, dest: Path | str, size_hint: int = 0,
                  on_progress: Callable[[int, int], None] | None = None,
                  cancel: threading.Event | None = None) -> Path:
    """Lädt `url` nach `dest`. `size_hint` (ungefähre Größe, 0 = unbekannt) dient nur der Fortschrittsanzeige; geprüft wird die
    fertige Datei gegen die Größe, die der Server meldet. Gibt `dest` zurück."""
    dest = Path(dest)
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    done = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": "AI-Translator"}
    if done:
        headers["Range"] = f"bytes={done}-"
    try:
        with requests.get(url, headers=headers, stream=True, timeout=(15, 60)) as response:
            if response.status_code == 416:  # Teildatei ist schon alles (oder größer): neu anfangen
                part.unlink(missing_ok=True)
                return download_file(url, dest, size_hint, on_progress, cancel)
            if response.status_code not in (200, 206):
                raise DownloadError(f"Download fehlgeschlagen ({response.status_code}): {url}")
            if response.status_code == 200 and done:  # Server kennt Range nicht: von vorn
                done = 0
            length = int(response.headers.get("Content-Length") or 0)
            server_total = done + length if length else 0
            total = server_total or size_hint
            with part.open("ab" if done else "wb") as out:
                for block in response.iter_content(CHUNK):
                    if cancel is not None and cancel.is_set():
                        raise DownloadCancelled()
                    out.write(block)
                    done += len(block)
                    if on_progress is not None:
                        on_progress(done, total)
    except requests.RequestException as exc:
        raise DownloadError(f"Verbindung abgebrochen: {exc}. „Laden“ setzt den Download fort.") from exc
    size = part.stat().st_size
    if server_total and size != server_total:
        part.unlink(missing_ok=True)
        raise DownloadError(f"Die Datei ist unvollständig ({size} statt {server_total} Bytes). Bitte erneut laden.")
    part.replace(dest)
    return dest

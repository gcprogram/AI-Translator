"""Lokale Modelle ohne LM Studio: das Programm `llama-server` (llama.cpp) wird einmalig heruntergeladen und als Unterprozess
gestartet. Er spricht dieselbe OpenAI-kompatible Schnittstelle wie LM Studio, deshalb bleibt `llm_client.py` unverändert.
Modelle liegen im Ordner `models/`, das Programm in `engine/` (beide neben der Exe bzw. im Projektordner)."""
from __future__ import annotations

import logging
import os
import platform
import shutil
import socket
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable

import requests

from .config import APP_DIR
from .downloader import DownloadError, check_free_space, download_file

log = logging.getLogger(__name__)

MODELS_DIR = APP_DIR / "models"
ENGINE_DIR = APP_DIR / "engine"
RELEASES_URL = "https://api.github.com/repos/ggml-org/llama.cpp/releases"
SERVER_NAME = "llama-server.exe" if os.name == "nt" else "llama-server"
CONTEXT_TOKENS = 8192  # TranslateGemma: Kontext ca. 8192 Token (siehe MAX_OUTPUT_TOKENS in pipeline.py)
START_TIMEOUT = 300.0  # Sekunden; ein 12B-Modell von einer langsamen Platte braucht eine Weile


# --- Modelle auf der Platte ----------------------------------------------------------------------

def local_models(models_dir: Path | None = None) -> list[str]:
    """Dateinamen der heruntergeladenen GGUF-Modelle (ohne halbe Downloads und ohne Bildprojektoren)."""
    directory = models_dir or MODELS_DIR
    if not directory.is_dir():
        return []
    return sorted(p.name for p in directory.glob("*.gguf") if "mmproj" not in p.name.lower())


def model_path(filename: str, models_dir: Path | None = None) -> Path:
    return (models_dir or MODELS_DIR) / filename


# --- Programm llama-server -------------------------------------------------------------------------

def engine_exe(engine_dir: Path | None = None) -> Path | None:
    directory = engine_dir or ENGINE_DIR
    if not directory.is_dir():
        return None
    return next(iter(sorted(directory.rglob(SERVER_NAME))), None)


def asset_suffix() -> str:
    """Endung des passenden Windows-Pakets (CPU-Fassung: läuft überall, keine Treiber nötig)."""
    machine = platform.machine().lower()
    return "bin-win-cpu-arm64.zip" if machine in ("arm64", "aarch64") else "bin-win-cpu-x64.zip"


def pick_release_asset(releases: list[dict], suffix: str | None = None) -> tuple[str, str, int]:
    """Aus der Liste der Veröffentlichungen (neueste zuerst) das erste Paket mit passender Endung: (Name, URL, Größe)."""
    suffix = suffix or asset_suffix()
    for release in releases:
        for asset in release.get("assets", []):
            name = asset.get("name", "")
            if name.startswith("llama-") and name.endswith(suffix):
                return name, asset["browser_download_url"], int(asset.get("size") or 0)
    raise DownloadError("Auf GitHub wurde kein passendes llama-server-Paket gefunden.")


def safe_extract(archive: Path, target: Path) -> None:
    """Entpackt ZIP nach `target`; Einträge mit „..“ oder absolutem Pfad werden abgelehnt."""
    root = target.resolve()
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            destination = (target / info.filename).resolve()
            if root != destination and root not in destination.parents:
                raise DownloadError(f"Ungültiger Eintrag im Archiv: {info.filename}")
        zf.extractall(target)


def install_engine(on_progress: Callable[[int, int], None] | None = None, cancel: threading.Event | None = None,
                   engine_dir: Path | None = None, releases_url: str = RELEASES_URL) -> Path:
    """Lädt llama-server (ca. 25 MB) von GitHub, entpackt ihn nach `engine/` und gibt den Pfad der Programmdatei zurück."""
    directory = engine_dir or ENGINE_DIR
    try:
        response = requests.get(releases_url, params={"per_page": 15}, headers={"User-Agent": "AI-Translator"}, timeout=30)
        response.raise_for_status()
        name, url, size = pick_release_asset(response.json())
    except (requests.RequestException, ValueError) as exc:
        raise DownloadError(f"Die Liste der llama.cpp-Pakete ließ sich nicht laden: {exc}") from exc
    check_free_space(directory, size * 3)
    archive = download_file(url, directory / name, size, on_progress, cancel)
    try:
        safe_extract(archive, directory)
    finally:
        archive.unlink(missing_ok=True)
    exe = engine_exe(directory)
    if exe is None:
        shutil.rmtree(directory, ignore_errors=True)
        raise DownloadError(f"{SERVER_NAME} fehlt im heruntergeladenen Paket.")
    return exe


# --- Der Unterprozess -----------------------------------------------------------------------------------------

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def server_command(exe: Path | str, model: Path | str, port: int, threads: int | None = None, context: int = CONTEXT_TOKENS) -> list[str]:
    """Aufruf von llama-server: nur lokal erreichbar, ein Platz (-np 1, sonst teilt er den Kontext auf), ohne Web-Oberfläche."""
    threads = threads or max(2, (os.cpu_count() or 4) // 2)
    return [str(exe), "-m", str(model), "--host", "127.0.0.1", "--port", str(port), "-c", str(context),
            "-np", "1", "-t", str(threads), "--no-webui"]


class LocalServer:
    """Startet llama-server bei Bedarf und hält ihn, bis das Programm endet oder ein anderes Modell gewählt wird."""

    def __init__(self, log_path: Path | None = None):
        self.process: subprocess.Popen | None = None
        self.model: str = ""
        self.url: str = ""
        self.log_path = log_path
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def ensure(self, exe: Path | str, model: Path | str, cancel: threading.Event | None = None,
               on_status: Callable[[str], None] | None = None, command: list[str] | None = None, port: int | None = None,
               timeout: float = START_TIMEOUT) -> str:
        """Gibt die Adresse des laufenden Servers für `model` zurück (startet ihn, wenn nötig). `command`/`port` nur für Tests."""
        with self._lock:
            name = Path(model).name
            if self.running and self.model == name:
                return self.url
            self._stop()
            port = port or free_port()
            self.url = f"http://127.0.0.1:{port}"
            self.model = name
            if on_status is not None:
                on_status(f"Lade Modell {name}…")
            log_file = open(self.log_path, "ab") if self.log_path else subprocess.DEVNULL
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            self.process = subprocess.Popen(command or server_command(exe, model, port), stdout=log_file, stderr=subprocess.STDOUT,
                                            stdin=subprocess.DEVNULL, creationflags=flags)
            try:
                self._wait_until_ready(cancel, timeout)
            except BaseException:
                self._stop()
                raise
            return self.url

    def _wait_until_ready(self, cancel: threading.Event | None, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cancel is not None and cancel.is_set():
                raise DownloadError("Abgebrochen.")
            if self.process is None or self.process.poll() is not None:
                raise DownloadError("llama-server wurde beendet, bevor das Modell geladen war. Mehr steht in llama-server.log.")
            try:
                with requests.get(f"{self.url}/health", timeout=2) as response:
                    if response.status_code == 200:
                        return
            except requests.RequestException:
                pass
            time.sleep(0.5)
        raise DownloadError("Das Modell wurde nicht rechtzeitig geladen (zu wenig Arbeitsspeicher?).")

    def stop(self) -> None:
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        process, self.process = self.process, None
        self.model, self.url = "", ""
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

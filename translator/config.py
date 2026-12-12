"""Konfiguration. Defekte oder unvollständige config.json führt nie zum Absturz, sondern zu Defaults."""
from __future__ import annotations

import json
import logging
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .address import ADDRESS_AUTO, normalize_address
from .languages import normalize_code

log = logging.getLogger(__name__)

# Als Exe (PyInstaller) liegt __file__ in einem Temp-Ordner, der beim Beenden verschwindet: Einstellungen und Glossar neben die Exe
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
CONFIG_PATH = APP_DIR / "config.json"

# {source}/{target} werden beim Senden ersetzt. Wird nur für Nicht-TranslateGemma-Modelle benutzt.
DEFAULT_PROMPT = (
    "Translate the following text from {source} to {target}. "
    "Output only the translation, without comments. Preserve Markdown formatting."
)

DEFAULT_SERVER_URL = "http://127.0.0.1:1234"
BACKEND_SERVER = "server"  # LM Studio oder ein anderer OpenAI-kompatibler Server im Netz
BACKEND_LOCAL = "local"  # Modell aus dem Ordner models/, ausgeführt von llama-server (translator/engine.py)

MIN_CHUNK_CHARS = 500
MAX_CHUNK_CHARS = 20000


def normalize_server_url(text: str) -> str:
    """Server-Adresse aus der Eingabe: "192.168.0.10:1234", "http://pc:1234/v1" oder "https://server.example" werden zu
    Schema + Host (+ Port) ohne Schrägstrich und ohne /v1 am Ende (das hängt der Client selbst an)."""
    url = str(text or "").strip()
    if not url:
        return DEFAULT_SERVER_URL
    if "://" not in url:
        url = "http://" + url
    url = url.rstrip("/")
    for suffix in ("/api/v1", "/v1"):
        if url.lower().endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
    return url


@dataclass
class Config:
    server_url: str = DEFAULT_SERVER_URL
    api_key: str = ""
    # Eigene Zertifizierungsstelle (PEM-Datei) für einen Server mit selbst ausgestelltem Zertifikat (z. B. llm-server: llm-ca.crt).
    # Leer = die Zertifikate des Systems. Mit Datei gilt nur diese CA, und nur für diesen Server.
    ca_cert: str = ""
    model: str = ""
    models: list[str] = field(default_factory=list)
    backend: str = BACKEND_SERVER
    local_model: str = ""  # Dateiname im Ordner models/ (bei backend == "local")
    lang_source: str = "en"
    lang_target: str = "de"
    translation_prompt: str = DEFAULT_PROMPT
    max_chunk_chars: int = 3500
    stream: bool = True  # Übersetzung beim Entstehen anzeigen
    use_context: bool = True  # Vorgängerabschnitt (Original + Übersetzung) als Kontext mitsenden
    detect_language: bool = True  # Originalsprache aus dem Text erkennen statt der gewählten zu vertrauen
    check_pronouns: bool = True  # Englisch → Deutsch: „she“ nie als „er“ (Hinweis im Prompt, sonst Ersetzung)
    address: str = ADDRESS_AUTO  # Anrede im Deutschen: „auto“ (Modell entscheidet), „du“ oder „sie“ (address.py)
    glossary_path: str = ""  # leer = dictionary.txt im Programmordner
    ocr_languages: list[str] = field(default_factory=lambda: ["de", "en"])  # Texterkennung: diese Sprachen kommen infrage
    ocr_mixed: bool = False  # PDF Seite für Seite prüfen (Seiten mit und ohne Text); sonst ganzes Dokument Text oder Bild
    ocr_keep_images: bool = True  # Abbildungen aus Scans ausschneiden (höchstens 100 dpi)

    @property
    def base_url(self) -> str:
        return normalize_server_url(self.server_url)

    @property
    def is_local(self) -> bool:
        return self.backend == BACKEND_LOCAL

    @property
    def active_model(self) -> str:
        """Modellname des aktiven Backends; daran erkennt die Pipeline TranslateGemma."""
        return self.local_model if self.is_local else self.model

    @property
    def is_translategemma(self) -> bool:
        return "translategemma" in self.active_model.lower()

    @property
    def translategemma_chat(self) -> bool:
        """TranslateGemma über die Chat-Schnittstelle statt mit dem Roh-Prompt: Ollama (Namen mit Tag wie `translategemma:12b`
        oder `hf.co/...`, auch hinter dem llm-server) wendet das Template selbst an; LM Studio (`google.translategemma-4b-it`) nicht."""
        model = self.active_model.lower()
        return self.is_translategemma and not self.is_local and (":" in model or model.startswith("hf.co/"))

    def sanitize(self) -> "Config":
        self.server_url = normalize_server_url(self.server_url)
        self.backend = BACKEND_LOCAL if self.backend == BACKEND_LOCAL else BACKEND_SERVER
        self.local_model = str(self.local_model or "").strip()
        self.ca_cert = str(self.ca_cert or "").strip()
        self.lang_source = normalize_code(str(self.lang_source)) or "en"
        self.lang_target = normalize_code(str(self.lang_target)) or "de"
        try:
            chars = int(self.max_chunk_chars)
        except (TypeError, ValueError):
            chars = 3500
        self.max_chunk_chars = max(MIN_CHUNK_CHARS, min(MAX_CHUNK_CHARS, chars))
        self.stream = bool(self.stream)
        self.use_context = bool(self.use_context)
        self.check_pronouns = bool(self.check_pronouns)
        self.address = normalize_address(self.address)
        self.detect_language = bool(self.detect_language)
        self.glossary_path = str(self.glossary_path or "").strip()
        if not isinstance(self.ocr_languages, list):
            self.ocr_languages = ["de", "en"]
        self.ocr_languages = [normalize_code(str(c)) for c in self.ocr_languages if str(c).strip()]
        self.ocr_mixed = bool(self.ocr_mixed)
        self.ocr_keep_images = bool(self.ocr_keep_images)
        if not isinstance(self.models, list):
            self.models = []
        if not str(self.translation_prompt).strip():
            self.translation_prompt = DEFAULT_PROMPT
        return self

    @classmethod
    def load(cls, path: Path | str = CONFIG_PATH) -> "Config":
        path = Path(path)
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Wurzelelement ist kein Objekt")
        except (OSError, ValueError) as exc:
            log.error("Konfiguration %s nicht lesbar (%s) - verwende Defaults.", path, exc)
            return cls()
        if "server_url" not in data and ("ip" in data or "port" in data):  # frühere Fassung: IP und Port getrennt
            data["server_url"] = f"http://{str(data.get('ip') or '127.0.0.1').strip()}:{str(data.get('port') or '1234').strip()}"
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known}).sanitize()

    def save(self, path: Path | str = CONFIG_PATH) -> None:
        self.sanitize()
        Path(path).write_text(json.dumps(asdict(self), indent=4, ensure_ascii=False), encoding="utf-8")

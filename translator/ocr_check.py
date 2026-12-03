"""Prüfschritt nach der Texterkennung: unbekannte Wörter finden, Qualität schätzen, eine Textstelle auf der Seite wiederfinden.
Reine Logik (ohne GUI), Gegenstück in Kotlin: `core/OcrCheck.kt`.

Wörterlisten: FrequencyWords (Häufigkeitslisten aus Untertiteln, Inhalt CC-BY-SA 4.0), volle Liste je Sprache, nur Wörter, die
mindestens dreimal vorkommen (die seltenen sind oft Tippfehler). Deutsche Komposita werden zerlegt („Agentur|dienstleistungen“),
Glossarbegriffe und das eigene Wörterbuch („Ins Wörterbuch“) zählen als bekannt. Für Japanisch, Chinesisch und Koreanisch gibt
es keine Liste: dort wird nichts markiert und keine Qualität geschätzt."""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

from .config import APP_DIR

WORDS_URL = "https://raw.githubusercontent.com/hermitdave/FrequencyWords/master/content/2018/{code}/{code}_full.txt"
WORD_LIST_SIZES = {"de": 17_479_451, "en": 19_977_552, "fr": 10_161_151, "es": 14_547_688}  # Größe der Rohdatei (Fortschritt)
MIN_COUNT = 3
USER_WORDS_PATH = APP_DIR / "ocr_woerter.txt"

_TOKEN = re.compile(r"[^\W_](?:[\w'’\-]*[^\W_])?")
_LETTERS = re.compile(r"^[^\W\d_]+$")
_DIGITS = re.compile(r"^\d+$")
_NUMBER_SUFFIX = re.compile(r"^\d+[a-zäöüß]{1,2}$")   # 2er, 3d, 1st
_URLISH = re.compile(r"(?:://|www\.|@|\.(?:de|com|org|net|at|ch)\b)", re.IGNORECASE)
SINGLE_LETTERS = frozenset("aàáeéiíoóuúyI")  # Einbuchstabenwörter (a, à, y, o, e, u, I); andere einzelne Buchstaben sind meist Lesefehler
_APOSTROPHE = re.compile(r"['’](?:s|n|t|re|ll|ve|d|m)$", re.IGNORECASE)


def words_path(code: str, tessdata: Path) -> Path:
    return tessdata / f"words_{code}.txt"


def has_word_list(code: str) -> bool:
    return code in WORD_LIST_SIZES


def filter_word_list(raw_lines: Iterable[str], min_count: int = MIN_COUNT) -> list[str]:
    """Zeilen „wort anzahl“ → Wörter (klein geschrieben) mit mindestens `min_count` Vorkommen."""
    out: list[str] = []
    for line in raw_lines:
        word, _, count = line.strip().rpartition(" ")
        if word and count.isdigit() and int(count) >= min_count:
            out.append(word.lower())
    return out


def download_word_list(code: str, tessdata: Path, on_progress: Callable[[int, int], None] | None = None,
                       cancel: threading.Event | None = None) -> Path:
    """Lädt die Häufigkeitsliste und speichert nur die Wörter (eins je Zeile)."""
    from .downloader import download_file

    raw = tessdata / f"words_{code}.raw"
    download_file(WORDS_URL.format(code=code), raw, WORD_LIST_SIZES.get(code, 0), on_progress, cancel)
    target = words_path(code, tessdata)
    with raw.open(encoding="utf-8", errors="replace") as source:
        words = filter_word_list(source)
    target.write_text("\n".join(words), encoding="utf-8", newline="\n")
    raw.unlink(missing_ok=True)
    return target


def load_user_words(path: Path = USER_WORDS_PATH) -> set[str]:
    try:
        return {w.strip().lower() for w in path.read_text(encoding="utf-8").splitlines() if w.strip()}
    except OSError:
        return set()


def add_user_word(word: str, path: Path = USER_WORDS_PATH) -> None:
    words = load_user_words(path)
    words.add(word.strip().lower())
    path.write_text("\n".join(sorted(words)), encoding="utf-8", newline="\n")


@dataclass
class WordChecker:
    words: set[str]
    extra: set[str] = field(default_factory=set)   # Glossar und eigenes Wörterbuch
    compounds: bool = False                         # deutsche Zusammensetzungen zerlegen

    @property
    def available(self) -> bool:
        return bool(self.words)

    @classmethod
    def load(cls, codes: Sequence[str], tessdata: Path, user_words: Path = USER_WORDS_PATH,
             glossary: dict[str, str] | None = None) -> "WordChecker":
        words: set[str] = set()
        for code in codes:
            path = words_path(code, tessdata)
            if path.is_file():
                words.update(w for w in path.read_text(encoding="utf-8").split("\n") if w)
        extra = load_user_words(user_words)
        for term in (glossary or {}):
            extra.update(t.lower() for t in _TOKEN.findall(term))
        return cls(words, extra, compounds="de" in codes)

    def is_known(self, word: str, _depth: int = 0) -> bool:
        lower = word.lower()
        if lower in self.words or lower in self.extra:
            return True
        if not self.compounds or _depth > 2 or len(lower) < 6:
            return False
        for i in range(3, len(lower) - 2):
            head, tail = lower[:i], lower[i:]
            for part in (head, head[:-1] if head.endswith("s") else ""):  # Fugen-s: „Arbeits|zimmer“
                if len(part) >= 3 and (part in self.words or part in self.extra) and \
                        (tail in self.words or tail in self.extra or (len(tail) >= 6 and self.is_known(tail, _depth + 1))):
                    return True
        return False

    def _parts(self, token: str) -> list[str]:
        token = _APOSTROPHE.sub("", token)
        return [p for p in re.split(r"[-‐]", token) if p]

    def check_token(self, token: str) -> bool | None:
        """True = bekannt, False = verdächtig, None = zählt nicht (Zahl, Einzelbuchstabe)."""
        parts = self._parts(token)
        verdict: bool | None = None
        with_number = any(_DIGITS.match(p) for p in parts)  # „D-53489“, „A-1010“: Buchstabe vor einer Nummer
        for part in parts:
            if _DIGITS.match(part) or _NUMBER_SUFFIX.match(part.lower()):
                continue
            if not _LETTERS.match(part):
                return False  # Ziffern mitten im Wort: „1SSt“, „7rainingslevel“
            if len(part) < 2:
                if not with_number and part not in SINGLE_LETTERS and part.lower() not in SINGLE_LETTERS:
                    return False  # „Sa nn . )“: einzelne Buchstaben aus Flecken und Bildrändern
                continue
            if not self.is_known(part):
                return False
            verdict = True
        return verdict

    def problems(self, text: str) -> list[tuple[int, int, str]]:
        """Unbekannte Wörter: (Anfang, Ende, Wort). Adressen (www, @, http) werden übersprungen."""
        if not self.available:
            return []
        found: list[tuple[int, int, str]] = []
        for match in _TOKEN.finditer(text):
            if _in_url(text, match.start(), match.end()):
                continue
            if self.check_token(match.group()) is False:
                found.append((match.start(), match.end(), match.group()))
        return found

    def quality(self, text: str) -> tuple[int, int]:
        """(bekannte, geprüfte) Wörter."""
        known = total = 0
        if not self.available:
            return 0, 0
        for match in _TOKEN.finditer(text):
            if _in_url(text, match.start(), match.end()):
                continue
            verdict = self.check_token(match.group())
            if verdict is None:
                continue
            total += 1
            known += 1 if verdict else 0
        return known, total


def _in_url(text: str, start: int, end: int) -> bool:
    left = text.rfind(" ", 0, start) + 1
    right = len(text) if text.find(" ", end) < 0 else text.find(" ", end)
    newline = text.find("\n", end)
    if 0 <= newline < right:
        right = newline
    return _URLISH.search(text[left:right]) is not None


def quality_text(known: int, total: int) -> str:
    if total == 0:
        return "Qualität: nicht schätzbar (keine Wörterliste oder kein Text)"
    return f"Qualität: {round(100 * known / total)} % ({known} von {total} Wörtern bekannt)"


# --- Textstelle auf der Seite wiederfinden -------------------------------------------------------

@dataclass
class PageView:
    """Eine erkannte Seite für die Prüfansicht: Vorschaubild (JPEG, schon gedreht) und die Zeilen mit Lage (Einheiten wie
    `width`/`height`)."""
    image: bytes
    width: float
    height: float
    lines: list[tuple[float, float, float, float, str]]
    name: str = ""


def _squash(text: str) -> str:
    return re.sub(r"[^\w]", "", text.lower())


def locate(pages: Sequence[PageView], word: str, context: str, start: int = 0) -> tuple[int, int] | None:
    """Seite und Zeile, auf der `word` mit dem umgebenden Text `context` steht. Seiten nahe `start` gewinnen bei Gleichstand."""
    key = _squash(word)
    if not key:
        return None
    around = _squash(context)
    best: tuple[float, int, int] | None = None
    for p, page in enumerate(pages):
        for i, line in enumerate(page.lines):
            flat = _squash(line[4])
            if key not in flat:
                continue
            # wie viel vom Kontext steht in dieser Zeile (gemeinsame Teilstücke aus je 4 Zeichen)
            grams = {around[k:k + 4] for k in range(0, max(len(around) - 3, 1))}
            hits = sum(1 for g in grams if g and g in flat)
            score = hits - 0.01 * abs(p - start)
            if best is None or score > best[0]:
                best = (score, p, i)
    return (best[1], best[2]) if best else None

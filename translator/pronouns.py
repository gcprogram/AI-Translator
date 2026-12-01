"""Pronomen-Prüfung für Englisch → Deutsch. Kleine Modelle (TranslateGemma 4B) übersetzen „she“ gelegentlich mit „er“.

Zwei Maßnahmen, beide nur in dieser Sprachrichtung und abschaltbar (`Config.check_pronouns`):
- `pronoun_hint`: Hat der Text weibliche, aber keine männlichen Pronomen, steht ein kurzer Satz im Anweisungstext.
- `fix_pronouns`: Hat ein Absatz im Original nur weibliche und in der Übersetzung nur männliche Pronomen, werden diese
  deterministisch ersetzt (er → sie, ihn → sie, ihm → ihr, seine… → ihre…). Das ist kein Raten: Verben und Reflexivpronomen
  sind bei er/sie gleich; „sein“ als Verb wird nie angefasst. Gibt es in der Übersetzung irgendein weibliches Pronomen,
  bleibt der Absatz unverändert (dann ist „er“ vermutlich ein männliches Substantiv wie „der Hund“).
(entspricht core/Pronouns.kt der Android-Apps)"""
from __future__ import annotations

import re

from .chunking import split_paragraphs
from .languages import normalize_code

_FEMALE_SOURCE = re.compile(r"(?<!\w)(?i:she|her|hers|herself)(?!\w)")
_MALE_SOURCE = re.compile(r"(?<!\w)(?i:he|him|his|himself)(?!\w)")
# Bei „sein“ ohne Endung unterscheidet nur das folgende Hauptwort das Possessivpronomen vom Verb („sein Haus“, aber „glücklich sein“).
_MALE_TARGET = re.compile(r"(?<!\w)(?:(?i:er|ihn|ihm|seine|seinen|seinem|seiner|seines)|(?i:sein)(?=[ \t]+[A-ZÄÖÜ]))(?!\w)")
_FEMALE_TARGET = re.compile(r"(?<!\w)(?i:sie|ihr|ihre|ihren|ihrem|ihrer|ihres)(?!\w)")
_TO_FEMALE = {"er": "sie", "ihn": "sie", "ihm": "ihr", "sein": "ihr", "seine": "ihre", "seinen": "ihren",
              "seinem": "ihrem", "seiner": "ihrer", "seines": "ihres"}

HINT = ("The text refers to a woman or girl (she, her): use the feminine German pronouns sie and ihr for her, "
        "never er, ihn, ihm or sein. ")


def applies(source_code: str, target_code: str) -> bool:
    """Die Prüfung gibt es für Englisch → Deutsch."""
    return normalize_code(source_code).split("-")[0] == "en" and normalize_code(target_code).split("-")[0] == "de"


def only_female(source: str) -> bool:
    """Weibliche Pronomen im Original, keine männlichen."""
    return bool(_FEMALE_SOURCE.search(source)) and not _MALE_SOURCE.search(source)


def pronoun_hint(text: str, source_code: str, target_code: str) -> str:
    """Satz für den Anweisungstext (mit Leerzeichen am Ende) oder leer."""
    return HINT if applies(source_code, target_code) and only_female(text) else ""


def _match_case(word: str, replacement: str) -> str:
    if len(word) > 1 and word.isupper():
        return replacement.upper()
    return replacement.capitalize() if word[:1].isupper() else replacement


def _to_female(text: str) -> tuple[str, int]:
    count = 0

    def swap(match: re.Match) -> str:
        nonlocal count
        count += 1
        word = match.group(0)
        return _match_case(word, _TO_FEMALE[word.lower()])

    return _MALE_TARGET.sub(swap, text), count


def fix_pronouns(source: str, translation: str, source_code: str, target_code: str) -> tuple[str, int]:
    """(korrigierte Übersetzung, Anzahl ersetzter Pronomen). Absatzweise, wenn beide Texte gleich viele Absätze haben,
    sonst über den ganzen Text."""
    if not applies(source_code, target_code):
        return translation, 0
    pairs_source, pairs_translation = split_paragraphs(source), split_paragraphs(translation)
    if len(pairs_source) != len(pairs_translation):
        pairs_source, pairs_translation = [source], [translation]
    result: list[str] = []
    total = 0
    for original, translated in zip(pairs_source, pairs_translation):
        if only_female(original) and _MALE_TARGET.search(translated) and not _FEMALE_TARGET.search(translated):
            translated, count = _to_female(translated)
            total += count
        result.append(translated)
    return ("\n\n".join(result) if total else translation), total

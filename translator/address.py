"""Anrede in deutschen Übersetzungen: „you“ als „du“ oder „Sie“ (Einstellung `Config.address`, Standard „auto“ = das Modell entscheidet).

Nur ein Satz im Anweisungstext (TranslateGemma-Prompt je Gesprächszug, sonst im System-Prompt), keine Korrektur danach: Beim Wechsel
zwischen „Sie“ und „du“ ändern sich auch die Verbformen („Sie haben“ → „du hast“), ein Ersetzen von Wörtern reicht dafür nicht.
Bei englischem Original kommt der Satz nur, wenn der Abschnitt „you/your/yours/yourself/yourselves“ enthält (hält den Prompt klein);
bei anderen Ausgangssprachen immer. (entspricht core/Address.kt der Android-Apps)"""
from __future__ import annotations

import re

from .languages import normalize_code

ADDRESS_AUTO = "auto"
ADDRESS_DU = "du"
ADDRESS_SIE = "sie"
ADDRESS_CHOICES = (ADDRESS_AUTO, ADDRESS_DU, ADDRESS_SIE)

_YOU = re.compile(r"(?<!\w)(?i:you|your|yours|yourself|yourselves)(?!\w)")

HINTS = {
    ADDRESS_DU: ("Address people with the informal German 'du' (dich, dir, dein; for several people 'ihr', euch, euer), "
                 "never with the formal 'Sie'. "),
    ADDRESS_SIE: ("Address people with the formal German 'Sie' (Sie, Ihnen, Ihr, always capitalized), "
                  "never with the informal 'du' or 'ihr'. "),
}


def normalize_address(value: object) -> str:
    """Unbekannte oder fehlende Werte → „auto“."""
    text = str(value or "").strip().lower()
    return text if text in ADDRESS_CHOICES else ADDRESS_AUTO


def address_hint(text: str | None, source_code: str, target_code: str, address: str) -> str:
    """Satz für den Anweisungstext (mit Leerzeichen am Ende) oder leer. text=None: ohne Blick auf den Text (System-Prompt)."""
    address = normalize_address(address)
    if address == ADDRESS_AUTO or normalize_code(target_code).split("-")[0] != "de":
        return ""
    if text is not None and normalize_code(source_code).split("-")[0] == "en" and not _YOU.search(text):
        return ""
    return HINTS[address]

"""Erkennt die Sprache eines Textes ohne Zusatzpaket (das Programm soll offline und klein bleiben).

Zwei Stufen: Zuerst entscheidet die Schrift (kyrillisch, griechisch, Hangul, …), bei lateinischer Schrift zählen häufige
Funktionswörter („der, die, und“ / „le, la, et“ / …). Gibt es keinen klaren Sieger (zu kurzer Text, gemischte Sprachen),
kommt `None` zurück: Dann bleibt die vom Benutzer gewählte Sprache. Dieselbe Logik steht in `core/LanguageDetector.kt`."""
from __future__ import annotations

import re
from collections import Counter

from .images import image_ids, remove_image_tokens
from .languages import display_name, normalize_code

SAMPLE_CHARS = 21000      # mehr braucht die Erkennung nicht; bei langen Büchern drei Stücke (Anfang hat oft Fremdtext)
MIN_LETTERS = 40          # darunter ist jede Erkennung geraten
MIN_TEXT_LETTERS = 10     # weniger Buchstaben im ganzen Dokument: kein Text (nur Seitenzahlen o. ä.)
MIN_SHARE = 0.05          # so viele Wörter müssen Funktionswörter der Siegersprache sein
MIN_LEAD = 1.35           # Abstand zur zweitbesten Sprache

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)

# Häufige Funktionswörter; Wörter, die in mehreren Sprachen vorkommen („a“, „no“, „die“), zählen nur in einer Liste,
# wo sie typisch sind, und sind sonst weggelassen.
_STOPWORDS: dict[str, str] = {
    "en": "the of and to in is that it was for with as his her he she you they this are be on at by have from not but had which or an were their",
    "de": "der die das und ist nicht ein eine zu den mit von auf für sich dem auch es sie er ich als aber wie nach wenn war hat oder noch nur im am bei aus über",
    "fr": "le la les des et est un une du que qui dans pour pas sur au avec il elle ne se ce son sa ses nous vous ils elles mais comme plus par était être cette aux",
    "es": "el la los las de que y en un una es por con no se su para al lo como más pero sus le ya o este sí porque esta entre cuando muy sin sobre también me hasta hay donde",
    "it": "il lo la i gli le di che e un una è per con non si su da come ma più suo sua anche al del della nel nella sono ha era questo quella perché dei delle",
    "pt": "o a os as de que e em um uma é por com não se seu sua para ao como mais mas dos das no na foi ele ela já também ou isso muito quando pelo pela",
    "nl": "de het een en van ik te dat die in is niet zijn op aan met als voor had er maar om hij zij ze dan ook nog bij wel naar dit wat uit door over",
    "sv": "och att det som en på är av för med inte har den till jag om var han hon de ett men så sig från vid kan efter eller",
    "da": "og at det som en på er af for med ikke har den til jeg om var han hun de et men så sig fra ved kan efter eller hvad blev været noget",
    "no": "og å det som en på er av for med ikke har den til jeg om var han hun de et men så seg fra ved kan etter eller hva ble vært noe",
    "pl": "i w nie na to się z że do jest jak ale po co tak za od przez dla czy tylko był była są ich go już być może jego",
    "cs": "a se na je že to s v o do ale jako by ne z pro k si tak jsem byl byla jsou který která co když už jeho jen",
    "ro": "și în de la nu o un a pe cu să este că care mai se din pentru au fost ca dar sau ce el ea lui sale foarte această",
    "hu": "a az és hogy nem is egy de meg volt ez van csak már mint ki még el vagy akkor én te ő mi ti ők nagyon ahol",
    "fi": "ja on ei että se oli en mutta kun hän he ovat tämä joka niin kuin jos vain nyt mitä ole tai myös kanssa yli",
    "tr": "ve bir bu da de için ile ne ama çok daha gibi var o ben sen biz kadar sonra olarak değil her bunu şey olan",
    "id": "yang dan di ke dari ini itu dengan untuk tidak akan pada adalah juga ada saya dia mereka atau tetapi telah sudah oleh",
    "ca": "el la els les de que i en un una és per amb no es seu per al com més però dels del va ha això molt quan",
}
_WORDS: dict[str, frozenset[str]] = {code: frozenset(words.split()) for code, words in _STOPWORDS.items()}

# (Unicode-Bereich, Sprache) für Schriften, die fast nur zu einer Sprache gehören. Reihenfolge ohne Bedeutung.
_SCRIPTS: list[tuple[str, str]] = [
    ("Ͱ-Ͽἀ-῿", "el"), ("֐-׿", "he"), ("฀-๿", "th"), ("가-힯ᄀ-ᇿ", "ko"),
    ("Ա-֏", "hy"), ("Ⴀ-ჿ", "ka"), ("ঀ-৿", "bn"), ("஀-௿", "ta"),
    ("ఀ-౿", "te"), ("ಀ-೿", "kn"), ("ഀ-ൿ", "ml"), ("਀-੿", "pa"),
    ("઀-૿", "gu"), ("ក-៿", "km"), ("က-႟", "my"),
]
_CYRILLIC = re.compile("[Ѐ-ӿ]")
_ARABIC = re.compile("[؀-ۿݐ-ݿ]")
_DEVANAGARI = re.compile("[ऀ-ॿ]")  # Hindi oder Marathi: ohne Wörterbuch nicht trennbar, Hindi ist die häufigere
_KANA = re.compile("[぀-ヿ]")
_HAN = re.compile("[一-鿿]")
_LATIN = re.compile("[A-Za-zÀ-ɏ]")


def _sample(text: str) -> str:
    text = re.sub(r"^#+\s*", "", remove_image_tokens(text), flags=re.MULTILINE)
    if len(text) <= SAMPLE_CHARS:
        return text
    piece = SAMPLE_CHARS // 3
    starts = [len(text) // 4, len(text) // 2, len(text) * 3 // 4 - piece]
    return "\n".join(text[s:s + piece] for s in starts)


def _by_script(text: str, letters: int) -> str | None:
    """Sprache, wenn eine nichtlateinische Schrift überwiegt (mindestens die Hälfte aller Buchstaben), sonst None."""
    for ranges, code in _SCRIPTS:
        if len(re.findall(f"[{ranges}]", text)) * 2 >= letters:
            return code
    cyrillic = len(_CYRILLIC.findall(text))
    if cyrillic * 2 >= letters:
        if re.search("[іїєґІЇЄҐ]", text):
            return "uk"
        # bulgarisch: viele „ъ“, dafür kein „ы“, „э“
        if len(re.findall("[ъЪ]", text)) * 40 >= cyrillic and not re.search("[ыэЫЭ]", text):
            return "bg"
        return "ru"
    if len(_ARABIC.findall(text)) * 2 >= letters:
        return "fa" if re.search("[پچژگ]", text) else "ar"
    if len(_DEVANAGARI.findall(text)) * 2 >= letters:
        return "hi"
    if len(_KANA.findall(text)) * 10 >= letters:  # Japanisch mischt Kana mit Han: schon wenige Kana verraten es
        return "ja"
    if len(_HAN.findall(text)) * 2 >= letters:
        return "zh"
    return None


def detect_language(text: str) -> str | None:
    """Sprachcode ('fr', 'de', …) oder None, wenn der Text zu kurz oder nicht eindeutig ist."""
    sample = _sample(text)
    words = _WORD.findall(sample)
    letters = sum(len(w) for w in words)
    if letters < MIN_LETTERS:
        return None
    by_script = _by_script(sample, letters)
    if by_script is not None:
        return by_script
    latin = len(_LATIN.findall(sample))
    if latin * 2 < letters:
        return None
    lowered = [w.lower() for w in words]
    scores: Counter[str] = Counter()
    for code, stop in _WORDS.items():
        scores[code] = sum(1 for w in lowered if w in stop) / len(lowered)
    ranked = scores.most_common(2)
    (best, share), (_, second) = ranked[0], ranked[1]
    if share < MIN_SHARE or share < second * MIN_LEAD:
        return None
    return best


def check_has_text(text: str) -> None:
    """Wirft ValueError, wenn das Dokument nur aus Bildern besteht (gescannte Seiten, Bilderbuch, Comic).
    Früher lief die Pipeline dann ohne Modellaufruf durch und meldete sofort „abgeschlossen“."""
    letters = sum(len(w) for w in _WORD.findall(remove_image_tokens(text)))
    if letters >= MIN_TEXT_LETTERS:
        return
    images = len(image_ids(text))
    if images:
        raise ValueError(f"Das Dokument enthält keinen lesbaren Text, nur {images} Bild(er): vermutlich gescannte Seiten oder ein Bilderbuch. "
                         "Dafür ist eine Texterkennung (OCR) nötig: Knopf „Texterkennung (OCR)…“.")
    raise ValueError("Das Dokument enthält keinen lesbaren Text.")


def resolve_source(text: str, chosen: str, target: str, detect: bool = True) -> str:
    """Originalsprache für den Lauf: die erkannte (falls `detect` und eindeutig), sonst die gewählte.
    Wirft ValueError, wenn das Original schon in der Zielsprache vorliegt (eine Übersetzung wäre sinnlos)."""
    found = detect_language(text) if detect else None
    if found is None:
        return chosen
    if normalize_code(found) == normalize_code(target):
        raise ValueError(f"Das Dokument ist anscheinend schon in der Zielsprache ({display_name(found)}). "
                         "Bitte eine andere Zielsprache wählen (oder die automatische Erkennung in den Einstellungen ausschalten).")
    return found

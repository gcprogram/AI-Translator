"""Aus erkannten Textzeilen (mit Lage auf der Seite) Fließtext machen. Reine Logik ohne OCR und ohne Bildverarbeitung,
damit sie testbar ist und sich 1:1 nach Kotlin übertragen lässt (Android: `core/OcrLayout.kt`).

Ablauf je Seite: Störzeilen weg (Striche am Bundsteg, einzelne Zeichen), Seitenzahlen und wiederkehrende Kopfzeilen weg,
Fußnoten abtrennen, Spalten erkennen und in Lesereihenfolge bringen, Zeilen derselben Höhe verbinden. Danach über alle
Seiten: Absätze erkennen (Einzug, Abstand, kurze Zeile mit Satzende), Trennungen am Zeilenende zusammenfügen, Absätze
über Seiten- und Spaltengrenzen fortsetzen, große Zeilen als Überschrift (`#`) markieren. Abbildungen stehen als eigene
Zeile mit `image` und werden als `[[Bild n]]` ausgegeben."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .images import image_token

# Satzende (auch deutsche Anführungen »…« und „…“, Klammer, CJK)
TERMINAL = tuple(".!?…:;»«\"”“’)]。！？」』")
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_PAGE_NUMBER = re.compile(r"^[-–—.\s]*(?:\d{1,4}|[ivxlcIVXLC]{1,7})[-–—.\s]*$")
_DIGITS = re.compile(r"\d+")
_JUNK = set(r"|{}[]<>_~^\/©®¥§")

INDENT = 0.8          # Einzug (in Zeilenhöhen), ab dem eine Zeile einen Absatz beginnt
GAP = 1.6             # Zeilenabstand (in üblichen Zeilenabständen), ab dem ein neuer Absatz beginnt
SHORT_LINE = 0.12     # so viel (Anteil der Spaltenbreite) muss rechts frei sein, damit eine Zeile „kurz“ ist
HEADING = 1.5         # Zeilenhöhe (in üblichen Zeilenhöhen) für Überschriften
HEADING_TOP = 2.0     # ab dieser Höhe Ebene 1, sonst Ebene 2
FOOTNOTE = 0.85       # Fußnoten: kleiner als der Fließtext und durch eine Lücke abgesetzt
TABLE_GAP = 2.5       # Lücke (in Zeilenhöhen) zwischen Stücken einer Zeile, ab der es Tabellenzellen sind
EDGE = 0.12           # oberer/unterer Seitenstreifen, in dem Seitenzahlen und Kopfzeilen stehen
INITIAL = 1.4         # Zeilenhöhe (in üblichen Zeilenhöhen), ab der eine Zeile am Absatzanfang eine Initiale enthalten kann


@dataclass
class Line:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str = ""
    image: int | None = None  # Abbildung statt Text
    group: int = 0            # Spalte/Textblock (vergibt `order_lines`)
    left: float = 0.0         # Grenzen dieser Spalte
    right: float = 0.0
    cut: bool = False         # endet am Rand des Originalbildes (abgeschnitten, meist Nachbarseite auf dem Foto)

    @property
    def h(self) -> float:
        return max(self.y1 - self.y0, 0.1)

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class Page:
    lines: list[Line]
    width: float
    height: float
    footnotes: list[Line] = field(default_factory=list)
    ordered: bool = False  # Zeilen stehen schon in Lesereihenfolge (Tesseract erkennt Spalten selbst)
    number: int | None = None  # gedruckte Seitenzahl (nur bei Bildordnern gesucht, zum Sortieren)


def clean_text(text: str) -> str:
    """Leerraum vereinheitlichen; allein stehende Striche „|“ fallen weg (Seiten- oder Fotorand, den Tesseract als Zeichen liest:
    „| MINDSET“). Tabellentrenner setzt erst das Layout ein."""
    words = text.replace("­", "-").split()
    return " ".join(w for w in words if w.strip("|¦"))


def letters(text: str) -> int:
    return sum(len(w) for w in _WORD.findall(text))


def median(values: list[float], default: float = 0.0) -> float:
    if not values:
        return default
    values = sorted(values)
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


def body_height(lines: list[Line]) -> float:
    """Übliche Zeilenhöhe des Fließtexts (aus Zeilen mit etwas Text)."""
    text_lines = [ln for ln in lines if ln.image is None]
    long_lines = [ln.h for ln in text_lines if len(ln.text) >= 10]
    return median(long_lines or [ln.h for ln in text_lines], 10.0)


def is_good_line(text: str) -> bool:
    """Sieht die Zeile nach echtem Text aus (nicht nach Zeichen, die die OCR in einem Bild „gesehen“ hat)?"""
    words = _WORD.findall(text)
    total = sum(len(w) for w in words)
    if total < 5:
        return False
    real = sum(len(w) for w in words if len(w) >= 2)
    if not any(len(w) >= 3 for w in words):
        return False  # „x ur. vo“, „al g DA“: Fetzen, die die OCR in einer Zeichnung sieht
    return real >= 0.6 * total and total >= 0.5 * len(text.replace(" ", ""))


# --- Störzeilen, Seitenzahlen, Kopfzeilen, Fußnoten ---------------------------------------------

def _text_hull(lines: list[Line]) -> tuple[float, float] | None:
    long_lines = [ln for ln in lines if ln.image is None and len(ln.text) >= 20]
    if not long_lines:
        return None
    return min(ln.x0 for ln in long_lines), max(ln.x1 for ln in long_lines)


def remove_noise(lines: list[Line]) -> list[Line]:
    """Wirft Zeilen weg, die kein Text sind: einzelne Zeichen und Striche (Bundsteg, Schatten, Scannerrand),
    kurze Fetzen außerhalb des Textbereichs."""
    raw = {id(ln): ln.text for ln in lines}  # mit Strichen: „| az“ ist ein Fetzen vom Rand, auch wenn „|“ beim Säubern wegfällt
    for ln in lines:
        ln.text = clean_text(ln.text)
    hull = _text_hull(lines)
    h = body_height(lines)
    kept: list[Line] = []
    for ln in lines:
        if ln.image is not None:
            kept.append(ln)
            continue
        text = ln.text
        n = letters(text)
        digits_only = bool(text) and _PAGE_NUMBER.match(text) is not None
        if not text or (n == 0 and not digits_only):
            continue
        if not digits_only and len(text) <= 3 and n < 2:
            continue
        if n <= 3 and any(c in _JUNK for c in raw[id(ln)]):
            continue  # „| az“, „{ i“: Striche und Klammern von Rändern und Schatten
        if not digits_only and len(text) < 12 and n < 0.5 * len(text.replace(" ", "")):
            continue
        if hull is not None and len(text) < 15 and (ln.x1 < hull[0] - 1.5 * h or ln.x0 > hull[1] + 1.5 * h):
            continue
        kept.append(ln)
    return kept


def remove_cut_columns(lines: list[Line]) -> list[Line]:
    """Spalten aus abgeschnittenen Zeilen fallen weg: Fotos zeigen oft einen Streifen der Nachbarseite, deren Zeilen am Bildrand
    enden. Die Spalte mit dem meisten Text bleibt immer (auch wenn sie knapp fotografiert wurde)."""
    text = [ln for ln in lines if ln.image is None]
    if not any(ln.cut for ln in text):
        return lines
    # Spalten: Zeilen, deren waagrechte Bereiche sich deutlich überlappen (zusammenhängend)
    parent = list(range(len(text)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(text):
        for j in range(i + 1, len(text)):
            b = text[j]
            overlap = min(a.x1, b.x1) - max(a.x0, b.x0)
            if overlap > 0.3 * min(a.x1 - a.x0, b.x1 - b.x0):
                parent[find(j)] = find(i)
    columns: dict[int, list[Line]] = {}
    for i, ln in enumerate(text):
        columns.setdefault(find(i), []).append(ln)
    main = max(columns.values(), key=lambda col: sum(letters(ln.text) for ln in col))
    dropped = {id(ln) for col in columns.values() if col is not main and sum(ln.cut for ln in col) >= 0.5 * len(col) for ln in col}
    return [ln for ln in lines if id(ln) not in dropped]


def remove_page_numbers(page: Page) -> None:
    """Seitenzahlen oben oder unten auf der Seite (nicht aber große Kapitelnummern)."""
    h = body_height(page.lines)
    top, bottom = page.height * EDGE, page.height * (1 - EDGE)
    text_lines = sorted((ln for ln in page.lines if ln.image is None), key=lambda ln: ln.y0)
    edge = set(id(ln) for ln in text_lines[:2] + text_lines[-2:])
    page.lines = [ln for ln in page.lines
                  if not (ln.image is None and id(ln) in edge and _PAGE_NUMBER.match(ln.text)
                          and (ln.y1 <= top or ln.y0 >= bottom) and ln.h < HEADING * h)]


_ARABIC = re.compile(r"^[^\w]*(\d{1,4})[^\w]*$")  # Striche/Punkte/Ränder („– 63 –“, „64|“) drumherum
MAX_GAP_SEARCH = 1000  # so weit wird für Seiten ohne Zahl eine freie Nummer davor gesucht


def parse_page_number(text: str) -> int | None:
    """Text, der nur aus einer Seitenzahl besteht („63“, „– 63 –“), als Zahl."""
    m = _ARABIC.match(text.strip())
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def page_number(page: Page) -> int | None:
    """Gedruckte Seitenzahl (arabisch) aus den Zeilen oben oder unten auf der Seite, wie `remove_page_numbers` sie findet."""
    h = body_height(page.lines)
    top, bottom = page.height * EDGE, page.height * (1 - EDGE)
    text_lines = sorted((ln for ln in page.lines if ln.image is None and clean_text(ln.text)), key=lambda ln: ln.y0)
    for ln in text_lines[-2:] + text_lines[:2]:
        number = parse_page_number(clean_text(ln.text))
        if number is not None and (ln.y1 <= top or ln.y0 >= bottom) and ln.h < HEADING * h:
            return number
    return None


def page_order(numbers: list[int | None]) -> list[int]:
    """Reihenfolge der Seiten (Indizes) nach gedruckter Seitenzahl. Seiten ohne Zahl (Kapitelanfänge, nicht gelesen) bekommen,
    je Lauf zwischen zwei Seiten mit Zahl, freie Nummern: zuerst dazwischen, dann davor (absteigend), dann danach (am Ende nur danach). Ein
    Kapitelanfang ohne Zahl, der beim Fotografieren hinter Seite 63 geriet, obwohl 64 folgt, wird so 62. Mit weniger als zwei
    Seitenzahlen bleibt alles, wie es ist; gleiche Zahlen behalten ihre Reihenfolge. Zahlen weit weg von den übrigen (mehr als
    dreimal so viele Seiten wie Bilder vom Median) gelten als verlesen („76“ aus einem Inhaltsverzeichnis) und fallen weg."""
    known = sorted(n for n in numbers if n is not None)
    if known:
        mid = known[len(known) // 2]
        numbers = [n if n is not None and abs(n - mid) <= 3 * len(numbers) + 5 else None for n in numbers]
    if sum(n is not None for n in numbers) < 2:
        return list(range(len(numbers)))
    keys = list(numbers)
    taken = {n for n in numbers if n is not None}
    i = 0
    while i < len(numbers):
        if numbers[i] is not None:
            i += 1
            continue
        end = i
        while end < len(numbers) and numbers[end] is None:
            end += 1
        prev = next((numbers[j] for j in range(i - 1, -1, -1) if numbers[j] is not None), None)
        nxt = numbers[end] if end < len(numbers) else None
        need = end - i
        free: list[int] = []
        if prev is not None and nxt is not None:
            free += [k for k in range(prev + 1, nxt) if k not in taken][:need]
        low = prev if prev is not None else nxt
        k = low - 1
        while nxt is not None and len(free) < need and low - k < MAX_GAP_SEARCH:  # am Ende: nur danach; Schlüssel ≤ 0 sind erlaubt
            if k not in taken:
                free.append(k)
            k -= 1
        k = (nxt if nxt is not None else prev) + 1
        while len(free) < need:
            if k not in taken:
                free.append(k)
            k += 1
        for j, n in zip(range(i, end), sorted(free)):
            keys[j] = n
            taken.add(n)
        i = end
    return sorted(range(len(numbers)), key=lambda j: (keys[j], j))


def _header_key(text: str) -> str:
    return _DIGITS.sub("", text).strip(" -–—.|").lower()


def remove_running_headers(pages: list[Page]) -> None:
    """Kopf- und Fußzeilen, die auf vielen Seiten gleich sind (Buchtitel, Kapitelname; Ziffern zählen nicht)."""
    if len(pages) < 3:
        return
    candidates: list[tuple[Page, Line, str]] = []
    for page in pages:
        text_lines = sorted((ln for ln in page.lines if ln.image is None), key=lambda ln: ln.y0)
        for ln in text_lines[:1] + text_lines[-1:]:
            in_edge = ln.y1 <= page.height * EDGE or ln.y0 >= page.height * (1 - EDGE)
            key = _header_key(ln.text)
            if in_edge and 0 < len(ln.text) <= 70 and len(key) >= 3:
                candidates.append((page, ln, key))
    counts = Counter(key for _p, _ln, key in {(id(p), id(ln), key): (p, ln, key) for p, ln, key in candidates}.values())
    limit = max(3, int(len(pages) * 0.3))
    for page, ln, key in candidates:
        if counts[key] >= limit and ln in page.lines:
            page.lines.remove(ln)


def split_footnotes(page: Page) -> None:
    """Unten abgesetzte Zeilen in kleinerer Schrift sind Fußnoten: sie kommen hinter den Absatz, der gerade läuft."""
    text_lines = sorted((ln for ln in page.lines if ln.image is None), key=lambda ln: ln.y0)
    if len(text_lines) < 3:
        return
    h = body_height(text_lines)
    pitch = _pitch(text_lines, h)
    limit = page.height * 0.65
    for i in range(len(text_lines) - 1, 0, -1):
        upper, lower = text_lines[i - 1], text_lines[i]
        if lower.y0 < limit:
            break
        if lower.y0 - upper.y1 > max(pitch - h, 0) + 0.8 * h:
            notes = text_lines[i:]
            if median([ln.h for ln in notes]) < FOOTNOTE * h and len(notes) < len(text_lines) / 2:
                page.footnotes = notes
                page.lines = [ln for ln in page.lines if ln not in notes]
            return


def _pitch(lines: list[Line], h: float) -> float:
    """Üblicher Abstand von Zeile zu Zeile (Oberkante zu Oberkante)."""
    steps = [b.y0 - a.y0 for a, b in zip(lines, lines[1:]) if 0.5 * h < b.y0 - a.y0 < 2.5 * h]
    return median(steps, 1.3 * h)


# --- Spalten und Lesereihenfolge ------------------------------------------------------------------

def _same_row(a: Line, b: Line) -> bool:
    overlap = min(a.y1, b.y1) - max(a.y0, b.y0)
    return overlap > 0.5 * min(a.h, b.h)


def _find_gutter(lines: list[Line]) -> float | None:
    """x-Lage einer senkrechten Lücke zwischen zwei Spalten, oder None (eine Spalte)."""
    text_lines = [ln for ln in lines if ln.image is None]
    if len(text_lines) < 6:
        return None
    left, right = min(ln.x0 for ln in text_lines), max(ln.x1 for ln in text_lines)
    width = right - left
    if width <= 0:
        return None
    h = body_height(text_lines)
    steps = 100
    xs = [left + width * (0.25 + 0.5 * k / steps) for k in range(steps + 1)]
    counts = [sum(1 for ln in text_lines if ln.x0 < x - 1 and ln.x1 > x + 1) for x in xs]
    fewest = min(counts)
    if fewest > max(1, int(0.15 * len(text_lines))):
        return None
    # längste Strecke mit den wenigsten Überquerungen, davon die Mitte
    best_start, best_len, run = 0, 0, 0
    for k, count in enumerate(counts):
        run = run + 1 if count == fewest else 0
        if run > best_len:
            best_start, best_len = k - run + 1, run
    gutter = xs[best_start + (best_len - 1) // 2]
    lefts = [ln for ln in text_lines if ln.x1 <= gutter + 1]
    rights = [ln for ln in text_lines if ln.x0 >= gutter - 1]
    if len(lefts) < 3 or len(rights) < 3:
        return None
    side_by_side = sum(1 for a in lefts if any(abs(a.cy - b.cy) < h for b in rights))
    if side_by_side < 2:
        return None
    gap = min(ln.x0 for ln in rights) - max(ln.x1 for ln in lefts)
    return gutter if gap > -0.5 * h else None


def order_lines(lines: list[Line], _group: list[int] | None = None, depth: int = 0) -> list[Line]:
    """Lesereihenfolge: Spalten von links nach rechts, Zeilen über die ganze Breite (Titel) trennen Bänder.
    Vergibt jeder Zeile eine Gruppe (Spalte) und deren linke/rechte Kante."""
    counter = _group if _group is not None else [0]
    lines = sorted(lines, key=lambda ln: (ln.y0, ln.x0))
    gutter = _find_gutter(lines) if depth < 2 else None
    if gutter is None:
        counter[0] += 1
        long_lines = [ln for ln in lines if ln.image is None and len(ln.text) >= 10] or [ln for ln in lines if ln.image is None] or lines
        left, right = min(ln.x0 for ln in long_lines), max(ln.x1 for ln in long_lines)
        for ln in lines:
            ln.group, ln.left, ln.right = counter[0], left, right
        return _merge_rows(lines)
    ordered: list[Line] = []
    band_left: list[Line] = []
    band_right: list[Line] = []

    def flush() -> None:
        if band_left:
            ordered.extend(order_lines(band_left, counter, depth + 1))
        if band_right:
            ordered.extend(order_lines(band_right, counter, depth + 1))
        band_left.clear()
        band_right.clear()

    for ln in lines:
        if ln.x0 < gutter - 1 and ln.x1 > gutter + 1:  # über die ganze Breite
            flush()
            counter[0] += 1
            ln.group, ln.left, ln.right = counter[0], ln.x0, ln.x1
            ordered.append(ln)
        elif (ln.x0 + ln.x1) / 2 < gutter:
            band_left.append(ln)
        else:
            band_right.append(ln)
    flush()
    return ordered


def _merge_rows(lines: list[Line]) -> list[Line]:
    """Stücke einer Zeile (die OCR teilt Zeilen an breiten Wortabständen) zu einer Zeile verbinden;
    große Lücken (Tabellenspalten) werden zu „ | “."""
    rows: list[list[Line]] = []
    for ln in lines:
        if ln.image is None and rows and rows[-1][0].image is None and _same_row(rows[-1][0], ln):
            rows[-1].append(ln)
        else:
            rows.append([ln])
    merged: list[Line] = []
    for row in rows:
        if len(row) == 1:
            merged.append(row[0])
            continue
        row.sort(key=lambda ln: ln.x0)
        h = median([ln.h for ln in row])
        text = row[0].text
        for a, b in zip(row, row[1:]):
            text += (" | " if b.x0 - a.x1 > TABLE_GAP * h else " ") + b.text
        first = row[0]
        merged.append(Line(first.x0, min(ln.y0 for ln in row), max(ln.x1 for ln in row), max(ln.y1 for ln in row), text,
                           None, first.group, first.left, first.right))
    return merged


def follow_order(lines: list[Line]) -> list[Line]:
    """Für OCR-Seiten: die Reihenfolge der Erkennung behalten (Tesseract liest Spalten und gewölbte Zeilen richtig, eine
    Sortierung nach Höhe würde gewölbte Zeilen vermischen). Direkt aufeinanderfolgende Stücke einer Zeile werden verbunden,
    Fetzen daneben (Zeichen, die die OCR in Flecken sieht) fallen weg. Abbildungen kommen an ihre Stelle im Text."""
    texts = [ln for ln in lines if ln.image is None]
    figures = [ln for ln in lines if ln.image is not None]
    merged: list[Line] = []
    for ln in texts:
        prev = merged[-1] if merged else None
        if prev is not None and _same_row(prev, ln) and ln.x0 >= prev.x1 - 0.5 * min(prev.h, ln.h):
            if not is_good_line(ln.text) and letters(ln.text) < 4:
                continue
            if not is_good_line(prev.text) and letters(prev.text) < 4:
                merged[-1] = ln
                continue
            h = min(prev.h, ln.h)
            joint = " | " if ln.x0 - prev.x1 > TABLE_GAP * h else " "
            merged[-1] = Line(prev.x0, min(prev.y0, ln.y0), ln.x1, max(prev.y1, ln.y1), prev.text + joint + ln.text)
        else:
            merged.append(ln)
    h = body_height(merged)
    long_lines = [ln for ln in merged if len(ln.text) >= 20]
    group = 1
    for i, ln in enumerate(merged):
        if i and (ln.y0 < merged[i - 1].y0 - 2 * h or ln.x0 > merged[i - 1].x1 or ln.x1 < merged[i - 1].x0):
            group += 1  # Sprung nach oben oder zur Seite: nächste Spalte
        ln.group = group
        column = [o for o in long_lines if min(o.x1, ln.x1) - max(o.x0, ln.x0) > 0.5 * min(o.x1 - o.x0, ln.x1 - ln.x0)]
        reference = column or long_lines or [ln]
        ln.left, ln.right = min(o.x0 for o in reference), max(o.x1 for o in reference)
    for figure in sorted(figures, key=lambda f: f.y0):
        at = next((i for i, ln in enumerate(merged) if ln.image is None and ln.y0 >= figure.y1 - 0.5 * h
                   and min(ln.x1, figure.x1) > max(ln.x0, figure.x0)), len(merged))
        merged.insert(at, figure)
    return merged


# --- Initialen ----------------------------------------------------------------------------------

@dataclass
class InitialSpot:
    """Eine Initiale (großer Anfangsbuchstabe über mehrere Zeilen): Tesseract liest die erste Zeile samt Initiale als eine hohe
    Zeile und verliert dabei die kleinen Buchstaben direkt daneben („»W|as in aller Welt“ → „y) Ws in aller Welt“). Der Bereich
    rechts der Initiale ([region], Seiteneinheiten) wird deshalb noch einmal allein erkannt, der Buchstabe kommt aus der hohen Zeile."""
    index: int                   # die hohe Zeile in der Liste
    followers: list[int]         # Zeilen neben der Initiale (rechts eingerückt, innerhalb ihrer Höhe)
    region: tuple[float, float, float, float]
    letter: str
    quote: bool                  # vor dem Buchstaben stand etwas (meist ein Anführungszeichen, oft als „))“ oder „y)“ gelesen)


def _initial_letter(text: str) -> tuple[str, bool] | None:
    """Großbuchstabe der Initiale aus den ersten zwei Wörtern der hohen Zeile; True, wenn davor noch etwas stand. Das Wort mit dem
    Buchstaben ist kurz („WW“, „Ws“: die Initiale, höchstens ein Zeichen daneben); ein ganzes Wort („Passives“) heißt eher, dass
    Tesseract gewölbte Zeilen zu einer hohen verschmolzen hat."""
    for k, token in enumerate(text.split()[:2]):
        for i, ch in enumerate(token):
            if ch.isalpha() and ch.isupper():
                return (ch, k > 0 or i > 0) if sum(c.isalnum() for c in token) <= 2 else None
    return None


def find_initials(lines: list[Line]) -> list[InitialSpot]:
    """Hohe Zeilen am Absatzanfang mit Zeilen daneben (Mitte in ihrer Höhe, weiter rechts beginnend): dort steht eine Initiale.
    Tesseract liefert entweder eine hohe Zeile mit der ersten Textzeile und die zweite eingerückt darunter oder (auf entzerrten
    Seiten) zwei hohe Zeilen nebeneinander: links „» We Gaoshun.“, rechts „as in aller Welt …“."""
    h = body_height(lines)
    if h <= 0:
        return []
    spots: list[InitialSpot] = []
    for i, line in enumerate(lines):
        if line.image is not None or line.h < INITIAL * h or letters(line.text) < 6:
            continue
        found = _initial_letter(line.text)
        if found is None:
            continue
        followers = [j for j, other in enumerate(lines)
                     if j != i and other.image is None and (other.y0 + other.y1) / 2 > line.y0 + 0.3 * h
                     and (other.y0 + other.y1) / 2 < line.y1 + 0.2 * h
                     and other.x0 > line.x0 + 1.5 * h and other.x0 < line.x1]
        if not followers:
            continue
        x0 = min(lines[j].x0 for j in followers) - 0.1 * h  # nicht weiter nach links: sonst liest die Erkennung den Rand der Initiale mit
        x1 = max([line.x1] + [lines[j].x1 for j in followers]) + 0.3 * h
        y1 = max(lines[j].y1 for j in followers) + 0.2 * h
        spots.append(InitialSpot(i, followers, (x0, line.y0 - 0.2 * h, x1, y1), found[0], found[1]))
    return spots


def _opening_quote(text: str) -> str:
    for closing, opening in (("«", "»"), ("“", "„"), ("»", "«"), ("”", "“"), ('"', '"')):
        if closing in text:
            return opening
    return ""


def apply_initial(lines: list[Line], spot: InitialSpot, right: list[Line]) -> list[Line]:
    """Ersetzt die hohe Zeile und ihre Nachbarn durch die neu erkannten Zeilen rechts der Initiale, mit dem Buchstaben davor.
    Unverändert, wenn die neue Erkennung weniger Text liefert als die alte (dann war es wohl keine Initiale)."""
    right = sorted((ln for ln in right if ln.text.strip()), key=lambda ln: ln.y0)
    if not right:
        return lines
    old = [lines[spot.index]] + [lines[j] for j in spot.followers]
    if letters(" ".join(ln.text for ln in right)) < 0.8 * (letters(" ".join(ln.text for ln in old)) - 2):
        return lines
    first = right[0].text.strip()
    parts = first.split(maxsplit=1)
    if len(parts) == 2 and len(parts[0]) == 1 and not parts[0].isalnum():  # Rest der Initiale am Ausschnittrand („|“, „)“)
        first = parts[1]
    else:
        first = re.sub(r"^[^\w\s]{1,2}(?=[^\W\d_])|^[^\W\d_]?[\d/|\\]{1,2}(?=[a-zäöüßàâçéèêëîïôûùüÿñæœ])", "", first)  # „7/as“ → „as“
    quote = _opening_quote(" ".join(ln.text for ln in right)) if spot.quote else ""
    top = lines[spot.index]
    new = [Line(top.x0, right[0].y0, max(right[0].x1, top.x0), right[0].y1, quote + spot.letter + first, cut=top.cut)]
    new += [Line(top.x0, ln.y0, ln.x1, ln.y1, ln.text, cut=ln.cut) for ln in right[1:]]
    drop = {spot.index, *spot.followers}
    out: list[Line] = []
    for i, ln in enumerate(lines):
        if i == spot.index:
            out.extend(new)
        elif i not in drop:
            out.append(ln)
    return out


# --- Absätze ------------------------------------------------------------------------------------

def _ends_hyphen(text: str) -> bool:
    return len(text) >= 2 and text[-1] in "-‐" and text[-2].isalpha()


def _misread_capital(text: str, line: str) -> bool:
    """„seuf-“ + „Zend“: Der Wortteil vor dem Strich ist klein (mindestens zwei Buchstaben), die Zeile beginnt groß und klein weiter –
    die Erkennung hat einen Kleinbuchstaben groß gelesen (z/Z, s/S, w/W sehen gleich aus). Echte Bindestrichwörter haben
    einen großen ersten Teil („One-Night-Stand“) oder sind ein einzelner Buchstabe („x-Achse“)."""
    part = re.split(r"[\s\-‐»«„“\"'(]", text[:-1])[-1]
    return (len(part) >= 2 and part.isalpha() and part.islower()
            and len(line) >= 2 and line[0].isupper() and line[1].islower())


def _join(text: str, line: str) -> str:
    """Zeile anhängen; „golde-“ + „nen“ = „goldenen“, „One-Night-“ + „Stand“ behält den Bindestrich, „seuf-“ + „Zend“ = „seufzend“."""
    if not text:
        return line
    if _ends_hyphen(text):
        if line[:1].islower():
            return text[:-1] + line
        if _misread_capital(text, line):
            return text[:-1] + line[0].lower() + line[1:]
        return text + line
    return text + " " + line


def _is_full(line: Line) -> bool:
    width = max(line.right - line.left, 1.0)
    return line.x1 >= line.right - SHORT_LINE * width


def _centered_pair(prev: Line, line: Line, h: float) -> bool:
    """Zentrierter Text (Titelseite, Motto): beide Ränder rücken ein, die Mitte bleibt."""
    return abs((line.x0 + line.x1) - (prev.x0 + prev.x1)) / 2 < 0.5 * h and line.x1 < prev.x1 - INDENT * h


def _new_paragraph(prev: Line, line: Line, h: float, pitch: float) -> bool:
    if line.text.startswith("|") or " | " in line.text or " | " in prev.text:
        return True  # Tabellenzeilen stehen einzeln
    if max(line.h, prev.h) >= HEADING * h and abs(line.h - prev.h) > 0.3 * h:
        return True  # Wechsel zwischen Überschrift und Fließtext
    if line.y0 - prev.y0 > GAP * pitch:
        return True
    if _ends_hyphen(prev.text):
        return False
    if line.x0 > prev.x0 + INDENT * h and not _centered_pair(prev, line, h):
        return True
    return not _is_full(prev) and prev.text.endswith(TERMINAL)


def _continues(prev: Line, line: Line, h: float) -> bool:
    """Läuft der Absatz über eine Seiten- oder Spaltengrenze weiter?"""
    if line.x0 > line.left + INDENT * h:
        return False  # eingerückt: neuer Absatz
    if _ends_hyphen(prev.text):
        return True
    if prev.text.endswith(TERMINAL):
        return False
    return _is_full(prev) or line.text[:1].islower()


@dataclass
class _Paragraph:
    text: str = ""
    heights: list[float] = field(default_factory=list)
    image: int | None = None
    reference: float = 0.0  # übliche Zeilenhöhe dort (Dokument und Seite, die größere): Maßstab für Überschriften

    def add(self, line: Line) -> None:
        self.text = _join(self.text, line.text)
        self.heights.append(line.h)


def _heading_level(par: _Paragraph, h: float) -> int:
    """Überschrift: kurz, höchstens zwei Zeilen, deutlich größer als der Fließtext, beginnt groß (oder mit einer Ziffer)
    und endet nicht wie ein Satzteil. Gewölbte Zeilen eines Handyfotos sind auch „groß“, scheitern aber an den übrigen Regeln."""
    text = par.text.strip()
    if par.image is not None or not text or len(par.heights) > 2 or len(text) > 80 or len(text.split()) > 10:
        return 0
    if text.isdigit():
        pass  # Kapitelnummer
    elif (text.endswith((".", ",", ";", "-")) or not (text[0].isupper() or text[0].isdigit())
          or not is_good_line(text) and letters(text) >= 5 or letters(text) < 2):
        return 0
    h = max(h, par.reference)
    size = median(par.heights)
    if size >= HEADING_TOP * h:
        return 1
    return 2 if size >= HEADING * h else 0


def build_text(pages: list[Page]) -> str:
    """Seiten (je mit Zeilen in beliebiger Reihenfolge) zu Markdown-Fließtext; Abbildungen als `[[Bild n]]`."""
    for page in pages:
        page.lines = remove_noise(remove_cut_columns(page.lines))
        remove_page_numbers(page)
    remove_running_headers(pages)
    for page in pages:
        split_footnotes(page)
        arrange = follow_order if page.ordered else order_lines
        page.lines = arrange(page.lines)
        if page.footnotes:
            page.footnotes = arrange(page.footnotes)
    heights = [ln.h for page in pages for ln in page.lines if ln.image is None and len(ln.text) >= 10]
    h = median(heights, 10.0)

    out: list[_Paragraph] = []
    deferred: list[_Paragraph] = []   # Fußnoten und Bilder: kommen hinter den laufenden Absatz
    current: _Paragraph | None = None
    prev: Line | None = None

    def close() -> None:
        nonlocal current
        if current is not None and current.text:
            out.append(current)
        current = None
        out.extend(deferred)
        deferred.clear()

    for page in pages:
        page_lines = [ln for ln in page.lines if ln.image is None]
        page_h = body_height(page_lines) if page_lines else h  # Abstände je Seite messen (Fotos haben einen anderen Maßstab)
        pitch = _pitch(page_lines, page_h)
        first_on_page = True
        for ln in page.lines:
            if ln.image is not None:
                if current is None:
                    out.append(_Paragraph(image=ln.image))
                else:
                    deferred.append(_Paragraph(image=ln.image))
                continue
            if current is None or prev is None:
                start = True
            elif first_on_page or ln.group != prev.group:
                start = not _continues(prev, ln, page_h)
            else:
                start = _new_paragraph(prev, ln, page_h, pitch)
            if start:
                close()
                current = _Paragraph(reference=page_h)
            current.add(ln)
            prev = ln
            first_on_page = False
        for note in _footnote_paragraphs(page.footnotes, h):
            deferred.append(note)
    close()

    parts: list[str] = []
    for par in out:
        if par.image is not None:
            parts.append(image_token(par.image))
            continue
        level = _heading_level(par, h)
        parts.append(f"{'#' * level} {par.text}" if level else par.text)
    return "\n\n".join(parts)


def _footnote_paragraphs(lines: list[Line], body_h: float) -> list[_Paragraph]:
    if not lines:
        return []
    h = body_height(lines)
    pitch = _pitch(lines, h)
    result: list[_Paragraph] = []
    prev: Line | None = None
    for ln in lines:
        if ln.image is not None:
            continue
        if prev is None or _new_paragraph(prev, ln, h, pitch):
            result.append(_Paragraph())
        result[-1].add(ln)
        prev = ln
    return result

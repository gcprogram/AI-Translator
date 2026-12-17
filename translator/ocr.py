"""Texterkennung (OCR) für gescannte Dokumente: PDF, EPUB/DOCX mit Seitenbildern, einzelne JPG/PNG und Ordner voller Bilder.

Erkannt wird mit Tesseract, das in PyMuPDF (MuPDF) schon eingebaut ist: es braucht kein eigenes Programm, nur die
Sprachdateien (`*.traineddata` aus tessdata_best, je 4–15 MB), die das Programm einmalig nach `tessdata/` lädt.

Je Seite: rendern (300 dpi), Lage prüfen (Seiten können auf dem Kopf liegen; erkannt an den Funktionswörtern der Sprache),
erkennen, Abbildungen (Druckerschwärze außerhalb der Textzeilen) mit höchstens 100 dpi ausschneiden. Den Fließtext baut
`ocr_layout.build_text` daraus. Die Sprache wird an der ersten Seite mit Text bestimmt und danach allein benutzt:
mit mehreren Sprachen zugleich verliert Tesseract die Umlaute („Gegenstiicke“)."""
from __future__ import annotations

import logging
import math
import re
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Sequence

from .config import APP_DIR
from .downloader import DownloadError, download_file
from .images import ImageCollector, image_id_of_line, image_token, sniff_mime, sniff_size
from .langdetect import _WORDS, detect_language
from .ocr_check import PageView
from .ocr_layout import (Line, Page, apply_initial, build_text, find_initials, is_good_line, letters, page_number, page_order,
                         parse_page_number)

log = logging.getLogger(__name__)

TESSDATA_DIR = APP_DIR / "tessdata"
TESSDATA_URL = "https://github.com/tesseract-ocr/tessdata_best/raw/main/{name}.traineddata"
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")
OCR_EXTENSIONS = (".pdf", ".epub", ".docx") + IMAGE_EXTENSIONS

OCR_DPI = 300             # Auflösung für die Erkennung
PROBE_DPI = 150           # für die Lageprüfung genügt weniger
IMAGE_DPI = 100           # ausgeschnittene Abbildungen (klein halten)
MASK_DPI = 36             # Auflösung für die Suche nach Abbildungen
MIN_PAGE_LETTERS = 20     # Seite mit weniger Buchstaben gilt als „ohne Text“ (gemischte PDFs)
MIN_ORIENTATION = 0.08    # Anteil Funktionswörter, ab dem die Lage als richtig gilt
SKEW_DPI = 100            # Auflösung für die Messung von Lage und Schräglage
MIN_SKEW = 0.4            # kleinere Schräglagen werden nicht korrigiert (Drehen kostet Schärfe)
MIN_SKEW_POINTS = 20      # so viele Buchstaben braucht die Messung
PREVIEW_DPI = 110         # Seitenbild in der Prüfansicht
EDGE_SHARE = 0.015        # Zeilenende so nah am Bildrand (Anteil der kürzeren Seite): abgeschnitten
MIN_DETECT_LETTERS = 150  # so viel Text braucht die Spracherkennung
MIN_PAGE_IMAGE_PIXELS = 700  # Bilder in EPUB/DOCX ab dieser Größe (beide Seiten) gelten als Seitenscan
A4_LONG_INCH = 11.69      # Bilddateien ohne Auflösung: als A4-Seite angenommen
DARK_SHARE = 0.8          # dunkler als 80 % der Papierhelligkeit: Druckerschwärze
MIN_FIGURE_INCH = 0.4     # Abbildungen: mindestens so breit und hoch
MIN_FIGURE_AREA = 0.3     # … und so groß (Quadratzoll)
MIN_FIGURE_DENSITY = 0.08  # Anteil dunkler Punkte im Rechteck (ein bloßer Rahmen ist keine Abbildung)


@dataclass(frozen=True)
class OcrLanguage:
    code: str      # Sprachcode des Programms
    tess: str      # Name der Tesseract-Datei
    title: str
    size_bytes: int

    @property
    def filename(self) -> str:
        return f"{self.tess}.traineddata"

    @property
    def size_text(self) -> str:
        return f"{self.size_bytes / 1e6:.0f} MB"


LANGUAGES: tuple[OcrLanguage, ...] = (
    OcrLanguage("de", "deu", "Deutsch", 8_628_461),
    OcrLanguage("en", "eng", "Englisch", 15_400_601),
    OcrLanguage("fr", "fra", "Französisch", 3_972_885),
    OcrLanguage("es", "spa", "Spanisch", 13_570_187),
    OcrLanguage("ja", "jpn", "Japanisch", 14_330_109),
    OcrLanguage("zh", "chi_sim", "Chinesisch (vereinfacht)", 13_077_423),
    OcrLanguage("ko", "kor", "Koreanisch", 12_528_128),
)
_BY_CODE = {lang.code: lang for lang in LANGUAGES}


class OcrError(Exception):
    """Text ist für den Benutzer bestimmt."""


class OcrCancelled(Exception):
    pass


def language(code: str) -> OcrLanguage | None:
    return _BY_CODE.get(code)


def installed_languages(tessdata: Path | None = None) -> list[str]:
    """Codes der Sprachen, deren Datei vorhanden ist (Reihenfolge wie im Katalog)."""
    directory = tessdata or TESSDATA_DIR
    return [lang.code for lang in LANGUAGES if (directory / lang.filename).is_file()]


def download_language(code: str, tessdata: Path | None = None,
                      on_progress: Callable[[int, int], None] | None = None,
                      cancel: threading.Event | None = None) -> Path:
    lang = _BY_CODE.get(code)
    if lang is None:
        raise DownloadError(f"Unbekannte OCR-Sprache: {code}")
    directory = tessdata or TESSDATA_DIR
    return download_file(TESSDATA_URL.format(name=lang.tess), directory / lang.filename, lang.size_bytes, on_progress, cancel)


@dataclass
class OcrOptions:
    languages: Sequence[str] = ("de", "en")  # Codes; die erste ist die bevorzugte, falls die Erkennung unsicher ist
    tessdata: Path = TESSDATA_DIR
    mixed: bool = False                     # PDF Seite für Seite prüfen (Seiten mit Text werden nicht erkannt)
    keep_images: bool = True                # Abbildungen aus den Scans ausschneiden
    dpi: int = OCR_DPI
    previews: bool = True                   # Seitenbilder für die Prüfansicht behalten
    dewarp: bool = True                     # gewölbte Seiten (Handyfotos) geraderücken, siehe dewarp.py
    page_numbers: bool = False              # gedruckte Seitenzahl suchen (Bildordner: Seiten danach sortieren)


Progress = Callable[[int, int, str], None]


@dataclass
class _Scan:
    """Eine Seite als Bild: PyMuPDF-Seite plus Maßstab (Einheiten je Zoll)."""
    page: object
    units_per_inch: float


@dataclass
class OcrEngine:
    options: OcrOptions
    images: ImageCollector | None = None
    cancel: threading.Event | None = None
    rotation: float = 0.0             # Drehung der letzten Seite (Grad, gegen den Uhrzeigersinn beim Rendern)
    flipped: bool = False             # letzte Seite lag auf dem Kopf (gegenüber der gemessenen Zeilenlage)
    detected: str | None = None       # an der ersten Seite erkannte Sprache (Code)
    _lang: str = ""
    _decided: bool = False
    _words: frozenset[str] = field(default_factory=frozenset)
    views: list[PageView] = field(default_factory=list)  # Seiten für die Prüfansicht (Bild und Zeilen)

    def __post_init__(self) -> None:
        codes = [c for c in self.options.languages if c in _BY_CODE]
        missing = [c for c in codes if not (self.options.tessdata / _BY_CODE[c].filename).is_file()]
        codes = [c for c in codes if c not in missing]
        if not codes:
            raise OcrError("Für die Texterkennung fehlt eine Sprachdatei. Bitte unter „Texterkennung (OCR)…“ mindestens eine Sprache laden.")
        self._codes = codes
        self._lang = "+".join(_BY_CODE[c].tess for c in codes)
        self._decided = len(codes) == 1
        self._bends: dict = {}  # je Seite: Drehung → (Wölbung oder None, Auflösung der Messung)
        if self._decided:
            self.detected = codes[0]
        words: set[str] = set()
        for c in codes:
            words |= _WORDS.get(c, frozenset())
        self._words = frozenset(words)

    # --- Erkennung einer Seite ------------------------------------------------------------------

    def _check_cancel(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise OcrCancelled()

    def _ocr_lines(self, scan: _Scan, rotation: float, dpi: int,
                   region: tuple[float, float, float, float] | None = None) -> list[Line]:
        """Erkannte Zeilen im Koordinatensystem der gedrehten Seite (Einheiten der Seite); mit [region] nur dieser Ausschnitt."""
        import pymupdf

        zoom = dpi / scan.units_per_inch
        gray = scan.page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom).prerotate(rotation), colorspace=pymupdf.csGRAY, alpha=False)
        norm = normalize_background(gray, dpi)
        if dpi == self.options.dpi:
            norm = self._straighten(norm, rotation, dpi)
        dx = dy = 0
        if region is not None:  # Ausschnitt in Pixeln, auf das Bild begrenzt
            scale = dpi / scan.units_per_inch
            dx, dy = max(int(region[0] * scale), 0), max(int(region[1] * scale), 0)
            cx1, cy1 = min(int(region[2] * scale), norm.w), min(int(region[3] * scale), norm.h)
            if cx1 - dx < 8 or cy1 - dy < 8:
                return []
            rows = [norm.samples[y * norm.stride + dx:y * norm.stride + cx1] for y in range(dy, cy1)]
            norm = pymupdf.Pixmap(pymupdf.csGRAY, cx1 - dx, cy1 - dy, b"".join(rows), False)
        pix = pymupdf.Pixmap(pymupdf.csRGB, norm)  # Tesseract in MuPDF liest nur RGB
        pix.set_dpi(dpi, dpi)
        try:
            data = pix.pdfocr_tobytes(language=self._lang, tessdata=str(self.options.tessdata))
        except Exception as exc:  # MuPDF meldet fehlende/defekte Sprachdateien als RuntimeError
            raise OcrError(f"Texterkennung fehlgeschlagen: {exc}") from exc
        factor = scan.units_per_inch / 72  # OCR-PDF hat 72 Einheiten je Zoll
        ox, oy = dx * scan.units_per_inch / dpi, dy * scan.units_per_inch / dpi
        lines: list[Line] = []
        with pymupdf.open("pdf", data) as doc:
            for block in doc[0].get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    text = " ".join(span["text"] for span in line["spans"])
                    if text.strip():
                        x0, y0, x1, y1 = line["bbox"]
                        lines.append(Line(x0 * factor + ox, y0 * factor + oy, x1 * factor + ox, y1 * factor + oy, text))
        return lines

    def _straighten(self, pix, rotation: float, dpi: int):
        """Gewölbte Seite geraderücken (Messung je Seite und Drehung einmal, am ausgeglichenen Bild mit voller Auflösung);
        andere Bilder derselben Seite (Vorschau, Abbildungen) folgen über [_follow_bend]."""
        if not self.options.dewarp or not _has_numpy():
            return pix
        from . import dewarp

        if rotation not in self._bends:
            self._bends[rotation] = (dewarp.measure(dewarp.to_array(pix), dpi), dpi)
            bend = self._bends[rotation][0]
            if bend is not None:
                log.info("OCR: Seite gewölbt (%d Zeilen, bis %.1f Zeilenabstände), wird geradegerückt", bend.lines, bend.max_shift)
        return self._follow_bend(pix, rotation, dpi)

    def _follow_bend(self, pix, rotation: float, dpi: int):
        """Pixmap derselben Seite (beliebige Auflösung) so geraderücken wie die erkannte Seite."""
        bend, measured_dpi = self._bends.get(rotation, (None, 0))
        if bend is None:
            return pix
        from . import dewarp

        return dewarp.to_pixmap(dewarp.apply(dewarp.to_array(pix), bend, dpi / measured_dpi), pix)

    def _fix_initials(self, scan: _Scan, rotation: float, lines: list[Line]) -> list[Line]:
        """Initialen: den Bereich rechts davon allein erkennen (siehe `ocr_layout.InitialSpot`). Von unten nach oben, damit die
        Zeilennummern der übrigen Stellen gültig bleiben."""
        for spot in sorted(find_initials(lines), key=lambda s: s.index, reverse=True):
            self._check_cancel()
            lines = apply_initial(lines, spot, self._ocr_lines(scan, rotation, self.options.dpi, spot.region))
        return lines

    def _score(self, lines: list[Line]) -> float:
        """Anteil der Funktionswörter: aufrechter Text ~0,2–0,4, auf dem Kopf erkannter Unsinn ~0."""
        words = [w.lower() for ln in lines for w in re.findall(r"[^\W\d_]+", ln.text)]
        if not words:
            return 0.0
        if not self._words:  # Sprachen ohne Wortliste (Japanisch, Chinesisch, Koreanisch): Anteil sinnvoller Zeilen
            return sum(1 for ln in lines if is_good_line(ln.text)) / max(len(lines), 1) * 0.2
        return sum(1 for w in words if w in self._words) / len(words)

    def _decide_language(self, lines: list[Line]) -> bool:
        """Sprache an genug Text bestimmen und ab jetzt nur noch sie benutzen. True, wenn sich die Sprache geändert hat."""
        if self._decided:
            return False
        text = "\n".join(ln.text for ln in lines)
        if letters(text) < MIN_DETECT_LETTERS:
            return False
        self._decided = True
        found = detect_language(text)
        code = found if found in self._codes else self._codes[0] if found is None else None
        if code is None:
            log.info("OCR: erkannte Sprache %s ist nicht geladen, bleibe bei %s", found, self._lang)
            return False
        self.detected = code
        self._lang = _BY_CODE[code].tess
        self._words = _WORDS.get(code, frozenset())
        return True

    def _measure(self, scan: _Scan) -> float | None:
        """Drehung, die die Zeilen waagrecht legt (Grad, auf dem Kopf oder nicht), aus einem kleinen Bild; None ohne genug Text."""
        import pymupdf

        zoom = SKEW_DPI / scan.units_per_inch
        gray = scan.page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY, alpha=False)
        norm = normalize_background(gray, SKEW_DPI)
        phi = estimate_skew(norm.samples, norm.w, norm.h, norm.stride, SKEW_DPI)
        if phi is None:
            return None
        return 0.0 if abs(phi) < MIN_SKEW else -phi

    def recognize(self, scan: _Scan) -> Page:
        """Text und Abbildungen einer Seite. Lage und Schräglage werden vorher gemessen (Handyfotos liegen oft quer oder schief,
        die Kamera merkt das bei Aufnahmen senkrecht nach unten nicht); ob die Seite auf dem Kopf steht, entscheidet die OCR."""
        self._check_cancel()
        self._bends = {}  # Drehung → (Wölbung, Auflösung der Messung), nur für diese Seite
        measured = self._measure(scan)
        if measured is None:  # zu wenig Text zum Messen: wie bisher alle vier Lagen probieren
            candidates = [self.rotation] + [r for r in (0.0, 180.0, 90.0, 270.0) if r != self.rotation]
        else:
            upright, flipped = measured % 360, (measured + 180) % 360
            candidates = [flipped, upright] if self.flipped else [upright, flipped]
            candidates += [(measured + 90) % 360, (measured - 90) % 360]  # falls die Messung um 90° danebenliegt
        rotation = candidates[0]
        lines = self._ocr_lines(scan, rotation, self.options.dpi)
        if self._score(lines) < MIN_ORIENTATION:
            best, best_score = rotation, self._score(lines)
            for other in candidates[1:]:
                self._check_cancel()
                score = self._score(self._ocr_lines(scan, other, PROBE_DPI))
                if score > best_score + 0.03:
                    best, best_score = other, score
                if best_score >= MIN_ORIENTATION:
                    break
            if best != rotation:
                rotation = best
                lines = self._ocr_lines(scan, rotation, self.options.dpi)
        self.rotation = rotation
        if measured is not None:
            self.flipped = abs(((rotation - measured) % 360) - 180) < 1
        if self._decide_language(lines):
            lines = self._ocr_lines(scan, rotation, self.options.dpi)
        lines = self._fix_initials(scan, rotation, lines)
        for ln in lines:
            ln.cut = _touches_edge(scan.page, rotation, ln)
        width, height = _rotated_size(scan.page, rotation)
        figures = self._figures(scan, rotation, lines) if self.options.keep_images and self.images is not None else []
        if figures:
            lines = [ln for ln in lines if is_good_line(ln.text) or not any(_inside(ln, f) for f in figures)]
        if self.options.previews:
            self.views.append(self._preview(scan, rotation, lines, width, height))
        page = Page(lines + figures, width, height, ordered=True)
        if self.options.page_numbers:
            page.number = page_number(page) or self._find_page_number(scan, rotation)
        return page

    def _find_page_number(self, scan: _Scan, rotation: float) -> int | None:
        """Seitenzahl, die Tesseract im ganzen Bild übergangen hat (allein stehend, oft im Schatten am Seitenrand): frei stehende
        Zifferngruppen im oberen und unteren Randstreifen eng ausschneiden und einzeln lesen (siehe `page_number_boxes`)."""
        if not _has_numpy():
            return None
        import numpy as np
        import pymupdf

        from . import dewarp

        dpi = self.options.dpi
        zoom = dpi / scan.units_per_inch
        gray = scan.page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom).prerotate(rotation), colorspace=pymupdf.csGRAY, alpha=False)
        a = dewarp.to_array(self._follow_bend(normalize_background(gray, dpi), rotation, dpi))
        for relative in (True, False):
            for crop in page_number_boxes(a, dpi, relative):
                self._check_cancel()
                pix = pymupdf.Pixmap(pymupdf.csGRAY, crop.shape[1], crop.shape[0], np.ascontiguousarray(crop).tobytes(), False)
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                pix.set_dpi(dpi, dpi)
                try:
                    data = pix.pdfocr_tobytes(language=self._lang, tessdata=str(self.options.tessdata))
                except Exception:  # noqa: BLE001 – nur ein Zusatz, die Seite ist schon erkannt
                    return None
                with pymupdf.open("pdf", data) as doc:
                    number = parse_page_number(doc[0].get_text())
                if number is not None:
                    return number
        return None

    def _preview(self, scan: _Scan, rotation: float, lines: list[Line], width: float, height: float) -> PageView:
        """Kleines Graubild der aufgerichteten Seite (JPEG) mit den erkannten Zeilen, für die Prüfansicht."""
        import pymupdf

        zoom = PREVIEW_DPI / scan.units_per_inch
        pix = scan.page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom).prerotate(rotation), colorspace=pymupdf.csGRAY, alpha=False)
        pix = self._follow_bend(pix, rotation, PREVIEW_DPI)  # die Zeilen stammen aus der geraderückten Seite
        return PageView(pix.tobytes("jpeg", jpg_quality=70), width, height,
                        [(ln.x0, ln.y0, ln.x1, ln.y1, ln.text) for ln in lines if ln.text.strip()])

    # --- Abbildungen ----------------------------------------------------------------------------

    def _figures(self, scan: _Scan, rotation: float, lines: list[Line]) -> list[Line]:
        """Abbildungen der Seite als Bild-Zeilen (ausgeschnitten mit höchstens 100 dpi)."""
        import pymupdf

        zoom = MASK_DPI / scan.units_per_inch
        gray = scan.page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom).prerotate(rotation), colorspace=pymupdf.csGRAY, alpha=False)
        pix = self._follow_bend(gray, rotation, MASK_DPI)  # nicht ausgeglichen: dort würden große dunkle Flächen (Fotos) als „kein Papier“ weiß
        scale = MASK_DPI / scan.units_per_inch  # Seiteneinheiten → Pixel
        boxes = [(ln.x0 * scale, ln.y0 * scale, ln.x1 * scale, ln.y1 * scale) for ln in lines if is_good_line(ln.text)]
        regions = find_figures(pix.samples, pix.w, pix.h, pix.stride, boxes, MASK_DPI)
        if not regions:
            return []
        # die gedrehte Seite einmal mit 100 dpi rendern und daraus ausschneiden (bei schiefen Seiten genauer als ein Clip)
        zoom = IMAGE_DPI / scan.units_per_inch
        page = scan.page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom).prerotate(rotation), colorspace=pymupdf.csRGB, alpha=False)
        page = self._follow_bend(page, rotation, IMAGE_DPI)
        crop = IMAGE_DPI / MASK_DPI
        figures: list[Line] = []
        for x0, y0, x1, y1 in regions:
            rect = (x0 / scale, y0 / scale, x1 / scale, y1 / scale)
            data = _cut_out(page, int(x0 * crop), int(y0 * crop), int(x1 * crop), int(y1 * crop))
            if data:
                figures.append(Line(*rect, image=self.images.add(data, "image/jpeg")))
        return figures


PAGE_NUMBER_BAND = 0.12      # oberer/unterer Streifen (Anteil der Höhe), in dem eine Seitenzahl gesucht wird
DIGIT_MIN_INCH = 0.07        # Ziffernhöhe mindestens …
DIGIT_MAX_INCH = 0.2         # … und höchstens (auch Ziffernbreite)
DIGIT_GAP_INCH = 0.06        # Ziffern einer Zahl liegen so dicht beieinander
NUMBER_MAX_INCH = 0.6        # eine Seitenzahl ist höchstens so breit
NUMBER_ALONE_INCH = 0.35     # … und hat so weit keine andere Schwärze neben sich (halb so weit darüber/darunter)
NUMBER_DARK = 90             # feste Schwelle (ausgeglichenes Bild): Druckerschwärze
NUMBER_RELATIVE = 0.65       # Schwelle relativ zur hellsten Umgebung (Ziffern im Schatten)


def _max_filter(a, radius: int):
    """Maximum über ein Quadrat mit Kantenlänge 2·radius+1 (getrennt nach Richtungen, Verschiebungen 1, 2, 4, …)."""
    import numpy as np

    out = a.copy()
    for axis in (0, 1):
        done = 0
        step = 1
        while done < radius:
            s = min(step, radius - done)
            moved = out.copy()
            if axis == 0:
                moved[s:] = np.maximum(moved[s:], out[:-s])
                moved[:-s] = np.maximum(moved[:-s], out[s:])
            else:
                moved[:, s:] = np.maximum(moved[:, s:], out[:, :-s])
                moved[:, :-s] = np.maximum(moved[:, :-s], out[:, s:])
            out = moved
            done += s
            step *= 2
    return out


def page_number_boxes(gray, dpi: int, relative: bool) -> list:
    """Frei stehende Zifferngruppen im oberen und unteren Randstreifen eines ausgeglichenen Graubilds (numpy, uint8), jeweils als
    eng ausgeschnittenes Schwarzweißbild mit weißem Rand, unten zuerst. [relative]: Schwelle relativ zur Umgebung (findet Ziffern
    im Schatten am Seitenrand), sonst feste Schwelle (findet Ziffern direkt auf einem Schattenrand, der sonst mit ihnen verschmilzt)."""
    import numpy as np

    h, w = gray.shape
    band_h = int(PAGE_NUMBER_BAND * h)
    found = []
    for y0 in (h - band_h, 0):
        band = gray[y0:y0 + band_h].astype(np.float32)
        if relative:
            dark = band < NUMBER_RELATIVE * _max_filter(band, int(0.05 * dpi))
        else:
            dark = band < NUMBER_DARK
        mask = dark.astype(np.uint8)
        comps = [c for c in _components(bytearray(mask.tobytes()), w, band_h) if c[4] >= 20]
        digits = sorted(c for c in comps if DIGIT_MIN_INCH * dpi <= c[3] - c[1] + 1 <= DIGIT_MAX_INCH * dpi
                        and c[2] - c[0] + 1 <= DIGIT_MAX_INCH * dpi)
        groups: list[list[int]] = []
        for c in digits:
            g = groups[-1] if groups else None
            if g and c[0] - g[2] < DIGIT_GAP_INCH * dpi and abs(c[1] - g[1]) < 0.05 * dpi:
                groups[-1] = [g[0], min(g[1], c[1]), max(g[2], c[2]), max(g[3], c[3]), g[4] + 1]
            else:
                groups.append([c[0], c[1], c[2], c[3], 1])
        m = NUMBER_ALONE_INCH * dpi
        for x0, gy0, x1, gy1, count in groups:
            if count > 4 or x1 - x0 > NUMBER_MAX_INCH * dpi or x1 - x0 + 1 < 0.3 * (gy1 - gy0 + 1):
                continue  # zu breit für eine Zahl, oder ein dünner Strich (Seitenrand, liest sich als „1“)
            near = [c for c in comps if not (c[0] >= x0 and c[2] <= x1 and c[1] >= gy0 - 2 and c[3] <= gy1 + 2)
                    and c[2] > x0 - m and c[0] < x1 + m and c[3] > gy0 - m / 2 and c[1] < gy1 + m / 2]
            if near:
                continue
            pad = 20
            crop = np.full((gy1 - gy0 + 1 + 2 * pad, x1 - x0 + 1 + 2 * pad), 255, np.uint8)
            crop[pad:-pad, pad:-pad] = np.where(mask[gy0:gy1 + 1, x0:x1 + 1] > 0, 0, 255)
            found.append(crop)
    return found


BACKGROUND_INCH = 0.16  # Kantenlänge der Felder, in denen die Papierhelligkeit geschätzt wird (größer als ein Buchstabenstrich)
PAPER = 200            # nach dem Ausgleich: heller als das gilt als Papier und wird weiß
NO_PAPER = 110         # so dunkel ist kein Papier (schwarzer Scannerbereich, tiefer Schatten am Bundsteg)


def _has_numpy() -> bool:
    try:
        import numpy  # noqa: F401
    except ImportError:
        return False
    return True


def normalize_background(gray, dpi: int):
    """Ungleichmäßige Beleuchtung ausgleichen (Handyfoto, Schatten am Bundsteg, grauer Scan): jeder Punkt wird durch die
    Papierhelligkeit seiner Umgebung geteilt (hellster Wert im Feld). Schwarze Scannerränder werden dabei weiß, weil dort
    der „Hintergrund“ selbst dunkel ist. Ohne numpy bleibt das Bild unverändert."""
    import pymupdf

    try:
        import numpy as np
    except ImportError:
        return gray
    h, w = gray.h, gray.w
    a = np.frombuffer(gray.samples, dtype=np.uint8).reshape(h, gray.stride)[:, :w].astype(np.float32)
    k = max(4, int(BACKGROUND_INCH * dpi))
    hh, ww = -(-h // k), -(-w // k)
    padded = np.pad(a, ((0, hh * k - h), (0, ww * k - w)), mode="edge")
    blocks = padded.reshape(hh, k, ww, k).max(axis=(1, 3))
    no_paper = np.repeat(np.repeat(blocks < NO_PAPER, k, axis=0), k, axis=1)[:h, :w]  # vor dem Ausweiten: nur das Feld selbst
    # Nachbarfelder einbeziehen: ein Feld, das ganz in einem dicken Strich liegt, bekommt die Helligkeit der Umgebung
    grown = np.pad(blocks, 1, mode="edge")
    blocks = np.max([grown[dy:dy + hh, dx:dx + ww] for dy in range(3) for dx in range(3)], axis=0)
    background = np.repeat(np.repeat(blocks, k, axis=0), k, axis=1)[:h, :w]
    out = np.clip(a / np.maximum(background, 1.0) * 255.0, 0, 255)
    out[out > PAPER] = 255
    out[no_paper] = 255  # dort ist kein Papier (Scannerdeckel, Schatten): sonst wird Rauschen zu „Text“
    return pymupdf.Pixmap(pymupdf.csGRAY, w, h, out.astype(np.uint8).tobytes(), False)


def _inside(line: Line, figure: Line) -> bool:
    cx, cy = (line.x0 + line.x1) / 2, line.cy
    return figure.x0 <= cx <= figure.x1 and figure.y0 <= cy <= figure.y1


def _rotated_size(page, rotation: float) -> tuple[float, float]:
    """Breite und Höhe der gedrehten Seite (umschließendes Rechteck, auch bei schiefen Winkeln)."""
    import pymupdf

    box = page.rect * pymupdf.Matrix(1, 1).prerotate(rotation)
    return box.width, box.height


def _touches_edge(page, rotation: float, line: Line) -> bool:
    """Endet die Zeile (links oder rechts) am Rand des Originalbildes? Dann ist sie abgeschnitten, meist ein Stück der
    Nachbarseite, die mit aufs Foto kam."""
    import pymupdf

    turn = pymupdf.Matrix(1, 1).prerotate(rotation)
    origin = (page.rect * turn).tl
    inverse = ~turn
    r = page.rect
    tolerance = EDGE_SHARE * min(r.width, r.height)
    for x in (line.x0, line.x1):
        p = pymupdf.Point(x + origin.x, line.cy + origin.y) * inverse
        if min(p.x - r.x0, r.x1 - p.x, p.y - r.y0, r.y1 - p.y) < tolerance:
            return True
    return False


def _cut_out(pix, x0: int, y0: int, x1: int, y1: int) -> bytes:
    """Rechteck aus einem RGB-Bild als JPEG."""
    import pymupdf

    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, pix.w), min(y1, pix.h)
    if x1 <= x0 or y1 <= y0:
        return b""
    n, stride, data = pix.n, pix.stride, pix.samples
    rows = b"".join(data[y * stride + x0 * n:y * stride + x1 * n] for y in range(y0, y1))
    return pymupdf.Pixmap(pymupdf.csRGB, x1 - x0, y1 - y0, rows, False).tobytes("jpeg", jpg_quality=75)


def estimate_skew(samples: bytes, width: int, height: int, stride: int, dpi: float) -> float | None:
    """Winkel der Textzeilen (Grad, −90…90; 0 = waagrecht, 90 = senkrecht) aus einem ausgeglichenen Graubild. Gemessen an den
    Mittelpunkten buchstabengroßer Flecken: entlang der richtigen Richtung fallen die Mittelpunkte einer Zeile in dasselbe
    Fach (Projektionsprofil, Summe der Quadrate). Ränder, Schatten und Abbildungen stören so kaum. None ohne genug Text.
    Drehen um −Winkel legt die Zeilen waagrecht (auf dem Kopf oder nicht)."""
    table = bytes(1 if v < 128 else 0 for v in range(256))
    dark = bytearray(width * height)
    for y in range(height):
        dark[y * width:(y + 1) * width] = samples[y * stride:y * stride + width].translate(table)
    comps = [c for c in _components(dark, width, height) if c[4] >= 3]
    limit = 0.4 * dpi
    heights = sorted(c[3] - c[1] + 1 for c in comps if 2 <= c[3] - c[1] + 1 <= limit and 2 <= c[2] - c[0] + 1 <= limit)
    if len(heights) < MIN_SKEW_POINTS:
        return None
    mh = heights[len(heights) // 2]
    points = [((x0 + x1) / 2, (y0 + y1) / 2) for x0, y0, x1, y1, _ in comps
              if 0.5 * mh <= y1 - y0 + 1 <= 2 * mh and 0.3 * mh <= x1 - x0 + 1 <= 3 * mh]
    if len(points) < MIN_SKEW_POINTS:
        return None
    step = max(1.0, mh / 2)

    def score(angle: float) -> int:
        r = math.radians(angle)
        c, s = math.cos(r), math.sin(r)
        bins: dict[int, int] = {}
        for x, y in points:
            k = int((y * c - x * s) // step)
            bins[k] = bins.get(k, 0) + 1
        return sum(v * v for v in bins.values())

    coarse = max(range(0, 180, 3), key=score)
    fine = max((coarse + d / 4 for d in range(-12, 13)), key=score)
    return ((fine + 90) % 180) - 90


def paper_level(samples: bytes) -> int:
    """Helligkeit des Papiers: 95. Perzentil der Grauwerte (Papier ist das Hellste, auch wenn der Scannerrand überwiegt)."""
    total = len(samples)
    if not total:
        return 255
    seen = 0
    for value in range(255, -1, -1):
        seen += samples.count(value)
        if seen >= total * 0.05:
            return value
    return 0


def find_figures(samples: bytes, width: int, height: int, stride: int,
                 text_boxes: Sequence[tuple[float, float, float, float]], dpi: float) -> list[tuple[int, int, int, int]]:
    """Rechtecke (Pixel) mit Druckerschwärze außerhalb der Textzeilen: Zeichnungen, Fotos, Zierelemente.
    Flächen, die den Bildrand berühren (Scannerrand, Schatten am Bundsteg), zählen nicht. Graustufenbild, 1 Byte je Punkt.
    „Dunkel“ ist relativ zum Papier (graues Scanpapier, Handyfoto)."""
    limit = int(paper_level(samples) * DARK_SHARE)
    table = bytes(1 if v < limit else 0 for v in range(256))
    dark = bytearray(width * height)
    for y in range(height):
        dark[y * width:(y + 1) * width] = samples[y * stride:y * stride + width].translate(table)
    for x0, y0, x1, y1 in text_boxes:  # Textzeilen ausblenden (mit etwas Rand)
        xa, xb = max(int(x0) - 1, 0), min(int(x1) + 2, width)
        ya, yb = max(int(y0) - 1, 0), min(int(y1) + 2, height)
        if xa < xb:
            blank = bytes(xb - xa)
            for y in range(ya, yb):
                dark[y * width + xa:y * width + xb] = blank
    components = _components(dark, width, height)
    regions: list[list[int]] = []
    min_side, min_area = MIN_FIGURE_INCH * dpi, MIN_FIGURE_AREA * dpi * dpi
    for x0, y0, x1, y1, count in components:
        if x0 == 0 or y0 == 0 or x1 >= width - 1 or y1 >= height - 1:
            continue
        w, h = x1 - x0 + 1, y1 - y0 + 1
        if w < min_side or h < min_side or w * h < min_area or count < MIN_FIGURE_DENSITY * w * h:
            continue
        margin = max(1, int(0.05 * dpi))  # etwas Rand, damit nichts angeschnitten wirkt
        regions.append([max(x0 - margin, 0), max(y0 - margin, 0), min(x1 + 1 + margin, width), min(y1 + 1 + margin, height)])
    # nah beieinander liegende Teile (Zeichnung aus mehreren Strichen) zusammenfassen
    gap = int(0.2 * dpi)
    merged = True
    while merged:
        merged = False
        for i in range(len(regions)):
            for j in range(i + 1, len(regions)):
                a, b = regions[i], regions[j]
                if a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]:
                    regions[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del regions[j]
                    merged = True
                    break
            if merged:
                break
    return [tuple(r) for r in sorted(regions, key=lambda r: (r[1], r[0]))]


def _components(dark: bytearray, width: int, height: int) -> list[tuple[int, int, int, int, int]]:
    """Zusammenhängende dunkle Flächen über Lauflängen (schnell genug ohne numpy). Lücken bis 2 Punkte gelten als verbunden.
    Liefert (x0, y0, x1, y1, Anzahl dunkler Punkte)."""
    parent: list[int] = []
    boxes: list[list[int]] = []

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
            ba, bb = boxes[ra], boxes[rb]
            ba[0], ba[1], ba[2], ba[3] = min(ba[0], bb[0]), min(ba[1], bb[1]), max(ba[2], bb[2]), max(ba[3], bb[3])
            ba[4] += bb[4]

    previous: list[tuple[int, int, int]] = []  # (Anfang, Ende, Nummer) der Läufe der Zeile darüber
    for y in range(height):
        row = dark[y * width:(y + 1) * width]
        runs: list[tuple[int, int, int]] = []
        x = row.find(1)
        while x != -1:
            end = x
            while True:  # Lauf samt Lücken bis 2 Punkte
                stop = row.find(0, end)
                stop = width if stop == -1 else stop
                nxt = row.find(1, stop)
                if nxt != -1 and nxt - stop <= 2:
                    end = nxt
                    continue
                break
            count = row.count(1, x, stop)
            index = len(parent)
            parent.append(index)
            boxes.append([x, y, stop - 1, y, count])
            runs.append((x, stop - 1, index))
            x = row.find(1, stop) if stop < width else -1
        for start, end, index in runs:
            for p_start, p_end, p_index in previous:
                if p_start <= end + 2 and start <= p_end + 2:
                    union(p_index, index)
        previous = runs
    roots: dict[int, list[int]] = {}
    for i in range(len(parent)):
        root = find(i)
        roots[root] = boxes[root]
    return [tuple(b) for b in roots.values()]


# --- Dokumente ----------------------------------------------------------------------------------

def _pdf_scan(page) -> _Scan:
    return _Scan(page, 72.0)


def _image_scan(doc) -> _Scan:
    """Bilddatei als Seite: PyMuPDF rechnet 1 Pixel = 1 Einheit; die Auflösung wird für eine A4-Seite geschätzt."""
    page = doc[0]
    long_side = max(page.rect.width, page.rect.height)
    return _Scan(page, max(long_side / A4_LONG_INCH, 50.0))


def _native_page(page, images: ImageCollector | None) -> Page:
    """Seite mit echtem Text (gemischte PDFs): Zeilen und eingebettete Bilder aus dem PDF, gleiche Absatzlogik wie bei der OCR."""
    from .documents import _MIN_IMAGE_PIXELS, _MIN_IMAGE_POINTS
    from .images import mime_for_extension

    lines: list[Line] = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            x0, y0, x1, y1 = block["bbox"]
            if (images is not None and block.get("image") and min(block.get("width", 0), block.get("height", 0)) >= _MIN_IMAGE_PIXELS
                    and min(x1 - x0, y1 - y0) >= _MIN_IMAGE_POINTS):
                mime = sniff_mime(block["image"]) or mime_for_extension(block.get("ext", ""))
                lines.append(Line(x0, y0, x1, y1, image=images.add(block["image"], mime)))
            continue
        for line in block["lines"]:
            text = "".join(span["text"] for span in line["spans"])
            if text.strip():
                lines.append(Line(*line["bbox"], text))
    return Page(lines, page.rect.width, page.rect.height)


def page_letters(page) -> int:
    return letters(page.get_text())


def pdf_needs_ocr(path: Path | str, mixed: bool = False) -> int:
    """Anzahl der Seiten, die erkannt werden müssten (0 = alles hat Text)."""
    import pymupdf

    with pymupdf.open(path) as doc:
        empty = sum(1 for page in doc if page_letters(page) < MIN_PAGE_LETTERS)
        if mixed:
            return empty
        total = sum(page_letters(page) for page in doc)
        return doc.page_count if total < MIN_PAGE_LETTERS * max(1, doc.page_count) // 4 else 0


def image_files(folder: Path | str) -> list[Path]:
    """JPG/PNG eines Ordners in natürlicher Reihenfolge (Seite2 vor Seite10)."""
    def key(path: Path):
        return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", path.name)]
    return sorted((p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS), key=key)


def is_page_image(data: bytes) -> bool:
    """Bild aus EPUB/DOCX, das eine ganze Seite sein dürfte (kein kleines Zierbild)."""
    size = sniff_size(data)
    return size is not None and min(size) >= MIN_PAGE_IMAGE_PIXELS


@dataclass
class OcrResult:
    text: str
    pages: int = 0          # erkannte Seiten
    language: str | None = None
    views: list[PageView] = field(default_factory=list)  # Seitenbilder und Zeilen für die Prüfansicht


def ocr_document(path: Path | str, images: ImageCollector | None, options: OcrOptions,
                 on_progress: Progress | None = None, cancel: threading.Event | None = None) -> OcrResult:
    """Text eines gescannten Dokuments (PDF, EPUB, DOCX, JPG/PNG) oder eines Ordners mit JPG/PNG. Mit `images` kommen
    Abbildungen als `[[Bild n]]` in den Text (bei `options.keep_images`)."""
    import pymupdf

    path = Path(path)
    engine = OcrEngine(options, images, cancel)
    report = on_progress or (lambda done, total, text: None)

    if path.is_dir():
        files = image_files(path)
        if not files:
            raise OcrError("Der Ordner enthält keine JPG- oder PNG-Bilder.")
        engine.options = replace(options, page_numbers=True)
        pages = []
        for i, file in enumerate(files):
            report(i, len(files), f"Bild {i + 1}/{len(files)}: {file.name}")
            with pymupdf.open(file) as doc:
                pages.append(engine.recognize(_image_scan(doc)))
        report(len(files), len(files), "Fertig")
        # Fotos geraten beim Zuschneiden oder mit zwei Kameras leicht durcheinander: nach gedruckter Seitenzahl sortieren
        order = page_order([p.number for p in pages])
        pages = [pages[i] for i in order]
        views = [engine.views[i] for i in order] if len(engine.views) == len(order) else engine.views
        if order != sorted(order):
            log.info("OCR: Bilder nach Seitenzahl umsortiert: %s", [files[i].name for i in order])
        return OcrResult(build_text(pages), len(files), engine.detected, views)

    ext = path.suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        report(0, 1, path.name)
        with pymupdf.open(path) as doc:
            page = engine.recognize(_image_scan(doc))
        report(1, 1, "Fertig")
        return OcrResult(build_text([page]), 1, engine.detected, engine.views)
    if ext == ".pdf":
        return _ocr_pdf(path, engine, images, options, report)
    if ext in (".epub", ".docx", ".md"):
        return _ocr_embedded(path, engine, images, report)
    raise OcrError(f"Texterkennung für {ext or 'Dateien ohne Endung'} wird nicht unterstützt.")


def _ocr_pdf(path: Path, engine: OcrEngine, images: ImageCollector | None, options: OcrOptions, report: Progress) -> OcrResult:
    import pymupdf

    pages: list[Page] = []
    recognized = 0
    with pymupdf.open(path) as doc:
        total = doc.page_count
        for i, page in enumerate(doc):
            if options.mixed and page_letters(page) >= MIN_PAGE_LETTERS:
                pages.append(_native_page(page, images if options.keep_images else None))
                continue
            report(i, total, f"Seite {i + 1}/{total} wird erkannt…")
            pages.append(engine.recognize(_pdf_scan(page)))
            recognized += 1
    report(total, total, "Fertig")
    return OcrResult(build_text(pages), recognized, engine.detected, engine.views)


def _ocr_embedded(path: Path, engine: OcrEngine, images: ImageCollector | None, report: Progress) -> OcrResult:
    """EPUB/DOCX, deren Seiten Bilder sind: jedes große Bild wird erkannt und durch seinen Text ersetzt, kleine bleiben Bilder."""
    import pymupdf

    from .documents import read_document

    collector = ImageCollector()
    text = read_document(path, collector)
    paragraphs = text.split("\n\n")
    page_ids = [image_id_of_line(p) for p in paragraphs]
    scans = [i for i in page_ids if i is not None and is_page_image(collector.images[i].data)]
    if not scans:
        raise OcrError("Das Dokument enthält keine Seitenbilder, die erkannt werden könnten.")
    out: list[str] = []
    run: list[Page] = []  # aufeinanderfolgende Seitenbilder: gemeinsam, damit Absätze über die Seitengrenze weiterlaufen
    done = 0

    def flush() -> None:
        if run:
            recognized = build_text(run)
            if recognized:
                out.append(recognized)
            run.clear()

    for paragraph, image_id in zip(paragraphs, page_ids):
        if image_id is not None and image_id in scans:
            asset = collector.images[image_id]
            report(done, len(scans), f"Seitenbild {done + 1}/{len(scans)} wird erkannt…")
            with pymupdf.open(stream=asset.data, filetype=(sniff_mime(asset.data) or "image/png").split("/")[1]) as doc:
                run.append(engine.recognize(_image_scan(doc)))
            done += 1
            continue
        flush()
        if image_id is None:
            out.append(paragraph)
        elif images is not None:
            asset = collector.images[image_id]
            out.append(image_token(images.add(asset.data, asset.mime)))
    flush()
    report(len(scans), len(scans), "Fertig")
    return OcrResult("\n\n".join(out), len(scans), engine.detected, engine.views)


def strip_images(text: str) -> str:
    """Alle Bild-Absätze `[[Bild n]]` entfernen (Knopf „Bilder entfernen“)."""
    return "\n\n".join(p for p in text.split("\n\n") if image_id_of_line(p) is None)

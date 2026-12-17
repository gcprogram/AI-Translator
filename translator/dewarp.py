"""Gewölbte Buchseiten geraderücken (Handyfotos: die Zeilen biegen sich zum Bundsteg hin).

Ohne Zusatzpakete außer numpy und so einfach gehalten, dass es sich nach Kotlin übertragen lässt (Gegenstück `OcrDewarp.kt` in
beiden Android-Apps):

1. Die Seite wird in senkrechte Streifen geteilt; in jedem Streifen liegen die Textzeilen dort, wo das Profil der dunklen Punkte
   je Bildzeile ein Maximum hat.
2. Ausgehend vom Streifen mit den meisten Zeilen wird jede Zeile nach links und rechts verfolgt (nächstes Maximum in der Nähe
   der fortgeschriebenen Lage).
3. Die senkrechte Verschiebung (gemessene Höhe minus Höhe im Ausgangsstreifen) wird über die ganze Seite durch ein glattes
   Polynom in x und y beschrieben (kleinste Quadrate, falsch verfolgte Punkte fallen weg); es gilt nur im gemessenen Bereich.
4. Jede Bildspalte wird um diese Verschiebung zurückgeschoben (lineare Interpolation), auch das Seitenbild der Prüfansicht und
   das Bild für die Abbildungen, damit die Lage der Zeilen dazu passt.

Waagrechte Stauchung zum Bundsteg hin bleibt (für die Erkennung unwichtig). Flache Seiten bleiben unverändert.
"""

from __future__ import annotations

from dataclasses import dataclass

STRIPS = 24              # senkrechte Streifen über die Seite
SMOOTH_INCH = 0.04       # Glättung des Profils (etwa halbe Buchstabenhöhe)
MIN_PITCH_INCH = 0.08    # Zeilenabstand mindestens
MAX_PITCH_INCH = 0.5     # … und höchstens
MATCH = 0.35             # Abweichung (in Zeilenabständen), bis zu der ein Maximum im Nachbarstreifen zur Zeile gehört
MIN_POINTS = 4           # so viele Streifen braucht eine Zeile
MIN_BEND = 0.15          # kleinere Abweichungen (in Zeilenabständen) gelten als flach: Seite bleibt, wie sie ist
DARK = 128               # Graustufe, unter der ein Punkt als Druckerschwärze zählt (nach dem Hintergrundausgleich)


@dataclass
class Bend:
    """Ergebnis der Messung: Verschiebung (Quellhöhe − Zielhöhe) als glattes Polynom über die Seite ([_model])."""
    centers: list[float]                       # x der Streifenmitten (Pixel)
    coef: list[float]                          # Koeffizienten zu [_terms]
    box: tuple[float, float, float, float]     # Bereich mit Messwerten (x0, y0, x1, y1): außerhalb gilt der Wert am Rand
    width: int                                 # Größe des gemessenen Bildes (Pixel)
    height: int
    lines: int                                 # verfolgte Zeilen
    max_shift: float                           # größte Verschiebung in Zeilenabständen (im Textbereich)


def _peaks(profile, min_dist: int, threshold: float) -> list[int]:
    """Lokale Maxima über der Schwelle, mindestens [min_dist] auseinander (das höhere gewinnt)."""
    import numpy as np

    n = len(profile)
    cand = [y for y in range(1, n - 1) if profile[y] >= threshold and profile[y] >= profile[y - 1] and profile[y] > profile[y + 1]]
    cand.sort(key=lambda y: -profile[y])
    taken: list[int] = []
    for y in cand:
        if all(abs(y - t) >= min_dist for t in taken):
            taken.append(y)
    return sorted(taken)


def measure(gray, dpi: int) -> Bend | None:
    """Zeilenverlauf messen; None, wenn es zu wenig Zeilen gibt oder die Seite flach ist. [gray]: 2-D-numpy-Array (uint8)."""
    import numpy as np

    h, w = gray.shape
    dark = (gray < DARK).astype(np.float32)
    sw = w / STRIPS
    k = max(int(SMOOTH_INCH * dpi), 1)
    kernel = np.ones(k, dtype=np.float32) / k
    min_dist = max(int(MIN_PITCH_INCH * dpi * 0.8), 2)
    peaks: list[list[int]] = []
    for s in range(STRIPS):
        p = dark[:, int(s * sw):int((s + 1) * sw)].sum(axis=1)
        p = np.convolve(p, kernel, mode="same")
        top = float(np.percentile(p, 95))
        found = _peaks(p, min_dist, max(0.3 * top, 0.04 * sw)) if top > 0 else []
        peaks.append(found)
    diffs = [b - a for found in peaks for a, b in zip(found, found[1:]) if MIN_PITCH_INCH * dpi <= b - a <= MAX_PITCH_INCH * dpi]
    if len(diffs) < 10:
        return None
    pitch = float(np.median(diffs))
    centers = [(s + 0.5) * sw for s in range(STRIPS)]
    ref = max(range(STRIPS), key=lambda s: (len(peaks[s]), -abs(s - STRIPS / 2)))
    if len(peaks[ref]) < 3:
        return None

    def follow(start_y: float, step: int) -> dict[int, float]:
        """Zeile vom Ausgangsstreifen aus in eine Richtung verfolgen."""
        seen = {ref: start_y}
        s, y, slope, misses = ref, start_y, 0.0, 0
        while 0 <= s + step < STRIPS and misses < 2:
            s += step
            guess = y + slope
            options = [p for p in peaks[s] if abs(p - guess) <= MATCH * pitch]
            if options:
                best = min(options, key=lambda p: abs(p - guess))
                slope = 0.5 * slope + 0.5 * (best - y) if misses == 0 else (best - y) / (misses + 1)
                y = best
                seen[s] = float(best)
                misses = 0
            else:
                y = guess
                misses += 1
        return seen

    # Beobachtungen: (x, Zielhöhe, Verschiebung) aller verfolgten Punkte; Zielhöhe = Lage der Zeile im Ausgangsstreifen
    obs: list[tuple[float, float, float]] = []
    count = 0
    for start in peaks[ref]:
        pts = follow(start, 1)
        pts.update(follow(start, -1))
        if len(pts) < MIN_POINTS:
            continue
        count += 1
        obs += [(centers[s], float(start), y - start) for s, y in pts.items()]
    if count < 3:
        return None
    coef = _fit(obs, w, h, pitch)
    if coef is None:
        return None
    # Das Polynom gilt nur, wo gemessen wurde; außerhalb (Ränder, Nachbarseite) würde es davonlaufen
    box = (min(o[0] for o in obs), min(o[1] for o in obs), max(o[0] for o in obs), max(o[1] for o in obs))
    max_shift = max(abs(_model(coef, x, y, w, h)) for x, y, _ in obs) / pitch
    if max_shift < MIN_BEND:
        return None
    return Bend(centers, coef, box, w, h, count, max_shift)


DEG_X = 4                # Glattes Modell der Verschiebung: Polynom in x bis zu diesem Grad …
DEG_Y = 2                # … mal Polynom in y bis zu diesem Grad
OUTLIER = 0.3            # Beobachtungen, die mehr als so viele Zeilenabstände vom Modell abweichen, fallen weg (falsch verfolgt)


def _terms(x: float, y: float, w: int, h: int) -> list[float]:
    u, v = 2 * x / w - 1, 2 * y / h - 1
    return [u ** i * v ** j for i in range(DEG_X + 1) for j in range(DEG_Y + 1)]


def _model(coef: list[float], x: float, y: float, w: int, h: int) -> float:
    return sum(c * t for c, t in zip(coef, _terms(x, y, w, h)))


def _solve(a: list[list[float]], b: list[float]) -> list[float] | None:
    """Lineares Gleichungssystem (Gauß mit Pivotsuche); None, wenn es singulär ist."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            return None
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                if f:
                    m[r] = [x - f * y for x, y in zip(m[r], m[col])]
    return [m[i][n] / m[i][i] for i in range(n)]


def _fit(obs: list[tuple[float, float, float]], w: int, h: int, pitch: float) -> list[float] | None:
    """Kleinste Quadrate (Normalgleichungen, leicht gedämpft), dreimal mit Wegfall der Ausreißer."""
    keep = obs
    coef: list[float] | None = None
    for _ in range(4):
        n = (DEG_X + 1) * (DEG_Y + 1)
        if len(keep) < 3 * n:
            return coef
        ata = [[0.0] * n for _ in range(n)]
        atb = [0.0] * n
        for x, y, d in keep:
            t = _terms(x, y, w, h)
            for i in range(n):
                atb[i] += t[i] * d
                for j in range(n):
                    ata[i][j] += t[i] * t[j]
        for i in range(n):
            ata[i][i] += 1e-6 * len(keep)
        coef = _solve(ata, atb)
        if coef is None:
            return None
        keep = [o for o in obs if abs(_model(coef, o[0], o[1], w, h) - o[2]) <= OUTLIER * pitch]
    return coef


def apply(img, bend: Bend, scale: float = 1.0):
    """Bild nach der Messung geraderücken (gleiche Größe; über den Rand hinaus gilt der Randpunkt: weiße Füllung würde im nicht
    ausgeglichenen Bild die geschätzte Papierhelligkeit verfälschen und Text zu Abbildungen machen). [img]: numpy-Array (h, w) oder
    (h, w, Kanäle), uint8; [scale]: Pixel dieses Bildes je Pixel des gemessenen (andere Auflösung, z. B. für das Seitenbild)."""
    import numpy as np

    h, w = img.shape[:2]
    ys = np.arange(h, dtype=np.float64)
    # Verschiebung je Streifenmitte und Bildzeile aus dem Modell (in Pixeln dieses Bildes); dazwischen linear
    x0, y0, x1, y1 = bend.box
    v = 2 * np.clip(ys / scale, y0, y1) / bend.height - 1
    offsets = np.empty((len(bend.centers), h), dtype=np.float64)
    for s, x in enumerate(bend.centers):
        u = 2 * min(max(x, x0), x1) / bend.width - 1
        acc = np.zeros(h, dtype=np.float64)
        k = 0
        for i in range(DEG_X + 1):
            for j in range(DEG_Y + 1):
                acc += bend.coef[k] * u ** i * v ** j
                k += 1
        offsets[s] = acc * scale
    centers = np.array(bend.centers, dtype=np.float64) * scale
    out = np.empty_like(img)
    for x in range(w):
        i = int(np.clip(np.searchsorted(centers, x) - 1, 0, len(centers) - 2))
        t = float(np.clip((x - centers[i]) / (centers[i + 1] - centers[i]), 0.0, 1.0))
        src = ys + offsets[i] * (1 - t) + offsets[i + 1] * t
        top = np.floor(src).astype(np.int64)
        frac = (src - top).astype(np.float32)
        frac = np.where(top < 0, 0, np.where(top > h - 2, 1, frac)).astype(np.float32)
        topc = np.clip(top, 0, h - 2)
        col = img[:, x].astype(np.float32)
        if col.ndim == 2:  # mehrere Kanäle
            frac = frac[:, None]
        val = col[topc] * (1 - frac) + col[topc + 1] * frac
        out[:, x] = np.clip(val + 0.5, 0, 255).astype(np.uint8)
    return out


def to_array(pix):
    """PyMuPDF-Pixmap (ohne Alpha) als numpy-Array (h, w) oder (h, w, n)."""
    import numpy as np

    a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.stride)[:, :pix.w * pix.n]
    return a.reshape(pix.h, pix.w) if pix.n == 1 else a.reshape(pix.h, pix.w, pix.n)


def to_pixmap(a, like):
    """numpy-Array zurück in eine Pixmap mit dem Farbraum von [like]."""
    import pymupdf

    pix = pymupdf.Pixmap(like.colorspace, a.shape[1], a.shape[0], a.tobytes(), False)
    if like.xres:
        pix.set_dpi(like.xres, like.yres)
    return pix

"""Liest TXT, MD, PDF, DOCX, EPUB und HTML und liefert Text mit Markdown-artiger Absatzstruktur."""
from __future__ import annotations

import logging
import posixpath
import re
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

from .chunking import heading_level
from .images import (MAX_IMAGE_BYTES, ImageCollector, image_id_of_line, image_token, is_remote_source, mime_for_extension,
                     sniff_mime)

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = (".txt", ".md", ".pdf", ".docx", ".epub", ".html", ".htm")
_TERMINAL_PUNCTUATION = tuple(".!?…:;»«\"”’)。！？」』")

# Überschriften ohne Auszeichnung (reiner Text, PDF, DOCX ohne Formatvorlagen)
_PART_WORDS = r"part|book|teil|buch|partie|livre|parte|libro"
_CHAPTER_WORDS = (r"chapter|kapitel|chapitre|cap[ií]tulo|capitolo|prologue?|prolog|epilogue?|epilog|"
                  r"pr[oó]logo|ep[ií]logo|prelude|interlude|appendix|anhang|preface|vorwort|nachwort|"
                  r"foreword|afterword|introduction|einleitung|conclusion|schlusswort|contents|inhalt")
_PART_RE = re.compile(rf"^(?:{_PART_WORDS})\b.{{0,60}}$", re.IGNORECASE)
_CHAPTER_RE = re.compile(rf"^(?:{_CHAPTER_WORDS})\b.{{0,60}}$", re.IGNORECASE)
_NUMBER_RE = re.compile(r"^(?:\d{1,3}|[IVXLC]{1,7})[.)]?$")
_MAX_HEADING_CHARS = 80
_MAX_SUBTITLE_CHARS = 60
_PAGE_MARGIN = 0.08  # oberer/unterer Seitenstreifen (Anteil der Höhe), in dem Seitenzahlen stehen
_MIN_IMAGE_PIXELS = 40  # kleinere Bilder (Linien, Zierpunkte) gehören nicht zur Übersetzung
_MIN_IMAGE_POINTS = 20


def read_document(path: Path | str, images: ImageCollector | None = None) -> str:
    """Mit `images` werden Bilder aus EPUB, DOCX, PDF, HTML und Markdown gesammelt und stehen als Absatz `[[Bild n]]` an ihrer Stelle
    im Text; ohne bleiben sie unberücksichtigt."""
    path = Path(path)
    ext = path.suffix.lower()
    readers = {
        ".txt": lambda: _read_text(path), ".md": lambda: _read_markdown(path, images), ".pdf": lambda: _read_pdf(path, images),
        ".docx": lambda: _read_docx(path, images), ".epub": lambda: _read_epub(path, images),
        ".html": lambda: _read_html(path, images), ".htm": lambda: _read_html(path, images),
    }
    if ext not in readers:
        raise ValueError(f"Dateiformat {ext or '(ohne Endung)'} wird nicht unterstützt.")
    return mark_headings(readers[ext]().strip())


def _normalize_newlines(text: str) -> str:
    """Windows-Zeilenenden (\\r\\n) und alte Mac-Enden (\\r) zu \\n: Absätze erkennt der Rest nur an Leerzeilen (\\n\\n)."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return _normalize_newlines(raw.decode(encoding))
        except UnicodeDecodeError:
            continue
    return _normalize_newlines(raw.decode("utf-8", errors="replace"))


# Bilder in Markdown: ![Text](Adresse "Titel"), mit Verweis darum ([![Text](Bild)](Ziel)) oder als HTML <img src="…">
_MD_TITLE = r"""(?:\s+(?:"[^"]*"|'[^']*'))?"""
_MD_IMAGE = re.compile(
    rf"\[\s*!\[[^\]]*\]\(\s*(?:<(?P<l1>[^>]*)>|(?P<l2>[^)\s]*)){_MD_TITLE}\s*\)\s*\]\([^)]*\)"
    rf"|!\[[^\]]*\]\(\s*(?:<(?P<p1>[^>]*)>|(?P<p2>[^)\s]*)){_MD_TITLE}\s*\)"
    r"""|<img\b[^>]*?\bsrc\s*=\s*(?:"(?P<h1>[^"]*)"|'(?P<h2>[^']*)')[^>]*>""", re.IGNORECASE)
_MD_SOURCE_GROUPS = ("l1", "l2", "p1", "p2", "h1", "h2")


def _markdown_image(source: str, folder: Path, images: ImageCollector) -> int | None:
    """Nummer des Bildes zu einem Verweis in Markdown: eingebettet, im Netz oder als Datei (relativ zur MD-Datei)."""
    source = source.strip()
    if is_remote_source(source):
        return images.add_source(source)
    try:
        file = folder / unquote(source.split("#")[0].split("?")[0])
        data = file.read_bytes() if file.is_file() and file.stat().st_size <= MAX_IMAGE_BYTES else b""
    except OSError:
        data = b""
    mime = sniff_mime(data) if data else None
    if mime is None:
        images.failed.append(source[:200])  # Datei fehlt oder ist kein Bild
        return None
    return images.add(data, mime)


def _read_markdown(path: Path, images: ImageCollector | None) -> str:
    """Wie Text; Bilder (`![](…)`, `<img>`) werden zu eigenen Absätzen `[[Bild n]]`. Ohne `images` entfallen sie, damit das
    Sprachmodell keine Dateipfade übersetzt. Ein Bild mitten im Absatz steht dahinter."""
    out: list[str] = []
    for paragraph in re.split(r"\n[ \t]*\n", _read_text(path)):
        sources: list[str] = []

        def take(match: re.Match) -> str:
            sources.append(next((match.group(name) for name in _MD_SOURCE_GROUPS if match.group(name)), ""))
            return ""

        cleaned = "\n".join(line for line in _MD_IMAGE.sub(take, paragraph).splitlines() if line.strip())
        if cleaned.strip():
            out.append(cleaned)
        for source in sources:
            image_id = _markdown_image(source, path.parent, images) if images is not None and source else None
            if image_id is not None:
                out.append(image_token(image_id))
    return "\n\n".join(out)


def _join_paragraphs(paragraphs: list[str]) -> str:
    """Absätze verbinden; ein Absatz, der über einen Seitenumbruch läuft, wird wieder zusammengesetzt."""
    result: list[str] = []
    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if (result and not heading_level(result[-1]) and image_id_of_line(result[-1]) is None
                and not result[-1].endswith(_TERMINAL_PUNCTUATION) and paragraph[0].islower()):
            result[-1] += " " + paragraph
        else:
            result.append(paragraph)
    return "\n\n".join(result)


def _read_pdf(path: Path, images: ImageCollector | None = None) -> str:
    import pymupdf

    blocks: list[tuple[str, float, bool]] = []  # (Text, mittlere Schriftgröße, liegt am Seitenrand)
    with pymupdf.open(path) as doc:
        for page in doc:
            margin = page.rect.height * _PAGE_MARGIN
            for block in page.get_text("dict", sort=True)["blocks"]:
                if block.get("type") != 0:  # Bild: als Platzhalter an der Stelle im Lesefluss
                    if images is not None and block.get("image"):
                        x0, y0, x1, y1 = block["bbox"]
                        if (min(block.get("width", 0), block.get("height", 0)) >= _MIN_IMAGE_PIXELS
                                and min(x1 - x0, y1 - y0) >= _MIN_IMAGE_POINTS):
                            mime = sniff_mime(block["image"]) or mime_for_extension(block.get("ext", ""))
                            blocks.append((image_token(images.add(block["image"], mime)), 0.0, False))
                    continue
                lines = [[sp for sp in line["spans"] if sp["text"].strip()] for line in block["lines"]]
                lines = [line for line in lines if line]
                if not lines:
                    continue
                text = " ".join(" ".join(sp["text"].strip() for sp in line) for line in lines)
                spans = [sp for line in lines for sp in line]
                chars = sum(len(sp["text"]) for sp in spans)
                at_edge = block["bbox"][3] < margin or block["bbox"][1] > page.rect.height - margin
                blocks.append((text, sum(sp["size"] * len(sp["text"]) for sp in spans) / chars, at_edge))
    return _join_paragraphs(_mark_pdf_headings(blocks))


def _looks_like_heading(text: str) -> bool:
    return len(text) <= _MAX_HEADING_CHARS and "\n" not in text and not text.endswith(_TERMINAL_PUNCTUATION)


def _mark_pdf_headings(blocks: list[tuple[str, float, bool]]) -> list[str]:
    """Kurze Blöcke mit deutlich größerer Schrift als der Fließtext werden Überschriften;
    die größte Schrift ist Ebene 1 (höchstens bis Ebene 3). Seitenzahlen am Rand fallen weg."""
    if not blocks:
        return []
    chars_by_size: Counter[int] = Counter()
    for text, size, _ in blocks:
        chars_by_size[round(size)] += len(text)
    body_size = chars_by_size.most_common(1)[0][0]
    blocks = [b for b in blocks if not (b[2] and b[0].strip("-–— ").isdigit() and round(b[1]) <= body_size)]
    heading_sizes = sorted({round(size) for text, size, _ in blocks
                            if round(size) >= body_size * 1.15 and _looks_like_heading(text)}, reverse=True)
    paragraphs = []
    for text, size, _ in blocks:
        if round(size) in heading_sizes and _looks_like_heading(text):
            text = f"{'#' * min(heading_sizes.index(round(size)) + 1, 3)} {text}"
        paragraphs.append(text)
    return paragraphs


def mark_headings(text: str) -> str:
    """Erkennt Kapitelüberschriften im Text ('Kapitel 3', 'CHAPTER ONE', '12', 'DER ANFANG') und macht sie
    zu Markdown ('# Kapitel 3'). Enthält der Text schon Überschriften (Formatvorlagen, Schriftgröße, .md),
    bleibt er unverändert."""
    paragraphs = text.split("\n\n")
    if any(heading_level(p) for p in paragraphs):
        return text
    kinds: dict[int, str] = {}
    for i, paragraph in enumerate(p.strip() for p in paragraphs):
        if not _looks_like_heading(paragraph):
            continue
        if _PART_RE.match(paragraph):
            kinds[i] = "part"
        elif _CHAPTER_RE.match(paragraph) or _NUMBER_RE.match(paragraph):
            kinds[i] = "chapter"
        elif paragraph.isupper() and len(paragraph.split()) >= 2 and sum(c.isalpha() for c in paragraph) >= 3:
            kinds[i] = "chapter"
    if not kinds:
        return text
    chapter_level = 2 if "part" in kinds.values() else 1
    out: list[str] = []
    merged = -1
    for i, paragraph in enumerate(paragraphs):
        if i == merged:
            continue
        if i in kinds:
            title = paragraph.strip()
            following = paragraphs[i + 1].strip() if i + 1 < len(paragraphs) else ""
            if (i + 1) not in kinds and _is_subtitle(following):
                title, merged = f"{title} – {following}", i + 1  # 'Kapitel 1' + 'Der Anfang' = eine Überschrift
            paragraph = f"{'#' * (1 if kinds[i] == 'part' else chapter_level)} {title}"
        out.append(paragraph)
    return "\n\n".join(out)


def _is_subtitle(text: str) -> bool:
    return (0 < len(text) <= _MAX_SUBTITLE_CHARS and "\n" not in text and text[0].isupper()
            and len(text.split()) <= 8 and not text.endswith(_TERMINAL_PUNCTUATION))


def _read_docx(path: Path, images: ImageCollector | None = None) -> str:
    from docx import Document
    from docx.table import Table

    document = Document(path)
    blocks: list[str] = []
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            for row in item.rows:
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    blocks.append(" | ".join(cells))
            continue
        text = item.text.strip()
        if text:
            style = item.style.name if item.style is not None else ""
            if style == "Title":
                text = f"# {text}"
            elif style.startswith("Heading"):
                digits = re.search(r"\d+", style)
                text = f"{'#' * min(int(digits.group()) if digits else 1, 6)} {text}"
            blocks.append(text)
        if images is not None:  # Bilder des Absatzes (DrawingML und älteres VML) hinter dem Text
            # eingebettet (embed, VML id) oder nur verlinkt (link)
            xpath = (".//*[local-name()='blip']/@*[local-name()='embed' or local-name()='link']"
                     " | .//*[local-name()='imagedata']/@*[local-name()='id']")
            for rel_id in item._p.xpath(xpath):
                part = document.part.related_parts.get(rel_id)
                if part is not None and part.blob:
                    blocks.append(image_token(images.add(part.blob, sniff_mime(part.blob) or part.content_type)))
                    continue
                rel = document.part.rels.get(rel_id)
                if rel is not None and rel.is_external:
                    image_id = images.add_source(rel.target_ref)
                    if image_id is not None:
                        blocks.append(image_token(image_id))
    return "\n\n".join(blocks)


def _epub_image(by_name: dict, chapter_name: str, source: str):
    """Das Bild-Element des Buches zu einem src-Wert: relativ zum Kapitel, absolut ab Archivwurzel oder (Notbehelf) per Dateiname."""
    target = unquote(source.split("#")[0])
    candidates = [posixpath.normpath(posixpath.join(posixpath.dirname(chapter_name), target)), target.lstrip("/")]
    for name in candidates:
        if name in by_name:
            return by_name[name]
    return next((item for name, item in by_name.items() if name.endswith("/" + posixpath.basename(target))), None)


_EPUB_TEXT_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "img", "image"]
_EPUB_BLOCK_TAGS = ["div", "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "table", "blockquote", "section"]
# Verzeichnisseiten, die im Manifest, aber nicht im Spine stehen: ihr Text steht schon im Buch und würde doppelt übersetzt
_EPUB_TOC_NAME = re.compile(r"^(?:toc|nav|ncx|contents?|sommaire|table[-_ ]?(?:des[-_ ]?mati[eè]res|of[-_ ]?contents))\b", re.IGNORECASE)


def _is_epub_document(item) -> bool:
    """Textdatei des Buches. ebooklib erkennt nur Dateien mit Medientyp application/xhtml+xml; Bücher, die ihre
    .html-Kapitel als text/html eintragen (falsch, aber verbreitet), wurden sonst übersehen."""
    import ebooklib
    from ebooklib import epub

    if isinstance(item, (epub.EpubNav, epub.EpubNcx)) or "nav" in (getattr(item, "properties", None) or []):
        return False
    media = (item.media_type or "").lower()
    return (item.get_type() == ebooklib.ITEM_DOCUMENT or media in ("application/xhtml+xml", "text/html")
            or posixpath.splitext(item.get_name())[1].lower() in (".xhtml", ".html", ".htm"))


def _epub_documents(book) -> list:
    """Die Textdateien des Buches: erst in Lesereihenfolge (Spine), danach alle weiteren aus dem Manifest.
    Manche Bücher führen im Spine nur das Titelblatt, die Kapitel stehen nur im Manifest: wer allein dem Spine folgt, liest dann keinen Text."""
    in_spine = [book.get_item_with_id(idref) for idref, _ in book.spine]
    items = [i for i in in_spine if i is not None and _is_epub_document(i)]
    listed = {i.get_name() for i in items}
    for item in book.get_items():
        name = item.get_name()
        if name not in listed and _is_epub_document(item) and not _EPUB_TOC_NAME.match(posixpath.basename(name)):
            items.append(item)
            listed.add(name)
    return items


def _epub_tags(content: bytes) -> list:
    """Die Absatz- und Bild-Tags eines Kapitels. Gelesen wird mit XML- und HTML-Parser, der mit mehr Text gewinnt:
    Der XML-Parser bricht bei einem Fehler (ungeschlossenes <br>, &nbsp;) ab und verliert den Rest; der HTML-Parser ist toleranter."""
    import warnings

    from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

    best, best_chars = [], -1
    for parser in ("lxml-xml", "lxml"):
        with warnings.catch_warnings():  # XHTML mit dem HTML-Parser zu lesen ist hier Absicht (Rückfall bei kaputtem XML)
            warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
            soup = BeautifulSoup(content, parser)
        found = soup.find_all(_EPUB_TEXT_TAGS)
        chars = sum(len(t.get_text()) for t in found if t.name not in ("img", "image"))
        if chars > best_chars:
            best, best_chars, best_soup = found, chars, soup
    for br in best_soup.find_all("br"):  # Zeilenumbruch: sonst klebt „Wort<br/>Wort“ zusammen
        br.replace_with("\n")
    if best_chars > 0:
        return best
    # Kein <p>/<h*>: Text steht in <div>s, <span>s oder direkt im <body>
    soup = BeautifulSoup(content, "lxml")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    leaves = [t for t in soup.find_all(["div"] + _EPUB_TEXT_TAGS[-2:])
              if t.name in ("img", "image") or not t.find(_EPUB_BLOCK_TAGS)]
    if any(t.name not in ("img", "image") and t.get_text().strip() for t in leaves):
        return leaves
    return [soup.body] if soup.body is not None and soup.body.get_text().strip() else leaves


def _list_item_text(tag) -> str:
    """Text eines Listenpunkts ohne darin verschachtelte Listen: deren Punkte stehen als eigene Absätze dahinter."""
    return "".join(s for s in tag.find_all(string=True) if s.find_parent("li") is tag)


def _html_blocks(tags: list, image_for) -> list[str]:
    """Absätze aus den Tags eines Kapitels (EPUB) oder einer HTML-Seite. Überschriften werden zu `#`; Bilder stehen in
    Dokumentreihenfolge als `[[Bild n]]` zwischen den Absätzen. `image_for(src)` liefert die Bildnummer oder None
    (ohne `image_for` entfallen die Bilder)."""
    blocks: list[str] = []
    for tag in tags:
        if tag.name in ("img", "image"):
            source = tag.get("src") or tag.get("xlink:href") or tag.get("href")
            image_id = image_for(source.strip()) if image_for is not None and source and source.strip() else None
            if image_id is not None:
                blocks.append(image_token(image_id))
            continue
        if tag.name in ("blockquote", "li") and tag.find("p"):
            continue  # Inhalt wird über die enthaltenen <p> erfasst
        if tag.name in ("div", "body"):  # Text ohne Absatz-Tags: Leerzeile = neuer Absatz, einfacher Umbruch = Leerzeichen
            paragraphs = [re.sub(r"\s+", " ", part).strip() for part in re.split(r"\n\s*\n", tag.get_text())]
            blocks.extend(part for part in paragraphs if part)
            continue
        text = re.sub(r"\s+", " ", _list_item_text(tag) if tag.name == "li" else tag.get_text()).strip()
        if not text:
            continue
        if tag.name.startswith("h"):
            text = f"{'#' * int(tag.name[1])} {text}"
        blocks.append(text)
    return blocks


def _read_epub(path: Path, images: ImageCollector | None = None) -> str:
    from ebooklib import epub

    book = epub.read_epub(str(path))
    items = _epub_documents(book)
    if not items:
        log.error("EPUB ohne Textdateien: %s", path)

    by_name = {i.get_name(): i for i in book.get_items() if (i.media_type or "").startswith("image/")} if images else {}
    blocks: list[str] = []
    for item in items:

        def epub_image(source: str, chapter=item.get_name()) -> int | None:
            if is_remote_source(source):
                return images.add_source(source)  # data:-Bild (Base64) oder Link ins Netz
            image_item = _epub_image(by_name, chapter, source)
            if image_item is None or not image_item.get_content():
                return None
            data = image_item.get_content()
            return images.add(data, sniff_mime(data) or image_item.media_type or mime_for_extension(Path(source).suffix))

        blocks.extend(_html_blocks(_epub_tags(item.get_content()), epub_image if images is not None else None))
    if not blocks:
        log.error("EPUB-Extraktion ergab keinen Text: %s", path)
    return "\n\n".join(blocks)


# Teile einer Webseite, die nicht zum Inhalt gehören (Navigation, Formulare, Skripte)
_HTML_NOISE_TAGS = ["script", "style", "noscript", "template", "nav", "aside", "form", "button", "select", "iframe", "object"]
_HTML_NOISE_ROLES = {"navigation", "banner", "contentinfo", "complementary", "search", "menu", "menubar", "toolbar"}


def _is_html_noise(tag) -> bool:
    """Verborgen (`hidden`, `aria-hidden`, `display:none`) oder als Navigation, Kopf-/Fußbereich, Suche ausgezeichnet (`role`)."""
    style = re.sub(r"\s+", "", (tag.get("style") or "").lower())
    return (tag.has_attr("hidden") or (tag.get("aria-hidden") or "").lower() == "true" or "display:none" in style
            or (tag.get("role") or "").lower() in _HTML_NOISE_ROLES)


def _letters(text: str) -> str:
    return re.sub(r"[\W_]+", "", text)


def _is_link_list(tag) -> bool:
    """Eine Liste nur aus Links (Menü, Sprachauswahl, Kategorien, Inhaltsverzeichnis): mindestens zwei Punkte mit Text, und jeder
    Punkt mit Text besteht nur aus Linktext."""
    items = [li for li in tag.find_all("li", recursive=False) if _letters(li.get_text())]
    return len(items) >= 2 and all(_letters(li.get_text()) == _letters("".join(a.get_text() for a in li.find_all("a"))) for li in items)


def _html_content(content: bytes) -> bytes:
    """Der Inhalt einer Webseite ohne Navigation, verborgene Teile und reine Linklisten (Menüs, Kategorien); gibt es `<main>` (sonst genau ein `<article>`), zählt nur
    dieser Teil; sonst fallen Kopf- und Fußzeilen der Seite (`<header>`/`<footer>` außerhalb eines Artikels) weg."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(content, "lxml")  # erkennt die Kodierung (BOM, <meta charset>)
    for tag in soup.find_all(_HTML_NOISE_TAGS):
        tag.decompose()
    for tag in soup.find_all(True):
        if not tag.decomposed and (_is_html_noise(tag) or (tag.name in ("ul", "ol") and _is_link_list(tag))):
            tag.decompose()
    root = soup.find("main")
    if root is None:
        articles = soup.find_all("article")
        root = articles[0] if len(articles) == 1 else None
    if root is None:
        for tag in soup.find_all(["header", "footer"]):
            if not tag.decomposed and tag.find_parent("article") is None:
                tag.decompose()
        root = soup.body or soup
    inner = str(root) if root.name == "body" else f"<body>{root}</body>"
    return f"<html>{inner}</html>".encode("utf-8")


def _read_html(path: Path, images: ImageCollector | None = None) -> str:
    """Eine Webseite (z. B. „Webseite speichern“): Absätze und Überschriften wie ein EPUB-Kapitel. Bilder kommen mit, wenn sie
    neben der Datei liegen (relativer Pfad) oder eingebettet sind (`data:`); Bilder aus dem Netz werden bewusst nicht geladen
    und still übergangen (nicht in `failed`)."""

    def html_image(source: str) -> int | None:
        if source.startswith("data:"):
            return images.add_source(source)
        if is_remote_source(source) or re.match(r"^[a-z][a-z0-9+.-]*:", source, re.IGNORECASE):
            return None  # http(s), //…, file:, javascript: usw.
        return _markdown_image(source, path.parent, images)

    blocks = _html_blocks(_epub_tags(_html_content(path.read_bytes())), html_image if images is not None else None)
    if not blocks:
        log.error("HTML-Extraktion ergab keinen Text: %s", path)
    return "\n\n".join(blocks)

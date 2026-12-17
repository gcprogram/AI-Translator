"""Texterkennung: Layout (Absätze, Spalten, Kopfzeilen, Fußnoten), Abbildungssuche, Sprachdateien und – wenn die
Sprachdatei deu.traineddata im Ordner tessdata/ liegt – eine echte Erkennung an einer erzeugten „gescannten“ Seite."""
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from translator import ocr
from translator.images import ImageCollector, image_ids
from translator.ocr_layout import apply_initial, clean_text, find_initials, Line, Page, build_text, page_number, page_order, follow_order, is_good_line, order_lines, remove_cut_columns, remove_noise

TESSDATA = Path(__file__).resolve().parent.parent / "tessdata"
HAS_GERMAN = (TESSDATA / "deu.traineddata").is_file()

H = 12  # Zeilenhöhe in den Beispielen
PITCH = 16


def body(lines: list[tuple[float, str]], x_right: float = 500, top: float = 100, left: float = 72) -> list[Line]:
    """Zeilen eines Fließtexts: (Einzug, Text); Zeilen mit Einzug 0 und Text, der endet, sind kurz (rechts frei)."""
    result = []
    for i, (indent, text) in enumerate(lines):
        y = top + i * PITCH
        right = x_right if len(text) > 40 else left + indent + len(text) * 5.5
        result.append(Line(left + indent, y, right, y + H, text))
    return result


class LayoutTests(unittest.TestCase):
    def test_paragraphs_from_indent_and_hyphenation(self):
        lines = body([
            (15, "Wir wurden vom grünen Zimmer direkt in einen langen golde-"),
            (0, "nen Korridor teleportiert, der an den Gang erinnerte, den wir"),
            (0, "bei unserer Ankunft betreten hatten."),
            (15, "Donut hob den Blick. »Carl, schau nur! Wir sind im Freien!«"),
            (0, "Neben ihr stieß Mongo ein verunsichertes Krächzen aus."),
            (15, "»Wie enttäuschend«, sagte Donut."),
            (15, "Wände und Boden bestanden aus goldfarbenen Ziegeln. Ein Teppich"),
            (0, "führte zu einer Tür am Ende des One-Night-"),
            (0, "Stand-Gangs, und wir drei blieben stehen und sahen uns um, lange."),
        ])
        text = build_text([Page(lines, 595, 842)])
        paragraphs = text.split("\n\n")
        self.assertEqual(4, len(paragraphs), text)
        self.assertIn("goldenen Korridor", paragraphs[0])
        self.assertEqual("»Wie enttäuschend«, sagte Donut.", paragraphs[2])
        self.assertIn("One-Night-Stand-Gangs", paragraphs[3])

    def test_page_order(self):
        self.assertEqual([1, 2, 0], page_order([3, 1, 2]))
        # Kapitelanfang ohne Zahl, hinter Seite 63 fotografiert, obwohl 64 folgt: wird 62
        self.assertEqual([1, 0, 2, 3], page_order([63, None, 64, 65]))
        self.assertEqual([0, 1, 2], page_order([10, None, 12]))           # Lücke dazwischen
        self.assertEqual([1, 2, 0, 3], page_order([5, None, None, 6]))   # zwei ohne Zahl, Reihenfolge bleibt
        self.assertEqual([0, 1, 2], page_order([3, 4, None]))           # am Ende: danach
        self.assertEqual([0, 1, 2, 3], page_order([None, None, 1, 2]))  # am Anfang: davor
        self.assertEqual([0, 1, 2], page_order([7, None, None]))        # nur eine Zahl: nichts ändern
        # verlesene Zahl weit weg (Inhaltsverzeichnis) zählt nicht
        self.assertEqual(list(range(9)), page_order([None, None, None, 76, 5, None, 7, None, 9]))

    def test_page_number_from_lines(self):
        body = [Line(50, 100 + 22 * i, 600, 120 + 22 * i, "Sie befanden sich vor einem Auditorium im Inneren") for i in range(20)]
        self.assertEqual(63, page_number(Page(body + [Line(300, 860, 330, 880, "63")], 700, 900)))
        self.assertEqual(12, page_number(Page([Line(300, 20, 340, 40, "– 12 –")] + body, 700, 900)))
        self.assertIsNone(page_number(Page(body + [Line(300, 860, 330, 880, "XII")], 700, 900)))  # nur arabische Ziffern
        self.assertIsNone(page_number(Page(body + [Line(300, 600, 330, 620, "63")], 700, 900)))   # nicht am Rand
        self.assertIsNone(page_number(Page(body, 700, 900)))

    @unittest.skipUnless(ocr._has_numpy(), "numpy fehlt")
    def test_page_number_boxes(self):
        import numpy as np

        img = np.full((3000, 2000), 255, np.uint8)
        for row in range(20):  # Fließtext in der Mitte
            img[600 + row * 80:626 + row * 80, 200:1800] = 30
        img[2850:2880, 960:978] = 30   # „6“
        img[2850:2880, 984:1002] = 30  # „3“
        img[2800:2860, 20:23] = 30     # Strich am Seitenrand (keine Ziffer)
        img[2840:2900, 1600:1617] = 30  # Ziffer neben einer Zeile …
        img[2850:2870, 1650:1900] = 30  # … ist keine Seitenzahl
        boxes = ocr.page_number_boxes(img, 300, True)
        self.assertEqual(1, len(boxes))
        self.assertEqual((30 + 40, 42 + 40), boxes[0].shape)
        self.assertEqual(0, boxes[0][25, 25])
        # direkt auf einem Schattenrand: relativ verschmilzt die Zahl mit dem Rand, mit fester Schwelle nicht
        img[2885:3000, :] = 150
        self.assertEqual(1, len(ocr.page_number_boxes(img, 300, False)))

    def test_initial_spanning_two_lines(self):
        # Tesseract las „»W|as in aller Welt“ als eine hohe Zeile „)) WW in aller Welt“; rechts davon wird neu erkannt
        lines = [
            Line(50, 300, 600, 340, ")) WW in aller Welt geht da nur vor sich?«, wunderte"),
            Line(110, 322, 400, 340, "sich Gaoshun."),
        ] + [Line(50, 345 + 22 * i, 600, 365 + 22 * i, "Sie befanden sich vor einem Auditorium im Inneren") for i in range(6)]
        spots = find_initials(lines)
        self.assertEqual(1, len(spots))
        spot = spots[0]
        self.assertEqual((0, [1], "W", True), (spot.index, spot.followers, spot.letter, spot.quote))
        right = [Line(108, 302, 600, 320, "7/as in aller Welt geht da nur vor sich?«, wunderte"), Line(110, 322, 400, 340, "sich Gaoshun.")]
        out = apply_initial(lines, spot, right)
        self.assertEqual("»Was in aller Welt geht da nur vor sich?«, wunderte", out[0].text)
        self.assertEqual(("sich Gaoshun.", 50), (out[1].text, out[1].x0))
        self.assertEqual(len(lines), len(out))
        text = build_text([Page(out, 700, 900)])
        self.assertTrue(text.startswith("»Was in aller Welt geht da nur vor sich?«, wunderte sich Gaoshun."), text)
        # liefert die neue Erkennung kaum Text, bleibt alles, wie es war
        self.assertIs(lines, apply_initial(lines, spot, [Line(108, 302, 200, 320, "as")]))

    def test_initial_beside_tall_line(self):
        # entzerrte Seite: zwei hohe Zeilen nebeneinander, links Initiale samt zweiter Zeile, rechts die erste ohne „W“
        body = [Line(50, 400 + 22 * i, 600, 420 + 22 * i, "Sie befanden sich vor einem Auditorium im Inneren") for i in range(6)]
        lines = [Line(120, 300, 400, 342, "as in aller Welt geht da nur vor sich?«, wunderte"),
                 Line(50, 300, 260, 345, "» We Gaoshun.")] + body
        spots = find_initials(lines)
        self.assertEqual([(1, [0], "W", True)], [(s.index, s.followers, s.letter, s.quote) for s in spots])
        right = [Line(118, 302, 600, 320, "as in aller Welt geht da nur vor sich?«, wunderte"), Line(118, 322, 400, 340, "sich Gaoshun.")]
        out = apply_initial(lines, spots[0], right)
        self.assertEqual(["»Was in aller Welt geht da nur vor sich?«, wunderte", "sich Gaoshun."], [ln.text for ln in out[:2]])

    def test_tall_heading_is_no_initial(self):
        lines = [Line(50, 100, 600, 160, "Lehrstunde im Inneren Palast")] + [
            Line(50, 200 + 22 * i, 600, 220 + 22 * i, "Sie befanden sich vor einem Auditorium im Inneren") for i in range(6)]
        self.assertEqual([], find_initials(lines))
        # gewölbte Zeilen, zu einer hohen verschmolzen: ganzes Wort statt Initiale
        merged = [Line(50, 300, 600, 340, "Passives Einkommen ist keine Lösung EL"), Line(110, 322, 400, 340, "sich Gaoshun.")] + lines[1:]
        self.assertEqual([], find_initials(merged))

    def test_hyphenation_with_misread_capital(self):
        # „seuf-“ + „Zend“: Tesseract las das z groß; ein kleiner Wortteil vor dem Strich heißt Trennung, nicht Bindestrichwort
        lines = body([
            (15, "Maomao resignierte also und beschloss, wenngleich seuf-"),
            (0, "Zend, einen Brief nach Hause zu schicken. Eine x-"),
            (0, "Achse und das E-"),
            (0, "Mail blieben, wie sie waren, auch am Ende der langen Zeile."),
        ])
        text = build_text([Page(lines, 595, 842)])
        self.assertIn("wenngleich seufzend, einen Brief", text)
        self.assertIn("x-Achse", text)
        self.assertIn("E-Mail", text)

    def test_short_line_with_sentence_end_closes_paragraph_without_indent(self):
        lines = body([
            (0, "Der erste Absatz hat keinen Einzug, aber eine kurze letzte"),
            (0, "Zeile am Ende."),
            (0, "Der zweite Absatz beginnt ebenfalls ganz links und läuft weiter"),
            (0, "bis hierher."),
        ])
        self.assertEqual(2, len(build_text([Page(lines, 595, 842)]).split("\n\n")))

    def test_centered_motto_stays_together_and_gap_separates_author(self):
        lines = [Line(99, 129, 460, 152, "Wer eine Katze am Schwanz hochhebt, lernt etwas,"),
                 Line(117, 155, 440, 175, "das man auf keine andere Weise lernen kann."),
                 Line(212, 207, 348, 222, "MARK TWAIN")]
        text = build_text([Page(lines, 595, 842)])
        self.assertEqual(["Wer eine Katze am Schwanz hochhebt, lernt etwas, das man auf keine andere Weise lernen kann.",
                          "MARK TWAIN"], text.split("\n\n"))

    def test_paragraph_continues_over_page_break_and_page_numbers_vanish(self):
        first = body([(15, "Der Mann trug einen Smoking und wartete auf uns. Seine Haut war dunkel-")])
        first.append(Line(500, 790, 507, 801, "7"))
        second = [Line(500, 30, 507, 41, "8")] + body([
            (0, "grau, aus seiner Stirn ragten zwei kurze Hörner und er lächelte breit."),
            (15, "Ein neuer Absatz beginnt hier mit Einzug und geht noch etwas weiter."),
        ])
        text = build_text([Page(first, 595, 842), Page(second, 595, 842)])
        paragraphs = text.split("\n\n")
        self.assertEqual(2, len(paragraphs), text)
        self.assertIn("dunkelgrau, aus seiner Stirn", paragraphs[0])
        self.assertNotIn("7", text)
        self.assertNotIn("8", text)

    def test_running_headers_are_removed(self):
        pages = []
        for n in range(4):
            lines = [Line(200, 30, 400, 40, f"DUNGEON CRAWLER CARL {n + 10}")]
            lines += body([(15, f"Seite {n}: Dieser Absatz ist lang genug, um als Fließtext zu gelten, wirklich."),
                           (0, "Und hier endet er.")])
            pages.append(Page(lines, 595, 842))
        text = build_text(pages)
        self.assertNotIn("DUNGEON", text)
        self.assertEqual(4, len(text.split("\n\n")))

    def test_two_columns_are_read_left_then_right(self):
        lines = []
        for i in range(8):
            y = 100 + i * PITCH
            lines.append(Line(300, y, 520, y + H, f"rechts {i} mit genug Text für eine Zeile"))
            lines.append(Line(72, y, 290, y + H, f"links {i} mit genug Text für eine Zeile"))
        lines.append(Line(72, 60, 520, 80, "Ein Titel über beide Spalten hinweg, recht lang"))
        ordered = order_lines(lines)
        texts = [ln.text for ln in ordered]
        self.assertTrue(texts[0].startswith("Ein Titel"))
        self.assertEqual([f"links {i}" for i in range(8)], [t[:7] for t in texts[1:9]])
        self.assertEqual([f"rechts {i}" for i in range(8)], [t[:8] for t in texts[9:17]])

    def test_single_column_with_short_dialogue_lines_is_not_split(self):
        lines = body([(15, "»Hallo«, sagte er."), (15, "»Hallo«, sagte sie und lachte."), (15, "»Na?«"),
                      (15, "Dann gingen beide weiter, ohne noch ein Wort zu sagen, bis zum Tor."), (0, "Ende.")])
        self.assertEqual(1, len({ln.group for ln in order_lines(lines)}))

    def test_footnotes_follow_the_running_paragraph(self):
        lines = body([(15, "Der Text läuft hier¹ und endet nicht auf dieser Seite, sondern geht"),
                      (0, "weiter auf der nächsten Seite, so wie es bei Büchern oft vorkommt, und")], top=100)
        lines += [Line(72, 700, 400, 708, "¹ Eine Fußnote in kleiner Schrift.")]
        second = body([(0, "hier ist der Absatz zu Ende."), (15, "Neuer Absatz nach der Fußnote, lang genug für eine Zeile.")])
        text = build_text([Page(lines, 595, 842), Page(second, 595, 842)])
        paragraphs = text.split("\n\n")
        self.assertEqual(3, len(paragraphs), text)
        self.assertTrue(paragraphs[0].endswith("hier ist der Absatz zu Ende."))
        self.assertEqual("¹ Eine Fußnote in kleiner Schrift.", paragraphs[1])

    def test_noise_from_gutter_and_borders_is_removed(self):
        lines = body([(0, "Ein ganz normaler Satz, der lang genug ist, um als Text zu zählen."),
                      (0, "Noch ein langer Satz, damit der Textbereich klar erkennbar ist.")])
        lines += [Line(20, 100, 25, 112, "|"), Line(20, 120, 30, 132, "4 A"), Line(15, 140, 30, 152, "ue"),
                  Line(300, 300, 330, 312, "| az"), Line(300, 320, 310, 332, "::")]
        kept = [ln.text for ln in remove_noise(lines)]
        self.assertEqual(2, len(kept), kept)

    def test_border_bars_next_to_words_are_dropped(self):
        # Fotorand als „|“ vor/hinter dem Text (Benutzertest 03.12.: „| MINDSET“, „## MILLIONÄR |“)
        self.assertEqual("MINDSET", clean_text("|   MINDSET"))
        self.assertEqual("MILLIONÄR", clean_text("MILLIONÄR | ||"))
        self.assertEqual("Was bedeutet", clean_text("Was bedeutet | ¦"))
        self.assertEqual("", clean_text(" | "))
        self.assertEqual("a|b", clean_text("a|b"))

    def test_large_line_becomes_heading_but_curved_photo_line_does_not(self):
        lines = [Line(72, 60, 200, 90, "Kapitel Eins")]
        lines += body([(15, "Der Fließtext beginnt hier und ist lang genug, um als solcher zu gelten."),
                       (0, "Er geht noch eine Zeile weiter und endet dann."),
                       (15, "Noch ein Absatz, damit die übliche Zeilenhöhe klar ist, lang genug."),
                       (0, "Ende.")], top=110)
        lines.append(Line(72, 200, 500, 240, "us seiner Stirn ragten zwei kurze Hörner er war"))
        text = build_text([Page(lines, 595, 842)])
        self.assertTrue(text.startswith("# Kapitel Eins\n\n"), text)
        self.assertNotIn("# us seiner", text)

    def test_table_rows_keep_cells_apart(self):
        lines = body([(15, "Vor der Tabelle steht ein normaler Absatz, der lang genug ist, gut.")])
        for i, (a, b) in enumerate([("Stufe", "Bonus"), ("1", "5 %"), ("2", "10 %")]):
            y = 140 + i * PITCH
            lines += [Line(72, y, 110, y + H, a), Line(300, y, 340, y + H, b)]
        text = build_text([Page(lines, 595, 842)])
        self.assertIn("Stufe | Bonus", text.split("\n\n"))

    def test_follow_order_merges_pieces_drops_fragments_and_places_figures(self):
        lines = [Line(92, 346, 240, 364, "Neben ihr stieß Mongo"), Line(254, 346, 470, 364, "ein Krächzen aus."),
                 Line(61, 304, 268, 346, "Mordecai - Inkubus."), Line(368, 304, 400, 337, "I A ?"),
                 Line(92, 400, 470, 416, "Nach dem Bild geht der Text weiter, ganz normal."),
                 Line(150, 368, 300, 395, image=7)]
        ordered = follow_order(lines)
        texts = [ln.text if ln.image is None else f"[{ln.image}]" for ln in ordered]
        self.assertEqual(["Neben ihr stieß Mongo ein Krächzen aus.", "Mordecai - Inkubus.", "[7]",
                          "Nach dem Bild geht der Text weiter, ganz normal."], texts)

    def test_good_line(self):
        self.assertTrue(is_good_line("Willkommen auf Ebene 3"))
        for junk in ("wur v", "Ad v", "| az", "4 A", "©. ;", "?x ur. vo", "al g DA"):
            self.assertFalse(is_good_line(junk), junk)

    def test_images_appear_as_tokens(self):
        lines = body([(15, "Ein Absatz vor dem Bild, lang genug, um Fließtext zu sein, ja."), (0, "Ende.")])
        lines.append(Line(100, 200, 300, 400, image=3))
        self.assertEqual([3], image_ids(build_text([Page(lines, 595, 842)])))

    def test_strip_images(self):
        self.assertEqual("A\n\nB", ocr.strip_images("A\n\n[[Bild 1]]\n\nB\n\n[[Bild 2]]"))

    def test_cut_column_of_the_neighbour_page_is_dropped(self):
        lines = body([(15, "Der Haupttext der fotografierten Seite steht hier und ist lang genug."),
                      (0, "Er geht über mehrere Zeilen weiter, so wie man es erwartet, gut."),
                      (0, "Und endet hier.")], x_right=400)
        neighbour = [Line(450, 100 + i * PITCH, 595, 112 + i * PITCH, f"Warum Selbstständige schei {i}", cut=True) for i in range(3)]
        kept = remove_cut_columns(lines + neighbour)
        self.assertEqual(3, len(kept))
        self.assertFalse(any("Warum" in ln.text for ln in kept))

    def test_main_column_stays_even_when_it_touches_the_edge(self):
        lines = [Line(0, 100 + i * PITCH, 500, 112 + i * PITCH, f"Knapp fotografierte Hauptspalte, Zeile {i} mit Text", cut=True)
                 for i in range(4)]
        self.assertEqual(4, len(remove_cut_columns(lines)))


class FigureTests(unittest.TestCase):
    W, HGT, DPI = 200, 280, 36

    def canvas(self) -> bytearray:
        return bytearray([255]) * (self.W * self.HGT)

    def fill(self, img: bytearray, x0, y0, x1, y1, value=0, step=1):
        for y in range(y0, y1):
            for x in range(x0, x1, step):
                img[y * self.W + x] = value

    def test_drawing_is_found_text_and_border_are_not(self):
        img = self.canvas()
        self.fill(img, 60, 50, 110, 100, step=2)    # Zeichnung (Schraffur)
        self.fill(img, 20, 150, 180, 156)            # Textzeile (ausgeblendet)
        self.fill(img, 0, 200, 40, 280)              # Scannerrand am Bildrand
        self.fill(img, 120, 200, 170, 201)           # dünner Strich
        regions = ocr.find_figures(bytes(img), self.W, self.HGT, self.W, [(20, 150, 180, 156)], self.DPI)
        self.assertEqual(1, len(regions))
        x0, y0, x1, y1 = regions[0]
        self.assertTrue(x0 <= 60 and y0 <= 50 and x1 >= 110 and y1 >= 100, regions)

    def test_frame_without_content_is_no_figure(self):
        img = self.canvas()
        self.fill(img, 40, 40, 160, 41)
        self.fill(img, 40, 120, 160, 121)
        self.fill(img, 40, 40, 41, 121)
        self.fill(img, 159, 40, 160, 121)
        self.assertEqual([], ocr.find_figures(bytes(img), self.W, self.HGT, self.W, [], self.DPI))

    def test_nearby_parts_are_merged(self):
        img = self.canvas()
        self.fill(img, 40, 40, 70, 80)
        self.fill(img, 74, 40, 104, 80)
        self.assertEqual(1, len(ocr.find_figures(bytes(img), self.W, self.HGT, self.W, [], self.DPI)))


@unittest.skipUnless(ocr._has_numpy(), "numpy fehlt")
class NormalizeTests(unittest.TestCase):
    def test_dark_scanner_area_turns_white_and_text_stays(self):
        import pymupdf

        w, h = 300, 200
        data = bytearray([215]) * (w * h)        # graues Papier
        for y in range(h):
            for x in range(0, 60):
                data[y * w + x] = 20 + (x * 7 + y * 13) % 30  # verrauschter schwarzer Rand
        for y in range(100, 104):
            for x in range(120, 260):
                data[y * w + x] = 40                # Schrift
        gray = pymupdf.Pixmap(pymupdf.csGRAY, w, h, bytes(data), False)
        out = ocr.normalize_background(gray, 300).samples
        self.assertEqual(255, out[50 * w + 30])     # Rand
        self.assertEqual(255, out[50 * w + 200])    # Papier
        self.assertLess(out[101 * w + 200], 100)    # Schrift


class _Files(BaseHTTPRequestHandler):
    routes: dict[str, bytes] = {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        body_bytes = self.routes.get(self.path)
        self.send_response(200 if body_bytes is not None else 404)
        self.send_header("Content-Length", str(len(body_bytes or b"")))
        self.end_headers()
        self.wfile.write(body_bytes or b"")


class LanguageFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_catalog_has_requested_languages(self):
        self.assertEqual(["de", "en", "fr", "es", "ja", "zh", "ko"], [lang.code for lang in ocr.LANGUAGES])
        self.assertEqual("chi_sim.traineddata", ocr.language("zh").filename)

    def test_installed_and_download(self):
        self.assertEqual([], ocr.installed_languages(self.dir))
        http = ThreadingHTTPServer(("127.0.0.1", 0), _Files)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        _Files.routes = {"/fra.traineddata": b"x" * 1000}
        try:
            with mock.patch.object(ocr, "TESSDATA_URL", f"http://127.0.0.1:{http.server_address[1]}/{{name}}.traineddata"):
                ocr.download_language("fr", self.dir)
        finally:
            http.shutdown()
        self.assertEqual(["fr"], ocr.installed_languages(self.dir))

    def test_engine_without_language_files_explains(self):
        with self.assertRaises(ocr.OcrError):
            ocr.OcrEngine(ocr.OcrOptions(languages=["de"], tessdata=self.dir))

    def test_image_files_in_natural_order(self):
        for name in ("Seite10.png", "Seite2.jpg", "Seite1.JPEG", "notiz.txt"):
            (self.dir / name).write_bytes(b"")
        self.assertEqual(["Seite1.JPEG", "Seite2.jpg", "Seite10.png"], [p.name for p in ocr.image_files(self.dir)])


SAMPLE = [
    "Kapitel Eins",
    "",
    "Der alte Mann ging langsam die Straße hinunter und dachte an die Zeit, als er noch jung war und",
    "die Welt ihm offen stand. Er hatte viele Pläne gehabt, aber nur wenige davon hatte er verwirklicht.",
    "Nun war es zu spät, und das wusste er auch.",
    "    Am Ende der Straße stand ein kleines Haus mit einem roten Dach. Dort wohnte seine Schwester,",
    "die er seit vielen Jahren nicht mehr gesehen hatte. Er klopfte an die Tür und wartete geduldig.",
]


def _scanned_pdf(path: Path, pages: int = 1, rotate_second: bool = False, text_page: bool = False, angle: float = 0) -> None:
    """PDF, dessen Seiten nur Bilder sind (wie ein Scan); optional zweite Seite auf dem Kopf oder als echte Textseite;
    `angle` dreht alle Bildseiten (wie ein schief oder quer aufgenommenes Foto)."""
    import pymupdf

    out = pymupdf.open()
    for n in range(pages):
        src = pymupdf.open()
        page = src.new_page(width=595, height=842)
        y = 90
        for line in SAMPLE:
            size = 20 if line.startswith("Kapitel") else 11
            page.insert_text((72, y), line, fontsize=size, fontname="tiro")
            y += 30 if line.startswith("Kapitel") else 16
        page.draw_rect(pymupdf.Rect(200, 400, 330, 520), color=(0, 0, 0), fill=(0.2, 0.2, 0.2))  # Abbildung
        if text_page and n == 1:
            out.insert_pdf(src)
            continue
        rotation = (180 if rotate_second and n == 1 else 0) + angle
        pix = page.get_pixmap(matrix=pymupdf.Matrix(200 / 72, 200 / 72).prerotate(rotation))
        target = out.new_page(width=pix.w * 72 / 200, height=pix.h * 72 / 200)
        target.insert_image(target.rect, stream=pix.tobytes("png"))
    out.save(path)


class SkewTests(unittest.TestCase):
    def measure(self, angle: float) -> float | None:
        import pymupdf

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.pdf"
            _scanned_pdf(path, angle=angle)
            with pymupdf.open(path) as doc:
                pix = doc[0].get_pixmap(dpi=100, colorspace=pymupdf.csGRAY)
                if ocr._has_numpy():
                    pix = ocr.normalize_background(pix, 100)
                return ocr.estimate_skew(pix.samples, pix.w, pix.h, pix.stride, 100)

    def test_upright_slanted_and_sideways_pages_are_measured(self):
        for angle, expected in ((0, 0), (7, 7), (-4, -4), (90, 90), (95, -85)):
            measured = self.measure(angle)
            self.assertIsNotNone(measured)
            diff = abs(((measured - expected) + 90) % 180 - 90)
            self.assertLess(diff, 1.0, f"Drehung {angle}: gemessen {measured}, erwartet {expected}")

    def test_blank_page_gives_none(self):
        self.assertIsNone(ocr.estimate_skew(bytes([255]) * 10000, 100, 100, 100, 100))


@unittest.skipUnless(HAS_GERMAN, "tessdata/deu.traineddata fehlt (Texterkennung nicht geprüft)")
class RecognitionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.options = ocr.OcrOptions(languages=["de"], tessdata=TESSDATA)

    def tearDown(self):
        self.tmp.cleanup()

    def test_scanned_pdf_with_upside_down_page_and_figure(self):
        path = self.dir / "scan.pdf"
        _scanned_pdf(path, pages=2, rotate_second=True)
        self.assertEqual(2, ocr.pdf_needs_ocr(path))
        images = ImageCollector()
        progress = []
        result = ocr.ocr_document(path, images, self.options, on_progress=lambda d, n, t: progress.append((d, n)))
        text = result.text
        self.assertEqual(2, text.count("Am Ende der Straße stand ein kleines Haus"), text)
        self.assertIn("geduldig", text)
        self.assertIn("Er hatte viele Pläne gehabt", text)
        self.assertGreaterEqual(len(images.images), 1)
        self.assertIn((2, 2), progress)
        self.assertEqual("de", result.language)
        self.assertEqual(2, len(result.views))  # Seitenbilder für die Prüfansicht
        self.assertTrue(result.views[1].image.startswith(b"\xff\xd8"))
        self.assertTrue(any("Schwester" in line[4] for line in result.views[1].lines))

    def test_sideways_and_slanted_photos_are_turned_upright(self):
        for angle in (90, 266, 6):
            path = self.dir / f"foto{angle}.pdf"
            _scanned_pdf(path, angle=angle)
            text = ocr.ocr_document(path, None, self.options).text
            self.assertIn("seine Schwester", text, f"Drehung {angle}: {text}")
            self.assertIn("Er hatte viele Pläne gehabt", text, f"Drehung {angle}: {text}")

    def test_mixed_pdf_only_recognizes_pages_without_text(self):
        path = self.dir / "mixed.pdf"
        _scanned_pdf(path, pages=2, text_page=True)
        self.assertEqual(0, ocr.pdf_needs_ocr(path))
        self.assertEqual(1, ocr.pdf_needs_ocr(path, mixed=True))
        options = ocr.OcrOptions(languages=["de"], tessdata=TESSDATA, mixed=True, keep_images=False)
        result = ocr.ocr_document(path, ImageCollector(), options)
        self.assertEqual(1, result.pages)
        self.assertEqual(2, result.text.count("seine Schwester"), result.text)

    def test_image_folder_and_single_image(self):
        import pymupdf

        _scanned_pdf(self.dir / "a.pdf")
        folder = self.dir / "bilder"
        folder.mkdir()
        with pymupdf.open(self.dir / "a.pdf") as doc:
            doc[0].get_pixmap(dpi=200).save(folder / "seite1.png")
            doc[0].get_pixmap(dpi=200).save(folder / "seite2.png")
        result = ocr.ocr_document(folder, None, self.options)
        self.assertEqual(2, result.pages)
        self.assertEqual(2, result.text.count("rotes Dach") + result.text.count("roten Dach"), result.text)
        single = ocr.ocr_document(folder / "seite1.png", None, self.options)
        self.assertIn("seine Schwester", single.text)

    def test_docx_with_page_images(self):
        import pymupdf
        from docx import Document

        _scanned_pdf(self.dir / "a.pdf")
        with pymupdf.open(self.dir / "a.pdf") as doc:
            doc[0].get_pixmap(dpi=200).save(self.dir / "seite.png")
        document = Document()
        document.add_paragraph("Vorwort aus echtem Text.")
        document.add_picture(str(self.dir / "seite.png"))
        document.save(self.dir / "scan.docx")
        result = ocr.ocr_document(self.dir / "scan.docx", ImageCollector(), self.options)
        self.assertTrue(result.text.startswith("Vorwort aus echtem Text."), result.text)
        self.assertIn("seine Schwester", result.text)


if __name__ == "__main__":
    unittest.main()

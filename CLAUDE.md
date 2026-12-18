# AI-Translator – Projektkontext für Claude

Offline-Dokumentübersetzer (Tkinter) gegen einen LM-Studio-Server, Modell `google.translategemma-4b-it`
(Kontext ca. 8192 Token). Abgespalten aus einem früheren kombinierten Translator/Chat-Client
(Original zuletzt im Repo `gcprogram/Python`, Ordner `AIChat-Client`, Commit `217b144`).
Der Chat-Teil lebt jetzt in `gcprogram/AI-Chat-MCP`.

## Regeln des Besitzers
- **Kein Name, keine E-Mail im Code, in Commits, READMEs oder Kommentaren.** Git-Identität ist die
  GitHub-noreply-Adresse (global gesetzt) – nicht ändern. Vor jedem Push `git log --format='%an %ae'` prüfen.
- Nach erfolgreichen Tests immer committen und pushen (ohne Nachfrage; vorher Autoren prüfen, s. o.). Commit-Nachrichten englisch, Code-Kommentare/UI deutsch.
- Alle Dateien im Unix-Format (LF), siehe `.gitattributes`; nur `*.bat`, `*.cmd`, `*.ps1` dürfen CRLF haben.
- Kommunikation auf Deutsch.

## Entscheidungen
- **Backend bleibt LM Studio über HTTP** (OpenAI-kompatibel). `translator/llm_client.py` ist die Abstraktion;
  eigenständiges Laden des Modells wurde bewusst verworfen (später ggf. `llama-server` als Unterprozess).
- Das TranslateGemma-Template ist in `translator/prompts.py::gemma_prompt()` nachgebildet und läuft über
  `/v1/completions` (Roh-Prompt). Die Jinja-Datei (`jinja_template_aus_LM-Studio.txt`, gitignored) ist nur Referenz.
  **BOS geprüft (03.12., `scripts/check_server.py` gegen LM Studio):** „Hello“ = 2 Prompt-Token, „<bos>Hello“ = 3 → LM Studio ergänzt BOS selbst,
  der Prompt bleibt **ohne** `<bos>`. Probeübersetzung (Fuchs-Satz) korrekt, `finish_reason=stop`.
- **Abschnittsgrenzen: keine Überlappung, sondern Kontext.** Abschnitte überlappen nicht; stattdessen wird der Vorgänger
  (letzte Absätze, ca. 1200 Zeichen, Original + Übersetzung) als bereits beantworteter Gesprächszug vor die Anfrage gestellt
  (`prompts.gemma_prompt(context=...)`, `pipeline.build_context`). Es gibt nichts zusammenzufügen, daher auch kein Abzählen
  von Sätzen (scheitert, wenn ein Modell einen Satz teilt) und keinen zweiten KI-Durchlauf. Kontext nur bei gleicher
  Absatzzahl in Original und Übersetzung (sonst unsichere Zuordnung). Abschaltbar: Einstellungen → Kontext.
  Abschnitte enden an Absätzen, Kapitel (# / ##) beginnen nach Möglichkeit einen neuen Abschnitt.
- **Streaming**: `LLMClient.complete/chat(on_delta=...)` liest SSE; die Pipeline streamt nur den ersten Versuch eines Abschnitts
  (`translate(on_delta=...)`). Das Endergebnis (Retry, Teilung, `#`-Korrektur, Kontext-Echo entfernt) ersetzt den Streamtext;
  Abbrechen wirkt mitten im Abschnitt, der Rest bleibt stehen und steht in der Hinweisliste. Gegen TranslateGemma in LM Studio geprüft.
  Abschaltbar (Einstellungen → Anzeige).
- **Prüfung und Reparatur** (`pipeline.translation_problems`, `repair_chunk`): Nach jedem Abschnitt wird die Absatzzahl gegen das Original geprüft
  (Bildplatzhalter zählen nicht), dazu auffällige Absatzlängen und das Satzende (deutsche Schlussanführung `“` gilt als Schlusszeichen; der
  frühere Fehlalarm löste jedes Mal einen zweiten Durchlauf aus). Passt die Absatzzahl nicht (Modell verschluckt/verschiebt/erfindet Absätze,
  am echten Buch bei ca. 5 % der Abschnitte), wird der Abschnitt gezielt in Absatzgruppen (höchstens 5 Absätze/900 Zeichen, Vorgängergruppe als
  Kontext) neu übersetzt, bei Misserfolg Absatz für Absatz; gelang es, steht „Repariert: …“ (kein offener Mangel, `is_open_note`), sonst bleibt
  ein Hinweis mit Anhaltspunkt aus dem Original (Anfang/Ende). Beide Apps (Chat-App, Karte Translate; Translator-App unter `android/`
  seit 14.12., vorher fehlte ihr die ganze Prüfung/Reparatur) haben dazu den Knopf „Prüfen und reparieren“ (alle Abschnitte, auch alte), eine Hinweisliste und
  „[PRÜFEN …]“-Marken im Export (Schalter); **am Desktop fehlen Knopf und Marken noch** (nur die Prüfung im Lauf). Mit „Fortsetzen“ (abgebrochene Läufe) hat das nichts zu tun.
- **Sicherungsdatei** (`translator/session.py`, Knöpfe „Sitzung speichern…/laden…“): ZIP `*.aitrans.zip` mit `session.json` (Abschnitte, offene Abschnitte,
  Sprachen, Glossar, Version 1) und `images/<Nr>.<Endung>`; **dasselbe Format** wie `SessionFile.kt` in AI-Chat-MCP (Handy ↔ PC fortsetzen).
  `core/src/test/resources/session_from_desktop.aitrans.zip` dort ist eine von Python geschriebene Datei, die der Kotlin-Test liest. Formatänderung = Version erhöhen.
- **Server-URL statt IP/Port** (Python `Config.server_url`, Android `Config.serverUrl`; `normalize_server_url`/`normalizeServerUrl` nehmen "192.168.0.10:1234",
  "http://pc:1234/v1", https usw.). Alte `config.json`/Einstellungen mit `ip`/`port` werden beim Laden übernommen.
- **Lokale Modelle ohne LM Studio.** Katalog (gleiche Liste in `translator/catalog.py` und `core/ModelCatalog.kt`): TranslateGemma 4B Q4_K_S (2,4 GB, Handy und PC) und 12B Q4_K_S
  (6,9 GB, nur PC: 16 GB RAM, am Handy ausgeblendet), Quelle mradermacher auf Hugging Face. **Handy:** Einstellungen → „Modell auf dem Gerät“ → Laden (OkHttp,
  Teildatei `.part`, Fortsetzen per Range, Größe gegen die Servermeldung geprüft, Vordergrunddienst), Datei im app-eigenen `getExternalFilesDir("models")`,
  danach läuft sie über das schon vorhandene llama.cpp-JNI. **PC:** `translator/engine.py` lädt einmalig `llama-server` (CPU-Paket der neuesten llama.cpp-Veröffentlichung von
  GitHub, gesucht per API: ältere Pakete werden dort gelöscht, ein fester Build hielte nicht) nach `engine/`, Modelle nach `models/`, und startet ihn als Unterprozess
  (`-np 1 -c 8192`, nur 127.0.0.1) beim ersten Übersetzen; er bleibt bis zum Programmende. `llm_client.py` bleibt unverändert (OpenAI-kompatibel). Einstellungen:
  Auswahl „Lokal“/„Server“, Dialog „Modelle herunterladen…“ (`dialogs.ModelDialog`). `models/`, `engine/`, `llama-server.log` stehen in der `.gitignore`.
  **Noch nicht an einem echten Modell geprüft:** Download von Hugging Face/GitHub, Start von llama-server und eine echte Übersetzung (Tests: lokaler HTTP-Server, Stub-Prozess).
- **Umwandeln** (`ocr_dialog.ConvertDialog`, Knopf „Umwandeln…“ am Desktop, früher „MD/TXT umwandeln…“; `translator/convert.py` bleibt für Tests): ein Dokument (MD/TXT, auch PDF/DOCX/EPUB/HTML; gespeicherte, außerhalb bearbeitete Übersetzung) wird mit `read_document`
  gelesen (Überschriften mit `#`, Windows-Kodierung/Zeilenenden werden erkannt) und über `save_document` als TXT/MD/DOCX/PDF/EPUB geschrieben. Bilder fehlen (MD enthält keine);
  für die App gibt es das noch nicht (dort nur Export aus der Sitzung).
- **Ordner umwandeln** (nur Desktop; Knopf „Ganzen Ordner umwandeln…“ im Umwandeln-Dialog, `ocr_dialog.FolderConvertDialog`; Logik ohne GUI in `convert.py`:
  `find_documents`, `plan_targets`, `convert_folder` → `FolderResult` mit `report()`; Tests `tests/test_convert.py` `ConvertFolderTest`, `test_gui_ocr.py`):
  alle lesbaren Dokumente (MD/TXT/PDF/DOCX/EPUB/HTML) in ein Format (TXT/MD/DOCX/PDF/EPUB). Entscheidungen: **Unterordner** standardmäßig ja (Häkchen),
  Aufbau wird gespiegelt; **Zielordner** vorgeschlagen neben dem Quellordner „Name (DOCX)“ (nicht darin, damit ein zweiter Lauf die Ergebnisse nicht einliest; liegt
  er doch darin, wird er beim Suchen ausgelassen; gleicher Ordner geht, die Quelle wird nie überschrieben); **vorhandene Zieldateien** bleiben standardmäßig stehen
  („übersprungen“), Häkchen „überschreiben“; zwei Quellen mit gleichem Namen („a.md“, „a.html“) → die spätere heißt „a (html).docx“. Versteckte Dateien/Ordner und
  Word-Sperrdateien `~$…` fallen weg. Fehler je Datei halten den Lauf nicht an; Abbrechen wirkt vor der nächsten Datei. Am Ende im Dialog: Zahlen, Fehler, nicht
  gefundene Bilder, Übersprungenes. Der Arbeits-Thread darf den Dialog nicht halten, und vor dem Start läuft `gc.collect()`: sonst gibt die Speicherbereinigung
  Tk-Variablen im falschen Thread frei („Tcl_AsyncDelete“, im Testlauf aufgetreten). Geprüft an einem kleinen Ordner (HTML mit Bildordner, MD, TXT, EPUB, PDF, defekte DOCX).
- **Stapelübersetzung** (13.12.; Desktop: Knopf „Stapel übersetzen…“, `batch_dialog.BatchDialog`; Logik ohne GUI `translator/batch.py`: `plan_batch`, `translate_document`,
  `batch_translate` → `BatchResult.report()`; Tests `tests/test_batch.py` mit Fake-Modell, `test_gui_ocr.py`; Chat-App: Karte Translate, Kern `Batch.kt`, Tests `BatchTest` 1:1):
  eine Datei oder ein ganzer Ordner wird ohne Eingriff je Datei übersetzt und gespeichert. Ordnersuche/Zielplanung von „Ordner umwandeln“ (`find_documents`, `plan_targets(suffix=)`).
  Festlegungen: **Zielformat** wählbar, Standard DOCX; **Dateiname** „Name (de).docx“ (Zielsprache in Klammern; Kollision „a (html) (de).docx“); **Zielordner** bei einem Ordner
  daneben „Ordner (de)“ (am Handy darin, die App darf nur dort schreiben; wird beim Suchen ausgelassen), bei einer Datei derselbe Ordner; Unterordner gespiegelt; vorhandene
  Ziele bleiben ohne Häkchen „überschreiben“; Dateien „… (de)“ gelten als frühere Übersetzung. **Übersprungen mit Grund statt OCR-Rückfrage:** Dokumente ohne Text, schon
  in der Zielsprache. **Glossar** nur aus der Datei (kein KI-Vorschlag/keine Rückfrage). Je Datei die normale Pipeline (Spracherkennung, Kontext, Prüfen/Reparieren, Pronomen,
  Bilder); Hinweise im Bericht = offene Hinweise je Abschnitt (`is_open_note`) plus nicht ladbare Bilder. Ein Fehler hält den Lauf nicht an, ein nach allen Wiederholungen
  nicht erreichbarer Server (`LLMError.transient`) schon („Lauf angehalten“). Abbrechen wirkt mitten in der Datei (Streaming), die halbe Datei wird nicht gespeichert.
  Lokales Modell: `gui.prepare_config` startet llama-server auch für den Stapel. Hauptfenster und Stapel sperren sich gegenseitig. **Echt geprüft (14.12.)** am Desktop gegen den llm-server (`translategemma:12b`, Chat-Schnittstelle, eigene CA): Ordner mit MD, TXT in Unterordner
  und deutscher Notiz → 2 übersetzt, Notiz „schon in der Zielsprache“ übersprungen, Text gut (Anführungszeichen kamen als "…" statt „…“), ca. 60–100 s je kurzer Datei.
  Nicht geprüft: Abbrechen und langer Lauf am echten Server. **Translator-App** (`android/`, 14.12.): Menü → „Stapel übersetzen…“ (`ui/BatchScreen.kt`, `MainViewModel.startBatch`,
  `core/Batch.kt`, `io/TreeFiles.kt`, Test `BatchTest`), gleiches Verhalten wie die Chat-App; KI-Glossarvorschläge (Karte zum Bestätigen, nur Chat-Modelle) entfallen im Stapel. Nur kompiliert und JVM-Tests.
- **HTML lesen** (`.html`/`.htm`; `documents._read_html`, Kotlin `DocumentReader.readHtml` in App und Chat, Tests `tests/test_html.py`, `HtmlReaderTest.kt`):
  Datei übersetzen, Umwandeln, Ordner umwandeln, Dateiwähler der Apps (`*/*`). Wiederverwendet den EPUB-Kapitelleser (`_epub_tags`/`epubTags`, Tag-Schleife jetzt
  `_html_blocks`/`htmlBlocks` für beide). Vorher wird die Seite bereinigt (`_html_content`/`htmlContent`): `script/style/nav/aside/form/…` weg, verborgene Teile
  (`hidden`, `aria-hidden`, `display:none`), `role=navigation/banner/…`, **reine Linklisten** (jeder Punkt nur Linktext, ≥ 2 Punkte: Menüs, Sprachauswahl, Kategorien,
  Inhaltsverzeichnis); gibt es `<main>` (sonst genau ein `<article>`), zählt nur das, sonst fallen `<header>/<footer>` außerhalb eines Artikels weg. Listenpunkte ohne
  verschachtelte Listen (vorher doppelt, galt auch für EPUB), `<li>` mit `<p>` wie `<blockquote>`. Kodierung aus BOM/`<meta charset>`.
  **Bilder:** relative Pfade neben der HTML-Datei (wie Markdown, `_markdown_image`) und `data:`; **Bilder aus dem Netz werden bewusst nicht geladen** und still
  übergangen (nicht in `failed`, Wunsch des Benutzers; anders als EPUB/DOCX). Android: Dateiverweise sind über den Dateiwähler nicht erreichbar → `failed`.
  Geprüft am Wikipedia-Artikel „Rotfuchs“ (zwei Bilder lokal daneben, Rest extern): 369 Absätze, Text sauber, Python und Kotlin gleich (367 ohne Bilder).
  Nicht übernommen: Tabellenzellen ohne `<p>` (`td`), `figcaption`, `srcset`/`data-src` (Lazy Loading).
- **DOCX-Export, JPEG mit Farbprofil** (`exporters._docx_image_data`): python-docx erkennt JPEG nur mit JFIF-/Exif-Kopf; Bilder, die mit einem ICC-Profil (APP2)
  beginnen (häufig im Netz, auch in EPUBs), fehlten bisher still in der DOCX. Jetzt wird ein JFIF-Kopf vorangestellt (verlustfrei). Kotlin war nicht betroffen.
- **Prüfen und reparieren:** Knopf in beiden Apps (Chat-App: Karte Translate; Translator-App: Karte „Prüfung“ unter dem Status, `MainViewModel.repair`, Pipeline jetzt
  1:1 wie in AI-Chat-MCP, Test `RepairTest`). Am Desktop läuft die Reparatur nur automatisch im Lauf (`repair`-Pfad in `pipeline.py`).
- **Glossar** (Datei `Begriff: Übersetzung`, Dialog „Glossar…“, `config.glossary_path`) gilt für alle Modelle. Nur Begriffe, die im
  Abschnitt vorkommen, kommen als Satz in den Gemma-Prompt bzw. System-Prompt; fehlt die Übersetzung im Ergebnis, gibt es
  einen Hinweis (und einen Wiederholversuch). TranslateGemma schlägt keine Begriffe vor (kein Chat-Modell), dort pflegt man sie selbst.
- **Bildquellen**: Neben Bildern aus dem Archiv (EPUB/DOCX/PDF) liest der Leser eingebettete `data:`-Bilder (Base64, auch prozentkodiertes SVG) und lädt verlinkte
  `http(s)://`-Bilder aus EPUB (`img`/SVG-`image`) und DOCX (Beziehung mit `TargetMode External`) herunter (`images.ImageCollector.add_source`, Kotlin `addSource`/`downloadImage`):
  nur http/https, 20 s und 25 MB je Bild, höchstens 300 Downloads je Dokument, jede Adresse einmal; Nicht-Bilder (Inhalt wird geprüft) und Fehler werden übersprungen und stehen in
  `ImageCollector.failed` (Hinweis am Ende des Laufs). Abschaltbar im Code (`download=False`), noch nicht in den Einstellungen. TXT hat keine Bilder.
  **Markdown mit Bildern:** Beim Lesen werden `![](…)` (auch mit Titel, `<Pfad mit Leerzeichen>`, Verweis darum) und `<img src>` zu `[[Bild n]]` (Datei neben der MD-Datei, `data:`, Link; ohne Sammlung entfallen
  die Verweise, damit das Modell keine Pfade übersetzt). Beim MD-Export legt `exporters._save_markdown` die Bilder in `<Name>_bilder/bild-<Nr>.<Endung>` neben die Datei und verlinkt sie;
  „MD/TXT umwandeln…“ (`convert_file`) liest sie dadurch mit und schreibt sie in DOCX/PDF/EPUB (Rückgabe: nicht gefundene Verweise, Hinweis im Dialog). **Android:** liest `data:`- und
  Link-Bilder aus MD, Dateiverweise lassen sich über den Dateiwähler nicht auflösen (stehen in `failed`); der MD-Export der App schreibt weiter keine Bilder (Stream statt Ordner).
- **Pronomen Englisch → Deutsch** (`translator/pronouns.py`, Kotlin `core/Pronouns.kt` in App und Chat-Projekt; Einstellung `check_pronouns`/`checkPronouns`, Standard an): TranslateGemma 4B übersetzt „she“ gelegentlich mit „er“.
  (1) Hat der Text nur weibliche Pronomen (ganze Wörter: she/her/hers/herself, ohne he/him/his/himself), steht ein Satz im Anweisungstext (`pronoun_hint`, je Gesprächszug einzeln, also auch beim Kontext).
  (2) Danach ersetzt `fix_pronouns` deterministisch, wenn ein Absatz im Original nur weibliche und in der Übersetzung nur männliche Pronomen hat (er→sie, ihn→sie, ihm→ihr, seine…→ihre…; Absatzweise bei gleicher Absatzzahl, sonst
  über den Abschnitt). Nicht angefasst werden: „sein“ als Verb (ohne Endung nur vor einem großgeschriebenen Wort ersetzt), Absätze mit irgendeinem weiblichen Pronomen in der Übersetzung („er“ ist dann vermutlich „der Hund“).
  Die Ersetzung steht als erledigter Hinweis („Repariert: n Pronomen angepasst“). Nur diese Richtung (nicht umgekehrt: „sie“ ist auch Plural und Anrede). Am echten Modell noch nicht geprüft, ob der Prompt-Satz etwas bringt.
- **Anrede du/Sie** (`translator/address.py`, Kotlin `core/Address.kt` in App und Chat-Projekt; Einstellung `address`, Werte `auto`/`du`/`sie`, Standard `auto` = Modell entscheidet;
  Desktop: Einstellungen → Anrede, App: Einstellungen, Chat: Karte Translate): Bei du/Sie steht ein Satz im Anweisungstext (`address_hint`, je Gesprächszug; bei Nicht-TranslateGemma im
  System-Prompt), nur bei Zielsprache Deutsch und bei englischem Original nur, wenn der Abschnitt „you/your/yours/yourself/yourselves“ enthält. Keine Ersetzung danach (anders als bei den
  Pronomen: „Sie haben“ → „du hast“ ändert das Verb). Nicht über das Glossar: dessen Fehlprüfung findet „Sie“/„du“ in jedem Text („sie“, „durch“) und „you“ passt auf „young“.
  Am echten Modell noch nicht geprüft, ob TranslateGemma 4B dem Satz folgt.
- **Originalsprache erkennen** (`translator/langdetect.py`, Kotlin `core/LanguageDetector.kt` in App und Chat-Projekt; Einstellung `detect_language`/`detectLanguage`, Standard an): Vor dem Lauf
  wird die Sprache aus dem Text bestimmt (ohne Zusatzpaket: Schrift, bei lateinischer Schrift Funktionswörter aus 18 Sprachen, Stichprobe aus Anfang/Mitte/Ende); sie überstimmt die Auswahl
  und wird in die Auswahl übernommen. Unklar (zu kurz, gemischt, z. B. Norwegisch/Dänisch) → die gewählte Sprache bleibt. Ist das Original schon in der Zielsprache, stoppt der Lauf mit Hinweis.
  **Dokumente ohne Text** (EPUB/PDF nur aus Bildseiten, gescannt, Comic): `check_has_text` meldet das jetzt; vorher lief die Pipeline ohne Modellaufruf durch und meldete sofort „abgeschlossen“.
  Nur an Beispielsätzen geprüft, nicht an echten Büchern. Für Scans gibt es jetzt die Texterkennung (siehe **OCR**).
- **EPUB-Aufbau** (`documents._epub_documents/_epub_tags`, Kotlin `readEpub` in App und Chat): Gelesen wird zuerst in Spine-Reihenfolge, **danach alle weiteren Textdateien aus dem Manifest**
  (Verzeichnisseiten wie `toc`/`nav`/`sommaire` ausgenommen). Grund: Manche Bücher führen im Spine nur das Titelblatt, die Kapitel (`contenu_1.html` …) stehen nur im Manifest; ein Lesen allein nach
  Spine ergab fast keinen Text. Textdatei = Medientyp `application/xhtml+xml`/`text/html` **oder** Endung `.html/.xhtml/.htm` (ebooklib erkennt sonst nur den ersten Typ). Kapitel ohne `<p>`/`<h*>`
  lesen aus Blatt-`<div>`s oder dem `<body>` (Leerzeile/`<br><br>` = Absatz); `<br>` im Absatz ist ein Leerzeichen; Python parst mit XML- und HTML-Parser und nimmt den mit mehr Text.
  Tests `tests/test_epub.py`, Kotlin `EpubStructureTest`; die Chat-App hat denselben Code, aber keinen eigenen Reader-Test. **Die auslösende französische Datei lag nicht vor**, die Ursache dort ist nicht bestätigt.
- **OCR / Texterkennung** (Desktop: `translator/ocr.py`, `ocr_layout.py`, `ocr_dialog.py`; Tests `tests/test_ocr.py`, `test_gui_ocr.py`):
  **Tesseract aus PyMuPDF** (in MuPDF eingebaut, `Pixmap.pdfocr_tobytes` → OCR-PDF → `get_text("dict")`), keine eigene Exe; nur Sprachdateien aus
  **tessdata_best** (de, en, fr, es, ja, zh=chi_sim, ko; Katalog `ocr.LANGUAGES`) nach `tessdata/` (gitignored, neben der Exe). Gewählt wegen „gut“ für
  de/en: best braucht ~4 s/Seite statt ~1,3 s (fast), Benutzer: Zeit egal. Je Seite: 300 dpi rendern, **Hintergrund ausgleichen** (numpy: Feldmaximum
  0,16 Zoll, Nachbarfelder, Division; Felder dunkler als 110 = kein Papier → weiß: tilgt Scannerdeckel/Schatten, ohne das Rauschen zu Text machte),
  **Lage** über den Anteil Funktionswörter (`langdetect._WORDS`; aufrecht ~0,25, Kopf ~0,02; unter 0,08 werden 180/90/270 bei 150 dpi probiert,
  Startwert = Lage der Vorseite), **Sprache** an der ersten Seite mit ≥150 Buchstaben bestimmen und danach **nur diese** (mit „deu+eng“ wird ü zu ii),
  **Abbildungen**: 36-dpi-Graubild, dunkler als 80 % der Papierhelligkeit (95. Perzentil), gute Textzeilen ausgeblendet, Flächen am Bildrand verworfen,
  ≥0,4 Zoll/0,3 Quadratzoll/8 % Dichte, nah beieinander zusammengefasst, als JPEG mit **100 dpi** ausgeschnitten; Müllzeilen in Abbildungen fallen weg.
  **Layout** (`ocr_layout.build_text`, reine Logik, für Kotlin gedacht): Störzeilen, Seitenzahlen (Rand 12 %), Kopfzeilen (≥3 Seiten gleich), Fußnoten
  (unten, kleiner, abgesetzt → hinter den laufenden Absatz), Reihenfolge bei OCR-Seiten **von Tesseract übernommen** (`follow_order`: eigene Sortierung
  vermischte gewölbte Zeilen), bei echten Textseiten eigene Spaltenerkennung (`order_lines`, senkrechte Lücke, Bänder), Absätze (Einzug 0,8 Zeilenhöhen,
  Abstand 1,6 Zeilenabstände, kurze Zeile mit Satzende, zentrierter Text bleibt zusammen), Trennungen („golde-“+„nen“, „One-Night-“+„Stand“ behält „-“),
  Absatz läuft über Seite/Spalte weiter, Überschriften (≥1,5× Zeilenhöhe, kurz, groß beginnend), Tabellenzellen „ | “.
  **Initialen** (17.12., `find_initials`/`apply_initial`, Kotlin `findInitials`/`applyInitial`, Engine `_fix_initials`): Tesseract liest Zeile plus Initiale als eine hohe Zeile
  und verliert die Buchstaben daneben („»W|as“ → „)) WW“/„y) Ws“). Erkannt an: Zeile ≥1,4× Zeilenhöhe, erstes Wort mit Großbuchstabe ≤2 Zeichen (sonst verschmolzene
  gewölbte Zeilen, vier Fehlalarme an den Fotos vom 02.12.), daneben eingerückte Zeilen innerhalb ihrer Höhe. Der Bereich rechts davon wird allein erkannt
  (Python: Ausschnitt des Pixmaps, Android: `setRectangle`), Buchstabe und Anführungszeichen kommen davor. Geprüft an `AI-Chat-MCP/OCR+TEXT` (gitignored).
  **Bildordner nach Seitenzahl sortiert** (18.12., `ocr_layout.page_number/page_order/parse_page_number`, `ocr.page_number_boxes`, Kotlin `OcrLayout.pageNumber/pageOrder`,
  `OcrImage.pageNumberBoxes`, `OcrDocuments.recognizeImages`; nur Bildordner, PDFs behalten ihre Reihenfolge): Seitenzahl aus den Randzeilen; fehlt sie (Tesseract übergeht allein
  stehende Zahlen im Randschatten oft), werden frei stehende Zifferngruppen im oberen/unteren 12-%-Streifen eng ausgeschnitten und einzeln gelesen (erst Schwelle relativ zur
  hellsten Umgebung, dann fest < 90; dünne Striche zählen nicht, sonst wird der Seitenrand zur „1“). Seiten ohne Zahl bekommen je Lauf freie Nummern: dazwischen, sonst davor,
  am Ende danach (Kapitelanfang hinter 63 fotografiert, obwohl 64 folgt → 62). Ausreißer (> 3×Bildzahl+5 vom Median, z. B. „76“ aus einem Inhaltsverzeichnis) zählen nicht;
  unter zwei Zahlen bleibt die Dateireihenfolge. Seitenbilder der Prüfansicht werden mitsortiert. Geprüft an `OCR+TEXT` (63/64/65 gefunden, Kapitelseite davor) und den Fotos
  vom 02.12. (Reihenfolge bleibt). Kostet ca. 1 s je Bild ohne erkannte Zahl.
  **Android:** Tesseract4Android liest die eng ausgeschnittene „63“ mit `PSM_AUTO`/`PSM_SINGLE_LINE` als „65“ (am PC richtig; Handytest 18.12.: Reihenfolge
  Kapitel, 64, 63, 65) → Ausschnitte mit `PSM_SINGLE_WORD`. Logcat-Zeile „Seitenzahlen […] → Reihenfolge […]“ (Tag `AiTranslatorOcr`/`AiChatOcr`). Dieselbe
  Schwäche im Fließtext („3. Kapitel“ → „5. Kapitel“; Sauvola-Schwelle half, brachte aber neue Fehler) → Zeilen mit Ziffern werden mit
  `PSM_SINGLE_LINE` einzeln nachgelesen (`OcrEngine.rereadDigits`), übernommen nur Ziffern an gleicher Stelle, Rest gleich (`OcrLayout.fixDigits`,
  sonst würden Müllzeilen zu anderem Müll); an den 4 Fotos von `OCR+TEXT` danach nur noch Müll-/Satzzeichen-Abweichungen zum PC, +1 s. Geprüft im Emulator mit `OcrDeviceTest#recognizesRealPhotosIfPresent`.
  **Trennung mit falsch gelesenem Großbuchstaben**: „seuf-“ + „Zend“ → „seufzend“, wenn der Teil vor dem Strich klein ist (≥2 Buchstaben).
  Abläufe: Knopf „Texterkennung (OCR)…“ (Datei oder Bildordner, Sprachen laden, Ergebnis korrigierbar, „Speichern als…“, „Bilder entfernen“, „Übersetzen“);
  „Datei übersetzen…“ fragt bei Dokumenten ohne Text (`check_has_text`) bzw. bei gemischten PDFs (Einstellung `ocr_mixed`, Standard aus = ganzes Dokument
  Text oder Bild) nach und erkennt dann; JPG/PNG werden direkt erkannt. EPUB/DOCX: Bilder ≥700 px gelten als Seiten. Konfig: `ocr_languages`, `ocr_mixed`,
  `ocr_keep_images`. **Geprüft** an `scantest1.pdf` (8 Seiten, Flachbettscan mit schwarzem Rand, Seiten 1–2 auf dem Kopf, 176 s, Text gut bis auf Buchstaben
  im Schatten am Bundsteg) und `scantest2.pdf` (3 Seiten; Seite 3 ein Handyfoto mit gewölbten Zeilen: weitgehend Müll – Entzerrung fehlt). Beide Dateien sind
  gitignored (Buchinhalt). Später gewünscht:
  durchsuchbares PDF als Exportformat.
  **Fotos** (Benutzertest 02.12. mit 9 Buchfotos, gitignored `2026-12-02 Scantest/`): Kamera speichert Aufnahmen senkrecht nach unten oft quer (EXIF=1).
  Deshalb wird vor der OCR der Zeilenwinkel gemessen (`estimate_skew`: Mittelpunkte buchstabengroßer Flecken, Projektionsprofil, 100 dpi; Drehen um −Winkel)
  und um jeden Winkel aufgerichtet; die OCR entscheidet nur noch „auf dem Kopf“. Zeilen, die am Rand des Originalbildes enden, sind `cut`; Spalten daraus fallen
  weg (`ocr_layout.remove_cut_columns`, Streifen der Nachbarseite; die textreichste Spalte bleibt).
  **Entzerrung gewölbter Seiten** (17.12., `translator/dewarp.py`, Kotlin `core/OcrDewarp.kt` in App und Chat, Tests `tests/test_dewarp.py`/`OcrDewarpTest`,
  Option `OcrOptions.dewarp`/`dewarp`, Standard an): am ausgeglichenen 300-dpi-Bild 24 senkrechte Streifen, Zeilen = Maxima des Profils, vom Streifen mit den
  meisten Zeilen aus nach links/rechts verfolgt; die senkrechte Verschiebung als Polynom (x⁴·y², kleinste Quadrate, Ausreißer > 0,3 Zeilenabstände fallen weg),
  **nur im gemessenen Bereich gültig** (außerhalb Randwert; sonst lief es an den Rändern davon); unter 0,15 Zeilenabständen bleibt die Seite unverändert (Scans).
  Jede Spalte wird zurückgeschoben, auch Vorschau und Abbildungsbilder (gleiche Messung, andere Auflösung), damit Zeilenrahmen passen; über den Rand hinaus
  gilt der Randpunkt (weiße Füllung machte im nicht ausgeglichenen Maskenbild Text zu Abbildungen). Perspektive/waagrechte Stauchung bleibt.
  Ergebnis (Anteil bekannter Wörter): scantest2 S. 3 89,6 → 94,5 %, Foto 182243 93,9 → 99,6 %, Inhaltsverzeichnis 182213 lesbar, Seite 63 98,5 → 100 %;
  flache Seiten/Scans unverändert. Kotlin misst am echten Foto dieselben Werte wie Python. Auf entzerrten Seiten liefert Tesseract Initialen als zwei hohe
  Zeilen nebeneinander („» We Gaoshun.“ | „as in aller Welt …“) → `find_initials` nimmt auch Nachbarzeilen mit Mitte in der Höhe der Initialzeile.
  **Prüfschritt** (`translator/ocr_check.py`, Prüfansicht `ocr_dialog.OcrReviewPanel`; Tests `test_ocr_check.py`, `ReviewPanelTests`): nach jeder OCR links das Seitenbild
  (`OcrResult.views`: JPEG 110 dpi, schon gedreht, plus Zeilen mit Lage), rechts der Text; unbekannte Wörter rot markiert, „◀/▶ Unbekanntes“ springt hin und
  umrahmt die Zeile im Bild (`locate` über Wort + Kontext), „Ins Wörterbuch“ (`ocr_woerter.txt` neben der Exe, gitignored), „Überall ersetzen…“, Qualität =
  Anteil bekannter Wörter (gesamt und je Seite). Wörterlisten: FrequencyWords (hermitdave, Untertitel, CC-BY-SA 4.0), volle Liste, Häufigkeit ≥ 3, als
  `tessdata/words_<code>.txt` (de/en/fr/es; „Fehlende Sprachen laden“ holt sie mit, ca. 10–20 MB Rohdaten); deutsche Komposita werden zerlegt (Fugen-s),
  Glossar und eigenes Wörterbuch zählen als bekannt, Ziffern im Wort und einzelne Buchstaben (außer a/à/e/i/o/u/y, nicht vor Nummern wie „D-53489“) sind
  verdächtig, Adressen werden übersprungen. An den Fotos: 97 % gesamt, fast alle Markierungen echte Lesefehler.
  **Handytest 03.12. (OnePlus) und Folgen:** (a) „Fehlende Sprachen laden“ war grau, wenn nur Wörterlisten fehlten → Listen kamen nie an; jetzt aktiv, und der
  OCR-Bildschirm hat „Wörterliste laden“ (lädt auch die Liste der erkannten Sprache, Prüfschritt läuft danach sofort neu, `reloadOcrChecker`).
  (b) Fotorand als Wort „|“ („| MINDSET“, „## MILLIONÄR |“): `clean_text`/`cleanText` werfen allein stehende `|`/`¦` weg; die Fetzen-Regel („| az“) prüft den
  Rohtext. Tesseract liest denselben Rand manchmal als „I“ („MILLIONÄR I pie“) – das bleibt (könnte echtes „I“ sein). (c) App: nach der Erkennung stehen
  Datei/Ordner in der Titelleiste; mit offener Tastatur und Korrekturkarte nur noch Bild (Restplatz) und Karte; Seitenbild mit zwei Fingern zoomen,
  verschieben, Doppeltipp = 3× auf die umrahmte Zeile; neue Zeile rückt bei Zoom in die Mitte. (d) Fehler: nach einer zweiten Erkennung blieb das alte
  Seitenbild stehen (Compose übersprang `PageImage`, gleiche Seitennummer) → die `PageView` wird übergeben. Alles im Emulator geprüft; im Chat (Karte
  Translate) nachgezogen, dort zoomt ein Finger nur vergrößert (sonst scrollt die Karte), nur kompiliert. Im Übersetzungslauf endet die OCR mit dem
  Prüfschritt (`gui.ReviewRequested` → OCR-Fenster mit Ergebnis, „Übersetzen“ geht weiter). Ja/zh/ko: keine Liste, keine Markierung.
  **Android (Translator):** `core/OcrCheck.kt` (1:1, Wörterliste als sortiertes Array mit Binärsuche statt Menge: spart Arbeitsspeicher; Tests `OcrCheckTest`),
  `OcrEngine.views` (Vorschau 110 dpi), OCR-Bildschirm: Qualität, Seitenbild mit rotem Zeilenrahmen (Canvas über dem Bild), Markierungen im Textfeld
  (`VisualTransformation`), „◀/▶ Unbekannt“ öffnet eine **Korrekturkarte** (Wort mit Kontext, Feld „Korrektur“ + „Übernehmen“, „Ist richtig: ins Wörterbuch“,
  „Überspringen“) statt das Textfeld zu fokussieren (die Tastatur verdeckte sonst alles), „Ersetzen…“. Eigene Wörter in `filesDir/tesseract/eigene_woerter.txt`,
  Listen `filesDir/tesseract/words_<code>.txt` (mit „Fehlende Sprachen laden“). Übersetzungslauf: OCR endet mit `OcrReviewRequested`, die App wechselt in den
  OCR-Bildschirm (`UiState.ocrReview`). Im Emulator geprüft (Inhaltsverzeichnis-Foto: 96 %, Rahmen, Karte, Wörterbuch).
  **Android-App (Translator):** gleiche Logik in Kotlin: `core/OcrLayout.kt` (1:1 zu `ocr_layout.py`), `core/OcrImage.kt` (Hintergrund, Abbildungen, Lage),
  `core/OcrLanguages.kt`, `ocr/OcrEngine.kt` (**Tesseract4Android 4.9.0 openmp von JitPack**, `TessBaseAPI` + `ResultIterator` RIL_TEXTLINE, Seiten über Androids
  `PdfRenderer`, Bilder über `BitmapFactory` mit A4-Annahme), `ocr/OcrDocuments.kt` (PDF, gemischt: Textseiten über `DocumentReader.readPdfPages` mit PDFBox,
  EPUB/DOCX-Seitenbilder, Bildordner per `OpenDocumentTree` in natürlicher Reihenfolge). Sprachdateien in `filesDir/tesseract/tessdata` (Einstellungen →
  Texterkennung: wählen, „Fehlende Sprachen laden“, löschen; Schalter „Gemischte PDFs“, „Abbildungen übernehmen“). Menü → „Texterkennung (OCR)…“ (Datei/Bildordner,
  Text korrigierbar, Speichern, Bilder entfernen, Übersetzen); „Datei übersetzen…“ fragt bei Dokumenten ohne Text (Dialog) und erkennt JPG/PNG direkt.
  Tests: `OcrLayoutTest` (JVM, spiegelt die Python-Tests), `OcrDeviceTest` (Gerät; braucht `adb push tessdata/deu.traineddata /data/local/tmp/`,
  optional `/data/local/tmp/scan.pdf` für einen echten Scan und Fotos (JPG) in `/data/local/tmp/photos`, Ergebnis im Logcat). Im Emulator geprüft: Download der Sprachen, Erkennung von scantest2 über den
  Dateiwähler, Bilder entfernen, DOCX-Export, scantest1 (8 Seiten 148 s, gleiche Qualität wie am PC). **Nicht geprüft:** die Rückfrage im Übersetzungslauf am
  Gerät (ohne Modell), Bildordner-Auswahl, echtes Handy (Tempo, Speicher bei 300 dpi: ~35 MB je Seite). **AI-Chat-MCP:** nachgezogen (Karte Translate,
  Abschnitt „Texterkennung“, Kern-Tests gespiegelt; dort nur kompiliert und APK gebaut, nicht auf dem Gerät geprüft, siehe `docs/TRANSLATE.md`).
- **Überschriften**: `documents.py` macht sie zu Markdown (Formatvorlagen, PDF-Schriftgröße, Muster wie „Kapitel 1“/„CHAPTER ONE“/
  GROSSBUCHSTABEN); `chunking.restore_headings` setzt verlorene `#` nach der Übersetzung wieder ein; `exporters.py` erzeugt daraus
  DOCX-Überschriftenformate, PDF-Lesezeichen und EPUB-Kapitel mit Inhaltsverzeichnis. Die alten Abschnittsmarken im Textfeld gibt es nicht mehr.
- **Android-App** in `android/` (native Kotlin + Compose, Paket `app.aitranslator`): Kern aus Python portiert
  (`core/`: Chunking, Prompts, Glossar, Pipeline als `Flow`, `LmStudioBackend` mit OkHttp/SSE; `io/`: DocumentReader, Exporters,
  PdfExporter, PdfTextExtractor; `data/`: Einstellungen, Glossare, Sitzungssicherung; `ui/`). Handy = Client für LM Studio im WLAN;
  `LlmBackend` ist die Naht für ein späteres On-Device-Modell (noch nicht gebaut). Änderungen an der Kernlogik gehören in **beide**
  Implementierungen (Python und Kotlin), die Tests spiegeln sich 1:1.
  Bilder: Im Text stehen sie als eigener Absatz `[[Bild n]]` (`core/Images.kt`); `Pipeline.translateChunk` nimmt sie vor dem Modellaufruf
  heraus und setzt sie danach an dieselbe Absatzposition zurück (proportional, wenn das Modell die Absatzzahl ändert). Die Dateien liegen
  in `filesDir/images` (`ImageStore`), nicht im Speicher. Gelesen aus EPUB (img/svg-image in Dokumentreihenfolge) und DOCX (Beziehungen),
  geschrieben in DOCX/EPUB/PDF; aus PDF über den PDFBox-Operator Do mit Position (Mindestgröße gegen Zierpunkte); PDF-Lesezeichen entstehen nachträglich mit PDFBox (`PdfBookmarks`). Fortsetzen: `SessionData.pending` hält die noch offenen Abschnitte; `LlmException.transient`
  steuert die automatische Wiederholung (`CONNECTION_RETRY_DELAYS_MS`). Restzeit: `core/Eta.kt`.
  **Modell auf dem Gerät** (`ondevice/`, `app/src/main/cpp`): llama.cpp (fest b12164, `scripts/fetch-llama-cpp.sh` lädt es nach
  `android/third_party`, gitignored) als JNI-Bibliothek. `OnDeviceBackend` implementiert `LlmBackend.complete()` mit dem Roh-Prompt von
  TranslateGemma (`chat()` ist nicht unterstützt). Das Modell wird über einen Dateideskriptor geladen (`llama_model_load_from_file_ptr`
  mit `dup`/`fdopen`): `/proc/self/fd/N` zu öffnen verbietet Android für Dateien aus dem Dateiwähler. Keine Kopie (Handy war zu 95 % voll).
  Kontext 4096 Token (KV-Zwischenspeicher kostet Arbeitsspeicher), 4 Threads, nur CPU, `armv8.2-a+dotprod`. UTF-8-Grenzen und
  Stop-Wörter stehen in Kotlin (`Text.kt`, testbar). `OnDeviceEngine.releaseWhenIdle()` gibt das Modell nach jedem Lauf frei:
  sonst hielt die App ~3 GB und `lmkd` beendete sie im Hintergrund. Gemessen (Galaxy S21): 17 Token/s Prompt, 3,9 Token/s Antwort.
  Gradle baut die native Bibliothek nur, wenn `third_party/llama.cpp` existiert und `-PnoNative` fehlt; `-Pabis=arm64-v8a` baut nur ARM.
  Stolpersteine, die schon aufgetreten sind: (00) llama.cpp ändert die C-API oft (z. B. `use_mmap` wurde zu `load_mode`): beim Wechsel der
  Version `llama_jni.cpp` gegen `include/llama.h` prüfen. (0) Textdateien mit Windows-Zeilenenden (`\r\n`) erzeugten keine Absätze (Absatzerkennung
  verlangt `\n\n`): `readText` normalisiert jetzt, in Kotlin und Python (`_read_text`). (1) Androids Regex (ICU) kennt keine Flags wie `(?U)` und definiert `\s`/`\b` anders als die
  JVM; deshalb `WS = [\s\p{Z}]` und explizite Klassen, nie `(?U)`. (2) Testnamen mit Leerzeichen (Backticks) lassen sich bei minSdk 26
  nicht dexen: camelCase. (3) PDFBox-Android und `PdfDocument` laufen nur auf einem Gerät; die JVM-Tests werden deshalb zusätzlich als
  Gerätetests ausgeführt (`sourceSets.androidTest` teilt `src/test/kotlin`). (4) Sind Handy und Emulator gleichzeitig angeschlossen:
  `ANDROID_SERIAL=emulator-5554` setzen und alle `adb`-Aufrufe mit `-s`, nichts ungefragt auf das echte Gerät installieren.
- LM Studio verlangt einen **API-Token** (Developer-Einstellungen). Eintragen in den Einstellungen
  (`config.json`, gitignored) oder Umgebungsvariable `LM_API_TOKEN` für `scripts/check_server.py`.
  Token niemals ins Repo oder in Chat-Ausgaben schreiben.
- **Port im Chat-Projekt:** Der Kern (Chunking, Prompts, Pipeline, Glossar, Bilder, Restzeit, Wiederholung) steht seit 28.11.2026 auch in `gcprogram/AI-Chat-MCP` (`C:\TEMP\Programmieren\AI-Chat-MCP`, Karte „Translate“, Mitlesen beim Übersetzen); Stand und offene Punkte dort in `docs/TRANSLATE.md`. **Änderungen an der Übersetzungslogik in beiden Projekten nachziehen.**
- **Eigener https-Server (llm-server, `./llm.sh cert`):** Der Server stellt sein Zertifikat mit einer eigenen CA aus (Datei `llm-ca.crt`); ändert sich seine IP, bleibt die CA gleich. Einstellung „CA-Zertifikat“: Python `Config.ca_cert` (Pfad, `LLMClient(..., ca_cert)` → `requests verify=` mit `ca_bundle`: certifi-Liste plus eigene CA), Android `Config.caPem` (PEM-Text, `OwnCa`, `serverClient(caPem)`: OkHttp vertraut dann dem System UND dieser CA (`OwnCa.trustManager`), öffentliche Anbieter bleiben erreichbar, Name/IP wird weiter geprüft; Knopf „CA-Datei wählen“ zeigt den Fingerabdruck). Zertifikatsfehler werden verständlich gemeldet und nicht wiederholt (`transient = false`). Tests: `tests/test_llm_tls.py`, `OwnCaTest.kt` (echter TLS-Server, Testzertifikate in `app/src/test/resources/tls`). Nicht am echten llm-server geprüft.

## Tests / Start
```bash
python -m venv .venv && .venv\Scripts\activate && pip install -r requirements.txt
set PYTHONPATH=. && python -m unittest discover -s tests      # 287 Tests, brauchen keinen LM-Studio-Server (OCR-Erkennungstests nur mit tessdata/deu.traineddata)
python main.py
powershell -File scripts/build_exe.ps1 [-Clean] [-Test] [-NoTessdata]   # dist\AI-Translator.exe (PyInstaller, eine Datei ca. 113 MB); installiert requirements.txt,
                                                                    # kopiert tessdata\ daneben; -Clean löscht nur build\ und die Exe, nie config.json/engine\/models\ in dist\
```
Android (`cd android`, JDK 17, `ANDROID_HOME` gesetzt):
```bash
./gradlew testDebugUnitTest            # 284 JVM-Tests
./gradlew connectedDebugAndroidTest    # 255 Tests auf Emulator/Gerät (zuvor ANDROID_SERIAL setzen); AVD z. B. aitranslator_test (API 36)
powershell -File scripts\build_apk.ps1 [-Install -Serial <Nr>] [-AllAbis] [-NoNative] [-Clean]   # Windows: Debug-APK (nur arm64), optional installieren
```

## Stand und Übergabe (03.12.2026)
- Alles committet und gepusht (dieses Repo und AI-Chat-MCP). Grün (14.12.): Python 287, Android-JVM 273, Chat-Kern 668; Gerätetests zuletzt 253 (03.12., 2 übersprungen:
  echte Scans/Fotos nur mit Dateien in `/data/local/tmp`), nach HTML-Leser nicht erneut auf dem Emulator gelaufen.
- 13.12.: HTML lesen (alle drei Fassungen), Ordner umwandeln (Desktop), JPEG-Fix im DOCX-Export, Stapelübersetzung (Desktop und Chat-App; siehe Entscheidungen).
- 03.12. abends: Handytest des Prüfschritts ausgewertet und behoben (siehe OCR → „Handytest 03.12.“), BOS geprüft (kein `<bos>` im Prompt).
- Letzte Arbeiten (01.–03.12.): OCR in allen drei Fassungen (Desktop, Translator-App, Karte Translate im Chat), Fotos aufrichten (Lage/Schräglage,
  Nachbarseiten-Streifen), Prüfschritt nach der OCR (Seitenbild, Qualität, unbekannte Wörter, Korrektur); Anrede du/Sie; EPUB-Manifest; Spracherkennung.
  Details stehen oben unter **Entscheidungen** (Abschnitte OCR, Anrede, EPUB, Originalsprache).
- Installiert: OnePlus 15 (`3B15CW00TA200000`) hat beide Apps auf Stand 18.12. (Initialen, Entzerrung, Sortierung nach Seitenzahl; Chat-App mit eigener OCR-Karte); das Galaxy S21 (`R5CRB32BJ8V`) noch einen Stand **ohne OCR**.
  Nur auf ausdrücklichen Wunsch auf echte Geräte installieren, immer `adb -s <Seriennummer>`.
- Testdaten (gitignored, Buchinhalt): `scantest1.pdf`, `scantest2.pdf`, `2026-12-02 Scantest/` (9 Buchfotos plus das MD-Ergebnis des Benutzers vom Handy).
- Werkzeug: Kotlin/Python-Dateien mit mehrzeiligen Änderungen über kleine Python-Patch-Skripte (Write-Werkzeug) ändern, nicht per Bash-Heredoc
  (Git Bash verändert `\n`); `adb push` unter Git Bash mit `MSYS_NO_PATHCONV=1`.

## Offene Aufgaben (Reihenfolge)
0. **OCR-Prüfschritt am Handy erneut ausprobieren** (aktuelle APK seit 13.12. auf dem OnePlus): Wörterliste laden,
   Fotoordner erkennen, Qualität, Korrekturkarte mit Tastatur, Fingerzoom, „Ist richtig: ins Wörterbuch“ (steht in der Korrekturkarte).
   Ebenfalls am Gerät ungeprüft: Rückfrage „Dokument ohne Text → erkennen?“ im Übersetzungslauf, Tempo/Speicher bei langen PDFs (300 dpi ≈ 35 MB je Seite).
   Die OCR der Chat-App lief noch nie auf einem Gerät (nur kompiliert, arm64-only, kein Emulator).
1. ~~BOS prüfen~~ erledigt 03.12. (kein `<bos>`, siehe Entscheidungen).
2. **Kontext-Strategie am echten Modell prüfen** (umgesetzt, aber nur mit Fake-Client getestet): Folgt TranslateGemma dem
   Mehr-Zug-Prompt (Vorgänger als Gesprächszug) und dem Glossar-Satz im Anweisungstext, ohne den Kontext mitzuübersetzen?
   Mit/ohne Kontext (Einstellungen) an einem Kapitelübergang vergleichen; Ergebnis hier festhalten.
3. Chunk-Größe in **Token** statt Zeichen (Budget: Prompt + Ausgabe ≤ ~8192; `MAX_OUTPUT_TOKENS` = 4096 in `pipeline.py`).
4. Online-Modell wählbar (andere Base-URL + Chat-Endpunkt; TranslateGemma-Prompt nur für lokales Modell).
5. Bekannt: Satzteilung trennt Abkürzungen wie „z. B.“ falsch.
6. **Android am echten Setup prüfen**: App auf dem Handy gegen LM Studio im WLAN (IP, Port, Token, Firewall) und mit einem echten
   Buch (PDF/EPUB) ausprobieren; bisher nur Emulator gegen einen Fake-Server und JVM/Gerätetests. Der Benutzer hatte beim ersten
   langen Lauf einen Verbindungsfehler (Wortlaut unbekannt); vermutete Ursache: Handy gesperrt oder WLAN/PC im Ruhezustand.
   Vordergrunddienst (`TranslationService`: Benachrichtigung, Wake- und WLAN-Sperre, Typ dataSync) ist gebaut; das ViewModel gehört der
   Anwendung (`TranslatorApplication` ist `ViewModelStoreOwner`), damit der Lauf das Schließen der Activity übersteht. Auf dem Emulator geprüft
   (Zurück-Taste, Bildschirm aus: Lauf vollständig, Sperren danach frei); **echter Doze-Ruhezustand auf dem Handy noch nicht geprüft**
   (Knopf „Akku-Optimierung ausschalten“ in den Einstellungen als Rückfall). Android 15 begrenzt dataSync-Dienste auf rund 6 Stunden je Tag.
   On-Device-Backend ist gebaut und auf dem Galaxy S21 mit dem echten Modell geprüft (Abschnitt übersetzt, Speicher danach frei).
   Offen: längerer Lauf auf dem Handy (viele Abschnitte, Hitze/Akku).
7. **Desktop auf Stand der App** (umgesetzt, nur mit Fake-Client und Tk-Skript geprüft, nicht an einem echten Buch): `translator/images.py`
   (Platzhalter `[[Bild n]]`, `ImageCollector`), `eta.py`, `exporters.save_document(..., images=lookup)`, `read_document(path, images)`,
   `LLMError.transient` + `TranslationPipeline(on_retry=...)` (Wiederholung 3/10/30 s), `translate(..., initial_context=...)`; GUI: Restzeit im Status,
   Knopf „Fortsetzen“ (offene Abschnitte im Speicher, kein Neustart-Fortsetzen wie in der App, Bilder nur als Platzhalter sichtbar).
   Tests: `tests/test_images.py`. Änderungen an der Kernlogik weiter in **beiden** Implementierungen.
8. **OCR-Qualität bei Fotos:** Entzerrung gebaut (17.12., siehe OCR); offen: Perspektive, Buchstaben im Schatten am Bundsteg, am Handy noch nicht ausprobiert.
9. **Desktop:** Knopf „Prüfen und reparieren“ (alle Abschnitte, auch alte) und „[PRÜFEN …]“-Marken im Export fehlen noch (gibt es nur in der Android-App).
   „Umwandeln“ gibt es dagegen nur am Desktop, nicht in den Apps.
9a. **Am Gerät prüfen (Translator-App und Chat-App):** Stapel mit echtem Ordner (SAF, Unterordner anlegen, überschreiben), „Prüfen und reparieren“ in der Translator-App.
    Die Translator-App hatte bis 14.12. keine Prüfung/Reparatur: Übersetzungen von dort können verschluckte/verschobene Absätze enthalten, ohne Hinweis → mit dem neuen Knopf nachprüfen.
10. **Exe mit OCR**: gebaut am 13.12. (`scripts/build_exe.ps1 -Clean -Test`, 113 MB, `tessdata/` daneben kopiert), startet und zeigt das Fenster.
    Noch nicht in der Exe ausprobiert: eine echte Texterkennung (numpy/Tesseract im gepackten Programm), Umwandeln, Ordner umwandeln.
11. Kleinigkeiten: Bild-Download aus EPUB/DOCX nur im Code abschaltbar (`download=False`), nicht in den Einstellungen; Prompt-Sätze für Pronomen und
    du/Sie am echten Modell ungeprüft; Spracherkennung nur an Beispielsätzen geprüft; lokaler llama-server (Download, Start) noch nie echt gelaufen.

## Merkliste (vom Benutzer für später gewünscht)
- **Durchsuchbares PDF** als Exportformat der Texterkennung (Scanbild plus unsichtbare Textebene). Desktop naheliegend über PyMuPDF
  `Pixmap.pdfocr_tobytes()` (wird in `ocr.py` schon intern benutzt); Android braucht ein Gegenstück (Tesseract4Android kann PDF-Ausgabe, `TessPdfRenderer`).
  Danach in AI-Chat-MCP nachziehen.

## Aufbau
`translator/`: `documents.py` (lesen, Überschriften erkennen, Bilder sammeln) · `chunking.py` · `pipeline.py` (ohne GUI) · `images.py` · `eta.py` · `llm_client.py` ·
`prompts.py` · `glossary.py` · `exporters.py` (Blöcke → TXT/MD/DOCX/PDF/EPUB) · `convert.py` (Datei/Ordner umwandeln) · `config.py` · `gui.py` (Worker-Thread → Queue → GUI;
Original | Übersetzung nebeneinander, Abschnittsmarken `sec<n>` als Tk-Marks) · `dialogs.py` (Glossar-Editor, Suchen/Ersetzen, Modelle) · `ocr.py` (Erkennung, Aufrichten, Abbildungen) · `ocr_layout.py` (Zeilen → Fließtext) ·
`ocr_check.py` (Wörterlisten, Qualität, `locate`) · `ocr_dialog.py` (OCR-Fenster mit Prüfansicht, Umwandeln) · `langdetect.py` · `pronouns.py` · `address.py` ·
`session.py` · `engine.py`/`catalog.py` (lokaler llama-server) · `batch.py`/`batch_dialog.py` (Stapelübersetzung). Nicht getestet: echte LM-Studio-Antworten und das Aussehen der GUI im Alltag.

# AI-Translator

Offline-Übersetzer für Dokumente (TXT, MD, PDF, DOCX, EPUB) mit einem Modell auf dem eigenen Rechner (wird von der App geladen, LM Studio
ist nicht nötig) oder über LM Studio bzw. einen anderen OpenAI-kompatiblen Server. Ausgelegt auf TranslateGemma.

## Start

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Einstellungen → **Lokal**: „Modelle herunterladen…“ lädt das Programm llama-server (ca. 25 MB, von GitHub) und ein Modell
(TranslateGemma 4B, 2,4 GB, oder 12B, 6,9 GB mit 16 GB Arbeitsspeicher; von Hugging Face) in die Ordner `engine/` und `models/` neben dem Programm; der
Download lässt sich abbrechen und später fortsetzen. Beim ersten Übersetzen startet das Programm llama-server selbst.
Oder **Server**: Adresse (URL, z. B. `http://192.168.0.10:1234`, Port und `/v1` sind egal) und API-Schlüssel (LM Studio verlangt einen Token:
Developer-Einstellungen) eintragen, „Modelle vom Server laden“, Modell wählen.
Dann „Datei übersetzen…“. Links steht das Original, rechts die Übersetzung; sie erscheint beim Entstehen (Streaming, in den Einstellungen abschaltbar) und ist
frei bearbeitbar (Strg+Z, Suchen/Ersetzen mit Strg+F). Der Abschnitt, in dem der Cursor steht, ist links gelb hinterlegt;
Warnungen stehen in der Hinweisliste (Doppelklick springt hin). „Ergebnis speichern…“ exportiert den Text aus dem rechten Feld.

**Abschnittsgrenzen**: Abschnitte überlappen nicht. Stattdessen sieht das Modell die letzten Absätze des Vorgängers
(Original + Übersetzung) als Kontext, damit Namen und Ton über die Grenze hinweg gleich bleiben. Es muss nichts zusammengefügt werden.

**Glossar** („Glossar…“): Begriffe mit fester Übersetzung (z. B. Zaubertranknamen) anlegen, als Datei speichern/laden (ein Glossar je
Buch oder Reihe). Wirkt bei allen Modellen; fehlt ein Begriff im Ergebnis, erscheint ein Hinweis.

**Überschriften und Export**: Kapitelüberschriften werden beim Einlesen erkannt (Formatvorlagen, PDF-Schriftgröße, „Kapitel 1“,
„CHAPTER ONE“ …) und beim Export zu echten Überschriften: Word-Formatvorlagen, PDF-Lesezeichen, EPUB-Kapitel mit Inhaltsverzeichnis.
Absätze, *kursiv* und **fett** bleiben erhalten (TXT ohne Auszeichnung, MD mit).

**Lange Bücher (Desktop)**: Bilder aus EPUB, DOCX und PDF stehen als Platzhalter `[[Bild n]]` an ihrer Absatzstelle im Text (das Modell
sieht sie nie) und kommen im Export als echte Bilder in DOCX, PDF und EPUB zurück (TXT/MD lassen sie weg; nicht einbettbare Formate wie
SVG werden übersprungen). Neben „Abschnitt x/y“ steht die Restzeit-Schätzung. Kurze Verbindungsaussetzer werden automatisch wiederholt
(3 s, 10 s, 30 s); nach Abbruch oder Fehler setzt „Fortsetzen“ beim ersten offenen Abschnitt fort (der angefangene wird neu übersetzt).

## Texterkennung (OCR)

Gescannte Bücher (PDF aus Bildseiten, EPUB/DOCX mit Seitenbildern, einzelne JPG/PNG oder ein Ordner voller JPG/PNG) werden mit
Tesseract erkannt. Tesseract steckt schon in PyMuPDF; es fehlen nur die Sprachdateien (tessdata_best, je 4–15 MB: Deutsch, Englisch,
Französisch, Spanisch, Japanisch, Chinesisch, Koreanisch). „Texterkennung (OCR)…“ lädt sie nach `tessdata/` und erkennt das Dokument;
das Ergebnis lässt sich im Dialog korrigieren, als TXT/MD/DOCX/PDF/EPUB speichern („Bilder entfernen“ lässt die Abbildungen weg) oder
direkt übersetzen. „Datei übersetzen…“ fragt bei einem Dokument ohne Text selbst nach der Texterkennung.

Je Seite: Beleuchtung ausgleichen (schwarzer Scannerrand und Schatten werden weiß), Lage prüfen (auf dem Kopf liegende Seiten werden
gedreht), erkennen, Abbildungen mit höchstens 100 dpi ausschneiden. Aus den Zeilen entsteht Fließtext mit Absätzen (Einzug, Abstand,
kurze letzte Zeile), zusammengefügten Trennungen, Überschriften und Fußnoten; Seitenzahlen und Kopfzeilen fallen weg. Die Sprache wird
an der ersten Seite bestimmt und danach allein benutzt (mehrere Sprachen zugleich verlieren die Umlaute). Ein Buch braucht rund
5–20 s je Seite. Grenzen: Handyfotos mit gewölbten Zeilen werden schlecht erkannt, Buchstaben im tiefen Schatten am Bundsteg fehlen.
Gemischte PDFs (Seiten mit und ohne Text) prüft das Programm Seite für Seite, wenn das unter Einstellungen → Texterkennung eingeschaltet ist.

Handyfotos dürfen quer oder schief sein: die Lage der Zeilen wird vor der Erkennung gemessen und die Seite aufgerichtet; Streifen der Nachbarseite
am Bildrand fallen weg. Nach der Erkennung folgt ein **Prüfschritt**: links das Seitenbild, rechts der Text, Wörter, die das Wörterbuch nicht kennt,
sind markiert (◀ ▶ springt hin und zeigt die Zeile im Bild), dazu eine geschätzte Qualität in Prozent. „Ins Wörterbuch“ merkt sich Namen und
Fachwörter, „Überall ersetzen…“ korrigiert wiederkehrende Lesefehler. Die Wörterlisten (FrequencyWords, CC-BY-SA 4.0) lädt „Fehlende Sprachen laden“
mit.

## Aufbau

| Modul | Aufgabe |
|---|---|
| `translator/documents.py` | Dateien lesen (Absatzstruktur, Überschriften, Tabellen, EPUB in Lesereihenfolge) |
| `translator/chunking.py` | Text an Absatz-/Satzgrenzen in Abschnitte teilen, ohne Textverlust; Überschriften bleiben beim Folgeabsatz |
| `translator/pipeline.py` | Glossar, Übersetzung, Qualitätsprüfung (GUI-unabhängig) |
| `translator/llm_client.py` | HTTP-Client; Fehler als Exception, `finish_reason` wird ausgewertet |
| `translator/prompts.py` | TranslateGemma-Prompt (Template nachgebildet) und Prompts für andere Modelle |
| `translator/glossary.py` | Glossar lesen/speichern, passende Begriffe finden, Einhaltung prüfen |
| `translator/images.py` | Bild-Platzhalter `[[Bild n]]`: herausnehmen, an dieselbe Stelle zurücksetzen, Bilder sammeln |
| `translator/eta.py` | Restzeit-Schätzung (nach Zeichen gewichtet) |
| `translator/exporters.py` | Export nach TXT, MD, DOCX, PDF, EPUB (Überschriften, Absätze, Kapitel, Bilder) |
| `translator/gui.py` | Tkinter-GUI, Worker-Thread über Queue entkoppelt |
| `translator/dialogs.py` | Glossar-Editor, Suchen/Ersetzen |
| `translator/ocr.py` | Texterkennung: Sprachdateien, Seiten rendern, Lage, Abbildungen, Dokumentarten |
| `translator/ocr_layout.py` | Erkannte Zeilen → Fließtext (Absätze, Spalten, Trennungen, Kopfzeilen, Fußnoten, Überschriften) |
| `translator/ocr_dialog.py` | Dialoge „Texterkennung (OCR)…“ (mit Prüfansicht) und „Umwandeln…“ |
| `translator/ocr_check.py` | Prüfschritt: Wörterlisten, unbekannte Wörter, Qualität, Textstelle auf der Seite |

Tests: `python -m unittest discover -s tests` (benötigt `PYTHONPATH=.`).

## Android-App

Im Ordner `android/` liegt eine native Android-App (Kotlin, Jetpack Compose) mit denselben Funktionen: Abschnitte mit Kontext,
Glossar (mehrere benannte Glossare), Streaming, Überschriften-Erkennung, Bearbeiten, Suchen/Ersetzen und Export nach
TXT, MD, DOCX, PDF und EPUB. Die Kernlogik ist aus dem Python-Programm nach Kotlin portiert (`android/app/src/main/kotlin/app/aitranslator/core`).

Es gibt zwei Wege zu übersetzen (Einstellungen → „Wo soll übersetzt werden?“):

- **LM Studio im Netzwerk**: schnell, braucht den PC.
- **Modell auf dem Gerät**: offline, TranslateGemma läuft mit llama.cpp direkt auf dem Handy. Die App lädt das Modell selbst (Einstellungen → „Laden“,
  TranslateGemma 4B, 2,4 GB, in den app-eigenen Speicher); eine eigene `.gguf`-Datei lässt sich weiter im Dateiwähler wählen und wird dann **nicht kopiert**, sondern direkt gelesen. Gemessen auf
  einem Galaxy S21: Prompt 17 Token/s, Antwort 3,9 Token/s, also grob 5 Minuten je 3500-Zeichen-Abschnitt (ein Buch mit 50 Abschnitten
  braucht Stunden; die Restzeit-Schätzung zeigt es). Das Modell braucht rund 3 GB Arbeitsspeicher und wird nach jedem Lauf wieder freigegeben.
  Andere Apps vorher zu schließen hilft, sonst beendet Android die App bei Speichermangel (dann „Fortsetzen“).
  Gebaut wird llama.cpp nur, wenn der Quellordner da ist: einmal `sh scripts/fetch-llama-cpp.sh` im Ordner `android/` ausführen
  (lädt die feste Version b12164 nach `android/third_party`, nicht im Repo). Ohne den Ordner, oder mit `-PnoNative`, baut die App ohne dieses Backend.

Beim Netzwerk-Backend ist das Handy der **Client** für LM Studio auf dem PC: in LM Studio „Im lokalen Netzwerk bereitstellen“ aktivieren (und ggf. die
Firewall für den Port freigeben), in der App die Adresse des PCs (URL, z. B. `http://192.168.0.10:1234`) und den API-Schlüssel eintragen, „Modelle laden“. Im Emulator ist der
PC unter `10.0.2.2` erreichbar. `LlmBackend` ist die Schnittstelle, hinter der beide Backends stehen.

Für lange Bücher auf dem Handy:

- **Bilder** aus EPUB und DOCX werden übernommen und stehen in der Übersetzung an derselben Absatzstelle (Platzhalter `[[Bild n]]`,
  das Modell sieht sie nie; im Export als echte Bilder in DOCX, PDF und EPUB, TXT/MD lassen sie weg). Aus PDF kommen Bilder ab einer Mindestgröße (keine Linien oder Zierpunkte).
- **Restzeit-Schätzung** neben „Abschnitt x/y“, aus dem bisherigen Tempo hochgerechnet (nach Zeichen gewichtet).
- **Verbindungsstörungen**: kurze Aussetzer werden automatisch wiederholt (3 s, 10 s, 30 s). Bricht es trotzdem ab, zeigt ein Kasten
  den Fehler im Wortlaut, und „Fortsetzen“ macht beim ersten offenen Abschnitt weiter, auch nach einem Neustart der App.
- **Vordergrunddienst**: Während einer Übersetzung läuft ein Dienst mit Benachrichtigung („AI-Translator“, Fortschritt) sowie CPU- und
  WLAN-Sperre. Die Übersetzung läuft damit bei gesperrtem Bildschirm, nach dem Wechsel in eine andere App und auch dann weiter, wenn die
  Oberfläche geschlossen wird. Beim ersten Start fragt Android nach der Erlaubnis für Benachrichtigungen (ohne sie läuft es trotzdem).
  Schränkt ein Handy Apps im Ruhezustand dennoch ein, hilft in den Einstellungen „Akku-Optimierung ausschalten“. Solange die App vorn ist,
  bleibt der Bildschirm an. Bricht die Verbindung trotzdem ab, hilft „Fortsetzen“.

Unterschiede zum Desktop-Programm: Die Übersetzung steht in Abschnittskarten (Original einblendbar, „Neu“ übersetzt einen Abschnitt
neu) statt in zwei Textfeldern; die Sitzung wird automatisch gesichert und nach einem Neustart wiederhergestellt; der PDF-Export schreibt die Lesezeichen nachträglich mit PDFBox hinein.

```bash
cd android
./gradlew assembleDebug            # APK: app/build/outputs/apk/debug/app-debug.apk
./gradlew installDebug             # auf ein angeschlossenes Gerät oder einen Emulator installieren
./gradlew testDebugUnitTest        # 133 Tests auf der JVM, ohne Gerät
./gradlew connectedDebugAndroidTest   # dieselben Tests + 13 Gerätetests auf Emulator/Gerät
```

Voraussetzungen: JDK 17 und Android SDK (`ANDROID_HOME`). Sind mehrere Geräte angeschlossen, vorher `ANDROID_SERIAL` setzen, sonst
installiert Gradle auf alle.

## Roadmap

- Token-Budget statt Zeichenzahl für die Abschnittsgröße.
- Desktop: Bilder-Vorschau im Textfeld (bisher nur Platzhalter), Sitzung sichern und nach einem Neustart fortsetzen (wie in der App).
- Alternativ Online-Modelle (OpenAI-kompatibler Endpunkt) wählbar.

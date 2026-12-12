"""Dialoge zur Texterkennung und zum Umwandeln: „Texterkennung (OCR)…“ (Scan → Text, speichern oder übersetzen) und
„Umwandeln…“ (Dokument → anderes Format, wahlweise ohne Bilder)."""
from __future__ import annotations

import gc
import logging
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Callable

import re
from tkinter import simpledialog

from . import ocr
from .config import Config
from .glossary import GLOSSARY_PATH, load_glossary
from .ocr_check import PageView, WordChecker, add_user_word, download_word_list, has_word_list, locate, quality_text, words_path
from .convert import TARGET_EXTENSIONS, FolderResult, convert_folder, default_target_folder
from .documents import SUPPORTED_EXTENSIONS, read_document
from .downloader import DownloadCancelled, DownloadError
from .exporters import SAVE_FILETYPES, save_document
from .images import ImageCollector, image_ids
from .languages import display_name

log = logging.getLogger(__name__)
POLL_MS = 100


def ocr_options(config: Config, mixed: bool | None = None) -> ocr.OcrOptions:
    """Optionen aus den Einstellungen; die gewählte Originalsprache steht vorn (gilt, wenn die Erkennung unsicher ist)."""
    installed = ocr.installed_languages()
    chosen = [c for c in config.ocr_languages if c in installed] or installed
    if config.lang_source in chosen:
        chosen = [config.lang_source] + [c for c in chosen if c != config.lang_source]
    return ocr.OcrOptions(languages=chosen, mixed=config.ocr_mixed if mixed is None else mixed,
                          keep_images=config.ocr_keep_images)


class OcrDialog:
    """Gescanntes Dokument (PDF, EPUB, DOCX, JPG/PNG) oder einen Bildordner erkennen. Das Ergebnis steht im Textfeld (dort
    korrigierbar) und lässt sich speichern, ohne Bilder speichern oder direkt übersetzen."""

    def __init__(self, parent: tk.Misc, config: Config, on_translate: Callable[[str, ImageCollector, str | None], None] | None = None,
                 result: ocr.OcrResult | None = None, images: ImageCollector | None = None, source: Path | None = None):
        self.config = config
        self.on_translate = on_translate
        self.events: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.source: Path | None = None
        self.images = ImageCollector()
        self.language: str | None = None

        win = self.win = tk.Toplevel(parent)
        win.title("Texterkennung (OCR)")
        win.minsize(980, 680)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(5, weight=1)

        top = ttk.Frame(win)
        top.grid(row=0, column=0, sticky="we", padx=10, pady=(10, 4))
        top.columnconfigure(3, weight=1)
        ttk.Label(top, text="Quelle:").grid(row=0, column=0, sticky="w")
        self.file_btn = ttk.Button(top, text="Datei…", command=self.pick_file)
        self.file_btn.grid(row=0, column=1, padx=4)
        self.folder_btn = ttk.Button(top, text="Bildordner…", command=self.pick_folder)
        self.folder_btn.grid(row=0, column=2)
        self.source_text = tk.StringVar(value="PDF, EPUB, DOCX, JPG/PNG oder ein Ordner mit JPG/PNG")
        ttk.Label(top, textvariable=self.source_text, foreground="gray").grid(row=0, column=3, sticky="w", padx=8)

        self.settings_btn = ttk.Button(top, text="Einstellungen ▴", command=self.toggle_settings)
        self.settings_btn.grid(row=0, column=4, sticky="e")
        langs = self.langs_frame = ttk.LabelFrame(win, text="Sprachen der Vorlage (die passende wird an der ersten Seite erkannt)")
        langs.grid(row=1, column=0, sticky="we", padx=10, pady=4)
        self.lang_vars: dict[str, tk.BooleanVar] = {}
        self.lang_labels: dict[str, tk.StringVar] = {}
        for i, lang in enumerate(ocr.LANGUAGES):
            var = tk.BooleanVar(value=lang.code in config.ocr_languages)
            label = tk.StringVar()
            ttk.Checkbutton(langs, textvariable=label, variable=var, command=self._languages_changed).grid(
                row=i // 3, column=i % 3, sticky="w", padx=6, pady=2)
            self.lang_vars[lang.code], self.lang_labels[lang.code] = var, label
        self.download_btn = ttk.Button(langs, text="Fehlende Sprachen laden", command=self.download)
        self.download_btn.grid(row=3, column=0, sticky="w", padx=6, pady=(4, 6))

        options = self.options_frame = ttk.Frame(win)
        options.grid(row=2, column=0, sticky="we", padx=10)
        self.keep_images = tk.BooleanVar(value=config.ocr_keep_images)
        ttk.Checkbutton(options, text="Abbildungen aus den Scans übernehmen (höchstens 100 dpi)", variable=self.keep_images).pack(anchor="w")
        mode = "Seite für Seite (gemischte PDFs)" if config.ocr_mixed else "ganzes Dokument (nur Text oder nur Bilder)"
        ttk.Label(options, text=f"PDF-Prüfung: {mode} – umstellen unter Einstellungen → Texterkennung", foreground="gray").pack(anchor="w")

        run = ttk.Frame(win)
        run.grid(row=3, column=0, sticky="we", padx=10, pady=6)
        run.columnconfigure(2, weight=1)
        self.start_btn = ttk.Button(run, text="Erkennen", command=self.start, state=tk.DISABLED)
        self.start_btn.grid(row=0, column=0)
        self.cancel_btn = ttk.Button(run, text="Abbrechen", command=self.cancel.set, state=tk.DISABLED)
        self.cancel_btn.grid(row=0, column=1, padx=4)
        self.progress = ttk.Progressbar(run, mode="determinate")
        self.progress.grid(row=0, column=2, sticky="we", padx=4)
        self.info = tk.StringVar(value="")
        ttk.Label(win, textvariable=self.info, wraplength=720).grid(row=4, column=0, sticky="w", padx=10)

        self.review = OcrReviewPanel(win, config)
        self.review.grid(row=5, column=0, sticky="nsew", padx=10, pady=4)
        self.result = self.review.text

        buttons = ttk.Frame(win)
        buttons.grid(row=6, column=0, pady=(4, 10))
        self.save_btn = ttk.Button(buttons, text="Speichern als…", command=self.save, state=tk.DISABLED)
        self.save_btn.pack(side=tk.LEFT, padx=4)
        self.strip_btn = ttk.Button(buttons, text="Bilder entfernen", command=self.strip_images, state=tk.DISABLED)
        self.strip_btn.pack(side=tk.LEFT, padx=4)
        self.translate_btn = ttk.Button(buttons, text="Übersetzen", command=self.translate, state=tk.DISABLED)
        if on_translate is not None:
            self.translate_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Schließen", command=self.close).pack(side=tk.LEFT, padx=4)

        win.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_languages()
        win.after(POLL_MS, self._poll)
        if result is not None:  # aus dem Übersetzungslauf: gleich prüfen
            if source is not None:
                self._set_source(source)
            self._show_result(result, images or ImageCollector())

    # --- Sprachen -----------------------------------------------------------------------------

    def refresh_languages(self) -> None:
        installed = set(ocr.installed_languages())
        for lang in ocr.LANGUAGES:
            state = "geladen" if lang.code in installed else f"fehlt, {lang.size_text}"
            if lang.code in installed and has_word_list(lang.code) and not words_path(lang.code, ocr.TESSDATA_DIR).is_file():
                state += ", Wörterliste fehlt"
            self.lang_labels[lang.code].set(f"{lang.title} ({state})")
        self._update_buttons()

    def _selected(self) -> list[str]:
        return [code for code, var in self.lang_vars.items() if var.get()]

    def _languages_changed(self) -> None:
        self.config.ocr_languages = self._selected()
        self.config.save()
        self._update_buttons()

    def download(self) -> None:
        missing = [c for c in self._selected() if c not in ocr.installed_languages()]
        lists = [c for c in self._selected() if has_word_list(c) and not words_path(c, ocr.TESSDATA_DIR).is_file()]
        if not missing and not lists:
            self.info.set("Alle gewählten Sprachen und Wörterlisten sind vorhanden.")
            return

        def work() -> None:
            progress = lambda done, total: self.events.put(("progress", done, total, ""))  # noqa: E731
            for i, code in enumerate(missing):
                lang = ocr.language(code)
                self.events.put(("info", f"Lade {lang.title} ({i + 1}/{len(missing)})…"))
                ocr.download_language(code, on_progress=progress, cancel=self.cancel)
            for code in lists:  # Wörterliste für den Prüfschritt (unbekannte Wörter markieren)
                self.events.put(("info", f"Lade Wörterliste {ocr.language(code).title}…"))
                download_word_list(code, ocr.TESSDATA_DIR, on_progress=progress, cancel=self.cancel)
            self.events.put(("downloaded", f"{len(missing)} Sprache(n), {len(lists)} Wörterliste(n) geladen."))

        self._run(work)

    # --- Erkennung ----------------------------------------------------------------------------

    def pick_file(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in ocr.OCR_EXTENSIONS)
        path = filedialog.askopenfilename(parent=self.win, filetypes=[("Scans", patterns), ("Alle Dateien", "*.*")])
        if path:
            self._set_source(Path(path))

    def pick_folder(self) -> None:
        path = filedialog.askdirectory(parent=self.win, title="Ordner mit JPG/PNG-Bildern")
        if path:
            self._set_source(Path(path))

    def _set_source(self, path: Path) -> None:
        self.source = path
        if path.is_dir():
            count = len(ocr.image_files(path))
            self.source_text.set(f"{path.name}/ – {count} Bild(er)")
        else:
            self.source_text.set(path.name)
        self._update_buttons()

    def start(self) -> None:
        if self.source is None:
            return
        self.config.ocr_keep_images = self.keep_images.get()
        self.config.save()
        options = ocr_options(self.config)
        if not options.languages:
            messagebox.showwarning("Keine Sprache", "Bitte mindestens eine Sprache wählen und laden.", parent=self.win)
            return
        images = ImageCollector()
        source = self.source

        def work() -> None:
            result = ocr.ocr_document(source, images, options,
                                      on_progress=lambda done, total, text: self.events.put(("progress", done, total, text)),
                                      cancel=self.cancel)
            self.events.put(("result", result, images))

        self._run(work)

    def _run(self, work) -> None:
        if self.busy:
            return
        self.busy = True
        self.cancel.clear()
        self.progress.configure(value=0)
        self._update_buttons()

        def target() -> None:
            try:
                work()
            except (ocr.OcrCancelled, DownloadCancelled):
                self.events.put(("done", "Abgebrochen."))
            except (ocr.OcrError, DownloadError, ValueError) as exc:
                self.events.put(("done", str(exc)))
            except Exception as exc:
                log.exception("Texterkennung fehlgeschlagen")
                self.events.put(("done", f"Fehler: {exc}"))

        threading.Thread(target=target, daemon=True).start()

    def _poll(self) -> None:
        if not self.win.winfo_exists():
            return
        try:
            while True:
                kind, *payload = self.events.get_nowait()
                if kind == "progress":
                    done, total, text = payload
                    if total:
                        self.progress.configure(value=done * 100 / total)
                    self.info.set(text or (f"{done / 1e6:.0f} von {total / 1e6:.0f} MB" if total else ""))
                elif kind == "info":
                    self.info.set(payload[0])
                elif kind == "result":
                    self._show_result(*payload)
                else:  # done, downloaded
                    self.busy = False
                    self.info.set(payload[0])
                    self.refresh_languages()
        except queue.Empty:
            pass
        self.win.after(POLL_MS, self._poll)

    def toggle_settings(self, show: bool | None = None) -> None:
        """Sprachauswahl und Optionen ein- oder ausklappen (nach der Erkennung braucht die Prüfansicht den Platz)."""
        visible = bool(self.langs_frame.winfo_ismapped()) if show is None else not show
        for frame in (self.langs_frame, self.options_frame):
            if visible:
                frame.grid_remove()
            else:
                frame.grid()
        self.settings_btn.configure(text="Einstellungen ▾" if visible else "Einstellungen ▴")

    def _show_result(self, result: ocr.OcrResult, images: ImageCollector) -> None:
        self.busy = False
        if result.text.strip():
            self.toggle_settings(show=False)
        self.images = images
        self.language = result.language
        self.review.show(result)
        figures = len(image_ids(result.text))
        language = f", Sprache: {display_name(result.language)}" if result.language else ""
        self.info.set(f"Fertig: {result.pages} Seite(n) erkannt, {len(result.text)} Zeichen, {figures} Abbildung(en){language}. "
                      "Bitte prüfen: markierte Wörter kennt das Wörterbuch nicht (◀ ▶ springt hin, links die Stelle im Bild).")
        self.progress.configure(value=100)
        if not result.text.strip():
            self.info.set("Es wurde kein Text erkannt.")
        self._update_buttons()

    # --- Ergebnis -----------------------------------------------------------------------------

    def text(self) -> str:
        return self.result.get("1.0", "end-1c").strip()

    def save(self) -> None:
        content = self.text()
        if not content:
            return
        name = self.source.stem if self.source is not None else "Texterkennung"
        path = filedialog.asksaveasfilename(parent=self.win, defaultextension=".docx", filetypes=SAVE_FILETYPES, initialfile=name)
        if not path:
            return
        try:
            save_document(content, path, self.language or self.config.lang_source, images=self.images.images.get)
        except Exception as exc:
            log.exception("Speichern fehlgeschlagen")
            messagebox.showerror("Fehler", f"Speichern fehlgeschlagen: {exc}", parent=self.win)
        else:
            self.info.set(f"Gespeichert: {path}")

    def strip_images(self) -> None:
        content = self.text()
        count = len(image_ids(content))
        self.result.delete("1.0", tk.END)
        self.result.insert("1.0", ocr.strip_images(content))
        self.review.refresh()
        self.info.set(f"{count} Bild(er) entfernt.")
        self._update_buttons()

    def translate(self) -> None:
        content = self.text()
        if content and self.on_translate is not None:
            self.on_translate(content, self.images, self.language)
            self.win.destroy()

    def _update_buttons(self) -> None:
        idle = tk.DISABLED if self.busy else tk.NORMAL
        content = self.result.get("1.0", "end-1c")
        has_text = bool(content.strip())
        for button in (self.file_btn, self.folder_btn, self.download_btn):
            button.configure(state=idle)
        self.start_btn.configure(state=tk.NORMAL if self.source is not None and not self.busy else tk.DISABLED)
        self.cancel_btn.configure(state=tk.NORMAL if self.busy else tk.DISABLED)
        ready = tk.NORMAL if has_text and not self.busy else tk.DISABLED
        self.save_btn.configure(state=ready)
        self.translate_btn.configure(state=ready)
        self.strip_btn.configure(state=ready if image_ids(content) else tk.DISABLED)

    def close(self) -> None:
        if self.busy and not messagebox.askyesno("Läuft noch", "Abbrechen und schließen?", parent=self.win):
            return
        self.cancel.set()
        self.win.destroy()


class ConvertDialog:
    """Ein Dokument (gespeicherte Übersetzung als MD/TXT, aber auch PDF, DOCX, EPUB) einlesen und in einem anderen Format
    speichern; „Bilder entfernen“ lässt die Bilder weg."""

    def __init__(self, parent: tk.Misc, language: str = "de"):
        self.language = language
        self.text = ""
        self.images = ImageCollector()
        self.failed: list[str] = []
        self.source: Path | None = None
        win = self.win = tk.Toplevel(parent)
        win.title("Umwandeln")
        win.columnconfigure(0, weight=1)
        ttk.Label(win, text="Liest ein Dokument (z. B. eine gespeicherte und bearbeitete Übersetzung) und speichert es in einem "
                            "anderen Format. Überschriften mit # werden zu Kapiteln.", wraplength=460).grid(row=0, column=0, padx=10, pady=(10, 4), sticky="w")
        picks = ttk.Frame(win)
        picks.grid(row=1, column=0, padx=10, pady=4, sticky="w")
        ttk.Button(picks, text="Dokument wählen…", command=self.pick).pack(side=tk.LEFT)
        ttk.Button(picks, text="Ganzen Ordner umwandeln…", command=lambda: FolderConvertDialog(self.win, self.language)).pack(side=tk.LEFT, padx=8)
        self.info = tk.StringVar(value="Noch kein Dokument gewählt.")
        ttk.Label(win, textvariable=self.info, wraplength=460).grid(row=2, column=0, padx=10, pady=4, sticky="w")
        buttons = ttk.Frame(win)
        buttons.grid(row=3, column=0, pady=10)
        self.strip_btn = ttk.Button(buttons, text="Bilder entfernen", command=self.strip_images, state=tk.DISABLED)
        self.strip_btn.pack(side=tk.LEFT, padx=4)
        self.save_btn = ttk.Button(buttons, text="Speichern als…", command=self.save, state=tk.DISABLED)
        self.save_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Schließen", command=win.destroy).pack(side=tk.LEFT, padx=4)

    def pick(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in SUPPORTED_EXTENSIONS)
        path = filedialog.askopenfilename(parent=self.win, title="Dokument wählen",
                                          filetypes=[("Dokumente", patterns), ("Alle Dateien", "*.*")])
        if path:
            self.load(Path(path))

    def load(self, path: Path) -> None:
        images = ImageCollector()
        try:
            self.win.configure(cursor="watch")
            self.win.update_idletasks()
            text = read_document(path, images)
        except Exception as exc:
            log.exception("Lesen fehlgeschlagen")
            messagebox.showerror("Fehler", f"Lesen fehlgeschlagen: {exc}", parent=self.win)
            return
        finally:
            self.win.configure(cursor="")
        if not text.strip():
            messagebox.showwarning("Leer", "Das Dokument enthält keinen Text (gescannt? → Texterkennung).", parent=self.win)
            return
        self.source, self.text, self.images, self.failed = path, text, images, list(images.failed)
        self._describe()

    def _describe(self, extra: str = "") -> None:
        figures = len(image_ids(self.text))
        missing = f" {len(self.failed)} Bild(er) waren nicht zu laden." if self.failed else ""
        self.info.set(f"{self.source.name}: {len(self.text.split(chr(10) * 2))} Absätze, {figures} Bild(er).{missing}{extra}")
        self.strip_btn.configure(state=tk.NORMAL if figures else tk.DISABLED)
        self.save_btn.configure(state=tk.NORMAL)

    def strip_images(self) -> None:
        count = len(image_ids(self.text))
        self.text = ocr.strip_images(self.text)
        self._describe(f" {count} Bild(er) entfernt.")

    def save(self) -> None:
        if not self.text or self.source is None:
            return
        target = filedialog.asksaveasfilename(parent=self.win, title="Speichern als", defaultextension=".docx",
                                              filetypes=SAVE_FILETYPES, initialfile=self.source.stem)
        if not target:
            return
        if Path(target).resolve() == self.source.resolve():
            messagebox.showwarning("Gleiche Datei", "Bitte einen anderen Dateinamen wählen (das Original bliebe sonst nicht erhalten).", parent=self.win)
            return
        try:
            save_document(self.text, target, self.language, images=self.images.images.get)
        except Exception as exc:
            log.exception("Umwandeln fehlgeschlagen")
            messagebox.showerror("Fehler", f"Umwandeln fehlgeschlagen: {exc}", parent=self.win)
        else:
            self.info.set(f"Gespeichert: {target}")


class FolderConvertDialog:
    """Alle lesbaren Dokumente eines Ordners (MD/TXT/PDF/DOCX/EPUB/HTML) in ein Format umwandeln. Vorschlag für den Zielordner:
    neben dem Quellordner („Name (DOCX)“), Unterordner werden gespiegelt, vorhandene Dateien bleiben ohne Häkchen stehen.
    Läuft in einem Hintergrund-Thread; Abbrechen wirkt vor der nächsten Datei. Am Ende stehen Fehler und fehlende Bilder im Feld."""

    def __init__(self, parent: tk.Misc, language: str = "de"):
        self.language = language
        self.events: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.result: FolderResult | None = None
        win = self.win = tk.Toplevel(parent)
        win.title("Ordner umwandeln")
        win.columnconfigure(1, weight=1)
        win.rowconfigure(7, weight=1)
        ttk.Label(win, text="Wandelt alle Dokumente eines Ordners (MD, TXT, PDF, DOCX, EPUB, HTML) in ein Format um. "
                            "Bilder aus dem Netz werden bei HTML nicht übernommen.", wraplength=520).grid(row=0, column=0, columnspan=3, padx=10, pady=(10, 4), sticky="w")
        self.source = tk.StringVar()
        self.target = tk.StringVar()
        self.format = tk.StringVar(value="DOCX")
        self.recursive = tk.BooleanVar(value=True)
        self.overwrite = tk.BooleanVar(value=False)
        ttk.Label(win, text="Ordner:").grid(row=1, column=0, padx=(10, 4), pady=2, sticky="w")
        ttk.Entry(win, textvariable=self.source, width=50).grid(row=1, column=1, pady=2, sticky="we")
        ttk.Button(win, text="Wählen…", command=self.pick_source).grid(row=1, column=2, padx=10, pady=2)
        ttk.Label(win, text="Ziel:").grid(row=2, column=0, padx=(10, 4), pady=2, sticky="w")
        ttk.Entry(win, textvariable=self.target, width=50).grid(row=2, column=1, pady=2, sticky="we")
        ttk.Button(win, text="Wählen…", command=self.pick_target).grid(row=2, column=2, padx=10, pady=2)
        options = ttk.Frame(win)
        options.grid(row=3, column=0, columnspan=3, padx=10, pady=4, sticky="w")
        ttk.Label(options, text="Format:").pack(side=tk.LEFT)
        box = ttk.Combobox(options, textvariable=self.format, state="readonly", width=6,
                           values=[ext.lstrip(".").upper() for ext in TARGET_EXTENSIONS])
        box.pack(side=tk.LEFT, padx=(4, 12))
        box.bind("<<ComboboxSelected>>", lambda _e: self._suggest_target())
        ttk.Checkbutton(options, text="Unterordner einbeziehen", variable=self.recursive).pack(side=tk.LEFT, padx=6)
        ttk.Checkbutton(options, text="Vorhandene Dateien überschreiben", variable=self.overwrite).pack(side=tk.LEFT, padx=6)
        self.progress = ttk.Progressbar(win, mode="determinate")
        self.progress.grid(row=4, column=0, columnspan=3, padx=10, pady=4, sticky="we")
        self.status = tk.StringVar(value="Ordner wählen.")
        ttk.Label(win, textvariable=self.status, wraplength=520).grid(row=5, column=0, columnspan=3, padx=10, sticky="w")
        buttons = ttk.Frame(win)
        buttons.grid(row=6, column=0, columnspan=3, pady=6)
        self.start_btn = ttk.Button(buttons, text="Umwandeln", command=self.start)
        self.start_btn.pack(side=tk.LEFT, padx=4)
        self.cancel_btn = ttk.Button(buttons, text="Abbrechen", command=self.cancel.set, state=tk.DISABLED)
        self.cancel_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Schließen", command=self.close).pack(side=tk.LEFT, padx=4)
        self.report = scrolledtext.ScrolledText(win, height=10, width=70, wrap=tk.WORD, state=tk.DISABLED)
        self.report.grid(row=7, column=0, columnspan=3, padx=10, pady=(0, 10), sticky="nsew")
        win.protocol("WM_DELETE_WINDOW", self.close)
        self._auto_target = ""

    def pick_source(self) -> None:
        folder = filedialog.askdirectory(parent=self.win, title="Ordner mit Dokumenten wählen")
        if folder:
            self.source.set(folder)
            self._suggest_target(force=True)

    def pick_target(self) -> None:
        folder = filedialog.askdirectory(parent=self.win, title="Zielordner wählen")
        if folder:
            self.target.set(folder)

    def _extension(self) -> str:
        return "." + self.format.get().lower()

    def _suggest_target(self, force: bool = False) -> None:
        """Zielordner vorschlagen, solange der Benutzer keinen eigenen eingetragen hat."""
        if not self.source.get().strip() or not (force or self.target.get() in ("", self._auto_target)):
            return
        self._auto_target = str(default_target_folder(Path(self.source.get().strip()), self._extension()))
        self.target.set(self._auto_target)

    def start(self) -> None:
        if self.busy:
            return
        source, target = self.source.get().strip(), self.target.get().strip()
        if not source or not Path(source).is_dir():
            messagebox.showwarning("Ordner", "Bitte einen vorhandenen Ordner wählen.", parent=self.win)
            return
        if not target:
            self._suggest_target(force=True)
            target = self.target.get()
        self.busy = True
        self.cancel.clear()
        self.result = None
        self.start_btn.configure(state=tk.DISABLED)
        self.cancel_btn.configure(state=tk.NORMAL)
        self._set_report("")
        self.status.set("Suche Dokumente…")
        args = (Path(source), Path(target), self._extension(), self.recursive.get(), self.overwrite.get())
        # Der Thread darf `self` nicht halten: gibt er als Letzter die Tk-Variablen frei, stürzt Tcl ab (falscher Thread).
        # Aus demselben Grund vorher hier aufräumen: sonst sammelt die Speicherbereinigung alte Fenster im Thread ein.
        gc.collect()
        events, cancel, language = self.events, self.cancel, self.language

        def work() -> None:
            try:
                result = convert_folder(*args, language=language, cancelled=cancel.is_set,
                                        on_progress=lambda i, n, f: events.put(("progress", (i, n, f))))
                events.put(("done", result))
            except Exception as exc:
                log.exception("Ordner umwandeln fehlgeschlagen")
                events.put(("error", str(exc)))

        threading.Thread(target=work, daemon=True).start()
        self.win.after(POLL_MS, self._poll)

    def _poll(self) -> None:
        if not self.win.winfo_exists():
            return  # Fenster geschlossen
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "progress":
                    index, total, file = value
                    self.progress.configure(maximum=max(total, 1), value=index)
                    self.status.set(f"{index}/{total}: {file.name}" if index < total else f"{total} Datei(en) bearbeitet.")
                elif kind == "done":
                    self._finish(value)
                    return
                elif kind == "error":
                    self._finish(None, value)
                    return
        except queue.Empty:
            pass
        if self.win.winfo_exists():
            self.win.after(POLL_MS, self._poll)

    def _finish(self, result: FolderResult | None, error: str = "") -> None:
        self.busy = False
        self.result = result
        self.start_btn.configure(state=tk.NORMAL)
        self.cancel_btn.configure(state=tk.DISABLED)
        if result is None:
            self.status.set(f"Fehler: {error}")
            return
        report = result.report(Path(self.source.get().strip()))
        self.status.set(report.splitlines()[0] + (f" Ziel: {self.target.get()}" if result.converted else ""))
        self._set_report(report)

    def _set_report(self, text: str) -> None:
        self.report.configure(state=tk.NORMAL)
        self.report.delete("1.0", tk.END)
        self.report.insert("1.0", text)
        self.report.configure(state=tk.DISABLED)

    def close(self) -> None:
        self.cancel.set()  # ein laufender Thread hört vor der nächsten Datei auf
        self.win.destroy()


class OcrReviewPanel(ttk.Frame):
    """Prüfansicht nach der Texterkennung: links das Seitenbild mit der Zeile, in der der Cursor steht (rot umrahmt), rechts der
    korrigierbare Text. Wörter, die weder Wörterliste noch Glossar noch eigenes Wörterbuch kennen, sind markiert; dazu die
    geschätzte Qualität (Anteil bekannter Wörter) für das Dokument und die gezeigte Seite."""

    REFRESH_MS = 700

    def __init__(self, parent: tk.Misc, config: Config):
        super().__init__(parent)
        self.config = config
        self.views: list[PageView] = []
        self.page = 0
        self.zoom = 1.0
        self.marked: tuple[float, float, float, float] | None = None
        self.checker = WordChecker(set())
        self.problems: list[tuple[int, int, str]] = []
        self._photo = None
        self._pending: str | None = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        panes = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        panes.grid(row=0, column=0, sticky="nsew")

        left = ttk.Frame(panes)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        nav = ttk.Frame(left)
        nav.grid(row=0, column=0, sticky="we")
        ttk.Button(nav, text="◀", width=3, command=lambda: self.show_page(self.page - 1)).pack(side=tk.LEFT)
        self.page_text = tk.StringVar(value="kein Seitenbild")
        ttk.Label(nav, textvariable=self.page_text).pack(side=tk.LEFT, padx=6)
        ttk.Button(nav, text="▶", width=3, command=lambda: self.show_page(self.page + 1)).pack(side=tk.LEFT)
        ttk.Button(nav, text="+", width=3, command=lambda: self.set_zoom(self.zoom * 1.25)).pack(side=tk.RIGHT)
        ttk.Button(nav, text="−", width=3, command=lambda: self.set_zoom(self.zoom / 1.25)).pack(side=tk.RIGHT)
        self.canvas = tk.Canvas(left, background="#808080", highlightthickness=0, width=420)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        ys = ttk.Scrollbar(left, orient=tk.VERTICAL, command=self.canvas.yview)
        ys.grid(row=1, column=1, sticky="ns")
        xs = ttk.Scrollbar(left, orient=tk.HORIZONTAL, command=self.canvas.xview)
        xs.grid(row=2, column=0, sticky="we")
        self.canvas.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.canvas.bind("<Configure>", lambda _e: self._draw())
        panes.add(left, weight=1)

        right = ttk.Frame(panes)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)
        self.quality = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.quality).grid(row=0, column=0, sticky="w")
        tools = ttk.Frame(right)
        tools.grid(row=1, column=0, sticky="we", pady=2)
        ttk.Button(tools, text="◀ Unbekanntes", command=lambda: self.jump(-1)).pack(side=tk.LEFT)
        ttk.Button(tools, text="Unbekanntes ▶", command=lambda: self.jump(1)).pack(side=tk.LEFT, padx=4)
        ttk.Button(tools, text="Ins Wörterbuch", command=self.add_word).pack(side=tk.LEFT)
        ttk.Button(tools, text="Überall ersetzen…", command=self.replace_all).pack(side=tk.LEFT, padx=4)
        self.text = scrolledtext.ScrolledText(right, wrap=tk.WORD, undo=True, height=16, font="TkTextFont")
        self.text.grid(row=2, column=0, sticky="nsew")
        self.text.tag_configure("unknown", background="#ffd0d0")
        self.text.tag_configure("current", background="#ffb000")
        self.text.bind("<KeyRelease>", lambda _e: self._schedule())
        self.text.bind("<ButtonRelease-1>", lambda _e: self.follow_cursor())
        panes.add(right, weight=2)

    # --- Inhalt ---------------------------------------------------------------------------------

    def show(self, result: ocr.OcrResult) -> None:
        self.views = list(result.views)
        codes = [result.language] if result.language else list(self.config.ocr_languages)
        try:
            glossary = load_glossary(self.config.glossary_path or GLOSSARY_PATH)
        except Exception:
            glossary = {}
        self.checker = WordChecker.load(codes, ocr.TESSDATA_DIR, glossary=glossary)
        self.text.delete("1.0", tk.END)
        self.text.insert("1.0", result.text)
        self.text.edit_reset()
        self.page = 0
        self.marked = None
        self.refresh()
        self.show_page(0)

    def content(self) -> str:
        return self.text.get("1.0", "end-1c")

    def _schedule(self) -> None:
        if self._pending is not None:
            self.after_cancel(self._pending)
        self._pending = self.after(self.REFRESH_MS, self.refresh)

    def refresh(self) -> None:
        """Markierungen und Qualität neu berechnen (nach Änderungen am Text)."""
        self._pending = None
        text = self.content()
        self.text.tag_remove("unknown", "1.0", tk.END)
        self.problems = self.checker.problems(text)
        for start, end, _word in self.problems:
            self.text.tag_add("unknown", f"1.0+{start}c", f"1.0+{end}c")
        self._update_quality(text)

    def _update_quality(self, text: str | None = None) -> None:
        if not self.checker.available:
            self.quality.set("Keine Wörterliste für diese Sprache: „Fehlende Sprachen laden“ holt sie (Deutsch, Englisch, Französisch, "
                             "Spanisch). Ohne Liste wird nichts markiert.")
            return
        known, total = self.checker.quality(text if text is not None else self.content())
        line = quality_text(known, total)
        if self.views:
            page_text = " ".join(item[4] for item in self.views[self.page].lines)
            pk, pt = self.checker.quality(page_text)
            if pt:
                line += f" · Seite {self.page + 1}: {round(100 * pk / pt)} %"
        self.quality.set(f"{line} · {len(self.problems)} markiert")

    # --- Seitenbild -----------------------------------------------------------------------------

    def show_page(self, index: int, mark: tuple[float, float, float, float] | None = None) -> None:
        if not self.views:
            self.page_text.set("kein Seitenbild")
            self.canvas.delete("all")
            return
        index = max(0, min(index, len(self.views) - 1))
        if index != self.page:
            self.marked = None
        self.page = index
        if mark is not None:
            self.marked = mark
        self.page_text.set(f"Seite {index + 1}/{len(self.views)}")
        self._draw()
        self._update_quality()

    def set_zoom(self, zoom: float) -> None:
        self.zoom = max(0.5, min(zoom, 4.0))
        self._draw()

    def _draw(self) -> None:
        if not self.views:
            return
        import base64

        import pymupdf

        view = self.views[self.page]
        width = max(self.canvas.winfo_width(), 200)
        target = width * self.zoom
        with pymupdf.open(stream=view.image, filetype="jpeg") as doc:
            scale = target / doc[0].rect.width
            png = doc[0].get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")
            shown_w, shown_h = doc[0].rect.width * scale, doc[0].rect.height * scale
        self._photo = tk.PhotoImage(data=base64.b64encode(png))
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")
        self.canvas.configure(scrollregion=(0, 0, shown_w, shown_h))
        if self.marked is not None:
            f = shown_w / view.width
            x0, y0, x1, y1 = (v * f for v in self.marked)
            self.canvas.create_rectangle(x0 - 3, y0 - 3, x1 + 3, y1 + 3, outline="#e00000", width=3)
            self.canvas.yview_moveto(max(0.0, (y0 - 80) / max(shown_h, 1)))

    # --- Prüfen ---------------------------------------------------------------------------------

    def _cursor(self) -> int:
        return len(self.text.get("1.0", tk.INSERT))

    def follow_cursor(self) -> None:
        """Die Zeile, in der das Wort unter dem Cursor steht, im Seitenbild zeigen."""
        text = self.content()
        pos = self._cursor()
        word_match = None
        for m in re.finditer(r"[^\W_][\w'’\-]*", text):
            if m.start() <= pos <= m.end():
                word_match = m
                break
        if word_match is None:
            return
        self._show_location(text, word_match.start(), word_match.end())

    def _show_location(self, text: str, start: int, end: int) -> None:
        found = locate(self.views, text[start:end], text[max(0, start - 40):end + 40], self.page)
        if found is not None:
            page, line = found
            x0, y0, x1, y1, _ = self.views[page].lines[line]
            self.show_page(page, (x0, y0, x1, y1))

    def jump(self, direction: int) -> None:
        """Zum nächsten (1) oder vorigen (−1) markierten Wort springen, es auswählen und im Bild zeigen."""
        if self._pending is not None:
            self.refresh()
        if not self.problems:
            return
        pos = self._cursor()
        if direction > 0:
            target = next((p for p in self.problems if p[0] > pos), self.problems[0])
        else:
            target = next((p for p in reversed(self.problems) if p[0] < pos - 1), self.problems[-1])
        start, end, _ = target
        self.text.tag_remove("current", "1.0", tk.END)
        self.text.tag_remove(tk.SEL, "1.0", tk.END)
        self.text.tag_add(tk.SEL, f"1.0+{start}c", f"1.0+{end}c")
        self.text.mark_set(tk.INSERT, f"1.0+{start}c")
        self.text.see(f"1.0+{start}c")
        self.text.focus_set()
        self._show_location(self.content(), start, end)

    def _word_at_cursor(self) -> str:
        try:
            selected = self.text.get(tk.SEL_FIRST, tk.SEL_LAST).strip()
        except tk.TclError:
            selected = ""
        if selected:
            return selected
        pos = self._cursor()
        for start, end, word in self.problems:
            if start <= pos <= end:
                return word
        return ""

    def add_word(self) -> None:
        """Das markierte Wort unter dem Cursor (oder die Auswahl) ins eigene Wörterbuch: es gilt künftig als bekannt."""
        word = self._word_at_cursor()
        if not word:
            messagebox.showinfo("Ins Wörterbuch", "Bitte zuerst ein markiertes Wort anklicken oder auswählen.", parent=self)
            return
        for part in re.split(r"[-‐\s]+", word):
            if part and not self.checker.is_known(part):
                add_user_word(part)
                self.checker.extra.add(part.lower())
        self.refresh()

    def replace_all(self) -> None:
        """Ein Wort im ganzen Text ersetzen (nur ganze Wörter): ein Lesefehler wiederholt sich oft."""
        old = simpledialog.askstring("Überall ersetzen", "Wort:", initialvalue=self._word_at_cursor(), parent=self)
        if not old:
            return
        new = simpledialog.askstring("Überall ersetzen", f"„{old}“ ersetzen durch:", initialvalue=old, parent=self)
        if new is None:
            return
        text = self.content()
        pattern = re.compile(rf"(?<![\w]){re.escape(old)}(?![\w])")
        changed, count = pattern.subn(new, text)
        if count:
            top = self.text.yview()[0]
            self.text.delete("1.0", tk.END)
            self.text.insert("1.0", changed)
            self.text.yview_moveto(top)
            self.refresh()
        messagebox.showinfo("Überall ersetzen", f"{count} Stelle(n) ersetzt.", parent=self)

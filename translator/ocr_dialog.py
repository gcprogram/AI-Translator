"""Dialoge zur Texterkennung und zum Umwandeln: „Texterkennung (OCR)…“ (Scan → Text, speichern oder übersetzen) und
„Umwandeln…“ (Dokument → anderes Format, wahlweise ohne Bilder)."""
from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Callable

from . import ocr
from .config import Config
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

    def __init__(self, parent: tk.Misc, config: Config, on_translate: Callable[[str, ImageCollector, str | None], None] | None = None):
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
        win.minsize(640, 560)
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

        langs = ttk.LabelFrame(win, text="Sprachen der Vorlage (die passende wird an der ersten Seite erkannt)")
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

        options = ttk.Frame(win)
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

        self.result = scrolledtext.ScrolledText(win, wrap=tk.WORD, undo=True, height=16)
        self.result.grid(row=5, column=0, sticky="nsew", padx=10, pady=4)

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

    # --- Sprachen -----------------------------------------------------------------------------

    def refresh_languages(self) -> None:
        installed = set(ocr.installed_languages())
        for lang in ocr.LANGUAGES:
            state = "geladen" if lang.code in installed else f"fehlt, {lang.size_text}"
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
        if not missing:
            self.info.set("Alle gewählten Sprachen sind vorhanden.")
            return

        def work() -> None:
            for i, code in enumerate(missing):
                lang = ocr.language(code)
                self.events.put(("info", f"Lade {lang.title} ({i + 1}/{len(missing)})…"))
                ocr.download_language(code, on_progress=lambda done, total: self.events.put(("progress", done, total, "")),
                                      cancel=self.cancel)
            self.events.put(("downloaded", f"{len(missing)} Sprache(n) geladen."))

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

    def _show_result(self, result: ocr.OcrResult, images: ImageCollector) -> None:
        self.busy = False
        self.images = images
        self.language = result.language
        self.result.delete("1.0", tk.END)
        self.result.insert("1.0", result.text)
        self.result.edit_reset()
        figures = len(image_ids(result.text))
        language = f", Sprache: {display_name(result.language)}" if result.language else ""
        self.info.set(f"Fertig: {result.pages} Seite(n) erkannt, {len(result.text)} Zeichen, {figures} Abbildung(en){language}. "
                      "Der Text ist im Feld korrigierbar.")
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
        ttk.Button(win, text="Dokument wählen…", command=self.pick).grid(row=1, column=0, padx=10, pady=4, sticky="w")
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

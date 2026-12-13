"""Tkinter-Oberfläche. Worker-Threads sprechen mit der GUI ausschließlich über eine Queue."""
from __future__ import annotations

import dataclasses
import logging
import queue
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

from .address import ADDRESS_AUTO, ADDRESS_DU, ADDRESS_SIE
from .batch_dialog import BatchDialog
from .chunking import Chunk, split_into_chunks
from .config import APP_DIR, BACKEND_LOCAL, BACKEND_SERVER, Config, normalize_server_url
from .documents import SUPPORTED_EXTENSIONS, read_document
from .dialogs import FindReplaceDialog, GlossaryDialog, ModelDialog
from .engine import LocalServer, engine_exe, local_models, model_path
from .eta import eta_text
from .exporters import SAVE_FILETYPES, save_document
from .glossary import format_glossary, parse_glossary
from .images import ImageCollector
from .langdetect import check_has_text, resolve_source
from . import ocr
from .ocr_dialog import ConvertDialog, OcrDialog, ocr_options
from .languages import DISPLAY_LIST, code_from_display, display_name
from .llm_client import LLMClient
from .pipeline import CONNECTION_RETRY_DELAYS, Cancelled, ChunkResult, TranslationPipeline, build_context
from .session import SESSION_FILE_SUFFIX, SessionData, SessionFileError, SessionSection, read_session, write_session

log = logging.getLogger(__name__)
POLL_MS = 100


class ReviewRequested(Exception):
    """Die Texterkennung ist fertig: der Lauf endet hier, das Ergebnis geht in die Prüfansicht (übersetzt wird erst danach,
    mit „Übersetzen“ im OCR-Dialog)."""

    def __init__(self, result, images: ImageCollector, path: str):
        super().__init__("Texterkennung fertig")
        self.result, self.images, self.path = result, images, path


def prepare_config(config: Config, local: LocalServer, cancel: threading.Event, on_status) -> Config:
    """Bei einem lokalen Modell: llama-server starten (falls nötig) und die Einstellungen auf dessen Adresse stellen.
    Läuft im Worker-Thread, das Laden eines großen Modells dauert."""
    if not config.is_local:
        return config
    exe = engine_exe()
    if exe is None:
        raise ValueError("Das Programm llama-server fehlt. Einstellungen → „Modelle herunterladen…“.")
    path = model_path(config.local_model)
    if not config.local_model or not path.is_file():
        raise ValueError(f"Das lokale Modell „{config.local_model}“ fehlt. Einstellungen → „Modelle herunterladen…“.")
    url = local.ensure(exe, path, cancel, on_status=on_status)
    return dataclasses.replace(config, server_url=url, model=config.local_model, api_key="", ca_cert="")


def make_pipeline(config: Config, on_retry=None) -> TranslationPipeline:
    return TranslationPipeline(LLMClient(config.base_url, config.api_key, config.ca_cert), config, on_retry=on_retry)


class TranslatorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.config = Config.load()
        self.events: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.worker: threading.Thread | None = None
        self.settings_win: tk.Toplevel | None = None
        self.model_combo: ttk.Combobox | None = None
        self.local = LocalServer(log_path=APP_DIR / "llama-server.log")  # llama-server für lokale Modelle, startet erst bei Bedarf
        self.batch: BatchDialog | None = None  # Dialog „Stapel übersetzen“ (läuft unabhängig vom Hauptfenster)

        self.sections: list[int] = []  # Abschnittsnummern in Reihenfolge; Marke 'sec<n>' in beiden Textfeldern
        self.warning_sections: list[int] = []  # Abschnitt je Zeile der Hinweisliste
        self.live: int | None = None  # Abschnitt, der gerade gestreamt wird
        self.live_text = ""  # was bisher in diesen Abschnitt gestreamt wurde: weicht das Textfeld davon ab, hat der Benutzer getippt
        self.interrupted: int | None = None  # Abschnitt, dessen Stream durch Abbruch/Fehler unvollständig blieb

        self.images = ImageCollector()  # Bilder des geöffneten Dokuments (Platzhalter [[Bild n]] im Text)
        self.pending: list[Chunk] = []  # noch nicht übersetzte Abschnitte: Grundlage für „Fortsetzen“
        self.total = 0  # Abschnitte insgesamt (Nummerierung bleibt beim Fortsetzen erhalten)
        self.glossary: dict[str, str] = {}
        self.run_config: Config | None = None
        self.last_result: ChunkResult | None = None
        self.run_started = 0.0  # für die Restzeit: Beginn des Laufs, Zeichen gesamt/fertig in diesem Lauf
        self.run_total_chars = 0
        self.run_done_chars = 0

        root.title("AI-Translator")
        root.geometry("1100x700")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)
        self._build_toolbar()
        self._build_panes()
        self._build_warnings()
        self._build_statusbar()
        root.bind("<Control-f>", lambda _e: self.open_find())
        root.bind("<Control-h>", lambda _e: self.open_find())
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(POLL_MS, self._poll)

    # --- Aufbau ------------------------------------------------------------------------------

    def _build_toolbar(self) -> None:
        # zwei Zeilen: in einer passten die Knöpfe nicht mehr ins Fenster (rechts verschwanden sie)
        toolbar = ttk.Frame(self.root)
        toolbar.grid(row=0, column=0, sticky="we", padx=10, pady=(8, 4))
        bar = ttk.Frame(toolbar)
        bar.pack(fill=tk.X)
        self.open_btn = ttk.Button(bar, text="Datei übersetzen…", command=self.open_file)
        self.open_btn.pack(side=tk.LEFT)
        ttk.Button(bar, text="Stapel übersetzen…", command=self.open_batch).pack(side=tk.LEFT, padx=(4, 0))
        self.cancel_btn = ttk.Button(bar, text="Abbrechen", command=self.cancel.set, state=tk.DISABLED)
        self.cancel_btn.pack(side=tk.LEFT, padx=4)
        self.resume_btn = ttk.Button(bar, text="Fortsetzen", command=self.resume, state=tk.DISABLED)
        self.resume_btn.pack(side=tk.LEFT)
        self.load_session_btn = ttk.Button(bar, text="Sitzung laden…", command=self.load_session)
        self.load_session_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(bar, text="Sitzung speichern…", command=self.save_session).pack(side=tk.LEFT)
        ttk.Button(bar, text="Ergebnis speichern…", command=self.save_result).pack(side=tk.LEFT, padx=4)
        self.ocr_btn = ttk.Button(bar, text="Texterkennung (OCR)…", command=self.open_ocr)
        self.ocr_btn.pack(side=tk.LEFT)
        ttk.Button(bar, text="Umwandeln…", command=self.convert).pack(side=tk.LEFT, padx=4)

        tools = ttk.Frame(toolbar)
        tools.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(tools, text="Sprachen:").pack(side=tk.LEFT)
        self.source_combo = self._lang_combo(tools, self.config.lang_source)
        ttk.Label(tools, text="→").pack(side=tk.LEFT)
        self.target_combo = self._lang_combo(tools, self.config.lang_target)
        ttk.Button(tools, text="Einstellungen", command=self.open_settings).pack(side=tk.RIGHT)
        ttk.Button(tools, text="Glossar…", command=self.open_glossary).pack(side=tk.RIGHT, padx=4)
        ttk.Button(tools, text="Suchen/Ersetzen…", command=self.open_find).pack(side=tk.RIGHT)

    def _lang_combo(self, parent, code: str) -> ttk.Combobox:
        combo = ttk.Combobox(parent, values=DISPLAY_LIST, state="readonly", width=18)
        combo.set(display_name(code))
        combo.pack(side=tk.LEFT, padx=(10, 4))
        combo.bind("<<ComboboxSelected>>", lambda _e: self._languages_changed())
        return combo

    def _build_panes(self) -> None:
        panes = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        panes.grid(row=1, column=0, sticky="nsew", padx=10)
        self.source_view = self._text_pane(panes, "Original", editable=False)
        self.output = self._text_pane(panes, "Übersetzung (frei bearbeitbar)", editable=True)
        self.source_view.tag_configure("current", background="#fff2a8", foreground="black")
        for event in ("<ButtonRelease-1>", "<KeyRelease>"):
            self.output.bind(event, lambda _e: self._highlight_source(self._section_at(self.output)))

    @staticmethod
    def _text_pane(panes: ttk.PanedWindow, title: str, editable: bool) -> tk.Text:
        frame = ttk.Frame(panes)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        ttk.Label(frame, text=title).grid(row=0, column=0, sticky="w")
        text = scrolledtext.ScrolledText(frame, wrap=tk.WORD, undo=editable, inactiveselectbackground="#b4d5fe")
        text.grid(row=1, column=0, sticky="nsew")
        if not editable:
            text.configure(state=tk.DISABLED)
        panes.add(frame, weight=1)
        return text

    def _build_warnings(self) -> None:
        frame = ttk.Frame(self.root)
        frame.grid(row=2, column=0, sticky="we", padx=10, pady=(6, 0))
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text="Hinweise (Doppelklick springt zum Abschnitt)").grid(row=0, column=0, sticky="w")
        self.warnings = tk.Listbox(frame, height=3, activestyle="none")
        self.warnings.grid(row=1, column=0, sticky="we")
        self.warnings.bind("<Double-Button-1>", lambda _e: self._jump_to_warning())

    def _build_statusbar(self) -> None:
        frame = ttk.Frame(self.root, relief=tk.SUNKEN)
        frame.grid(row=3, column=0, sticky="we", padx=10, pady=8)
        frame.columnconfigure(0, weight=1)
        self.status = tk.StringVar(value="Bereit")
        ttk.Label(frame, textvariable=self.status).grid(row=0, column=0, sticky="w", padx=5)
        self.progress = ttk.Progressbar(frame, length=180, mode="determinate")
        self.progress.grid(row=0, column=1, padx=5, pady=2)

    # --- Aktionen ----------------------------------------------------------------------------

    def _languages_changed(self) -> None:
        self.config.lang_source = code_from_display(self.source_combo.get())
        self.config.lang_target = code_from_display(self.target_combo.get())
        self.config.save()

    def open_file(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in SUPPORTED_EXTENSIONS + ocr.IMAGE_EXTENSIONS)
        path = filedialog.askopenfilename(filetypes=[("Dokumente und Scans", patterns)])
        if not path:
            return
        self._start_translation(path=path)

    def translate_text(self, text: str, images: ImageCollector, language: str | None) -> None:
        """Text aus der Texterkennung übersetzen (Knopf „Übersetzen“ im OCR-Dialog)."""
        if language and language != self.config.lang_source:
            self._on_language(language)
        self._start_translation(text=text, images=images)

    def _start_translation(self, path: str | None = None, text: str | None = None, images: ImageCollector | None = None) -> None:
        if self.worker is not None and self.worker.is_alive():
            messagebox.showwarning("Läuft noch", "Es läuft gerade eine Übersetzung.")
            return
        if self.batch is not None and self.batch.running():
            messagebox.showwarning("Läuft noch", "Es läuft gerade eine Stapelübersetzung.")
            return
        if not self.config.active_model:
            messagebox.showwarning("Kein Modell", "Bitte zuerst in den Einstellungen ein Modell wählen.")
            return
        if self._has_unsaved() and not messagebox.askyesno(
                "Ungespeichert", "Die aktuelle Übersetzung ist nicht gespeichert und wird ersetzt. Fortfahren?"):
            return
        self.cancel.clear()
        self._clear_results()
        self.images = images or ImageCollector()
        self.pending, self.total, self.glossary, self.last_result = [], 0, {}, None
        self.progress.configure(value=0)
        self._set_running(True)
        config = self.run_config = dataclasses.replace(self.config)  # Schnappschuss für den Worker
        self.worker = threading.Thread(target=self._guarded, args=(self._load_and_translate, path, config, text), daemon=True)
        self.worker.start()

    def open_batch(self) -> None:
        """Dialog „Stapel übersetzen“: eine Datei oder einen Ordner ohne Eingriff je Datei übersetzen und speichern."""
        if self.batch is not None and self.batch.win.winfo_exists():
            self.batch.win.lift()
            return
        local = self.local  # der Arbeits-Thread des Dialogs darf das Hauptfenster nicht halten

        def can_start() -> str:
            if self.worker is not None and self.worker.is_alive():
                return "Im Hauptfenster läuft gerade eine Übersetzung."
            if not self.config.active_model:
                return "Bitte zuerst in den Einstellungen ein Modell wählen."
            return ""

        self.batch = BatchDialog(self.root, lambda: dataclasses.replace(self.config),
                                 lambda config, cancel, status: prepare_config(config, local, cancel, status),
                                 make_pipeline, can_start)

    def open_ocr(self) -> None:
        OcrDialog(self.root, self.config, on_translate=self.translate_text)

    def resume(self) -> None:
        """Übersetzung nach Abbruch oder Fehler mit den noch offenen Abschnitten fortsetzen."""
        if not self.pending or self.run_config is None or (self.worker is not None and self.worker.is_alive()):
            return
        config = self.run_config
        self._drop_interrupted()
        context = None
        if config.use_context and self.last_result is not None:
            context = build_context(self.last_result.source, self.last_result.translation)
        self.cancel.clear()
        self._set_running(True)
        self.status.set("Setze fort…")
        self.worker = threading.Thread(
            target=self._guarded, daemon=True,
            args=(self._resume_work, config, list(self.pending), self.glossary, self.total, context))
        self.worker.start()

    def _resume_work(self, config: Config, chunks: list[Chunk], glossary: dict[str, str], total: int, context) -> None:
        run = self._prepare(config)
        self._translate_pending(self._make_pipeline(run), run, chunks, glossary, total, context)

    def _set_running(self, running: bool) -> None:
        self.open_btn.configure(state=tk.DISABLED if running else tk.NORMAL)
        self.ocr_btn.configure(state=tk.DISABLED if running else tk.NORMAL)
        self.load_session_btn.configure(state=tk.DISABLED if running else tk.NORMAL)
        self.cancel_btn.configure(state=tk.NORMAL if running else tk.DISABLED)
        self.resume_btn.configure(state=tk.NORMAL if self.pending and not running else tk.DISABLED)

    def _has_unsaved(self) -> bool:
        return bool(self.output.get("1.0", "end-1c").strip()) and bool(self.output.edit_modified())

    def close(self) -> None:
        if self._has_unsaved() and not messagebox.askyesno(
                "Ungespeichert", "Die Übersetzung ist nicht gespeichert. Programm trotzdem beenden?"):
            return
        self.cancel.set()
        self.local.stop()
        self.root.destroy()

    def open_glossary(self) -> None:
        GlossaryDialog(self.root, self.config)

    def open_find(self) -> None:
        FindReplaceDialog(self.root, self.output)

    def save_result(self) -> None:
        content = self.output.get("1.0", "end-1c").strip()
        if not content:
            messagebox.showwarning("Nichts zu speichern", "Es gibt noch keine Übersetzung.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=SAVE_FILETYPES)
        if not path:
            return
        try:
            save_document(content, path, self.config.lang_target, images=self.images.images.get)
        except Exception as exc:
            log.exception("Speichern fehlgeschlagen")
            messagebox.showerror("Fehler", f"Speichern fehlgeschlagen: {exc}")
        else:
            self.output.edit_modified(False)
            messagebox.showinfo("Gespeichert", path)

    # --- Sicherungsdatei (Übersetzung auf einem anderen Gerät fortsetzen) --------------------

    def _section_text(self, widget: tk.Text, position: int) -> str:
        """Text eines Abschnitts aus dem Textfeld (mit Handarbeit des Benutzers)."""
        end = f"sec{self.sections[position + 1]} -2c" if position + 1 < len(self.sections) else "end-1c"
        return widget.get(f"sec{self.sections[position]}", end).strip()

    def save_session(self) -> None:
        """Sichert fertige und offene Abschnitte, Glossar und Bilder in eine Datei (auch während des Laufs möglich)."""
        notes: dict[int, list[str]] = {}
        for i, section in enumerate(self.warning_sections):
            notes.setdefault(section, []).append(self.warnings.get(i).split(": ", 1)[-1])
        sections = [SessionSection(n, self._section_text(self.source_view, i), self._section_text(self.output, i), notes.get(n, []))
                    for i, n in enumerate(self.sections) if n != self.live]
        if not sections and not self.pending:
            messagebox.showwarning("Nichts zu speichern", "Es gibt noch keine Übersetzung.")
            return
        config = self.run_config or self.config
        path = filedialog.asksaveasfilename(defaultextension=SESSION_FILE_SUFFIX, filetypes=[("Sicherungsdatei", "*.zip")],
                                            initialfile=f"Übersetzung ({config.lang_source}-{config.lang_target}){SESSION_FILE_SUFFIX}")
        if not path:
            return
        data = SessionData(
            lang_source=config.lang_source, lang_target=config.lang_target, total=self.total or len(sections) + len(self.pending),
            glossary=format_glossary(self.glossary), sections=sections, pending=list(self.pending), images=dict(self.images.images))
        try:
            write_session(path, data)
        except Exception as exc:
            log.exception("Sitzung speichern fehlgeschlagen")
            messagebox.showerror("Fehler", f"Speichern fehlgeschlagen: {exc}")
        else:
            self.status.set(f"Sitzung gespeichert: {len(sections)} Abschnitte fertig, {len(self.pending)} offen.")

    def load_session(self) -> None:
        """Lädt eine Sicherungsdatei (vom PC oder vom Handy); danach geht es mit „Fortsetzen“ weiter."""
        if self.worker is not None and self.worker.is_alive():
            return
        path = filedialog.askopenfilename(filetypes=[("Sicherungsdatei", "*.zip"), ("Alle Dateien", "*.*")])
        if not path:
            return
        try:
            data = read_session(path)
        except SessionFileError as exc:
            messagebox.showerror("Sitzung laden", str(exc))
            return
        if not data.sections and not data.pending:
            messagebox.showwarning("Sitzung laden", "Die Datei enthält keine Übersetzung.")
            return
        if self._has_unsaved() and not messagebox.askyesno(
                "Ungespeichert", "Die aktuelle Übersetzung ist nicht gespeichert und wird ersetzt. Fortfahren?"):
            return
        self._clear_results()
        self.images = ImageCollector()
        self.images.images.update(data.images)
        for section in data.sections:
            self.sections.append(section.index)
            self._add_section(self.source_view, section.index, section.source)
            self._add_section(self.output, section.index, section.translation)
            for warning in section.warnings:
                self.warnings.insert(tk.END, f"Abschnitt {section.index}: {warning}")
                self.warning_sections.append(section.index)
        self.pending = list(data.pending)
        self.total = data.total or len(data.sections) + len(data.pending)
        self.glossary = parse_glossary(data.glossary)
        last = data.sections[-1] if data.sections else None
        self.last_result = ChunkResult(last.index, last.source, last.translation) if last else None
        self.interrupted = None
        self.config.lang_source, self.config.lang_target = data.lang_source, data.lang_target
        self.source_combo.set(display_name(data.lang_source))
        self.target_combo.set(display_name(data.lang_target))
        self.config.save()
        self.run_config = dataclasses.replace(self.config)
        self.output.edit_reset()
        self.output.edit_modified(False)
        self.progress.configure(value=len(data.sections) * 100 / max(1, self.total))
        self.status.set(f"Sitzung geladen: {len(data.sections)} Abschnitte fertig, {len(self.pending)} offen („Fortsetzen“).")
        self._set_running(False)
        if self.pending and not self.config.active_model:
            messagebox.showwarning("Kein Modell", "Zum Fortsetzen bitte in den Einstellungen ein Modell wählen.")

    def convert(self) -> None:
        """Ein Dokument (z. B. eine gespeicherte, im Editor überarbeitete Übersetzung) in ein anderes Format umwandeln."""
        ConvertDialog(self.root, self.config.lang_target)

    # --- Abschnitte in den Textfeldern -------------------------------------------------------

    def _clear_results(self) -> None:
        for n in self.sections:
            for widget in (self.source_view, self.output):
                widget.mark_unset(f"sec{n}")
        self.sections.clear()
        self.live = None
        self.warning_sections.clear()
        self.warnings.delete(0, tk.END)
        self.source_view.configure(state=tk.NORMAL)
        self.source_view.delete("1.0", tk.END)
        self.source_view.configure(state=tk.DISABLED)
        self.output.delete("1.0", tk.END)
        self.output.edit_reset()
        self.output.edit_modified(False)

    def _add_section(self, widget: tk.Text, index: int, text: str) -> None:
        widget.configure(state=tk.NORMAL)
        if widget.get("1.0", "end-1c"):
            widget.insert(tk.END, "\n\n")
        widget.mark_set(f"sec{index}", "end-1c")
        widget.mark_gravity(f"sec{index}", tk.LEFT)  # Text am Abschnittsanfang bleibt im Abschnitt
        widget.insert(tk.END, text)
        if widget is self.source_view:
            widget.configure(state=tk.DISABLED)

    def _section_at(self, widget: tk.Text, index: str = tk.INSERT) -> int | None:
        found = None
        for n in self.sections:
            if not widget.compare(f"sec{n}", "<=", index):
                break
            found = n
        return found

    def _highlight_source(self, section: int | None, scroll: bool = True) -> None:
        self.source_view.tag_remove("current", "1.0", tk.END)
        if section is None:
            return
        position = self.sections.index(section)
        end = f"sec{self.sections[position + 1]}" if position + 1 < len(self.sections) else tk.END
        self.source_view.tag_add("current", f"sec{section}", end)
        if scroll:
            self.source_view.see(f"sec{section}")

    def _jump_to_warning(self) -> None:
        selected = self.warnings.curselection()
        if not selected:
            return
        section = self.warning_sections[selected[0]]
        self.output.mark_set(tk.INSERT, f"sec{section}")
        self.output.see(f"sec{section}")
        self.output.focus_set()
        self._highlight_source(section)

    # --- Worker-Thread -----------------------------------------------------------------------

    def _emit(self, kind: str, *payload) -> None:
        self.events.put((kind, *payload))

    def _make_pipeline(self, config: Config) -> TranslationPipeline:
        return make_pipeline(config, on_retry=lambda attempt, reason: self._emit("retry", attempt, reason))

    def _guarded(self, work, *args) -> None:
        try:
            work(*args)
            self._emit("done", "Übersetzung abgeschlossen.")
        except Cancelled:
            self._emit("done", "Abgebrochen.")
        except ReviewRequested as review:
            self._emit("ocr_review", review.result, review.images, review.path)
            self._emit("done", "Texterkennung fertig – bitte im OCR-Fenster prüfen und dann „Übersetzen“.")
        except Exception as exc:
            log.exception("Pipeline-Fehler")
            self._emit("error", str(exc))

    def _prepare(self, config: Config) -> Config:
        return prepare_config(config, self.local, self.cancel, lambda text: self._emit("status", text))

    def _load_and_translate(self, path: str | None, config: Config, text: str | None = None) -> None:
        config = self._prepare(config)
        if text is None:
            text = self._read_with_ocr(path, config)
        if not text:
            raise ValueError("Die Datei konnte nicht gelesen werden oder ist leer.")
        check_has_text(text)
        source = resolve_source(text, config.lang_source, config.lang_target, config.detect_language)
        if source != config.lang_source:
            config = dataclasses.replace(config, lang_source=source)
            self._emit("language", source)
        chunks = split_into_chunks(text, config.max_chunk_chars)
        pipeline = self._make_pipeline(config)

        if not config.is_translategemma:
            self._emit("status", "KI analysiert Begriffe…")
        glossary = pipeline.build_glossary(chunks, review=None if config.is_translategemma else self._review_glossary)
        self._emit("status", f"Glossar: {len(glossary)} Begriffe")
        self._translate_pending(pipeline, config, chunks, glossary, len(chunks), None)

    def _read_with_ocr(self, path: str, config: Config) -> str:
        """Dokument lesen; gescannte Seiten (nach Rückfrage) mit Texterkennung. Bilder werden direkt erkannt."""
        ext = Path(path).suffix.lower()
        if ext in ocr.IMAGE_EXTENSIONS:
            return self._run_ocr(path, config)
        if ext == ".pdf" and config.ocr_mixed:
            empty = ocr.pdf_needs_ocr(path, mixed=True)
            if empty and self._ask(f"{empty} Seite(n) des PDFs enthalten keinen Text (gescannt?). Mit Texterkennung lesen?"):
                return self._run_ocr(path, config)
        self._emit("status", "Extrahiere Text (verlinkte Bilder werden geladen)…")
        text = read_document(path, self.images)
        if ext in ocr.OCR_EXTENSIONS:
            try:
                check_has_text(text)
            except ValueError:
                if self._ask("Das Dokument enthält keinen lesbaren Text, vermutlich gescannte Seiten. Texterkennung (OCR) starten?"):
                    return self._run_ocr(path, config)
                raise
        return text

    def _run_ocr(self, path: str, config: Config) -> str:
        """Erkennt das Dokument und beendet den Lauf mit dem Prüfschritt (`ReviewRequested`); liefert nie Text zurück."""
        options = ocr_options(config)
        if not options.languages:
            raise ValueError("Für die Texterkennung fehlt eine Sprachdatei: Knopf „Texterkennung (OCR)…“ → „Fehlende Sprachen laden“.")
        self.images = ImageCollector()  # Seitenbilder des Scans sollen nicht mitgespeichert werden, nur ausgeschnittene Abbildungen
        try:
            result = ocr.ocr_document(path, self.images, options, cancel=self.cancel,
                                      on_progress=lambda done, total, text: self._emit("ocr_progress", done, total, text))
        except ocr.OcrCancelled:
            raise Cancelled() from None
        except ocr.OcrError as exc:
            raise ValueError(str(exc)) from exc
        if result.language and result.language != config.lang_source:
            self._emit("language", result.language)
        raise ReviewRequested(result, self.images, path)  # erst prüfen, dann übersetzen

    def _ask(self, question: str) -> bool:
        """Ja/Nein-Frage aus dem Worker; blockiert, bis der Benutzer geantwortet hat."""
        reply: queue.Queue = queue.Queue()
        self._emit("ask", question, reply)
        return reply.get()

    def _translate_pending(self, pipeline: TranslationPipeline, config: Config, chunks: list[Chunk],
                           glossary: dict[str, str], total: int, context) -> None:
        self._emit("plan", chunks, glossary, total)
        on_delta = None
        if config.stream:
            def on_delta(chunk, delta):
                self._emit("delta", chunk.index, chunk.text, delta, total)
        for result in pipeline.translate(chunks, glossary, self.cancel, on_delta, initial_context=context):
            self._emit("result", result, total)

    def _review_glossary(self, glossary: dict[str, str]) -> dict[str, str]:
        """Blockiert den Worker, bis der Benutzer das Glossar im Dialog bestätigt hat."""
        reply: queue.Queue = queue.Queue()
        self._emit("glossary", glossary, reply)
        return reply.get()

    # --- GUI-Thread: Events abarbeiten -------------------------------------------------------

    def _poll(self) -> None:
        try:
            while True:
                kind, *payload = self.events.get_nowait()
                getattr(self, f"_on_{kind}")(*payload)
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self._poll)

    def _on_status(self, text: str) -> None:
        self.status.set(text)

    def _on_ocr_review(self, result, images: ImageCollector, path: str) -> None:
        """Prüfschritt nach der Texterkennung im Übersetzungslauf: Ergebnis im OCR-Fenster, „Übersetzen“ geht dort weiter."""
        OcrDialog(self.root, self.config, on_translate=self.translate_text, result=result, images=images, source=Path(path))

    def _on_ask(self, question: str, reply: queue.Queue) -> None:
        reply.put(messagebox.askyesno("Texterkennung", question))

    def _on_ocr_progress(self, done: int, total: int, text: str) -> None:
        self.status.set(f"Texterkennung: {text}")
        if total:
            self.progress.configure(value=done * 100 / total)

    def _on_language(self, code: str) -> None:
        """Die Originalsprache wurde aus dem Dokument erkannt: Auswahl und Einstellungen übernehmen sie."""
        self.config.lang_source = code
        if self.run_config is not None:
            self.run_config.lang_source = code
        self.source_combo.set(display_name(code))
        self.config.save()
        self.status.set(f"Originalsprache erkannt: {display_name(code)}")

    def _on_plan(self, chunks: list[Chunk], glossary: dict[str, str], total: int) -> None:
        """Ein Lauf beginnt: offene Abschnitte merken (für „Fortsetzen“) und die Zeitmessung für die Restzeit starten."""
        self.pending = list(chunks)
        self.glossary = glossary
        self.total = total
        self.run_started = time.monotonic()
        self.run_total_chars = sum(len(c.text) for c in chunks)
        self.run_done_chars = 0

    def _eta_suffix(self) -> str:
        text = eta_text(time.monotonic() - self.run_started, self.run_done_chars, self.run_total_chars)
        return f" – {text}" if text else ""

    def _on_retry(self, attempt: int, reason: str) -> None:
        """Verbindung abgerissen: der begonnene Stream ist verloren, der Abschnitt wird neu übersetzt."""
        if self.live is not None:
            self.output.delete(f"sec{self.live}", "end-1c")
            self.live_text = ""
        self.status.set(f"Verbindung unterbrochen, neuer Versuch {attempt}/{len(CONNECTION_RETRY_DELAYS)}: {reason[:90]}")

    @staticmethod
    def _at_end(widget: tk.Text) -> bool:
        """Steht der Benutzer am Ende des Textfelds? Nur dann darf die Anzeige mitscrollen, sonst springt sie ihm beim Lesen weg."""
        return widget.yview()[1] >= 0.999

    def _on_delta(self, index: int, source: str, delta: str, total: int) -> None:
        """Neues Textstück der laufenden Übersetzung ans Ende hängen (Abschnitt wird beim ersten Stück angelegt)."""
        follow = self._at_end(self.output)  # vor dem Einfügen prüfen: danach ist der untere Rand nie mehr ganz im Bild
        if self.live != index:
            follow_source = self._at_end(self.source_view)
            self.live = index
            self.live_text = ""
            self.sections.append(index)
            self._add_section(self.source_view, index, source)
            self._add_section(self.output, index, "")
            self._highlight_source(index, scroll=follow_source)
            self.status.set(f"Abschnitt {index}/{total} wird übersetzt…{self._eta_suffix()}")
        self.output.insert(tk.END, delta)
        self.live_text += delta
        if follow:
            self.output.see(tk.END)

    def _close_live(self, reason: str) -> None:
        """Ein unterbrochener Abschnitt bleibt stehen, wird aber in der Hinweisliste markiert."""
        if self.live is not None:
            self.warnings.insert(tk.END, f"Abschnitt {self.live}: {reason}")
            self.warning_sections.append(self.live)
            self.interrupted = self.live
            self.live = None

    def _drop_interrupted(self) -> None:
        """Vor dem Fortsetzen den angefangenen Abschnitt entfernen: er wird komplett neu übersetzt."""
        n, self.interrupted = self.interrupted, None
        if n is None or n not in self.sections:
            return
        for widget in (self.source_view, self.output):
            widget.configure(state=tk.NORMAL)
            widget.delete(f"sec{n} -2c", tk.END)  # samt Trennzeilen vor dem Abschnitt
            widget.mark_unset(f"sec{n}")
            if widget is self.source_view:
                widget.configure(state=tk.DISABLED)
        self.sections.remove(n)
        kept = [(self.warnings.get(i), sec) for i, sec in enumerate(self.warning_sections) if sec != n]
        self.warnings.delete(0, tk.END)
        self.warning_sections = [sec for _text, sec in kept]
        for text, _sec in kept:
            self.warnings.insert(tk.END, text)
        self._highlight_source(None)

    def _on_result(self, result: ChunkResult, total: int) -> None:
        follow = self._at_end(self.output)  # nur mitscrollen, wenn der Benutzer am Ende steht (liest er weiter oben, bleibt die Anzeige stehen)
        top = self.output.index("@0,0")
        edited = False
        if self.live == result.index:  # Streamtext durch das endgültige Ergebnis ersetzen
            start = f"sec{result.index}"
            shown = self.output.get(start, "end-1c")
            edited = shown != self.live_text  # der Benutzer hat im entstehenden Abschnitt getippt: seine Fassung gewinnt, nie überschreiben
            if not edited and shown != result.translation:
                self.output.delete(start, "end-1c")
                self.output.insert(start, result.translation)
            self.live = None
            self.live_text = ""
        else:
            self.sections.append(result.index)
            self._add_section(self.source_view, result.index, result.source)
            self._add_section(self.output, result.index, result.translation)
        notes = list(result.warnings)
        if edited:
            notes.insert(0, "von Hand geändert - die Endfassung des Modells wurde nicht übernommen")
        for warning in notes:
            self.warnings.insert(tk.END, f"Abschnitt {result.index}: {warning}")
            self.warning_sections.append(result.index)
        if follow:
            self.output.see(tk.END)
        else:
            self.output.yview(top)  # Zeile, die oben im Bild stand, wieder nach oben (falls das Ersetzen den Ausschnitt verschoben hat)
        self.pending = [c for c in self.pending if c.index != result.index]
        self.last_result = result
        self.run_done_chars += len(result.source)
        self.progress.configure(value=result.index * 100 / total)
        self.status.set(f"Abschnitt {result.index}/{total} übersetzt{self._eta_suffix()}")

    def _on_done(self, text: str) -> None:
        self._close_live("unvollständig (abgebrochen)")
        message = f"{text} {len(self.pending)} Abschnitte offen („Fortsetzen“)." if self.pending else text
        if self.images.failed:  # verlinkte oder eingebettete Bilder, die nicht zu holen waren
            message += f" {len(self.images.failed)} Bild(er) aus dem Original waren nicht ladbar und fehlen."
        self.status.set(message)
        self._set_running(False)
        self.output.edit_reset()  # Strg+Z soll Handarbeit zurücknehmen, nicht ganze Abschnitte

    def _on_error(self, text: str) -> None:
        self._close_live("unvollständig (Fehler)")
        self.status.set("Fehler" + (f" – {len(self.pending)} Abschnitte offen („Fortsetzen“)" if self.pending else ""))
        self._set_running(False)
        messagebox.showerror("Fehler", text)

    def _on_glossary(self, glossary: dict[str, str], reply: queue.Queue) -> None:
        win = tk.Toplevel(self.root)
        win.title("Glossar prüfen und korrigieren")
        win.geometry("420x520")
        ttk.Label(win, text="Format pro Zeile: Begriff: Übersetzung").pack(pady=5)
        editor = tk.Text(win, wrap=tk.WORD)
        editor.insert("1.0", format_glossary(glossary))
        editor.pack(expand=True, fill="both", padx=10, pady=5)

        def confirm() -> None:
            reply.put(parse_glossary(editor.get("1.0", tk.END)))
            win.destroy()

        ttk.Button(win, text="Bestätigen und Übersetzung starten", command=confirm).pack(pady=10)
        win.protocol("WM_DELETE_WINDOW", confirm)
        win.grab_set()

    def _on_models(self, models: list[str] | None, error: str) -> None:
        if models is None:
            self.status.set(error)
            return
        self.config.models = models
        self.status.set(f"{len(models)} Modelle geladen")
        if self.model_combo is not None and self.model_combo.winfo_exists():
            self.model_combo.configure(values=models)
            if models and not self.model_combo.get():
                self.model_combo.set(models[0])

    # --- Einstellungen -----------------------------------------------------------------------

    def open_settings(self) -> None:
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        win = self.settings_win = tk.Toplevel(self.root)
        win.title("Einstellungen")
        win.columnconfigure(0, weight=1)
        cfg = self.config

        def row(parent: tk.Misc, label: str, r: int, widget: tk.Widget) -> None:
            ttk.Label(parent, text=label).grid(row=r, column=0, sticky="nw", padx=10, pady=5)
            widget.grid(row=r, column=1, sticky="we", padx=10, pady=5)

        backend = tk.StringVar(value=cfg.backend)
        source = ttk.Frame(win)
        source.grid(row=0, column=0, sticky="we", padx=10, pady=(10, 0))
        ttk.Radiobutton(source, text="Lokal: Modell auf diesem Rechner (ohne LM Studio)", value=BACKEND_LOCAL, variable=backend,
                        command=lambda: show_backend()).pack(anchor="w")
        ttk.Radiobutton(source, text="Server: LM Studio oder ein anderer OpenAI-kompatibler Server", value=BACKEND_SERVER, variable=backend,
                        command=lambda: show_backend()).pack(anchor="w")

        # --- Server ---
        server = ttk.Frame(win)
        server.columnconfigure(1, weight=1)
        url = ttk.Entry(server, width=44); url.insert(0, cfg.server_url)
        key = ttk.Entry(server, show="*"); key.insert(0, cfg.api_key)
        ca = ttk.Entry(server); ca.insert(0, cfg.ca_cert)
        model = self.model_combo = ttk.Combobox(server, values=cfg.models)
        model.set(cfg.model)
        row(server, "Adresse (URL):", 0, url)
        ttk.Label(server, text="z. B. http://192.168.0.10:1234 – Port und /v1 sind egal", foreground="gray").grid(row=1, column=1, sticky="w", padx=10)
        row(server, "API-Schlüssel:", 2, key)
        row(server, "CA-Zertifikat (https):", 3, ca)
        ttk.Button(server, text="Datei …", command=lambda: pick_ca()).grid(row=3, column=2, padx=(0, 10))
        ttk.Label(server, text="nur für einen eigenen https-Server: llm-ca.crt (llm-server, ./llm.sh cert)", foreground="gray").grid(
            row=4, column=1, sticky="w", padx=10)
        row(server, "Modell:", 5, model)
        ttk.Button(server, text="Modelle vom Server laden", command=lambda: load_models()).grid(row=6, column=1, sticky="w", padx=10, pady=5)

        # --- Lokal ---
        local = ttk.Frame(win)
        local.columnconfigure(1, weight=1)
        local_model = ttk.Combobox(local, values=local_models(), state="readonly")
        local_model.set(cfg.local_model if cfg.local_model in local_models() else "")
        row(local, "Modell:", 0, local_model)
        ttk.Button(local, text="Modelle herunterladen…", command=lambda: ModelDialog(win, refresh_local)).grid(row=1, column=1, sticky="w", padx=10, pady=5)
        engine_text = tk.StringVar()
        ttk.Label(local, textvariable=engine_text, foreground="gray", wraplength=420).grid(row=2, column=0, columnspan=2, sticky="w", padx=10)

        def refresh_local() -> None:
            names = local_models()
            local_model.configure(values=names)
            if local_model.get() not in names:
                local_model.set(names[0] if names else "")
            engine_text.set("" if engine_exe() else "Zum Übersetzen fehlt noch das Programm llama-server – „Modelle herunterladen…“ lädt es mit.")

        def show_backend() -> None:
            (local if backend.get() == BACKEND_LOCAL else server).grid(row=1, column=0, sticky="we")
            (server if backend.get() == BACKEND_LOCAL else local).grid_remove()

        # --- Gemeinsames ---
        common = ttk.Frame(win)
        common.grid(row=2, column=0, sticky="we")
        common.columnconfigure(1, weight=1)
        chunk = ttk.Entry(common); chunk.insert(0, str(cfg.max_chunk_chars))
        stream = tk.BooleanVar(value=cfg.stream)
        stream_box = ttk.Checkbutton(common, text="Übersetzung beim Entstehen anzeigen", variable=stream)
        use_context = tk.BooleanVar(value=cfg.use_context)
        context = ttk.Checkbutton(common, text="Vorgängerabschnitt als Kontext mitsenden", variable=use_context)
        detect_language = tk.BooleanVar(value=cfg.detect_language)
        detect = ttk.Checkbutton(common, text="Originalsprache aus dem Dokument erkennen (überstimmt die Auswahl)", variable=detect_language)
        check_pronouns = tk.BooleanVar(value=cfg.check_pronouns)
        pronouns = ttk.Checkbutton(common, text="Englisch → Deutsch: „she“ nie als „er“ (Hinweis, sonst Ersetzung)", variable=check_pronouns)
        address = tk.StringVar(value=cfg.address)
        address_box = ttk.Frame(common)
        for value, text in ((ADDRESS_AUTO, "automatisch"), (ADDRESS_DU, "du"), (ADDRESS_SIE, "Sie")):
            ttk.Radiobutton(address_box, text=text, value=value, variable=address).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Label(address_box, text="(„you“ im Deutschen)").pack(side=tk.LEFT)
        ocr_mixed = tk.BooleanVar(value=cfg.ocr_mixed)
        mixed = ttk.Checkbutton(common, text="Gemischte PDFs Seite für Seite prüfen (sonst gilt: ganzes Dokument Text oder Bild)", variable=ocr_mixed)
        prompt = tk.Text(common, height=5, width=48, wrap=tk.WORD); prompt.insert("1.0", cfg.translation_prompt)
        row(common, "Teilstücklänge (Zeichen):", 0, chunk)
        row(common, "Kontext:", 1, context)
        row(common, "Anzeige:", 2, stream_box)
        row(common, "Pronomen:", 3, pronouns)
        row(common, "Anrede:", 4, address_box)
        row(common, "Sprache:", 5, detect)
        row(common, "Texterkennung:", 6, mixed)
        row(common, "Prompt (nicht TranslateGemma):", 7, prompt)

        def pick_ca() -> None:
            path = filedialog.askopenfilename(parent=win, title="CA-Zertifikat des Servers",
                                              filetypes=[("Zertifikat", "*.crt *.pem *.cer"), ("Alle Dateien", "*.*")])
            if path:
                ca.delete(0, tk.END)
                ca.insert(0, path)

        def load_models() -> None:
            client = LLMClient(normalize_server_url(url.get()), key.get(), ca.get().strip())

            def work() -> None:
                try:
                    self._emit("models", client.list_models(), "")
                except Exception as exc:
                    self._emit("models", None, f"Modelle laden fehlgeschlagen: {exc}")

            self.status.set("Lade Modellliste…")
            threading.Thread(target=work, daemon=True).start()

        def save() -> None:
            try:
                chars = int(chunk.get())
            except ValueError:
                messagebox.showerror("Ungültiger Wert", "Teilstücklänge muss eine ganze Zahl sein.", parent=win)
                return
            if backend.get() == BACKEND_LOCAL and not local_model.get():
                messagebox.showwarning("Kein Modell", "Bitte ein lokales Modell herunterladen und wählen.", parent=win)
                return
            cfg.backend, cfg.local_model = backend.get(), local_model.get()
            cfg.server_url, cfg.api_key = url.get(), key.get()
            cfg.ca_cert = ca.get().strip()
            cfg.model, cfg.max_chunk_chars = model.get().strip(), chars
            cfg.stream, cfg.use_context, cfg.check_pronouns = stream.get(), use_context.get(), check_pronouns.get()
            cfg.detect_language = detect_language.get()
            cfg.address = address.get()
            cfg.ocr_mixed = ocr_mixed.get()
            cfg.translation_prompt = prompt.get("1.0", tk.END).strip()
            cfg.save()
            win.destroy()

        buttons = ttk.Frame(win)
        buttons.grid(row=3, column=0, pady=15)
        ttk.Button(buttons, text="Speichern", command=save).pack(side=tk.LEFT, padx=5)
        ttk.Button(buttons, text="Schließen", command=win.destroy).pack(side=tk.LEFT, padx=5)
        refresh_local()
        show_backend()


def run() -> None:
    root = tk.Tk()
    TranslatorApp(root)
    root.mainloop()

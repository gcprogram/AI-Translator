"""Dialog „Stapel übersetzen“: eine Datei oder einen ganzen Ordner übersetzen und speichern, ohne Eingriff je Datei.
Logik in `batch.py`; Aufbau und Thread-Regeln wie `ocr_dialog.FolderConvertDialog`."""
from __future__ import annotations

import gc
import logging
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Callable

from .batch import BatchResult, batch_translate, default_batch_target
from .config import Config
from .convert import TARGET_EXTENSIONS
from .documents import SUPPORTED_EXTENSIONS
from .languages import display_name
from .pipeline import TranslationPipeline

log = logging.getLogger(__name__)
POLL_MS = 100

# (Einstellungen, Abbrechen, Status) → Einstellungen für den Lauf (lokales Modell: startet llama-server)
Prepare = Callable[[Config, threading.Event, Callable[[str], None]], Config]
# (Einstellungen, Wiederholungsmeldung) → Pipeline
PipelineFactory = Callable[[Config, Callable[[int, str], None]], TranslationPipeline]


class BatchDialog:
    """`get_config()` liefert die aktuellen Einstellungen (Sprachen, Modell) beim Start. Der Arbeits-Thread hält weder den Dialog
    noch Tk-Variablen: gibt er sie als Letzter frei, stürzt Tcl ab („Tcl_AsyncDelete“)."""

    def __init__(self, parent: tk.Misc, get_config: Callable[[], Config], prepare: Prepare, make_pipeline: PipelineFactory,
                 can_start: Callable[[], str] = lambda: ""):
        self.get_config, self.prepare, self.make_pipeline, self.can_start = get_config, prepare, make_pipeline, can_start
        self.events: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.thread: threading.Thread | None = None
        self.result: BatchResult | None = None
        self._auto_target = ""
        self._file = ""
        win = self.win = tk.Toplevel(parent)
        win.title("Stapel übersetzen")
        win.columnconfigure(1, weight=1)
        win.rowconfigure(8, weight=1)
        ttk.Label(win, text="Übersetzt eine Datei oder alle Dokumente eines Ordners (MD, TXT, PDF, DOCX, EPUB, HTML) nacheinander "
                            "und speichert jede Übersetzung als „Name (Sprache)“. Dokumente ohne Text (gescannt) oder schon in der "
                            "Zielsprache werden übersprungen. Glossar: nur die Glossardatei.",
                  wraplength=560).grid(row=0, column=0, columnspan=4, padx=10, pady=(10, 4), sticky="w")
        self.source = tk.StringVar()
        self.target = tk.StringVar()
        self.format = tk.StringVar(value="DOCX")
        self.recursive = tk.BooleanVar(value=True)
        self.overwrite = tk.BooleanVar(value=False)
        ttk.Label(win, text="Quelle:").grid(row=1, column=0, padx=(10, 4), pady=2, sticky="w")
        ttk.Entry(win, textvariable=self.source, width=50).grid(row=1, column=1, pady=2, sticky="we")
        ttk.Button(win, text="Datei…", command=self.pick_file).grid(row=1, column=2, padx=(6, 2), pady=2)
        ttk.Button(win, text="Ordner…", command=self.pick_folder).grid(row=1, column=3, padx=(2, 10), pady=2)
        ttk.Label(win, text="Ziel:").grid(row=2, column=0, padx=(10, 4), pady=2, sticky="w")
        ttk.Entry(win, textvariable=self.target, width=50).grid(row=2, column=1, pady=2, sticky="we")
        ttk.Button(win, text="Wählen…", command=self.pick_target).grid(row=2, column=2, columnspan=2, padx=10, pady=2, sticky="w")
        options = ttk.Frame(win)
        options.grid(row=3, column=0, columnspan=4, padx=10, pady=4, sticky="w")
        ttk.Label(options, text="Format:").pack(side=tk.LEFT)
        ttk.Combobox(options, textvariable=self.format, state="readonly", width=6,
                     values=[ext.lstrip(".").upper() for ext in TARGET_EXTENSIONS]).pack(side=tk.LEFT, padx=(4, 12))
        ttk.Checkbutton(options, text="Unterordner einbeziehen", variable=self.recursive).pack(side=tk.LEFT, padx=6)
        ttk.Checkbutton(options, text="Vorhandene Dateien überschreiben", variable=self.overwrite).pack(side=tk.LEFT, padx=6)
        self.languages = tk.StringVar()
        ttk.Label(win, textvariable=self.languages, foreground="gray").grid(row=4, column=0, columnspan=4, padx=10, sticky="w")
        self.progress = ttk.Progressbar(win, mode="determinate")
        self.progress.grid(row=5, column=0, columnspan=4, padx=10, pady=4, sticky="we")
        self.status = tk.StringVar(value="Datei oder Ordner wählen.")
        ttk.Label(win, textvariable=self.status, wraplength=560).grid(row=6, column=0, columnspan=4, padx=10, sticky="w")
        buttons = ttk.Frame(win)
        buttons.grid(row=7, column=0, columnspan=4, pady=6)
        self.start_btn = ttk.Button(buttons, text="Übersetzen", command=self.start)
        self.start_btn.pack(side=tk.LEFT, padx=4)
        self.cancel_btn = ttk.Button(buttons, text="Abbrechen", command=self.cancel.set, state=tk.DISABLED)
        self.cancel_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(buttons, text="Schließen", command=self.close).pack(side=tk.LEFT, padx=4)
        self.report = scrolledtext.ScrolledText(win, height=12, width=80, wrap=tk.WORD, state=tk.DISABLED)
        self.report.grid(row=8, column=0, columnspan=4, padx=10, pady=(0, 10), sticky="nsew")
        win.protocol("WM_DELETE_WINDOW", self.close)
        self._show_languages()

    def _show_languages(self) -> None:
        cfg = self.get_config()
        detect = " (Original wird je Datei erkannt)" if cfg.detect_language else ""
        self.languages.set(f"Sprachen: {display_name(cfg.lang_source)} → {display_name(cfg.lang_target)}{detect}")

    def pick_file(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in SUPPORTED_EXTENSIONS)
        path = filedialog.askopenfilename(parent=self.win, filetypes=[("Dokumente", patterns)])
        if path:
            self.source.set(path)
            self._suggest_target(force=True)

    def pick_folder(self) -> None:
        folder = filedialog.askdirectory(parent=self.win, title="Ordner mit Dokumenten wählen")
        if folder:
            self.source.set(folder)
            self._suggest_target(force=True)

    def pick_target(self) -> None:
        folder = filedialog.askdirectory(parent=self.win, title="Zielordner wählen")
        if folder:
            self.target.set(folder)

    def _suggest_target(self, force: bool = False) -> None:
        """Ziel vorschlagen, solange der Benutzer keinen eigenen Ordner eingetragen hat."""
        if not self.source.get().strip() or not (force or self.target.get() in ("", self._auto_target)):
            return
        self._auto_target = str(default_batch_target(Path(self.source.get().strip()), self.get_config().lang_target))
        self.target.set(self._auto_target)

    def start(self) -> None:
        if self.busy:
            return
        reason = self.can_start()
        if reason:
            messagebox.showwarning("Stapel übersetzen", reason, parent=self.win)
            return
        source = Path(self.source.get().strip())
        if not self.source.get().strip() or not source.exists():
            messagebox.showwarning("Quelle", "Bitte eine vorhandene Datei oder einen Ordner wählen.", parent=self.win)
            return
        self._show_languages()
        self._suggest_target()  # die Zielsprache kann sich geändert haben
        if not self.target.get().strip():
            self._suggest_target(force=True)
        config = self.get_config()
        self.busy = True
        self.cancel.clear()
        self.result = None
        self.start_btn.configure(state=tk.DISABLED)
        self.cancel_btn.configure(state=tk.NORMAL)
        self._set_report("")
        self.progress.configure(value=0)
        self.status.set("Bereite vor…")
        args = (source, Path(self.target.get().strip()), "." + self.format.get().lower(), self.recursive.get(), self.overwrite.get())
        # Vor dem Thread aufräumen: sonst sammelt die Speicherbereinigung alte Fenster/Variablen im falschen Thread ein
        gc.collect()
        events, cancel, prepare, make_pipeline = self.events, self.cancel, self.prepare, self.make_pipeline

        def work() -> None:
            try:
                status = lambda text: events.put(("status", text))
                run = prepare(config, cancel, status)
                retry = lambda attempt, reason: events.put(("status", f"Verbindung gestört (Wiederholung {attempt}): {reason}"))
                source_path, target, extension, recursive, overwrite = args
                result = batch_translate(source_path, target, extension, run, lambda cfg: make_pipeline(cfg, retry),
                                         recursive=recursive, overwrite=overwrite, cancel=cancel,
                                         on_progress=lambda i, n, f: events.put(("progress", (i, n, f))),
                                         on_chunk=lambda done, total: events.put(("chunk", (done, total))))
                events.put(("done", result))
            except Exception as exc:
                log.exception("Stapelübersetzung fehlgeschlagen")
                events.put(("error", str(exc) or type(exc).__name__))

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()
        self.win.after(POLL_MS, self._poll)

    def running(self) -> bool:
        """Läuft noch ein Stapel (auch nach dem Schließen des Fensters, bis der Thread den Abbruch bemerkt)?"""
        return self.thread is not None and self.thread.is_alive()

    def _poll(self) -> None:
        if not self.win.winfo_exists():
            return
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "status":
                    self.status.set(value)
                elif kind == "progress":
                    index, total, file = value
                    self._file = f"Datei {index + 1}/{total}: {file.name}" if index < total else ""
                    self.progress.configure(maximum=max(total, 1), value=index)
                    self.status.set(self._file if index < total else f"{total} Datei(en) bearbeitet.")
                elif kind == "chunk":
                    done, total = value
                    self.status.set(f"{self._file} – Abschnitt {done}/{total}")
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

    def _finish(self, result: BatchResult | None, error: str = "") -> None:
        self.busy = False
        self.result = result
        self.start_btn.configure(state=tk.NORMAL)
        self.cancel_btn.configure(state=tk.DISABLED)
        if result is None:
            self.status.set(f"Fehler: {error}")
            self._set_report(f"Fehler: {error}")
            return
        source = Path(self.source.get().strip())
        report = result.report(source if source.is_dir() else source.parent)
        self.status.set(report.splitlines()[0] + (f" Ziel: {self.target.get()}" if result.translated else ""))
        self._set_report(report)

    def _set_report(self, text: str) -> None:
        self.report.configure(state=tk.NORMAL)
        self.report.delete("1.0", tk.END)
        self.report.insert("1.0", text)
        self.report.configure(state=tk.DISABLED)

    def close(self) -> None:
        self.cancel.set()  # ein laufender Thread bricht ab (auch mitten in der Datei, die dann nicht gespeichert wird)
        self.win.destroy()

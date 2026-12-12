"""Übersetzungs-Pipeline ohne GUI-Abhängigkeit: Glossar erstellen, Abschnitte übersetzen, Qualität prüfen."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterator

from .chunking import Chunk, restore_headings, split_into_chunks, split_paragraphs
from .config import Config
from .images import extract_images, reinsert_images, remove_image_tokens
from .glossary import GLOSSARY_PATH, load_glossary, merge_glossary, missing_terms, parse_glossary, \
    relevant_terms, save_glossary
from .llm_client import LLMClient, LLMError, Completion
from .pronouns import fix_pronouns
from .prompts import GEMMA_STOP, Context, chat_messages, chat_system_prompt, gemma_messages, gemma_prompt, glossary_request

log = logging.getLogger(__name__)

MAX_OUTPUT_TOKENS = 4096
MAX_SPLIT_DEPTH = 2
MIN_SPLITTABLE_CHARS = 400
RETRY_TEMPERATURE = 0.3
CONTEXT_CHARS = 1200  # Umfang des Vorgängertextes, der als Kontext mitgeschickt wird
# Wartezeiten (Sekunden) vor den Wiederholungen bei vorübergehenden Verbindungsfehlern (WLAN-Aussetzer, Server beschäftigt)
CONNECTION_RETRY_DELAYS = (3.0, 10.0, 30.0)
# „“ und ‚‘ gehören dazu: deutsche Anführungszeichen enden mit “ bzw. ‘
_TERMINAL_PUNCTUATION = tuple(".!?;:…»«\"“”‘’)。！？」』")
GROUP_MAX_PARAGRAPHS = 5
GROUP_MAX_CHARS = 900
MIN_RATIO_CHARS = 80
MIN_LENGTH_RATIO = 0.35
MAX_LENGTH_RATIO = 3.0
REFERENCE_CHARS = 40
REPAIRED_PREFIX = "Repariert: "  # Hinweis, der eine erfolgreiche automatische Reparatur meldet (kein offener Mangel)
_LEGACY_TERMINAL_NOTE = "Übersetzung endet ohne Satzzeichen"  # alter Fehlalarm bei deutschen Anführungszeichen

GlossaryReview = Callable[[dict[str, str]], dict[str, str]]


class Cancelled(Exception):
    pass


@dataclass
class ChunkResult:
    index: int
    source: str
    translation: str
    warnings: list[str] = field(default_factory=list)


def build_context(source: str, translation: str, budget: int = CONTEXT_CHARS) -> Context | None:
    """Die letzten Absätze von Original und Übersetzung als Paar. Nur wenn beide gleich viele Absätze
    haben, sonst ließe sich nicht sagen, welcher Satz zu welchem gehört - dann lieber kein Kontext."""
    src = split_paragraphs(remove_image_tokens(source))  # Bildplatzhalter gehören nicht in den Kontext
    out = split_paragraphs(remove_image_tokens(translation))
    if not src or len(src) != len(out):
        return None
    taken, size = 0, 0
    for paragraph in reversed(src):
        if taken and size + len(paragraph) > budget:
            break
        taken += 1
        size += len(paragraph)
    return "\n\n".join(src[-taken:]), "\n\n".join(out[-taken:])


def is_open_note(note: str) -> bool:
    """Offene Hinweise müssen noch geprüft werden (Reparaturmeldungen nicht)."""
    return not note.startswith(REPAIRED_PREFIX)


def _ends_terminal(text: str) -> bool:
    return text.rstrip().rstrip("*_").endswith(_TERMINAL_PUNCTUATION)


def passage_reference(source: str) -> str:
    """„Anfang …“ bis „… Ende“ eines Textes: Anhaltspunkt, um die Stelle im Original wiederzufinden."""
    paragraphs = split_paragraphs(remove_image_tokens(source))
    if not paragraphs:
        return ""

    def shorten(text: str, start: bool) -> str:
        text = " ".join(text.split())
        if len(text) <= REFERENCE_CHARS:
            return text
        return text[:REFERENCE_CHARS] + "…" if start else "…" + text[-REFERENCE_CHARS:]

    return f"„{shorten(paragraphs[0], True)}“ … „{shorten(paragraphs[-1], False)}“"


def structure_problem(source: str, translation: str) -> str | None:
    """Zuordnungsfehler: Original und Übersetzung haben nicht gleich viele Absätze (Absätze verschluckt, verschoben
    oder dazuerfunden). Dann stimmen die Stellen nicht mehr überein, auch wenn die Übersetzung flüssig klingt."""
    src = split_paragraphs(remove_image_tokens(source))
    out = split_paragraphs(remove_image_tokens(translation))
    if not src or len(src) == len(out):
        return None
    return f"Absatzzahl weicht ab (Original {len(src)}, Übersetzung {len(out)}) - Original {passage_reference(source)}"


def translation_problems(source: str, translation: str) -> list[str]:
    """Prüft eine fertige Übersetzung gegen ihr Original: leer, Absatzzahl, auffällige Absatzlängen, Satzende."""
    if not translation.strip():
        return ["Leere Antwort"]
    problems: list[str] = []
    structure = structure_problem(source, translation)
    if structure:
        problems.append(structure)
    else:
        src = split_paragraphs(remove_image_tokens(source))
        out = split_paragraphs(remove_image_tokens(translation))
        for i, (a, b) in enumerate(zip(src, out)):
            if len(a) >= MIN_RATIO_CHARS and not MIN_LENGTH_RATIO <= len(b) / len(a) <= MAX_LENGTH_RATIO:
                problems.append(f"Absatz {i + 1} hat eine auffällige Länge (Original {len(a)}, Übersetzung {len(b)} Zeichen)"
                                f" - Original „{a[:REFERENCE_CHARS]}…“")
                break
    if _ends_terminal(source) and not _ends_terminal(translation):
        problems.append("Übersetzung endet ohne Satzzeichen - evtl. unvollständig")
    return problems


def drop_legacy_notes(notes: list[str], source: str, translation: str) -> list[str]:
    """Alte Hinweise bereinigen: der frühere „endet ohne Satzzeichen“-Alarm war bei deutschen Anführungszeichen falsch."""
    if _ends_terminal(source) and not _ends_terminal(translation):
        return list(notes)
    return [n for n in notes if not n.startswith(_LEGACY_TERMINAL_NOTE)]


def _strip_context_echo(text: str, context_translation: str) -> str:
    """Manche Modelle übersetzen den Kontext erneut mit; dann steht er vorn in der Ausgabe.
    Bleibt nach dem Abschneiden nichts übrig, war es keine Wiederholung und die Ausgabe bleibt."""
    echo = context_translation.strip()
    if echo and text.startswith(echo):
        return text[len(echo):].lstrip() or text
    return text


class TranslationPipeline:
    """`on_retry(versuch, grund)` meldet eine Wiederholung nach einem vorübergehenden Verbindungsfehler. Ein begonnener Stream
    wird dabei verworfen: der Aufrufer sollte den bisher angezeigten Text des Abschnitts zurücksetzen. `sleep` ersetzt das
    Warten (für Tests)."""

    def __init__(self, client: LLMClient, config: Config, glossary_path: Path | str | None = None,
                 on_retry: Callable[[int, str], None] | None = None, sleep: Callable[[float], None] | None = None):
        self.client = client
        self.config = config
        self.glossary_path = Path(glossary_path or config.glossary_path or GLOSSARY_PATH)
        self.on_retry = on_retry
        self._sleep = sleep
        self._cancel: threading.Event | None = None

    # --- Glossar -----------------------------------------------------------------------------

    def build_glossary(self, chunks: list[Chunk], review: GlossaryReview | None = None) -> dict[str, str]:
        """Gespeichertes Glossar; bei Chat-Modellen zusätzlich KI-Vorschlag aus dem ersten Abschnitt,
        den `review` korrigieren darf. TranslateGemma ist kein Chat-Modell und schlägt nichts vor -
        dort pflegt der Benutzer das Glossar selbst."""
        if self.config.is_translategemma:
            return load_glossary(self.glossary_path)
        if not chunks:
            return {}
        try:
            reply = self.client.chat(
                self.config.model,
                [{"role": "user", "content": glossary_request(chunks[0].text, self.config.lang_target)}],
                max_tokens=1024,
            )
            proposal = parse_glossary(reply.text)
        except LLMError as exc:
            log.warning("Glossar-Vorschlag fehlgeschlagen: %s", exc)
            proposal = {}
        merged = merge_glossary(load_glossary(self.glossary_path), proposal)
        if review is not None:
            merged = review(merged)
        save_glossary(merged, self.glossary_path)
        return merged

    # --- Übersetzung -------------------------------------------------------------------------

    def translate(self, chunks: list[Chunk], glossary: dict[str, str] | None = None,
                  cancel: threading.Event | None = None,
                  on_delta: Callable[[Chunk, str], None] | None = None,
                  initial_context: Context | None = None) -> Iterator[ChunkResult]:
        """Mit on_delta wird gestreamt: jedes neue Textstück des ersten Übersetzungsversuchs geht sofort an
        on_delta(chunk, text). Das endgültige Ergebnis kann davon abweichen (Wiederholung, Teilung,
        Überschriften-Korrektur) und ersetzt den Streamtext. Abbrechen wirkt dann auch mitten im Abschnitt.
        `initial_context` ist der Kontext für den ersten Abschnitt, wenn eine Übersetzung fortgesetzt wird."""
        self._cancel = cancel
        previous: ChunkResult | None = None
        for chunk in chunks:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            context = None
            if self.config.use_context:
                context = build_context(previous.source, previous.translation) if previous is not None else initial_context
            stream = None
            if on_delta is not None:
                def stream(delta: str, chunk: Chunk = chunk) -> None:
                    if cancel is not None and cancel.is_set():
                        raise Cancelled()
                    on_delta(chunk, delta)
            previous = self.translate_chunk(chunk, glossary or {}, context, stream)
            yield previous

    def translate_chunk(self, chunk: Chunk, glossary: dict[str, str], context: Context | None = None,
                        on_delta: Callable[[str], None] | None = None) -> ChunkResult:
        # Bildplatzhalter sieht das Modell nie: heraus vor dem Übersetzen, danach an dieselbe Stelle zurück
        split = extract_images(chunk.text)
        if not split.text.strip():  # nur Bilder: kein Modellaufruf nötig
            return ChunkResult(chunk.index, chunk.text, reinsert_images("", split))
        text, warnings = self._translate_text(split.text, glossary, context, depth=0, on_delta=on_delta)
        text, warnings = self._fix_pronouns(split.text, text, warnings)
        text = reinsert_images(restore_headings(split.text, text), split)
        if warnings:
            log.warning("Abschnitt %d: %s", chunk.index, "; ".join(warnings))
        return ChunkResult(chunk.index, chunk.text, text, warnings)

    def repair_chunk(self, chunk: Chunk, glossary: dict[str, str], context: Context | None = None) -> ChunkResult:
        """Übersetzt einen Abschnitt neu und sichert die Zuordnung: in kleinen Absatzgruppen, jede Gruppe mit dem
        Ergebnis der vorigen als Kontext. Stimmt eine Gruppe nicht, wird sie Absatz für Absatz übersetzt."""
        split = extract_images(chunk.text)
        if not split.text.strip():
            return ChunkResult(chunk.index, chunk.text, reinsert_images("", split))
        text = self._translate_in_groups(split.text, glossary, context)
        warnings = self._check(split.text, Completion(text, "stop"), relevant_terms(glossary, split.text))
        if not any(w.startswith("Absatzzahl") for w in warnings):
            warnings.insert(0, REPAIRED_PREFIX + "Abschnitt in kleinen Gruppen neu übersetzt")
        text, warnings = self._fix_pronouns(split.text, text, warnings)
        return ChunkResult(chunk.index, chunk.text, reinsert_images(restore_headings(split.text, text), split), warnings)

    def _fix_pronouns(self, source: str, text: str, warnings: list[str]) -> tuple[str, list[str]]:
        """Englisch → Deutsch: „she“ nie als „er“ (siehe pronouns.py). Die Ersetzung steht als erledigter Hinweis in der Liste."""
        if not self.config.check_pronouns:
            return text, warnings
        fixed, count = fix_pronouns(source, text, self.config.lang_source, self.config.lang_target)
        if not count:
            return text, warnings
        return fixed, warnings + [REPAIRED_PREFIX + f"{count} Pronomen angepasst (er → sie)"]

    @staticmethod
    def _paragraph_groups(paragraphs: list[str]) -> list[list[str]]:
        groups: list[list[str]] = []
        size = 0
        for paragraph in paragraphs:
            if not groups or len(groups[-1]) >= GROUP_MAX_PARAGRAPHS or size + len(paragraph) > GROUP_MAX_CHARS:
                groups.append([paragraph])
                size = len(paragraph)
            else:
                groups[-1].append(paragraph)
                size += len(paragraph)
        return groups

    def _translate_in_groups(self, text: str, glossary: dict[str, str], context: Context | None) -> str:
        rolling = context
        outputs: list[str] = []
        for group in self._paragraph_groups(split_paragraphs(text)):
            source = "\n\n".join(group)
            out = self._generate(source, relevant_terms(glossary, source), rolling, temperature=0.0).text
            if len(group) > 1 and structure_problem(source, out):
                # Die Gruppe passt nicht: Absatz für Absatz, dann ist die Zuordnung gesichert
                single: list[str] = []
                inner = rolling
                for paragraph in group:
                    one = self._generate(paragraph, relevant_terms(glossary, paragraph), inner, temperature=0.0).text
                    single.append(one)
                    inner = build_context(paragraph, one) if self.config.use_context else None
                out = "\n\n".join(single)
            outputs.append(out)
            rolling = build_context(source, out) if self.config.use_context else None
        return "\n\n".join(outputs)

    def _translate_text(self, text: str, glossary: dict[str, str], context: Context | None,
                        depth: int, on_delta: Callable[[str], None] | None = None) -> tuple[str, list[str]]:
        terms = relevant_terms(glossary, text)
        completion = self._generate(text, terms, context, temperature=0.0, on_delta=on_delta)

        # Abgeschnitten: eine Wiederholung mit identischen Parametern lieferte dasselbe Ergebnis,
        # deshalb den Text halbieren und die Hälften einzeln übersetzen.
        if completion.finish_reason == "length" and depth < MAX_SPLIT_DEPTH and len(text) > MIN_SPLITTABLE_CHARS:
            parts = split_into_chunks(text, len(text) // 2 + 100)
            if len(parts) > 1:
                outputs, warnings = [], ["Abschnitt wegen Token-Limit geteilt und neu übersetzt"]
                part_context = context
                for part in parts:
                    out, part_warnings = self._translate_text(part.text, glossary, part_context, depth + 1)
                    outputs.append(out)
                    part_context = build_context(part.text, out) if self.config.use_context else None
                    warnings.extend(w for w in part_warnings if w not in warnings)
                return "\n\n".join(outputs), warnings

        # Absätze verschluckt/verschoben: eine Wiederholung hilft selten, gezielt in kleinen Gruppen neu übersetzen
        structure = structure_problem(text, completion.text)
        if structure and completion.finish_reason != "length":
            repaired = self._translate_in_groups(text, glossary, context)
            rest = self._check(text, Completion(repaired, "stop"), terms)
            if any(w.startswith("Absatzzahl") for w in rest):
                return repaired, rest
            return repaired, [REPAIRED_PREFIX + structure] + rest
        warnings = self._check(text, completion, terms)
        if warnings and completion.finish_reason != "length":
            retry = self._generate(text, terms, context, temperature=RETRY_TEMPERATURE)
            retry_warnings = self._check(text, retry, terms)
            if len(retry_warnings) < len(warnings):
                return retry.text, retry_warnings
        return completion.text, warnings

    def _generate(self, text: str, terms: dict[str, str], context: Context | None,
                  temperature: float, on_delta: Callable[[str], None] | None = None) -> Completion:
        cfg = self.config
        extra = {"on_delta": on_delta} if on_delta is not None else {}

        def call() -> Completion:
            if cfg.translategemma_chat:
                return self.client.chat(
                    cfg.model, gemma_messages(text, cfg.lang_source, cfg.lang_target, terms, context, cfg.check_pronouns, cfg.address),
                    max_tokens=MAX_OUTPUT_TOKENS, temperature=temperature, **extra,
                )
            if cfg.is_translategemma:
                return self.client.complete(
                    cfg.model, gemma_prompt(text, cfg.lang_source, cfg.lang_target, terms, context, cfg.check_pronouns, cfg.address),
                    max_tokens=MAX_OUTPUT_TOKENS, temperature=temperature, stop=GEMMA_STOP, **extra,
                )
            system = chat_system_prompt(cfg.translation_prompt, cfg.lang_source, cfg.lang_target, terms, cfg.address)
            return self.client.chat(
                cfg.model, chat_messages(system, text, context),
                max_tokens=MAX_OUTPUT_TOKENS, temperature=temperature, **extra,
            )

        completion = self._retrying_on_connection_errors(call)
        if context:
            completion = replace(completion, text=_strip_context_echo(completion.text, context[1]))
        return completion

    def _retrying_on_connection_errors(self, call: Callable[[], Completion]) -> Completion:
        """Wiederholt nur vorübergehende Verbindungsfehler; alles andere (und der letzte Fehlschlag) geht nach oben."""
        attempt = 0
        while True:
            try:
                return call()
            except LLMError as exc:
                if not exc.transient or attempt >= len(CONNECTION_RETRY_DELAYS):
                    raise
                if self.on_retry is not None:
                    self.on_retry(attempt + 1, str(exc))
                self._wait(CONNECTION_RETRY_DELAYS[attempt])
                attempt += 1

    def _wait(self, seconds: float) -> None:
        if self._sleep is not None:
            self._sleep(seconds)
        elif self._cancel is not None:
            if self._cancel.wait(seconds):  # Abbrechen unterbricht das Warten sofort
                raise Cancelled()
        else:
            time.sleep(seconds)

    @staticmethod
    def _check(source: str, completion: Completion, terms: dict[str, str]) -> list[str]:
        warnings = []
        if completion.finish_reason == "length":
            warnings.append("Ausgabe abgeschnitten (Token-Limit)")
        warnings.extend(translation_problems(source, completion.text))
        if completion.text:
            warnings.extend(f"Glossar nicht eingehalten: {term} → {terms[term]}"
                            for term in missing_terms(terms, completion.text))
        return warnings

"""HTTP-Client für LM Studio bzw. jeden OpenAI-kompatiblen Server. Fehler werden als LLMError geworfen,
nie als Text zurückgegeben (sonst landet eine Fehlermeldung als 'Übersetzung' im Dokument)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlparse

import requests
import requests.certs


def thinking_switch(model: str) -> bool:
    """Qwen3.5 und neuer (z. B. über den llm-server): das Nachdenken ist eingeschaltet, kostet bei der Übersetzung nur Zeit und Token
    und lässt sich nur über `chat_template_kwargs` abschalten ("/no_think" wird ignoriert)."""
    m = model.lower()
    # Qwen3 (ohne .5) denkt ebenfalls von sich aus (Qwen3-14B: leere Antwort); "Instruct"/"Coder" nie, bei "Thinking" ist es fest eingebaut
    old_qwen3 = re.search(r"qwen-?3(?![.\d])", m) and not any(w in m for w in ("instruct", "thinking", "coder"))
    return bool(re.search(r"qwen-?(3\.\d|[4-9]|14b)", m) or old_qwen3)


def tls_message(exc: BaseException, url: str) -> str | None:
    """Verständliche Meldung, wenn die Ursache ein Zertifikatsproblem ist (sonst None)."""
    text = str(exc)
    if "CERTIFICATE_VERIFY_FAILED" not in text and not isinstance(exc, requests.exceptions.SSLError):
        return None
    host = urlparse(url).hostname or url
    if "IP address mismatch" in text or "Hostname mismatch" in text or "doesn't match" in text:
        return (f"Das Zertifikat des Servers gilt nicht für {host}. Hat sich die IP des Servers geändert? "
                "Auf dem Server './llm.sh cert' ausführen; die CA-Datei hier bleibt gültig.")
    if "has expired" in text or "not yet valid" in text:
        return "Das Zertifikat des Servers ist abgelaufen (oder die Uhr stimmt nicht). Auf dem Server './llm.sh cert' ausführen."
    if "WRONG_VERSION_NUMBER" in text or "record layer failure" in text:
        return f"{host} spricht kein TLS (alter Stand?). Adresse mit http:// versuchen oder den Server aktualisieren."
    return (f"Dem Zertifikat von {host} wird nicht vertraut. In den Einstellungen die CA-Datei des Servers "
            "(llm-ca.crt, './llm.sh cert') eintragen.")


class LLMError(Exception):
    """`transient` = voraussichtlich vorübergehend (Verbindung abgerissen, Zeitüberschreitung, Serverfehler 5xx): ein
    erneuter Versuch lohnt sich. Falsche Zugangsdaten oder eine ungültige Anfrage (4xx) bleiben dauerhaft."""

    def __init__(self, message: str, transient: bool = False):
        super().__init__(message)
        self.transient = transient


@dataclass(frozen=True)
class Completion:
    text: str
    finish_reason: str  # "stop" = fertig, "length" = Token-Limit erreicht (Ausgabe abgeschnitten)
    prompt_tokens: int = 0
    completion_tokens: int = 0


def ca_bundle(path: str) -> str:
    """Zertifikate des Systems (certifi, wie requests sie nutzt) plus die eigene CA in einer Datei.

    requests vertraut mit verify=<Datei> nur dieser Datei. Mit der reinen CA wären öffentliche Anbieter nicht mehr erreichbar,
    deshalb wird sie an die normale Liste angehängt (zwischengespeichert im Temp-Ordner, Name = Prüfsumme des Inhalts).
    """
    with open(requests.certs.where(), "rb") as handle:
        base = handle.read()
    with open(path, "rb") as handle:
        own = handle.read()
    data = base.rstrip(b"\n") + b"\n" + own.strip() + b"\n"
    target = os.path.join(tempfile.gettempdir(), f"llm-ca-bundle-{hashlib.sha256(data).hexdigest()[:16]}.pem")
    if not os.path.isfile(target):
        part = f"{target}.{os.getpid()}"
        with open(part, "wb") as handle:
            handle.write(data)
        os.replace(part, target)
    return target


class LLMClient:
    def __init__(self, base_url: str, api_key: str = "", ca_cert: str = ""):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.ca_cert = (ca_cert or "").strip()
        self._session = requests.Session()

    def _verify(self) -> bool | str:
        """requests: Zertifikate des Systems (certifi), mit eigener CA zusätzlich diese."""
        if not self.ca_cert:
            return True
        path = os.path.expanduser(self.ca_cert)
        if not os.path.isfile(path):
            raise LLMError(f"CA-Datei nicht gefunden: {self.ca_cert}")
        return ca_bundle(path)

    def _unreachable(self, url: str, exc: requests.RequestException) -> LLMError:
        """Zertifikatsprobleme sind nicht vorübergehend (ein neuer Versuch ändert nichts), alles andere schon."""
        message = tls_message(exc, url)
        return LLMError(message, transient=False) if message else LLMError(f"Server nicht erreichbar ({url}): {exc}", transient=True)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request(self, method: str, path: str, timeout: float, **kwargs) -> dict:
        url = f"{self.base_url}{path}"
        try:
            response = self._session.request(method, url, headers=self._headers(), timeout=timeout, verify=self._verify(), **kwargs)
        except requests.Timeout as exc:
            raise LLMError(f"Zeitüberschreitung bei {url}", transient=True) from exc
        except requests.RequestException as exc:
            raise self._unreachable(url, exc) from exc
        if response.status_code == 401:
            raise LLMError("Nicht autorisiert - API-Schlüssel prüfen.")
        if response.status_code != 200:
            raise LLMError(f"Serverfehler {response.status_code}: {response.text[:300]}", transient=response.status_code >= 500)
        try:
            return response.json()
        except ValueError as exc:
            raise LLMError(f"Antwort ist kein gültiges JSON: {response.text[:200]}") from exc

    def list_models(self) -> list[str]:
        """Bevorzugt LM Studios native API (/api/v1/models, ohne Embedding-Modelle), sonst /v1/models."""
        try:
            data = self._request("GET", "/api/v1/models", timeout=10)
            models = [m["key"] for m in data.get("models", []) if "key" in m and m.get("type") != "embedding"]
            if models:
                return models
        except LLMError:
            pass
        data = self._request("GET", "/v1/models", timeout=10)
        return [m["id"] for m in data.get("data", []) if "id" in m]

    def _completion(self, path: str, payload: dict, timeout: float, extract) -> Completion:
        data = self._request("POST", path, timeout=timeout, json=payload)
        try:
            choice = data["choices"][0]
            usage = data.get("usage") or {}
            return Completion(
                text=extract(choice).strip(),
                finish_reason=choice.get("finish_reason") or "stop",
                prompt_tokens=usage.get("prompt_tokens", 0),
                completion_tokens=usage.get("completion_tokens", 0),
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"Unerwartetes Antwortformat: {str(data)[:300]}") from exc

    def _stream(self, path: str, payload: dict, timeout: float, extract_delta,
                on_delta: Callable[[str], None]) -> Completion:
        """Server-Sent Events lesen und jedes Textstück an on_delta geben. Wirft on_delta (z. B. beim
        Abbrechen), wird die Verbindung geschlossen und die Ausnahme weitergereicht."""
        url = f"{self.base_url}{path}"
        try:
            response = self._session.post(url, headers=self._headers(), json=payload, timeout=timeout, stream=True,
                                          verify=self._verify())
        except requests.Timeout as exc:
            raise LLMError(f"Zeitüberschreitung bei {url}", transient=True) from exc
        except requests.RequestException as exc:
            raise self._unreachable(url, exc) from exc
        with response:
            if response.status_code == 401:
                raise LLMError("Nicht autorisiert - API-Schlüssel prüfen.")
            if response.status_code != 200:
                raise LLMError(f"Serverfehler {response.status_code}: {response.text[:300]}", transient=response.status_code >= 500)
            parts: list[str] = []
            finish_reason = ""
            try:
                for raw in response.iter_lines():  # Bytes: requests würde text/event-stream als Latin-1 lesen
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if body == "[DONE]":
                        break
                    data = json.loads(body)
                    if "error" in data:
                        raise LLMError(f"Serverfehler im Stream: {str(data['error'])[:300]}")
                    choice = data["choices"][0]
                    delta = extract_delta(choice) or ""
                    if delta:
                        parts.append(delta)
                        on_delta(delta)
                    finish_reason = choice.get("finish_reason") or finish_reason
            except requests.RequestException as exc:
                raise LLMError(f"Verbindung während der Übersetzung abgebrochen: {exc}", transient=True) from exc
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise LLMError(f"Unerwartetes Stream-Format: {exc}") from exc
        if not finish_reason:  # Stream ohne Abschluss: lieber als abgeschnitten behandeln als als fertig
            finish_reason = "length"
        return Completion(text="".join(parts).strip(), finish_reason=finish_reason)

    def complete(self, model: str, prompt: str, *, max_tokens: int, temperature: float = 0.0,
                 stop: list[str] | None = None, timeout: float = 300,
                 on_delta: Callable[[str], None] | None = None) -> Completion:
        """Mit on_delta wird gestreamt: jedes neue Textstück geht sofort an on_delta; das Ergebnis ist trotzdem
        das vollständige Completion."""
        payload = {"model": model, "prompt": prompt, "max_tokens": max_tokens,
                   "temperature": temperature, "stream": on_delta is not None}
        if stop:
            payload["stop"] = stop
        if on_delta is not None:
            return self._stream("/v1/completions", payload, timeout, lambda c: c.get("text"), on_delta)
        return self._completion("/v1/completions", payload, timeout, lambda c: c["text"])

    def chat(self, model: str, messages: list[dict], *, max_tokens: int, temperature: float = 0.0,
             timeout: float = 300, on_delta: Callable[[str], None] | None = None) -> Completion:
        payload = {"model": model, "messages": messages, "max_tokens": max_tokens,
                   "temperature": temperature, "stream": on_delta is not None}
        if thinking_switch(model):
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if on_delta is not None:
            return self._stream("/v1/chat/completions", payload, timeout,
                                lambda c: (c.get("delta") or {}).get("content"), on_delta)
        return self._completion("/v1/chat/completions", payload, timeout, lambda c: c["message"]["content"])

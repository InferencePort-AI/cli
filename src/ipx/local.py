"""Client for the local Ollama runtime (the same engine the desktop app drives)."""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Dict, Iterator, List, Optional

from ipx.errors import ApiError, IpxError, LocalUnavailable
from ipx.http import StreamResponse, raw_request

INSTALL_HINT = "Install Ollama from https://ollama.com, then run `ollama serve` (the desktop app starts it for you)."


def ollama_version(url: str) -> Optional[str]:
    try:
        r = raw_request("GET", url.rstrip("/") + "/api/version", timeout=2)
        return (r.json() or {}).get("version")  # type: ignore[union-attr]
    except IpxError:
        return None


class Ollama:
    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

    def _call(self, method: str, path: str, body: Any = None, *, stream: bool = False, timeout: float = 600.0):
        try:
            return raw_request(method, self.url + path, json=body, timeout=timeout, stream=stream)
        except ApiError as e:
            if e.status == 404 and "not found" in e.message.lower():
                raise IpxError(e.message, "Pull it first with `ipx model pull <name>`.")
            raise IpxError(f"Ollama: {e.message}")
        except IpxError as e:
            if "Could not reach" in e.message or "failed" in e.message.lower():
                raise LocalUnavailable("Local Ollama is not running.", INSTALL_HINT)
            raise

    # -- management ------------------------------------------------------
    def version(self) -> Optional[str]:
        return ollama_version(self.url)

    def list(self) -> List[Dict[str, Any]]:
        return (self._call("GET", "/api/tags", timeout=15).json() or {}).get("models", [])  # type: ignore[union-attr]

    def running(self) -> List[Dict[str, Any]]:
        return (self._call("GET", "/api/ps", timeout=15).json() or {}).get("models", [])  # type: ignore[union-attr]

    def show(self, name: str) -> Dict[str, Any]:
        return self._call("POST", "/api/show", {"model": name}, timeout=30).json() or {}  # type: ignore[union-attr]

    def delete(self, name: str) -> None:
        self._call("DELETE", "/api/delete", {"model": name}, timeout=60)

    def copy(self, src: str, dst: str) -> None:
        self._call("POST", "/api/copy", {"source": src, "destination": dst}, timeout=60)

    def _ndjson(self, method: str, path: str, body: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
        s = self._call(method, path, body, stream=True)
        assert isinstance(s, StreamResponse)
        try:
            for line in s.iter_lines():
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and obj.get("error"):
                    raise IpxError(str(obj["error"]))
                yield obj
        finally:
            s.close()

    def pull(self, name: str) -> Iterator[Dict[str, Any]]:
        return self._ndjson("POST", "/api/pull", {"model": name, "stream": True})

    def create(self, name: str, **body: Any) -> Iterator[Dict[str, Any]]:
        return self._ndjson("POST", "/api/create", dict(body, model=name, stream=True))

    def add_blob(self, path: str) -> str:
        """Hand a local file to Ollama (skipped when it already has it) and return its digest."""
        sha = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                sha.update(block)
            digest = f"sha256:{sha.hexdigest()}"
            try:
                raw_request("HEAD", f"{self.url}/api/blobs/{digest}", timeout=30)
                return digest
            except ApiError as e:
                if e.status != 404:
                    raise IpxError(f"Ollama: {e.message}")
            except IpxError:
                raise LocalUnavailable("Local Ollama is not running.", INSTALL_HINT)
            size = fh.tell()
            fh.seek(0)
            # Streamed from disk: models are often larger than memory.
            try:
                raw_request("POST", f"{self.url}/api/blobs/{digest}", data=fh, timeout=3600,
                            headers={"Content-Type": "application/octet-stream", "Content-Length": str(size)})
            except ApiError as e:
                raise IpxError(f"Ollama could not store the model file: {e.message}")
        return digest

    def chat(self, model: str, messages: List[Dict[str, Any]], **options: Any) -> Iterator[Dict[str, Any]]:
        body: Dict[str, Any] = {"model": model, "messages": messages, "stream": True}
        if options:
            body["options"] = options
        return self._ndjson("POST", "/api/chat", body)

    def generate(self, model: str, prompt: str, system: Optional[str] = None) -> Iterator[Dict[str, Any]]:
        body: Dict[str, Any] = {"model": model, "prompt": prompt, "stream": True}
        if system:
            body["system"] = system
        return self._ndjson("POST", "/api/generate", body)


# --------------------------------------------------------------------------- Modelfiles

_INSTRUCTION = re.compile(r"(FROM|SYSTEM|TEMPLATE|LICENSE|PARAMETER|MESSAGE|RENDERER|PARSER|REQUIRES|ADAPTER|DRAFT|CAPABILITY)\s+(.*)", re.I | re.S)


def _instructions(text: str) -> Iterator[List[str]]:
    """Yield [KEYWORD, value] pairs, joining values quoted over several lines with triple quotes."""
    lines = iter(text.splitlines())
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _INSTRUCTION.match(line.strip())
        if not m:
            raise IpxError(f"Unknown line in the Modelfile: {line.strip()[:80]}")
        value = m.group(2)
        head, quote, rest = value.partition('"""')
        if quote:
            while '"""' not in rest:
                try:
                    rest += "\n" + next(lines)
                except StopIteration:
                    raise IpxError('The Modelfile has a """ that is never closed.') from None
            value = head + rest.rpartition('"""')[0]
        elif len(value) > 1 and value[0] == value[-1] == '"':
            value = value[1:-1]
        yield [m.group(1).upper(), value]


def _param(value: str) -> Any:
    for cast in (int, float):
        try:
            return cast(value)
        except ValueError:
            pass
    return {"true": True, "false": False}.get(value.lower(), value)


def parse_modelfile(text: str) -> Dict[str, Any]:
    """Translate a Modelfile into the fields of Ollama's ``/api/create`` (which no longer accepts the file itself)."""
    out: Dict[str, Any] = {}
    params: Dict[str, Any] = {}
    for keyword, value in _instructions(text):
        if keyword in ("FROM", "SYSTEM", "TEMPLATE", "RENDERER", "PARSER"):
            out[keyword.lower()] = value
        elif keyword == "REQUIRES":
            out["requires"] = value.lstrip("v")
        elif keyword == "LICENSE":
            out.setdefault("license", []).append(value)
        elif keyword == "MESSAGE":
            role, _, content = value.partition(" ")
            out.setdefault("messages", []).append({"role": role, "content": content.strip()})
        elif keyword == "PARAMETER":
            name, _, raw = value.partition(" ")
            raw = raw.strip()
            if len(raw) > 1 and raw[0] == raw[-1] == '"':
                raw = raw[1:-1]
            if name == "stop":  # the one parameter that may be repeated
                params.setdefault("stop", []).append(raw)
            else:
                params[name] = _param(raw)
        else:
            raise IpxError(f"{keyword} is not supported by `ipx model create`.", "Use `ollama create` for this Modelfile.")
    if not out.get("from"):
        raise IpxError("The Modelfile has no FROM line.", "Start it with `FROM <model or path to a .gguf file>`.")
    if params:
        out["parameters"] = params
    return out


def local_model_file(source: str, folder: str) -> Optional[str]:
    """The path FROM points at when it is a file on this machine (relative to the Modelfile), else None."""
    path = os.path.join(folder, os.path.expanduser(source))
    if os.path.isfile(path):
        return path
    if source.lower().endswith(".gguf") or source.startswith((".", "/", "~")):
        raise IpxError(f"The Modelfile's FROM points to {source}, which is not a file.")
    return None

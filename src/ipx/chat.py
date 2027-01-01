"""Streaming chat: the interactive REPL and one-shot text generation, backend-agnostic.

A backend is any callable ``stream(messages, model) -> Iterator[event]`` where an event is one of
  ("text", str)        a content delta
  ("think", str)       a reasoning delta (shown dimmed)
  ("meta", dict)       e.g. {"model_name": "..."} from the Lightning router
  ("usage", dict)      {"credits": float, "tokens": int, ...} at the end of the stream
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from rich.panel import Panel
from rich.text import Text

from ipx import ui
from ipx.errors import IpxError

Event = Tuple[str, Any]
Backend = Callable[[List[Dict[str, Any]], Optional[str]], Iterator[Event]]

HELP = [
    ("/help", "show this help"),
    ("/exit, /quit", "leave the chat (or press Ctrl+D)"),
    ("/clear", "forget the conversation so far"),
    ("/system <text>", "set the system prompt (clears history)"),
    ("/model [name]", "show or switch the model"),
    ("/models", "list models you can use"),
    ("/retry", "regenerate the last answer"),
    ("/save [file]", "save the transcript as Markdown"),
    ("/usage", "tokens and credits used in this chat"),
    ('"""', "start/end a multi-line message (or end a line with \\)"),
]


class Totals:
    def __init__(self) -> None:
        self.credits = 0.0
        self.tokens = 0
        self.turns = 0

    def add(self, u: Dict[str, Any]) -> None:
        self.credits += float(u.get("credits") or 0)
        self.tokens += int(u.get("tokens") or 0)


def _merge_usage(info: Dict[str, Any], usage: Dict[str, Any]) -> None:
    """Fold one usage report into the turn. Later reports win, but never erase a value with an empty one."""
    info.update({k: v for k, v in usage.items() if v is not None or k not in info})


def _stream_turn(backend: Backend, messages: List[Dict[str, Any]], model: Optional[str], totals: Totals,
                 live_render: bool = True) -> Tuple[str, Dict[str, Any]]:
    """Run one assistant turn, appending output without redrawing terminal history."""
    text = ""
    last_kind, last_output = "", ""
    info: Dict[str, Any] = {}
    start = time.time()
    stream = backend(messages, model)
    try:
        with ui.status("Thinking…") as status:
            try:
                for kind, payload in stream:
                    if kind in ("text", "think"):
                        if not payload:
                            continue
                        if status:
                            status.stop()
                        if last_kind and kind != last_kind and not last_output.endswith("\n"):
                            ui.console.print()
                        # Append literal deltas; the terminal owns wrapping and scrollback.
                        style = "dim italic" if kind == "think" else ""
                        ui.console.print(Text(payload, style=style), end="", soft_wrap=True)
                        last_kind, last_output = kind, payload
                        if kind == "text":
                            text += payload
                    elif kind == "meta":
                        info.update(payload)
                    elif kind == "usage":
                        _merge_usage(info, payload)
            except KeyboardInterrupt:
                info["interrupted"] = True
            except IpxError as e:
                if not text:
                    raise
                info["error"] = e
    finally:
        try:
            totals.add(info)
            if last_output and not last_output.endswith("\n"):
                ui.console.print()
        finally:
            close = getattr(stream, "close", None)
            if close:
                close()
    info["elapsed"] = time.time() - start
    return text, info


def _footer(info: Dict[str, Any], model: Optional[str], to=None) -> None:
    out = to or ui.console
    bits = []
    used = info.get("model_name") or model
    if used:
        bits.append(str(used))
    if info.get("tokens"):
        bits.append(f"{info['tokens']} tok")
    if info.get("credits"):
        bits.append(f"{ui.fmt_credits(info['credits'])} credits")
    if info.get("elapsed"):
        bits.append(f"{info['elapsed']:.1f}s")
    if info.get("interrupted"):
        bits.append("stopped")
    if bits:
        out.print(Text("  " + " · ".join(bits), style="dim"))


def _read_message() -> Optional[str]:
    """Read a (possibly multi-line) message. Returns None on EOF."""
    try:
        line = ui.console.input("[user]you[/user] [muted]›[/muted] ")
    except EOFError:
        return None
    if line.strip() == '"""':
        lines = []
        while True:
            try:
                nxt = ui.console.input("[muted]… [/muted]")
            except EOFError:
                break
            if nxt.strip() == '"""':
                break
            lines.append(nxt)
        return "\n".join(lines)
    while line.endswith("\\"):
        try:
            line = line[:-1] + "\n" + ui.console.input("[muted]… [/muted]")
        except EOFError:
            break
    return line


def run_repl(*, title: str, subtitle: str, backend: Backend, model: Optional[str], system: Optional[str] = None,
             list_models: Optional[Callable[[], List[str]]] = None, footer_note: Optional[str] = None) -> None:
    if not ui.is_tty():
        raise IpxError("Interactive chat needs a terminal.", "For scripts use the one-shot `text` command, e.g. `echo hi | ipx gen text`.")
    totals = Totals()
    messages: List[Dict[str, Any]] = []
    if system:
        messages.append({"role": "system", "content": system})

    ui.console.print()
    ui.console.print(Panel(
        Text.assemble((title, "bold white"), ("  " + subtitle, "muted"), "\n",
                      ("model ", "muted"), (model or "auto", f"bold {ui.ACCENT}"),
                      ("   ·   /help for commands   ·   Ctrl+D to exit", "muted")),
        border_style=ui.DIM, padding=(0, 2)))
    if footer_note:
        ui.dim(footer_note)
    ui.console.print()

    while True:
        try:
            msg = _read_message()
        except KeyboardInterrupt:
            ui.console.print()
            break
        if msg is None:
            ui.console.print()
            break
        msg = msg.strip()
        if not msg:
            continue
        if msg.startswith("/"):
            cmd, _, arg = msg.partition(" ")
            cmd, arg = cmd.lower(), arg.strip()
            if cmd in ("/exit", "/quit", "/q"):
                break
            if cmd == "/help":
                for k, v in HELP:
                    ui.console.print(f"  [key]{k:<16}[/key] [muted]{v}[/muted]")
            elif cmd == "/clear":
                messages = [m for m in messages if m["role"] == "system"]
                ui.ok("Conversation cleared.")
            elif cmd == "/system":
                messages = [{"role": "system", "content": arg}] if arg else []
                ui.ok("System prompt updated; history cleared." if arg else "System prompt removed.")
            elif cmd == "/model":
                if arg:
                    model = arg
                    ui.ok(f"Model set to [bold]{model}[/bold]")
                else:
                    ui.console.print(f"Model: [bold]{model or 'auto'}[/bold]")
            elif cmd == "/models":
                if list_models:
                    try:
                        for m in list_models():
                            ui.console.print(f"  [accent]•[/accent] {m}")
                    except IpxError as e:
                        ui.render_error(e)
                else:
                    ui.dim("Model listing is not available here.")
            elif cmd == "/usage":
                ui.console.print(f"  {totals.turns} turns · {totals.tokens} tokens · {ui.fmt_credits(totals.credits)} credits")
            elif cmd == "/save":
                path = os.path.expanduser(arg or f"chat-{datetime.now():%Y%m%d-%H%M%S}.md")
                try:
                    with open(path, "w", encoding="utf-8") as fh:
                        for m in messages:
                            who = {"user": "You", "assistant": "Assistant", "system": "System"}.get(m["role"], m["role"])
                            fh.write(f"## {who}\n\n{m['content']}\n\n")
                except OSError as e:
                    ui.warn(f"Could not save the transcript: {e}")
                else:
                    ui.ok(f"Saved transcript to [bold]{path}[/bold]")
            elif cmd == "/retry":
                before = list(messages)
                while messages and messages[-1]["role"] == "assistant":
                    messages.pop()
                if not messages or messages[-1]["role"] != "user":
                    messages = before
                    ui.warn("Nothing to retry yet.")
                elif not _answer(backend, messages, model, totals):
                    messages = before  # keep the answer we had
            else:
                ui.warn(f"Unknown command {cmd}. Type /help.")
            continue
        messages.append({"role": "user", "content": msg})
        if not _answer(backend, messages, model, totals):
            messages.pop()


def _answer(backend: Backend, messages: List[Dict[str, Any]], model: Optional[str], totals: Totals) -> bool:
    ui.console.print(Text("assistant", style="bot"))
    try:
        text, info = _stream_turn(backend, messages, model, totals)
    except IpxError as e:
        ui.render_error(e)
        return False
    if text:
        messages.append({"role": "assistant", "content": text})
        totals.turns += 1
    if info.get("error"):
        ui.render_error(info["error"])
    _footer(info, model)
    ui.console.print()
    # Nothing was answered (for example Ctrl+C before the first word): an empty assistant message, or a question
    # without an answer, would be rejected by many models on the next turn.
    return bool(text)


def one_shot(*, backend: Backend, prompt: str, model: Optional[str], system: Optional[str], as_json: bool,
             stream_out: bool = True) -> None:
    """Generate once. Streams plain text to stdout (pipe friendly); footer details go to stderr."""
    messages: List[Dict[str, Any]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    out: List[str] = []
    info: Dict[str, Any] = {}
    start = time.time()
    for kind, payload in backend(messages, model):
        if kind == "text":
            out.append(payload)
            if stream_out and not as_json:
                sys.stdout.write(payload)
                sys.stdout.flush()
        elif kind == "meta":
            info.update(payload)
        elif kind == "usage":
            _merge_usage(info, payload)
    text = "".join(out)
    if as_json:
        ui.emit_json({"text": text, "model": info.get("model_name") or model, "usage": info})
        return
    if stream_out:
        if not text.endswith("\n"):
            sys.stdout.write("\n")
    else:
        sys.stdout.write(text + ("" if text.endswith("\n") else "\n"))
    if not ui.STATE["quiet"] and sys.stderr.isatty():
        info["elapsed"] = time.time() - start
        _footer(info, model, to=ui.err)


def _payg_usage(u: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "credits": u.get("payg_credits_charged"),
        "tokens": u.get("payg_total_tokens"),
        "input_tokens": u.get("payg_input_tokens"),
        "output_tokens": u.get("payg_output_tokens"),
    }


def parse_openai_sse(stream) -> Iterator[Event]:
    """Translate an OpenAI-style (plus InferencePort extras) SSE stream into chat events.

    A stream is complete once it sent ``[DONE]`` or a ``finish_reason``. Ending without either means the answer was
    cut off, which is an error: callers must not report partial output as a success.
    """
    complete = False
    events = stream.iter_sse()
    while True:
        try:
            event, data = next(events)
        except StopIteration:
            break
        except IpxError:
            if complete:  # the whole answer is here; only the goodbye was lost
                return
            raise
        if event == "payg-usage":
            try:
                u = json.loads(data)
            except ValueError:
                continue
            if isinstance(u, dict):
                yield "usage", _payg_usage(u)
            continue
        if data.strip() == "[DONE]":
            complete = True
            break
        try:
            obj = json.loads(data)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("error"):
            err = obj["error"]
            if isinstance(err, dict):
                err = err.get("message")
            raise IpxError(err if isinstance(err, str) and err else "The model returned an error.")
        if isinstance(obj.get("payg_usage"), dict):
            # The API reports the charge as a data chunk right before [DONE].
            yield "usage", _payg_usage(obj["payg_usage"])
            continue
        rm = obj.get("router_metadata")
        if isinstance(rm, dict):
            yield "meta", {"model_name": rm.get("model_name")}
        usage = obj.get("usage")
        if isinstance(usage, dict) and usage.get("total_tokens"):
            yield "usage", {"tokens": usage.get("total_tokens"), "credits": usage.get("payg_credits_charged")}
        choices = obj.get("choices")
        for choice in choices if isinstance(choices, list) else []:
            if not isinstance(choice, dict):
                continue
            if choice.get("finish_reason"):
                complete = True
            delta = choice.get("delta") or choice.get("message")
            if not isinstance(delta, dict):
                continue
            for key, kind in (("reasoning_content", "think"), ("content", "text")):
                if delta.get(key) and isinstance(delta[key], str):
                    yield kind, delta[key]
    if not complete:
        raise IpxError("The answer was cut off: the connection closed before the model finished.",
                       "The output above is incomplete. Run the command again to retry (that is billed as a new request).")

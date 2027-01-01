import pytest

from ipx import chat, ui
from ipx.errors import IpxError


def run(monkeypatch, lines, turns):
    """Drive the REPL; each turn is the events to yield (an exception is raised). Returns the history sent per turn."""
    feed, turns, sent = iter(lines), iter(turns), []
    monkeypatch.setattr(ui, "is_tty", lambda: True)
    monkeypatch.setattr(chat, "_read_message", lambda: next(feed, None))

    def backend(messages, model):
        sent.append([(m["role"], m["content"]) for m in messages])
        for item in next(turns):
            if isinstance(item, BaseException):
                raise item
            yield "text", item

    chat.run_repl(title="t", subtitle="s", backend=backend, model="m")
    return sent


@pytest.mark.parametrize("nothing", [[KeyboardInterrupt()], []])
def test_unanswered_turn_leaves_no_trace(monkeypatch, nothing):
    sent = run(monkeypatch, ["one", "two"], [nothing, ["ok"]])
    assert sent[1] == [("user", "two")]


def test_partial_answer_is_kept_after_stop(monkeypatch):
    sent = run(monkeypatch, ["one", "two"], [["par", KeyboardInterrupt()], ["ok"]])
    assert sent[1] == [("user", "one"), ("assistant", "par"), ("user", "two")]


@pytest.mark.parametrize("failure", [[IpxError("down")], [KeyboardInterrupt()]])
def test_failed_retry_keeps_the_previous_answer(monkeypatch, failure):
    sent = run(monkeypatch, ["one", "/retry", "two"], [["first"], failure, ["ok"]])
    assert sent[1] == [("user", "one")]
    assert sent[2] == [("user", "one"), ("assistant", "first"), ("user", "two")]

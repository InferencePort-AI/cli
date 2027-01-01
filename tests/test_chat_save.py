from ipx import chat, ui


def run(monkeypatch, lines):
    feed, sent = iter(lines), []
    monkeypatch.setattr(ui, "is_tty", lambda: True)
    monkeypatch.setattr(chat, "_read_message", lambda: next(feed, None))

    def backend(messages, model):
        sent.append(len(messages))
        yield "text", "answer"

    chat.run_repl(title="t", subtitle="s", backend=backend, model="m")
    return sent


def test_unwritable_path_does_not_end_the_chat(monkeypatch, tmp_path):
    sent = run(monkeypatch, ["one", f"/save {tmp_path / 'missing' / 'chat.md'}", "two"])
    assert sent == [1, 3]


def test_home_directory_is_expanded(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    run(monkeypatch, ["one", "/save ~/chat.md"])
    assert "answer" in (tmp_path / "chat.md").read_text(encoding="utf-8")

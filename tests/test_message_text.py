import io

import pytest
from rich.console import Console

from ipx import ui
from ipx.errors import IpxError


@pytest.fixture
def screen(monkeypatch):
    out = io.StringIO()
    monkeypatch.setattr(ui, "err", Console(file=out, width=200, theme=ui.THEME))
    return out


@pytest.mark.parametrize("text", ["body[messages] is required", "no such file: a[1].png", "bad tag [/bold] here", "x\\"])
def test_brackets_in_messages_are_shown(screen, text):
    ui.fail(text, text)
    ui.warn(text)
    ui.render_error(IpxError(text))
    assert screen.getvalue().count(text) == 4

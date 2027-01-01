import pytest

from ipx import http
from ipx.errors import IpxError
from ipx.http import StreamResponse


class Raw:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read1(self, size):
        return self.chunks.pop(0) if self.chunks else b""


def events(*chunks):
    return list(StreamResponse(Raw(chunks), 200, {}).iter_sse())


@pytest.mark.parametrize("end", [b"\n", b"\r\n", b"\r"])
def test_every_line_ending_at_every_split(end):
    body = end.join([b": note", b"event: ping", b"data: a", b"data: b", b"", "data: é".encode(), b"", b""])
    want = [("ping", "a\nb"), ("message", "é")]
    assert events(body) == want
    for i in range(1, len(body)):
        assert events(body[:i], body[i:]) == want
    assert events(*(body[i:i + 1] for i in range(len(body)))) == want


def test_only_one_leading_space_is_removed():
    assert events(b"data:   indented\n\n") == [("message", "  indented")]


def test_field_edge_cases():
    assert events(b"\xef\xbb\xbfdata: bom\n\n") == [("message", "bom")]
    assert events(b"data\n\n") == [("message", "")]
    assert events(b"id: 1\nretry: 5\n\ndata: x") == [("message", "x")]


def test_oversized_events_are_refused(monkeypatch):
    monkeypatch.setattr(http, "MAX_SSE_EVENT", 100)
    with pytest.raises(IpxError, match="too large"):
        events(*[b"x" * 60] * 3)
    with pytest.raises(IpxError, match="too large"):
        events(b"data: " + b"x" * 60 + b"\n", b"data: " + b"x" * 60 + b"\n")


def test_split_crlf_followed_by_a_blank_line():
    assert events(b"data: a\r", b"\n", b"\n", b"data: b\n\n") == [("message", "a"), ("message", "b")]

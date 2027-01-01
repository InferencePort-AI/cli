import json

import pytest

from ipx.chat import parse_openai_sse
from ipx.errors import IpxError


class Frames:
    def __init__(self, *frames):
        self.frames = frames

    def iter_sse(self):
        for f in self.frames:
            if isinstance(f, Exception):
                raise f
            yield f if isinstance(f, tuple) else ("message", json.dumps(f))


GOOD = {"choices": [{"delta": {"content": "hi"}, "finish_reason": "stop"}]}


@pytest.mark.parametrize("odd", [
    {"choices": ["x"]}, {"choices": {"a": 1}}, {"choices": [{"delta": "x"}]}, {"choices": [{"delta": {"content": ["x"]}}]},
    {"choices": [{"delta": None}]}, ("payg-usage", "[1]"), ("payg-usage", "null")])
def test_odd_chunks_are_skipped(odd):
    assert list(parse_openai_sse(Frames(odd, GOOD))) == [("text", "hi")]


@pytest.mark.parametrize("error", [["x"], {"message": None}, {"code": 5}, 500])
def test_odd_errors_are_still_errors(error):
    with pytest.raises(IpxError, match="The model returned an error"):
        list(parse_openai_sse(Frames({"error": error})))


def test_connection_lost_after_the_answer_finished():
    assert list(parse_openai_sse(Frames(GOOD, IpxError("lost")))) == [("text", "hi")]


def test_connection_lost_during_the_answer():
    with pytest.raises(IpxError, match="lost"):
        list(parse_openai_sse(Frames({"choices": [{"delta": {"content": "h"}}]}, IpxError("lost"))))

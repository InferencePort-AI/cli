import json

import pytest
from conftest import sign_in

from ipx.chat import parse_openai_sse
from ipx.errors import IpxError


class Frames:
    def __init__(self, *frames):
        self.frames = frames

    def iter_sse(self):
        for f in self.frames:
            yield "message", f if isinstance(f, str) else json.dumps(f)


def chunk(text, finish=None):
    return {"choices": [{"delta": {"content": text}, "finish_reason": finish}]}


@pytest.mark.parametrize("frames", [
    (),
    (chunk("half an ans"),),
    (chunk("x"), {"choices": [], "usage": {"total_tokens": 3}}),
])
def test_end_without_a_terminal_marker_is_an_error(frames):
    with pytest.raises(IpxError, match="cut off"):
        list(parse_openai_sse(Frames(*frames)))


@pytest.mark.parametrize("frames", [
    (chunk("all"), "[DONE]"),
    (chunk("all", "stop"),),
    (chunk("all"), "{not json", "[DONE]"),
])
def test_complete_streams_still_succeed(frames):
    assert ("text", "all") in list(parse_openai_sse(Frames(*frames)))


@pytest.mark.parametrize("flags", [(), ("--json",)])
def test_command_fails_and_json_reports_no_success(ipx, flags):
    sign_in(ipx)
    ipx.fake.route("POST", "/v1/chat/completions", body=f"data: {json.dumps(chunk('partial'))}\n\n",
                   headers={"Content-Type": "text/event-stream"})
    with pytest.raises(IpxError, match="cut off"):
        ipx(*flags, "p2g", "text", "hi")

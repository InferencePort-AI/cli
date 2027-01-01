"""The charge arrives as a `payg_usage` data chunk after the OpenAI-style `usage` chunk."""

import json

from conftest import sign_in

from ipx import chat

USAGE = {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12}}
CHARGE = {"choices": [], "payg_usage": {"payg_input_tokens": 5, "payg_output_tokens": 7, "payg_total_tokens": 12,
                                        "payg_credits_charged": 0.25}}
TEXT = {"choices": [{"delta": {"content": "ok"}, "finish_reason": None}]}


def _body(*frames):
    return "".join(f"data: {json.dumps(f)}\n\n" for f in frames) + "data: [DONE]\n\n"


def test_charge_chunk_is_reported(ipx):
    sign_in(ipx)
    ipx.fake.route("POST", "/v1/chat/completions", body=_body(TEXT, USAGE, CHARGE),
                   headers={"Content-Type": "text/event-stream"})
    out = json.loads(ipx("--json", "p2g", "text", "ping").output)
    assert out["text"] == "ok"
    assert out["usage"]["credits"] == 0.25 and out["usage"]["tokens"] == 12
    assert out["usage"]["input_tokens"] == 5 and out["usage"]["output_tokens"] == 7


def test_turn_tokens_are_counted_once():
    def backend(messages, model):
        yield "text", "hi"
        yield "usage", {"tokens": 12, "credits": None}
        yield "usage", {"tokens": 12, "credits": 0.25}

    totals = chat.Totals()
    _, info = chat._stream_turn(backend, [], "m", totals)
    assert totals.tokens == 12 and totals.credits == 0.25
    assert info["credits"] == 0.25


def test_later_report_does_not_erase_the_charge():
    info = {}
    chat._merge_usage(info, {"tokens": 12, "credits": 0.25})
    chat._merge_usage(info, {"tokens": 12, "credits": None})
    assert info["credits"] == 0.25

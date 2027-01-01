import json

import pytest

from ipx.errors import IpxError


def ndjson(*objs):
    return "".join(json.dumps(o) + "\n" for o in objs)


@pytest.mark.parametrize("flags", [(), ("--json",)])
@pytest.mark.parametrize("events", [(), ({"status": "pulling abc", "digest": "sha256:abc", "total": 9, "completed": 4},)])
def test_interrupted_pull_is_not_reported_as_done(ipx, flags, events):
    ipx.ollama.route("POST", "/api/pull", body=ndjson(*events))
    with pytest.raises(IpxError, match="before it finished"):
        ipx(*flags, "model", "pull", "llama3.2")


def test_finished_pull(ipx):
    ipx.ollama.route("POST", "/api/pull", body=ndjson({"status": "pulling manifest"}, {"status": "success"}))
    assert "Pulled" in ipx("model", "pull", "llama3.2").output

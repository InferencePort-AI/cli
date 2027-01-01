"""With --json, stdout is exactly one JSON document."""

import json

from conftest import sign_in

OK = json.dumps({"status": "success"}) + "\n"


def out(r):
    assert r.exit_code == 0, r.output
    return json.loads(r.stdout)


def test_video(ipx, tmp_path, monkeypatch):
    monkeypatch.setenv("IPX_POLL_INTERVAL", "0.01")
    sign_in(ipx)
    ipx.fake.route("POST", "/v1/videos", body={"id": "v1", "status": "pending"})
    ipx.fake.route("GET", "/v1/videos/v1", body={"id": "v1", "status": "completed"})
    ipx.fake.route("GET", "/v1/videos/v1/content", body=b"mp4")
    dest = str(tmp_path / "a.mp4")
    assert out(ipx("--json", "p2g", "video", "x", "-o", dest)) == {"file": dest, "id": "v1"}


def test_transcript_saved_to_a_file(ipx, tmp_path):
    sign_in(ipx)
    ipx.fake.route("POST", "/v1/audio/transcriptions", body={"text": "hello"})
    src, dest = tmp_path / "a.mp3", tmp_path / "a.txt"
    src.write_bytes(b"ID3")
    assert out(ipx("--json", "p2g", "audio", "transcribe", str(src), "-o", str(dest))) == {"text": "hello"}
    assert dest.read_text(encoding="utf-8") == "hello"


def test_local_models(ipx, tmp_path):
    ipx.ollama.route("DELETE", "/api/delete", body=b"")
    ipx.ollama.route("POST", "/api/copy", body=b"")
    ipx.ollama.route("POST", "/api/create", body=OK)
    assert out(ipx("--json", "--yes", "model", "rm", "a", "b")) == {"removed": ["a", "b"]}
    assert out(ipx("--json", "model", "copy", "a", "b")) == {"source": "a", "destination": "b"}
    f = tmp_path / "Modelfile"
    f.write_text("FROM a\n", encoding="utf-8")
    assert out(ipx("--json", "model", "create", "b", "-f", str(f)))["model"] == "b"


def test_config_and_imports(ipx):
    assert out(ipx("--json", "config", "set", "ollama_url", "http://x:1/")) == {"ollama_url": "http://x:1"}
    assert out(ipx("--json", "config", "unset", "ollama_url")) == {"ollama_url": None}
    ipx("import", "website", "https://example.com", "--title", "Ex")
    assert out(ipx("--json", "import", "rm", "Ex")) == {"removed": ["Ex"]}

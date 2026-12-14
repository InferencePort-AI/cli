import json

import pytest
from conftest import sign_in

from ipx.config import Config
from ipx.errors import ApiError, IpxError

BASE = "/v1/sparkboxes"
ORG = "/v1/orgs/acme/sparkboxes"
BOX_ID = "d08896f6-c2a0-4a9d-be8a-c59de01886b4"
MODEL = "BAAI/bge-small-en-v1.5"


def test_management_resolves_workspace_and_preserves_response(ipx):
    sign_in(ipx)
    Config().set_org("acme")
    box = {"id": BOX_ID, "model_id": MODEL, "phase": "queued", "ready": False}
    ipx.fake.route("GET", f"{ORG}/capabilities", body={"provisioning_enabled": True})
    ipx.fake.route("GET", ORG, body={"data": [box]})
    ipx.fake.route("GET", f"{ORG}/{BOX_ID}", body=box)
    ipx.fake.route("GET", BASE, body={"data": []})

    assert json.loads(ipx("--json", "spark", "capabilities").output)["provisioning_enabled"]
    assert json.loads(ipx("--json", "spark", "list").output) == {"data": [box]}
    assert json.loads(ipx("--json", "spark", "get", BOX_ID).output) == box
    assert json.loads(ipx("--personal", "--json", "sparkbox", "list").output) == {"data": []}
    assert all("x-inferenceport-org" not in call["headers"] for call in ipx.fake.calls)


def test_compatibility_and_create_send_the_same_ipxml_spec(ipx, tmp_path):
    sign_in(ipx)
    recipe = tmp_path / "model.yaml"
    recipe.write_bytes(b"recipe_version: 1\n")
    options = (MODEL, "--runtime", "ipxml", "--recipe", str(recipe), "--artifact", "model.onnx",
               "--artifact", "tokenizer.json", "--vcpus", "4", "--ram-gib", "8", "--keep-alive", "0")
    ipx.fake.route("POST", f"{ORG}/compatibility", body={"compatible": True})
    ipx.fake.route("GET", f"{ORG}/capabilities", body={"create_idempotency": True})
    ipx.fake.route("POST", ORG, body={"id": BOX_ID, "phase": "queued"})
    ipx.fake.route("DELETE", f"{ORG}/{BOX_ID}", body={"id": BOX_ID, "deletion_requested": True})

    assert ipx("-O", "acme", "spark", "compatibility", *options).exit_code == 0
    with pytest.raises(IpxError, match="Needs confirmation"):
        ipx("-O", "acme", "spark", "create", *options)
    assert len(ipx.fake.calls) == 1
    result = ipx("-O", "acme", "--yes", "--json", "spark", "create", *options, separate_stderr=True)
    assert json.loads(result.stdout) == {"id": BOX_ID, "phase": "queued"}
    assert ipx.fake.last(ORG)["headers"]["idempotency-key"] in result.stderr
    assert ipx.fake.last(ORG)["json"] == ipx.fake.last(f"{ORG}/compatibility")["json"] == {
        "model_id": MODEL, "runtime": "ipxml", "vcpus": 4, "ram_gib": 8, "keep_alive_seconds": 0,
        "recipe_source": "recipe_version: 1\n", "recipe_format": "yaml", "recipe_files": ["model.onnx", "tokenizer.json"],
    }

    with pytest.raises(IpxError, match="Needs confirmation"):
        ipx("-O", "acme", "spark", "delete", BOX_ID)
    assert len(ipx.fake.calls) == 3
    result = ipx("-O", "acme", "--yes", "--json", "spark", "delete", BOX_ID)
    assert json.loads(result.output)["deletion_requested"] is True
    assert ipx.fake.last(f"{ORG}/{BOX_ID}")["method"] == "DELETE"


def test_inference_accepts_scoped_keys_and_sends_supported_payloads(ipx):
    env = {"IPX_API_KEY": "ipa_live_test"}
    chat = "/v1/chat/completions"
    embed = "/v1/embeddings"
    predict = f"{BASE}/{BOX_ID}/predict"
    ipx.fake.route("POST", chat, body={"choices": [{"message": {"content": "text [bold]"}}]})
    ipx.fake.route("POST", embed, body={"data": [{"embedding": [0.5]}]})
    ipx.fake.route("POST", predict, body={"outputs": {"answer": 42}})

    assert ipx("-O", "acme", "spark", "chat", BOX_ID, "Explain", env=env).output == "text [bold]\n"
    assert ipx.fake.last(chat)["json"] == {
        "model": f"sparkbox/{BOX_ID}", "messages": [{"role": "user", "content": "Explain"}],
        "max_tokens": 64, "stream": False,
    }
    result = ipx("-O", "acme", "--json", "spark", "embed", BOX_ID, "first", "second", env=env)
    assert json.loads(result.output) == {"data": [{"embedding": [0.5]}]}
    assert ipx.fake.last(embed)["json"] == {"model": f"sparkbox/{BOX_ID}", "input": ["first", "second"]}
    payload = '{"input":"café","value":9223372036854775807}\n'
    result = ipx("-O", "acme", "--json", "spark", "predict", BOX_ID, "-d", "@-", input=payload, env=env)
    assert json.loads(result.output) == {"outputs": {"answer": 42}}
    assert ipx.fake.last(predict)["raw"] == payload.encode()
    for call in ipx.fake.calls:
        assert call["headers"]["x-inferenceport-org"] == "acme"
        assert call["headers"]["authorization"] == "Bearer ipa_live_test"

    with pytest.raises(IpxError, match="signed-in session"):
        ipx("spark", "list", env=env)
    assert len(ipx.fake.calls) == 3


@pytest.mark.parametrize("args", [
    ("predict", BOX_ID, "-d", "[]"),
    ("predict", BOX_ID, "-d", "@missing.json"),
    ("predict", "invalid", "-d", "{}"),
    ("compatibility", MODEL, "--runtime", "ipxml", "--artifact", "model.onnx"),
    ("compatibility", MODEL, "--keep-alive", "301"),
    ("compatibility", MODEL, "--ram-gib", "9"),
    ("create", MODEL, "--vcpus", "9"),
])
def test_invalid_input_is_rejected_before_api_calls(ipx, args):
    sign_in(ipx)
    assert ipx("spark", *args).exit_code == 2
    assert not ipx.fake.calls

@pytest.mark.parametrize("args", [
    ("capabilities",), ("compatibility", MODEL), ("list",),
    ("get", BOX_ID), ("create", MODEL), ("delete", BOX_ID),
])
def test_management_requires_session(ipx, args):
    with pytest.raises(IpxError, match="signed-in session"):
        ipx("--yes", "spark", *args, env={"IPX_API_KEY": "ipa_live_test"})
    assert not ipx.fake.calls


@pytest.mark.parametrize("args", [
    ("capabilities",), ("compatibility", MODEL), ("list",), ("get", BOX_ID),
    ("create", MODEL), ("delete", BOX_ID), ("chat", BOX_ID, "hi"),
    ("embed", BOX_ID, "hi"), ("predict", BOX_ID, "-d", "{}"),
])
def test_insecure_remote_transport_rejected(ipx, args):
    sign_in(ipx)
    with pytest.raises(IpxError, match="require HTTPS"):
        ipx("--base-url", "http://example.invalid", "--yes", "spark", *args)
    assert not ipx.fake.calls


@pytest.mark.parametrize("payload", ['{"x":NaN}', '{"x":Infinity}', '{"x":-Infinity}', '{"x":1e999}', '{"x":-1e999}', '{"x":1,"x":2}'])
def test_strict_prediction_json(ipx, payload):
    sign_in(ipx)
    assert ipx("spark", "predict", BOX_ID, "-d", payload).exit_code == 2
    assert not ipx.fake.calls


def test_chat_strips_terminal_control_characters(ipx):
    sign_in(ipx)
    ipx.fake.route("POST", "/v1/chat/completions",
                   body={"choices": [{"message": {"content": "hello\x1b[31m\x07\x9bworld"}}]})
    assert ipx("spark", "chat", BOX_ID, "hi").output == "hello[31mworld\n"


def test_create_wait_and_reusable_key(ipx, monkeypatch):
    sign_in(ipx)
    monkeypatch.setattr("ipx.commands.sparkbox.time.sleep", lambda _: None)
    ipx.fake.route("GET", f"{BASE}/capabilities", body={"create_idempotency": True})
    ipx.fake.route("POST", BASE, body={"id": BOX_ID, "phase": "queued", "ready": False})
    ipx.fake.route("GET", f"{BASE}/{BOX_ID}", body={"id": BOX_ID, "phase": "ready", "ready": True})
    key = "d148b4a8-257f-481b-b829-f6560fd3bc41"
    for _ in range(2):
        result = ipx("--yes", "--json", "spark", "create", MODEL, "--wait", "--idempotency-key", key,
                     separate_stderr=True)
        assert json.loads(result.stdout)["ready"] is True
        assert ipx.fake.last(BASE)["headers"]["idempotency-key"] == key


def test_create_requires_idempotency_support(ipx):
    sign_in(ipx)
    ipx.fake.route("GET", f"{BASE}/capabilities", body={})
    with pytest.raises(IpxError, match="safe creation retries"):
        ipx("--yes", "spark", "create", MODEL)
    assert len(ipx.fake.calls) == 1


def test_wait_fails_on_terminal_phase(ipx):
    sign_in(ipx)
    ipx.fake.route("GET", f"{BASE}/capabilities", body={"create_idempotency": True})
    ipx.fake.route("POST", BASE, body={"id": BOX_ID, "phase": "failed", "ready": False})
    with pytest.raises(IpxError, match="cannot become ready") as exc:
        ipx("--yes", "spark", "create", MODEL, "--wait")
    assert BOX_ID in exc.value.hint


@pytest.mark.parametrize("status", [401, 402, 404, 409, 429, 503])
def test_inference_errors_are_not_retried(ipx, status):
    ipx.fake.route("POST", "/v1/chat/completions", status=status, body={"detail": "Unavailable"})
    with pytest.raises(ApiError) as exc:
        ipx("spark", "chat", BOX_ID, "hi", env={"IPX_API_KEY": "ipa_live_test"})
    assert exc.value.status == status
    assert len(ipx.fake.calls) == 1


def test_library_override_versions():
    import click

    from ipx.commands.sparkbox import _spec
    payload = _spec(MODEL, "sentence-transformers", 2, 4, 15, None, (), ("torch==2.8.0+cpu","transformers==5.0.0rc1"))
    assert payload["library_versions"] == {"torch":"2.8.0+cpu","transformers":"5.0.0rc1"}
    with pytest.raises(click.BadParameter):
        _spec(MODEL, "sentence-transformers", 2, 4, 15, None, (), ("torch==2.8.0; echo nope",))
    with pytest.raises(click.BadParameter):
        _spec(MODEL, "sentence-transformers", 2, 4, 15, None, (), ("torch==2.8.0","torch==2.9.0"))


def test_extra_python_dependencies():
    from ipx.commands.sparkbox import _spec

    result = _spec(MODEL, "sentence-transformers", 2, 4, 15, None, (), dependencies=("pillow>=10", "einops"))
    assert result["extra_dependencies"] == ["pillow>=10", "einops"]


def test_custom_model_code_opt_in():
    from ipx.commands.sparkbox import _spec

    assert _spec(MODEL, "transformers", 2, 4, 15, None, (), trust_remote_code=True)["trust_remote_code"] is True
    assert "trust_remote_code" not in _spec(MODEL, "transformers", 2, 4, 15, None, ())


def test_automatic_ipxml_without_uploaded_recipe():
    from ipx.commands.sparkbox import _spec

    spec = _spec(MODEL, "ipxml", 2, 4, 15, None, ())
    assert spec["runtime"] == "ipxml"
    assert "recipe_source" not in spec


@pytest.mark.parametrize("args,feature", [
    (("--trust-remote-code",), "custom model code"),
    (("--dependency", "einops"), "extra Python dependencies"),
    (("--runtime", "ipxml"), "automatic IPXml"),
])
def test_optional_compatibility_checks_server_capabilities(ipx, args, feature):
    sign_in(ipx)
    ipx.fake.route("GET", f"{BASE}/capabilities", body={})
    with pytest.raises(IpxError, match=feature):
        ipx("spark", "compatibility", MODEL, *args)
    assert len(ipx.fake.calls) == 1


def test_sparkbox_list_cursor_is_encoded_and_preserved(ipx):
    from urllib.parse import quote
    sign_in(ipx)
    cursor="2026-12-14T12:00:00+00:00~"+BOX_ID
    box={"id":BOX_ID,"model_id":MODEL,"phase":"ready"}
    ipx.fake.route("GET",BASE,body={"data":[box],"next_cursor":cursor})
    # Existing clients preserve the response shape, including new metadata.
    assert json.loads(ipx("--json","spark","list").output)["next_cursor"]==cursor
    assert "More deployments available" in ipx("spark","list").output
    ipx.fake.route("GET",BASE,body={"data":[],"next_cursor":None})
    result=ipx("--json","spark","list","--cursor",cursor)
    assert json.loads(result.output)["next_cursor"] is None
    assert ipx.fake.last(BASE)["query"]=="cursor="+quote(cursor,safe="")

import json

import pytest
from conftest import sign_in

from ipx.config import Config
from ipx.errors import IpxError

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
    recipe.write_text("recipe_version: 1\n", encoding="utf-8")
    options = (MODEL, "--runtime", "ipxml", "--recipe", str(recipe), "--artifact", "model.onnx",
               "--artifact", "tokenizer.json", "--vcpus", "4", "--ram-gib", "8", "--keep-alive", "0")
    ipx.fake.route("POST", f"{ORG}/compatibility", body={"compatible": True})
    ipx.fake.route("POST", ORG, body={"id": BOX_ID, "phase": "queued"})
    ipx.fake.route("DELETE", f"{ORG}/{BOX_ID}", body={"id": BOX_ID, "deletion_requested": True})

    assert ipx("-O", "acme", "spark", "compatibility", *options).exit_code == 0
    with pytest.raises(IpxError, match="Needs confirmation"):
        ipx("-O", "acme", "spark", "create", *options)
    assert len(ipx.fake.calls) == 1
    result = ipx("-O", "acme", "--yes", "--json", "spark", "create", *options)
    assert json.loads(result.output) == {"id": BOX_ID, "phase": "queued"}
    assert ipx.fake.last(ORG)["json"] == ipx.fake.last(f"{ORG}/compatibility")["json"] == {
        "model_id": MODEL, "runtime": "ipxml", "vcpus": 4, "ram_gib": 8, "keep_alive_seconds": 0,
        "recipe_source": "recipe_version: 1\n", "recipe_format": "yaml", "recipe_files": ["model.onnx", "tokenizer.json"],
    }

    with pytest.raises(IpxError, match="Needs confirmation"):
        ipx("-O", "acme", "spark", "delete", BOX_ID)
    assert len(ipx.fake.calls) == 2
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
    ("compatibility", MODEL, "--runtime", "ipxml"),
])
def test_invalid_input_is_rejected_before_api_calls(ipx, args):
    sign_in(ipx)
    assert ipx("spark", *args).exit_code == 2
    assert not ipx.fake.calls

import json

from ipx.config import Config


def test_login_uses_the_base_url_option(ipx, monkeypatch):
    monkeypatch.setenv("IPX_BASE_URL", "http://127.0.0.1:1")  # must lose to the option
    ipx.fake.route("GET", "/v1/me", body={"identity": {"email": "a@b.c"}})
    r = ipx("--base-url", ipx.fake.url, "auth", "login", "--api-key", "ipa_live_x")
    assert r.exit_code == 0, r.output
    assert ipx.fake.last("/v1/me")["headers"]["authorization"] == "Bearer ipa_live_x"


def test_option_is_shown_but_not_saved(ipx, monkeypatch):
    monkeypatch.delenv("IPX_BASE_URL")
    out = json.loads(ipx("--json", "--base-url", ipx.fake.url, "config", "list").output)
    assert out["base_url"] == ipx.fake.url
    ipx("--base-url", ipx.fake.url, "config", "set", "output_dir", "x")
    assert Config().base_url != ipx.fake.url

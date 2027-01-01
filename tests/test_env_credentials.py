import pytest

from ipx.config import Config, Credentials
from ipx.errors import ApiError
from ipx.http import Transport


@pytest.fixture
def creds(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_HOME", str(tmp_path))
    for name in ("IPX_API_KEY", "IPX_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    c = Credentials()
    c.data = {"auth_type": "jwt", "access_token": "stored", "refresh_token": "r", "expires_at": 1}
    return c


def attempts(monkeypatch, creds):
    refreshed, calls = [], []

    def reject(*a, **k):
        calls.append(k["headers"]["Authorization"])
        raise ApiError(401, "no")

    monkeypatch.setattr("ipx.http.raw_request", reject)
    t = Transport(Config(), creds, refresher=lambda cfg, c: refreshed.append(1) or True)
    with pytest.raises(ApiError):
        t.get("/v1/me")
    return refreshed, calls


@pytest.mark.parametrize("name", ["IPX_API_KEY", "IPX_TOKEN"])
def test_environment_credential_never_touches_the_stored_login(monkeypatch, creds, name):
    monkeypatch.setenv(name, "from-env")
    refreshed, calls = attempts(monkeypatch, creds)
    assert refreshed == [] and calls == ["Bearer from-env"]


def test_stored_login_still_refreshes(monkeypatch, creds):
    refreshed, calls = attempts(monkeypatch, creds)
    assert refreshed and calls == ["Bearer stored"] * 2

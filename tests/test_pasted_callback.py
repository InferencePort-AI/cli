import pytest

from ipx.auth import parse_callback
from ipx.errors import IpxError


@pytest.mark.parametrize("field", ["expires_at", "expires_in"])
@pytest.mark.parametrize("value", ["36…", "nan", "inf"])
def test_damaged_expiry_is_a_clear_error(field, value):
    with pytest.raises(IpxError, match="damaged"):
        parse_callback(f"https://x/cb#access_token=a&{field}={value}")


def test_valid_address_still_parses():
    assert parse_callback("https://x/cb#access_token=a&refresh_token=r&expires_at=99")["expires_at"] == 99.0


def test_browser_page_does_not_claim_success_for_a_failed_sign_in(home):
    import threading
    import urllib.error
    import urllib.parse
    import urllib.request

    from ipx import auth
    from ipx.config import Config

    seen = {}

    def build(redirect_to):
        seen["rd"] = urllib.parse.parse_qs(urllib.parse.urlparse(redirect_to).query)["rd"][0]
        return "https://idp.example/authorize"

    def browser(_url):
        page = urllib.request.urlopen(seen["rd"], timeout=5).read().decode()
        token = seen["rd"].replace("/callback", "/token?n=" + page.split("/token?n=")[1].split("'")[0])
        try:
            urllib.request.urlopen(token, data=b"error=access_denied&error_description=Denied", timeout=5)
        except urllib.error.HTTPError as e:
            seen["status"] = e.code

    threads = []

    def start(url):
        threads.append(threading.Thread(target=browser, args=(url,), daemon=True))
        threads[0].start()

    with pytest.raises(IpxError, match="Denied"):
        auth.browser_login(Config(), build, open_browser=False, on_url=start, timeout=10)
    threads[0].join(5)
    assert seen["status"] == 400

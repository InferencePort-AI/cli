import pytest

from ipx.auth import parse_callback
from ipx.errors import IpxError


@pytest.mark.parametrize("field", ["expires_at", "expires_in"])
def test_damaged_expiry_is_a_clear_error(field):
    with pytest.raises(IpxError, match="damaged"):
        parse_callback(f"https://x/cb#access_token=a&{field}=36…")


def test_valid_address_still_parses():
    assert parse_callback("https://x/cb#access_token=a&refresh_token=r&expires_at=99")["expires_at"] == 99.0

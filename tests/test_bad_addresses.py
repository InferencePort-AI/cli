import pytest

from ipx.errors import IpxError
from ipx.http import raw_request


@pytest.mark.parametrize("host", ["a" * 70 + ".com", "a..b"])
def test_impossible_host_name(host):
    with pytest.raises(IpxError, match="Not a valid web address"):
        raw_request("GET", f"http://{host}/v1/me", timeout=2)


@pytest.mark.parametrize("key", ["se\ncret", "ключ"])
def test_unsendable_key_is_explained_but_not_shown(ipx, key):
    with pytest.raises(IpxError, match="cannot be sent") as caught:
        raw_request("GET", ipx.fake.url + "/v1/me", headers={"Authorization": f"Bearer {key}"}, timeout=2)
    assert key not in caught.value.message and "Bearer" not in caught.value.message

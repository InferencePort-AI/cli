import pytest
from conftest import Fake, sign_in

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16
PRIVATE = ("authorization", "x-client-id", "x-inferenceport-org")


@pytest.fixture
def cdn():
    f = Fake()
    yield f
    f.close()


def test_image_links_on_another_host_get_no_account_headers(ipx, cdn, tmp_path):
    sign_in(ipx)
    cdn.route("GET", "/a.png", body=PNG)
    ipx.fake.route("POST", "/v1/images/generations", body={"data": [{"url": cdn.url + "/a.png"}]})
    r = ipx("-O", "acme", "p2g", "image", "a cat", "-o", str(tmp_path / "a.png"))
    assert r.exit_code == 0, r.output
    assert (tmp_path / "a.png").read_bytes() == PNG
    headers = cdn.last("/a.png")["headers"]
    assert not [h for h in PRIVATE if h in headers]
    assert all(h in ipx.fake.last("/v1/images/generations")["headers"] for h in PRIVATE)


def test_public_routes_on_the_api_keep_the_client_id(ipx):
    ipx.fake.route("GET", "/status", body={"state": "ok"})
    ipx("status")
    assert "x-client-id" in ipx.fake.last("/status")["headers"]

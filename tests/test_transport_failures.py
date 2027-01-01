import socket
import threading

import pytest

from ipx.errors import ApiError, IpxError
from ipx.http import raw_request


@pytest.fixture
def serve():
    """Answer one connection with raw bytes, then hang up."""
    sockets = []

    def start(answer):
        s = socket.create_server(("127.0.0.1", 0))
        sockets.append(s)

        def run():
            conn, _ = s.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(answer)

        threading.Thread(target=run, daemon=True).start()
        return f"http://127.0.0.1:{s.getsockname()[1]}/x"

    yield start
    for s in sockets:
        s.close()


def test_garbage_instead_of_http(serve):
    with pytest.raises(IpxError, match="failed"):
        raw_request("GET", serve(b"not http at all\r\n\r\n"))


def test_error_whose_body_is_cut_off_keeps_its_status(serve):
    with pytest.raises(ApiError) as e:
        raw_request("GET", serve(b"HTTP/1.1 402 Payment Required\r\nContent-Length: 500\r\n\r\n{"))
    assert e.value.status == 402 and "p2g balance" in e.value.hint


@pytest.mark.parametrize("url", ["api.example.com/v1/me", ""])
def test_address_without_a_scheme(url):
    with pytest.raises(IpxError, match="valid web address"):
        raw_request("GET", url)

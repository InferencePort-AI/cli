import os

import pytest

from ipx.config import Config, Credentials
from ipx.errors import IpxError
from ipx.http import StreamResponse, Transport


class Raw:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.closed = False

    def read(self, size):
        if not self.chunks:
            return b""
        chunk = self.chunks.pop(0)
        if isinstance(chunk, BaseException):
            raise chunk
        return chunk

    def close(self):
        self.closed = True


@pytest.fixture
def download(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_HOME", str(tmp_path / "home"))
    dest = tmp_path / "out" / "clip.mp4"
    dest.parent.mkdir()

    def run(chunks, length=None):
        raw = Raw(chunks)
        t = Transport(Config(), Credentials())
        headers = {} if length is None else {"content-length": length}
        monkeypatch.setattr(t, "request", lambda *a, **k: StreamResponse(raw, 200, headers))
        try:
            return t.download("/v1/videos/v/content", str(dest))
        finally:
            assert raw.closed
            assert [p for p in os.listdir(dest.parent) if p != dest.name] == []

    run.dest = dest
    return run


@pytest.mark.parametrize("length", ["6", None, "nonsense", "-1"])
def test_success_replaces_the_existing_file(download, length):
    download.dest.write_bytes(b"old")
    assert download([b"abc", b"def"], length) == 6
    assert download.dest.read_bytes() == b"abcdef"


@pytest.mark.parametrize("chunks,length", [
    ([b"abc"], "6"),
    ([b"abcdefgh"], "6"),
    ([b"abc", ConnectionResetError("gone")], "6"),
])
def test_failure_keeps_the_existing_file(download, chunks, length):
    download.dest.write_bytes(b"old")
    with pytest.raises(IpxError):
        download(chunks, length)
    assert download.dest.read_bytes() == b"old"


def test_interrupt_keeps_the_existing_file(download):
    download.dest.write_bytes(b"old")
    with pytest.raises(KeyboardInterrupt):
        download([b"abc", KeyboardInterrupt()], "6")
    assert download.dest.read_bytes() == b"old"


def test_replace_failure_is_a_clean_error(download, monkeypatch):
    def fail(*a):
        raise PermissionError("locked")

    monkeypatch.setattr("ipx.http.replace_file", fail)
    with pytest.raises(IpxError, match="Could not save"):
        download([b"abc"], "3")
    assert not download.dest.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_replaced_file_keeps_its_permissions(download):
    download.dest.write_bytes(b"old")
    download.dest.chmod(0o600)
    download([b"abc"], "3")
    assert download.dest.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_download_writes_through_a_symlink(download, tmp_path):
    target = tmp_path / "real.mp4"
    target.write_bytes(b"old")
    download.dest.symlink_to(target)
    download([b"abc"], "3")
    assert download.dest.is_symlink() and target.read_bytes() == b"abc"

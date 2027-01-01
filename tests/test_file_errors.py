import pytest
from conftest import sign_in

from ipx import cli


@pytest.fixture
def main(ipx, monkeypatch, capsys):
    sign_in(ipx)
    monkeypatch.setattr(cli, "_register", lambda: None)

    def run(*argv):
        with pytest.raises(SystemExit) as e:
            cli.main(list(argv))
        return e.value.code, capsys.readouterr().err

    return run


def test_missing_file(main, tmp_path):
    code, err = main("api", "POST", "/v1/x", "-d", f"@{tmp_path / 'nope.json'}")
    assert code == 1 and "nope.json" in err.replace("\n", "") and "Traceback" not in err


def test_binary_file(main, tmp_path):
    (tmp_path / "b.json").write_bytes(b"\xff\xfe\x00")
    code, err = main("api", "POST", "/v1/x", "-d", f"@{tmp_path / 'b.json'}")
    assert code == 1 and "not UTF-8" in err

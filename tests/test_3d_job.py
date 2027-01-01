import base64

import click
from conftest import sign_in


def test_job_is_fetched_without_the_image(ipx, tmp_path):
    sign_in(ipx)
    glb = b"glTF" + b"0" * 32
    ipx.fake.route("GET", "/v1/3d/jobs/j1", body={
        "status": "completed", "data": [{"model_glb_b64_bytes": base64.b64encode(glb).decode()}]})
    r = ipx("p2g", "3d", "--job", "j1", "-o", str(tmp_path / "chair.glb"))
    assert r.exit_code == 0, r.output
    assert (tmp_path / "chair.glb").read_bytes() == glb


def test_new_job_still_needs_an_image(ipx):
    sign_in(ipx)
    try:
        r = ipx("p2g", "3d")
    except click.UsageError as e:
        assert "--image" in e.format_message()
    else:
        assert r.exit_code == 2 and "--image" in r.output
    assert ipx.fake.calls == []

import json

import pytest
from conftest import sign_in

from ipx.errors import ApiError


def test_workspace_alias_crud(ipx):
    sign_in(ipx)
    path = "/v1/model-aliases/item"
    value = {"name": "production", "model": "production", "target_model": "lightning"}
    ipx.fake.route("GET", "/v1/model-aliases", body={"aliases": [value], "targets": []})
    ipx.fake.route("GET", path, body=value)
    ipx.fake.route("POST", path, status=201, body=value)
    ipx.fake.route("PUT", path, body=value)
    ipx.fake.route("DELETE", path, body=value)
    assert json.loads(ipx("--json", "p2g", "alias", "list").output) == [value]
    assert json.loads(ipx("--json", "model", "alias", "show", "production").output) == value
    assert json.loads(ipx("--json", "p2g", "alias", "create", "production", "lightning").output) == value
    assert json.loads(ipx("--json", "p2g", "alias", "update", "production", "lightning").output) == value
    assert json.loads(ipx("--json", "--yes", "p2g", "alias", "delete", "production").output) == value

def test_missing_alias_feature_is_error(ipx):
    sign_in(ipx)
    ipx.fake.route("GET", "/v1/model-aliases", status=404, body={"detail": "Not Found"})
    with pytest.raises(ApiError) as exc:
        ipx("p2g", "alias", "list")
    assert exc.value.status == 404


def test_alias_name_encoding():
    from ipx.commands.model_aliases import alias_path

    assert alias_path('Team/Production.v2') == '/v1/model-aliases/item?name=Team%2FProduction.v2'
    assert alias_path('available') == '/v1/model-aliases/item?name=available'

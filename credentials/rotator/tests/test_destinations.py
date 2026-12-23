from pathlib import Path

import pytest

from rotator import destinations, inventory
from rotator.destinations import DestinationError, EnvFile


def test_factories_build_adapters_from_inventory(tmp_path):
    d = inventory.Destination(type="envfile", path=tmp_path / ".env", var="T")
    s = inventory.Vault(type="bitwarden", item="i", field="api")
    assert isinstance(destinations.for_destination(d), EnvFile)
    assert destinations.for_vault(s).field == "api"


def test_paths_expand_variables_and_home_when_used(tmp_path):
    env = {"PROJECTS": "/work/p", "HOME": "/home/me"}
    expand = destinations.expand_path
    assert expand(Path("${PROJECTS}/a/.env"), env) == Path("/work/p/a/.env")
    assert expand(Path("$PROJECTS/a/.env"), env) == Path("/work/p/a/.env")
    assert expand(Path("/plain/.env"), env) == Path("/plain/.env")


def test_home_is_expanded(monkeypatch):
    monkeypatch.setenv("HOME", "/home/me")
    assert destinations.expand_path(Path("~/x/.env"), {}) == Path("/home/me/x/.env")


def test_an_unset_variable_is_an_error_naming_it_not_an_empty_string():
    with pytest.raises(DestinationError, match="PROJECTS is not set"):
        destinations.expand_path(Path("${PROJECTS}/a/.env"), {})


def test_for_destination_expands_the_path(tmp_path):
    dest = inventory.Destination(type="envfile", path=Path("${D}/.env"), var="V")
    adapter = destinations.for_destination(dest, {"D": str(tmp_path)})
    assert adapter.path == (tmp_path / ".env").resolve()

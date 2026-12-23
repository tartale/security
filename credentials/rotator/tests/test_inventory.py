from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from conftest import app
from rotator import inventory

EXAMPLE = Path(__file__).parent.parent / "inventory.example.yaml"


def valid() -> dict:
    return yaml.safe_load(EXAMPLE.read_text())["credentials"][0]


def write(tmp_path: Path, *credentials: dict) -> Path:
    path = tmp_path / "inventory.yaml"
    path.write_text(
        yaml.safe_dump({"vault": {"type": "bitwarden"}, "credentials": list(credentials)})
    )
    return path


def test_example_inventory_loads():
    credentials = inventory.load(EXAMPLE)
    assert [c.id for c in credentials] == [
        "cloudflare-dns-edit",
        "jira-dc-personal",
        "github-fine-grained-ci",
        "runpod-main",
    ]
    assert credentials[0].vault.field == "password"
    assert credentials[0].destinations[0].path == Path("~/projects/example/.envrc")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"mode": "manual"}, "mode"),
        ({"provider": "nope"}, "provider"),
        ({"rotate_every_days": 0}, "rotate_every_days"),
        ({"rotate_every_days": True}, "rotate_every_days"),
        ({"destinations": []}, "destinations"),
        ({"password": "hunter2"}, "unknown field password"),
        ({"vault": {}}, "missing item"),
        ({"destinations": [{"type": "envfile", "path": "x"}]}, "missing var"),
    ],
)
def test_invalid_credential_names_the_problem(tmp_path, change, message):
    path = write(tmp_path, {**valid(), **change})
    with pytest.raises(inventory.InventoryError, match=message):
        inventory.load(path)


def test_duplicate_ids_rejected(tmp_path):
    path = write(tmp_path, valid(), valid())
    with pytest.raises(inventory.InventoryError, match="duplicate credential id"):
        inventory.load(path)


def test_missing_file_and_bad_yaml(tmp_path):
    with pytest.raises(inventory.InventoryError):
        inventory.load(tmp_path / "absent.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("credentials: [")
    with pytest.raises(inventory.InventoryError, match="invalid YAML"):
        inventory.load(bad)


def test_check_command(tmp_path):
    runner = CliRunner()
    ok = runner.invoke(app, ["rotate", "--check", "--inventory", str(EXAMPLE)])
    assert ok.exit_code == 0
    assert "4 credentials ok" in ok.output
    bad = runner.invoke(
        app, ["rotate", "--check", "--inventory", str(write(tmp_path, {"id": "x"}))]
    )
    assert bad.exit_code == 1


def config_with_provider(**credential):
    return {
        "vault": {"type": "bitwarden"},
        "providers": [
            {"id": "jira", "type": "jira-data-center", "settings": {"base_url": "https://j"}}
        ],
        "credentials": [{**valid(), "provider": "jira", "provider_ref": {}, **credential}],
    }


def test_credential_inherits_settings_from_its_named_provider():
    [credential] = inventory.validate(config_with_provider(), "test")
    assert credential.provider == "jira-data-center"
    assert credential.provider_ref == {"base_url": "https://j"}


def test_credential_settings_override_the_provider_s():
    config = config_with_provider(provider_ref={"base_url": "https://other"})
    [credential] = inventory.validate(config, "test")
    assert credential.provider_ref == {"base_url": "https://other"}


@pytest.mark.parametrize(
    ("providers", "message"),
    [
        ([{"id": "a", "type": "runpod"}, {"id": "a", "type": "runpod"}], "duplicate provider id a"),
        ([{"id": "github", "type": "runpod"}], "is a provider type"),
        ([{"id": "a", "type": "nope"}], "type"),
        ([{"id": "a", "type": "runpod", "settings": []}], "settings"),
    ],
)
def test_bad_provider_entries_are_rejected(providers, message):
    with pytest.raises(inventory.InventoryError, match=message):
        inventory.validate({"providers": providers, "credentials": []}, "test")


def test_credentials_need_a_configured_vault():
    config = {"credentials": [valid()]}
    with pytest.raises(inventory.InventoryError, match="no vault configured"):
        inventory.validate(config, "test")


def test_vault_type_must_be_supported():
    with pytest.raises(inventory.InventoryError, match="vault.type"):
        inventory.validate({"vault": {"type": "keepass"}, "credentials": []}, "test")


def test_a_credential_takes_its_vault_type_from_the_config():
    config = {"vault": {"type": "bitwarden"}, "credentials": [valid()]}
    [credential] = inventory.validate(config, "test")
    assert credential.vault.type == "bitwarden"


def test_a_credential_cannot_choose_its_own_vault_type():
    entry = {**valid(), "vault": {"type": "bitwarden", "item": "i"}}
    config = {"vault": {"type": "bitwarden"}, "credentials": [entry]}
    with pytest.raises(inventory.InventoryError, match="unknown field type"):
        inventory.validate(config, "test")

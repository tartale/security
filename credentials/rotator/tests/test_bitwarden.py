import json
import os
from pathlib import Path

import pytest

from conftest import ITEM
from rotator import destinations
from rotator.destinations import Bitwarden, DestinationError, bitwarden


def stored(db: Path) -> dict:
    return json.loads(db.read_text())[0]


def test_writes_login_password_without_argv_leak(vault, tmp_path):
    Bitwarden("Cloudflare DNS token").write("new-secret")
    item = stored(vault)
    assert item["login"] == {"username": "me", "password": "new-secret"}
    assert item["fields"] == ITEM["fields"]
    assert "new-secret" not in (tmp_path / "argv.log").read_text()


def test_writes_existing_custom_field(vault):
    item = dict(ITEM, fields=[{"name": "api", "value": "old", "type": 1}])
    vault.write_text(json.dumps([item]))
    Bitwarden("Cloudflare DNS token", "api").write("new")
    assert stored(vault)["fields"] == [{"name": "api", "value": "new", "type": 1}]
    assert stored(vault)["login"]["password"] == "old-secret"


def test_adds_missing_custom_field_as_hidden(vault):
    Bitwarden("Cloudflare DNS token", "api").write("new")
    assert stored(vault)["fields"][-1] == {
        "name": "api",
        "value": "new",
        "type": 1,
        "linkedId": None,
    }


def test_restore_puts_back_previous_item(vault):
    adapter = Bitwarden("Cloudflare DNS token")
    backup = adapter.read_current()
    adapter.write("new-secret")
    adapter.restore(backup)
    assert stored(vault) == ITEM


def test_backup_repr_hides_item(vault):
    assert "old-secret" not in repr(Bitwarden("Cloudflare DNS token").read_current())


def test_a_missing_item_is_created_as_a_login(vault, tmp_path):
    Bitwarden("new item").write("fresh-secret")
    created = json.loads(vault.read_text())[-1]
    assert (created["type"], created["name"]) == (1, "new item")
    assert created["login"]["password"] == "fresh-secret"
    assert "fresh-secret" not in (tmp_path / "argv.log").read_text()
    assert len(json.loads(vault.read_text())) == 2


def test_a_missing_item_with_a_custom_field_keeps_the_secret_in_that_field(vault):
    Bitwarden("new item", "api").write("fresh-secret")
    created = json.loads(vault.read_text())[-1]
    assert created["login"]["password"] is None
    assert created["fields"] == [
        {"name": "api", "value": "fresh-secret", "type": 1, "linkedId": None}
    ]


def test_restoring_a_created_item_deletes_it(vault):
    adapter = Bitwarden("new item")
    backup = adapter.read_current()
    assert backup.item is None
    adapter.write("fresh-secret")
    adapter.restore(backup)
    assert json.loads(vault.read_text()) == [ITEM]


def test_restoring_when_nothing_was_created_does_nothing(vault):
    adapter = Bitwarden("new item")
    adapter.restore(adapter.read_current())
    assert json.loads(vault.read_text()) == [ITEM]


def test_other_bw_errors_are_not_mistaken_for_a_missing_item(vault, monkeypatch):
    monkeypatch.setenv("FAKE_BW_PASSWORD", "x")
    monkeypatch.delenv("BW_SESSION")
    with pytest.raises(DestinationError, match="BW_SESSION"):
        Bitwarden("new item").write("x")
    assert json.loads(vault.read_text()) == [ITEM]


def test_current_secret_reads_the_login_password_or_the_custom_field(vault):
    assert Bitwarden("Cloudflare DNS token").current_secret() == "old-secret"
    item = dict(ITEM, fields=[{"name": "api", "value": "from-field", "type": 1}])
    vault.write_text(json.dumps([item]))
    assert Bitwarden("Cloudflare DNS token", "api").current_secret() == "from-field"
    assert Bitwarden("Cloudflare DNS token", "other").current_secret() is None
    assert Bitwarden("no such item").current_secret() is None


def test_requires_session(vault, monkeypatch):
    monkeypatch.delenv("BW_SESSION")
    with pytest.raises(DestinationError, match="BW_SESSION"):
        Bitwarden("Cloudflare DNS token").read_current()


def test_requires_bw_binary(vault, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(DestinationError, match="is not installed"):
        Bitwarden("Cloudflare DNS token").read_current()


def which_only(monkeypatch, *tools):
    monkeypatch.setattr(
        bitwarden.shutil, "which", lambda tool: f"/usr/bin/{tool}" if tool in tools else None
    )


def test_missing_bw_message_offers_each_installed_installer_on_its_own_line(monkeypatch):
    which_only(monkeypatch, "brew", "npm")
    lines = bitwarden.missing_message().splitlines()
    assert lines[-2:] == ["brew install bitwarden-cli", "npm install -g @bitwarden/cli"]
    assert "Install it with either:" in lines


def test_missing_bw_message_with_one_installer_shows_only_that_command(monkeypatch):
    which_only(monkeypatch, "npm")
    message = bitwarden.missing_message()
    assert message.splitlines()[-1] == "npm install -g @bitwarden/cli"
    assert "brew" not in message


def test_missing_bw_message_without_any_installer_says_to_install_one_first(monkeypatch):
    which_only(monkeypatch)
    message = bitwarden.missing_message()
    assert "install one of them first" in message
    assert "brew install bitwarden-cli" in message
    assert "npm install -g @bitwarden/cli" in message


def test_item_without_login_cannot_hold_password(vault):
    vault.write_text(json.dumps([{"id": "abc-123", "name": "Cloudflare DNS token"}]))
    with pytest.raises(DestinationError, match="no login"):
        Bitwarden("Cloudflare DNS token").write("x")


def test_ensure_session_keeps_an_existing_session(vault):
    destinations.ensure_session(lambda prompt: pytest.fail("should not prompt"))


def test_ensure_session_unlocks_with_a_hidden_prompt_and_exports_the_session(
    vault, monkeypatch, tmp_path
):
    monkeypatch.delenv("BW_SESSION")
    prompts = []

    def read(prompt):
        prompts.append(prompt)
        return "correct-horse"

    destinations.ensure_session(read)
    assert os.environ["BW_SESSION"] == "session-key-from-unlock"
    assert "hidden" in prompts[0]
    assert "correct-horse" not in (tmp_path / "argv.log").read_text()
    monkeypatch.delenv("BW_SESSION")


def test_ensure_session_wrong_password(vault, monkeypatch):
    monkeypatch.delenv("BW_SESSION")
    with pytest.raises(DestinationError, match="Invalid master password") as e:
        destinations.ensure_session(lambda prompt: "wrong-password")
    assert "wrong-password" not in str(e.value)
    assert "BW_SESSION" not in os.environ


def test_ensure_session_requires_a_prior_login(vault, monkeypatch):
    monkeypatch.delenv("BW_SESSION")
    monkeypatch.setenv("FAKE_BW_STATUS", "unauthenticated")
    with pytest.raises(DestinationError, match="bw login --apikey"):
        destinations.ensure_session(lambda prompt: pytest.fail("should not prompt"))

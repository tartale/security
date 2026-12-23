import json

import httpx
import respx
import typer
import yaml
from typer.testing import CliRunner

from conftest import ITEM, app
from rotator.cli import TerminalPrompter

API = "https://api.cloudflare.com/client/v4"
TOKEN_ID = "ed17574386854bf78a67040be0a770b0"
runner = CliRunner()


def inventory_file(tmp_path, env_path):
    path = tmp_path / "inventory.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "vault": {"type": "bitwarden"},
                "credentials": [
                    {
                        "id": "cf",
                        "provider": "cloudflare",
                        "mode": "auto",
                        "provider_ref": {"token_id": TOKEN_ID},
                        "vault": {"item": ITEM["name"]},
                        "destinations": [{"type": "envfile", "path": str(env_path), "var": "CF"}],
                        "rotate_every_days": 90,
                    }
                ],
            }
        )
    )
    return path


def ok(result):
    return httpx.Response(200, json={"success": True, "errors": [], "result": result})


@respx.mock
def test_rotate_end_to_end_with_real_adapters(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ROTATOR_TOKEN", "manager")
    env = tmp_path / ".envrc"
    env.write_text("export CF=old\nOTHER=1\n")
    respx.put(f"{API}/user/tokens/{TOKEN_ID}/value").mock(return_value=ok("rolled-secret"))
    respx.get(f"{API}/user/tokens/verify").mock(
        return_value=ok({"id": TOKEN_ID, "status": "active"})
    )
    result = runner.invoke(
        app, ["rotate", "cf", "--yes", "--inventory", str(inventory_file(tmp_path, env))]
    )
    assert result.exit_code == 0, result.output
    assert env.read_text() == "export CF=rolled-secret\nOTHER=1\n"
    assert json.loads(vault.read_text())[0]["login"]["password"] == "rolled-secret"
    assert "rolled-secret" not in result.output
    assert "cf rotated" in result.output
    audit = (tmp_path / "audit.log").read_text()
    assert '"step": "rotated"' in audit
    assert "rolled-secret" not in audit


@respx.mock
def test_failed_verification_leaves_everything_untouched(vault, tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ROTATOR_TOKEN", "manager")
    env = tmp_path / ".env"
    env.write_text("CF=old\n")
    respx.put(f"{API}/user/tokens/{TOKEN_ID}/value").mock(return_value=ok("rolled-secret"))
    respx.get(f"{API}/user/tokens/verify").mock(
        return_value=ok({"id": TOKEN_ID, "status": "disabled"})
    )
    result = runner.invoke(
        app, ["rotate", "cf", "--yes", "--inventory", str(inventory_file(tmp_path, env))]
    )
    assert result.exit_code == 1
    assert env.read_text() == "CF=old\n"
    assert "rolled-secret" not in result.output
    audit = (tmp_path / "audit.log").read_text()
    assert '"step": "failed"' in audit
    assert '"step": "rotated"' not in audit


@respx.mock
def test_dry_run_prints_the_plan_and_calls_nothing(tmp_path):
    result = runner.invoke(
        app,
        [
            "rotate",
            "cf",
            "--dry-run",
            "--inventory",
            str(inventory_file(tmp_path, tmp_path / ".env")),
        ],
        env={"CLOUDFLARE_ROTATOR_TOKEN": "manager"},
    )
    assert result.exit_code == 0, result.output
    assert "1. create new credential" in result.output
    assert "write to bitwarden Cloudflare DNS token" in result.output
    assert not respx.calls


def test_unknown_credential_id(tmp_path):
    result = runner.invoke(
        app, ["rotate", "nope", "--inventory", str(inventory_file(tmp_path, tmp_path / ".env"))]
    )
    assert result.exit_code == 1
    assert "no credential nope" in result.output


def test_missing_manager_token_is_a_clean_error(tmp_path):
    result = runner.invoke(
        app,
        [
            "rotate",
            "cf",
            "--dry-run",
            "--inventory",
            str(inventory_file(tmp_path, tmp_path / ".env")),
        ],
        env={"CLOUDFLARE_ROTATOR_TOKEN": ""},
    )
    assert result.exit_code == 1
    assert "CLOUDFLARE_ROTATOR_TOKEN is not set" in result.output


@respx.mock
def test_rotate_unlocks_the_vault_with_a_hidden_prompt(vault, tmp_path, monkeypatch):
    monkeypatch.delenv("BW_SESSION")
    monkeypatch.setenv("CLOUDFLARE_ROTATOR_TOKEN", "manager")
    prompts = []
    monkeypatch.setattr("getpass.getpass", lambda prompt: prompts.append(prompt) or "correct-horse")
    env = tmp_path / ".env"
    respx.put(f"{API}/user/tokens/{TOKEN_ID}/value").mock(return_value=ok("rolled-secret"))
    respx.get(f"{API}/user/tokens/verify").mock(
        return_value=ok({"id": TOKEN_ID, "status": "active"})
    )
    path = inventory_file(tmp_path, env)
    result = runner.invoke(app, ["rotate", "cf", "--yes", "--inventory", str(path)])
    assert result.exit_code == 0, result.output
    assert len(prompts) == 1
    assert json.loads(vault.read_text())[0]["login"]["password"] == "rolled-secret"
    monkeypatch.delenv("BW_SESSION")


def test_rotate_stops_cleanly_when_the_vault_cannot_be_unlocked(vault, tmp_path, monkeypatch):
    monkeypatch.delenv("BW_SESSION")
    monkeypatch.setenv("CLOUDFLARE_ROTATOR_TOKEN", "manager")
    monkeypatch.setattr("getpass.getpass", lambda prompt: "wrong")
    path = inventory_file(tmp_path, tmp_path / ".env")
    result = runner.invoke(app, ["rotate", "cf", "--yes", "--inventory", str(path)])
    assert result.exit_code == 1
    assert "Invalid master password" in result.output


def test_rotate_requires_exactly_one_of_id_check_or_due(tmp_path):
    path = inventory_file(tmp_path, tmp_path / ".envrc")
    for args in ([], ["cf", "--check"], ["--check", "--due"]):
        result = runner.invoke(app, ["rotate", *args, "--inventory", str(path)])
        assert result.exit_code == 2, args
        assert "exactly one" in result.output


def stub_cloudflare(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ROTATOR_TOKEN", "manager")
    respx.put(f"{API}/user/tokens/{TOKEN_ID}/value").mock(return_value=ok("rolled-secret"))
    respx.get(f"{API}/user/tokens/verify").mock(
        return_value=ok({"id": TOKEN_ID, "status": "active"})
    )


@respx.mock
def test_rotation_saves_the_old_values_and_restore_puts_them_back(vault, tmp_path, monkeypatch):
    stub_cloudflare(monkeypatch)
    env = tmp_path / ".envrc"
    env.write_text("export CF=old\n")
    path = str(inventory_file(tmp_path, env))
    rotated = runner.invoke(app, ["rotate", "cf", "--yes", "--inventory", path])
    assert rotated.exit_code == 0, rotated.output
    [saved] = list((tmp_path / "backups").glob("cf-*.json"))
    assert "old-secret" in saved.read_text()
    assert "old-secret" not in rotated.output
    assert f"backup: {saved}" in rotated.output

    restored = runner.invoke(app, ["rotate", "cf", "--restore", "--yes", "--inventory", path])
    assert restored.exit_code == 0, restored.output
    assert env.read_text() == "export CF=old\n"
    assert json.loads(vault.read_text())[0]["login"]["password"] == "old-secret"
    assert "old-secret" not in restored.output
    assert "cf restored" in restored.output
    assert saved.exists()


def test_restore_without_a_backup_is_a_clean_error(vault, tmp_path):
    path = inventory_file(tmp_path, tmp_path / ".env")
    result = runner.invoke(app, ["rotate", "cf", "--restore", "--yes", "--inventory", str(path)])
    assert result.exit_code == 1
    assert "no backup of cf" in result.output


def test_restore_needs_a_credential_id(tmp_path):
    path = inventory_file(tmp_path, tmp_path / ".env")
    result = runner.invoke(app, ["rotate", "--check", "--restore", "--inventory", str(path)])
    assert result.exit_code == 2
    assert "--restore needs a credential ID" in result.output


def test_environment_variables_in_destination_paths_are_expanded_when_used(
    vault, tmp_path, monkeypatch
):
    monkeypatch.setenv("CLOUDFLARE_ROTATOR_TOKEN", "manager")
    monkeypatch.setenv("PROJ", str(tmp_path))
    path = str(inventory_file(tmp_path, "${PROJ}/.env"))
    checked = runner.invoke(app, ["rotate", "--check", "--inventory", path])
    assert checked.exit_code == 0, checked.output
    planned = runner.invoke(app, ["rotate", "cf", "--dry-run", "--inventory", path])
    assert planned.exit_code == 0, planned.output
    assert "${PROJ}/.env" in planned.output


def test_an_unset_variable_in_a_destination_path_stops_rotation_early(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ROTATOR_TOKEN", "manager")
    monkeypatch.delenv("PROJ", raising=False)
    path = str(inventory_file(tmp_path, "${PROJ}/.env"))
    assert runner.invoke(app, ["rotate", "--check", "--inventory", path]).exit_code == 0
    for extra in ([], ["--dry-run"]):
        result = runner.invoke(app, ["rotate", "cf", "--yes", *extra, "--inventory", path])
        assert result.exit_code == 1
        assert "PROJ is not set" in result.output


@respx.mock
def test_a_missing_bw_is_reported_before_anything_is_created(vault, tmp_path, monkeypatch):
    stub_cloudflare(monkeypatch)
    monkeypatch.setenv("PATH", "/nonexistent")
    path = inventory_file(tmp_path, tmp_path / ".env")
    result = runner.invoke(app, ["rotate", "cf", "--yes", "--inventory", str(path)])
    assert result.exit_code == 1
    assert "bw (the Bitwarden CLI) is not installed" in result.output
    commands = {"brew install bitwarden-cli", "npm install -g @bitwarden/cli"}
    assert commands & set(result.output.splitlines())
    assert not respx.calls


def test_urls_are_opened_in_a_browser_only_with_a_desktop(monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    result = runner.invoke(
        typer_app(lambda: TerminalPrompter(False).open_url("https://example.test/x")), []
    )
    assert opened == []
    assert "Open this URL in your browser" in result.output
    assert "\nhttps://example.test/x\n" in result.output

    monkeypatch.setenv("DISPLAY", ":0")
    runner.invoke(typer_app(lambda: TerminalPrompter(False).open_url("https://example.test/x")), [])
    assert opened == ["https://example.test/x"]


def typer_app(action):
    command = typer.Typer()
    command.command()(action)
    return command

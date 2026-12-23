import stat
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from conftest import app
from rotator import inventory, providers, wizard

runner = CliRunner()

VAULT = [""]  # accept the only vault type
CLOUDFLARE_PROVIDER = ["y", "cloudflare", "", "", "", "n"]
# provider, name, token id, vault item, where to hold it, env file, variable, more files, days, more
CLOUDFLARE_CREDENTIAL = ["y", "", "cf-main", "abc123", "", "", "~/x/.envrc", "CF", "n", "", "n"]


def run_init(path, monkeypatch, answers):
    monkeypatch.setenv("ROTATOR_INVENTORY", str(path))
    return runner.invoke(app, ["init"], input="\n".join(answers) + "\n")


def first_run(path, monkeypatch):
    return run_init(path, monkeypatch, VAULT + CLOUDFLARE_PROVIDER + CLOUDFLARE_CREDENTIAL)


def test_first_run_builds_a_valid_private_config(vault, tmp_path, monkeypatch):
    path = tmp_path / "credentials.yaml"
    result = first_run(path, monkeypatch)
    assert result.exit_code == 0, result.output
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    [credential] = inventory.load(path)
    assert (credential.id, credential.provider, credential.mode) == (
        "cf-main",
        "cloudflare",
        "auto",
    )
    assert credential.provider_ref == {
        "manager_token_env": "CLOUDFLARE_ROTATOR_TOKEN",
        "token_id": "abc123",
    }
    assert credential.vault == inventory.Vault(type="bitwarden", item="cf-main", field="password")
    assert credential.rotate_every_days == 90
    assert yaml.safe_load(path.read_text())["vault"] == {"type": "bitwarden"}


def test_the_vault_is_asked_once_and_kept(vault, tmp_path, monkeypatch):
    path = tmp_path / "credentials.yaml"
    first_run(path, monkeypatch)
    result = run_init(path, monkeypatch, ["n", "n"])
    assert result.exit_code == 0, result.output
    assert "Vault (where secrets are kept)" not in result.output


def test_a_missing_vault_tool_stops_setup_before_saving_anything(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    path = tmp_path / "credentials.yaml"
    result = run_init(path, monkeypatch, VAULT)
    assert result.exit_code == 1
    assert "bw (the Bitwarden CLI) is not installed" in result.output
    assert not path.exists()


def test_later_runs_keep_earlier_providers_and_credentials(vault, tmp_path, monkeypatch):
    path = tmp_path / "credentials.yaml"
    first_run(path, monkeypatch)
    second = ["y", "runpod", "", "n", "y", "runpod", "rp", "", "", "new", "~/x/.env", "RP"]
    result = run_init(path, monkeypatch, [*second, "n", "30", "n"])
    assert result.exit_code == 0, result.output
    assert "1 providers, 1 credentials kept" in result.output
    data = yaml.safe_load(path.read_text())
    assert [p["id"] for p in data["providers"]] == ["cloudflare", "runpod"]
    assert [c["id"] for c in data["credentials"]] == ["cf-main", "rp"]
    assert data["credentials"][1]["rotate_every_days"] == 30


def test_declining_everything_changes_nothing(vault, tmp_path, monkeypatch):
    path = tmp_path / "credentials.yaml"
    first_run(path, monkeypatch)
    before = path.read_text()
    result = run_init(path, monkeypatch, ["n", "n"])
    assert result.exit_code == 0, result.output
    assert path.read_text() == before


def test_taken_names_and_bad_numbers_are_asked_again(vault, tmp_path, monkeypatch):
    path = tmp_path / "credentials.yaml"
    first_run(path, monkeypatch)
    answers = ["n", "y", "", "cf-main", "cf-two", "abc", "", "", "~/x/.envrc", "CF", "n"]
    result = run_init(path, monkeypatch, [*answers, "soon", "0", "7", "n"])
    assert result.exit_code == 0, result.output
    assert "already used" in result.output
    assert result.output.count("enter a whole number") == 2
    assert [c.id for c in inventory.load(path)] == ["cf-main", "cf-two"]
    assert inventory.load(path)[1].rotate_every_days == 7


def test_an_invalid_existing_file_is_reported_and_left_alone(tmp_path, monkeypatch):
    path = tmp_path / "credentials.yaml"
    path.write_text("credentials: nope\n")
    result = run_init(path, monkeypatch, ["y"])
    assert result.exit_code == 1
    assert "credentials must be a list" in result.output
    assert path.read_text() == "credentials: nope\n"


def test_questions_inside_a_section_are_indented_under_it(vault, tmp_path, monkeypatch):
    result = first_run(tmp_path / "credentials.yaml", monkeypatch)
    lines = result.output.replace(": ", ":\n").splitlines()
    assert any(line == "Add a provider? [Y/n]:" for line in lines)
    assert any(line.startswith("  Provider type") for line in lines)
    assert any(line.startswith("  Name for this credential") for line in lines)
    assert any(line == "Add a credential? [Y/n]:" for line in lines)
    assert not any(line.startswith("Provider type") for line in lines)


def test_the_custom_field_defaults_to_the_credential_name(vault, tmp_path, monkeypatch):
    path = tmp_path / "credentials.yaml"
    answers = ["y", "", "cf-main", "abc123", "", "custom field", "", "~/x/.env", "CF", "n", "", "n"]
    result = run_init(path, monkeypatch, VAULT + CLOUDFLARE_PROVIDER + answers)
    assert result.exit_code == 0, result.output
    assert inventory.load(path)[0].vault.field == "cf-main"


def test_an_existing_env_file_can_be_picked_again(vault, tmp_path, monkeypatch):
    path = tmp_path / "credentials.yaml"
    first_run(path, monkeypatch)
    answers = ["n", "y", "", "cf-two", "abc", "", "", "~/x/.envrc", "CF2", "n", "", "n"]
    result = run_init(path, monkeypatch, answers)
    assert "Env file (~/x/.envrc, new)" in result.output
    assert [d.path for c in inventory.load(path) for d in c.destinations] == [
        Path("~/x/.envrc")
    ] * 2


@pytest.mark.parametrize("kind", sorted(wizard.SPECS))
def test_every_wizard_provider_builds_a_working_adapter(kind):
    spec = wizard.SPECS[kind]

    def required(fields):
        return {f.name: "x.example.com" for f in fields if f.required}

    credential = {
        "id": "c",
        "provider": "p",
        "mode": spec.mode,
        "vault": {"item": "i"},
        "destinations": [{"type": "envfile", "path": "~/.env", "var": "V"}],
        "rotate_every_days": 30,
        "provider_ref": required(spec.ref),
    }
    if spec.has_kind:
        credential["kind"] = wizard.GITHUB_KINDS[0]
    config = {
        "vault": {"type": "bitwarden"},
        "providers": [{"id": "p", "type": kind, "settings": required(spec.settings)}],
        "credentials": [credential],
    }
    env = {"CLOUDFLARE_ROTATOR_TOKEN": "t", "JIRA_ROTATOR_TOKEN": "t"}
    [loaded] = inventory.validate(config, "test")
    assert providers.for_credential(loaded, env).capability == spec.mode


class Question:
    def __init__(self, answer):
        self.answer = answer

    def ask(self):
        return self.answer


def terminal(monkeypatch, **answers):
    """Pretend to be on a terminal; `answers` map a questionary function to its replies."""
    asked = {name: [] for name in answers}

    def fake(name):
        def ask(prompt, **kwargs):
            asked[name].append((prompt, kwargs))
            return Question(answers[name].pop(0))

        return ask

    monkeypatch.setattr(wizard.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(wizard.sys.stdout, "isatty", lambda: True)
    for name in answers:
        monkeypatch.setattr(wizard.questionary, name, fake(name))
    return asked


def test_terminal_choices_use_an_arrow_key_list(monkeypatch):
    asked = terminal(monkeypatch, select=["classic"])
    assert wizard._choose("Token kind", ["fine-grained", "classic"], "fine-grained") == "classic"
    assert asked["select"] == [
        ("Token kind", {"choices": ["fine-grained", "classic"], "default": "fine-grained"})
    ]


def test_terminal_text_is_prefilled_and_editable(monkeypatch):
    asked = terminal(monkeypatch, text=["edited"])
    assert wizard._text("Name", "suggested") == "edited"
    assert asked["text"] == [("Name", {"default": "suggested"})]


def test_a_required_terminal_answer_cannot_be_empty(monkeypatch):
    asked = terminal(monkeypatch, text=["", "", "finally"])
    assert wizard._text("Name") == "finally"
    assert len(asked["text"]) == 3


def test_an_optional_terminal_answer_may_be_empty(monkeypatch):
    terminal(monkeypatch, text=[""])
    assert wizard._text("Account id", "") == ""


def test_terminal_yes_no_uses_the_default(monkeypatch):
    asked = terminal(monkeypatch, confirm=[True])
    assert wizard._confirm("Add a provider?", False) is True
    assert asked["confirm"] == [("Add a provider?", {"default": False})]


@pytest.mark.parametrize(
    ("name", "call"),
    [
        ("select", lambda: wizard._choose("Provider", ["a", "b"])),
        ("text", lambda: wizard._text("Name")),
        ("confirm", lambda: wizard._confirm("Sure?", True)),
    ],
)
def test_cancelling_a_terminal_question_aborts(monkeypatch, name, call):
    terminal(monkeypatch, **{name: [None]})
    with pytest.raises(wizard.typer.Abort):
        call()

import json
from dataclasses import dataclass

import pytest

from rotator import flow, inventory
from rotator.destinations import DestinationError
from rotator.providers import ProviderError

BACKUP_DIR = None


@pytest.fixture(autouse=True)
def _backup_dir(tmp_path):
    global BACKUP_DIR
    BACKUP_DIR = tmp_path / "backups"


class FakeProvider:
    def __init__(self, capability="auto", rolls_in_place=False, revoke_url="https://c/revoke"):
        self.capability = capability
        self.rolls_in_place = rolls_in_place
        self._revoke_url = revoke_url
        self.verified: list[str] = []
        self.fail_verify_on: int | None = None
        self.fail_create = False
        self.console_args: list[str | None] = []

    def create(self):
        if self.fail_create:
            raise ProviderError("boom")
        return "new-secret"

    def console_url(self, current=None):
        self.console_args.append(current)
        return "https://c/create"

    def revoke_url(self):
        return self._revoke_url

    def verify(self, secret):
        self.verified.append(secret)
        if self.fail_verify_on == len(self.verified):
            raise ProviderError("rejected")


@dataclass(frozen=True)
class FakeBackup:
    value: str


class FakeDestination:
    backup_type = FakeBackup

    def __init__(self, value="old", fail_writes=0, fail_restore=False):
        self.value = value
        self.fail_writes = fail_writes
        self.fail_restore = fail_restore

    def read_current(self):
        return FakeBackup(self.value)

    def current_secret(self):
        return self.value

    def write(self, secret):
        if self.fail_writes:
            self.fail_writes -= 1
            raise DestinationError("disk full")
        self.value = secret

    def restore(self, backup):
        if self.fail_restore:
            raise DestinationError("nope")
        self.value = backup.value


class FakePrompter:
    def __init__(self, confirms=(True,), acknowledge=True, secret="pasted-secret"):
        self.confirms = list(confirms)
        self.acknowledge_answer = acknowledge
        self.secret = secret
        self.opened: list[str] = []
        self.asked: list[str] = []

    def open_url(self, url):
        self.opened.append(url)

    def read_secret(self, prompt):
        return f"  {self.secret}\n"

    def confirm(self, message):
        self.asked.append(message)
        return self.confirms.pop(0) if len(self.confirms) > 1 else self.confirms[0]

    def acknowledge(self, message):
        self.asked.append(message)
        return self.acknowledge_answer


CREDENTIAL = inventory.Credential(
    id="c",
    provider="p",
    mode="auto",
    vault=inventory.Vault(type="bitwarden", item="i"),
    destinations=[],
    rotate_every_days=30,
)


def run(provider, *dests, prompter=None, backup_dir=None):
    prompter = prompter or FakePrompter()
    targets = [flow.Target(f"d{i}", d) for i, d in enumerate(dests)]
    log: list[tuple[str, str]] = []
    outcome = flow.rotate(
        CREDENTIAL,
        provider,
        targets,
        prompter,
        lambda s, d: log.append((s, d)),
        backup_dir or BACKUP_DIR,
    )
    return outcome, prompter, log


def test_auto_flow_writes_everywhere_verifies_and_asks_to_revoke():
    provider, store, env = FakeProvider(), FakeDestination(), FakeDestination()
    outcome, prompter, _ = run(provider, store, env)
    assert (store.value, env.value) == ("new-secret", "new-secret")
    assert provider.verified == ["new-secret", "new-secret"]
    assert prompter.opened == ["https://c/revoke"]
    assert outcome.old_revoked


def test_assisted_flow_opens_console_and_uses_the_stripped_pasted_secret():
    provider, store = FakeProvider(capability="assisted"), FakeDestination()
    _, prompter, _ = run(provider, store)
    assert store.value == "pasted-secret"
    assert prompter.opened == ["https://c/create", "https://c/revoke"]


def test_declined_overwrite_does_nothing():
    provider, store = FakeProvider(), FakeDestination()
    with pytest.raises(flow.RotationError, match="cancelled"):
        run(provider, store, prompter=FakePrompter(confirms=[False]))
    assert provider.verified == []
    assert store.value == "old"


def test_empty_pasted_secret_is_rejected():
    with pytest.raises(flow.RotationError, match="no secret"):
        run(
            FakeProvider(capability="assisted"),
            FakeDestination(),
            prompter=FakePrompter(secret=""),
        )


def test_create_failure_aborts_before_writing():
    provider, store = FakeProvider(), FakeDestination()
    provider.fail_create = True
    with pytest.raises(flow.RotationError, match="could not create"):
        run(provider, store)
    assert store.value == "old"


def test_failed_verification_writes_nothing():
    provider, store = FakeProvider(), FakeDestination()
    provider.fail_verify_on = 1
    with pytest.raises(flow.RotationError, match="failed verification"):
        run(provider, store)
    assert store.value == "old"


def test_destination_failure_rolls_back_and_never_revokes():
    provider = FakeProvider()
    store, ok, bad = FakeDestination(), FakeDestination("keep"), FakeDestination(fail_writes=1)
    prompter = FakePrompter()
    with pytest.raises(flow.RotationError, match=r"d2 failed.*Old credential kept"):
        run(provider, store, ok, bad, prompter=prompter)
    assert (store.value, ok.value, bad.value) == ("old", "keep", "old")
    assert "https://c/revoke" not in prompter.opened


def test_rollback_failure_is_reported():
    store, bad = FakeDestination(fail_restore=True), FakeDestination(fail_writes=1)
    with pytest.raises(flow.RotationError, match="could not restore: d0"):
        run(FakeProvider(), store, bad)


def test_post_write_verification_failure_stops_before_revoke():
    provider = FakeProvider()
    provider.fail_verify_on = 2
    prompter = FakePrompter()
    with pytest.raises(flow.RotationError, match="post-write"):
        run(provider, FakeDestination(), prompter=prompter)
    assert prompter.opened == []


def test_unacknowledged_revoke_is_reported():
    prompter = FakePrompter(acknowledge=False)
    outcome, _, log = run(FakeProvider(), FakeDestination(), prompter=prompter)
    assert not outcome.old_revoked
    assert ("revoke old", "NOT done; the old credential still works") in log


def test_no_revoke_url_means_nothing_to_revoke():
    outcome, prompter, _ = run(FakeProvider(revoke_url=None), FakeDestination())
    assert outcome.old_revoked
    assert prompter.opened == []


def test_rolling_provider_retries_instead_of_rolling_back():
    provider = FakeProvider(rolls_in_place=True)
    store, flaky = FakeDestination(), FakeDestination(fail_writes=1)
    outcome, prompter, _ = run(provider, store, flaky)
    assert (store.value, flaky.value) == ("new-secret", "new-secret")
    assert any("Retry" in m for m in prompter.asked)
    assert outcome.old_revoked
    assert prompter.opened == []


def test_rolling_provider_reports_what_was_not_written_when_retry_declined():
    provider = FakeProvider(rolls_in_place=True)
    store, bad = FakeDestination(), FakeDestination(fail_writes=5)
    prompter = FakePrompter(confirms=[True, False])
    with pytest.raises(flow.RotationError, match=r"already invalid.*d1"):
        run(provider, store, bad, prompter=prompter)
    assert store.value == "new-secret"


def test_plan_lists_steps_without_side_effects():
    steps = flow.plan(FakeProvider(), [flow.Target("a", FakeDestination())])
    assert steps[0].startswith("create")
    assert "write to a" in steps
    assert steps[-1].startswith("open the console to revoke")
    rolling = flow.plan(FakeProvider(rolls_in_place=True), [])
    assert "invalidated the old credential" in rolling[-1]


def read_backup(directory):
    [path] = list(directory.glob("*.json"))
    return path, json.loads(path.read_text())


def test_old_values_are_saved_privately_before_anything_is_written(tmp_path):
    provider, vault, env = FakeProvider(), FakeDestination("old-v"), FakeDestination("old-e")
    _, _, log = run(provider, vault, env)
    path, body = read_backup(tmp_path / "backups")
    assert [t["backup"]["value"] for t in body["targets"]] == ["old-v", "old-e"]
    assert [t["label"] for t in body["targets"]] == ["d0", "d1"]
    assert body["credential"] == "c"
    assert path.stat().st_mode & 0o777 == 0o600
    steps = [step for step, _ in log]
    assert steps.index("backup") < steps.index("write d0")
    assert ("backup", str(path)) in log


def test_backup_files_are_kept_after_a_successful_rotation(tmp_path):
    run(FakeProvider(), FakeDestination())
    assert len(list((tmp_path / "backups").glob("*.json"))) == 1


def test_secret_values_never_appear_in_the_report(tmp_path):
    _, _, log = run(FakeProvider(), FakeDestination("old-secret-value"))
    assert "old-secret-value" not in json.dumps(log)
    assert "new-secret" not in json.dumps(log)


def test_a_failed_backup_stops_before_any_write(tmp_path):
    (tmp_path / "backups").write_text("a file where the directory should be")
    dest = FakeDestination()
    with pytest.raises(flow.RotationError, match="could not save the backup"):
        run(FakeProvider(), dest)
    assert dest.value == "old"


def test_confirmation_lists_targets_saves_location_and_ends_with_the_question(tmp_path):
    _, prompter, _ = run(FakeProvider(), FakeDestination(), FakeDestination())
    lines = prompter.asked[0].splitlines()
    assert lines[0] == "c will overwrite:"
    assert lines[1:3] == ["  d0", "  d1"]
    assert str(tmp_path / "backups") in lines[3]
    assert lines[-1] == "Rotate c?"


def test_confirmation_warns_when_the_old_value_dies_at_creation():
    _, prompter, _ = run(FakeProvider(rolls_in_place=True), FakeDestination())
    assert "old value stops working" in prompter.asked[0]
    _, normal, _ = run(FakeProvider(), FakeDestination())
    assert "stops working" not in normal.asked[0]


def test_assisted_console_url_gets_the_current_secret():
    provider = FakeProvider(capability="assisted")
    run(provider, FakeDestination("existing-token"))
    assert provider.console_args == ["existing-token"]


def test_current_secret_comes_from_the_first_target_that_has_one():
    class Empty(FakeDestination):
        def current_secret(self):
            return None

    provider = FakeProvider(capability="assisted")
    run(provider, Empty(), FakeDestination("second"))
    assert provider.console_args == ["second"]


def test_an_unreadable_current_secret_does_not_stop_the_rotation():
    class Broken(FakeDestination):
        def current_secret(self):
            raise DestinationError("locked")

    provider = FakeProvider(capability="assisted")
    outcome, _, _ = run(provider, Broken(), FakeDestination("fallback"))
    assert provider.console_args == ["fallback"]
    assert outcome.old_revoked


def targets_for_restore(*values):
    return [flow.Target(f"d{i}", FakeDestination(v)) for i, v in enumerate(values)]


def test_restore_puts_back_the_values_saved_before_the_last_rotation(tmp_path):
    run(FakeProvider(), FakeDestination("v0"), FakeDestination("e0"))
    targets = targets_for_restore("new", "new")
    prompter = FakePrompter()
    flow.restore(CREDENTIAL, targets, tmp_path / "backups", prompter, lambda s, d: None)
    assert [t.adapter.value for t in targets] == ["v0", "e0"]
    assert prompter.asked[0].splitlines()[-1] == "Restore c?"
    assert "stays revoked" in prompter.asked[0]


def test_restore_uses_the_newest_backup(tmp_path):
    directory = tmp_path / "backups"
    for stamp, value in (
        ("20260101T000000000000Z", "oldest"),
        ("20260301T000000000000Z", "newest"),
    ):
        directory.mkdir(exist_ok=True)
        body = {"credential": "c", "targets": [{"label": "d0", "backup": {"value": value}}]}
        (directory / f"c-{stamp}.json").write_text(json.dumps(body))
    targets = targets_for_restore("current")
    flow.restore(CREDENTIAL, targets, directory, FakePrompter(), lambda s, d: None)
    assert targets[0].adapter.value == "newest"


def test_restore_without_a_backup_is_an_error(tmp_path):
    with pytest.raises(flow.RotationError, match="no backup of c"):
        flow.restore(
            CREDENTIAL, targets_for_restore("x"), tmp_path, FakePrompter(), lambda s, d: None
        )


def test_restore_refuses_a_backup_for_different_targets(tmp_path):
    run(FakeProvider(), FakeDestination())
    targets = targets_for_restore("x", "y")
    with pytest.raises(flow.RotationError, match="does not match"):
        flow.restore(CREDENTIAL, targets, tmp_path / "backups", FakePrompter(), lambda s, d: None)
    assert [t.adapter.value for t in targets] == ["x", "y"]


def test_declined_restore_changes_nothing(tmp_path):
    run(FakeProvider(), FakeDestination("v0"))
    targets = targets_for_restore("new")
    prompter = FakePrompter(confirms=[False])
    with pytest.raises(flow.RotationError, match="cancelled"):
        flow.restore(CREDENTIAL, targets, tmp_path / "backups", prompter, lambda s, d: None)
    assert targets[0].adapter.value == "new"


def test_restore_reports_every_target_that_could_not_be_restored(tmp_path):
    run(FakeProvider(), FakeDestination(), FakeDestination())
    targets = [
        flow.Target("d0", FakeDestination("n", fail_restore=True)),
        flow.Target("d1", FakeDestination("n")),
    ]
    with pytest.raises(flow.RotationError, match="could not restore: d0: nope"):
        flow.restore(CREDENTIAL, targets, tmp_path / "backups", FakePrompter(), lambda s, d: None)
    assert targets[1].adapter.value == "old"

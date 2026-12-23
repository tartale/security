import json
from dataclasses import dataclass

import pytest

from rotator import backups
from rotator.destinations import DestinationError


@dataclass(frozen=True)
class Backup:
    value: str


def test_files_and_directory_are_private(tmp_path):
    path = backups.save(tmp_path / "b", "c", [("t", Backup("old"))])
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700


def test_saved_backups_load_back_as_label_and_data(tmp_path):
    path = backups.save(tmp_path, "c", [("a", Backup("1")), ("b", Backup("2"))])
    assert backups.load(path) == [("a", {"value": "1"}), ("b", {"value": "2"})]
    assert json.loads(path.read_text())["credential"] == "c"


def test_latest_is_the_newest_file_for_that_credential_only(tmp_path):
    for name in (
        "a-20260101T000000000000Z",
        "a-20260201T000000000000Z",
        "a-b-20260301T000000000000Z",
    ):
        (tmp_path / f"{name}.json").write_text("{}")
    assert backups.latest(tmp_path, "a").name == "a-20260201T000000000000Z.json"
    assert backups.latest(tmp_path, "a-b").name == "a-b-20260301T000000000000Z.json"
    assert backups.latest(tmp_path, "nothing") is None


def test_latest_without_a_directory_is_none(tmp_path):
    assert backups.latest(tmp_path / "absent", "a") is None


def test_ids_with_path_separators_stay_inside_the_directory(tmp_path):
    path = backups.save(tmp_path, "../evil/id", [("t", Backup("x"))])
    assert path.parent == tmp_path


def test_an_unreadable_backup_is_a_clean_error(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    with pytest.raises(DestinationError, match="not a readable backup"):
        backups.load(bad)
    with pytest.raises(DestinationError, match="not a readable backup"):
        backups.load(tmp_path / "absent.json")


def test_saves_in_quick_succession_never_overwrite_each_other(tmp_path):
    paths = {backups.save(tmp_path, "c", [("t", Backup(str(i)))]) for i in range(5)}
    assert len(paths) == 5
    assert backups.latest(tmp_path, "c") == max(paths)

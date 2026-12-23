"""Saved copies of the values a rotation overwrites, kept as a history of old credentials.

One JSON file per rotation under a private directory (0700, files 0600). Files hold secrets and
are never deleted by the tool.
"""

import json
import os
import re
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rotator.destinations import DestinationError

STAMP = "%Y%m%dT%H%M%S%fZ"


def _safe(credential_id: str) -> str:
    return re.sub(r"[^\w.-]", "-", credential_id)


def save(directory: Path, credential_id: str, entries: list[tuple[str, Any]]) -> Path:
    """Write `(label, backup)` pairs for one rotation and return the file's path."""
    now = datetime.now(UTC)
    path = directory / f"{_safe(credential_id)}-{now.strftime(STAMP)}.json"
    body = {
        "credential": credential_id,
        "created": now.isoformat(),
        "targets": [{"label": label, "backup": asdict(backup)} for label, backup in entries],
    }
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(body, f, indent=2)
    except OSError as e:
        raise DestinationError(f"{path}: {e.strerror}") from e
    return path


def latest(directory: Path, credential_id: str) -> Path | None:
    pattern = re.compile(rf"{re.escape(_safe(credential_id))}-\d{{8}}T\d{{12}}Z\.json")
    found = sorted(p for p in directory.glob("*.json") if pattern.fullmatch(p.name))
    return found[-1] if found else None


def load(path: Path) -> list[tuple[str, dict[str, Any]]]:
    try:
        body = json.loads(path.read_text())
        return [(t["label"], t["backup"]) for t in body["targets"]]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise DestinationError(f"{path}: not a readable backup file") from e

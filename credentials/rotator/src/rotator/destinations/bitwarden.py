import base64
import json
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rotator.destinations.base import DestinationError

HIDDEN_FIELD = 1
PASSWORD_ENV = "ROTATOR_BW_PASSWORD"


NOT_FOUND = "Not found."
LOGIN_ITEM = 1


@dataclass(frozen=True)
class BitwardenBackup:
    """The item as it was; `None` when it did not exist yet."""

    item: dict[str, Any] | None = field(repr=False)


class Bitwarden:
    """A field of a Bitwarden vault item, via the `bw` CLI.

    `password` is the login password; any other name is a custom field. An item that does not exist
    is created as a login on first write, and deleted again if the rotation rolls back. The secret
    travels to `bw` on stdin as base64 JSON, never in argv. The session comes from `BW_SESSION`.
    """

    backup_type = BitwardenBackup

    def __init__(self, item: str, field: str = "password") -> None:
        self.item = item
        self.field = field
        self._created_id: str | None = None

    def read_current(self) -> BitwardenBackup:
        return BitwardenBackup(self._find())

    def current_secret(self) -> str | None:
        item = self._find()
        if item is None:
            return None
        if self.field == "password":
            return (item.get("login") or {}).get("password") or None
        for f in item.get("fields") or []:
            if f.get("name") == self.field:
                return f.get("value") or None
        return None

    def write(self, secret: str) -> None:
        item = self._find()
        if item is None:
            self._create(secret)
            return
        if self.field == "password":
            if not isinstance(item.get("login"), dict):
                raise DestinationError(f"{self.item}: item has no login to hold a password")
            item["login"]["password"] = secret
        else:
            fields = item.get("fields") or []
            for f in fields:
                if f.get("name") == self.field:
                    f["value"] = secret
                    break
            else:
                fields.append(
                    {"name": self.field, "value": secret, "type": HIDDEN_FIELD, "linkedId": None}
                )
            item["fields"] = fields
        self._edit(item, secret)

    def restore(self, backup: BitwardenBackup) -> None:
        if backup.item is not None:
            self._edit(backup.item)
        elif self._created_id is not None:
            self._run(["delete", "item", self._created_id])
            self._created_id = None

    def _find(self) -> dict[str, Any] | None:
        try:
            return self._parse(self._run(["get", "item", self.item]))
        except DestinationError as e:
            if str(e).endswith(NOT_FOUND):
                return None
            raise

    def _parse(self, out: str) -> dict[str, Any]:
        try:
            return json.loads(out)
        except json.JSONDecodeError as e:
            raise DestinationError(f"{self.item}: unexpected output from bw") from e

    def _create(self, secret: str) -> None:
        custom = self.field != "password"
        item = {
            "type": LOGIN_ITEM,
            "name": self.item,
            "login": {"username": None, "password": None if custom else secret, "uris": []},
            "fields": (
                [{"name": self.field, "value": secret, "type": HIDDEN_FIELD, "linkedId": None}]
                if custom
                else []
            ),
        }
        encoded = base64.b64encode(json.dumps(item).encode()).decode()
        created = self._parse(self._run(["create", "item"], stdin=encoded, scrub=(secret,)))
        self._created_id = created["id"]

    def _edit(self, item: dict[str, Any], *secrets: str) -> None:
        encoded = base64.b64encode(json.dumps(item).encode()).decode()
        self._run(["edit", "item", item["id"]], stdin=encoded, scrub=secrets)

    def _run(self, args: list[str], stdin: str | None = None, scrub: tuple[str, ...] = ()) -> str:
        try:
            return run_bw(args, stdin=stdin, scrub=scrub, session_required=True)
        except DestinationError as e:
            raise DestinationError(f"{self.item}: {e}") from e


INSTALLERS = {
    "brew": "brew install bitwarden-cli",
    "npm": "npm install -g @bitwarden/cli",
}


def missing_message() -> str:
    """Why `bw` is missing and the commands to fix it, one per line, to be run as printed.

    Every installer present here is offered (Homebrew also exists on Linux); when none is, all
    of them are listed after a note to install one first.
    """
    present = [tool for tool in INSTALLERS if shutil.which(tool)]
    note = "" if present else "Neither brew nor npm is installed; install one of them first.\n"
    commands = "\n".join(INSTALLERS[tool] for tool in present or INSTALLERS)
    either = " either" if len(present or INSTALLERS) > 1 else ""
    return f"bw (the Bitwarden CLI) is not installed.\n{note}Install it with{either}:\n\n{commands}"


def require_bw() -> str:
    """The path to `bw`; a missing CLI is an error that says how to install it."""
    bw = shutil.which("bw")
    if bw is None:
        raise DestinationError(missing_message())
    return bw


def run_bw(
    args: list[str],
    stdin: str | None = None,
    env: dict[str, str] | None = None,
    scrub: tuple[str, ...] = (),
    session_required: bool = False,
) -> str:
    """Run `bw` and return stdout. Errors carry bw's first stderr line with `scrub` removed."""
    bw = require_bw()
    if session_required and not os.environ.get("BW_SESSION"):
        raise DestinationError("BW_SESSION is not set; unlock the vault with `bw unlock`")
    result = subprocess.run(
        [bw, "--nointeraction", *args],
        input=stdin,
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
    )
    if result.returncode != 0:
        message = (result.stderr.strip().splitlines() or ["bw failed"])[0]
        for secret in scrub:
            message = message.replace(secret, "[redacted]")
        raise DestinationError(message)
    return result.stdout


def ensure_session(read_password: Callable[[str], str]) -> None:
    """Make `BW_SESSION` available to this process and its children, unlocking if needed.

    The master password goes to `bw` through the child's environment, never argv.
    """
    if os.environ.get("BW_SESSION"):
        return
    try:
        status = json.loads(run_bw(["status"])).get("status")
    except json.JSONDecodeError as e:
        raise DestinationError("unexpected output from bw status") from e
    if status == "unauthenticated":
        raise DestinationError("not logged in to Bitwarden; run `bw login --apikey` once")
    password = read_password("Bitwarden master password (hidden): ")
    session = run_bw(
        ["unlock", "--passwordenv", PASSWORD_ENV, "--raw"],
        env={PASSWORD_ENV: password},
        scrub=(password,),
    ).strip()
    if not session:
        raise DestinationError("bw unlock returned no session key")
    os.environ["BW_SESSION"] = session

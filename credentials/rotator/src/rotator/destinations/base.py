from typing import Any, Protocol


class DestinationError(Exception):
    pass


class Destination(Protocol):
    """Where a rotated secret is written.

    A backup is a dataclass of plain values (`backup_type`) so it can be saved and restored.
    Backups hold secrets; `rotator.backups` keeps them in private files.
    """

    backup_type: type

    def read_current(self) -> Any: ...

    def current_secret(self) -> str | None:
        """The secret stored here now, or None if there is none. Used to prefill console forms."""
        ...

    def write(self, secret: str) -> None: ...

    def restore(self, backup: Any) -> None: ...

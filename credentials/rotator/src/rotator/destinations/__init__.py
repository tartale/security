import os
import re
from collections.abc import Mapping
from pathlib import Path

from rotator import inventory
from rotator.destinations.base import Destination, DestinationError
from rotator.destinations.bitwarden import Bitwarden, ensure_session, require_bw
from rotator.destinations.envfile import EnvFile

ENV_REFERENCE = re.compile(r"\$(?:(\w+)|\{(\w+)\})")


def expand_path(path: Path, environ: Mapping[str, str] = os.environ) -> Path:
    """Substitute `$VAR` / `${VAR}` from the environment and a leading `~`.

    A variable that is not set is an error naming the variable, never a silent empty string.
    """

    def value(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2)
        if name not in environ:
            raise DestinationError(f"{path}: environment variable {name} is not set")
        return environ[name]

    return Path(ENV_REFERENCE.sub(value, str(path))).expanduser()


def for_destination(
    destination: inventory.Destination, environ: Mapping[str, str] = os.environ
) -> Destination:
    return EnvFile(expand_path(destination.path, environ), destination.var)


def for_vault(vault: inventory.Vault) -> Destination:
    return Bitwarden(vault.item, vault.field)


__all__ = [
    "Bitwarden",
    "Destination",
    "DestinationError",
    "EnvFile",
    "ensure_session",
    "expand_path",
    "require_bw",
    "for_destination",
    "for_vault",
]

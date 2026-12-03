"""Credentials file and tool-catalog lookup."""

import json
import os
from pathlib import Path
from typing import Any

import yaml

DEFAULT_API_URL = "http://localhost:8080"
CATALOG_REL = Path("contracts") / "tools" / "tool-catalog.yaml"


def credentials_path() -> Path:
    """`$XDG_CONFIG_HOME/agentmkt/credentials.json` (default `~/.config/...`)."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "agentmkt" / "credentials.json"


def load_credentials() -> dict[str, Any] | None:
    try:
        data = json.loads(credentials_path().read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save_credentials(api_url: str, token: str) -> Path:
    """Write the credentials file with mode 0600 (created with that mode, never wider)."""
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump({"api_url": api_url, "token": token}, fh)
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return path


def delete_credentials() -> bool:
    try:
        credentials_path().unlink()
    except FileNotFoundError:
        return False
    return True


def resolve_api_url(explicit: str | None) -> str:
    """`--api-url`, else the credentials file, else http://localhost:8080."""
    if explicit:
        return explicit.rstrip("/")
    creds = load_credentials() or {}
    return str(creds.get("api_url") or DEFAULT_API_URL).rstrip("/")


def _catalog_candidates(start: Path) -> list[Path]:
    found = [Path(__file__).parent / "data" / "tool-catalog.yaml"]
    for base in (Path(start).resolve(), Path(__file__).resolve()):
        found += [parent / CATALOG_REL for parent in [base, *base.parents]]
    return found


def load_catalog(start: Path) -> tuple[Any | None, Path | None]:
    """The tool catalog: the packaged copy, else the repository's contracts file, else None."""
    for path in _catalog_candidates(start):
        if path.is_file():
            return yaml.safe_load(path.read_text()), path
    return None, None

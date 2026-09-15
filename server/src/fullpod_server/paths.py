"""One root for everything the server persists: `FULLPOD_HOME` (default
`~/.fullpod`), read at call time so tests and deploys can point it anywhere.
Only the read-only inputs that a prod image seeds elsewhere (card DB, oracle
bulk, engine card list) keep their own override."""

from __future__ import annotations

import os
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("FULLPOD_HOME", "~/.fullpod")).expanduser()


def data_path(*parts: str) -> Path:
    return home().joinpath(*parts)


def under(env_var: str, *parts: str) -> Path:
    """`$env_var` if set, else `$FULLPOD_HOME/<parts>` — for seedable inputs only."""
    override = os.environ.get(env_var)
    return Path(override).expanduser() if override else home().joinpath(*parts)


def repo_root() -> Path:
    """The checkout (server/ lives one level under it); prod images set FULLPOD_MAGE_ROOT instead."""
    return Path(__file__).resolve().parents[3]


def mage_root() -> Path:
    """The mage-bench checkout (`FULLPOD_MAGE_ROOT`, else engine/mage-bench in the repo)."""
    return Path(os.environ.get("FULLPOD_MAGE_ROOT", str(repo_root() / "engine" / "mage-bench")))

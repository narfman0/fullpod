"""Deploy provenance (docs/deploy-fly.md §8, §11): what `deploy.sh` hands the
builder, and what the box then says it is running. Neither Fly nor Actions is
reachable from a test, so the script runs against a fake `fly` in a throwaway
git repo and the stamp is read back out of `/api/status`."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from helpers import make_app
from starlette.testclient import TestClient

from fullpod_server import app as app_module
from fullpod_server.services import version_stamp

REPO = Path(__file__).resolve().parents[2]
SHA = "a1b2c3d4e5f6" + "0" * 28


def test_version_stamp_splits_the_dirty_suffix():
    assert version_stamp(SHA) == {"sha": SHA, "dirty": False}
    assert version_stamp(f"{SHA}-dirty") == {"sha": SHA, "dirty": True}
    # No stamp: a checkout (`make server`), not an image.
    assert version_stamp("") == {"sha": "dev", "dirty": False}
    assert version_stamp("dev") == {"sha": "dev", "dirty": False}


def test_status_says_when_the_box_is_not_a_commit(tmp_path, monkeypatch):
    """The suffix is lifted into its own field, so the Health heading can
    shorten the sha without hiding the warning, and `sha` stays a ref git
    can answer about (`client.py`'s `deployed`)."""
    monkeypatch.setenv("FULLPOD_HOME", str(tmp_path))
    monkeypatch.setenv("FULLPOD_DB_URL", f"sqlite:///{tmp_path / 'fullpod.sqlite3'}")
    monkeypatch.setattr(app_module, "GIT_SHA", f"{SHA}-dirty")
    version = TestClient(make_app()).get("/api/status").json()["version"]
    assert version["sha"] == SHA and version["dirty"] is True


def _fake_repo(tmp_path: Path) -> Path:
    """A repo with just what deploy.sh reads: the script, a config, the pin."""
    repo = tmp_path / "repo"
    (repo / "engine").mkdir(parents=True)
    shutil.copy(REPO / "deploy.sh", repo / "deploy.sh")
    shutil.copy(REPO / "fly.dev.toml", repo / "fly.dev.toml")
    (repo / "engine" / "mage.pin").write_text("0" * 40 + "\n")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"), "GIT_CONFIG_SYSTEM": "/dev/null"}
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x"],
    ):
        subprocess.run(["git", "-C", str(repo), *args], check=True, env=env)
    return repo


def _deploy(repo: Path, *args: str) -> list[str]:
    """Run deploy.sh with a `fly` that records its arguments instead of deploying."""
    bin_dir = repo.parent / "bin"
    bin_dir.mkdir(exist_ok=True)
    recorded = repo.parent / "fly-args"
    (bin_dir / "fly").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$FLY_ARGS"\n')
    (bin_dir / "fly").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FLY_ARGS": str(recorded),
        "FLY_API_TOKEN": "fake",  # a deploy token: skips the interactive `auth whoami` preflight
        "GIT_CONFIG_GLOBAL": str(repo.parent / "gitconfig"),
        "GIT_CONFIG_SYSTEM": "/dev/null",
    }
    # No stdin: an unexpected prompt (a dirty tree, a preflight that grows one)
    # fails the run then and there instead of hanging the suite on `read`.
    subprocess.run(
        [str(repo / "deploy.sh"), *args],
        check=True,
        env=env,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    return recorded.read_text().splitlines()


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="needs git and bash")
def test_deploy_stamps_the_commit_and_says_when_the_tree_was_dirty(tmp_path):
    repo = _fake_repo(tmp_path)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

    clean = _deploy(repo, "dev", "--cold")
    assert f"GIT_SHA={head}" in clean

    # Uncommitted work in the build context: the image is no commit, and says so.
    (repo / "engine" / "mage.pin").write_text("1" * 40 + "\n")
    dirty = _deploy(repo, "dev", "-y", "--cold")
    assert f"GIT_SHA={head}-dirty" in dirty


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="needs git and bash")
def test_cold_build_builds_from_zero_and_deploys_nothing(tmp_path):
    """The monthly cache-busting build (docs/deploy-fly.md §11) is this flag,
    so the build it proves is the build a promotion runs."""
    args = _deploy(_fake_repo(tmp_path), "dev", "--cold")
    assert {"--build-only", "--no-cache", "--remote-only"} <= set(args)
    assert "--ha=false" not in args  # nothing is released, so there is no machine to configure

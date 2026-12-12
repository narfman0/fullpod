"""What CI is allowed to be (docs/deploy-fly.md §7, §12). Actions can't be run
from a test, so the workflows are read as data: that they parse at all, that
`ci.yml` still builds no engine (its minute is the point), and that the
browser checks only ever name a Make target, an e2e script and a card-data
env that actually exist. The engine remote the runner needs is proved by
running `setup-engine.sh` against a throwaway fork, the way test_deploy.py
runs `deploy.sh` against a fake `fly`."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml  # rides on uvicorn[standard], a direct dependency

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / ".github" / "workflows"
BROWSER = WORKFLOWS / "browser-checks.yml"


def _load(path: Path) -> dict:
    """YAML's `on:` is the boolean True, which is why every reader of a
    workflow has this line."""
    doc = yaml.safe_load(path.read_text())
    doc["on"] = doc.get("on", doc.get(True))
    return doc


def _runs(job: dict) -> list[str]:
    """A job that `uses:` a reusable workflow has no steps of its own."""
    return [step["run"] for step in job.get("steps", []) if "run" in step]


def _make_targets() -> set[str]:
    return set(re.findall(r"^([A-Za-z][\w-]*):", (REPO / "Makefile").read_text(), re.M))


def test_every_workflow_parses():
    """A workflow with a syntax error is a push that silently runs nothing."""
    files = sorted(WORKFLOWS.glob("*.yml"))
    assert len(files) >= 6
    for path in files:
        assert _load(path)["jobs"], path.name


def test_ci_builds_no_engine():
    """ci.yml runs on every push and stays a minute long: the engine is
    built by the workflows that are triggered by it moving, never here."""
    for job in _load(WORKFLOWS / "ci.yml")["jobs"].values():
        for run in _runs(job):
            assert "make engine" not in run and "setup-engine" not in run


def test_browser_checks_never_run_on_every_push():
    on = _load(BROWSER)["on"]
    # A path filter on both push and pull_request, so an ordinary commit is free.
    for event in ("push", "pull_request"):
        paths = on[event]["paths"]
        assert "engine/**" in paths and "server/tests/e2e/**" in paths
    assert on["schedule"] and "workflow_dispatch" in on  # nightly, and by hand


def test_browser_checks_only_name_things_that_exist():
    job = _load(BROWSER)["jobs"]["browser"]
    targets = _make_targets()
    ran = set()
    for run in _runs(job):
        for target in re.findall(r"\bmake ([a-z][\w-]*)", run):
            assert target in targets, f"no Makefile target `{target}`"
            ran.add(target)
        for script in re.findall(r"(tests/e2e/[\w./-]+\.py)", run):
            assert (REPO / "server" / script).exists(), script
    # The engine, the card data, the client bundle, the two checks.
    assert {"engine", "data", "web", "smoke"} <= ran


def test_browser_checks_name_every_card_data_artifact():
    """The browser check spawns a server with a FULLPOD_HOME of its own, so a
    card-data path left to the home would be a card index rebuilt from a bulk
    that isn't there. The image's ENV block names the same set."""
    env = _load(BROWSER)["jobs"]["browser"]["env"]
    for var in (
        "FULLPOD_CARDS_BULK",
        "FULLPOD_FLAVOR_NAMES",
        "FULLPOD_TOKEN_ART",
        "FULLPOD_CARD_DB",
        "FULLPOD_XMAGE_CARDS",
    ):
        assert env[var].startswith("${{ github.workspace }}/")


def test_every_job_that_builds_the_engine_clones_it_over_https():
    """A runner has no SSH key, and setup-engine.sh defaults to the SSH remote
    a dev box pushes back from (docs/engine-fork.md "Building")."""
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in _load(path)["jobs"].items():
            if not any("make engine" in run or "setup-engine" in run for run in _runs(job)):
                continue
            remote = job.get("env", {}).get("FULLPOD_ENGINE_REMOTE", "")
            assert remote.startswith("https://"), f"{path.name}:{name}"


@pytest.mark.skipif(any(shutil.which(t) is None for t in ("git", "bash", "javac")), reason="needs git, bash and a JDK")
def test_setup_engine_clones_the_remote_it_is_given(tmp_path):
    """`make engine` clones over SSH so a dev box can push back; CI sets
    FULLPOD_ENGINE_REMOTE because a runner has no key. Proved against a
    throwaway fork so the test needs no network and no Maven."""
    env = {**os.environ, "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"), "GIT_CONFIG_SYSTEM": "/dev/null"}

    def git(cwd: Path, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env
        ).stdout.strip()

    fork = tmp_path / "fork"
    fork.mkdir()
    git(fork, "init", "-q", "-b", "fullpod")
    (fork / "pom.xml").write_text("<project/>\n")
    git(fork, "add", "-A")
    git(fork, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x")
    pin = git(fork, "rev-parse", "HEAD")

    root = tmp_path / "checkout"
    (root / "engine").mkdir(parents=True)
    shutil.copy(REPO / "engine" / "setup-engine.sh", root / "engine" / "setup-engine.sh")
    (root / "engine" / "mage.pin").write_text(pin + "\n")
    # A Maven that is already there, so --no-build downloads nothing.
    (root / "tools" / "maven" / "bin").mkdir(parents=True)
    (root / "tools" / "maven" / "bin" / "mvn").write_text("#!/bin/sh\nexit 1\n")
    (root / "tools" / "maven" / "bin" / "mvn").chmod(0o755)

    subprocess.run(
        [str(root / "engine" / "setup-engine.sh"), "--no-build"],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        env={**env, "FULLPOD_ENGINE_REMOTE": str(fork)},
    )
    clone = root / "engine" / "mage"
    assert git(clone, "rev-parse", "HEAD") == pin
    assert git(clone, "remote", "get-url", "origin") == str(fork)


AGENT = WORKFLOWS / "agent.yml"
AGENT_DIR = REPO / ".github" / "agent"


def _agent_steps() -> list[dict]:
    return _load(AGENT)["jobs"]["work"]["steps"]


def test_the_agents_hold_no_github_credential():
    """The fixer runs any command in this job, on text a player wrote
    (docs/multi-agent.md "The agent workflow"): no token at the job level,
    none on an agent's step, and `git push` and `gh` denied to it. What writes
    to GitHub is a step of the workflow's own."""
    job = _load(AGENT)["jobs"]["work"]
    assert not any("TOKEN" in k or "secrets." in str(v) for k, v in job.get("env", {}).items())
    agents = [s for s in _agent_steps() if str(s.get("uses", "")).startswith("anthropics/claude-code-action")]
    assert len(agents) == 4  # fix and review, two rounds
    for step in agents:
        assert "env" not in step, step["name"]
        secrets = set(re.findall(r"secrets\.(\w+)", str(step["with"])))
        assert secrets == {"CLAUDE_CODE_OAUTH_TOKEN"}, step["name"]
        if "fix" in step["name"].lower():
            assert "Bash(git push:*)" in step["with"]["claude_args"] and "Bash(gh:*)" in step["with"]["claude_args"]
        else:  # the reviewer runs no shell beyond reading git
            assert "Bash," not in step["with"]["claude_args"]
    checkout = _agent_steps()[0]
    assert checkout["uses"].startswith("actions/checkout") and checkout["with"]["persist-credentials"] is False
    for step in _agent_steps():
        if "ENGINE_FORK_TOKEN" in str(step):
            assert step["name"] in {"Land", "Hand it to the owner"}, step["name"]


def test_the_agent_workflow_runs_only_files_that_exist():
    """Its scripts and prompts are copied out of the tree before an agent
    runs (`$A`), so a missing one is a run that fails after the fix."""
    text = AGENT.read_text()
    scripts = set(re.findall(r'"\$A/([\w.-]+\.sh)"', text))
    prompts = set(re.findall(r"sub ([\w.-]+\.md)", text))
    assert {"gate.sh", "land.sh", "context.sh", "verdict.sh"} <= scripts
    assert {"fix.md", "fix-engine.md", "fix-again.md", "review.md"} <= prompts
    for name in scripts:
        assert os.access(AGENT_DIR / name, os.X_OK), name
    for name in prompts:
        assert "{{N}}" in (AGENT_DIR / name).read_text() or name == "fix-again.md", name
    assert "/.agent/" in (REPO / ".gitignore").read_text().splitlines()


def test_a_cancelled_agent_run_writes_nothing_to_github():
    """`always()` runs on a cancel too: the first cancelled engine run labelled
    its issue `needs-owner`, commented, and dispatched the next turn, whose
    cancel did the same. Only the artifact upload may run on a cancel."""
    for step in _agent_steps():
        cond = str(step.get("if", ""))
        if "always()" in cond:
            assert step.get("uses", "").startswith("actions/upload-artifact"), step.get("name")
        if "GH_TOKEN" in step.get("env", {}) and step.get("name") not in {"Pick the issue", "Land"}:
            assert "!cancelled()" in cond, step.get("name")


def test_the_fixer_is_handed_the_issue_itself():
    """Off a terminal `gh issue view --comments` prints the comments alone; the
    first run's fixer got an empty file and rightly gave up."""
    pick = next(s for s in _agent_steps() if s.get("name") == "Pick the issue")["run"]
    assert "--json number,title,labels,body" in pick and "--comments >" not in pick


SHIP = WORKFLOWS / "ship.yml"


def test_the_ship_reviewer_holds_no_credential():
    """The risk reviewer reads diffs and issue text a player wrote; the owner's
    box token, the API key and GitHub's token are on the workflow's own steps
    only (docs/multi-agent.md "Shipping")."""
    job = _load(SHIP)["jobs"]["ship"]
    assert not any("TOKEN" in k or "secrets." in str(v) for k, v in job.get("env", {}).items())
    steps = job["steps"]
    agents = [s for s in steps if str(s.get("uses", "")).startswith("anthropics/claude-code-action")]
    assert len(agents) == 1 and "env" not in agents[0]
    assert set(re.findall(r"secrets\.(\w+)", str(agents[0]["with"]))) == {"CLAUDE_CODE_OAUTH_TOKEN"}
    assert "Bash," not in agents[0]["with"]["claude_args"]
    for step in steps:
        if "FULLPOD_OWNER_TOKEN" in str(step) or "ANTHROPIC_API_KEY" in str(step):
            assert step.get("name") in {"Look", "Context for the reviewer", "Promote", "Notify"}, step.get("name")
    assert steps[0]["with"]["persist-credentials"] is False


def test_the_ship_mail_goes_out_even_when_a_step_failed():
    """A broken promotion is exactly what the owner must hear about; only a
    cancel skips the mail."""
    notify = next(s for s in _load(SHIP)["jobs"]["ship"]["steps"] if s.get("name") == "Notify")
    assert "!cancelled()" in str(notify["if"]) and "--failed" in notify["run"]
    assert (REPO / ".github" / "ship" / "assess.md").exists()
    assert "/.ship/" in (REPO / ".gitignore").read_text().splitlines()

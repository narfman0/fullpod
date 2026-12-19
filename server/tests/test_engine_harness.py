"""The refresh's seat harness (.github/engine/harness.py, docs/engine-refresh.md).

An upstream refresh that reshapes a serialized class leaves the harness's one
recorded game unreadable; the script re-records it when that is the only thing
that fails, and leaves every other failure red. Maven and the engine cannot run
in a test, so `mvn` here is a fake on PATH that writes surefire's XML reports
and the fixture the way the real runs do, against a throwaway git checkout
(the way test_deploy.py runs `deploy.sh` against a fake `fly`).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / ".github" / "engine" / "harness.py"

UNREADABLE = (
    "the fixture no longer reads (a serialized class changed shape): re-record it with "
    "recordForeignFixture's command. java.io.InvalidClassException: mage.game.GameImpl; local class "
    "incompatible: stream classdesc serialVersionUID = -3291604329274202984, local class serialVersionUID = 85"
)

# What the fake does on a harness run is read from the fixture's first word
# ("old" does not read, anything else does) and from $FAKE: `other` adds an
# unrelated failing test, `broken` fails the resume on the new file, `nobuild`
# stops before any test, `norecord` makes the record run change nothing.
FAKE_MVN = r"""#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
fixture=Mage.Player.Seat/src/test/resources/snapshots/foreign_permanent_exile.bin
reports=Mage.Player.Seat/target/surefire-reports
case "$*" in
  *recordForeignFixture*)
    [ "$FAKE" = norecord ] || echo "new $RANDOM" > "$fixture"
    exit 0 ;;
esac
[ "$FAKE" = nobuild ] && { echo "COMPILATION ERROR"; exit 1; }
mkdir -p "$reports"
suite() { printf '<testsuite name="%s">%s</testsuite>\n' "$1" "$2" > "$reports/TEST-$1.xml"; }
fail() { printf '<testcase name="%s" classname="%s"><failure message="%s" type="java.lang.AssertionError">%s at X</failure></testcase>' "$1" "$2" "$3" "$3"; }
ok() { printf '<testcase name="%s" classname="%s"/>' "$1" "$2"; }
S=mage.player.seat.SnapshotResumeTest
code=0
if [ "$(cut -d' ' -f1 "$fixture")" = old ]; then
  suite "$S" "$(fail aBoardSavedByAnotherProcessStillHasItsPermanentExile $S "$UNREADABLE")$(fail aBoardFromBeforeIdsResumesByNameAndIsAddressedById $S "$UNREADABLE")$(ok aSavedBoardResumes $S)"
  code=1
elif [ "$FAKE" = broken ]; then
  suite "$S" "$(fail aBoardSavedByAnotherProcessStillHasItsPermanentExile $S "the permanent exile zone is empty")"
  code=1
else
  suite "$S" "$(ok aBoardSavedByAnotherProcessStillHasItsPermanentExile $S)"
fi
if [ "$FAKE" = other ]; then
  suite mage.player.seat.ConvokeTest "$(fail convokeIsOneAction mage.player.seat.ConvokeTest "expected 3 but was 2")"
  code=1
else
  suite mage.player.seat.ConvokeTest "$(ok convokeIsOneAction mage.player.seat.ConvokeTest)"
fi
exit $code
"""


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def mage(tmp_path: Path) -> Path:
    """A fork checkout as the refresh leaves it: the fixture committed, target/ ignored."""
    repo = tmp_path / "mage"
    fixture = repo / "Mage.Player.Seat" / "src" / "test" / "resources" / "snapshots" / "foreign_permanent_exile.bin"
    fixture.parent.mkdir(parents=True)
    fixture.write_text("old bytes\n")
    (repo / ".gitignore").write_text("**/target\n")
    _git(repo, "init", "-q", "-b", "refresh/master-2026-12-17")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "the fork on the target")
    return repo


def _run(mage: Path, tmp_path: Path, fake: str = "", fixture: str | None = None) -> tuple[int, list[str], str, str]:
    """Run the script; returns (exit code, the mvn calls, $GITHUB_OUTPUT, $GITHUB_STEP_SUMMARY)."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    mvn = bindir / "mvn"
    mvn.write_text(FAKE_MVN)
    mvn.chmod(0o755)
    if fixture is not None:
        path = mage / "Mage.Player.Seat" / "src" / "test" / "resources" / "snapshots" / "foreign_permanent_exile.bin"
        path.write_text(fixture)
        _git(mage, "commit", "-q", "-am", "a fixture that reads")
    log, out, summary = tmp_path / "mvn.log", tmp_path / "out.txt", tmp_path / "summary.md"
    for f in (log, out, summary):
        f.write_text("")
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "FAKE": fake,
        "FAKE_LOG": str(log),
        "UNREADABLE": UNREADABLE,
        "GITHUB_OUTPUT": str(out),
        "GITHUB_STEP_SUMMARY": str(summary),
        "FULLPOD_SEAT_M2": str(tmp_path / "m2"),
    }
    p = subprocess.run(
        [sys.executable, str(SCRIPT), str(mage), "master-2026-12-17"], env=env, capture_output=True, text=True
    )
    return p.returncode, log.read_text().splitlines(), out.read_text(), summary.read_text()


def _commits(mage: Path) -> list[str]:
    return _git(mage, "log", "--format=%s").splitlines()


def test_an_unreadable_fixture_alone_is_re_recorded_as_its_own_commit(mage, tmp_path):
    """Three rehearsals in a row went red on this and nothing else (#108):
    upstream reshaped GameImpl, the recorded game stopped reading, and nothing
    ran the record command the test's own message names."""
    code, calls, out, summary = _run(mage, tmp_path)
    assert code == 0
    assert [("recordForeignFixture" in c) for c in calls] == [False, True, False]
    assert "-Dfullpod.recordForeignFixture=true" in calls[1] and all("test -pl Mage.Player.Seat" in c for c in calls)
    assert _commits(mage) == [
        "Seat: the foreign snapshot re-recorded on master-2026-12-17 (mage.game.GameImpl changed shape)",
        "the fork on the target",
    ]
    changed = _git(mage, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert changed == ["Mage.Player.Seat/src/test/resources/snapshots/foreign_permanent_exile.bin"]
    assert _git(mage, "status", "--porcelain") == ""
    assert out.strip() == "rerecorded=mage.game.GameImpl"
    assert "mage.game.GameImpl changed shape" in summary and "the harness passes on it" in summary


def test_a_harness_that_passes_changes_nothing(mage, tmp_path):
    code, calls, out, summary = _run(mage, tmp_path, fixture="reads fine\n")
    assert code == 0 and len(calls) == 1 and out == "" and summary == ""
    assert _commits(mage)[0] == "a fixture that reads"


@pytest.mark.parametrize("fake, fixture", [("other", None), ("other", "reads fine\n"), ("broken", "reads fine\n")])
def test_any_other_failure_stays_red_and_untouched(mage, tmp_path, fake, fixture):
    """The re-record must not be able to hide a regression: beside another
    failing test the fixture is left as it is, and a failure that is not the
    unreadable fixture (the resume itself going wrong) is never re-recorded
    away."""
    before = _commits(mage)
    code, calls, out, _ = _run(mage, tmp_path, fake=fake, fixture=fixture)
    assert code != 0 and len(calls) == 1 and out == ""
    assert _commits(mage)[-len(before) :] == before and not any("re-recorded" in c for c in _commits(mage))
    assert _git(mage, "status", "--porcelain") == ""


def test_a_resume_that_breaks_on_the_new_file_is_still_red(mage, tmp_path):
    """After the re-record the two tests resume the new file and assert on what
    they find; that second result is the one reported."""
    code, calls, out, summary = _run(mage, tmp_path, fake="broken")
    assert code != 0 and len(calls) == 3
    assert out.strip() == "rerecorded=mage.game.GameImpl" and "the harness still fails on it" in summary


def test_a_record_run_that_changes_nothing_commits_nothing(mage, tmp_path):
    code, calls, out, _ = _run(mage, tmp_path, fake="norecord")
    assert code != 0 and len(calls) == 2 and out == ""
    assert _commits(mage) == ["the fork on the target"]


def test_reports_left_by_an_earlier_run_are_not_read_as_this_one(mage, tmp_path):
    """The resolver runs the harness in the same tree before the workflow
    does. If the build then stops before any test, the old reports (fixture
    failures only) would read as "re-record and all is well"."""
    code, _, _, _ = _run(mage, tmp_path, fake="other")
    assert code != 0 and (mage / "Mage.Player.Seat" / "target" / "surefire-reports").is_dir()
    stale = mage / "Mage.Player.Seat" / "target" / "surefire-reports" / "TEST-mage.player.seat.ConvokeTest.xml"
    stale.unlink()  # what is left says: the fixture, and nothing else
    code, calls, out, _ = _run(mage, tmp_path, fake="nobuild")
    assert code != 0 and len(calls) == 1 and out == ""
    assert _commits(mage) == ["the fork on the target"]


def test_a_report_that_does_not_parse_counts_as_a_failure(tmp_path):
    spec = importlib.util.spec_from_file_location("harness", SCRIPT)
    assert spec and spec.loader
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "TEST-a.SnapshotResumeTest.xml").write_text(
        f'<testsuite><testcase name="t" classname="a.SnapshotResumeTest"><error message="{UNREADABLE}"/></testcase></testsuite>'
    )
    found = harness.failures(reports)
    assert harness.only_the_fixture(found) and harness.changed_class(found) == "mage.game.GameImpl"
    (reports / "TEST-b.Half.xml").write_text("<testsuite><testcase")
    assert not harness.only_the_fixture(harness.failures(reports))
    assert not harness.only_the_fixture([])

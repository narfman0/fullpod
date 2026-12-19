#!/usr/bin/env python3
"""The seat harness as an engine refresh runs it: `harness.py <mage-dir> <name>`.

Runs `mvn test -pl Mage.Player.Seat` in a fork checkout that sits on a newer
upstream commit (`<name>` is what the refresh calls it: a release tag, or
`master-<date>`). The harness holds one serialized game, SnapshotResumeTest's
board saved by another process (docs/save-resume.md "Snapshots"), and most of
the classes it names declare no serialVersionUID, so an upstream change to
any of them makes the file unreadable. That is the refresh's own work, not a
regression (docs/engine-refresh.md): when it is the only thing that fails,
this re-records the fixture with the test's own command, commits the file
alone on the checked-out branch, and runs the harness again. The exit code is
the last run's.

Anything else stays red. A failure that is not the unreadable fixture, a
fixture failure beside another failure, and a re-record that fails or changes
nothing all exit non-zero with no commit made. A harness that still fails on
the new file (the two tests resume it and assert on what they find) exits
non-zero too, with the fixture commit in place and the summary saying so.

Writes `rerecorded=<class that changed shape>` to $GITHUB_OUTPUT and a line to
$GITHUB_STEP_SUMMARY when it re-records.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MODULE = "Mage.Player.Seat"
FIXTURE = f"{MODULE}/src/test/resources/snapshots/foreign_permanent_exile.bin"
REPORTS = f"{MODULE}/target/surefire-reports"
FIXTURE_TEST = "SnapshotResumeTest"
UNREADABLE = "the fixture no longer reads"
RECORD = ("-Dtest=SnapshotResumeTest#recordForeignFixture", "-Dfullpod.recordForeignFixture=true")


def failures(reports: Path) -> list[tuple[str, str, str]]:
    """(class, test, message) for every failed or errored case in surefire's
    XML reports. A report that does not parse counts as a failure of its own,
    so a half-written file never reads as "nothing else failed"."""
    found = []
    for report in sorted(reports.glob("TEST-*.xml")):
        try:
            cases = ET.parse(report).getroot().iter("testcase")
        except ET.ParseError as err:
            found.append((report.name, "", f"unreadable report: {err}"))
            continue
        for case in cases:
            for kind in ("failure", "error"):
                for bad in case.findall(kind):
                    text = f"{bad.get('message') or ''} {bad.text or ''}"
                    found.append((case.get("classname") or "", case.get("name") or "", text))
    return found


def only_the_fixture(found: list[tuple[str, str, str]]) -> bool:
    """Whether the harness failed on the unreadable fixture and on nothing else."""
    return bool(found) and all(cls.split(".")[-1] == FIXTURE_TEST and UNREADABLE in text for cls, _, text in found)


def changed_class(found: list[tuple[str, str, str]]) -> str:
    """The serialized class Java refused, as the exception names it."""
    for _, _, text in found:
        m = re.search(r"InvalidClassException: ([\w.$]+)", text)
        if m:
            return m.group(1)
    return "a serialized class"


def _mvn(mage: Path, *extra: str) -> int:
    m2 = os.environ.get("FULLPOD_SEAT_M2") or str(Path.home() / ".m2-fullpod-engine" / "repository")
    cmd = ["mvn", "-B", f"-Dmaven.repo.local={m2}", "-Dmaven.build.cache.enabled=false", "test", "-pl", MODULE, *extra]
    print("$ " + " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=mage).returncode


def _harness(mage: Path) -> tuple[int, list[tuple[str, str, str]]]:
    # Reports from an earlier run in this tree (the resolver's own) would be
    # read as this run's when the build stops before any test.
    shutil.rmtree(mage / REPORTS, ignore_errors=True)
    code = _mvn(mage)
    return code, failures(mage / REPORTS)


def _git(mage: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=mage, capture_output=True, text=True, check=True).stdout


def _say(var: str, line: str) -> None:
    path = os.environ.get(var)
    if path:
        with open(path, "a") as f:
            f.write(line + "\n")


def main() -> int:
    mage, name = Path(sys.argv[1]).resolve(), sys.argv[2]
    code, found = _harness(mage)
    if code == 0:
        return 0
    for cls, test, text in found:
        print(f"failed: {cls}.{test}: {text.strip()[:300]}", flush=True)
    if not only_the_fixture(found):
        if any(UNREADABLE in text for _, _, text in found):
            print("::warning::the snapshot fixture no longer reads, and something else failed too: not re-recording it until the rest passes")
        return code
    cls = changed_class(found)
    print(f"::notice::the snapshot fixture no longer reads ({cls} changed shape) and nothing else failed: re-recording it", flush=True)
    if _mvn(mage, *RECORD) != 0:
        print("::error::re-recording the snapshot fixture failed")
        return 1
    if _git(mage, "status", "--porcelain", "--", FIXTURE).strip() == "":
        print("::error::the re-record left the snapshot fixture unchanged")
        return 1
    _git(mage, "add", "--", FIXTURE)
    _git(mage, "commit", "-q", "-m", f"Seat: the foreign snapshot re-recorded on {name} ({cls} changed shape)", "--", FIXTURE)
    sha = _git(mage, "rev-parse", "--short=12", "HEAD").strip()
    code, found = _harness(mage)
    for c, test, text in found:
        print(f"failed after the re-record: {c}.{test}: {text.strip()[:300]}", flush=True)
    verdict = "the harness passes on it" if code == 0 else "the harness still fails on it"
    _say("GITHUB_OUTPUT", f"rerecorded={cls}")
    _say("GITHUB_STEP_SUMMARY", f"The snapshot fixture was re-recorded ({cls} changed shape upstream), as its own commit {sha}; {verdict}.")
    return code


if __name__ == "__main__":
    sys.exit(main())

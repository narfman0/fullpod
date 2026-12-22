"""Take one artifact of this run into a directory, refusing any entry that
could land outside it (#131). Every job that holds a secret takes its
artifacts this way, never with actions/download-artifact: an artifact can be
made by untrusted code of the same run (any job that ran it before a
JavaScript action could read that action's ACTIONS_RUNTIME_TOKEN), and
download-artifact v4.3.0 wrote `x/../../escape` outside its path, so an
artifact could replace a later step's script or ~/.claude/settings.json.

    artifact.py <name> <dest>        this run's artifact <name>, exactly
    artifact.py --zip <file> <dest>  a zip already on disk (the tests)

The artifact is found by its exact name among this run's
(GITHUB_REPOSITORY, GITHUB_RUN_ID; the newest when a re-run made another,
as download-artifact takes it) and fetched with `gh api` (GH_TOKEN, which
needs `actions: read`); GitHub must have recorded a sha256 digest for it,
and its zip must match that digest. <dest> must not exist or be empty. Every entry is judged before
anything is written: a name that is absolute, holds a backslash or NUL,
has an empty, `.` or `..` part, a symlink or anything but a file or a
directory, two entries for one path, a file where another entry needs a
directory, more than MAX_ENTRIES entries or more than MAX_BYTES unpacked
(also counted while writing) — and nothing is written, <dest> is removed,
and it exits 1. Exit 3: no such artifact (the caller decides whether that
is an error). Run it with `python3 -I`, from the copy the job took before
it downloaded anything.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

MAX_BYTES = 2 * 1024**3
MAX_ENTRIES = 20000
NAME_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")


class Refused(Exception):
    pass


def _parts(name: str) -> tuple[list[str], bool]:
    """The path parts of an entry name and whether it names a directory."""
    if not name or "\x00" in name or "\\" in name:
        raise Refused(f"entry {name!r}: an empty name, a NUL or a backslash")
    if name.startswith("/"):
        raise Refused(f"entry {name!r}: an absolute path")
    is_dir = name.endswith("/")
    parts = name[:-1].split("/") if is_dir else name.split("/")
    for p in parts:
        if p in ("", ".", ".."):
            raise Refused(f"entry {name!r}: an empty, '.' or '..' part")
    if ":" in parts[0] and len(parts[0]) == 2:
        raise Refused(f"entry {name!r}: a drive letter")
    return parts, is_dir


def plan(zf: zipfile.ZipFile, max_bytes: int = MAX_BYTES) -> list[tuple[zipfile.ZipInfo, tuple[str, ...], bool]]:
    """Every entry judged, before anything is written."""
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise Refused(f"{len(infos)} entries (at most {MAX_ENTRIES})")
    seen: dict[tuple[str, ...], bool] = {}
    out = []
    total = 0
    for info in infos:
        parts, is_dir = _parts(info.filename)
        mode = info.external_attr >> 16
        if mode:
            kind = stat.S_IFMT(mode)
            if stat.S_ISLNK(mode):
                raise Refused(f"entry {info.filename!r}: a symlink")
            if kind and kind not in (stat.S_IFREG, stat.S_IFDIR):
                raise Refused(f"entry {info.filename!r}: not a file or a directory")
            if stat.S_ISDIR(mode):
                is_dir = True
        key = tuple(parts)
        if key in seen:
            raise Refused(f"entry {info.filename!r}: a second entry for one path")
        seen[key] = is_dir
        total += info.file_size
        if total > max_bytes:
            raise Refused(f"more than {max_bytes} bytes unpacked")
        out.append((info, key, is_dir))
    # No file where another entry needs a directory.
    for key, is_dir in seen.items():
        for i in range(1, len(key)):
            if seen.get(key[:i]) is False:
                raise Refused(f"entry {'/'.join(key)!r}: under {'/'.join(key[:i])!r}, which is a file")
    return out


def extract(zip_path: Path, dest: Path, max_bytes: int = MAX_BYTES) -> list[str]:
    """Unpack <zip_path> into <dest> (new or empty); the paths written."""
    if dest.is_symlink() or (dest.exists() and (not dest.is_dir() or any(dest.iterdir()))):
        raise Refused(f"{dest} exists and is not an empty directory")
    with zipfile.ZipFile(zip_path) as zf:
        entries = plan(zf, max_bytes)
        dest.mkdir(parents=True, exist_ok=True)
        root = dest.resolve()
        written = []
        total = 0
        try:
            for info, key, is_dir in entries:
                target = root.joinpath(*key)
                if is_dir:
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                # Every directory on the way is one made here (no entry is a
                # symlink); O_NOFOLLOW and O_EXCL hold even so.
                if root not in target.parent.resolve().parents and target.parent.resolve() != root:
                    raise Refused(f"entry {info.filename!r}: outside {dest}")
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
                with os.fdopen(fd, "wb") as out, zf.open(info) as src:
                    while chunk := src.read(1 << 20):
                        total += len(chunk)
                        if total > max_bytes:
                            raise Refused(f"more than {max_bytes} bytes unpacked")
                        out.write(chunk)
                written.append("/".join(key))
        except BaseException:
            shutil.rmtree(dest, ignore_errors=True)
            raise
    return written


def _gh(*args: str) -> bytes:
    return subprocess.run(["gh", "api", *args], check=True, stdout=subprocess.PIPE).stdout


def fetch(name: str, into: Path) -> Path | None:
    """This run's artifact <name> as a zip under <into>, or None."""
    if not name or not set(name) <= NAME_CHARS:
        raise Refused(f"artifact name {name!r} is not of the shape [A-Za-z0-9._-]+")
    repo = os.environ["GITHUB_REPOSITORY"]
    run = os.environ["GITHUB_RUN_ID"]
    listing = json.loads(_gh(f"repos/{repo}/actions/runs/{run}/artifacts?name={name}&per_page=100"))
    found = [a for a in listing.get("artifacts", []) if a.get("name") == name and not a.get("expired")]
    if not found:
        return None
    art = max(found, key=lambda a: int(a["id"]))
    zip_path = into / "artifact.zip"
    with open(zip_path, "wb") as f:
        subprocess.run(["gh", "api", f"repos/{repo}/actions/artifacts/{int(art['id'])}/zip"], check=True, stdout=f)
    # Every upload here records one (upload-artifact v4.4 and later); an
    # artifact without it is not taken (#133).
    want = art.get("digest") or ""
    if not want.startswith("sha256:"):
        raise Refused(f"artifact {name}: GitHub recorded no sha256 digest for it")
    got = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    if got != want.removeprefix("sha256:"):
        raise Refused(f"artifact {name}: the zip is not the one GitHub recorded (sha256 differs)")
    return zip_path


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 4 and argv[1] == "--zip":
            written = extract(Path(argv[2]), Path(argv[3]))
        elif len(argv) == 3:
            with tempfile.TemporaryDirectory() as tmp:
                zip_path = fetch(argv[1], Path(tmp))
                if zip_path is None:
                    print(f"artifact.py: this run has no artifact {argv[1]}", file=sys.stderr)
                    return 3
                written = extract(zip_path, Path(argv[2]))
        else:
            print("usage: artifact.py <name> <dest> | artifact.py --zip <file> <dest>", file=sys.stderr)
            return 2
    except Refused as e:
        print(f"::error::artifact.py: refused: {e}; nothing taken", file=sys.stderr)
        return 1
    except (zipfile.BadZipFile, subprocess.CalledProcessError, KeyError, ValueError, OSError) as e:
        print(f"::error::artifact.py: {type(e).__name__}: {e}; nothing taken", file=sys.stderr)
        return 1
    print(f"artifact.py: {len(written)} file(s) into {argv[-1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

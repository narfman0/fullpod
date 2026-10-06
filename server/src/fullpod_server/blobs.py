"""The blob layer: named byte strings in a bucket (docs/production.md step 5).

Two backends behind one small interface, chosen from the environment
(`from_env`):

- `S3Blobs`  — any S3-compatible bucket through `boto3`, when `BUCKET_NAME`
               is set. Credentials, endpoint and region are the standard
               AWS variables (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
               `AWS_ENDPOINT_URL_S3`, `AWS_REGION`) — what a provider's
               "create a bucket" sets on an app (Tigris on Fly), and what
               GCS's or AWS's own S3 API takes. Nothing provider-specific.
- `DirBlobs` — a directory, one file per key: tests, local dev, and any box
               without a bucket. `FULLPOD_BLOB_DIR`, default
               `$FULLPOD_HOME/bucket`.

The interface, for every caller (the game archive, the nightly store dump,
the engine log):

    blobs.put(key, data)    # bytes, stored verbatim; overwrites
    blobs.get(key)          # bytes; KeyError when there is no such key
    blobs.exists(key)       # bool
    blobs.list(prefix)      # sorted keys starting with prefix
    blobs.delete(key)       # a missing key is not an error

Keys are `/`-separated paths with no empty, `.` or `..` segment. Every
object this product writes is zstd-compressed at level 3 (`compress`,
`decompress`; Python 3.12 has no zstd of its own) and its key ends in
`.zst`, except a game's small `manifest.json`: so storing a log is
`blobs.put("engine/<date>.log.zst", compress(data))`.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import BinaryIO, Protocol

import zstandard

from fullpod_server.paths import home

LEVEL = 3
_CHUNK = 1 << 20
_BAD = re.compile(r"[\x00-\x1f\x7f\\]")


def compress(data: bytes) -> bytes:
    return zstandard.ZstdCompressor(level=LEVEL).compress(data)


def decompress(data: bytes) -> bytes:
    """Any zstd frame, whether or not it records its size (a streamed one doesn't)."""
    out = io.BytesIO()
    copy_decompressed(data, out)
    return out.getvalue()


def compress_file(path: Path) -> bytes:
    """A file's bytes, zstd-compressed, read in chunks (a stream may be tens of MB)."""
    out = io.BytesIO()
    with path.open("rb") as f, zstandard.ZstdCompressor(level=LEVEL).stream_writer(out, closefd=False) as w:
        for chunk in iter(lambda: f.read(_CHUNK), b""):
            w.write(chunk)
    return out.getvalue()


def copy_decompressed(data: bytes, out: BinaryIO) -> None:
    """Decompress `data` into the writable `out`, in chunks."""
    with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(data)) as r:
        for chunk in iter(lambda: r.read(_CHUNK), b""):
            out.write(chunk)


def check_key(key: str) -> str:
    parts = key.split("/")
    if not key or len(key.encode()) > 1024 or _BAD.search(key) or any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"bad blob key {key!r}")
    return key


class Blobs(Protocol):
    where: str  # what it is, for a CLI's output: "s3://bucket" or "dir:/path"

    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def list(self, prefix: str = "") -> list[str]: ...
    def delete(self, key: str) -> None: ...


class DirBlobs:
    """One file per key under `root`; a put is a write to a temporary file
    and a rename, so a reader never sees half an object."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.where = f"dir:{self.root}"

    def _path(self, key: str) -> Path:
        return self.root.joinpath(*check_key(key).split("/"))

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".put-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            raise KeyError(key) from None

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def list(self, prefix: str = "") -> list[str]:
        # Walk only the deepest directory the prefix names.
        head = prefix.rsplit("/", 1)[0] if "/" in prefix else ""
        base = self.root.joinpath(*head.split("/")) if head else self.root
        if not base.is_dir():
            return []
        out = []
        for dirpath, _dirs, files in os.walk(base):
            for name in files:
                if name.startswith(".put-"):
                    continue
                key = Path(dirpath, name).relative_to(self.root).as_posix()
                if key.startswith(prefix):
                    out.append(key)
        return sorted(out)

    def delete(self, key: str) -> None:
        path = self._path(key)
        path.unlink(missing_ok=True)
        # Leave no empty directories behind (a deleted game's prefix goes away).
        parent = path.parent
        while parent != self.root and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent

    def clear(self) -> None:
        """Tests only: everything gone."""
        shutil.rmtree(self.root, ignore_errors=True)


class S3Blobs:
    """An S3-compatible bucket through `boto3`, configured only by the
    standard AWS environment variables (module docstring)."""

    def __init__(self, bucket: str, client=None):
        self.bucket = bucket
        self.where = f"s3://{bucket}"
        if client is None:
            import boto3
            from botocore.config import Config

            endpoint = os.environ.get("AWS_ENDPOINT_URL_S3") or os.environ.get("AWS_ENDPOINT_URL") or None
            client = boto3.client(
                "s3",
                endpoint_url=endpoint,
                config=Config(retries={"max_attempts": 3, "mode": "standard"}, connect_timeout=10, read_timeout=60),
            )
        self.client = client

    @staticmethod
    def _missing(exc: Exception) -> bool:
        code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
        return code in ("404", "NoSuchKey", "NotFound")

    def put(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=check_key(key), Body=data)

    def get(self, key: str) -> bytes:
        from botocore.exceptions import ClientError

        try:
            obj = self.client.get_object(Bucket=self.bucket, Key=check_key(key))
        except ClientError as exc:
            if self._missing(exc):
                raise KeyError(key) from None
            raise
        return obj["Body"].read()

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=check_key(key))
        except ClientError as exc:
            if self._missing(exc):
                return False
            raise
        return True

    def list(self, prefix: str = "") -> list[str]:
        out = []
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            out += [o["Key"] for o in page.get("Contents") or []]
        return sorted(out)

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=check_key(key))


def blob_dir() -> Path:
    override = os.environ.get("FULLPOD_BLOB_DIR", "").strip()
    return Path(override).expanduser() if override else home() / "bucket"


def from_env() -> Blobs:
    """The bucket when `BUCKET_NAME` is set, else the directory backend."""
    bucket = os.environ.get("BUCKET_NAME", "").strip()
    if bucket:
        return S3Blobs(bucket)
    return DirBlobs(blob_dir())

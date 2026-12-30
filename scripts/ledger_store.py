"""Replay immutable SQLite segments in the order pinned by the Git tree."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import pathlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
import urllib.request
import zlib
from contextlib import closing
from typing import Iterable

REPOSITORY = "dzackgarza/formalization-corpus"
RELEASE = "filter-ledger-v1"
URL = f"https://github.com/{REPOSITORY}/releases/download"
DIRECTORY = pathlib.Path(__file__).resolve().parents[1] / "filtering" / "ledger"


def entries(root):
    index = root / "index.jsonl"
    if not index.is_file():
        if root == DIRECTORY:
            raise FileNotFoundError(index)
        return []
    result = [json.loads(line) for line in index.read_bytes().splitlines()]
    for entry in result:
        if not re.fullmatch(r"[0-9a-f]{64}", entry["asset"]) or entry["events"] <= 0:
            raise ValueError("invalid ledger index")
    return result


def release(number):
    volume = number // 500
    return RELEASE if not volume else f"{RELEASE}-{volume + 1}"


def database(root, asset, tag):
    name = asset + ".sqlite"
    draft = root / "pending" / name
    if draft.exists():
        return draft
    folder = root / "cache"
    path = folder / name
    if not path.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as staging:
            temp = pathlib.Path(staging) / name
            with (
                urllib.request.urlopen(f"{URL}/{tag}/{name}", timeout=120) as response,
                temp.open("wb") as out,
            ):
                shutil.copyfileobj(response, out)
            with temp.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != asset:
                    raise ValueError(f"ledger download checksum mismatch: {name}")
            temp.replace(path)
    return path


def read(root) -> Iterable[bytes]:
    for number, entry in enumerate(entries(root)):
        path = database(root, entry["asset"], release(number))
        digest = hashlib.sha256()
        total = count = 0
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            for first, data in db.execute(
                "SELECT first_event, data FROM blocks ORDER BY first_event"
            ):
                block = zlib.decompress(data)
                if first != count + 1 or not block.endswith(b"\n"):
                    raise ValueError(f"bad ledger block at {first} in {path}")
                count += block.count(b"\n")
                total += len(block)
                digest.update(block)
                yield from io.BytesIO(block)
        if (digest.hexdigest(), count, total) != (
            entry["stream_sha256"],
            entry["events"],
            entry["bytes"],
        ):
            raise ValueError(f"incomplete or corrupt ledger segment: {path}")


def append(root, lines):
    """Prepare a segment before publishing its pointer. A failed edit leaves the old index usable."""
    if not lines:
        return
    records = entries(root)
    folder = root / "pending"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as staging:
        path = pathlib.Path(staging) / "new.sqlite"
        digest = hashlib.sha256()
        count = total = 0
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE blocks(first_event INTEGER PRIMARY KEY, data BLOB NOT NULL)"
            )
            buffer = bytearray()
            for line in lines:
                buffer.extend(line)
                digest.update(line)
                total += len(line)
                if len(buffer) >= 1024 * 1024:
                    db.execute(
                        "INSERT INTO blocks VALUES (?, ?)",
                        (count + 1, zlib.compress(buffer, 3)),
                    )
                    count += buffer.count(b"\n")
                    buffer.clear()
            if buffer:
                db.execute(
                    "INSERT INTO blocks VALUES (?, ?)",
                    (count + 1, zlib.compress(buffer, 3)),
                )
                count += buffer.count(b"\n")
        with path.open("rb") as f:
            asset = hashlib.file_digest(f, "sha256").hexdigest()
        path.replace(folder / (asset + ".sqlite"))
        records.append(
            dict(
                asset=asset, events=count, bytes=total, stream_sha256=digest.hexdigest()
            )
        )
        index = pathlib.Path(staging) / "index.jsonl"
        index.write_text(
            "".join(json.dumps(row, sort_keys=True) + "\n" for row in records)
        )
        index.replace(root / "index.jsonl")


def publish(root):
    """Publish pending databases before pushing the commits that reference them."""
    for number, row in enumerate(entries(root)):
        path = root / "pending" / (row["asset"] + ".sqlite")
        if not path.is_file():
            continue
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != row["asset"]:
                raise ValueError(f"corrupt pending ledger: {path}")
        tag = release(number)
        if number and number % 500 == 0:
            available = subprocess.run(
                ["gh", "release", "view", tag, "--repo", REPOSITORY],
                stdout=subprocess.DEVNULL,
            )
            if available.returncode:
                subprocess.run(
                    [
                        "gh",
                        "release",
                        "create",
                        tag,
                        "--repo",
                        REPOSITORY,
                        "--latest=false",
                        "--title",
                        tag,
                        "--notes",
                        "Filtering ledger databases. See filtering/README.md.",
                    ],
                    check=True,
                )
        result = subprocess.run(
            ["gh", "release", "upload", tag, "--repo", REPOSITORY, str(path)]
        )
        if result.returncode:
            with urllib.request.urlopen(
                f"{URL}/{tag}/{path.name}", timeout=120
            ) as response:
                if hashlib.file_digest(response, "sha256").hexdigest() != row["asset"]:
                    result.check_returncode()
        (root / "cache").mkdir(exist_ok=True)
        path.replace(root / "cache" / path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["publish", "export"])
    if parser.parse_args().command == "publish":
        publish(DIRECTORY)
    else:
        import sys

        sys.stdout.buffer.writelines(read(DIRECTORY))

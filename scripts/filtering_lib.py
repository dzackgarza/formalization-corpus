#!/usr/bin/env python3
from __future__ import annotations

import csv
import hashlib
import json
import os
import pathlib
import re
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Any, Iterable

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE_TABLE = ROOT / "sources.tsv"
FILTER_ROOT = ROOT / "filtering"
CATALOG = FILTER_ROOT / "decision-catalog.json"
CURRENT = FILTER_ROOT / "current"
CURRENT_SHARD_MAX_BYTES = 40 * 1024 * 1024
LEDGER_DIR = FILTER_ROOT / "ledger"
LEGACY_LEDGER = FILTER_ROOT / "ledger.jsonl"
LEDGER_SHARD_MAX_BYTES = 40 * 1024 * 1024
DUPLICATES = FILTER_ROOT / "duplicate-aliases.json"
SNAPSHOT = FILTER_ROOT / "snapshot.json"

FORMAL_SUFFIXES: dict[str, tuple[str, ...]] = {
    "lean": (".lean",),
    "rocq": (".v",),
    "agda": (".agda", ".lagda", ".lagda.md", ".lagda.rst", ".lagda.tex"),
    "isabelle": (".thy",),
    "hol-light": (".ml", ".hl"),
    "hol4": (".sml", ".sig"),
    "mizar": (".miz",),
    "metamath": (".mm", ".mm0", ".mm1"),
    "acl2": (".lisp", ".lsp", ".acl2"),
    "pvs": (".pvs", ".prf"),
    "twelf": (".elf",),
    "rzk": (".rzk", ".rzk.md"),
}

SKIP_DIRS = {".git", ".lake", ".venv", "node_modules"}
DECL_RE = re.compile(
    rb"(?m)^\s*(?:private\s+|protected\s+|noncomputable\s+|unsafe\s+|partial\s+)*"
    rb"(?:theorem|lemma|def|abbrev|structure|class|instance|inductive|coinductive|axiom|example)\b"
)
IMPORT_LINE_RE = re.compile(rb"(?m)^\s*(?:public\s+)?import\s+")


@dataclass(frozen=True)
class Source:
    url: str
    directory: pathlib.Path
    proof_assistant: str
    transport: str
    sync_group: str
    discovered_via: str

    @property
    def repository(self) -> str:
        return self.directory.name

    @property
    def root(self) -> pathlib.Path:
        return ROOT / self.directory


def sources() -> list[Source]:
    out: list[Source] = []
    with SOURCE_TABLE.open(newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            out.append(
                Source(
                    url=row["url"],
                    directory=pathlib.Path(row["directory"]),
                    proof_assistant=row["proof_assistant"],
                    transport=row["transport"],
                    sync_group=row["sync_group"],
                    discovered_via=row["discovered_via"],
                )
            )
    return out


def source_revision(source: Source) -> str | None:
    if source.transport == "web-dir":
        return None
    try:
        return subprocess.check_output(
            ["git", "-C", str(source.root), "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def upstream_head(source: Source) -> str | None:
    """The upstream HEAD of a Git source, or None when the host has no public repository there.

    A source with no upstream HEAD is lapsed: it has no revision to follow, so it has no
    shard. The host says so as "Repository not found" to an authenticated request and by
    demanding credentials from an anonymous one. Any other `git ls-remote` failure gives
    no answer and raises.
    """
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}
    result = subprocess.run(
        ["git", "ls-remote", source.url, "HEAD"], env=env, text=True, capture_output=True
    )
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.split()[0]
    if "Repository not found" in result.stderr or "could not read Username" in result.stderr:
        return None
    raise SystemExit(f"{source.repository}: `git ls-remote {source.url} HEAD` failed: {result.stderr.strip()}")


def lapsed(source: Source) -> bool:
    """Whether the source is a Git source with no upstream HEAD, and so has no shard."""
    return source.transport != "web-dir" and upstream_head(source) is None


def is_formal_file(kind: str, path: pathlib.Path) -> bool:
    return any(path.name.endswith(suffix) for suffix in FORMAL_SUFFIXES[kind])


def is_readme(path: pathlib.Path) -> bool:
    return path.name.casefold().startswith("readme")


def is_nonformal_readme(kind: str, path: pathlib.Path) -> bool:
    """Return true only for README-like files outside the prover source language.

    A formal-source file such as ``README.lean``, ``README.thy``, or
    ``README.agda`` can contain declarations, theorem statements, examples, or
    proofs.  Its basename is therefore not an exclusion signal.
    """
    return is_readme(path) and not is_formal_file(kind, path)


def is_lean_build_metadata(path: pathlib.Path) -> bool:
    """Exclude only non-formal package metadata, never Lean programs such as lakefile.lean."""
    low = path.name.casefold()
    return low in {"lean-toolchain", "lake-manifest.json", "lakefile.toml"}


def is_acl2_useless_runes_report(path: pathlib.Path) -> bool:
    """Recognize ACL2 certification-generated useless-runes reports only.

    Do not generalize this to every formal-looking file under ``.sys``.  The
    current corpus evidence supports the exact ``*@useless-runes.lsp`` class;
    other ACL2 system artifacts need their own content-level decision.
    """
    return (
        ".sys" in pathlib.PurePosixPath(path.as_posix()).parts
        and path.name.casefold().endswith("@useless-runes.lsp")
    )


def is_whitespace_only_formal_source(raw: bytes) -> bool:
    """Recognize a nonempty formal-source file containing only whitespace.

    This deliberately does *not* treat comments as empty.  Comments, docstrings,
    module headers, or other prose can be useful retrieval signal even when a
    file owns no declaration.  The lossless class here is only nonempty bytes
    whose entire contents are whitespace.
    """
    return bool(raw) and not raw.strip()


def iter_files(source: Source) -> Iterable[pathlib.Path]:
    if not source.root.exists():
        return
    for directory, dirs, files in os.walk(source.root):
        dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
        base = pathlib.Path(directory)
        for name in files:
            path = base / name
            if path.is_file():
                yield path


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def load_catalog() -> dict[str, dict[str, Any]]:
    data = json.loads(CATALOG.read_text())
    if data.get("schema_version") != 1:
        raise ValueError("unsupported filtering decision catalog")
    decisions = data.get("decisions") or []
    by_id = {item["decision_id"]: item for item in decisions}
    if len(by_id) != len(decisions):
        raise ValueError("duplicate filtering decision id")
    return by_id


def load_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def filter_state_paths(path: pathlib.Path) -> list[pathlib.Path]:
    """Return the snapshot shards in order, or an explicitly supplied JSONL file."""
    if path.is_file():
        return [path]
    shards = sorted(path.glob("*.jsonl"))
    if not shards:
        raise ValueError(f"missing current filtering snapshot: {path}")
    for number, shard in enumerate(shards, start=1):
        if shard.name != f"{number:06d}.jsonl" or not shard.is_file():
            raise ValueError(f"invalid current filtering shard sequence: {shard}")
        size = shard.stat().st_size
        if size > CURRENT_SHARD_MAX_BYTES:
            raise ValueError(f"current filtering shard exceeds the size limit: {shard}")
        if size:
            with shard.open("rb") as handle:
                handle.seek(-1, os.SEEK_END)
                if handle.read(1) != b"\n":
                    raise ValueError(f"unterminated current filtering shard: {shard}")
        elif len(shards) != 1:
            raise ValueError(f"empty current filtering shard: {shard}")
    return shards


def load_filter_state(path: pathlib.Path) -> list[dict[str, Any]]:
    return [row for shard in filter_state_paths(path) for row in load_jsonl(shard)]


def filter_state_bytes(path: pathlib.Path) -> Iterable[bytes]:
    for shard in filter_state_paths(path):
        with shard.open("rb") as handle:
            yield from iter(lambda: handle.read(1024 * 1024), b"")


def filter_state_sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    for block in filter_state_bytes(path):
        digest.update(block)
    return digest.hexdigest()


def dump_filter_state(path: pathlib.Path, rows: Iterable[dict[str, Any]]) -> None:
    """Replace the current snapshot with bounded, consecutive JSONL shards."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as staging:
        stage = pathlib.Path(staging)
        number = 1
        size = 0
        handle = (stage / f"{number:06d}.jsonl").open("wb")
        try:
            for row in rows:
                line = (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode()
                if len(line) > CURRENT_SHARD_MAX_BYTES:
                    raise ValueError("one current filtering decision exceeds the shard-size limit")
                if size and size + len(line) > CURRENT_SHARD_MAX_BYTES:
                    handle.close()
                    number += 1
                    handle = (stage / f"{number:06d}.jsonl").open("wb")
                    size = 0
                handle.write(line)
                size += len(line)
        finally:
            handle.close()
        path.mkdir(exist_ok=True)
        retained = {shard.name for shard in stage.iterdir()}
        for name in sorted(retained):
            os.replace(stage / name, path / name)
        for shard in path.glob("*.jsonl"):
            if shard.name not in retained:
                shard.unlink()


def filter_ledger_paths() -> list[pathlib.Path]:
    """Return filtering-ledger shards in replay order.

    ``LEGACY_LEDGER`` is accepted only as a read fallback so historical clones
    remain inspectable during the storage migration.  New writes require the
    sharded directory and never append to the legacy monolith.
    """
    shards = sorted(LEDGER_DIR.glob("*.jsonl")) if LEDGER_DIR.is_dir() else []
    if shards:
        return shards
    if LEGACY_LEDGER.is_file():
        return [LEGACY_LEDGER]
    return []


def iter_filter_ledger() -> Iterable[dict[str, Any]]:
    for path in filter_ledger_paths():
        yield from load_jsonl(path)


def load_filter_ledger() -> list[dict[str, Any]]:
    return list(iter_filter_ledger())


def append_filter_ledger(events: Iterable[dict[str, Any]]) -> None:
    """Append filtering events to bounded JSONL shards without changing order."""
    encoded = [
        (json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n").encode()
        for event in events
    ]
    if not encoded:
        return
    if LEGACY_LEDGER.exists():
        raise RuntimeError(
            f"legacy filtering ledger still exists at {LEGACY_LEDGER}; migrate it before appending"
        )
    if any(len(line) > LEDGER_SHARD_MAX_BYTES for line in encoded):
        raise ValueError("one filtering-ledger event exceeds the shard-size limit")

    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    shards = sorted(LEDGER_DIR.glob("*.jsonl"))
    if shards:
        last = shards[-1]
        try:
            shard_number = int(last.stem)
        except ValueError as exc:
            raise ValueError(f"invalid filtering-ledger shard name: {last}") from exc
        current_size = last.stat().st_size
    else:
        shard_number = 1
        last = LEDGER_DIR / f"{shard_number:06d}.jsonl"
        current_size = 0

    handle = last.open("ab")
    try:
        for line in encoded:
            if current_size and current_size + len(line) > LEDGER_SHARD_MAX_BYTES:
                handle.close()
                shard_number += 1
                last = LEDGER_DIR / f"{shard_number:06d}.jsonl"
                handle = last.open("ab")
                current_size = 0
            handle.write(line)
            current_size += len(line)
    finally:
        handle.close()


def dump_jsonl(path: pathlib.Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")


def strip_lean_comments(raw: bytes) -> bytes:
    """Remove nested Lean comments for import-only candidate discovery.

    This is only a cheap prefilter.  The final decision is made by tree-sitter.
    """
    out = bytearray()
    i = 0
    block_depth = 0
    line_comment = False
    n = len(raw)
    while i < n:
        if line_comment:
            if raw[i] == 10:
                out.append(10)
                line_comment = False
            i += 1
            continue
        if block_depth:
            if i + 1 < n and raw[i : i + 2] == b"/-":
                block_depth += 1
                i += 2
                continue
            if i + 1 < n and raw[i : i + 2] == b"-/":
                block_depth -= 1
                i += 2
                continue
            if raw[i] == 10:
                out.append(10)
            i += 1
            continue
        if i + 1 < n and raw[i : i + 2] == b"--":
            line_comment = True
            i += 2
            continue
        if i + 1 < n and raw[i : i + 2] == b"/-":
            block_depth = 1
            i += 2
            continue
        out.append(raw[i])
        i += 1
    return bytes(out)


def lean_import_only_candidate(raw: bytes) -> bool:
    if not IMPORT_LINE_RE.search(raw) or DECL_RE.search(raw):
        return False
    stripped = strip_lean_comments(raw)
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    return bool(lines) and all(
        re.match(rb"^(?:public\s+)?import\b", line) is not None for line in lines
    )


def verify_lean_import_only(paths: list[pathlib.Path]) -> tuple[set[pathlib.Path], dict[str, Any]]:
    """Tree-sitter verify candidate files contain only imports/comments."""
    if not paths:
        return set(), {"parser": "tree-sitter-lean", "candidates": 0, "rejected": 0}
    parser = ROOT / ".ast-grep" / "lean.so"
    if not parser.is_file():
        raise FileNotFoundError(f"Lean parser is unavailable: {parser}")
    with tempfile.TemporaryDirectory() as directory:
        tmp = pathlib.Path(directory)
        paths_file = tmp / "paths.txt"
        paths_file.write_text("".join(str(path) + "\n" for path in paths))
        query_file = tmp / "nonimport.scm"
        query_file.write_text(
            '((module (_) @top)\n'
            ' (#not-match? @top "^(public[[:space:]]+)?import\\\\b|^--|^/-"))\n'
            '(ERROR) @error\n'
        )
        proc = subprocess.run(
            [
                "tree-sitter", "query", "-l", str(parser), "--lang-name", "lean",
                "--paths", str(paths_file), str(query_file),
            ],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "tree-sitter import-only verification failed")
        rejected: set[pathlib.Path] = set()
        current: pathlib.Path | None = None
        for line in proc.stdout.splitlines():
            if line and not line.startswith(" "):
                current = pathlib.Path(line)
            elif current is not None and line.lstrip().startswith("pattern:"):
                rejected.add(current)
        accepted = set(paths) - rejected
        return accepted, {
            "parser": "tree-sitter-lean",
            "parser_sha256": sha256_file(parser),
            "candidates": len(paths),
            "rejected": len(rejected),
            "accepted": len(accepted),
        }

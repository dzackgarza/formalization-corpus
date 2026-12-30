#!/usr/bin/env python3
"""Manage disposable source hydration around the remotely persistent Zoekt index.

`sources.tsv` is the source identity manifest.  Source checkouts are a cache: they may
be removed after their content has been audited/indexed.  The connector/workstation does
not retain a full index: it stages only the repository shard currently being rebuilt and
atomically installs that shard on the search host.  Persistent artifacts are the committed
review catalogue/ledger and the search host's Zoekt shard set.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Iterable
from functools import lru_cache

from filtering_lib import CURRENT, ROOT, SOURCE_TABLE, Source, iter_files, load_filter_state, sha256_file, sources, upstream_head
from repository_review_lib import BATCHES, load_catalogue_index, load_review_history, load_unit_file_records, load_units, unit_state
from source_git import source_git_environment

PRIMARY_VIEW = ROOT / ".index-primary"
METADATA_VIEW = ROOT / ".index-metadata"
PENDING_TABLE = ROOT / "pending-sources.tsv"
RECORDS = ("filtering", SOURCE_TABLE.name, PENDING_TABLE.name)
REMOTE_HOST = os.environ.get("FORMALIZATION_INDEX_HOST", "zack@159.223.102.204")
REMOTE_INDEX = os.environ.get("FORMALIZATION_INDEX_DIR", "lean-corpus/index")
REMOTE_PROVENANCE = f"{REMOTE_INDEX}-provenance"


@lru_cache(maxsize=1)
def source_map() -> dict[str, Source]:
    return {source.repository: source for source in sources()}


@lru_cache(maxsize=1)
def campaign_catalogue_map() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in load_catalogue_index():
        data = json.loads((ROOT / row["catalogue_file"]).read_text())
        data = {**data, "inventory_status": row.get("inventory_status", "active")}
        out[str(data["repository"])] = data
    return out


@lru_cache(maxsize=1)
def catalogue_map() -> dict[str, dict[str, Any]]:
    return {
        repository: data
        for repository, data in campaign_catalogue_map().items()
        if data.get("inventory_status", "active") == "active"
    }


@lru_cache(maxsize=1)
def campaign_source_map() -> dict[str, Source]:
    return {
        repository: Source(
            url=str(data["url"]),
            directory=pathlib.Path(str(data["directory"])),
            proof_assistant=str(data["proof_assistant"]),
            transport=str(data["transport"]),
            sync_group=str(data["sync_group"]),
            discovered_via=str(data["discovered_via"]),
        )
        for repository, data in campaign_catalogue_map().items()
    }


def retired_repository_names() -> set[str]:
    return {
        repository
        for repository, data in campaign_catalogue_map().items()
        if data.get("inventory_status") == "retired"
    }


def batch_repositories(batch_id: str) -> list[str]:
    rows = [json.loads(line) for line in BATCHES.read_text().splitlines() if line.strip()]
    batch = next((row for row in rows if row.get("batch_id") == batch_id), None)
    if batch is None:
        raise SystemExit(f"unknown review batch {batch_id}")
    return sorted(set(map(str, batch.get("repositories", []))))


def select_repositories(
    repositories: list[str], batch: str | None, *, allow_retired: bool = False
) -> list[str]:
    selected = set(repositories)
    if batch:
        selected.update(batch_repositories(batch))
    known = campaign_source_map() if allow_retired else source_map()
    unknown = sorted(selected - set(known))
    if unknown:
        kind = "campaign" if allow_retired else "active"
        raise SystemExit(f"unknown {kind} repositories: {unknown}")
    if not selected:
        raise SystemExit("select at least one --repository or --batch")
    return sorted(selected)


def proof_globs(kind: str) -> list[str]:
    table = {
        "lean": ["/**/*.lean", "/lakefile.*", "/lean-toolchain", "/lake-manifest.json"],
        "rocq": ["/**/*.v"],
        "agda": ["/**/*.agda", "/**/*.lagda*"],
        "isabelle": ["/**/*.thy"],
        "hol-light": ["/**/*.ml", "/**/*.hl"],
        "hol4": ["/**/*.sml", "/**/*.sig"],
        "mizar": ["/**/*.miz"],
        "metamath": ["/**/*.mm", "/**/*.mm0", "/**/*.mm1"],
        "acl2": ["/**/*.lisp", "/**/*.lsp", "/**/*.acl2"],
        "pvs": ["/**/*.pvs", "/**/*.prf"],
        "twelf": ["/**/*.elf"],
        "rzk": ["/**/*.rzk", "/**/*.rzk.md"],
    }
    try:
        return table[kind]
    except KeyError as exc:
        raise SystemExit(f"unsupported proof assistant for hydration: {kind}") from exc


def run_git(args: list[str], *, cwd: pathlib.Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    with source_git_environment(args, cwd=cwd) as env:
        return subprocess.run(["git", *args], cwd=cwd, env=env, text=True, check=check, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def ensure_clean(source: Source) -> None:
    tracked = run_git(
        ["-C", str(source.root), "status", "--porcelain=v1", "--untracked-files=no"]
    ).stdout
    if tracked.strip():
        raise SystemExit(f"refusing to alter dirty source cache {source.repository}:\n{tracked}")
    untracked = run_git(
        ["-C", str(source.root), "ls-files", "--others", "--exclude-standard", "--directory"]
    ).stdout.splitlines()
    if untracked:
        raise SystemExit(
            f"refusing to alter source cache {source.repository} with untracked material: "
            f"{untracked[0]}"
        )


def write_one_source_manifest(source: Source) -> pathlib.Path:
    handle = tempfile.NamedTemporaryFile("w", delete=False, prefix="formalization-source-", suffix=".tsv")
    path = pathlib.Path(handle.name)
    with handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["url", "directory", "proof_assistant", "transport", "sync_group", "discovered_via"])
        writer.writerow([
            source.url,
            source.directory.as_posix(),
            source.proof_assistant,
            source.transport,
            source.sync_group,
            source.discovered_via,
        ])
    return path


def configure_sparse(source: Source) -> None:
    if source.transport == "web-dir":
        return
    patterns = ["/*", "!/*/", *proof_globs(source.proof_assistant), "/README*"]
    run_git(["-C", str(source.root), "sparse-checkout", "set", "--no-cone", *patterns])


def checkout_revision(source: Source, revision: str | None, *, latest: bool) -> None:
    if source.transport == "web-dir":
        return
    ensure_clean(source)
    run_git(["-C", str(source.root), "remote", "set-url", "origin", source.url], check=False)
    configure_sparse(source)
    if latest:
        run_git(["-C", str(source.root), "fetch", "--prune", "--depth", "1", "origin", "HEAD"])
        run_git(["-C", str(source.root), "checkout", "--detach", "-q", "FETCH_HEAD"])
        return
    if not revision:
        raise SystemExit(f"{source.repository}: catalogue has no pin-able Git revision; use --latest only when intentionally refreshing intake")
    current = run_git(["-C", str(source.root), "rev-parse", "HEAD"]).stdout.strip()
    if current != revision:
        run_git(["-C", str(source.root), "fetch", "--depth", "1", "origin", revision])
        run_git(["-C", str(source.root), "checkout", "--detach", "-q", revision])
    configure_sparse(source)


def hydrate(repository: str, *, latest: bool) -> None:
    source = source_map()[repository]
    catalogue = catalogue_map().get(repository, {})
    revision = catalogue.get("source_revision")
    if source.root.exists() and source.transport != "web-dir" and not (source.root / ".git").exists():
        raise SystemExit(f"{repository}: source path exists but is not the expected nested Git checkout: {source.root}")
    if not source.root.exists():
        source.root.parent.mkdir(parents=True, exist_ok=True)
        manifest = write_one_source_manifest(source)
        try:
            env = dict(os.environ)
            env["SYNC_GROUP"] = "all"
            subprocess.run([str(ROOT / "sync-manifest.zsh"), str(manifest)], cwd=ROOT, env=env, check=True)
        finally:
            manifest.unlink(missing_ok=True)
    if source.transport != "web-dir":
        checkout_revision(source, str(revision) if revision else None, latest=latest)
    print(f"hydrated {repository}: {source.root.relative_to(ROOT)}")


def manifest_material(repository: str) -> dict[str, tuple[int, str]]:
    units = [unit for unit in load_units(active_only=True).values() if unit["repository"] == repository]
    out: dict[str, tuple[int, str]] = {}
    for unit in units:
        for row in load_unit_file_records(unit):
            path = str(row["path"])
            if path in out:
                raise SystemExit(f"{repository}: duplicate catalogue path {path}")
            out[path] = (int(row["size_bytes"]), str(row["sha256"]))
    return out


def verify_web_material(source: Source) -> None:
    expected = manifest_material(source.repository)
    actual: dict[str, tuple[int, str]] = {}
    for path in iter_files(source):
        rel = path.relative_to(source.root).as_posix()
        actual[rel] = (path.stat().st_size, sha256_file(path))
    if actual != expected:
        missing = sorted(set(expected) - set(actual))[:5]
        extra = sorted(set(actual) - set(expected))[:5]
        changed = sorted(path for path in set(actual) & set(expected) if actual[path] != expected[path])[:5]
        raise SystemExit(
            f"refusing to dehydrate changed web-dir source {source.repository}; "
            f"missing={missing} extra={extra} changed={changed}"
        )


def dehydrate(repository: str) -> None:
    source = campaign_source_map()[repository]
    retired = repository in retired_repository_names()
    if not source.root.exists():
        for root in (PRIMARY_VIEW, METADATA_VIEW):
            shutil.rmtree(root / repository, ignore_errors=True)
        print(f"already dehydrated {repository}")
        return
    catalogue = campaign_catalogue_map().get(repository)
    if catalogue is None:
        raise SystemExit(f"{repository}: no committed campaign catalogue; refusing to discard uncatalogued intake")
    remote = remote_shard_names(repository)
    if retired and remote:
        raise SystemExit(
            f"{repository}: retired source still has {len(remote)} remote shard(s); "
            "remove them via source-cache reindex before dehydration"
        )
    if not retired and not remote:
        raise SystemExit(
            f"{repository}: no persistent Zoekt shard exists on {REMOTE_HOST}; "
            "refusing to dehydrate unindexed source"
        )
    if source.transport == "web-dir":
        verify_web_material(source)
    else:
        if not (source.root / ".git").is_dir():
            raise SystemExit(f"{repository}: expected nested Git checkout at {source.root}")
        ensure_clean(source)
        expected_revision = catalogue.get("source_revision")
        actual_revision = run_git(["-C", str(source.root), "rev-parse", "HEAD"]).stdout.strip()
        if expected_revision and actual_revision != expected_revision:
            raise SystemExit(
                f"refusing to dehydrate {repository}: checkout revision {actual_revision} != "
                f"catalogued revision {expected_revision}; refresh/audit the catalogue first"
            )
    for root in (PRIMARY_VIEW, METADATA_VIEW):
        shutil.rmtree(root / repository, ignore_errors=True)
    shutil.rmtree(source.root)
    if retired:
        print(f"dehydrated retired {repository}; frozen review catalogue retained and remote shard absent")
    else:
        print(f"dehydrated {repository}; persistent review records and remote Zoekt shards retained")



def preflight_dehydrate(repository: str) -> None:
    source = campaign_source_map()[repository]
    retired = repository in retired_repository_names()
    if not source.root.exists():
        return
    catalogue = campaign_catalogue_map().get(repository)
    if catalogue is None:
        raise SystemExit(f"{repository}: no committed campaign catalogue")
    remote = remote_shard_names(repository)
    if retired and remote:
        raise SystemExit(f"{repository}: retired source still has remote Zoekt shards")
    if not retired and not remote:
        raise SystemExit(f"{repository}: no persistent Zoekt shard exists on {REMOTE_HOST}")
    if source.transport == "web-dir":
        verify_web_material(source)
        return
    if not (source.root / ".git").is_dir():
        raise SystemExit(f"{repository}: expected nested Git checkout at {source.root}")
    ensure_clean(source)
    expected_revision = catalogue.get("source_revision")
    actual_revision = run_git(["-C", str(source.root), "rev-parse", "HEAD"]).stdout.strip()
    if expected_revision and actual_revision != expected_revision:
        raise SystemExit(
            f"{repository}: checkout revision {actual_revision} != catalogued revision {expected_revision}"
        )


def dehydrate_all() -> None:
    names = sorted(source_map())
    for repository in names:
        preflight_dehydrate(repository)
    for repository in names:
        dehydrate(repository)
    print(f"dehydrated all {len(names)} active source caches")


def gc_source_cache() -> None:
    """Dehydrate every currently safe/indexed cache; keep active intake resident."""
    safe: list[str] = []
    kept: list[tuple[str, str]] = []
    for repository in sorted(source_map()):
        try:
            preflight_dehydrate(repository)
        except SystemExit as exc:
            kept.append((repository, str(exc)))
        else:
            if source_map()[repository].root.exists():
                safe.append(repository)
    for repository in safe:
        dehydrate(repository)
    for repository, reason in kept:
        print(f"kept {repository}: {reason}")
    print(f"source cache gc: dehydrated={len(safe)} kept={len(kept)}")

def remote_command(args: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    command = " ".join(shlex.quote(arg) for arg in args)
    return subprocess.run(
        ["ssh", "-o", "BatchMode=yes", REMOTE_HOST, command],
        text=True,
        input=input_text,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


@lru_cache(maxsize=1)
def remote_shard_inventory() -> tuple[str, ...]:
    result = remote_command(
        [
            "find",
            REMOTE_INDEX,
            "-maxdepth",
            "1",
            "-type",
            "f",
            "-name",
            "*.zoekt",
            "-printf",
            "%f\\n",
        ]
    )
    return tuple(sorted(line for line in result.stdout.splitlines() if line))


def remote_shard_names(repository: str) -> list[str]:
    prefix = f"{repository}_v"
    return [name for name in remote_shard_inventory() if name.startswith(prefix)]


@lru_cache(maxsize=1)
def filter_rows_by_repository() -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for row in load_filter_state(CURRENT):
        out.setdefault(str(row["repository"]), []).append(row)
    return out


def index_key(repository: str) -> str:
    """Digest of every committed input that decides a repository's primary shard."""
    inputs = {
        "catalogue": campaign_catalogue_map()[repository],
        "filter": sorted(
            filter_rows_by_repository().get(repository, []),
            key=lambda row: str(row["file"]),
        ),
    }
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def remote_provenance() -> dict[str, dict[str, Any]]:
    remote_command(["mkdir", "-p", REMOTE_PROVENANCE])
    result = remote_command(
        ["find", REMOTE_PROVENANCE, "-maxdepth", "1", "-name", "*.json", "-exec", "cat", "{}", "+"]
    )
    records = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    return {str(record["repository"]): record for record in records}


def publish_repository_shards(repository: str, staged: list[pathlib.Path]) -> None:
    if not staged:
        raise SystemExit(f"{repository}: refusing to publish an empty shard set")
    token = uuid.uuid4().hex
    remote_stage = f"{REMOTE_INDEX}.incoming-{repository}-{token}"
    remote_command(["mkdir", "-p", remote_stage])
    try:
        subprocess.run(
            ["rsync", "-a", "--partial", *map(str, staged), f"{REMOTE_HOST}:{remote_stage}/"],
            cwd=ROOT,
            check=True,
        )
        transaction = r"""import json
import os
import pathlib
import shutil
import sys

index = pathlib.Path(sys.argv[1])
stage = pathlib.Path(sys.argv[2])
repository = sys.argv[3]
new = sorted(stage.glob(f"{repository}_v*.zoekt"))
if not new:
    raise SystemExit(f"{repository}: remote staging directory contains no shards")
index.mkdir(parents=True, exist_ok=True)
backup = stage.parent / f"{stage.name}.backup"
backup.mkdir(parents=True, exist_ok=False)
old = sorted(index.glob(f"{repository}_v*.zoekt"))
old_names = {path.name for path in old}
new_names = {path.name for path in new}
try:
    # Hard-link the old shard set into the backup directory first. Replacing a shard
    # then becomes one atomic rename while rollback still has the previous inode.
    for path in old:
        os.link(path, backup / path.name)
    for path in new:
        os.replace(path, index / path.name)
    # Shard splitting can change the filename set. Remove obsolete old pieces only
    # after every replacement/new piece is installed.
    for name in old_names - new_names:
        (index / name).unlink(missing_ok=True)
    provenance = pathlib.Path(sys.argv[4])
    provenance.mkdir(parents=True, exist_ok=True)
    record = json.loads(sys.argv[5])
    record["shards"] = sorted(new_names)
    partial = provenance / f".{repository}.json.part"
    partial.write_text(json.dumps(record, sort_keys=True) + "\n")
    os.replace(partial, provenance / f"{repository}.json")
except BaseException:
    for name in new_names:
        (index / name).unlink(missing_ok=True)
    for path in backup.glob(f"{repository}_v*.zoekt"):
        os.replace(path, index / path.name)
    raise
else:
    shutil.rmtree(backup)
    shutil.rmtree(stage)
"""
        command = " ".join(
            shlex.quote(arg)
            for arg in [
                "python3",
                "-",
                REMOTE_INDEX,
                remote_stage,
                repository,
                REMOTE_PROVENANCE,
                json.dumps(
                    {
                        "repository": repository,
                        "index_key": index_key(repository),
                        "source_revision": campaign_catalogue_map()[repository].get("source_revision"),
                    }
                ),
            ]
        )
        subprocess.run(
            ["ssh", "-o", "BatchMode=yes", REMOTE_HOST, command],
            text=True,
            input=transaction,
            check=True,
        )
    except BaseException:
        remote_command(["rm", "-rf", remote_stage])
        raise
    remote_shard_inventory.cache_clear()
    remote = remote_shard_names(repository)
    if len(remote) != len(staged):
        raise SystemExit(
            f"{repository}: remote shard replacement count mismatch: "
            f"staged={len(staged)} remote={len(remote)}"
        )


def remove_repository_shards(repository: str) -> None:
    names = remote_shard_names(repository)
    if not names:
        print(f"{repository}: remote shard already absent")
        return
    remote_command(
        [
            "rm",
            "-f",
            *[f"{REMOTE_INDEX}/{name}" for name in names],
            f"{REMOTE_PROVENANCE}/{repository}.json",
        ]
    )
    remote_shard_inventory.cache_clear()
    remaining = remote_shard_names(repository)
    if remaining:
        raise SystemExit(f"{repository}: remote shard deletion incomplete: {remaining}")
    print(f"{repository}: removed {len(names)} remote shard(s)")


def status(repositories: Iterable[str] | None = None) -> None:
    src = campaign_source_map() if repositories is not None else source_map()
    names = list(repositories) if repositories is not None else sorted(src)
    hydrated = 0
    for repository in names:
        source = src[repository]
        resident = source.root.exists()
        hydrated += int(resident)
        shards = remote_shard_names(repository)
        state = "hydrated" if resident else "ghost"
        if repository in retired_repository_names():
            state = "retired-" + state
        print(
            f"{repository}\t{state}\tremote_shards={len(shards)}\tpath={source.directory}"
        )
    print(f"summary hydrated={hydrated} ghost={len(names)-hydrated} selected={len(names)}")


def ensure_zoekt_index() -> pathlib.Path:
    binary = ROOT / "bin" / "zoekt-index"
    if binary.is_file():
        return binary
    source = ROOT / "tools" / "sourcegraph__zoekt"
    if not source.is_dir():
        raise SystemExit("Zoekt source is absent; run `just build-zoekt` after hydrating tools")
    binary.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["go", "build", "-o", str(binary), "./cmd/zoekt-index"], cwd=source, check=True)
    return binary


def materialize(repositories: list[str]) -> None:
    cmd = ["python", str(ROOT / "scripts" / "materialize-index-views.py")]
    for repository in repositories:
        cmd.extend(["--repository", repository])
    subprocess.run(cmd, cwd=ROOT, check=True)


def reindex(repositories: list[str], *, keep_views: bool, validate_published: bool = True) -> None:
    active = [repository for repository in repositories if repository in source_map()]
    retired = [repository for repository in repositories if repository in retired_repository_names()]
    unknown = sorted(set(repositories) - set(active) - set(retired))
    if unknown:
        raise SystemExit(f"unknown campaign repositories: {unknown}")

    binary = ensure_zoekt_index() if active else None
    for repository in active:
        try:
            materialize([repository])
            view = PRIMARY_VIEW / repository
            if not view.is_dir():
                raise SystemExit(f"missing materialized primary view for {repository}")
            staging = pathlib.Path(tempfile.mkdtemp(prefix=f".zoekt-stage-{repository}-", dir=ROOT))
            try:
                assert binary is not None
                subprocess.run(
                    [str(binary), "-large_file", "**/*.prf", "-index", str(staging), str(view)],
                    cwd=ROOT,
                    check=True,
                )
                staged = sorted(staging.glob(f"{repository}_v*.zoekt"))
                if not staged:
                    raise SystemExit(f"staged reindex produced no shard for {repository}")
                publish_repository_shards(repository, staged)
                print(
                    f"reindexed {repository}: {len(staged)} shard(s) published to "
                    f"{REMOTE_HOST}:{REMOTE_INDEX}"
                )
            finally:
                shutil.rmtree(staging, ignore_errors=True)
        finally:
            if not keep_views:
                shutil.rmtree(PRIMARY_VIEW / repository, ignore_errors=True)
                shutil.rmtree(METADATA_VIEW / repository, ignore_errors=True)
    for repository in retired:
        remove_repository_shards(repository)
    if validate_published:
        subprocess.run(["python", str(ROOT / "scripts" / "check-published.py")], cwd=ROOT, check=True)


def seed_all(*, fresh: bool) -> None:
    if not fresh:
        raise SystemExit(
            "full-corpus seed rewrites the remote production shard set in place; "
            "pass --fresh only for an intentional complete reseed"
        )
    names = sorted(source_map())
    for number, repository in enumerate(names, start=1):
        print(f"seed {number}/{len(names)} {repository}")
        hydrate(repository, latest=False)
        try:
            reindex([repository], keep_views=False, validate_published=False)
        except BaseException:
            print(f"seed failed at {repository}; leaving that source hydrated for inspection")
            raise
        dehydrate(repository)
    subprocess.run(["python", str(ROOT / "scripts" / "check-published.py")], cwd=ROOT, check=True)
    print(
        f"seed complete: {len(names)} repositories published to {REMOTE_HOST}:{REMOTE_INDEX}; "
        "all source caches dehydrated"
    )


def upstream_moved() -> tuple[list[str], list[str], list[str]]:
    """Git sources to track, lapsed sources, and sources whose upstream gave no answer.

    A source moves when its upstream HEAD or URL differs from its catalogue. A source
    lapses when its upstream has no HEAD.
    """
    catalogue = catalogue_map()
    tracked = [source for source in source_map().values() if source.transport != "web-dir"]

    def probe(source: Source) -> tuple[Source, str | None, str | None]:
        try:
            return source, upstream_head(source), None
        except SystemExit as exc:
            return source, None, str(exc)

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(probe, tracked))
    moved: list[str] = []
    lapsed: list[str] = []
    unanswered: list[str] = []
    for source, head, error in results:
        recorded = catalogue.get(source.repository, {})
        if error is not None:
            print(error)
            unanswered.append(source.repository)
        elif head is None:
            lapsed.append(source.repository)
        elif head != recorded.get("source_revision") or source.url != recorded.get("url"):
            moved.append(source.repository)
    return sorted(moved), sorted(lapsed), sorted(unanswered)


def run_script(*args: str) -> None:
    subprocess.run(["python", str(ROOT / "scripts" / args[0]), *args[1:]], cwd=ROOT, check=True)


def track_upstream(repository: str, *, commit: bool) -> None:
    """Move one hydrated source to its upstream HEAD and re-derive its filtering record."""
    hydrate(repository, latest=True)
    run_script("build-filter-state.py", "--repository", repository, "--allow-dirty")
    run_script("repository-review.py", "build", "--repository", repository)
    run_script("refresh-review-filter-state.py", "--repository", repository, "--allow-dirty")
    run_script("repository-review.py", "validate")
    run_script("validate-filter-state.py")
    forget_records()
    if commit:
        revision = catalogue_map()[repository]["source_revision"]
        commit_records(f"chore(corpus): Track upstream {repository} at {revision[:12]}")


def forget_records() -> None:
    """Drop every cached reading of the committed tables and of the search host."""
    for cached in (
        source_map,
        campaign_catalogue_map,
        catalogue_map,
        campaign_source_map,
        filter_rows_by_repository,
        remote_shard_inventory,
    ):
        cached.cache_clear()


def commit_records(message: str) -> None:
    subprocess.run(["git", "add", "--all", *RECORDS], cwd=ROOT, check=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=ROOT, check=True)


def move_row(repository: str, origin: pathlib.Path, target: pathlib.Path) -> None:
    """Move the row of one source between the active table and the candidate table."""
    header, *rows = origin.read_text().splitlines()
    chosen = [row for row in rows if pathlib.PurePosixPath(row.split("\t")[1]).name == repository]
    if len(chosen) != 1:
        raise SystemExit(f"{repository}: {len(chosen)} rows in {origin.name}, expected one")
    target_header, *target_rows = target.read_text().splitlines()
    if target_header != header:
        raise SystemExit(f"{origin.name} and {target.name} have different columns")
    url = chosen[0].split("\t")[0].lower()
    place = next((i for i, row in enumerate(target_rows) if row.split("\t")[0].lower() > url), len(target_rows))
    target_rows.insert(place, chosen[0])
    rows.remove(chosen[0])
    origin.write_text("\n".join([header, *rows]) + "\n")
    target.write_text("\n".join([target_header, *target_rows]) + "\n")
    forget_records()


def candidate_name(candidate: str) -> str:
    """The index identifier of a candidate given by URL or by identifier."""
    wanted = candidate.rstrip("/").removesuffix(".git").lower()
    for row in PENDING_TABLE.read_text().splitlines()[1:]:
        url, directory = row.split("\t")[:2]
        name = pathlib.PurePosixPath(directory).name
        if wanted in (url.rstrip("/").removesuffix(".git").lower(), name.lower()):
            return name
    raise SystemExit(f"{candidate}: no such row in {PENDING_TABLE.name}")


def set_aside_uncatalogued() -> list[str]:
    """Return every active row without a catalogue to the candidate table, and commit that.

    The corpus gates judge the whole active table, so one uncatalogued row makes the
    record of every other source fail.
    """
    names = sorted(set(source_map()) - set(catalogue_map()))
    for repository in names:
        move_row(repository, SOURCE_TABLE, PENDING_TABLE)
    if names:
        commit_records("chore(corpus): Return uncatalogued sources to the candidates")
        print("returned to the candidates (no catalogue): " + ", ".join(names))
    return names


def admit(candidates: list[str]) -> list[str]:
    """Move candidates into the active table, each with its catalogue, filter state and shard.

    A source becomes active in the same commit that records its catalogue, and only stays
    active once its shard is on the search host. Any failure restores the records to the
    commit before that source, so the candidate row is still there for the next attempt.
    Returns the candidates that failed.
    """
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", *RECORDS], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.strip()
    if dirty:
        raise SystemExit(f"admission restores the committed records on failure; commit or discard first:\n{dirty}")
    failed: list[str] = []
    for candidate in candidates:
        before = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        repository = ""
        try:
            repository = candidate_name(candidate)
            move_row(repository, PENDING_TABLE, SOURCE_TABLE)
            track_upstream(repository, commit=True)
            reindex([repository], keep_views=False, validate_published=False)
            dehydrate(repository)
            print(f"admitted {repository}")
        except (SystemExit, subprocess.CalledProcessError) as exc:
            print(f"admission failed at {repository or candidate}; it remains a candidate: {exc}")
            subprocess.run(["git", "reset", "-q", "--soft", before], cwd=ROOT, check=True)
            subprocess.run(["git", "restore", "--staged", "--worktree", "--source", before, "--", *RECORDS], cwd=ROOT, check=True)
            subprocess.run(["git", "clean", "-fdq", "--", "filtering"], cwd=ROOT, check=True)
            forget_records()
            failed.append(repository or candidate)
    return failed


def unreviewed_repositories() -> set[str]:
    """Sources with an active unit that has no review or whose review lapsed."""
    return {
        unit["repository"]
        for unit in load_units(active_only=True).values()
        if unit_state(unit, (load_review_history(unit["repository"], unit["unit_id"]) or [None])[-1]) in {"pending", "lapsed"}
    }


def review_units(repository: str, *, commit: bool, minutes: float | None) -> bool:
    """Review the unreviewed units of one hydrated source and re-derive its filtering record.

    Returns whether every unit now has a current review. The reviews that did validate are
    committed even when another unit failed.
    """
    command = ["python", str(ROOT / "scripts" / "review-units.py"), "run", "--repository", repository]
    if minutes is not None:
        command += ["--stop-after", f"{minutes:.1f}"]
    reviewed = subprocess.run(command, cwd=ROOT).returncode == 0
    changed = subprocess.run(
        ["git", "status", "--porcelain", "filtering/repository-review/reviews"],
        cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout.strip()
    if not changed:
        return reviewed
    run_script("refresh-review-filter-state.py", "--repository", repository, "--allow-dirty")
    run_script("repository-review.py", "validate")
    run_script("validate-filter-state.py")
    forget_records()
    if commit:
        commit_records(f"chore(corpus): Review {repository} units")
    return reviewed


def refresh(*, stop_after: float | None, commit: bool) -> int:
    """Follow upstream HEADs, review unreviewed units, then rebuild every source whose shard differs from the committed inputs.

    A tracking failure stops the run, because the filtering record is then half-written and
    a later commit would carry it. An index failure leaves the committed record intact, so
    the run continues with the next source. A lapsed source, whose upstream has no HEAD,
    loses its shard and is followed again when its upstream returns.

    An active row without a catalogue goes through `admit` first, because the gates that
    `track_upstream` runs would otherwise fail for every source.
    """
    deadline = None if stop_after is None else time.monotonic() + stop_after * 60
    not_admitted: list[str] = []
    if commit:
        not_admitted = admit(set_aside_uncatalogued())
    moved, lapsed, unanswered = upstream_moved()
    recorded = remote_provenance()
    for repository in sorted(retired_repository_names() | set(lapsed)):
        if remote_shard_names(repository):
            remove_repository_shards(repository)
    stale = {
        repository
        for repository in source_map()
        if not remote_shard_names(repository)
        or recorded.get(repository, {}).get("index_key") != index_key(repository)
    }
    unreviewed = unreviewed_repositories()
    work = sorted((stale | set(moved) | unreviewed) - set(lapsed) - set(unanswered))
    print(
        f"refresh: {len(moved)} upstream moved, {len(lapsed)} lapsed, {len(stale)} index stale, "
        f"{len(unreviewed)} with unreviewed units, "
        f"{len(work)} of {len(source_map())} to rebuild"
    )
    if lapsed:
        print("lapsed (upstream has no HEAD):\n  " + "\n  ".join(lapsed))
    failed = not_admitted + unanswered
    for number, repository in enumerate(work, start=1):
        if deadline is not None and time.monotonic() >= deadline:
            print(f"stopped after {stop_after:g} minutes: {len(work) - number + 1} sources remain")
            break
        print(f"refresh {number}/{len(work)} {repository}")
        if repository in moved:
            try:
                track_upstream(repository, commit=commit)
            except (SystemExit, subprocess.CalledProcessError) as exc:
                print(f"tracking failed at {repository}; stopping with the filtering record uncommitted: {exc}")
                failed.append(repository)
                break
        try:
            if repository not in moved:
                hydrate(repository, latest=False)
            if repository in moved or repository in unreviewed:
                remaining = None if deadline is None else max(0.0, (deadline - time.monotonic()) / 60)
                if not review_units(repository, commit=commit, minutes=remaining):
                    print(f"review incomplete at {repository}; its unreviewed units stay in the index")
                    failed.append(repository)
            reindex([repository], keep_views=False, validate_published=False)
            dehydrate(repository)
        except (SystemExit, subprocess.CalledProcessError) as exc:
            print(f"refresh failed at {repository}; source left hydrated for inspection: {exc}")
            failed.append(repository)
    else:
        if not failed:
            subprocess.run(["python", str(ROOT / "scripts" / "check-published.py")], cwd=ROOT, check=True)
    if failed:
        print("refresh failures (unanswered upstreams and failed admissions included):\n  " + "\n  ".join(failed))
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Hydrate/dehydrate disposable corpus source mirrors")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("hydrate", "dehydrate", "status", "materialize", "reindex"):
        p = sub.add_parser(command)
        p.add_argument("--repository", action="append", default=[])
        p.add_argument("--batch")
        if command == "hydrate":
            p.add_argument("--latest", action="store_true", help="refresh current upstream instead of the committed campaign revision")
        if command == "reindex":
            p.add_argument("--keep-views", action="store_true")
    sub.add_parser("status-all")
    sub.add_parser("dehydrate-all")
    sub.add_parser("gc")
    refresh_parser = sub.add_parser("refresh")
    refresh_parser.add_argument(
        "--stop-after",
        type=float,
        metavar="MINUTES",
        help="start no new source after this many minutes; the next run resumes",
    )
    refresh_parser.add_argument(
        "--commit",
        action="store_true",
        help="commit the filtering record of each upstream-moved source",
    )
    admit_parser = sub.add_parser("admit", help="make candidates of pending-sources.tsv active sources")
    admit_parser.add_argument("candidate", nargs="+", help="URL or index identifier of a candidate row")
    seed = sub.add_parser("seed")
    seed.add_argument("--all", action="store_true", required=True)
    seed.add_argument("--fresh", action="store_true")
    args = parser.parse_args()
    if args.command == "status-all":
        status()
        return 0
    if args.command == "dehydrate-all":
        dehydrate_all()
        return 0
    if args.command == "gc":
        gc_source_cache()
        return 0
    if args.command == "admit":
        failed = admit(args.candidate)
        if failed:
            print("not admitted:\n  " + "\n  ".join(failed))
        return 1 if failed else 0
    if args.command == "refresh":
        return refresh(stop_after=args.stop_after, commit=args.commit)
    if args.command == "seed":
        seed_all(fresh=args.fresh)
        return 0
    selected = select_repositories(
        args.repository,
        args.batch,
        allow_retired=args.command in {"status", "dehydrate", "reindex"},
    )
    if args.command == "status":
        status(selected)
    elif args.command == "hydrate":
        for repository in selected:
            hydrate(repository, latest=args.latest)
    elif args.command == "dehydrate":
        for repository in selected:
            dehydrate(repository)
    elif args.command == "materialize":
        materialize(selected)
    else:
        reindex(selected, keep_views=args.keep_views)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

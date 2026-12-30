"""Admission of a candidate source, run by the real commands on a small corpus.

The upstream is a local Git repository. The search host is this machine: `ssh` on the
test's PATH runs the remote command in a local shell, so the shard transfer, its
installation and its provenance record are the ones production uses.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
HEADER = "url\tdirectory\tproof_assistant\ttransport\tsync_group\tdiscovered_via"
IDENTITY = ["-c", "user.name=test", "-c", "user.email=test@invalid"]


def git(cwd: pathlib.Path, *args: str) -> str:
    return subprocess.check_output(["git", *IDENTITY, *args], cwd=cwd, text=True)


def upstream(root: pathlib.Path, files: dict[str, str]) -> str:
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "uploadpack.allowFilter", "true")
    git(root, "config", "uploadpack.allowAnySHA1InWant", "true")
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "source")
    return root.as_uri()


class Corpus:
    def __init__(self, base: pathlib.Path) -> None:
        self.root = base / "corpus"
        self.shims = base / "shims"
        self.index = base / "host" / "index"
        for path in (self.root, self.shims, self.index):
            path.mkdir(parents=True)
        shutil.copytree(
            ROOT / "scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__", "tests")
        )
        for name in ("sync-manifest.zsh", ".gitignore"):
            shutil.copy2(ROOT / name, self.root / name)
        review = self.root / "filtering" / "repository-review"
        review.mkdir(parents=True)
        shutil.copy2(ROOT / "filtering" / "decision-catalog.json", review.parent)
        for name in ("catalogue.jsonl", "retired-sources.jsonl", "batches.jsonl"):
            (review / name).write_text("")
        (review.parent / "ledger").mkdir()
        (review.parent / "ledger" / "index.jsonl").write_text("")
        (review.parent / "current").mkdir()
        (review.parent / "current" / "000001.jsonl").write_text("")
        (review.parent / "snapshot.json").write_text('{"source_revisions": {}}\n')
        for name in ("bin", ".ast-grep", "tools"):
            assert (ROOT / name).is_dir(), f"install the index tools as index.yml does: {name}/ is absent"
            (self.root / name).symlink_to(ROOT / name)
        self.shim(
            "ssh",
            'while [ "${1#-}" != "$1" ]; do case $1 in -o|-l) shift 2;; *) shift;; esac; done\n'
            'shift\nexec sh -c "$*"',
        )
        self.env = {
            **os.environ,
            "PATH": f"{self.shims}:{ROOT / 'bin'}:{os.environ['PATH']}",
            "FORMALIZATION_INDEX_HOST": "search-host",
            "FORMALIZATION_INDEX_DIR": str(self.index),
        }
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.name", "test")
        git(self.root, "config", "user.email", "test@invalid")

    def shim(self, name: str, body: str) -> None:
        path = self.shims / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def tables(self, active: list[str], pending: list[str]) -> None:
        for name, rows in (("sources.tsv", active), ("pending-sources.tsv", pending)):
            (self.root / name).write_text("\n".join([HEADER, *rows]) + "\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-q", "-m", "state")

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["python3", *args], cwd=self.root, env=self.env, text=True, timeout=120,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )

    def names(self, table: str) -> set[str]:
        return {row.split("\t")[1] for row in (self.root / table).read_text().splitlines()[1:]}

    def shards(self) -> set[str]:
        return {path.name.split("_v")[0] for path in self.index.glob("*.zoekt")}

    def assert_consistent(self) -> None:
        assert git(self.root, "status", "--porcelain").strip() == ""
        for gate in (["scripts/repository-review.py", "validate"], ["scripts/validate-filter-state.py"]):
            result = self.run(*gate)
            assert result.returncode == 0, result.stdout


def row(url: str, name: str, assistant: str = "lean") -> str:
    return f"{url}\t{name}\t{assistant}\tgit\troutine\ttest"


@pytest.fixture
def corpus(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> Corpus:
    for key in subprocess.check_output(["git", "rev-parse", "--local-env-vars"], text=True).splitlines():
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    return Corpus(tmp_path)


def test_admission_catalogues_indexes_and_activates_the_candidate(corpus: Corpus, tmp_path: pathlib.Path) -> None:
    lean = upstream(tmp_path / "up" / "lean", {"A/Basic.lean": "theorem two : 1 + 1 = 2 := rfl\n"})
    rzk = upstream(tmp_path / "up" / "rzk", {"src/a.rzk.md": "```rzk\n#define id (A : U) (a : A) : A := a\n```\n"})
    corpus.tables([], [row(lean, "one__lean"), row(rzk, "one__rzk", "rzk")])

    result = corpus.run("scripts/source-cache.py", "admit", lean, "one__rzk")

    assert result.returncode == 0, result.stdout
    assert corpus.names("sources.tsv") == {"one__lean", "one__rzk"}
    assert corpus.names("pending-sources.tsv") == set()
    assert corpus.shards() == {"one__lean", "one__rzk"}
    corpus.assert_consistent()


def test_failed_admission_keeps_the_candidate_and_the_other_sources(corpus: Corpus, tmp_path: pathlib.Path) -> None:
    good = upstream(tmp_path / "up" / "good", {"B.lean": "theorem three : 1 + 2 = 3 := rfl\n"})
    gone = (tmp_path / "up" / "gone").as_uri()
    corpus.tables([], [row(gone, "one__gone"), row(good, "two__good")])

    result = corpus.run("scripts/source-cache.py", "admit", "one__gone", "two__good")

    assert result.returncode == 1, result.stdout
    assert corpus.names("sources.tsv") == {"two__good"}
    assert corpus.names("pending-sources.tsv") == {"one__gone"}
    assert corpus.shards() == {"two__good"}
    corpus.assert_consistent()


def test_a_lost_index_transfer_leaves_no_active_row(corpus: Corpus, tmp_path: pathlib.Path) -> None:
    good = upstream(tmp_path / "up" / "good", {"B.lean": "theorem three : 1 + 2 = 3 := rfl\n"})
    lean = upstream(tmp_path / "up" / "lean", {"A.lean": "theorem two : 1 + 1 = 2 := rfl\n"})
    corpus.tables([], [row(good, "one__good"), row(lean, "one__lean")])
    assert corpus.run("scripts/source-cache.py", "admit", "one__good").returncode == 0
    before = git(corpus.root, "rev-parse", "HEAD")
    corpus.shim("rsync", "exit 12")

    assert corpus.run("scripts/source-cache.py", "admit", "one__lean").returncode == 1
    assert git(corpus.root, "rev-parse", "HEAD") == before
    assert corpus.names("sources.tsv") == {"one__good"}
    assert corpus.names("pending-sources.tsv") == {"one__lean"}
    corpus.assert_consistent()


def test_refresh_admits_a_row_written_straight_into_the_active_table(corpus: Corpus, tmp_path: pathlib.Path) -> None:
    lean = upstream(tmp_path / "up" / "lean", {"A.lean": "theorem two : 1 + 1 = 2 := rfl\n"})
    gone = (tmp_path / "up" / "gone").as_uri()
    corpus.tables([row(gone, "one__gone"), row(lean, "one__lean")], [])

    result = corpus.run("scripts/source-cache.py", "refresh", "--commit", "--stop-after", "0")

    assert "one__gone" in result.stdout.split("refresh failures")[-1], result.stdout
    assert corpus.names("sources.tsv") == {"one__lean"}
    assert corpus.names("pending-sources.tsv") == {"one__gone"}
    assert corpus.shards() == {"one__lean"}
    corpus.assert_consistent()

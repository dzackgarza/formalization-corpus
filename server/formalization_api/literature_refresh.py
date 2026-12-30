"""Refresh annotation providers with pinned, disposable sparse checkouts."""

import argparse
from contextlib import closing
from fnmatch import fnmatchcase
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import zipfile
import zlib

from literature_links.discovery import collect

from .literature import database, normalize

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS snapshot(provider TEXT PRIMARY KEY, fingerprint TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS record(id INTEGER PRIMARY KEY,provider TEXT,revision TEXT,path TEXT,line INTEGER,
 defaults TEXT,annotation TEXT,relation TEXT,origin TEXT);
CREATE INDEX IF NOT EXISTS record_origin ON record(provider,path,line);
CREATE TABLE IF NOT EXISTS endpoint(id INTEGER PRIMARY KEY,record INTEGER REFERENCES record ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS endpoint_record ON endpoint(record);
CREATE TABLE IF NOT EXISTS token(id INTEGER PRIMARY KEY,field TEXT,value TEXT,UNIQUE(field,value));
CREATE TABLE IF NOT EXISTS occurrence(endpoint INTEGER REFERENCES endpoint ON DELETE CASCADE, token INTEGER REFERENCES token,
 PRIMARY KEY(endpoint,token)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS by_token ON occurrence(token,endpoint);
CREATE VIEW IF NOT EXISTS term AS SELECT o.endpoint,t.field,t.value FROM occurrence o JOIN token t ON t.id=o.token;
"""


def prepare_database(db):
    """Convert the original text index atomically before refreshing providers."""
    legacy = db.execute("SELECT type FROM sqlite_schema WHERE name='term'").fetchone()
    if legacy != ("table",):
        db.executescript(SCHEMA)
        return
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    db.create_function(
        "deflate", 1, lambda value: zlib.compress(value.encode(), 3), deterministic=True
    )
    with db:
        db.execute("BEGIN IMMEDIATE")
        # A concurrent worker may have migrated the same file while we waited.
        if db.execute(
            "SELECT type FROM sqlite_schema WHERE name='term'"
        ).fetchone() != ("table",):
            return
        db.execute("ALTER TABLE term RENAME TO old_term")
        for statement in SCHEMA.split(";"):
            if statement.strip() and not statement.strip().startswith("PRAGMA"):
                db.execute(statement)
        db.execute(
            "INSERT INTO token(field,value) SELECT DISTINCT field,value FROM old_term"
        )
        db.execute(
            "INSERT INTO occurrence SELECT old.endpoint,t.id FROM old_term old "
            "JOIN token t ON t.field=old.field AND t.value=old.value"
        )
        db.execute("DROP TABLE old_term")
        db.execute(
            "UPDATE record SET annotation=deflate(annotation) WHERE typeof(annotation)='text'"
        )
        db.execute("DELETE FROM snapshot")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.execute("VACUUM")


def values(item):
    if isinstance(item, list):
        for value in item:
            yield from values(value)
    elif isinstance(item, dict):
        for value in item.values():
            yield from values(value)
    elif isinstance(item, (str, int)):
        yield item


def terms(end, provider, revision):
    uri = end.get("uri", "")
    citation = end.get("citation", {})
    loc = end.get("location", {})
    for value in (
        uri,
        citation.get("title"),
        citation.get("id"),
        citation.get("URL"),
        citation.get("ISBN"),
        citation.get("DOI"),
        end.get("identifiers"),
    ):
        for identity in values(value):
            yield "work", identity
    for author in citation.get("author", []):
        if isinstance(author, dict) and author.get("family"):
            yield "work", author["family"]
    arxiv = re.fullmatch(
        r"https?://arxiv\.org/(?:abs|pdf)/([^?#]+?)(v[1-9][0-9]*)(?:\.pdf)?", uri
    )
    if arxiv:
        yield "work", arxiv[1]
        yield "version", arxiv[2]
    for value in (end.get("title"), loc):
        for label in values(value):
            yield "locator", label
    for version in (
        end.get("version"),
        citation.get("edition"),
        citation.get("version"),
    ):
        if version:
            yield "version", version
    for field in (
        "declaration",
        "qualifiedName",
        "qualified_name",
        "symbol",
        "module",
        "identity",
    ):
        if loc.get(field):
            yield "declaration", loc[field]
    match = re.match(r"^https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?(?:/|$)", uri)
    if match:
        repo = match[1]
        yield "repository", repo
        yield "repository", "https://github.com/" + repo
        yield "repository", uri
        blob = re.match(r"/blob/([0-9a-f]{40})/", uri[match.end(1) :])
        if end.get("version"):
            yield "revision", end["version"]
        elif blob:
            yield "revision", blob[1]
        elif repo.casefold() == provider.casefold():
            yield "revision", revision


def refresh(db, spec, root):
    provider = spec["repository"]
    rev = spec["revision"]
    patterns = spec["include"]
    # Enumerate only tracked files, retaining their repository-relative paths.
    if "artifact" in spec:
        paths = patterns
    else:
        paths = (
            subprocess.check_output(["git", "-C", root, "ls-files", "-z"])
            .decode()
            .split("\0")
        )
    if (
        "artifact" not in spec
        and subprocess.check_output(
            ["git", "-C", root, "rev-parse", "HEAD"], text=True
        ).strip()
        != rev
    ):
        raise ValueError(f"Wrong checkout revision for {provider}")
    db.execute("DELETE FROM record WHERE provider=?", (provider,))

    @lru_cache(maxsize=65536)
    def token(field, value):
        db.execute(
            "INSERT OR IGNORE INTO token(field,value) VALUES(?,?)", (field, value)
        )
        return db.execute(
            "SELECT id FROM token WHERE field=? AND value=?", (field, value)
        ).fetchone()[0]

    records = errors = 0
    for path in paths:
        if Path(path).name == "_defaults.json" or not any(
            fnmatchcase(path, p) for p in patterns
        ):
            continue
        data = collect([root / path], root=root)
        for problem in data.problems:
            print(f"{provider}@{rev} {problem}", flush=True)
            errors += 1
        for row in data.records:
            a = row.annotation
            defaults = [str(p.relative_to(root)) for p in row.defaults]
            rid = db.execute(
                "INSERT INTO record(provider,revision,path,line,defaults,annotation,relation,origin) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    provider,
                    rev,
                    path,
                    row.line,
                    json.dumps(defaults),
                    zlib.compress(
                        json.dumps(
                            a, ensure_ascii=False, separators=(",", ":")
                        ).encode(),
                        level=3,
                    ),
                    a.get("relation"),
                    spec.get("origin")
                    or f"https://github.com/{provider}/blob/{rev}/{path}",
                ),
            ).lastrowid
            for end in a.get("subject", []) + a.get("object", []):
                eid = db.execute(
                    "INSERT INTO endpoint(record) VALUES(?)", (rid,)
                ).lastrowid
                db.executemany(
                    "INSERT OR IGNORE INTO occurrence VALUES(?,?)",
                    (
                        (eid, token(f, normalize(v)))
                        for f, v in terms(end, provider, rev)
                    ),
                )
            records += 1
    print(f"{provider}@{rev}: {records} records, {errors} diagnostics", flush=True)
    if not records:
        raise ValueError(f"No valid records for {provider}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--database", type=Path, default=database())
    args = parser.parse_args()
    args.database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.database, timeout=120)) as db:
        prepare_database(db)
        providers = json.loads(args.manifest.read_text())
        for spec in providers:
            repo, rev = spec["repository"], spec["revision"]
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not re.fullmatch(
                "[0-9a-f]{40}", rev
            ):
                raise ValueError(f"Invalid provider coordinates: {repo}@{rev}")
            fingerprint = hashlib.sha256(
                json.dumps(
                    {"index_format": 3, "provider": spec}, sort_keys=True
                ).encode()
            ).hexdigest()
            if db.execute(
                "SELECT 1 FROM snapshot WHERE provider=? AND fingerprint=?",
                (repo, fingerprint),
            ).fetchone():
                continue
            with tempfile.TemporaryDirectory() as temp, db:
                root = Path(temp)

                def git(*args):
                    subprocess.run(["git", "-C", root, *args], check=True)

                if "artifact" in spec:
                    archive = args.manifest.parent / spec["artifact"]
                    if (
                        hashlib.sha256(archive.read_bytes()).hexdigest()
                        != spec["sha256"]
                    ):
                        raise ValueError(f"Digest mismatch for {archive}")
                    with zipfile.ZipFile(archive) as bundle:
                        for name in spec["include"]:
                            (root / name).write_bytes(bundle.read(name))
                else:
                    git("init", "-q")
                    git("remote", "add", "origin", f"https://github.com/{repo}.git")
                    git("sparse-checkout", "set", "--no-cone", *spec["sparse"])
                    git("fetch", "--depth=1", "--filter=blob:none", "origin", rev)
                    git("checkout", "-q", "--detach", "FETCH_HEAD")
                refresh(db, spec, root)
                db.execute(
                    "DELETE FROM token WHERE NOT EXISTS (SELECT 1 FROM occurrence WHERE occurrence.token=token.id)"
                )
                db.execute(
                    "INSERT OR REPLACE INTO snapshot VALUES(?,?)", (repo, fingerprint)
                )
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        configured = {spec["repository"] for spec in providers}
        removed = {
            row[0] for row in db.execute("SELECT provider FROM snapshot")
        } - configured
        if removed:
            with db:
                db.executemany(
                    "DELETE FROM record WHERE provider=?", ((repo,) for repo in removed)
                )
                db.executemany(
                    "DELETE FROM snapshot WHERE provider=?",
                    ((repo,) for repo in removed),
                )
                db.execute(
                    "DELETE FROM token WHERE NOT EXISTS (SELECT 1 FROM occurrence WHERE occurrence.token=token.id)"
                )


if __name__ == "__main__":
    main()

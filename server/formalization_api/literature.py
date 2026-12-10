"""Indexed lookup of complete Literature Links assertions."""

import json
import os
import re
import sqlite3
import zlib
import unicodedata
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter(tags=["Literature"])


def database():
    return Path(
        os.environ.get("LITERATURE_DB", Path.home() / "lean-corpus/literature.sqlite")
    )


def normalize(value):
    text = " ".join(
        unicodedata.normalize("NFKC", str(value)).casefold().split()
    ).strip()
    text = re.sub(
        r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*|https?://arxiv\.org/(?:abs|pdf)/|arxiv:\s*)",
        "",
        text,
    )
    text = text.removeprefix("urn:isbn:")
    if re.fullmatch(r"(?:isbn(?:-1[03])?[: ]*)?[\dXx\s-]{10,20}", text):
        return re.sub(r"[\s-]", "", re.sub(r"^isbn(?:-1[03])?[: ]*", "", text))
    return text.removesuffix(".git").rstrip("/")


class ResolvedEndpoint(BaseModel):
    uri: str
    version: str | None
    source_url: str | None


def resolve_endpoints(ends, provider, revision, path):
    resolved = []
    for end in ends:
        uri = end["uri"]
        relative = not re.match(r"^(?:[A-Za-z][A-Za-z0-9+.\-]*:|//)", uri)
        version = end.get("version")
        if relative:
            uri = urljoin(
                f"https://raw.githubusercontent.com/{provider}/{revision}/{path}", uri
            )
            version = version or revision
        elif normalize(uri) == normalize(f"https://github.com/{provider}"):
            version = version or revision
        source_url = None
        location = end.get("location", {})
        repo = re.fullmatch(r"https://github.com/([\w.-]+/[\w.-]+?)(?:\.git)?/?", uri)
        arxiv = re.fullmatch(
            r"https?://arxiv\.org/(?:pdf|abs)/([^?#]+?)(v[1-9][0-9]*)(?:\.pdf)?", uri
        )
        if arxiv:
            version = version or arxiv[2]
            source_url = uri
        if (
            version
            and repo
            and re.fullmatch(
                r"(?:[0-9a-fA-F]{40}|v?[0-9]+(?:[.][0-9]+)+(?:[-+][A-Za-z0-9.-]+)?)",
                version,
            )
        ):
            module = location.get("module", "")
            file = location.get("path")
            root_modules = {
                "leanprover-community/mathlib4",
                "google-deepmind/formal-papers",
            }
            if (
                repo[1] in root_modules
                and end["type"] == "lean"
                and isinstance(module, str)
                and module
            ):
                file = module.replace(".", "/") + ".lean"
            if (
                isinstance(file, str)
                and file
                and not any(part in ("..", "") for part in file.split("/"))
            ):
                source_url = f"https://github.com/{repo[1]}/blob/{version}/{file}"
                if isinstance(location.get("lines"), list) and location["lines"]:
                    source_url += "#L" + str(location["lines"][0])
            recorded_source = end.get("extensions", {}).get(
                "org.dzackgarza.research.source"
            )
            if isinstance(recorded_source, str) and recorded_source.startswith(
                f"https://github.com/{repo[1]}/blob/{version}/"
            ):
                source_url = recorded_source
            overlay = end.get("extensions", {}).get(
                "org.mathlib-initiative.formal-companion.overlay", {}
            )
            destination = (
                overlay.get("destination", {}) if isinstance(overlay, dict) else {}
            )
            href = destination.get("href") if isinstance(destination, dict) else None
            if isinstance(href, str) and href.startswith(
                f"https://github.com/{repo[1]}/blob/{version}/"
            ):
                source_url = href
                fragment = destination.get("fragment", "")
                if isinstance(fragment, str) and re.fullmatch(
                    r"L[0-9]+(?:-L[0-9]+)?", fragment
                ):
                    source_url += "#" + fragment
        elif relative or re.match(
            r"https://(?:doi\.org/|stacks\.math\.columbia\.edu/tag/|kerodon\.net/tag/)",
            uri,
        ):
            source_url = uri
        elif re.match(
            r"https://(?:[\w-]+\.github\.io/|github\.com/[\w.-]+/[\w.-]+/blob/[0-9a-f]{40}/)",
            uri,
        ):
            source_url = uri
        if source_url and not repo:
            fragment = location.get("fragment")
            if isinstance(fragment, str) and fragment:
                source_url = (
                    source_url.split("#")[0] + "#" + quote(fragment, safe="-_.~")
                )
            elif end["type"] == "pdf" and isinstance(location.get("page"), int):
                source_url = source_url.split("#")[0] + "#page=" + str(location["page"])
        resolved.append(
            ResolvedEndpoint(uri=uri, version=version, source_url=source_url)
        )
    return resolved


class Assertion(BaseModel):
    provider: str
    revision: str
    path: str
    line: int | None
    verification: str = "not_independently_verified"
    origin: str
    endpoints: dict[str, list[ResolvedEndpoint]]
    defaults: list[str]
    annotation: dict[str, Any]


class Matches(BaseModel):
    results: list[Assertion]
    next_offset: int | None


@router.get("/api/literature", response_model=Matches, operation_id="lookupLiterature")
def lookup(
    work: str = "",
    locator: str = "",
    version: str = "",
    repository: str = "",
    revision: str = "",
    declaration: str = "",
    relation: str = "",
    provider: str = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Find a passage or declaration. Each result preserves the entire provider assertion."""
    fields = locals().copy()
    conditions, params = [], []
    for group in (
        ("work", "locator", "version"),
        ("repository", "revision", "declaration"),
    ):
        filters = [(key, normalize(fields[key])) for key in group if fields[key]]
        if not filters:
            continue
        seed, *remaining = filters
        predicates = ["seed.field=? AND seed.value=?"]
        params.extend(seed)
        for field, value in remaining:
            predicates.append(
                "EXISTS (SELECT 1 FROM term t WHERE t.endpoint=e.id AND t.field=? AND t.value=?)"
            )
            params.extend((field, value))
        conditions.append(
            "r.id IN (SELECT e.record FROM term seed JOIN endpoint e ON e.id=seed.endpoint WHERE "
            + " AND ".join(predicates)
            + ")"
        )
    if not conditions:
        raise HTTPException(
            422, "Supply a work, locator, version, repository, revision or declaration."
        )
    for field in ("provider", "relation"):
        if fields[field]:
            conditions.append(f"r.{field}=?")
            params.append(fields[field])
    if not database().is_file():
        raise HTTPException(503, "Literature index has not been published.")
    with closing(
        sqlite3.connect(database().resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        records = db.execute(
            "SELECT provider,revision,path,line,defaults,annotation,origin FROM record r WHERE "
            + " AND ".join(conditions)
            + " ORDER BY provider,path,line LIMIT ? OFFSET ?",
            [*params, limit + 1, offset],
        ).fetchall()
    results = []
    for provider_id, pin, path, line, defaults, payload, origin in records[:limit]:
        annotation = json.loads(
            zlib.decompress(payload) if isinstance(payload, bytes) else payload
        )
        endpoints = {
            side: resolve_endpoints(annotation.get(side, []), provider_id, pin, path)
            for side in ("subject", "object")
        }
        results.append(
            Assertion(
                provider=provider_id,
                revision=pin,
                path=path,
                line=line,
                origin=origin,
                defaults=json.loads(defaults),
                endpoints=endpoints,
                annotation=annotation,
            )
        )
    return Matches(
        results=results, next_offset=offset + limit if len(records) > limit else None
    )

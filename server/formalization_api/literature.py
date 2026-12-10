"""Indexed lookup of complete Literature Links assertions."""
import json
import os
import re
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter(tags=["Literature"])


def database():
    return Path(os.environ.get("LITERATURE_DB", Path.home() / "lean-corpus/literature.sqlite"))


def normalize(value):
    text = " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split()).strip()
    text = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*|https?://arxiv\.org/(?:abs|pdf)/|arxiv:\s*)", "", text)
    if re.fullmatch(r"(?:isbn(?:-1[03])?[: ]*)?[\dXx\s-]{10,20}", text):
        return re.sub(r"[\s-]", "", re.sub(r"^isbn(?:-1[03])?[: ]*", "", text))
    return text.removesuffix(".git").rstrip("/")


class Assertion(BaseModel):
    provider: str
    revision: str
    path: str
    line: int | None
    verification: str = "not_independently_verified"
    origin: str
    defaults: list[str]
    annotation: dict[str, Any]


class Matches(BaseModel):
    results: list[Assertion]
    next_offset: int | None


@router.get("/api/literature", response_model=Matches, operation_id="lookupLiterature")
def lookup(work: str = "", locator: str = "", version: str = "", repository: str = "",
           revision: str = "", declaration: str = "", relation: str = "", provider: str = "",
           limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    """Find a passage or declaration. Each result preserves the entire provider assertion."""
    fields = locals().copy()
    conditions, params = [], []
    for group in (("work", "locator", "version"), ("repository", "revision", "declaration")):
        filters = [(key, normalize(fields[key])) for key in group if fields[key]]
        if not filters:
            continue
        seed, *remaining = filters
        predicates = ["seed.field=? AND seed.value=?"]
        params.extend(seed)
        for field, value in remaining:
            predicates.append("EXISTS (SELECT 1 FROM term t WHERE t.endpoint=e.id AND t.field=? AND t.value=?)")
            params.extend((field, value))
        conditions.append("r.id IN (SELECT e.record FROM term seed JOIN endpoint e ON e.id=seed.endpoint WHERE "
                          + " AND ".join(predicates) + ")")
    if not conditions:
        raise HTTPException(422, "Supply a work, locator, version, repository, revision or declaration.")
    for field in ("provider", "relation"):
        if fields[field]:
            conditions.append(f"r.{field}=?")
            params.append(fields[field])
    if not database().is_file():
        raise HTTPException(503, "Literature index has not been published.")
    with closing(sqlite3.connect(database().resolve().as_uri() + "?mode=ro", uri=True)) as db:
        records = db.execute(
            "SELECT provider,revision,path,line,defaults,annotation,origin FROM record r WHERE "
            + " AND ".join(conditions) + " ORDER BY provider,path,line LIMIT ? OFFSET ?",
            [*params, limit + 1, offset]).fetchall()
    return Matches(results=[Assertion(provider=p, revision=v, path=f, line=n,
                                      origin=origin, defaults=json.loads(d), annotation=json.loads(a))
                            for p,v,f,n,d,a,origin in records[:limit]],
                   next_offset=offset + limit if len(records) > limit else None)

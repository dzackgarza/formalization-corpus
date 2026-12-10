import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from formalization_api.app import app
from formalization_api.literature_refresh import SCHEMA, refresh


def test_joint_evidence_and_reverse_version(tmp_path, monkeypatch):
    dbfile = tmp_path / "lit.sqlite"
    monkeypatch.setenv("LITERATURE_DB", str(dbfile))
    source = {
        "subject": [
            {"type": "generic", "uri": "urn:first", "title": "First"},
            {"type": "generic", "uri": "urn:second", "title": "Second"},
        ],
        "object": [
            {
                "type": "lean",
                "uri": "https://github.com/user/prover",
                "version": "v1",
                "location": {"declaration": "A.B"},
            }
        ],
        "relation": "relatedMatch",
    }
    (tmp_path / "rows.jsonl").write_text(json.dumps(source) + "\n")
    spec = {
        "repository": "user/annotations",
        "revision": "a" * 40,
        "artifact": "archive",
        "origin": "https://github.com/user/annotations/actions/runs/1",
        "include": ["rows.jsonl"],
    }
    with sqlite3.connect(dbfile) as db:
        db.executescript(SCHEMA)
        refresh(db, spec, tmp_path)
        refresh(db, spec, tmp_path)
    client = TestClient(app)

    def results(**params):
        response = client.get("/api/literature", params=params)
        assert response.status_code == 200
        return response.json()["results"]

    assert results(work="urn:first", locator="Second") == []
    (hit,) = results(work="urn:first", locator="First")
    assert hit["annotation"] == source
    assert hit["line"] == 1
    assert results(repository="user/prover", revision="v1", declaration="A.B") == [hit]
    assert results(repository="user/prover", revision="v2", declaration="A.B") == []

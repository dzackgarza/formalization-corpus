"""Refresh the locked annotation providers for the scheduled index deployment."""

import hashlib
import json
from pathlib import Path
import subprocess
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1] / "server"
MANIFEST = ROOT / "literature-providers.json"


def github(path):
    return json.loads(subprocess.check_output(["gh", "api", path]))


def latest(repo):
    return subprocess.check_output(
        ["git", "ls-remote", f"https://github.com/{repo}.git", "HEAD"], text=True
    ).split()[0]


def main():
    providers = json.loads(MANIFEST.read_text())
    registry = "Deicyde/formal-companions"
    registry_revision = latest(registry)
    registry_url = f"https://raw.githubusercontent.com/{registry}/{registry_revision}/companions.json"
    with urlopen(registry_url, timeout=60) as response:
        companions = json.load(response)["companions"]
    registry_entries = {}
    direct = [s for s in providers if "registry" not in s]
    for entry in companions:
        repo = entry["repository"].removeprefix("https://github.com/")
        if any(s["repository"] == repo for s in direct):
            continue
        spec = registry_entries.setdefault(
            repo,
            dict(
                repository=repo,
                revision=entry["commit"],
                include=[],
                sparse=["**/_defaults.json"],
                registry=f"https://github.com/{registry}/blob/{registry_revision}/companions.json",
            ),
        )
        if spec["revision"] != entry["commit"]:
            raise ValueError(f"Registry lists different revisions for {repo}")
        directory = (entry["path"].strip("./") + "/annotations").lstrip("/")
        spec["include"].extend([directory + "/*.json", directory + "/*.jsonl"])
        spec["sparse"].append("/" + directory + "/")
    for spec in direct:
        repo = spec["repository"]
        if "artifact" not in spec:
            spec["revision"] = latest(repo)
            continue
        if spec.get("artifact") != "provider-artifacts/mathlib-citations.zip":
            continue
        candidates = github(
            f"repos/{repo}/actions/artifacts?name=mathlib-citations&per_page=100"
        )["artifacts"]
        art = next(
            a
            for a in candidates
            if not a["expired"] and a["workflow_run"]["head_branch"] == "main"
        )
        digest = art["digest"].removeprefix("sha256:")
        if spec["sha256"] == digest:
            continue
        run = art["workflow_run"]
        with urlopen(
            f"https://nightly.link/{repo}/actions/runs/{run['id']}/mathlib-citations.zip",
            timeout=90,
        ) as response:
            body = response.read()
        if hashlib.sha256(body).hexdigest() != digest:
            raise ValueError("Mathlib citation artifact digest mismatch")
        (ROOT / spec["artifact"]).write_bytes(body)
        spec.update(
            revision=run["head_sha"],
            origin=f"https://github.com/{repo}/actions/runs/{run['id']}",
            sha256=digest,
        )
    MANIFEST.write_text(
        json.dumps(direct + list(registry_entries.values()), indent=2) + "\n"
    )


if __name__ == "__main__":
    main()

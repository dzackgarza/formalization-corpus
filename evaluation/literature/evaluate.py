"""Measure whether a source-result query retrieves its cited formal owner in ten hits."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

GOLD = Path(__file__).with_name("gold.json")
HOST = "https://formalization-corpus.dzackgarza.com"
ROOT = GOLD.resolve().parents[2]
sys.path.insert(0, str(ROOT / "evaluation/search"))
from provenance import repository_state


def fetch(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = Request(url, data=data, headers={"Content-Type": "application/json", "User-Agent": "formalization-corpus-evaluation/1.0"})
    with urlopen(request, timeout=90) as response:
        return json.load(response)


def measure(case, code_host, literature_host):
    files = fetch(code_host + "/api/search", {
        "Q": case["query"], "Opts": {"MaxDocDisplayCount": 10}
    })["Result"]["Files"]
    params = {"work": case["work"], "locator": case["locator"], "limit": 10}
    assertions = fetch(literature_host + "/api/literature?" + urlencode(params))["results"]
    targets = case["targets"]
    code_ranks = [i for i, hit in enumerate(files, 1) if any(
        hit["Repository"].split("/")[-1] == repo.replace("/", "__") and hit["FileName"] == path
        for repo, path, _ in targets)]
    annotation_ranks = []
    for i, hit in enumerate(assertions, 1):
        for end, resolved in zip(hit["annotation"]["object"], hit["endpoints"]["object"], strict=True):
            if resolved["version"] != case["target_revision"]:
                continue
            repo = end.get("uri", "").removeprefix("https://github.com/").removesuffix(".git")
            declaration = end.get("location", {}).get("declaration")
            if any(repo == owner and declaration == name for owner, _, name in targets):
                annotation_ranks.append(i)
                break
    return {
        "work": case["work"], "locator": case["locator"],
        "code_rank": min(code_ranks, default=None),
        "literature_rank": min(annotation_ranks, default=None),
        "code_results": [[f["Repository"], f["FileName"]] for f in files],
        "literature_results": [[a["provider"], a["revision"], a["path"], a["line"]] for a in assertions],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code-host", default=HOST)
    parser.add_argument("--literature-host", default=HOST)
    args = parser.parse_args()
    cases = json.loads(GOLD.read_text())
    state = repository_state(ROOT)
    repos = fetch(args.code_host + "/api/list", {"Q": ""})["List"]["Repos"]
    shards = sorted((r["Repository"]["Name"], r["IndexMetadata"]["ID"], r["IndexMetadata"]["IndexTime"]) for r in repos)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda case: measure(case, args.code_host, args.literature_host), cases))
    print(json.dumps({
        "variant": "pinned-literature-vs-code",
        "repository_state": state, "corpus_git_commit": state["commit"],
        "index": {"sources": len(shards), "shard_metadata_sha256": hashlib.sha256(json.dumps(shards).encode()).hexdigest()},
        "metrics": {"owner_hit@10": sum(r["literature_rank"] is not None for r in results) / len(results)},
        "created_at": datetime.now(timezone.utc).isoformat(),
        "gold_sha256": hashlib.sha256(GOLD.read_bytes()).hexdigest(),
        "code_host": args.code_host, "literature_host": args.literature_host,
        "n": len(results),
        "hits_at_10": {k: sum(r[k + "_rank"] is not None for r in results) for k in ("code", "literature")},
        "results": results,
    }, indent=2))

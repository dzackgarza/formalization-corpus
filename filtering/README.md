# Filtering record

The source checkouts are authoritative.  Filtering builds reversible derived
search views; it never deletes upstream material.

`decision-catalog.json` records stable class decisions (`FD-###`) and their
justifications.  `ledger/*.jsonl` is the append-only per-file history.  Each
affected file records the exact class decision, source revision, content hash or
parser evidence where applicable, the corpus commit that made the observation,
and the complete class justification. `current/*.jsonl` contains the latest
materialized snapshot in consecutive numbered shards, each at most 40 MiB.
Their concatenation in shard order is the original JSONL stream. The snapshot
may be regenerated from the sources; it is not a replacement for the history.

`duplicate-aliases.json` records exact SHA-256 content groups.  Duplicate files
remain physically indexable because their distinct paths and sources are useful
retrieval/provenance signals.  The API uses the alias map to collapse identical
hits while reporting every original occurrence.

`python scripts/validate-filter-state.py` replays the append-only ledger and
requires exact agreement with the current snapshot, the duplicate alias map, the
source inventory, and the generated snapshot counters.  It is part of the
ordinary commit gate.  Do not edit the derived snapshots by hand; change the
classifier/decision catalog and regenerate them. The snapshot writers roll
over at the shard limit and remove obsolete shards. Run
`python scripts/export-filter-state.py` to reconstruct the original JSONL stream;
API deployment uses this export to preserve its `filter-state.jsonl` contract.

The content scan delegates FD-018 review rules and FD-006 global content-hash
roles to the review refresh. Unchanged decisions retain their original row-level
provenance; the top-level snapshot records the latest scan commit and time.

The derived local views are gitignored:

- `.index-primary/` — formal mathematical documents eligible for the public
  search index;
- `.index-metadata/` — README/documentation and parser-verified import-only
  navigation modules for a separate maintainer-side auxiliary index.  It is not
  merged into, published with, or queried by the public formalization search.

See `CONTRIBUTING.md` `FILTER-###` and `docs/CORPUS-FILTERING.md` before changing
any decision.

Repository-local filtering is a second audited layer under
`filtering/repository-review/`. Its generated catalogue walks the authoritative
hydrated source trees and records every imported file with a content hash before
review work begins. Human review records are append-only per work unit; fresh
accepted exclusions materialize as `FD-018` through `build-filter-state.py`.
See `filtering/repository-review/README.md` for the batch/review workflow.

# formalization-corpus Constitution

This repository builds and serves one search across formalized mathematics, whichever proof
assistant it was written in, so that "this definition, construction, statement or theorem has
already been formalized, and here" and "it is not formalized anywhere in the registry" are
checkable claims. This document is the permanent authority of the repository. The README,
`CONTRIBUTING.md`, `docs/CORPUS-FILTERING.md`, `evaluation/search/SCIENTIFIC_PROTOCOL.md`,
`TRAPS.md`, `SOURCES.md` and `AGENTS.md` describe the product, the policies and the hazards and
point here for rules. Where one of them disagrees with an article, the article holds and the
document is corrected.

The shared policy in [dzackgarza/ai `AGENTS.global.md`](https://github.com/dzackgarza/ai/blob/main/AGENTS.global.md)
and the [constitution defaults of the shared Spec Kit runbook](https://github.com/dzackgarza/ai/blob/main/spec-kit/workflows/README.md#constitution-defaults)
apply here and are not repeated. The engineering defaults below state only how they bind in this
repository.

Sources cited by identifier:

| ID | Source |
| --- | --- |
| [RM] | `README.md` on `main` |
| [CT] | `CONTRIBUTING.md` on `main`: the `COPY-###` and `FILTER-###` policies and the sections "Connector storage and worktree locality", "Source-lead intake", "Source-inventory invariant", "Public terminology" |
| [CF] | `docs/CORPUS-FILTERING.md` on `main` |
| [SP] | `evaluation/search/SCIENTIFIC_PROTOCOL.md` on `main` |
| [TR] | `TRAPS.md` on `main` |
| [TD] | `TODO.md` on `main` (purpose statement; open work there is migrated to issues per `AGENTS.md`) |
| [L14] | issue #14, repository ledger (ordered work) |

## Core Principles

### C1. The corpus serves one information need, independent of proof assistant

The question the corpus answers is whether a piece of mathematics has already been formalized,
and where ([RM]). A hit in any proof assistant answers it; a hit in Mathlib also locates an
importable formalization. Lean is the largest part of the corpus by volume, not its subject
([RM]). Definitions, structures, interfaces, formal semantics, specifications, theorem
statements, constructions and proofs all count as prior art, and inclusion is based on reusable
formal content, not on headline-theorem status ([TD] "Current expansion"). The purpose is to make
absence claims exhaustively checkable, as the lean-categories reuse gate requires ([TD]).

### C2. One canonical source inventory with a content invariant

`sources.tsv` is the single canonical inventory: one row per independently addressable
formalization library, repository or published distribution, with the fields `url`, `directory`,
`proof_assistant`, `transport`, `sync_group` and `discovered_via` ([RM]). How a source was
discovered is provenance and never a category. `SOURCES.md` is an annotation layer, not a second
inventory; `pending-sources.tsv` holds candidates outside the active table ([RM]). Every active row
whose upstream has a `HEAD` satisfies the source-inventory invariant of [CT]: the local source
exists when hydrated, contains a source-language file of its proof assistant, has an index shard,
and searching it can return formal content. A row that fails is repaired or removed, never kept to
preserve counts ([CT]).

### C3. Recall first; exclusion is narrow, reversible and recorded

Filtering follows the `FILTER-###` policies of [CT] and the decision guide [CF]. In summary, and
without replacing them: source membership, storage, index eligibility and rank are separate
(FILTER-003); hard exclusion needs a content-based argument and a higher evidence bar than
downranking (FILTER-002, FILTER-004); every exclusion is reversible, provenance-preserving and
recorded as data in the SQLite ledger indexed by `filtering/ledger/index.jsonl` (FILTER-005, FILTER-020); incomplete proofs are formal
prior work (FILTER-009); a blacklist materializes to exact files and SHA-256 hashes (FILTER-024);
recall is never traded for disk or index size (FILTER-021). Exact duplicates stay individually
addressable and are collapsed only in returned hits, with all aliases attached ([RM] "Design
decisions"; FILTER-006).

### C4. Sources follow upstream, and review is pinned to the exact bytes reviewed

The corpus follows each Git source's upstream `HEAD`; no human approves an upstream revision
(FILTER-023). A source whose upstream has no `HEAD` is lapsed and has no shard until its upstream
returns. A repository-review record is pinned to the SHA-256 snapshot of its work unit; any change
inside the unit makes the review lapse, and an exclusion stays active only while every file it
matched is unchanged, so an exclusion can hide only the bytes a reviewer inspected (FILTER-023).
Review coverage and exclusion are separate facts; the completed default is retain (FILTER-025).

### C5. Source checkouts are a disposable cache; the durable index is on the search host

Local source checkouts are a disposable hydration cache, not submodules and not the durable search
representation ([RM]; FILTER-026). The authoritative Zoekt shards live on the search host. Normal
work hydrates one source or one review batch, builds only the affected shard in transient staging,
publishes it, and dehydrates; no step requires unrelated sources to be present (FILTER-026). The
workstation is not a bulk scratch host: workflows keep their working set inside the repository and
remove the bulk state they create ([CT] "Connector storage and worktree locality").

### C6. The hosted search is the real index behind a typed public API

The static site under `site/` holds no index; it posts queries to the search host and renders the
answers ([RM] "The hosted search"). The public HTTP boundary is a FastAPI/Pydantic adapter whose
OpenAPI contract is generated from its models; an unmodified `zoekt-webserver` runs privately
behind it ([RM]). The site served locally by `just preview` is the same files that GitHub Pages
serves ([RM]).

### C7. Search-quality changes are experiments

A change to ranking, normalization, chunking, fusion, reranking or learned retrieval is an
experiment governed by [SP]: it is measured against the hand-reviewed gold set
`evaluation/search/gold.json` before adoption, and every claim about search quality is recoverable
from timestamped data tied to an exact corpus state in the append-only `ledger.jsonl` and `runs/`
([SP]; `evaluation/search/README.md`). Absence from the judgment list means unjudged, never
relevance 0 (FILTER-016; `evaluation/search/README.md`). Judgments of files that upstream tracking
moved lapse out of scoring and are recorded as lapsed (issue #4).

### C8. Public copy follows the copy rules and the public terminology

Reader-facing text follows `COPY-001` to `COPY-016` and the "Public terminology" table of [CT]:
one counted entry is a Source, the proof system is a Proof assistant, the mathematical
classification is a Topic.

### C9. The repository's own work is choosing and describing material

The repository's own value is choosing and describing the material to index and making it
searchable. Indexing, shard publication, directory mirroring and issue creation use the
established tool's own mechanism with at most a thin adapter. The current custom shard
publication engine (#24), in-place filter-history publication (#23), the Mizar mini-mirror (#25)
and the Git/Actions relay for source leads (#26) are recorded departures from this article, owned
by those issues.

## Engineering defaults particular to this repository

### E1. Test tiers

The focused loop is specified in `specs/000-feedback-loop/spec.md`, the only specification that
states timing. Tier 1 is the required core behavioural acceptance: the tests named as the
Independent Test of each P1 user story in `specs/001-prior-art-search/spec.md`. Every other test
is a higher tier. The search-quality evaluation (`just test-search-quality`), whole-corpus
filtering, sync and index recipes are corpus-scale runs and never part of the focused loop.

### E2. Environment and storage

Lean, Sage and other mathematical tooling come from the shared math container
`ghcr.io/dzackgarza/sage:develop` (`AGENTS.md`). The API server is a `uv` project under `server/`.
Model-weight stacks are not installed on the connector to test a search hypothesis ([CT]
"Connector storage and worktree locality").

### E3. Known hazards are recorded in TRAPS.md

A behaviour of Zoekt, the shell or the hosting path that failed silently is recorded in [TR] when
found. Recipes never use `path` as a variable name, because in zsh it is tied to `PATH` ([RM]
"Design decisions").

## Roles

- Zack Garza owns the corpus scope, the inventory and the public site.
- Agents implement under this constitution and the specifications under `specs/`. Repository
  reviews by agents follow FILTER-023 and FILTER-025.

## Work order

[L14] orders the work. `TODO.md` predates the issue tree; its open obligations belong in issues
under [L14] (`AGENTS.md` "Planning migration"). Open decisions recorded in issues are not settled
by specifications here; a specification links them as open.

## Governance

This constitution is amended by a commit that states the change and its source. Versions follow
semantic versioning: a removed or redefined principle is a major change, a new principle or a
materially expanded rule is a minor change, a clarification is a patch. A `FILTER-###` or
`COPY-###` policy is amended in `CONTRIBUTING.md` under its own stable identifier.

**Version**: 1.0.0 | **Ratified**: 2026-12-12 | **Last Amended**: 2026-12-12

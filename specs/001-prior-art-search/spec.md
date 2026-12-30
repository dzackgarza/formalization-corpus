# Feature Specification: Prior-art search across formalized mathematics

**Feature Branch**: `001-prior-art-search`

**Created**: 2026-12-12

**Status**: Baseline (describes the behaviour implemented at `9a7c56b`; open decisions are linked
to their issues and not settled here)

**Input**: The product described in `README.md`, `CONTRIBUTING.md`, `docs/CORPUS-FILTERING.md`,
`evaluation/search/README.md`, `evaluation/search/SCIENTIFIC_PROTOCOL.md`, `TRAPS.md` and the
suites under `server/tests/` and `evaluation/search/`, under the constitution of this repository.
The `FILTER-###` and `COPY-###` policies of `CONTRIBUTING.md` and the decision guide
`docs/CORPUS-FILTERING.md` are normative requirements of this specification and are cited rather
than repeated.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Ask whether mathematics is already formalized (Priority: P1)

A mathematician or an agent sends a query to the hosted search, from the site or the JSON API, and
gets the files across all proof assistants that match, each linked to its upstream location.

**Why this priority**: This is the product (constitution C1, C6).

**Independent Test**: `server/tests/test_app.py`, run with `just test-file`.

**Acceptance Scenarios**:

1. **Given** a Zoekt query with optional `repo:` and `file:` filters, **When** it is posted to
   `/api/search`, **Then** the adapter validates it against the public Pydantic models, forwards it
   to the private Zoekt backend, and returns the backend result with its request shape preserved.
2. **Given** a batch of queries posted to `/api/search/batch`, **When** answered, **Then** results
   keep their order and query identity, a backend error is reported per query, and cached answers
   are reused.
3. **Given** a backend reply with no files, **When** returned, **Then** the file list is
   normalized for single and batch search.
4. **Given** byte-identical hits in several sources, **When** returned, **Then** one hit is
   retained and every exact-content alias is attached to it; import-only navigation hits and other
   retained metadata roles are kept but demoted, in a stable order.
5. **Given** an invalid request, **When** it is posted, **Then** the error keeps the public error
   shape.
6. **Given** `/api/openapi.json`, **When** fetched, **Then** it is generated from the Pydantic
   models, and the site's API page renders it.
7. **Given** a cache miss shared by concurrent identical requests, **When** answered, **Then** one
   request reaches Zoekt; the cache holds entries for 5 minutes, at most 64 MiB in total, 8 MiB
   per entry and 256 entries (README "The hosted search").
8. **Given** `/api/list`, **When** called, **Then** it enumerates indexed sources and is not served
   from the search cache.

### User Story 2 - Keep the inventory true (Priority: P1)

A maintainer changes `sources.tsv`, a repository review or a filter decision, and the gates refuse
any state that breaks the inventory, review or filtering rules.

**Why this priority**: An absence claim is only as good as the inventory and the filtering behind
it (constitution C2, C3, C4).

**Independent Test**: `evaluation/search/test_repository_review.py`,
`evaluation/search/test_filtering.py` and `just check-sources`.

**Acceptance Scenarios**:

1. **Given** `sources.tsv`, **When** `just check-sources` runs, **Then** it fails on a duplicate URL
   or directory name and on a cross-prover source that `SOURCES.md` does not document.
2. **Given** an active source without a campaign catalogue entry, a filter-state snapshot entry or
   a published shard, **When** the validators run, **Then** they fail (`repository-review.py
   validate`, `validate-filter-state.py`, `build-metrics.py`).
3. **Given** a repository-review record, **When** it is appended, **Then** it pins the SHA-256
   snapshot of its unit, states what was inspected and a default disposition, and every exclusion
   rule resolves to a finite nonempty set of catalogued files with path, size and SHA-256; rules
   overlap nowhere (FILTER-024, FILTER-025).
4. **Given** a change inside a reviewed unit, **When** the catalogue is rebuilt, **Then** the review
   lapses and only exclusion rules whose files are unchanged stay active (FILTER-023).
5. **Given** a filter-ledger shard, **When** replayed, **Then** append order is preserved and
   snapshot drift is detected.

### User Story 3 - Refresh the index one source at a time (Priority: P1)

A maintainer or the nightly `index` workflow refreshes the index without holding the whole corpus
on local disk.

**Why this priority**: The corpus is larger than the connector's disk; per-source residency is the
supported state machine (constitution C5; FILTER-026).

**Independent Test**: `evaluation/search/test_remote_index_residency.py` and
`evaluation/search/test_source_cache_filters.py`.

**Acceptance Scenarios**:

1. **Given** a source whose catalogue entry or filter decisions differ from its provenance record
   on the search host, **When** `just source-refresh-index` runs, **Then** that source is hydrated
   at its catalogued revision, indexed, installed on the search host and released, one source at a
   time, resuming from recorded provenance after an interruption.
2. **Given** a source cache, **When** inspected, **Then** it keeps no persistent local index, and
   shard lookup uses the search host.
3. **Given** a retired source, **When** reindexed, **Then** its remote shard is removed without a
   local index build.
4. **Given** a hydrated checkout with Git LFS or clean/smudge filters, **When** checked, **Then** it
   reads as clean, real changes are rejected, and garbage collection keeps a dirty checkout and
   releases a clean one.

### User Story 4 - Measure a search change before adopting it (Priority: P2)

A maintainer evaluates a ranking or filtering change against the frozen gold benchmark and records
the run.

**Why this priority**: Search-quality changes are experiments (constitution C7).

**Independent Test**: `evaluation/search/test_evaluate.py` and `evaluation/search/test_lablog.py`
with `just test-file`; `just test-search-quality` compares a live run with the committed baseline.

**Acceptance Scenarios**:

1. **Given** `gold.json`, **When** `evaluate.py --validate-only` runs, **Then** judgments are
   validated against the catalogue even when the source cache is ghosted, and judgments of files
   removed upstream are listed as lapsed and excluded from scoring.
2. **Given** a run report, **When** it is recorded with `lablog.py run`, **Then** an immutable,
   timestamped run artifact and an append-only `ledger.jsonl` entry exist.

### User Story 5 - Look up literature correspondences (Priority: P2)

A user looks up the formal counterparts of a textbook or paper result, or the literature cited by a
formal declaration.

**Independent Test**: `server/tests/test_literature.py`.

**Acceptance Scenarios**:

1. **Given** `GET /api/literature` with `work` and `locator`, or with `repository`, `revision` and
   `declaration`, **When** answered, **Then** each set of constraints holds on one endpoint of a
   Literature Links assertion, and the response carries every endpoint, provider assertion,
   default and provenance (README "Literature correspondences").
2. **Given** a joint bundle of evidence or a versioned arXiv identifier, **When** looked up,
   **Then** the bundle is not expanded into independent matches, and the version selects that
   version.

### User Story 6 - Suggest a source (Priority: P3)

A visitor submits a URL, with optional notes, as a lead for a new source.

**Independent Test**: `server/tests/test_app.py` cases
`test_source_lead_is_transported_without_changing_main` and
`test_source_lead_validation_and_openapi_boundary`.

**Acceptance Scenarios**:

1. **Given** a valid URL posted to `/api/submit/source`, **When** accepted, **Then** a public
   GitHub issue labelled `source lead` results, and nothing writes to `sources.tsv` or a parallel
   intake database (`CONTRIBUTING.md` "Source-lead intake"). The transport is open decision O3.

### Edge Cases

- `zoekt-webserver -html=false` without `-rpc` serves no API while `/healthz` answers (TRAPS.md).
- A Git source whose upstream has no `HEAD` is lapsed and has no shard (FILTER-023).
- PVS `.prf` files are primary proof content, including files above Zoekt's default size limit
  (README "Design decisions").
- `just search` fails with a diagnostic when `.zoekt/` holds no shards and points to
  `just search-remote`.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `sources.tsv` is the canonical inventory with the six fields of constitution C2, and
  every active row satisfies the source-inventory invariant of `CONTRIBUTING.md`.
- **FR-002**: Synchronization keeps only the proof-source extensions of each source's proof
  assistant plus minimal build metadata, by sync group (`routine`, `bulk`, `cross-prover`), and
  writes a group-specific failure log with one `url<TAB>path<TAB>REASON` line per failed source
  (README "Failure accounting").
- **FR-003**: Index eligibility follows the `FILTER-###` policies and `docs/CORPUS-FILTERING.md`;
  every file-level decision and its evidence is recorded in the SQLite ledger indexed by `filtering/ledger/index.jsonl`; the
  README/import-navigation material has its own auxiliary index.
- **FR-004**: The public API exposes `/api/search`, `/api/search/batch`, `/api/list`,
  `/api/submit/source`, `/api/literature` and `/api/openapi.json` through the FastAPI/Pydantic
  adapter, with the cache of User Story 1.
- **FR-005**: `site/` is static, holds no index, and its `corpus.json`, `topics.json` and
  `metrics.json` are generated from the manifests (`scripts/build-site.py`, `just metrics`).
- **FR-006**: Normal index maintenance is per source as in User Story 3; whole-corpus recipes are
  maintenance paths, not requirements (FILTER-026).
- **FR-007**: Search-quality claims follow `evaluation/search/SCIENTIFIC_PROTOCOL.md`.
- **FR-008**: Reader-facing copy follows `COPY-001` to `COPY-016` and the public terminology.

### Key Entities

- **Source**: one row of `sources.tsv`; its directory name is its identity.
- **Review unit / review record**: a catalogued subtree of a source and its snapshot-pinned review.
- **Filter decision**: a file-level eligibility decision with evidence in the filter ledger.
- **Shard**: a Zoekt index shard of one source, durable on the search host.
- **Gold judgment**: a relevance grade 0-3 of one file for one query.
- **Literature assertion**: a Literature Links record with its endpoints and provenance.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Every active source in `sources.tsv` returns formal content from the hosted search.
- **SC-002**: The tests named in the Independent Test of each P1 story pass (constitution E1).
- **SC-003**: Every exclusion active in the index resolves to exact files and hashes recorded in
  the catalogue.

## Assumptions

- The search host, its SSH access and the GitHub Pages site are provisioned outside this
  repository's tests.

## Open decisions

- **O1** (#5): admitting a source. README says a source is added by adding one row to
  `sources.tsv`; the gates refuse such a row until its catalogue entry, filter-state entry and
  published shard exist. Until #5 lands, admission requires the single-source intake before push.
- **O2** (#23, #24): one publication boundary for filter history and search decisions, and
  replacing the custom remote shard publication and rollback engine with Zoekt's own index
  management (constitution C9).
- **O3** (#26): source-lead transport. `CONTRIBUTING.md` "Source-lead intake" describes the current
  transient `source-lead/*` Git ref and Actions relay; #26 replaces it with direct issue creation.
- **O4** (#25): Mizar intake through a standard directory-mirroring tool.
- **O5** (#21): stop reviewer fan-out when the configured model is unavailable.
- **O6** (#4): remap or re-judge the gold judgments lapsed by upstream tracking, and regenerate the
  baselines.
- **O7** (#22): Literature Links indexing. `/api/literature` exists; the remaining acceptance of
  #22 (coverage, retrieval-quality measurement, owner exports) is open.

# formalization-corpus

One search across formalized mathematics, whichever assistant it was written
in: *has this definition, construction, statement, or theorem already been
formalized, and where?* A hit in Rocq shows that the mathematics has already
been formalized even though it cannot be imported into Lean; a hit in Mathlib
both locates the formalization and can be imported directly.

Lean is where most of this material currently lives, which is why most of the
corpus is Lean. It is not what the corpus is about.

[`sources.tsv`](./sources.tsv) is the canonical source inventory: one row per
formalization source, with its URL, local directory, proof assistant, transport,
sync group, and discovery provenance. [`SOURCES.md`](./SOURCES.md) is a
human-maintained topic guide and annotation layer over notable sources; it is
not a second inventory.

## What the corpus contains

The active source table contains catalogued, indexable sources. A source is an independently
addressable formalization library, repository, or published source distribution:
Mathlib is one source, UniMath is one source, and the Mizar Mathematical Library
is one source. How a source was discovered does not change its identity.

`sources.tsv` records six fields:

- `url` — canonical upstream location;
- `directory` — local checkout/mirror location and search-index identifier;
- `proof_assistant` — Lean, Rocq, Agda, Isabelle, HOL, Mizar, Metamath, ACL2, PVS, Twelf, or Rzk;
- `transport` — `git`, `gitlab`, or `web-dir`;
- `sync_group` — operational refresh cadence (`routine`, `bulk`, or `cross-prover`);
- `discovered_via` — provenance such as `registry` or `reservoir`.

`pending-sources.tsv` holds the candidates: sources that have been found but not yet
catalogued and indexed. To add a source, commit its row there, with its description in
`descriptions.tsv` and its topics in `source-topics.tsv` when they are known, and
dispatch the `index` workflow with the row's URL or identifier as `admit`:

```sh
gh workflow run index.yml -f admit='https://github.com/OWNER/REPO OWNER2__REPO2'
```

For each candidate the workflow moves the row to `sources.tsv`, writes its catalogue and
filter decisions in the same commit, and installs its shard on the search host. No local
checkout or index is needed. If any step fails, the records return to the commit before
that source and the row is still a candidate. A row belongs in `sources.tsv` only
together with its catalogue, because the corpus gates judge the whole table; the nightly
refresh therefore returns a row without one to the candidates and admits it from there.

The last two fields are ingestion/maintenance metadata only. In particular, a
Lean repository discovered through Reservoir is still simply a Lean source. The
separate `reservoir-index/` checkout is package metadata used to discover more
source repositories; it is not itself a source category.

Synchronization keeps only the proof-source extensions appropriate to each proof
assistant plus minimal build metadata where needed. Definitions, structures,
specifications, theorem statements, constructions, and proofs are all searchable.
Local source checkouts are a **disposable hydration cache**, not the durable search
representation and not Git submodules. The connector/workstation keeps only the registry,
committed audit catalogue/manifests/filter ledger, and transient per-source build state;
the authoritative persistent Zoekt shards live on the search host. A source is normally
absent ("ghosted") after its shard is built and installed remotely. Rehydrate only the
repository or review batch being inspected; filtered hard-link views are likewise
per-source ephemeral build state.

## Workflow

```sh
just build-tools        # build zoekt-index, zoekt, and the Lean ast-grep parser
just review-batch-hydrate RRB-0008   # hydrate only this batch at pinned source revisions
# inspect units and append review records
just review-batch-index RRB-0008     # refresh metadata, publish affected shards, then dehydrate
just source-cache-status REPO        # inspect one source's hydrated/ghost/index state
just source-refresh-index            # rebuild only sources whose committed inputs changed
just source-seed-index fresh         # exceptional fresh bootstrap, one source at a time

# Whole-corpus maintenance/reproducibility commands (not the normal review loop):
just sync               # refresh the routine sync group
just sync-bulk          # refresh the large secondary sync group
just sync-cross-prover  # refresh non-Lean proof-assistant sources
just filter-state       # full hydrated-snapshot classifier
just filter-views       # full hard-link views
just index              # full primary-index rebuild
just index-metadata     # full separate README/import-navigation index
just metrics            # validate corpus membership and regenerate public totals
just site               # regenerate committed static source metadata
just preview            # deploy site/ to formalization-corpus-preview.localhost
just check-sources      # verify static source-table identities and cross-prover documentation
just eval-search        # measure the frozen mathematician-facing retrieval benchmark
just test-search-quality # compare retrieval scores with the committed same-index baseline
just search-remote "Nat.Prime"           # hosted JSON search; no local index required
just search "Nat.Prime"                  # local Zoekt search (requires .zoekt shards)
just ast "def $NAME : $TYPE := $VALUE"   # Lean syntax-tree pattern search
just publish            # ship the index to the search host
just deploy-api         # deploy FastAPI adapter + stock Zoekt backend binary
```

See [`CONTRIBUTING.md`](./CONTRIBUTING.md) for the source-inventory invariant,
public terminology, numbered copy/information-design rules, and the conservative
`FILTER-###` contract for corpus/index cleanup.  The detailed filtering decision
guide is [`docs/CORPUS-FILTERING.md`](./docs/CORPUS-FILTERING.md).

## The hosted search

[dzackgarza.github.io/formalization-corpus](https://dzackgarza.github.io/formalization-corpus/)
searches the corpus from a browser. It is the real index behind it, not a
derived summary: the web interface queries the same index, compiling its
proof-assistant/source/topic controls to backend filters.

The work is split by what each side can host:

| Where | What it serves | Why there |
| --- | --- | --- |
| GitHub Pages (`site/`) | The page, the query UI, the source table | Static, versioned with the source metadata, free to serve |
| `formalization-corpus.dzackgarza.com` | Search API and OpenAPI contract | The multi-gigabyte Zoekt index cannot live in a Pages site |

The page holds no index. It posts a zoekt query to the search host and renders
what comes back, so nothing but the answer crosses the wire. `site/corpus.json`
is generated from the manifests by `scripts/build-site.py`, which is how a hit
in `leanprover__hex-lll` links back to its file on GitHub.

The search host carries the durable index alone — no source checkouts and no indexing
work. Normal repository-review work builds only the affected repository shard(s) in a
transient local staging directory and atomically installs them on the search host over
SSH/rsync. The connector does not retain a full `.zoekt` mirror. `just index` plus `just
publish` remains an explicit whole-corpus maintenance path for a machine intentionally
holding a complete local index. On a disk-constrained workstation, do not run
`just index` just to recover search: use `just search-remote "IsometryEquiv"`
against the published shards instead. For maintainers who need to rebuild the
published index, `just source-refresh-index` replaces only sources whose
committed inputs changed. For an intentional complete reseed, with search-host
SSH access and enough space for the largest individual source and its staged
shards, use `just source-seed-index fresh`. It hydrates, builds, publishes, and
dehydrates each source in turn, without accumulating a full local index. This
rewrites the production shard set; it is not a prerequisite for querying it.
See [TRAPS.md](./TRAPS.md) for disk-space considerations. Zoekt watches its shard
directory, so replaced shards load without a restart. The
public HTTP boundary is a small FastAPI/Pydantic adapter on `127.0.0.1:6070`.
An unmodified `zoekt-webserver` listens privately on `127.0.0.1:6071` and is not
exposed by nginx.

For local visual review, `just preview` deploys the same `site/` tree that GitHub
Pages serves to `/var/www/static-sites/formalization-corpus-preview/`. The
machine's existing nginx `*.localhost` static-site vhost exposes that copy at
`http://formalization-corpus-preview.localhost/`; no preview daemon, alternate
build, or additional TCP port is involved. The local and GitHub Pages frontends
are therefore the same files; access to the separate search API is a CORS concern
of that API, not a reason to fork the frontend.
The Zoekt binary is built unmodified from `tools/sourcegraph__zoekt`:

```sh
GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -o zoekt-webserver ./cmd/zoekt-webserver
```

It runs with `-html=false -rpc` on the private backend port. FastAPI proxies
`/api/search` and `/api/list`, validates the public request models, generates
`/api/openapi.json` from those models, and supplies permissive CORS for the
public read-only API. Search responses use a bounded in-process LRU/TTL cache:
5 minute TTL, 64 MiB total, 8 MiB per entry, 256 entries maximum. Concurrent
identical cache misses are coalesced so only one request reaches Zoekt.

## Querying it

The JSON API is open — no key, no account. FastAPI publishes its
OpenAPI 3.1 contract at
[`/api/openapi.json`](https://formalization-corpus.dzackgarza.com/api/openapi.json).
The [API page](https://dzackgarza.github.io/formalization-corpus/api.html) renders
that live contract with Scalar; request/response schemas and client snippets
therefore come from the API rather than a second hand-maintained copy. See the
[For agents](https://dzackgarza.github.io/formalization-corpus/agents.html) page
for a compact agent prompt and optional OpenAPI-to-MCP setup.
From a checkout, `just search-remote 'IsometryEquiv file:\.lean$'` sends the
query to the hosted API and prints its JSON response (up to 20 files, with
matching chunks). It requires `jq` and `curl`, but neither Zoekt binaries nor
local shards. HTTP and transport failures exit nonzero. The query accepts the
same Zoekt `repo:` and `file:` filters as local search.

For other queries and options, invoke the API directly:

```sh
curl -s https://formalization-corpus.dzackgarza.com/api/search \
  -H 'Content-Type: application/json' \
  -d '{"Q": "Hasse invariant file:\\.lean$", "Opts": {"MaxDocDisplayCount": 20}}' \
  | jq -r '.Result.Files[] | "\(.Repository)  \(.FileName)"'
```

`Opts` worth knowing: `MaxDocDisplayCount` caps files returned, `ChunkMatches`
returns the matching lines rather than bare filenames, `NumContextLines` adds
context, and `Whole` returns each file in full. `/api/list` enumerates indexed
sources.

A source is added as one row of `sources.tsv`, but the commit and push gates
refuse the row until the source has a campaign catalogue entry, a filter-state
snapshot entry and a published shard, so admission currently needs the
single-source intake before the push (issue #5). Add or update a `SOURCES.md`
entry only when a human topic annotation or reference note is useful.
`proof_assistant` determines
which source extensions are materialized; `sync_group` controls refresh cadence
without splitting the inventory into multiple files.

## Usage facts

- `just search` is the local-index command. It fails with a diagnostic if
  `.zoekt/` has no shards, and otherwise uses `zoekt -r`, which **prints the
  repository names** containing a match. It is not a filter.
- `just search-remote` queries the authoritative hosted index and returns JSON;
  use it on a normal ghosted checkout rather than rebuilding the local index.
- `zoekt -l` lists file names. `repo:` and `file:` are regular-expression
  filters usable inside queries.
- `just ast` runs a Lean syntax-tree pattern across the corpus via
  `ast-grep` with the custom `tree-sitter-lean` parser (see `sgconfig.yml`).
  Metavariable queries use `$NAME` syntax.
- For raw text across the whole corpus, `rg` works directly on the checkout
  directories.

## Design decisions

- **Zoekt for broad lexical search.** Shards are cheap to build and update
  incrementally, and the index is queryable at source granularity.
  Recorded at ord 18083 of the corpus-building session.
- **`ast-grep` + `tree-sitter-lean` for structural search.** Pattern queries
  over the Lean syntax tree, run per-repository via `sgconfig.yml`.
- **Lean LSP-based verification** (typechecking candidate declarations) was
  considered but not built; candidate hits from Zoekt/ast-grep are verified
  against the pinned Mathlib checkout instead.
- **Sparse proof-source checkouts.** Lean repositories keep Lean source and
  build metadata; cross-prover repositories keep only the formal source
  extensions appropriate to their prover plus their README. This keeps the
  corpus disk-light without discarding searchable definitions or proofs.
- **The primary index is a reversible filtered view.** Zero-byte source files,
  conventional Lean build metadata, ACL2 `.sys` artifacts, and parser-verified
  Lean import-only modules are excluded under the stable `FILTER-###` policies;
  source checkouts are unchanged. README/import-navigation material has its own
  auxiliary index. Every file-level decision and its evidence is recorded in
  the SQLite ledger indexed by `filtering/ledger/index.jsonl`.
- **Exact duplicates keep provenance.** Byte-identical formal files remain
  individually addressable by source/path, but duplicate returned hits are
  collapsed by the API and all exact-content aliases are attached to the retained
  result. Physical content deduplication is not used while it would weaken
  source/path search semantics.
- **PVS `.prf` files are primary proof content.** Inspection showed that they
  contain proof scripts, tactic invocations and obligations, not disposable
  traces. They are searched alongside `.pvs`, including files above Zoekt's
  default document-size limit.
- **No commit pinning.** Git sources are shallow-checked-out at their current
  HEAD; direct distributions such as MML mirror their current published source.
  The corpus is a snapshot as of the last relevant sync.
- **`path` is never used as a variable name in recipes**: in zsh it is the
  array tied to `PATH`, so assignment silently destroys the environment.
  Recipes use `dir`.

## Failure accounting

`sync-manifest.zsh` writes group-specific failure logs such as
`sources-routine-missing.now`, `sources-bulk-missing.now`, or
`sources-cross-prover-missing.now` (gitignored), one `url<TAB>path<TAB>REASON`
line per failed source. Git-backed reasons include
`CLONE-FAIL`, `SPARSE-FAIL`, `UPDATE-FAIL`, and `FETCH-FAIL`; direct directory
sources can report `WEB-SYNC-FAIL`. Re-run the sync recipe to retry; existing
working checkouts are updated in place.

### Literature correspondences

The search page and `GET /api/literature` look up whole Literature Links assertions. Search by `work` (DOI, ISBN, arXiv identifier, bibliography key, or title) and `locator`, or by `repository`, `revision` and `declaration`. Each set of constraints must hold on one endpoint. For example, `?work=05GG` returns the Mathlib citations for Stacks tag 05GG. `?declaration=AdicCompletion.isAdicComplete` reverses the lookup. A versioned arXiv identifier selects that version. Use `version` for explicitly recorded editions, `provider` and `relation` to filter evidence, and `offset` to continue a page.

The response includes all subject and object endpoints, provider assertions, defaults, and immutable provenance. A `noMatch` assertion records a provider's claim within its stated scope. An empty object retains the unlinked source. The API reports independent verification separately. Generic cross-prover endpoints can record a versioned location profile, e.g. a Rocq qualified constant, Agda qualified name, or Isabelle theorem under `location.declaration` with the source module or theory. The profile URI and any extra location fields survive ingestion. [Cross-prover location profiles](docs/literature-locations.md).

The deploy script publishes `server/literature-providers.json` through the upstream v1.0.2 reader into SQLite on the search host. Each changed provider replaces its previous snapshot in one transaction. Failed fetches leave its previous revision intact. File/line diagnostics identify malformed records. Git providers are hydrated to temporary sparse trees and released. The Mathlib citation artifact is pinned by workflow run and SHA-256 and mirrored alongside the manifest to survive artifact expiry. Provider annotations are independent of the formal-code source inventory.

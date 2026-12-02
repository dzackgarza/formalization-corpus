# Traps

Behaviour of zoekt, the shell, and the hosting path that cost time here. Each
entry is a thing that failed silently or reported success while doing nothing.

## zoekt

**The JSON API is gated on `-rpc`, not on `-html`.** `web/server.go` registers
`/api/` under `if s.RPC`, so `zoekt-webserver -html=false` without `-rpc`
serves no HTML *and* no API: every `/api/search` returns 404, while `/healthz`
answers and the process looks healthy. CORS headers are emitted on the 404,
which makes it look like a routing problem in the caller.

**`Stats` is embedded in `Result`, not nested under it.** The reply is
`{"Result": {"Files": [...], "FileCount": 122, "MatchCount": 483, "Duration":
28853571, ...}}`. Reading `result.Stats.FileCount` yields `undefined` in JS
with no error — every counter renders blank and the page still looks like it
works. `Duration` is nanoseconds.

**`ChunkMatch.Content` is base64 of raw bytes, and `Ranges` are byte offsets
into the whole file.** To mark matches inside a chunk, subtract
`ContentStart.ByteOffset` from each range. Decoding the base64 with `atob`
alone corrupts every non-ASCII character, which in this corpus means most
mathematical notation (`ℍ`, `≃ₗᵢ[ℝ]`, `𝕜`): map the binary string to bytes and
run it through `TextDecoder`.

**`sym:` queries need ctags at index time.** `zoekt-index` without ctags
available produces shards with no symbol data, and `sym:Anything` then returns
zero matches rather than an error. Silent, and indistinguishable from "this
symbol does not exist" — which is the one conclusion this corpus exists to
support, so it is worse than a crash.

**`zoekt-webserver` watches its shard directory** (`NewDirectorySearcherFast`),
so `just publish` needs no restart and no privileged step. Do not add one.

**The index is far larger than the sources.** Before the September 2026
cross-prover expansion, 45k Lean files plus 8.9k Rocq and Agda files produced
about 4.6 GB of shards across 864 shard files. That is a historical measurement,
not a size estimate for the expanded corpus. After indexing all 45 cross-prover
sources on 2026-09-13, `.zoekt/` measured 9.8 GB while the corresponding
`port-sources/` sparse checkouts measured 3.2 GB. Check free disk space before
`just index` or `just index-ports`; ACL2 and AFP alone split across many large
shards. **Rack-specific update (2026-09-15):** the connector box had only 11 GB
free on a 144 GB filesystem while this checkout already used 13 GB, including
about 10 GB of `.zoekt`. A fully hydrated checkout was about 22 GB on the laptop.
That is enough for selective batch hydration and per-repository reindexing, but
not enough safety margin for routine all-source hydration or a clean full-index
rebuild. Keep rack work incremental until at least another 20–30 GB is free;
30–40 GB free is preferred for routine full-corpus rebuilds. `.index-primary`
uses hardlinks when possible, so do not double-count its apparent size as physical
usage. The index is already too large for static hosting: GitHub Pages caps a
published site at 1 GB.

## Counting declarations

**Neither grep nor the bundled grammar counts Lean declarations, and both fail
quietly.** A count of theorems is the one statistic a reader of this corpus
actually wants, and there is currently no sound way to produce it here.

Matching a keyword at the start of a line counts text that looks like a
declaration: `theorem` inside a docstring or a comment, a name mentioned in
prose. It over-counts, and nothing in the output says by how much.

`tools/Julian__tree-sitter-lean` is a real parser and does better where it
parses — `lemma` arrives as a `theorem` node, a declaration spanning ten lines
is one node — but it does not parse Lean 4 as Mathlib writes it. Measured
against the pinned checkout: **7,787 of 8,795 Mathlib files contain an `ERROR`
node** (89%), and declarations inside an error region are invisible to it.
`Mathlib/Analysis/Quaternion.lean` yields 24 `theorem` nodes against 29 lines
opening a theorem or lemma. The undercount is silent and unbounded.

The two methods disagreed by 12% on Mathlib (187,785 keyword lines against
165,947 parsed nodes), which is the only reason the problem was visible at all.

A real count comes from Lean's own elaborated environment — the declarations in
a built `Environment`, which is what `doc-gen4` and LeanExplore report. That
needs each project built, which is not available for 859 unbuilt checkouts. So
the site states what mathematics is in the corpus and names no totals. Do not
reintroduce a count from either method.

The cross-prover corpus makes an aggregate "number of theorems" or "number of
definitions" even less meaningful: each prover has different declaration forms,
generated material, namespace/module conventions, and notions of what constitutes
a theorem-like entity. Repository and source-file counts are operational facts;
formal-entity totals require a prover-aware elaborated index and must not be
approximated by regexes across source text.

## Hosting

**Local preview is just a local deployment of the GitHub Pages tree.** The laptop
already serves `/var/www/static-sites/<name>` through a wildcard `*.localhost`
vhost. `just preview` copies `site/` to
`/var/www/static-sites/formalization-corpus-preview/`, yielding
`http://formalization-corpus-preview.localhost/` with no additional listener.
Do not reintroduce `python -m http.server` or consume a localhost port for this.
Do not add localhost-only branches to the frontend: the point is to inspect the
same bytes that will be published. If browser search from the local deployment is
needed, extend the existing search API's CORS policy rather than changing the
site or starting a second backend.


**Test the deployed URL, not a tunnel.** A page published on GitHub Pages calls
the production endpoint. Verifying it against `localhost` through an ssh
tunnel or a hand-started adapter tests a configuration that will never exist
again. `curl -X POST
https://<host>/api/search` takes two seconds and is the only check that means
anything.

**Keep Zoekt private and unmodified.** Public HTTP concerns belong in the
FastAPI adapter on `127.0.0.1:6070`; stock `zoekt-webserver` listens only on
`127.0.0.1:6071`. OpenAPI generation, Pydantic validation, CORS, caching, and
request coalescing must not be patched into the vendored Zoekt checkout.

**Cloudflare wildcard DNS hides the missing vhost.** Every `*.dzackgarza.com`
name already resolves, so a subdomain with no nginx server block still answers
200 from the default vhost. A working DNS lookup and a 200 on `/` prove
nothing about whether the service exists.

**The origin certificate does not cover new subdomains.** It is a single
certbot cert with an explicit SAN list; a new name needs `certbot --nginx
--expand --cert-name dzackgarza.com` naming *every* existing `-d` as well, or
the others are dropped.

## Shell

**A global Git `url.*.insteadOf` rule can silently turn public HTTPS clones back
into SSH.** This laptop has carried `url.git@github.com:.insteadof
https://github.com/`; a partial clone then appears to succeed but the later
`git checkout` performs its lazy blob fetch over SSH and can hang indefinitely
when the connector does not inherit an SSH agent. `sync-manifest.zsh` therefore
runs public-source network and checkout commands through `scripts/source_git.py`
and records GitHub origins as their canonical HTTPS URLs. The wrapper isolates
global configuration except for content-filter definitions (`filter.*`), which
must also be used by `source-cache.py` for cleanliness checks. Do not restore
ambient URL rewrites or suppress the filters during either operation.

**`pgrep -f <pattern>` matches its own invoking shell.** The command line
containing the pattern is itself a process, so `pgrep -f 'just sync'` inside a
script that mentions `just sync` always finds a match. Two failures here: a
guard loop `while pgrep -f 'sync-manifest|just sync'; do :; done` spun forever
and the indexing step it guarded never ran, and `pkill -f` repeatedly killed
the wrapper shell before doing its work (exit 144, no output, target still
alive). Use `pgrep -x <binary>`, or match on the absolute path.

**Interactive aliases break non-interactive scripts on this machine.** `ls` is
`eza`, so `ls | wc -l` counts a `total` header line and shard counts come out
one too high; `cp` is `cp -i`, so an overwrite silently aborts on a prompt
nothing answers; `tr 'A-Z' 'a-z'` dies with an `--icons` error. Use `command
ls -1`, `command cp -f`, `/usr/bin/tr`.

## Repository-review filtering traps

- **Review the authoritative hydrated source, not `.index-primary`.** The index is
  already filtered and cannot reveal material that an earlier rule hid. The
  repository-review catalogue is generated from source checkouts specifically to
  avoid self-confirming audits.
- **A source-local pattern is not a global class.** A generated/test/vendor path
  may be safe to exclude in one repository only because of source-specific
  evidence. Do not copy that selector to another repository without an
  independent review or a separately established corpus-wide invariant.
- **Do not carry blacklists across changed unit snapshots.** Added, removed,
  renamed, or changed files can invalidate the original losslessness argument.
  Fresh validation deliberately blocks indexing until the affected unit is
  re-reviewed; do not weaken that guard to make sync easier.
- **No regex/glob convenience rules.** Repository-review exclusions use exact
  paths, explicit path sets, or literal subtree prefixes. Broad pattern syntax
  makes future matching drift difficult to audit.
- **No-exclusion is a valid completed result.** A reviewed unit whose material
  has search value should record `default_action=retain` and `rules=[]`. Do not
  invent a blacklist merely to make a batch look productive.
- **Batch completion is review coverage, not bytes/files removed.** A few large
  exclusions do not dispose the remaining units. Every unit needs a fresh
  explicit review or remains pending/deferred.

- **Do not empty a tooling-only source with per-file blacklists.** If exhaustive
  repository inspection shows that the source itself violates `COPY-005`, record
  a whole-source `FD-012` retirement. The campaign catalogue and checkout remain
  frozen for audit even after the live inventory row is removed.


## Source cache and API deployment

For large sparse imports such as ACL2, expanding all untracked files in `git status`
is pathologically slow. Check tracked/index state and probe for the first untracked
entry separately; both checks fail closed. Reapply the sparse specification after
checkout. Complete the classification preflight before deleting any source so the
operator observes a stable boundary even with unsafe in-flight sources. An unanswered
upstream is a failure: do not hydrate it or remove its existing shard.

The API service runs as `zack` with `Restart=always`, so terminating uvicorn restarts
it without sudo. The legacy root-owned Zoekt service retains its ExecStart path,
which becomes a supervisor for stock Zoekt (6071) and FastAPI (6070). On the first
migration, SIGKILL of the old stock binary triggers `Restart=on-failure`. On subsequent
deployments, terminate the supervisor normally so its trap reaps both children before
exiting nonzero. SIGKILL of the supervisor leaves uvicorn behind in the service cgroup
and can wedge the unit in deactivating state.

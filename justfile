set shell := ["zsh", "-eu", "-o", "pipefail", "-c"]

[private]
sync:
    #!/usr/bin/env zsh
    SYNC_GROUP=routine ./sync-manifest.zsh sources.tsv
    while IFS=$'\t' read -r url dir; do
      if [[ -d "$dir/.git" ]]; then
        git -C "$dir" pull --ff-only
      else
        git clone --depth 1 --filter=blob:none "$url" "$dir"
      fi
    done < tools.tsv

[private]
sync-bulk:
    SYNC_GROUP=bulk ./sync-manifest.zsh sources.tsv

[private]
sync-reservoir: sync-bulk

[private]
sync-cross-prover:
    SYNC_GROUP=cross-prover ./sync-manifest.zsh sources.tsv

[private]
sync-ports: sync-cross-prover
[private]
sync-rocq-agda: sync-cross-prover

[private]
source-hydrate repository:
    python scripts/source-cache.py hydrate --repository "{{repository}}"

[private]
source-hydrate-latest repository:
    python scripts/source-cache.py hydrate --repository "{{repository}}" --latest

[private]
source-dehydrate repository:
    python scripts/source-cache.py dehydrate --repository "{{repository}}"

[private]
source-cache-status repository:
    python scripts/source-cache.py status --repository "{{repository}}"

[private]
source-cache-status-all:
    python scripts/source-cache.py status-all

[private]
source-dehydrate-all:
    python scripts/source-cache.py dehydrate-all

[private]
source-cache-gc:
    python scripts/source-cache.py gc

[private]
source-seed-index fresh="":
    #!/usr/bin/env zsh
    if [[ "{{fresh}}" == "fresh" ]]; then
      python scripts/source-cache.py seed --all --fresh
    else
      python scripts/source-cache.py seed --all
    fi

[private]
source-refresh-index:
    python scripts/source-cache.py refresh

[private]
review-batch-cache-status batch:
    python scripts/source-cache.py status --batch "{{batch}}"

[private]
review-batch-hydrate batch:
    python scripts/source-cache.py hydrate --batch "{{batch}}"

[private]
review-batch-dehydrate batch:
    python scripts/source-cache.py dehydrate --batch "{{batch}}"

[private]
review-filter-state batch:
    python scripts/refresh-review-filter-state.py --batch "{{batch}}" --allow-dirty
    python scripts/validate-filter-state.py

[private]
review-batch-reindex batch:
    python scripts/source-cache.py reindex --batch "{{batch}}"

[private]
review-batch-index batch:
    python scripts/refresh-review-filter-state.py --batch "{{batch}}" --allow-dirty
    python scripts/validate-filter-state.py
    python scripts/source-cache.py reindex --batch "{{batch}}"
    python scripts/source-cache.py dehydrate --batch "{{batch}}"

[private]
build-zoekt:
    mkdir -p bin
    cd tools/sourcegraph__zoekt && go build -o ../../bin/zoekt-index ./cmd/zoekt-index

[private]
register:
    uvx --from gita gita add --recursive --group formalization-corpus .

[private]
build-tools:
    cd tools/sourcegraph__zoekt && go build -o ../../bin/zoekt-index ./cmd/zoekt-index
    cd tools/sourcegraph__zoekt && go build -o ../../bin/zoekt ./cmd/zoekt
    cd tools/sourcegraph__zoekt && go build -o ../../bin/zoekt-webserver ./cmd/zoekt-webserver
    cd tools/Julian__tree-sitter-lean && tree-sitter build --output ../../.ast-grep/lean.so

[private]
index: filter-views
    #!/usr/bin/env zsh
    mkdir -p .zoekt
    python scripts/prune-index-shards.py .zoekt
    tail -n +2 sources.tsv | while IFS=$'\t' read -r _ dir _ _ _ _; do
      repo="${dir:t}"
      view=".index-primary/$repo"
      [[ -d "$view" ]] || { echo "missing primary view for $repo" >&2; exit 1; }
      ./bin/zoekt-index -large_file '**/*.prf' -index .zoekt "$view"
    done

[private]
index-cross-prover: filter-views
    #!/usr/bin/env zsh
    mkdir -p .zoekt
    python scripts/prune-index-shards.py .zoekt
    awk -F'\t' 'NR > 1 && $5 == "cross-prover"' sources.tsv \
      | while IFS=$'\t' read -r _ dir _ _ _ _; do
          repo="${dir:t}"
          view=".index-primary/$repo"
          [[ -d "$view" ]] || { echo "missing primary view for $repo" >&2; exit 1; }
          ./bin/zoekt-index -large_file '**/*.prf' -index .zoekt "$view"
        done

[private]
index-ports: index-cross-prover

[private]
index-metadata: filter-views
    #!/usr/bin/env zsh
    rm -rf .zoekt-metadata
    mkdir -p .zoekt-metadata
    for view in .index-metadata/*(/N); do
      files=("$view"/**/*(.N))
      (( ${#files} )) || continue
      ./bin/zoekt-index -index .zoekt-metadata "$view"
    done

[private]
metrics:
    python scripts/build-metrics.py

[private]
site:
    python scripts/build-site.py
    python scripts/build-topics.py

[private]
preview: metrics site
    mkdir -p /var/www/static-sites/formalization-corpus-preview
    rsync -a --delete site/ /var/www/static-sites/formalization-corpus-preview/
    @echo "http://formalization-corpus-preview.localhost/"

host := "zack@159.223.102.204"

[private]
publish-index:
    python scripts/check-published.py
    @echo "remote shard set already authoritative: https://formalization-corpus.dzackgarza.com"

[private]
publish: index metrics
    rsync -a --delete --partial --info=stats1 .zoekt/ {{host}}:lean-corpus/index/
    python scripts/check-published.py
    if ssh {{host}} 'systemctl is-active --quiet formalization-corpus-api.service'; then ssh {{host}} "pkill -TERM -u zack -f '/home/zack/lean-corpus/api/.venv/bin/uvicorn formalization_api.app:app' || true"; else echo 'FastAPI adapter inactive; filtered index published to the currently active search backend'; fi
    @echo "https://formalization-corpus.dzackgarza.com"

[private]
deploy-api:
    ./scripts/deploy-api.sh

[private]
check-sources:
    #!/usr/bin/env zsh
    cross_prover_missing=$(awk -F'\t' 'NR > 1 && $5 == "cross-prover" {print $1}' sources.tsv \
      | while read -r url; do normalized="${url%/}"; grep -Fiq "$normalized" SOURCES.md || echo "$url"; done)
    duplicate_urls=$(tail -n +2 sources.tsv | cut -f1 | sed 's|/$||' | tr '[:upper:]' '[:lower:]' | sort | uniq -d)
    duplicate_names=$(tail -n +2 sources.tsv | cut -f2 | awk -F/ '{print $NF}' | sort | uniq -d)
    if [[ -n "$cross_prover_missing" ]]; then
      echo "Cross-prover source documented nowhere in SOURCES.md:"
      echo "$cross_prover_missing"
      exit 1
    fi
    if [[ -n "$duplicate_urls" || -n "$duplicate_names" ]]; then
      echo "Duplicate source identity in sources.tsv:" >&2
      [[ -n "$duplicate_urls" ]] && printf 'URLs:\n%s\n' "$duplicate_urls" >&2
      [[ -n "$duplicate_names" ]] && printf 'names:\n%s\n' "$duplicate_names" >&2
      exit 1
    fi
    echo "sources.tsv has unique identities and all cross-prover sources are documented."

[private]
eval-search:
    python evaluation/search/evaluate.py --provider local --variant frontend_lexical_v2

[private]
test-search-quality:
    python evaluation/search/evaluate.py --provider local --variant frontend_lexical_v2 --compare evaluation/search/baselines/frontend_lexical_v2.json

[private]
eval-search-rerank:
    python evaluation/search/evaluate_rerank.py --candidate-pool 30 --output evaluation/search/experiments/reports/gemini_multiquery_rrf_cohere_v4_fast_v1.json

[private]
build-search-pool:
    python evaluation/search/build_pool.py evaluation/search/baselines/frontend_lexical_v1.json evaluation/search/experiments/reports/normalized_path_content_v1.json evaluation/search/experiments/reports/gemini_multiquery_rrf_v1.json evaluation/search/experiments/reports/gemini_multiquery_rrf_cohere_v4_fast_v1.json --depth 10 --output evaluation/search/pools/initial_top10_pool.json

[private]
audit-search-data output="/tmp/formalization-corpus-data-audit.json":
    python evaluation/search/audit_corpus_data.py --output "{{output}}"

[private]
repository-review-catalogue:
    python scripts/repository-review.py build
    python scripts/repository-review.py validate

[private]
repository-review-validate:
    python scripts/repository-review.py validate

[private]
repository-review-status:
    python scripts/repository-review.py status

[private]
repository-review-batch batch:
    python scripts/repository-review.py status --batch "{{batch}}"

[private]
filter-state:
    python scripts/build-filter-state.py
    python scripts/repository-review.py build
    python scripts/refresh-review-filter-state.py --all --allow-dirty
    python scripts/repository-review.py validate
    python scripts/validate-filter-state.py

[private]
filter-validate: repository-review-validate
    python scripts/validate-filter-state.py

[private]
filter-views: filter-validate
    python scripts/materialize-index-views.py

[positional-arguments]
[private]
search query:
    #!/usr/bin/env zsh
    set -eu
    shards=(.zoekt/*.zoekt(N.))
    if (( ${#shards} == 0 )); then
      print -u2 'Missing local Zoekt index: .zoekt contains no shard files.'
      print -u2 'Run just index only on a machine with a fully hydrated corpus and enough disk.'
      printf >&2 'For the hosted index, run: just search-remote %q\n' "$1"
      print -u2 'See README, Querying it, for the disk-light workflow.'
      exit 1
    fi
    exec ./bin/zoekt -index_dir .zoekt -r "$1"

[positional-arguments]
[private]
search-remote query:
    @jq -cn --arg query "$1" '{Q: $query, Opts: {MaxDocDisplayCount: 20, ChunkMatches: true}}' | curl --fail-with-body --silent --show-error --max-time 60 -H 'Content-Type: application/json' --data-binary @- https://formalization-corpus.dzackgarza.com/api/search

[private]
search-metadata query:
    ./bin/zoekt -index_dir .zoekt-metadata -r "{{query}}"

[private]
ast pattern:
    ast-grep run --custom-languages allow --config sgconfig.yml --lang lean --pattern "{{pattern}}" --no-ignore vcs --globs '*.lean' .

[private]
test-commit:
    printf 'def formedModuleAnswer : Nat := 42\n' | ast-grep run --custom-languages allow --config sgconfig.yml --lang lean --pattern 'def $NAME : $TYPE := $VALUE' --stdin --json=compact | jq -e 'length == 1 and .[0].text == "def formedModuleAnswer : Nat := 42"' >/dev/null
    python scripts/check-policy-codes.py
    python scripts/repository-review.py validate
    python scripts/validate-filter-state.py
    python evaluation/search/evaluate.py --validate-only
    python -m unittest discover -s evaluation/search -p 'test_*.py'
    uvx --with pytest pytest -q scripts/tests
    python evaluation/search/lablog.py validate
    cd server && uv run --frozen pytest -q

[private]
record-search-run report stage="candidate":
    python evaluation/search/lablog.py run "{{report}}" --stage "{{stage}}"

[private]
search-lablog:
    python evaluation/search/lablog.py show

[private]
test-push: test-commit
    #!/usr/bin/env bash
    set -euo pipefail
    temporary_site="$(mktemp -d)"
    trap 'trash "$temporary_site"' EXIT
    cp -a site/. "$temporary_site/"
    export FORMALIZATION_SITE_DIR="$temporary_site"
    just metrics site
    for data in corpus.json topics.json metrics.json; do
        jq empty "$temporary_site/$data"
    done
    test -s "$temporary_site/topics.html"
    test -s "$temporary_site/subjects.html"

[private]
source-sweep:
    #!/usr/bin/env bash
    set -euo pipefail
    idx="$(mktemp -d)/reservoir-index"
    git clone -q --depth 1 https://github.com/leanprover/reservoir-index "$idx"
    tail -n +2 sources.tsv | cut -f1 | sed -E 's#https://github.com/##; s#\.git$##; s#/$##' \
      | tr '[:upper:]' '[:lower:]' | sort -u > "$idx/../linked.txt"
    for d in "$idx"/*/*/; do
        [ -f "$d/metadata.json" ] || continue
        jq -r '[.data[0].dependencies[]?.name] | index("mathlib") != null' "$d/versions.json" 2>/dev/null | grep -q true || continue
        jq -r '[(.sources[0].repoUrl // ("https://github.com/" + .fullName)), (.stars|tostring), (.description // "" | gsub("[\\t\\n]";" "))] | @tsv' "$d/metadata.json"
    done | sort -t"$(printf '\t')" -k2,2nr | while IFS=$'\t' read -r url stars desc; do
        key="$(printf '%s' "${url#https://github.com/}" | tr '[:upper:]' '[:lower:]')"
        grep -qx "$key" "$idx/../linked.txt" || printf '%s\t%s\t%s\n' "$url" "$stars" "$desc"
    done

[doc("Run one test file or an exact case in that file.")]
test-file file case="":
    @ai-test-focus --runner pytest --file {{quote(file)}} {{if case == "" { "" } else { "--case " + quote(case) }}}

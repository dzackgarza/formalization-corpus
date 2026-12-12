# Feature Specification: Feedback loop for work on formalization-corpus

**Feature Branch**: `000-feedback-loop`

**Created**: 2026-12-12

**Status**: Baseline (describes the loop implemented at `9a7c56b` and the central `ai-test-focus`
of `dzackgarza/ai-review-ci` at `19ecd59`; requirements marked "Current state: not met" are not
yet implemented)

**Input**: Constitution E1 and the global constitution default "Feedback-loop specification":
one specification per Spec Kit setup states what the focused loop runs, its process bound, how
each run records its timing, and the triage of a loop that gets slow. This is the only
specification in this repository that states timing.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Run one test file or one case (Priority: P1)

A contributor changes the API server, the evaluation harness, the filtering scripts or the
repository-review tooling and runs only the test file, or the single case, that covers the change.

**Why this priority**: Every change is checked this way before a commit.

**Independent Test**: With a prepared interpreter, `just test-file
server/tests/test_app.py test_openapi_is_generated_from_pydantic_models` runs that one case and
exits with its pytest status.

**Acceptance Scenarios**:

1. **Given** a prepared interpreter, **When** the contributor runs `just test-file <file>`,
   **Then** `ai-test-focus --runner pytest` runs `python -m pytest -q` on that one file, with a
   JUnit report.
2. **Given** a case name, **When** the contributor runs `just test-file <file> <case>`, **Then**
   only that case runs; a selection that matches no test fails.
3. **Given** a directory instead of a file, **When** the contributor runs `just test-file`,
   **Then** the command fails without running tests.
4. **Given** a run that has not finished 60 seconds after it started, **When** the bound expires,
   **Then** the process group is killed and the command exits with status 124.
5. **Given** another focused run holding the repository lock, **When** a second starts, **Then**
   the second fails at once instead of waiting.

### User Story 2 - Read the timing of earlier runs (Priority: P1)

A contributor who suspects that a test or the loop got slower compares recorded durations.

**Why this priority**: A slow loop is found from the records, not from a hunch (global default
"Timing history").

**Independent Test**: After two focused runs, each run directory under
`<git-common-dir>/ai-review-ci/test-focus/` holds the command, working directory, process bound,
exit status and elapsed seconds, and the JUnit report with per-test times.

**Acceptance Scenarios**:

1. **Given** any `just test-file` run, **When** it ends, **Then** its log and JUnit report are
   retained under `<git-common-dir>/ai-review-ci/test-focus/`.
2. **Given** a pre-commit or pre-push run of the central hooks, **When** it ends, **Then** one JSON
   line with the hook name, start time, duration in milliseconds, exit code and work tree is
   appended to `<git-common-dir>/ai-review-ci/timing/hooks.jsonl`.
3. **Given** a run, **When** its record is written, **Then** the record names the commit and
   whether the work tree was dirty. *Current state: not met.* The `ai-test-focus` log records
   the command, working directory, bound, exit and elapsed time, but not the revision.
4. **Given** a hydration, shard build, publication or evaluation step run by a recipe, **When** it
   ends, **Then** its duration is recorded with the source, revision and inputs.
   *Current state: not met* for every recipe except the search-quality runs, whose reports and
   `ledger.jsonl` entries are timestamped and tied to a corpus state by `evaluation/search/SCIENTIFIC_PROTOCOL.md`.

### User Story 3 - Triage a slow loop (Priority: P2)

A contributor whose focused run approaches the bound, or whose commit hook gets slow, measures
before changing anything.

**Independent Test**: The triage table described in FR-007 exists in the owning issue before any
optimization commit for a slow loop.

**Acceptance Scenarios**:

1. **Given** a slow hook, **When** the contributor investigates, **Then** `hooks.jsonl` and the
   per-step costs of `test-commit` (validators, the `evaluation/search` unittest suite, the server
   suite) are measured separately and the triage table is filled before a remedy is chosen.

### Edge Cases

- Tests under `server/tests/` need the `server/` `uv` environment; tests under
  `evaluation/search/` run with the interpreter that the repository's recipes call `python`.
  `ai-test-focus` uses `./.venv/bin/python` at the repository root unless `--python` or
  `AI_REVIEW_CI_TEST_PYTHON` names another interpreter, and the repository root defines no Python
  project to prepare that environment from.
- `just search-remote` queries the production API with a 60-second `curl` limit; it is a client of
  the hosted search, not a test.
- Recipes that hydrate sources, build shards or publish (`review-batch-hydrate`,
  `review-batch-index`, `source-refresh-index`, `index`, `publish`) are corpus operations, never
  part of a focused run.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The focused loop is `just test-file <file> [case]`, delegated to
  `ai-test-focus --runner pytest`. It accepts exactly one test file and an optional case name and
  installs or builds nothing.
- **FR-002**: The process bound of the focused loop is 60 seconds, the `ai-test-focus` default; a
  timeout kills the process group and exits with status 124.
- **FR-003**: The focused loop has a defined prepared interpreter for every test file it can
  select. *Current state: not met.* Only `server/` defines a Python project; the root has none,
  and the recipe does not pass `--python`, so `server/tests/` runs need
  `AI_REVIEW_CI_TEST_PYTHON=server/.venv/bin/python` and `evaluation/search/` runs need a root
  `.venv` that nothing defines.
- **FR-004**: Builds, installs, full suites and corpus scans stay out of the focused loop and out
  of the commit and push hooks (global default "Feedback cadence"). *Current state: not met.*
  `test-commit` runs the validators, the whole `evaluation/search` unittest suite
  (`python -m unittest discover -s evaluation/search -p 'test_*.py'`) and the whole server suite
  (`cd server && uv run --frozen pytest -q`); `test-push` runs `test-commit` again and then
  regenerates metrics and the site into a temporary copy.
- **FR-005**: Every focused run is recorded by `ai-test-focus` as described in User Story 2. The
  repository adds no second recorder for focused runs.
- **FR-006**: Records stay outside Git, under `<git-common-dir>/ai-review-ci/`. The global
  constitution default says timing records ship with the repository, and central QC keeps them
  out of Git. Until dzackgarza/ai#84 decides the rule, this repository follows central QC and
  commits no focused-run or hook timing records. Search-quality run records under
  `evaluation/search/runs/` and `ledger.jsonl` are committed as `evaluation/search/SCIENTIFIC_PROTOCOL.md` requires.
- **FR-007**: A slow loop is triaged with a table kept in the owning issue before any
  optimization: operation, cost per call, multiplicative factors, aggregate cost, priority,
  proposed remedy, remaining measured cost (global default "Timing triage").

### Key Entities

- **Focused run**: one `just test-file` invocation; one file, optionally one case.
- **Focused-run record**: the `ai-test-focus` log and JUnit report of one run.
- **Hook record**: one JSON line in `hooks.jsonl`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Every test file under `server/tests/` and `evaluation/search/` can be selected by
  `just test-file` without any other command. *Current state: not met* (FR-003).
- **SC-002**: Every focused run leaves one new record that names its elapsed time.
- **SC-003**: No number in this specification other than the 60-second bound of
  `ai-test-focus` and the 60-second request limit of `just search-remote`, each taken from the
  implementation.

## Assumptions

- `ai-test-focus` from the shared `ai-review-ci` checkout is on `PATH`, as the `test-file` recipe
  requires.

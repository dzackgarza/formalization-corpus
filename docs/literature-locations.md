# Formal declaration locations

A Literature Links endpoint for a prover without a built-in type uses `type: generic`, the repository as `uri`, and the pinned commit or release as `version`. The profile URI identifies the fields under `location`. These profiles are specific to this corpus.

| Profile fragment | `location.declaration` | Additional location fields |
| --- | --- | --- |
| `#rocq` | Fully qualified Gallina reference, including the library/module path | `path` for the tracked .v source |
| `#agda` | Qualified Agda name, including the top-level module | `path` for the tracked .agda or literate source |
| `#isabelle` | Theory-qualified fact or constant name | `path` for the tracked .thy file |

For each row the full profile URI is `https://github.com/dzackgarza/formalization-corpus/blob/main/docs/literature-locations.md` followed by the indicated fragment. The `uri`, `version` and `declaration` fields suffice for reverse lookup. Source paths and provider-specific evidence are returned in the original annotation. Matching one declaration does not split a joint assertion.

<a id="rocq"></a><a id="agda"></a><a id="isabelle"></a>

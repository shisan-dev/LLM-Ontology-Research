# Task 2 report: Coverage V2 contracts and bounded controller

Status: DONE_WITH_CONCERNS. Task-scoped software behavior is implemented and verified;
no live API/model requests, evaluation scores, or semantic accuracy claims.

## Scope

Worktree `/Users/a1/.codex/worktrees/ontology-coverage-v2/LLM-Ontology-Research`, branch
`codex/coverage-v2-full`. Read baseline `085b06f0`, Task1 report, Task2 brief, and approved
M1-M6 design. Root's subsequent research-document commits/working changes were preserved.

Owned artifacts:

- New `cq2linkml/cq2linkml/coverage_v2/{contracts,requirements,audit,candidates,patches,budget,controller}.py`,
  `__init__.py`, and `README.md`.
- Explicit opt-in wiring in `cq2linkml/cq2linkml/cli.py` and `pipeline.py`.
- `cq2linkml/tests/test_coverage_v2.py` (42 cases).
- This report.

Did not change legacy `coverage.py`, E10 artifacts, Task1 schema/merge/export files,
formal Studio appearance/API, credentials, raw research inputs, user environments,
or root planning/progress/protocol files. No subagents or live calls were used.

## Implementation

- Typed proposed requirements for concepts, object/data relations, ordered connecting
  paths, and explicit taxonomy; code-assigned IDs by CQ/kind/ordinal. Legacy concept
  tables load without invented relations. Local concept requirement IDs can act as
  relation roles. Original CQ evidence IDs and source-bound candidate quotes are checked.
- Deterministic five-status audit validates endpoint existence, property kind/range,
  direction, connected path (no continuation after terminal datatype), and explicit
  taxonomy. CQ provenance does not imply coverage. Model decisions cannot promote
  structurally missing requirements to covered. Alternatives/uncertainty remain
  proposals requiring independent review and never imply semantic equivalence.
- Missing/uncertain CQ-bound candidate reopening with reason/necessity/distinction,
  exact duplicate rejection, source quote checks, immutable adopted plan versions and
  stable existing IDs. No gold/reference inputs or spelling-based merging.
- Atomic typed class/property/subclass addition transaction, alternative/unresolved
  logs, destructive migration proposals only. Old fragments and existing merged
  metadata/property endpoints/export URIs are preserved; a same-local-name addition
  that changes an old export URI rejects the entire transaction. Taxonomy blocking
  findings reject a transaction; inherited-scope warnings remain explicit.
- At most two feedback rounds, ten successful stages, twelve total attempts. Every
  call/retry has UTF-8-byte input bound plus output reservation, actual usage charging
  where present, conservative full charging when unknown, and recorded overruns.
  Conditional calls stop on covered/no-op/repeated gaps/limits; no artificial calls.
- Every returned raw response is saved before validation, and every failed attempt
  retains validation and usage. Valid draft/snapshots remain available on failed repair
  or review. No initial valid draft => failed; failed follow-up => partial. Pipeline
  preserves V2 partial state and only delegates; it contains no transport implementation.
- Functional independent switches plus six prepared ablation configs (no runs).
  Taxonomy-off rejects both initial and patch axiom paths; targeted-repair-off applies
  no patch; default `per-cq` is unchanged.

## RED / GREEN evidence

Exact interpreter for every pytest command:
`/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python`

Focused command:
`/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python -m pytest cq2linkml/tests/test_coverage_v2.py -q`

1. Initial RED: **21 failed in 0.24 s**, successful collection and explicit assertion
   `coverage_v2 is not implemented` (not an import/collection error).
2. Initial package GREEN: **21 passed in 0.15 s**.
3. CLI, pipeline, empty-plan, generation-decision persistence, connected-path boundary
   RED: **7 failed, 26 passed**. An initial two-round test mistakenly asked the controller
   to continue the same unchanged gap; corrected its input to close a different gap in
   each round and added a separate explicit repeated-gap termination test.
4. Integration GREEN: **33 passed in 0.42 s**.
5. Boundary RED: **5 failed, 37 passed in 0.53 s**, exposing data/object kind mislabeling,
   final-call actual usage overrun, and a model alternative being lost on reopening.
6. Final focused GREEN: **42 passed in 0.46 s**.
7. Full package regression, run once after the final production changes:
   `/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python -m pytest cq2linkml/tests -q`
   Result: **207 passed, 1 warning in 1.04 s**. Existing warning:
   `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.`
8. `git diff --check`: exit 0, no whitespace errors.

No Node/UI files were changed; no fresh browser-service, real transport, live-model,
semantic evaluation, or quality-improvement validation is claimed by these tests.

## Public APIs for Task 3 harness

```python
from cq2linkml.coverage_v2 import (
    CoverageV2Config, CoverageV2Result, Requirement, RequirementPlan, AuditReport,
    run_coverage_v2, load_plan, audit_requirements, adopt_candidates,
    apply_patch, ablation_configs,
)

CoverageV2Config(
    relation_requirements=True, decision_audit=True, candidate_reopen=True,
    taxonomy=True, targeted_repair=True, repair_rounds=2, max_attempts=12,
    total_token_budget=140000, max_output_tokens=12288, stage_retries=1,
)
run_coverage_v2(client, cqs, source_text, out_dir, config=None) -> CoverageV2Result
load_plan(value, cqs, *, relation_requirements=True) -> RequirementPlan
audit_requirements(plan, fragments, *, taxonomy=True, decisions=None) -> AuditReport
adopt_candidates(plan, proposals, cqs, source_text, unmet_cq_ids,
                 *, relation_requirements=True) -> (RequirementPlan, dict)
apply_patch(fragments, patch, plan, *, taxonomy=True) -> (list[TBoxFragment], dict)
ablation_configs() -> dict[str, CoverageV2Config]
```

Public Pydantic contracts expose `model_json_schema()`. The package README documents
all response JSON shapes and defaults, plus all per-stage files and helper semantics.
`cqs` accepts `CQItem` or dict `cq_id/question/evidence_ids` (`id/value` supported).
`source_text` must contain only allowed input, not a reference ontology/evaluation data.
Use a **fresh out_dir**; a pre-existing `result.json` or `calls/` refuses reuse.

Client protocol:
`complete(prompt, max_tokens=12288, temperature=.1) -> (text, meta)`.
`meta.usage` supports `total_tokens`, `prompt_tokens/completion_tokens`, or
`input_tokens/output_tokens`; finish reason is optional. Keys/headers are not persisted.

Actual model response envelopes, in conditional stage order:

1. `STAGE: plan`: `{"requirements":[{"cq_id":"CQ-1","concepts":[...],"relations":[...],"paths":[...],"taxonomy":[...]}]}`
   or flat typed requirement rows. Exactly account for each CQ, even empty grouped rows.
2. `STAGE: draft`: `{"fragments":[TBoxFragment,...],"decisions":[...]}`. Decisions optional;
   they are persisted as generator proposals, never trusted as structural coverage.
3. `STAGE: audit`: `{"decisions":[{"requirement_id":"...","status":"...","reason":"...","actual_ids":[]}]}`.
4. `STAGE: reopen`: `{"candidates":[flat Requirement + necessity + distinct_from_existing]}`.
5. `STAGE: patch`: `{"operations":[{op,requirement_id,...}]}`. Exact typed operation
   fields are documented in README; destructive requests become migration logs.
6. `STAGE: review`: same response shape as audit, only if remaining ambiguity exists.

Empty decisions/candidates/operations lists are valid. Stages 3-6 are conditional;
never assume that every fake/live run must consume all six envelopes. Stage file names
are `plan`, `draft`, `round_N_audit`, `round_N_reopen`, `round_N_patch`, `round_N_review`;
prompts use the short `STAGE:` marker shown above. Every successful repair that fully
covers the requirements stops immediately without a forced review call.

Machine-readable final path is **`<out_dir>/result.json`**; pipeline passes
`<run>/stage_tbox` as out_dir. Result fields: `fragments`, `plan`, `state`, `stop_reason`,
`usage`, `audit`, `errors`. Also read `last_valid_fragments.json`, `usage.json`,
`requirement_mapping.json`, `conflicts.json`; call traces are under `calls/`.
Initial plan is `requirements_v1.json`; successive accepted candidate rounds produce
v2 then potentially v3. Originals are never overwritten. README lists every artifact.

## Fake-client sequence usable by the harness

For cqs `[CQItem(cq_id='CQ-1',question='Which actors?')]`, no source text is required:

```python
responses = [
  {"requirements":[{"cq_id":"CQ-1","concepts":[{"name":"Actor","definition":"Actor role",
    "representation":"class","support":"explicit","reason":"CQ subject"}]}]},
  {"fragments":[{"competency_question":"Which actors?","classes":[
    {"name":"Actor","description":"Actor role"}]}],"decisions":[]},
]
# Fake complete returns json.dumps(next_response),
# {"usage":{"prompt_tokens":20,"completion_tokens":30},"finish_reason":"stop"}
# Expect success/covered, exactly 2 attempts, no forced audit/reopen/patch/review.
```

One-round repair of a missing class uses the same plan, an initial draft containing
another valid class, then `{"decisions":[]}`, `{"candidates":[]}`, and
`{"operations":[{"op":"add_class","requirement_id":"CQ-1:concept:001",
"class_def":{"name":"Actor","description":"Actor role"}}]}`. Expect five total
calls and no unconditional review. The test file contains two-round immutable
candidate adoption and partial-review-failure sequences.

## Concerns / limits

1. Structural coverage and software success do not establish semantic necessity,
   ontology quality, or improved F1. Candidate admissibility uses original input/CQ
   scope, exact duplicate checks and recorded justification, not an external semantic
   oracle. Model alternative decisions remain proposals requiring independent review.
2. Exact spelling differences are deliberately not merged. Relations must refer to
   actual class names or an adopted local concept requirement ID. Identity mapping or
   different-but-equivalent paths are not inferred; ambiguous alternatives stay partial.
3. UTF-8 bytes are conservative, so long repeated prompts/unknown usage can exhaust
   budget before twelve attempts. Actual provider overrun is retained/stops the run;
   the harness must report cost and state, not force unused budget into more calls.
4. Existing `LLMClient` cache hits omit usage (charged conservatively), and it rejects
   non-stop transport responses before returning them. The controller can preserve only
   raw text returned by its client; an experiment adapter that needs failed transport
   raw bodies must itself preserve those at the transport boundary. No LLM transport
   changes were made in this task. Adapter should supply usage/finish_reason when known.
5. Inherited-scope taxonomy warnings are explicit but not reasoner validation. Task1's
   unsupported multiple-parent LinkML export remains unchanged; harness should preserve
   OWL/internal edges and report that separate export limitation.
6. **Cross-arm execution-status caveat:** V2 `state=success` additionally requires its own
   typed structural plan to be covered; it labels a valid but incompletely covered
   draft `partial`. Original A/E10 execution success usually means generation/export
   completed and does not apply that V2-specific coverage test. Therefore Task3 must
   retain `controller_state`, normalized generation/export execution status, and
   independent quality metrics separately. Strict-completion scoring across arms
   must use one shared, predeclared execution predicate; it must not give only V2
   an extra self-coverage acceptance gate. This task exposes the native controller
   state and does not choose or change the cross-arm failure/scoring policy.


## Fix round 1: P2 logical/physical budget contract

Status: DONE. Documentation-only correction following `task-2-review.md` P2; no runtime
behavior, transport, tests, root progress/protocol, or live requests changed.

The README now explicitly defines one `complete()` invocation as one **logical**
controller attempt. Controller-level retries share its caps, but an adapter's hidden
physical retries are not observable/countable through this protocol. The adapter must
make at most one physical request per invocation, or use an external authoritative
limiter covering every physical dispatch/internal retry and aggregate actual usage
(including failed attempts). Physical experiment totals/global budgets come from that
limiter. The unchanged CLI client has one network dispatch and no hidden network retry;
cache hits can dispatch none.

README result-file documentation now labels `usage.attempts` and `records[].attempt`
as logical-call counts and `tokens_charged`/`records[].charged` as returned-usage or
conservative-reservation charges. An exception with no returned usage remains an
unknown conservative charge and cannot establish physical-token totals. This clarification
supersedes any broader reading of the original report's “twelve total attempts” and
“every call/retry” wording; those refer to controller-level `complete()` attempts only.

Validation: checked the focused README/report diff and `git diff --check` (exit 0).
Existing focused tests exercise controller calls, retries and usage/reservations; they
never establish a physical-network guarantee. Prior evidence remains 42 focused passed,
207 full passed with one existing warning. This fix changes documentation only, so no
suite rerun or live/physical transport validation was required or claimed.

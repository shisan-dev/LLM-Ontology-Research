# Coverage V2 opt-in contracts

Software/controller implementation only; no live-model, semantic accuracy, or F1 claim.
The legacy `coverage.py`, default `per-cq`, and Studio appearance/API are unchanged.

```python
from cq2linkml.coverage_v2 import CoverageV2Config, run_coverage_v2

result = run_coverage_v2(client, cqs, source_text, out_dir, CoverageV2Config())
# cqs: list[CQItem], or dicts with cq_id/question/evidence_ids (id/value accepted)
# source_text: allowed original material only; no evaluation/gold input
# out_dir: fresh run directory (an existing result.json or calls/ is rejected)
# client.complete(prompt, max_tokens=12288, temperature=.1) -> (str, dict)
# meta: {"usage":{"prompt_tokens":int,"completion_tokens":int},"finish_reason":"stop"}
# total_tokens or input_tokens/output_tokens are also supported.
```

`CoverageV2Config` defaults: `relation_requirements=True`, `decision_audit=True`,
`candidate_reopen=True`, `taxonomy=True`, `targeted_repair=True`, `repair_rounds=2`
(0..2), `max_attempts=12` (1..12), `total_token_budget=140000`,
`max_output_tokens=12288` (1..12288), `stage_retries=1` (0..2).
The controller counts each `client.complete()` invocation as **one logical attempt**.
Its transport/schema retries invoke `complete()` again and share the controller's
attempt/token caps. The client must make at most one physical request per invocation
unless an external authoritative limiter separately caps every physical dispatch,
including hidden/internal retries, and the adapter returns aggregated actual usage
including those retries and failed requests. The current CLI `LLMClient.complete()`
has one network dispatch and no internal network retry; a cache hit may dispatch none.
Experiment physical-request totals and physical/global token budgets must come from
that external limiter, not the controller's logical-attempt counter.

Before each logical call, reserve UTF-8 input bytes (a conservative token upper bound)
plus maximum output; charge client-reported usage when available, otherwise charge
that entire reservation. Reported actual overruns are recorded and stop the run.
Unknown usage is reported, never treated as zero. An exception without returned usage
receives a conservative reservation charge; that is not authoritative accounting for
an adapter's hidden physical requests. No forced calls are made after covered/no-op inputs.

Public helpers:

```python
load_plan(value: dict, cqs, *, relation_requirements=True) -> RequirementPlan
audit_requirements(plan, fragments, *, taxonomy=True, decisions=None) -> AuditReport
adopt_candidates(plan, proposals, cqs, source_text, unmet_cq_ids,
                 *, relation_requirements=True) -> (RequirementPlan, dict)
apply_patch(fragments, patch: dict, plan, *, taxonomy=True) -> (list[TBoxFragment], dict)
ablation_configs() -> dict[str, CoverageV2Config]
```

`Requirement`, `RequirementPlan`, `AuditReport`, `CoverageV2Config`, and
`CoverageV2Result` are public Pydantic contracts: `model_json_schema()` exposes their
full input/output schema. `ablation_configs()` prepares `full` plus each of the five
`without_<flag>` settings; it performs no run. The following compact JSON contracts
are the actual model response protocol, in stage order. Unknown fields and duplicate
JSON keys are rejected (generation decisions are retained as proposals).

## 1. Plan (`STAGE: plan`)

Grouped response, exactly accounting for each original CQ (groups may be empty):

```json
{"requirements":[{"cq_id":"CQ-1","concepts":[{"name":"Actor","definition":"An actor role","representation":"class","support":"explicit","reason":"CQ subject distinction","evidence_ids":[],"evidence_quote":"","uncertainty":""}],"relations":[{"kind":"object_property","subject":"Actor","predicate":"uses","object":"Resource","direction":"forward","reason":"CQ connection"},{"kind":"data_property","subject":"Resource","predicate":"value","datatype":"integer","reason":"CQ value"}],"paths":[{"path":[{"subject":"Actor","predicate":"uses","object":"Resource","direction":"forward"},{"subject":"Resource","predicate":"value","datatype":"integer"}],"reason":"CQ required connection"}],"taxonomy":[{"child":"Actor","parent":"Agent","reason":"CQ general role distinction","uncertainty":"candidate"}]}]}
```

Examples here describe the software schema and are **not injected into prompts**.
Runtime prompts use angle-bracket field placeholders, with no domain examples.
Flat rows `{"requirements":[{"cq_id":"CQ-1","kind":"concept",...},...]}` are also
accepted. A legacy `requirements[{cq_id,concepts:[...]}]` table loads without invented
relations, paths, or taxonomy. Class representation is `class|literal_value|instance|uncertain`;
support is `explicit|implicit|derived|uncertain`. Data ranges must be supported primitives
from `cq2linkml.schema.PRIMITIVES`; object ranges must identify classes. A path uses
ordered `subject,predicate,object|datatype,direction` steps; datatype steps terminate it.

Code assigns `CQ-1:concept:001`, `CQ-1:object_property:001`, etc., ignoring supplied
model IDs. Relations/paths can reference a concept's stable requirement ID as a local
role instead of its class name. Each row retains reason, uncertainty and CQ evidence.
Evidence IDs must come from that CQ input. These are proposed requirements, not
independently established necessary conditions.

## 2. Initial generation (`STAGE: draft`)

```json
{"fragments":[{"competency_question":"Which actors use resources?","classes":[{"name":"Actor","description":"An actor role","attributes":[{"name":"uses","range":"Resource","description":"CQ connection","evidence_items":[{"source_cq_id":"CQ-1"}]}]},{"name":"Resource","description":"A resource role"}],"subclasses":[],"unresolved":[]}],"decisions":[{"requirement_id":"CQ-1:concept:001","status":"covered","reason":"Class Actor"}]}
```

Fragments follow `TBoxFragment.model_json_schema()` (unknown nested fields rejected).
`decisions` is optional for compatible clients and retained in
`generation_decisions.json`; code determines actual coverage independently. Subclasses
use `{child,parent,evidence_items,source_cq_ids}`. Taxonomy-off rejects initial edges
and permits a bounded corrected response; it never strips accepted edges silently.
Dangling ranges, structural merge conflicts, and taxonomy blocking findings reject the
draft. Raw failed attempts remain available. Nonblocking inherited-scope findings are
explicit review warnings, not equivalence or inconsistency proofs.

## 3. Ambiguous decision audit (`STAGE: audit`)

```json
{"decisions":[{"requirement_id":"CQ-1:concept:002","status":"alternative_representation","reason":"Potential scalar interpretation; requires independent review","actual_ids":[]}]}
```

Allowed statuses: `covered`, `missing`, `alternative_representation`, `unsupported`,
`uncertain`. Unknown/duplicate requirement references are rejected. Empty decisions is
valid. The model cannot change deterministic missing structure to covered. Only a
justified `alternative_representation` or `uncertain` proposal changes an unresolved
mapping; it remains `review_required=true`, `semantic_verified=false`. Alternatives
never count as covered or make the run successful. Exact endpoint/range, property
kind, direction, connected path, and explicit taxonomy checks are performed in code.
CQ provenance alone never establishes coverage. Literal-value requirements are
alternative representations requiring review; instance requirements are outside TBox.

## 4. Candidate reopening (`STAGE: reopen`)

```json
{"candidates":[{"cq_id":"CQ-1","kind":"concept","name":"Agent","definition":"A general role","representation":"class","reason":"Needed for CQ distinction","necessity":"The CQ distinguishes a general role","distinct_from_existing":"Separate role from the current subject","evidence_ids":[],"evidence_quote":"","uncertainty":""}]}
```

Each candidate is a flat `Requirement` plus nonempty `necessity` and
`distinct_from_existing`. Empty candidates is valid. Adoption requires an original
currently missing/uncertain CQ, reason, necessity, distinction, valid original evidence
IDs/quotes, and an exact nonduplicate structure. Quotes must be found in original text
or the candidate's CQ. Self-reported confidence is not used. This is an admissibility
gate, **not** semantic verification. No spelling or synonym-based merging occurs.
The original plan object/file is retained; adoption creates version+1 with
`parent_version`, preserves all old requirement IDs, and code assigns IDs to new rows.

## 5. Typed patch (`STAGE: patch`)

```json
{"operations":[{"op":"add_class","requirement_id":"CQ-1:concept:003","class_def":{"name":"Agent","description":"A general role"}},{"op":"add_property","requirement_id":"CQ-1:data_property:001","domain":"Resource","property":{"name":"value","range":"integer","description":"CQ value","evidence_items":[{"source_cq_id":"CQ-1"}]}},{"op":"add_subclass","requirement_id":"CQ-1:subclass:001","subclass":{"child":"Actor","parent":"Agent","source_cq_ids":["CQ-1"]}},{"op":"record_alternative","requirement_id":"CQ-1:concept:002","reason":"Independent review needed"},{"op":"mark_unresolved","requirement_id":"CQ-1:path:001","reason":"Needs a migration"}]}
```

Empty operations is valid. New classes match adopted class requirements and cannot hide
attributes/constraints/inverses. Properties match exact adopted relation/path roles,
kind/range/direction, and matching CQ evidence. Subclasses match adopted requirements.
Existing IDs, metadata, property endpoints, and exported property IDs are preserved.
The entire transaction is rejected on any unsafe addition (including URI migration or
blocking taxonomy), retaining every original fragment. Old class provenance can gain
the addition fragment's CQ association; old fragment records and existing property
metadata are preserved. Same-name new-domain property additions are rejected if they
would qualify/change an existing export URI. Taxonomy-off forbids every subclass
addition; targeted-repair-off never invokes/applies a patch.

Destructive operations beginning with `remove`, `delete`, `rewrite`, `replace`, `rename`,
`merge`, `redirect`, `set_`, or `change` are logged as `migration_proposals` and never
executed. Logs do not constitute a repair. Nonblocking inherited-scope warnings remain
in the patch and mapping reports.

## 6. Conditional recheck (`STAGE: review`)

Same response contract as ambiguous audit. This call is made only when the accepted
patch leaves missing/uncertain requirements and `decision_audit=True`. Deterministic
post-patch validation always runs. At most one audit/reopen/patch/review occurs per
round, at most two rounds, at most ten successful stages and twelve controller-level
`complete()` attempts. This does not independently cap an adapter's hidden requests.

## Returned result and persisted files

`result` is `CoverageV2Result` with `fragments`, `plan`, `audit`, `state`, `stop_reason`,
`usage`, and `errors`. `state=success` means all typed requirements were deterministically
covered and no stage failed; it is **not** semantic accuracy. Empty requirement plans
stop without generation. No initial valid draft gives `failed`; incomplete coverage,
alternatives, or failed follow-up with a valid draft gives `partial`. The harness must
report state/coverage and independent evaluation separately.

Stop reasons: `covered`, `no_requirements`, `no_actionable_gaps`, `repair_disabled`,
`no_op`, `repeated_gaps`, `round_limit`, `attempt_budget`, `token_budget`,
`patch_rejected`, `stage_failed`. Gap repetition compares exact unresolved requirement
IDs/status/issues before another round; it does not force another call.

Under the supplied `out_dir` (pipeline uses `<run>/stage_tbox/`):

- `config.json`, `allowed_input.json`, `requirements_v1.json`, adopted `requirements_v2.json`
  (or v3 after two adoptions; versions are never overwritten).
- `calls/NN_<stage>.prompt.txt`, `.raw.txt`, `.validation.json`, `.meta.json`; raw responses
  are saved before validation; transport errors have validation/usage records but no
  fabricated raw response. Metadata is restricted to usage/finish_reason.
- `draft.json`, `generation_decisions.json`, `last_valid_fragments.json`, per-round
  `round_N_snapshot.json`, final `coverage_fragments.json` whenever a valid draft exists.
- `requirement_mapping_initial.json`, `round_N_mapping.json` when reached, final
  `requirement_mapping.json`, `conflicts.json` (noncovered rows and taxonomy warnings).
- `round_N_decision_proposals.json`, `round_N_candidate_proposals.json`,
  `round_N_candidate_admission.json`, `round_N_patch.json`, `round_N_patch_audit.json`,
  `round_N_migration_proposals.json`, `round_N_review_proposals.json` when reached.
- `result.json` is the machine-readable final run result; its `usage` and `usage.json`
  expose controller accounting. `attempts` counts `complete()` invocations, including
  controller-level retries; `records[].attempt` uses that same logical index.
  `tokens_charged` and `records[].charged` use the client-returned usage or conservative
  reservation, with `unknown_usage_attempts`, reservations and `over_budget` recorded.
  These fields do not independently measure physical requests or tokens hidden inside
  an adapter. Use the external limiter's ledger for authoritative experiment physical
  totals. Never infer success from the existence of a draft alone. Rejected/failed
  patches do not overwrite the last valid draft.

CLI: `--tbox-strategy coverage-v2-full`; independent opt-outs are
`--coverage-v2-no-relation-requirements`, `--coverage-v2-no-decision-audit`,
`--coverage-v2-no-candidate-reopen`, `--coverage-v2-no-taxonomy`,
`--coverage-v2-no-targeted-repair`. Budgets are `--coverage-v2-repair-rounds`,
`--coverage-v2-max-attempts`, `--coverage-v2-token-budget`. Legacy `--retries` continues to
control the other pipeline stages; V2 has its own bounded stage retries.

## Minimal offline fake-client sequence for a harness

A two-call satisfied sequence (replace each dict with `json.dumps(dict)` in the client):

```python
responses = [
    {"requirements": [{"cq_id": "CQ-1", "concepts": [{"name": "Actor", "definition": "An actor role",
        "representation": "class", "support": "explicit", "reason": "CQ subject"}]}]},
    {"fragments": [{"competency_question": "Which actors?", "classes": [
        {"name": "Actor", "description": "An actor role"}]}], "decisions": []},
]
```

For a missing concept repaired in one round: plan includes that concept, draft omits it;
then responses are `{"decisions":[]}`, `{"candidates":[]}`, and
`{"operations":[{"op":"add_class","requirement_id":"CQ-1:concept:001",
"class_def":{"name":"Actor","description":"An actor role"}}]}`.
A now-covered patch stops immediately, so **do not queue an unconditional review**.
The focused tests include two-round adoption, every switch, no-op/repeated gaps,
unknown usage, request and token exhaustion, atomic identity/taxonomy rollback,
raw failed output, initial failure, and preservation of valid partially repaired drafts.

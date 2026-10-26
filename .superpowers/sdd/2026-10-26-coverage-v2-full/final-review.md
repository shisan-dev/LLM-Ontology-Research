# Coverage V2 whole-branch final review

Reviewed range: `3d02bc3e..023bd484`. Review target: the approved integrated design, implementation plan, three explicit policy rulings, and readiness for an independent research archive. This is not approval to merge the default branch or claim semantic accuracy.

Source was frozen and formal generation was in progress during review. No implementation/configuration, Git state, paid request, test suite, or live transport was changed. The only reviewer write is this requested report.

## Strengths

- The opt-in boundary is intact. The CLI defaults to `per-cq`, the pipeline delegates the new controller, and the reviewed changes do not replace the formal Studio interface. A/E10/ordinary execute through the frozen legacy child; V2 imports are checked against the current checkout (`cli.py`, `pipeline.py`, research `child.py:12`, `child.py:91`).
- The controller separates code-checked structure from proposed semantic decisions. Exact domains/ranges/directions, connected paths, explicit subclass edges, candidate-plan versions, rejected operations, and last-valid snapshots are represented separately. Audit/review suggestions cannot turn missing exact structure into `covered`. The typed patch transaction checks old property export identities and old merged metadata before adoption (`coverage_v2/audit.py`, `patches.py`, `controller.py`).
- Taxonomy has explicit structural checks and bounded support: all valid parents survive OWL export, a single parent maps to LinkML `is_a`, and multiple parents produce an explicit unsupported report. Cycle policy and inherited-declaration review are not presented as a reasoner result (`taxonomy.py`, `merge.py`, `export.py`).
- The physical transport ledger counts reservations before dispatch, including pending/unknown usage, and restores terminal anomalies. Unknown generation outcomes block later physical dispatch for that state. Embedding recovery validates saved batch identity before reconstructing cache entries, rather than repeating paid requests. Credentials are function arguments, and exact credential echoes are redacted before persistence (`transport.mjs`).
- Evaluation remains outside generation. The inspected author scorer uses the declared five matchers, top-three aggregation and fixed thresholds; cached genuine embeddings replace network embedding calls without changing the matching methods. Raw and identifier-only views preserve non-label graph structure. Reference-name recovery and direct named taxonomy edges are separate from semantic truth (`evaluate.py`, `harness.py`, frozen `evaluate_study.py`, `semantic_scores.py`).
- The three protocol rulings are technically coherent and recorded before formal evaluation: common execution completion is distinct from native V2 coverage; valid partial graphs are scored alongside a strict execution table; ordinary review receives the same maximum entitlement but retains the legacy schema. These remain whole-method comparisons, not isolated-module ablations or equal-realized-compute experiments.

## Issues

### Critical

None identified. No finding requires stopping the current physical dispatch, changing the frozen source, or repeating model calls.

### Important

1. **[P2] Synthetic fragment identifiers are mixed into real subclass CQ provenance.**

   **Location:** `cq2linkml/cq2linkml/merge.py:54-58`; propagated by `cq2linkml/cq2linkml/export.py:217`. The assertion at `cq2linkml/tests/test_taxonomy.py:40` currently requires the same behavior.

   `fragments_to_intermediate()` constructs `CQ-001`, `CQ-002`, etc. from fragment positions and unconditionally unions them into each edge's `source_cq_ids`. In a global draft or repair fragment, that position is not the input CQ identity. The frozen wine/awo inputs use IDs such as `CQ1`, `CQ2`, `CQ14`, and `CQnew1`. Consequently an edge with explicit, correct CQ provenance gains an additional nonexistent CQ, and an edge without explicit provenance appears to have CQ support that was never supplied. The prior taxonomy-only review acknowledged fragment-index provenance, but the whole-pipeline use exposes the ambiguity: a single draft spans several original CQs and later fragments are repair transactions.

   **Observed in this batch:** `outputs/formal-v1/cells/deepseek-r1-awo-coverage_v2_full/attempt-01/stage_tbox/coverage_fragments.json` records `Carnivore -> Animal` with `source_cq_ids: ["CQ14"]`; the corresponding `intermediate.json` records `["CQ-001", "CQ14"]`. In `qwen-r1-wine-coverage_v2_full`, both `RedWine -> WineColor` and `WhiteWine -> WineColor` gain `CQ-002` from the repair fragment even though their actual source is `CQ2`. The same contamination was visible in the other completed awo V2 outputs inspected.

   **Impact:** The merged evidence field and schema mapping are not reliable as a pure list of actual CQ IDs. This affects provenance claims and any future consumer that counts or resolves these IDs. It does **not** alter the class/property IDs, RDF edges, current author term scores, or independent taxonomy metrics: those evaluation paths do not consume `source_cq_ids`. Original fragment/requirement/patch artifacts preserve the true source information, so the current batch can be archived with this limitation and without a paid rerun.

   **Remediation:** In a subsequent source revision, keep actual explicit CQ IDs in `source_cq_ids` and put fragment position/provenance in a separate typed field or log. Do not invent CQ evidence when the fragment has none. Add a focused regression using non-positional input IDs and a multi-CQ global draft plus a repair fragment. Preserve the present frozen results; any provenance-only derived correction must be separately identified and must not overwrite raw evidence or be described as a newly tested generation version.

### Minor

1. **[P3] `network_retries` is frozen as a control but does not control execution.**

   **Location:** `本体构建/CoverageV2完整对照实验/protocol-draft.json:50`; `client.py:18-53`; `child.py:101-105`.

   The protocol declares `network_retries: 1`, but neither queue transport nor queue client consumes it. V2's `stage_retries` comes from `format_retries` and also catches client exceptions; frozen A/E10/ordinary propagate a transport error from their legacy call path. Thus the JSON field is not evidence of a shared one-network-retry behavior. Physical caps and unknown-outcome blocking still apply. At the review's final read-only ledger snapshot, all 111 observed receipts were settled, with zero error receipts and zero unknown outcomes, so this discrepancy had not affected the observed batch. In the archive explain actual retry behavior; in a future protocol revision remove the inert field or make the intended, safe known-failure retry policy explicit. Do not add retries to the current frozen run.

## Verification and archival recommendations

- Complete the original frozen 32-state run and preserve its native state, common state, stop reasons, unsupported-format reports, and all failed attempts. Keep raw and identifier views, strict execution scores, properties, taxonomy, costs, and per-domain/repeat rows visible in the final interpretation. These are completion requirements, not reasons to change generation now.
- `verify.py:27-63` validates fixed-denominator budget totals against ledger `charged` values; it does not independently reconstruct every physical request/response/provider/receipt relationship as the stronger smoke gate in `run.py` does. This is a scope limit of `verification.passed`, not evidence of corrupt current results. Before asserting that formal physical receipts were independently audited, root should perform the already-planned read-only reconciliation of receipt identity, model, provider usage, request reservation, response content, and aggregate arithmetic. No new runtime mutation or model call is needed.
- Treat the provenance issue above as a disclosed defect in this frozen version. Manual semantic examples should cite original CQ/requirement/fragment/patch evidence, not interpret the synthetic merged CQ entries as support. Record any later fix against its own source commit and checks.
- The generated report is a starting artifact. The planned final interpretation still needs visible raw/strict results, limited manual cases, exact completed-run counts and archive delivery evidence. Do not infer completed formal evaluation or a successful remote archive from this code review.

## Review scope and evidence boundary

- Read the source changes in bounded passes: taxonomy/schema/merge/export and opt-in integration; all new Coverage V2 modules; isolated child/queue/run/freeze code; physical transport and embedding recovery; evaluation/verification/report code; protocol and representative freeze manifests. Read the approved design/plan, progress rulings, relevant prior review dispositions, taxonomy assertions and the test inventories/targeted contracts.
- Inspected the actual frozen legacy `external.py` and `experiment.py` interfaces for original A, E10 reuse, ordinary continuation and retry behavior. Inspected the actual frozen `evaluate_study.py` and `semantic_scores.py` for matcher thresholds, embedding substitution and reference alignment direction.
- Used a read-only JSON inspection of existing formal intermediate/fragment artifacts to establish the provenance finding and its batch applicability. No program under review was executed, and no tests or model calls were repeated. Reported 207 application tests, the latest harness/Node checks and the real smoke verification remain supplied execution evidence, not tests independently rerun by this reviewer.
- No new gold leak, endpoint rewriting, rollback failure, current score-computation defect, or demonstrated physical-budget bypass was identified in the reviewed scope. This is not a claim that all possible failures are excluded.

## Assessment

**Independent research archive: ready with an explicit provenance limitation, after the already-planned full formal verification/reporting is complete.** The current batch does not need to be stopped or rerun for the identified finding.

**Code quality: one Important provenance fix remains before treating the new merged subclass metadata as authoritative CQ evidence.** Preserve source/data version separation when fixing it. No default-branch merge or production-default change is approved by this review.

The core isolation, bounded execution, additive identity protections and independent evaluation boundaries are sound in the reviewed paths. The discovered defect is real and visible in current artifacts, but its impact is confined to merged provenance metadata rather than the graph-based scores or physical request accounting.

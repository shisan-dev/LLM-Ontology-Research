# Coverage generator implementation and preservation checks

Date: 2026-10-25. Scope: Task 1 of `docs/superpowers/plans/2026-10-25-ontology-coverage-v2.md`.
Checkout: `/Users/a1/.codex/worktrees/ontology-global-plan/LLM-Ontology-Research`.
Branch: `codex/ontology-coverage-v2`.

## Implemented behavior

- New `cq2linkml/cq2linkml/coverage.py` exposes the six public interfaces in the plan and `parse_patch(raw) -> tuple[TBoxFragment | None, list[str]]`.
- Requirement inputs accept `{id, value}` or `{cq_id, question}` dictionaries with nonempty unique string IDs. The parser requires exactly one requirement record per supplied CQ and validates the documented concept representation/support enums. Duplicate JSON keys and unknown fields are rejected.
- Whole-ontology generation uses the existing `TBoxFragment` schema, explicit primitive ranges, English IDs, independent concept decisions and unresolved entries for unsupported hierarchy/union axioms. No class hierarchy fields were added.
- Targeted and generic patch prompts receive the same CQ list, independent requirements, draft fragments, source and safety rules; only their initial review policy differs.
- `parse_patch` uses a private subclass allowing `classes: []`; the base `TBoxFragment` still requires at least one class. A valid empty delta completes without a model retry and does not claim verified coverage.
- `apply_additions` deep-copies original fragments and appends at most one filtered fragment. It preserves raw original class/property metadata, evidence, multiplicity, constraints, inverse declarations and unresolved records. Existing-class stubs lose patch-supplied metadata. Existing properties are never resubmitted or overwritten.
- Newly added classes need an exact class candidate in the independent plan. Newly added properties need a nonempty description proposing CQ relevance and an `evidence_items.source_cq_id` from that plan. Unknown nonempty CQ references are rejected. This checks the existence of a relevance proposal, not its truth.
- Ambiguous duplicate candidates, conflicting ranges, dangling endpoints, unproposed classes, constraint/inverse edits, export-ID migration and changes to existing assembled semantics are quarantined with their original candidate payloads. Property identities are domain-scoped. Assembly before/after checks also detect a new reverse property invalidating an existing inverse pairing.
- CLI adds `--tbox-strategy per-cq|coverage|coverage-no-repair`; default remains `per-cq`. Pipeline uses `getattr` for older argument objects, persists the selected strategy in the manifest, and retains existing stage-failure handling. Studio HTTP/UI files and contracts are untouched.

## Public output contract

`apply_additions` returns `(fragments, audit)`. Audit fields:

```json
{
  "accepted": [{"kind": "class|property", "element": "ClassName.propertyName"}],
  "rejected": [{"element": "...", "reason": "machine_readable_reason", "candidate": {}}],
  "unresolved": [],
  "no_op": true,
  "semantic_verified": false,
  "note": "Requirement support and CQ relevance are proposals, not semantic evidence."
}
```

`no_op` means no accepted ontology additions. Unresolved suggestions remain in the audit even for a no-op. Accepted class elements contain only the class ID. Original fragments always precede the optional filtered patch.

The generator reuses `_call_with_retries`, including per-attempt prompt/response artifacts, `*_ok.json` files and the existing `GenerationFailed` exception. Success artifacts are `requirements_ok.json`, `coverage_tbox_ok.json`, optional `coverage_patch_ok.json`, `coverage_history.json`, optional `patch_audit.json`, and `coverage_fragments.json`. Failed attempts retain prompt/response files; there is no silent fallback to the baseline.

## Verification evidence

Interpreter: `/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python` (existing environment; no installs or new dependencies). The proposed root `.venv/bin/python` does not exist.

1. Initial RED, before implementation:

   ```sh
   PYTHONPATH=cq2linkml /Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python -m pytest cq2linkml/tests/test_coverage.py -q
   ```

   Result: **27 failed**. Failures identified the absent coverage module/behavior and unrecognized CLI option/default.

2. First GREEN: the same command returned **27 passed**. Existing package run then returned **139 passed** (112 existing + 27 new).

3. Self-review regression RED: added duplicate-JSON-key and mixed invalid-CQ-reference cases, plus three full-pipeline acceptance/failure checks. The focused run returned **3 failed, 30 passed**. Duplicate keys were silently last-value-wins, and a valid CQ reference could mask an invented one. Added strict JSON loading and full nonempty-reference validation. An intermediate run exposed the precedence of missing-versus-invalid relevance audit reasons; preserving the established missing-relevance reason resolved that regression.

4. Final package command:

   ```sh
   PYTHONPATH=cq2linkml /Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python -m pytest cq2linkml/tests -q
   ```

   Result: **145 passed, 1 warning in 0.88s** (112 existing + 33 new). Warning is the existing Starlette/httpx deprecation, not a test failure. Coverage and coverage-no-repair replay tests produced real Turtle exports; invalid requirements produced `stage_tbox=failed` without ontology export or a baseline call. Existing pipeline tests cover argument objects without `tbox_strategy`.

5. `git diff --check`: exit 0. No model API calls, credential lookup, schema/export/merge/UI edits, new dependencies, or legacy assertion changes were performed by this worker.

## Self-review and limitations

- The requirement plan and CQ references are model proposals; passing these gates does not establish entailment, CQ answerability, semantic precision/recall/F1 or live-provider acceptance. Those measurements belong to the controller's separate experiment.
- Repair is intentionally conservative. It cannot rename, delete, repair existing property ranges, modify inverse declarations/constraints, or encode hierarchy/union axioms. It may reject a semantically sensible new same-name property because the current exporter would migrate an existing URI.
- Raw originals and rejected candidates remain available. No normalization or class-ID synonym guessing occurs. Source/evidence lineage on a newly appended class stub may be extended by the existing assembler; original fragments and existing class labels/definitions are preserved.
- Preservation checks reassemble candidate fragments locally; runtime grows with proposed properties and ontology size. This is acceptable for bounded experimental drafts and does not add provider calls.
- The existing global-fragment merge assigns provenance IDs by fragment index. This worker does not claim that a global fragment's generated CQ IDs establish per-CQ answerability; explicit proposed references remain in raw property evidence and audit artifacts.
- No production default change is justified by software tests alone. The controller still owns independent review, fresh paired model requests, evaluation, research archival and the integration decision.

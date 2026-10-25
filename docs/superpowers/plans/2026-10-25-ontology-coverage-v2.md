# 本体生成覆盖优化 Implementation Plan

> For agentic workers: Use superpowers:subagent-driven-development for the bounded generation module and review. The controller owns experimental orchestration and independent verification.

**Goal:** Improve ontology generation quality by separately identifying required concepts and applying verifiable additive repairs; measure precision, recall and F1 without changing the scorer.

**Architecture:** Add an opt-in `coverage` TBox generation strategy in the isolated checkout. It extracts CQ requirements independently of the draft, generates a complete candidate ontology, then requests an additions-only patch. Keep the default per-CQ strategy and Studio API unchanged. Compare baseline, requirements generation, requirements plus repair, and matched general review on pinned CQ4OE inputs.

**Tech Stack:** Python, existing Pydantic/LinkML/RDFLib, current provider client, frozen author scoring, Node in-memory credential transport.

**Spec:** User-approved conversation on 2026-10-25: improve practical ontology accuracy, autonomous implementation, preserve existing branch, record every experiment including negative results in README.

## Global Constraints

- Worktree `/Users/a1/.codex/worktrees/ontology-global-plan/LLM-Ontology-Research`, branch `codex/ontology-coverage-v2`, base `a1c089790340783f9cf1ec8e833d11e73200e480`.
- No main edits beyond additive research links/index. Preserve prior dirty user edits and all raw outputs. No production default switch without fresh measured evidence.
- No credentials in source, argv, files, reports, Git or browser persistent storage. Generator never reads gold; scorer and forensic analysis may.
- Preserve entire original fragments and their metadata; no class-ID synonym guesses, property identities include domain. Reject ambiguous patch operations and retain them in the audit.
- No silent empty success, fabricated evidence, fake provider scores, scorer changes, or score-based resampling.
- Same CQ files, models, request limits, scorer and failure policy within paired runs. Canonical labels are a separate diagnostic. Current six domains are development data, not blind validation.

## Task 1: Opt-in requirement-driven generator and safe patching

Owner: worker. Files: `cq2linkml/cq2linkml/coverage.py`, `pipeline.py`, `cli.py`, `cq2linkml/tests/test_coverage.py` only. Do not modify prompts/schema/export/merge/UI or user main checkout.

Public interfaces:

```python
build_requirements_prompt(cqs: list[dict], source_text: str = '') -> str
parse_requirements(raw: str, cqs: list[dict]) -> tuple[dict | None, list[str]]
build_generation_prompt(cqs: list[dict], requirements: dict, source_text: str = '') -> str
build_patch_prompt(cqs: list[dict], requirements: dict, fragments: list[TBoxFragment], source_text: str = '', policy: str = 'targeted') -> str
apply_additions(fragments: list[TBoxFragment], patch: TBoxFragment, requirements: dict) -> tuple[list[TBoxFragment], dict]
generate_coverage_fragments(client, cqs: list[CQItem], source_doc, out_dir: Path, retries: int = 1, repair: bool = True) -> list[TBoxFragment]
```

Requirements JSON: `{"requirements":[{"cq_id":"...","concepts":[{"name":"EnglishPascalCase","definition":"...","representation":"class|literal_value|instance|uncertain","support":"explicit|implicit|derived","reason":"..."}]}]}`. Exactly one requirement record per supplied CQ, identifiers validated; independent of draft. Only class candidates can authorize newly patched classes; source support is a proposal, not semantic truth.

- [ ] Write failing tests: corrupt requirement CQ IDs rejected; caller-provided fragments not mutated; original labels, evidence, constraints, multiplicity and inverse declarations preserved; conflicting property ranges quarantined; dangling range rejected; unproposed new classes quarantined; cross-domain same-name property additions cannot migrate an existing export URI; empty repair is a valid no-op, not a false coverage claim.
- [ ] Implement English-ID prompts with class/value modeling decisions. Do not force all nouns/literal values into classes. No automatic class hierarchy inferred from names; unexpressible hierarchy/union goes to unresolved. Current schema remains unchanged.
- [ ] Safe additions append a filtered fragment; existing class stubs stripped of labels/definitions/constraints/inverses; existing properties never overwritten or re-labelled. Detect export ID migration against assembled before/after; quarantine the responsible candidate or return unchanged with explicit audit.
- [ ] Integrate `--tbox-strategy {per-cq,coverage,coverage-no-repair}` default `per-cq`. Pipeline uses `getattr(args,'tbox_strategy','per-cq')`, no HTTP/UI changes. Errors fall through existing stage failure mechanism, never silently substitute a successful baseline.
- [ ] Run focused tests then existing package tests; commit owned files. Record red/green evidence in `docs/research/2026-10-25-coverage-worker-report.md`.

## Task 2: Fresh paired experiment and unchanged evaluation

Owner: controller. Files: new `本体构建/覆盖优化实验/` runner/protocol/evaluation/tests/README and result archive.

- [ ] Freeze protocol, input hashes and protected main-source hashes before requests. Reuse pinned CQ4OE commit and fixed semantic embedding model.
- [ ] Fresh baseline `all_direct`; new requirements + generation `requirements`; same draft with `targeted` additive patch; same draft with `generic` additive patch. General review gets identical draft and candidate list, same call/output caps, distinct instruction. Include original A separate overall reference if credential/budget available.
- [ ] Pilot wine and awo with both Flash models one repeat; then full six domains and three repeats if viable under bounded cap. Pilot reused as development samples, not independent evidence. Preserve every failure.
- [ ] Score original and canonical views with existing author functions and real cached/new embeddings. Save raw requests, token counts, patch accept/reject audit and base preservation checks. Report per-domain paired results; do not cherry-pick a best score per domain.
- [ ] Compare against old scores only as historical context. Positive pilot does not establish broad superiority. If credentials unavailable, finish independent code/replay checks and explicitly mark first unverified live stage; do not claim uplift.

## Task 3: Independent review, archival and integration decision

- [ ] Read-only reviewer checks Task 1 and runner for preservation, leakage, failure and metric correctness. Address material findings and rerun affected checks.
- [ ] Recompute aggregate scores from persisted rows; verify main source hashes unchanged, no credential in tracked diff, `git diff --check`, clean task-owned staging.
- [ ] Add README node E08 with method, scope, outcomes, negative results, costs and limits. Save concise result report; do not rewrite old PPT/Word during this iteration.
- [ ] Commit and push feature branch (user already authorized GitHub checkpoints). Keep original defaults until comparison supports promotion; disclose any experimental-only boundary.

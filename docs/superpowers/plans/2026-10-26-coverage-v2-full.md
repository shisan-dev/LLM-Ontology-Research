# Coverage V2 full implementation and E11 comparison

**Approved specification:** docs/research/2026-10-26-coverage-v2-integrated-design.md and user's seven-part execution instruction. Execute without routine permission questions.

**Base:** 3d02bc3eb6b31c2d049ef2a58d03e2ef0f6f37d7, separate managed worktree, branch codex/coverage-v2-full. E10 source directory and main dirty checkout remain untouched.

## Global constraints

- Never change default per-cq or Studio appearance/API; no gold in generation; preserve original histories and E10 coverage.py.
- All credentials remain memory-only; every model request/retry is budgeted; no silently changed model IDs or scoring thresholds.
- Add class/property/subclass operations transactionally; no identity/endpoint/metadata rewriting. Destructive semantic changes become migration_proposal.
- Frozen development dataset commit ded082853bf4e8d0a84070063c67c9f156654594; wine/awo=12 CQs. Two confirmed Flash IDs only, two repeats, four arms=32 states; smoke separate. No automatic six-domain expansion.
- Version all plans/snapshots/acceptance/rejections/stop reasons. Partial repair failure retains last valid draft and explicit partial status. No software or self-check success described as semantic truth.

## Task 1: Optional taxonomy across existing representations

Ownership schema.py, new taxonomy.py, merge.py, export.py, validate.py if required, focused taxonomy tests.

1. Write failing tests: old TBoxFragment/IntermediateModel defaults; child->parent merges; Turtle/XML isomorphic subClassOf; LinkML single is_a; multi-parent explicit loss report; dangling endpoints, self/cycles, inherited property range conflicts rejected/reported; distinct IDs unchanged.
2. Add SubclassDef(child,parent,evidence_items,source_cq_ids) and default-empty subclasses fields to fragment/IM. Build deterministic validate_taxonomy() supporting structural issues and inherited property conflicts; never label OWL cycle logically inconsistent.
3. Merge explicit edges with provenance. RDF emits valid edges. LinkML uses single domain parent is_a; multiple parents must raise/emit explicit unsupported result rather than choose one. Preserve ontology all edges; exporter report is separately saved. Existing extraction is not altered.
4. Run focused tests then all cq2linkml/tests once; commit only owned files. Report task-1-report.md with exact commands/results and concerns.

## Task 2: Coverage V2 contracts and bounded controller

Ownership new cq2linkml/coverage_v2/{contracts,requirements,audit,candidates,patches,budget,controller}.py, package API, cli.py and pipeline.py opt-in wiring, tests.

Public API: CoverageV2Config(relation_requirements=True,decision_audit=True,candidate_reopen=True,taxonomy=True,targeted_repair=True,repair_rounds=2,max_attempts=12,total_token_budget=140000), run_coverage_v2(client,cqs,source_text,out_dir,config)->result with fragments,state,stop_reason,usage. Client.complete(prompt,max_tokens=...,temperature=.1)->(text,meta), meta contains usage and finish reason when available. Return enough data for experiment harness. Stable requirement IDs are controller-assigned from CQ ID/type/ordinal, not unconstrained LLM names.

1. RED tests cover legacy concept-plan conversion without invented relations; typed relation/path/subclass requirements; deterministic audit five statuses; candidate admissibility and versioning; all switches affect behavior; atomic patch rejects endpoint edits/URI migrations/invalid hierarchies; no-op/repeated-gap/budget stop; raw/persisted partial and failed drafts.
2. Structured planning records concepts, object/data relations, direction/range, paths and taxonomy candidates. Generation decides coverage but is not its own oracle. Exact structural coverage validated by code, ambiguous alternatives get bounded model audit and remain alternative/uncertain unless reviewed.
3. Reopen only unmet CQ input requirements, admit new justified nonduplicate candidates, retain original plan and decision log. Typed operations add_class/add_property/add_subclass/record_alternative/mark_unresolved; rewrite/remove operations recorded as migration proposals, never applied. Patch transaction preserves old model graph identities and metadata.
4. Controller max two rounds, one audit/reopen/patch/review each round, at most ten successful stages plus bounded retries within twelve attempts. Input/output budget guards every call (UTF8 input byte upper bound plus output reservation; actual usage charged when present, conservative reservation when unknown). No forced calls for satisfied/no-op inputs. Persist every prompt/raw/validation/plan and snapshots.
5. CLI adds coverage-v2-full and explicit opt-out flags plus budgets. Pipeline only delegates; do not implement HTTP in it, do not silently change default. Full software tests once; commit and report task-2-report.md.

## Task 3: Isolated E11 harness, evaluation and archival

Ownership 本体构建/CoverageV2完整对照实验/{protocol,run,client,evaluate,verify,transport,tests,...}. Old E08/E09/E10 files unchanged.

1. RED checks fixed 32 denominator, no duplicate cells, failed/partial policy, genuine module controls, per-arm token/request limits and concurrent hard dispatch accounting. Baseline A/E10 run in separate legacy child process from original frozen E10 research directory to avoid changed schema/import side effects. New V2 uses current checkout. Ordinary-review reuses the frozen E10 chain and generic patch schema in its own legacy child, avoiding import/schema contamination; it does not inherit V2 taxonomy capability.
2. First protocol draft uses per-state caps: A 4 attempts/50000 tokens; E10 12/90000; V2 and ordinary 12/140000 each. These are explicit request/total-token caps, not predicted actual use. Max output12288 for general stages; only author A's concept planning uses4096 (matches actual E10, whose requirements planning used12288), t=.1. Global planned budget is sum of fixed arm caps; all retries count, unknown usage conservatively charged. Ordinary arm starts from fresh E10 stages, accepts same extra budget, does general review without V2 decision classification/reopen/targeted selection, stops on no changes rather than wasting calls.
3. First verify /models with memory-only credential, save only advertised and requested IDs/status. Smoke separate 4 arms x 1 wine domain x 1 DeepSeek, at most arm caps. Inspect raw/ID exports/scoring and budget receipts before freezing formal manifest. No score-driven smoke retries; corrections use distinct version and preserve failures.
4. Freeze generation, transport, scorer, CQs, models and policies; two domains/models/repeats four arms. Raw and identifier views parallel; original scorer same thresholds/embeddings; labels only transform prediction, references unchanged. Retain last valid partial graph and score it separately identifiable under predeclared intention-to-run graph policy; generation failed/no graph scores zero.
5. Gold-only evaluation outputs exact-name and independent reference-edge taxonomy metrics with declared URI/label mapping; no self-inspection rate as semantic accuracy. Report class/property P/R/F1, domain/repeat macro means, exact reference class-set additions/deletions relative to paired E10, and manual examples. Exact term recovery/error additions distinguished from semantic truth; no unjustified semantic counts. Actual requests/tokens/time/unknowns and all 32 rows included.
6. Final targeted tests + relevant software sets, arithmetic and graph preservation checks; compact CSV/JSON/Chinese report/README, local commits and separate remote branch snapshot. Do not merge production or upload raw private responses.

## Review

Fresh task implementer then scoped reviewer (spec compliance and quality), no simultaneous implementation agents. Controller keeps reports/ledger, handles model transport and receipt checks, and does not silently bypass failed checks. Final broad review before research archival. User explicitly requires keeping artifacts: do not delete this worktree or reports.

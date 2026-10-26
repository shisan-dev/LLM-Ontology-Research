# Task 3 software handoff

Status: **READY_FOR_TASK_REVIEW**. Runnable research harness and offline checks only. **No live model/embedding calls, credentials, smoke experiment results, formal manifest, formal results, or semantic acceptance** were produced by this task. Root performs review, then separate smoke and formal execution. Do not delete the worktree or evidence directories.

Worktree: `/Users/a1/.codex/worktrees/ontology-coverage-v2/LLM-Ontology-Research`, branch `codex/coverage-v2-full`.

## Owned software

`本体构建/CoverageV2完整对照实验/`:

- `harness.py`: fixed 4/32 designs, common execution/strict policy, parseable partial graph recovery, RDFXML/isomorphic identifier views, frozen hashes, exact recovery and independent named-reference taxonomy metrics with exclusions.
- `client.py`: deterministic credential-free file queue; exact prompt replay comparison; no hidden network retries.
- `child.py`: fresh interpreter per state; A/E10/ordinary import frozen `external.py`; V2 imports only current production controller. Ordinary is a fresh E10 chain, followed by at most seven unchanged generic additive passes, stopping immediately on graph no-op (including a no-op initial generic patch). Each round remains on disk. V2 preserves TTL/RDFXML before optional LinkML export; native state and unsupported format status remain separate.
- `run.py`, `dependency_probe.py`: smoke/formal preparation, actual imported legacy/scorer dependency resolution in separate interpreter, original E10/main hash and frozen checkout commit guards, advertised generation model guard, explicit smoke review prerequisite for formal manifest, and four parallel subprocess workers. Finished state files are not rerun; interrupted states replay deterministic stored responses into a fresh preserved `attempt-NN` directory.
- `transport.mjs`: memory-key start/pause/resume/snapshot/stop; exclusive pump lock; serialized durable physical reservation/settlement ledger. Both pending reservations and known/unknown charges count against per-state and phase hard ceilings. Unknown interrupted/lost dispatches are never resent, including later logical retries in that state. Completed receipts can recover their saved provider output without a second dispatch. Frozen generation dependencies are checked before each physical dispatch. Global anomaly/auth/model mismatch halts persist across restart. Responses/errors are sanitized in memory before saving exact credential echoes; no headers or credentials are written.
- `embedMissing`: independent bounded embedding ledger, exclusive embedding lock, 1..32 inputs/request, actual served-model/index/1024 finite-component validation. Interrupted/failed prior embedding receipt blocks automatic re-dispatch. Genuine frozen caches only; no lexical/fake fallback.
- `evaluate.py`: original frozen author five matchers/top3/.6/.7 and genuine fixed Qwen cache; gold confined to evaluation. Both views, primary graph-available and secondary strict execution tables keep every fixed state. Failed/no graph=zero. Per-state P/R/F1 are computed before macro averaging. Exports domain/model means, paired metric deltas versus E10, exact class/property-name recoveries, independent class/property matched-reference recoveries, draft-to-final changes, exact-name metrics, and independent direct named taxonomy metrics/exclusions.
- `verify.py`, `report.py`: dependency/graph/denominator/zero-policy/physical-budget verification and compact JSON/CSV/Chinese report archive without copying provider responses.
- `smoke-config.prepared.json`, `formal-config.prepared.json`, `ablation-configs.prepared.json`: prepared only. Six ablation configurations are not executed. Prepared formal config is not a formal manifest.
- `.gitignore`: `outputs/` and raw response files excluded. Existing root-owned README/protocol/progress/plans remain root-owned.

## Verification and evidence

Interpreter used:
`/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python`.

1. Initial Python/Node RED: missing harness/transport modules caused collection/import failures, documented as such (not passing behavior tests). Subsequent focused RED/GREEN tests exposed actual defects: later queue requests starved behind completed entries; unknown network outcome allowed a second state dispatch; a completed receipt lost its saved answer on resume; source mutation after start allowed another dispatch; and ordinary initial no-op made an unnecessary extra review. Each was observed failing, then fixed and observed passing.
2. Full relevant Python run once:
   ```sh
   /Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python -m pytest cq2linkml/tests 本体构建/CoverageV2完整对照实验/tests -q
   ```
   **223 passed, 1 existing Starlette/httpx deprecation warning, 2.29s.** This was 207 production tests plus the then-current 16 harness tests. One subsequent focused dependency-boundary test was added; latest focused run: **17 passed in 2.43s**. No production code changed after that full run.
3. Node focused checks:
   ```sh
   node --test 本体构建/CoverageV2完整对照实验/tests/transport.test.mjs
   ```
   **8 passed**. Includes actual local HTTP server, concurrent reservations, pending/unknown resume, pause/resume, successful receipt replay, credential echo sanitization, embedding interrupted batch, and changed-source pre-dispatch stop. All provider interactions in these checks are local/synthetic, not paid API calls.
4. `npm test`: **PASS** all three existing Studio services/language/graph data/geometry scripts. No HTTP/UI source was changed. No fresh browser or live Studio/model claim is made.
5. `git diff --check`: exit 0.
6. Offline evaluation pipeline fixture at `/tmp/e11-task3-offline-denominator`: 32 explicitly failed/no-model states; actual frozen evaluation modules and existing genuine caches collected **39 texts, 0 missing**, generated **64 primary + 64 strict rows**, and verifier passed. This fixture establishes fixed-denominator/zero-policy/artifact plumbing only, **not E11 model results**. Root's eight historical-score compatibility checks were not repeated.
7. Actual phase preparation is covered by the final focused test: four smoke jobs, gold/cache files absent from `generation-inputs.json`, gold plus actual `semantic_scores.py`, `eval_concept.py`, `eval_property.py` in overall freeze, and no formal manifest. Earlier temporary frozen preparation `/tmp/e11-task3-prepare-check` was preserved; source edits since then intentionally make its old freeze stale.

Formatting tools were run from temporary/package caches only (`black==25.1.0` under `/tmp/e11-task3-black`; `prettier@3.6.2` through npx). No project/user Python environment dependencies or process credentials were modified.

## Exact smoke invocation

Run these from the worktree after task review. Use a **new** revision directory; preserve failures and never overwrite a frozen phase after a source/config correction.

```sh
/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python 本体构建/CoverageV2完整对照实验/run.py prepare --phase smoke --out 本体构建/CoverageV2完整对照实验/outputs/smoke-v1
```

Then, in the root's existing **persistent Node memory session** (the identifier `memoryKey` denotes its already authorized memory variable; never serialize it or put it in shell/env/argv):

```js
var e11Transport = await import('file:///Users/a1/.codex/worktrees/ontology-coverage-v2/LLM-Ontology-Research/本体构建/CoverageV2完整对照实验/transport.mjs');
var e11Out = '/Users/a1/.codex/worktrees/ontology-coverage-v2/LLM-Ontology-Research/本体构建/CoverageV2完整对照实验/outputs/smoke-v1';
var e11Runner = await e11Transport.start({key: memoryKey, out: e11Out});
e11Runner.snapshot();
```

Run/await the isolated generation driver using the command runner (poll its returned session ID until exit; transport remains in persistent Node memory):

```sh
/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python 本体构建/CoverageV2完整对照实验/run.py run --out 本体构建/CoverageV2完整对照实验/outputs/smoke-v1
```

Operational controls, without resetting usage:

```js
e11Runner.pause();       // blocks new dispatch, allows already dispatched requests to settle
e11Runner.snapshot();    // pending reservations included, never infer limits from only finished usage
e11Runner.resume();      // refuses a persisted fatal halt
await e11Runner.stop();  // after driver exits: waits for active requests, releases pump lock, drops key reference
```

For a cleanly stopped/restarted pump, call `start` on the **same** output path to reconstruct ledger totals. Resume the same driver command; finished states are skipped and interrupted states replay stored responses with exact prompt checks. A stale lock after an actual process crash is intentionally not automatically removed: inspect the original process/ledger first. Never blindly resend an unknown state or embedding batch. A correctness fix uses a distinct revision rather than rewriting prior evidence.

After generation has exited and `stop()` has completed:

```sh
/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python 本体构建/CoverageV2完整对照实验/evaluate.py collect --out 本体构建/CoverageV2完整对照实验/outputs/smoke-v1
```

If missing embeddings are reported, fill them once in persistent Node memory:

```js
await e11Transport.embedMissing({key: memoryKey, out: e11Out});
```

Then score/verify:

```sh
/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python 本体构建/CoverageV2完整对照实验/evaluate.py score --out 本体构建/CoverageV2完整对照实验/outputs/smoke-v1
/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python 本体构建/CoverageV2完整对照实验/verify.py --out 本体构建/CoverageV2完整对照实验/outputs/smoke-v1
/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python 本体构建/CoverageV2完整对照实验/run.py check --out 本体构建/CoverageV2完整对照实验/outputs/smoke-v1
```

Smoke includes **all four arms**, wine, DeepSeek, repeat 0; global 40 attempts/420000 generation tokens, each arm's own cap, separate 20/20000 embedding cap. Inspect actual served models/receipts, every raw/ID graph and score artifact, state/stop reason/export distinctions, and unknown usage. Scores are not a smoke selection gate. Software verification does not prove semantic success.

## Formal handoff

Root writes a concrete review receipt only after inspecting smoke, e.g. `smoke-review-v1.json`:

```json
{"reviewed":true,"smoke_output":"/absolute/path/to/outputs/smoke-v1","protocol_sha256":"SHA256 of the current protocol-draft.json","artifact_snapshot_sha256":"SHA256 returned by smoke_artifact_snapshot after inspection","notes":"Inspected all four independent arms, provider and budget receipts, exports, score pipeline and failures"}
```

Then:

```sh
/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python 本体构建/CoverageV2完整对照实验/run.py prepare --phase formal --smoke-review 本体构建/CoverageV2完整对照实验/smoke-review-v1.json --out 本体构建/CoverageV2完整对照实验/outputs/formal-v1
```

Only this reviewed formal preparation writes `formal-manifest.json`; it refuses a changed smoke freeze/protocol, absent verification, or missing 8 smoke score views. Repeat the exact transport/run/collect/embed/score/verify sequence using `formal-v1`. Fixed formal denominator is 32 states, both score views, 320 physical generation attempts/3360000 generation tokens, and independent 100/100000 embedding cap. No ablation combinations start automatically.

Optional compact archive after successful verification:

```sh
/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python 本体构建/CoverageV2完整对照实验/report.py --out 本体构建/CoverageV2完整对照实验/outputs/formal-v1 --dest 本体构建/CoverageV2完整对照实验/results/formal-v1
```

The archive deliberately omits provider responses. Root handles final analysis/manual examples and the separate remote branch snapshot; this task does not push raw data or touch default Studio/main/legacy source.

## Review concerns / deliberate limits

- No live smoke has verified provider generation or embedding access. Provider advertisement alone is not that evidence.
- Unknown embedding or generation outcomes fail closed. Explicit negative provider responses are not internally retried by the Node pump; any allowed controller retry is a separately capped physical request. There is no hidden retry outside the authoritative ledger.
- V2 alternatives/missing requirements remain unverified native coverage findings even when common execution completes normally. LinkML multiple parents remain explicitly unsupported; required common TTL/RDFXML preserve the graph.
- Generated Chinese archive wording explicitly leaves manual semantic review unfinished. Root must assess C-B and C-D side by side and report property regressions alongside class gains. Existing macro means/deltas are descriptive, not statistical or generalization claims.


## Fix round 1 — four Important review findings

All four findings in `task-3-review.md` are repaired in owned harness code. **No live/model/embedding calls or keys were used.** Root-owned protocol/discovery/review documents were preserved. No unrelated production/full-suite checks were repeated.

1. **Headers followed by lost body:** generation receipts distinguish a complete authoritative response from HTTP headers alone. A disconnected body, including HTTP 200 headers already received, is an unknown outcome, conservatively charged, and blocks later dispatches in that state. Success is authoritative only after the JSON/model/content contract is complete; definite parsed HTTP errors remain separately recorded failures.
2. **Embedding crash windows:** reservations persist texts/model/batch fingerprint before dispatch. The sanitized provider batch result is saved before ledger settlement and cache persistence. Resume validates it against the reservation, served model, 1024 vectors and usage, then repairs the cache/settles the same original reservation without another request. Completed receipts without recoverable results, or interrupted/failed reservations without a recoverable complete result, stop for review. Missing cached vectors cannot silently cause a new paid batch ID.
3. **Fatal stops and anomaly streak:** receipts persist settlement order, anomaly/fatal fields and provider URL. Phase state is saved when a fatal condition is raised, after settlement, and before `stop()` releases the lock. Restart reconstructs fatal conditions and the consecutive anomaly streak from durable receipts, including auth/model rejection and actual-token overrun. Two anomalies followed by restart still halt on the third. Repeated `stop()` calls share one promise.
4. **Real smoke prerequisite and snapshot binding:** formal admission revalidates the fixed four-arm design, source freeze, primary/strict score identities and current graph/budget verification without rewriting inspected verification. Every arm requires consistent physical receipts and at least one confirmed requested/served-model response. Generation/export failures may remain failed with zero scores. Prompt reservations/charges, provider URL, model IDs, saved provider/response evidence and run artifacts must agree. Zero-dispatch fixtures, missing arms, wrong models/base URLs, fatal phases and changed inspected artifacts are rejected. Numeric scores do not select admission.

Both prepared configurations now freeze `provider_base_url` from root-maintained discovery metadata. Generation and embedding transport refuse an explicit endpoint different from that phase value. Root's refreshed discovery file was not edited.

Focused RED/GREEN:

- New Node recovery cases first produced **6 failed, 8 passed**. They cover body loss after headers; auth failure while stop awaits an active request; restart after two anomalies; completed embedding without a result; and saved embedding replay after settlement / before settlement. Final focused command: **14 passed, 0 failed** (387.945584 ms).
- New smoke-gate cases first produced **5 failed, 1 passed**. Zero calls, missing-arm receipts, wrong served model, wrong provider and changed inspected output were incorrectly admitted. The positive fixture deliberately keeps all four generation states failed and scores zero but supplies consistent served responses. All six now pass.
- Final Python harness command: **23 passed in 2.08 s**, including the original 17 and six gate cases. No production/full-suite, browser or historical-score rerun occurred during this fix. The earlier full-run Starlette/httpx deprecation warning remains disclosed above.

```sh
node --test 本体构建/CoverageV2完整对照实验/tests/transport.test.mjs
/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python -m pytest 本体构建/CoverageV2完整对照实验/tests -q
```

### Updated manual smoke-review binding

The existing execution/collect/embed/score/verify commands remain unchanged. After stopping transport, completing scoring/verification and actually inspecting all four arms, root computes the artifact snapshot:

```sh
/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python - <<'PY'
import sys
from pathlib import Path
experiment = Path('/Users/a1/.codex/worktrees/ontology-coverage-v2/LLM-Ontology-Research/本体构建/CoverageV2完整对照实验')
sys.path.insert(0, str(experiment))
import harness as h
import run
snapshot = run.smoke_artifact_snapshot(experiment / 'outputs/smoke-v1')
h.save(experiment / 'smoke-inspected-snapshot-v1.json', snapshot)
print({'artifact_snapshot_sha256': snapshot['sha256'], 'files': len(snapshot['files']), 'protocol_sha256': h.digest(experiment / 'protocol-draft.json')})
PY
```

Hashing does not attest inspection. Root subsequently writes `smoke-review-v1.json` outside the smoke output directory, using both printed hashes and `reviewed: true` only after manual inspection. The snapshot covers phase/run/verification/score files, graphs, ledger, prompts and sanitized provider responses; `.tmp`/`.lock` files are excluded. Existing transport locks or fatal halts independently reject admission. Preserve the bound phase unchanged; corrections require a distinct revision and new review. The earlier JSON review example now contains the required `artifact_snapshot_sha256` field.

No actual smoke review, formal manifest or model result was produced by this fix. Synthetic fixtures establish software recovery/admission behavior only.

## Fix round 2 — restricted persistent Node runtime

Root's first live transport startup stopped before dispatch because the persistent Node runtime has no global `process`; the pump lock attempted `process.pid`. Root records `smoke-v1/startup-failure.json`, with zero queued requests/ledger and no generation driver started. The earlier phase and its empty lock remain preserved; this fix does not clean them or alter protocol/provider metadata.

The only production dependency on `process` was that pump-lock owner write. Both generation and embedding exclusive `wx` locks now record a random `owner_id` (`crypto.randomUUID()`) and `created_at` timestamp. There is no `node:process` import, global shim, PID assumption, stale-lock removal or change to budget/recovery/model policies. Root will prepare the distinct `smoke-v2` phase; no paid requests were made by this fix.

Focused regression deliberately removes `globalThis.process` for the test's duration. It verifies generation start/stop, UUID/timestamp metadata, exclusion of a second generation pump, embedding owner metadata/exclusion while a synthetic embedding response is held, and removal of only each successfully acquired own lock. The synthetic fetch is an in-memory fixture, not a provider call.

Exact RED/GREEN command:

```sh
node --test --test-name-pattern='restricted runtime without global process' 本体构建/CoverageV2完整对照实验/tests/transport.test.mjs
```

- RED: **1 failed**, `ReferenceError: process is not defined` at the pump owner write.
- GREEN: **1 passed, 0 failed**, 20.316708 ms test / 64.516166 ms total.
- No unrelated Node/Python/full/browser suites were repeated for this runtime-only fix.

The root's persistent Node session may retain the previously imported ESM module. Import the repaired module with a fresh file-URL query before creating the `smoke-v2` runner, without resetting the session or moving its credential from memory:

```js
e11Transport = await import('file:///Users/a1/.codex/worktrees/ontology-coverage-v2/LLM-Ontology-Research/本体构建/CoverageV2完整对照实验/transport.mjs?runtime-fix2=uuid-owner');
```

Use `outputs/smoke-v2` for the subsequent reviewed preparation/start/run/score/snapshot sequence; preserve `smoke-v1` as failed-startup evidence. This report does not attest that the repaired module has run against the actual provider; root's scoped review and live retry remain next.

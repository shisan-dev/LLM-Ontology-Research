# Repository guide

- The supported application is `cq2linkml/cq2linkml/`; its only UI is `/studio` on port 8766.
- `cli.py` parses arguments; `pipeline.py` coordinates stages; `config.py` owns paths, preferences and credential lookup. Keep HTTP/UI code out of the pipeline.
- `stages.py` generates CQs/TBox fragments; `extraction.py` handles direct-LLM instances; `generation.py` handles bounded retries. Offline replay is explicit in `offline.py`.
- Preserve the formal Studio appearance and API contract during backend refactors.
- Preserve raw history and evidence. Never clean `api-results/`, user environments or original upstream research data without a task that specifically calls for it.
- Ontology identities and translated labels have different roles. Do not rename class/property IDs or relationship endpoints merely to translate a view.
- Unit checks: `python -m pytest`. Node data/geometry checks: `npm test`. Browser interaction checks: `npm run test:browser` against a running Studio; model requests are intercepted by that test.
- Legacy research code lives in `api-ontology/` and `automatic-KG-creation-with-LLM/`. Run its separate checks with `python -m pytest api-ontology`; three pre-existing legacy normalization failures are documented in `docs/architecture.md`. Do not weaken assertions to hide them.
- Offline fixtures and passed software tests do not establish live-model or semantic accuracy. Keep these claims separate.
- Never put API keys in source, argv, browser persistent storage, reports or Git. Pass request keys in memory; do not modify process-wide credentials for a web request.

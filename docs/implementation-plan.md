# Implementation Plan and Acceptance Criteria

| Phase | Scope | Acceptance (verified by running) |
|---|---|---|
| 1 | Design: architecture, document/chunk/citation model, data model, API contract, threat model, evaluation design, traceability | Docs reviewed against the blueprint |
| 2 | Scaffold: config, JSON logging with redaction, models + Alembic (pgvector, HNSW, GIN), auth, workspaces and roles, health/ready, storage, knowledge-pack builder, seed, CLI | pytest: migrations round-trip, `alembic check`, auth, membership isolation, pack builder reproducible |
| 3 | Ingestion: upload validation, malware-scan hook, parsers (5 types), scanned-PDF detection, normalisation, chunker, queue worker, duplicate detection, replace/re-index/delete | parser tests per type incl. empty, corrupt, long, zip bomb; chunker property tests; worker tests |
| 4 | Retrieval and answers: hash + Voyage embedders, vector + full-text + RRF, access filter in SQL, reranker adapter with fallback, extractive + Anthropic answerers, grounding validator, abstention, injection defences, conversations, feedback, budgets | retrieval tests with known chunks; cross-workspace and per-role leakage tests; citation mapping; abstention; injection fixtures; Anthropic adapter through the real SDK with a mocked transport |
| 5 | Frontend: login, workspace switcher, documents (upload, status, replace, re-index, delete), chat (answer, citations, passages, feedback/report), source viewer with highlight, admin (members, retention, index configs, feedback review, audit, usage), evaluation pages | vitest + Playwright: upload → index → query → citation click → delete/re-index; abstention; mobile |
| 6 | Evaluation runner + metrics, report generator, retention purge, security test suite, rate limits | metric unit tests on hand-built fixtures; security tests green |
| 7 | CI (ruff, mypy, pytest + pgvector Postgres, frontend, E2E, Docker compose smoke, gitleaks), Dockerfiles, compose, Render blueprint; run the evaluation grid and commit `docs/evaluation-report.md` | CI green on GitHub; report regenerates identically from stored config |
| 8 | README, case study, demo script, screenshots (answer with citations + correct abstention), final traceability audit, clean-clone check | clean clone follows the README |

## Assumptions

1. pgvector is required. CI and Docker use the `pgvector/pgvector:pg16` image. The local Windows Postgres needs the extension built from source (see PROGRESS / decision below).
2. Embedding dimension is fixed at 512.
3. OCR is an adapter slot with `none` as the only shipped implementation; scanned PDFs are reported, not indexed.
4. Malware scanning: `none` (records `scan_status=skipped`) and `clamd` (network socket) adapters; only `none` runs in CI.
5. One active index configuration per workspace; experiments use extra configurations and do not affect live chat.
6. No streaming responses in v1; answers return when complete.
7. Conversation follow-ups: the previous user question is appended to the retrieval query (simple query expansion); no LLM query rewriting in v1.

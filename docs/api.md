# API Contract (v1)

Base path `/api/v1`. JSON. Bearer JWT. The active workspace is part of the token (`ws` claim, chosen at login or with `POST /auth/switch-workspace`); the role is re-read from the membership on every request. Objects of another workspace, or above the caller's access level, return 404. Errors: `{"detail": "..."}`. Lists: `?limit=&offset=` (max 100) and return `{items, total}`.

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | /health, /ready | — | liveness; readiness checks DB, pgvector extension and storage |
| POST | /auth/login | — | rate-limited; returns token |
| GET | /auth/me | any | user + memberships |
| POST | /workspaces | platform admin | create |
| GET/PATCH | /workspace | member / admin | settings incl. retention, budget, active index config |
| GET/POST/PATCH/DELETE | /workspace/members[/{user_id}] | admin | membership + role |
| POST | /documents | editor | multipart upload (`file`, `title`, `access_level`); 202 with version + job; 409 on duplicate checksum |
| GET | /documents | reader | list visible documents with current version status |
| GET | /documents/{id} | reader | detail + versions |
| POST | /documents/{id}/versions | editor | replace (new version) |
| POST | /documents/{id}/reindex | editor | new job with the active index config |
| DELETE | /documents/{id} | editor | delete file, pages, chunks; audit kept |
| GET | /documents/{id}/pages/{page}?version_id= | reader | normalised page text for the source viewer |
| GET | /ingestion-jobs | editor | status, errors |
| POST | /chat/query | reader | `{question, conversation_id?, top_k?}` → `{status, answer, claims[], citations[], passages[], reason, run:{provider, model, index_config, top_k, rerank, latency_ms, tokens}}` |
| GET | /conversations, /conversations/{id} | owner | history; citations re-checked against the caller's current access (withheld + answer redacted if no longer visible) |
| DELETE | /conversations/{id} | owner | delete a conversation |
| POST | /feedback | reader | `{message_id, rating, kind, comment}` (kind `report` flags an answer) |
| GET | /feedback?status=&kind= | admin | review queue |
| PATCH | /feedback/{id} | admin | `{status, review_note}` |
| GET | /index-configs | admin | configurations with `active` flag and `indexed_documents` |
| POST | /index-configs | admin | `{chunk_size_chars, chunk_overlap_chars}` → 202 `{config, created, jobs_queued}`; reuses an identical config; queues indexing jobs for documents not yet indexed with it; 422 if overlap ≥ size. Chat keeps using the active config |
| GET | /evaluation-sets, /evaluation-sets/{id}/cases | admin | loaded sets with per-category counts; the cases |
| POST | /evaluations/run | admin | `{set_id, index_config_id?, top_k, rerank_provider, answer_provider, min_retrieval_score?}` → 202 run (`queued`), executed in the background; 409 if the config has no indexed documents |
| GET | /evaluations/runs, /evaluations/runs/{id} | admin | metrics (+ git SHA) and per-case results |
| PATCH | /evaluations/results/{id} | admin | `{human_faithfulness: supported\|partial\|unsupported\|null}`; run metrics recomputed; audited |
| GET | /audit | admin | audit events |
| GET | /usage?days= | admin | tokens and cost by day/kind/provider/model, today's use vs daily budget |

`status` values for chat: `answered`, `insufficient_evidence` (with `reason`: `no_passages`, `low_retrieval_score`, `model_abstained`, `no_supported_claims`), `refused` (reason `daily_token_budget`), `error` (reason `no_active_index`, `embedding_unavailable`, `answer_provider_unavailable`). Question too long/empty → 422; over `CHAT_PER_MINUTE` → 429.

Every id in a path is resolved inside the caller's workspace; ids from another workspace return 404 (`tests/test_security.py`).

OpenAPI at `/docs` and `/openapi.json`.

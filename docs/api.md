# API Contract (v1)

Base path `/api/v1`. JSON. Bearer JWT. Workspace-scoped routes take the workspace from the path (`/workspaces/{ws}`) — the short forms the blueprint names (`/documents`, `/chat/query`, …) take it from the `X-Workspace` header and map to the same handlers. Errors: `{"detail": "...", "code": "..."}`. Lists: `?limit=&offset=` (max 100) and return `{items, total}`.

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | /health, /ready | — | liveness; readiness checks DB, pgvector extension and storage |
| POST | /auth/login | — | rate-limited; returns token |
| GET | /auth/me | any | user + memberships |
| POST | /workspaces | platform admin | create |
| GET/PATCH | /workspaces/{ws} | member / admin | settings incl. retention, budget, active index config |
| GET/POST/PATCH/DELETE | /workspaces/{ws}/members | admin | membership + role |
| POST | /documents | editor | multipart upload (`file`, `title`, `access_level`); 202 with version + job; 409 on duplicate checksum |
| GET | /documents | reader | list visible documents with current version status |
| GET | /documents/{id} | reader | detail + versions |
| POST | /documents/{id}/versions | editor | replace (new version) |
| POST | /documents/{id}/reindex | editor | new job with the active index config |
| DELETE | /documents/{id} | editor | delete file, pages, chunks; audit kept |
| GET | /documents/{id}/pages/{page}?version_id= | reader | normalised page text for the source viewer |
| GET | /ingestion-jobs | editor | status, errors |
| POST | /chat/query | reader | `{question, conversation_id?, top_k?}` → `{status, answer, claims[], citations[], passages[], reason, run:{provider, model, index_config, top_k, rerank, latency_ms, tokens}}` |
| GET | /conversations, /conversations/{id} | owner | history |
| POST | /feedback | reader | `{message_id, rating, kind, comment}` (kind `report` flags an answer) |
| GET/PATCH | /feedback | admin | review queue |
| GET/POST | /index-configs | admin | experiment configurations |
| GET | /evaluation-sets | admin | loaded sets |
| POST | /evaluations/run | admin | `{set_id, index_config_id, top_k, rerank, answer_provider}` → 202 run id |
| GET | /evaluations/runs, /evaluations/runs/{id} | admin | metrics + per-case results |
| PATCH | /evaluations/results/{id} | admin | human faithfulness score |
| GET | /audit | admin | audit events |
| GET | /usage | admin | tokens and cost by day/provider |

`status` values for chat: `answered`, `insufficient_evidence` (with `reason`: `no_passages`, `low_retrieval_score`, `model_abstained`, `no_supported_claims`), `refused` (budget or limit, with reason), `error`.

OpenAPI at `/docs` and `/openapi.json`.

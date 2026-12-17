# Requirements Traceability Matrix — Project 3

Source: Portfolio Master Blueprint, Project 3 (Enterprise RAG Knowledge Platform) and the common standards.

Status values: `TODO`, `PARTIAL`, `DONE`, `BLOCKED`, `NOT IMPLEMENTED`. The Evidence column names real files and tests and is filled in only once they exist. "Plan" names the design document and the phase that will build it.

## A. Knowledge ingestion

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-001 | Upload PDF, DOCX, TXT, Markdown, CSV with size/type limits | 3 | `app/parsing/__init__.py` (`detect_type`: extension + magic bytes, UTF-8 check), `MAX_UPLOAD_MB` read cap in `app/api/documents.py` (413); `tests/test_parsing.py::test_detect_type_rejects_with_clear_reason`, `tests/test_ingestion.py::test_every_supported_type_is_indexed`, `::test_size_limit` | DONE |
| REQ-002 | Clearly report unsupported and scanned documents | 3 | Unsupported → 422 with a reason; scanned PDF → version status `needs_ocr` with reason, no chunks (`app/ingest/worker.py`); `tests/test_ingestion.py::test_scanned_pdf_is_reported_not_indexed`, `::test_invalid_uploads_are_rejected_before_storage` | DONE |
| REQ-003 | Extract text, preserve page/section metadata, normalise whitespace | 3 | `app/parsing/__init__.py` (`normalise`, per-type parsers with sections); pages stored in `document_pages`; `tests/test_parsing.py` (19 tests incl. `test_section_offsets_match_text_for_every_bundled_file`) | DONE |
| REQ-004 | Record source document version and checksum | 2–3 | `document_versions.sha256`, `version_no`, `storage_key` (`app/ingest/service.py::_new_version`) | DONE |
| REQ-005 | Configurable chunk size and overlap; keep page, heading and source offsets | 3 | `app/chunking.py` (`sections-v1`), size/overlap from `index_configs`; `tests/test_chunking_embeddings.py` (offsets exact, overlap, boundaries, determinism) | DONE |
| REQ-006 | Re-index, delete, replace, ingestion status | 3 | `POST /documents/{id}/reindex`, `POST /documents/{id}/versions`, `DELETE /documents/{id}`, `GET /ingestion-jobs` (`app/api/documents.py`); `tests/test_ingestion.py::test_replace_supersedes_and_only_new_version_is_searchable`, `::test_reindex_uses_new_active_configuration`, `::test_delete_removes_chunks_pages_and_file` | DONE |
| REQ-007 | Avoid duplicate ingestion by checksum | 3 | Partial unique index `uq_document_versions_workspace_sha256_live` + 409 with existing ids; `tests/test_ingestion.py::test_duplicate_checksum_is_409_with_existing_ids` | DONE |
| REQ-008 | OCR as an optional separately configured feature; never pretend OCR happened | 3 | `OCR_PROVIDER=none` setting; scanned PDFs → `needs_ocr` with "OCR is not configured" (`app/parsing/__init__.py::parse_pdf`). No OCR engine is shipped | PARTIAL (engine: NOT IMPLEMENTED by design) |

## B. Retrieval

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-009 | Embeddings through a provider adapter; local/mock mode for tests | 4 | `app/embeddings.py`: `HashEmbedder` (default, offline, used by tests/CI) and `VoyageEmbedder` (optional, not exercised without a key); used for indexing and for queries in `app/retrieval.py` | DONE |
| REQ-010 | Vector similarity search; optional keyword/hybrid; configurable top-k | 4 | `app/retrieval.py`: pgvector cosine (HNSW, `hnsw.iterative_scan=strict_order`) + Postgres FTS (`ts_rank_cd`, sanitised OR tsquery) fused with RRF (k=60); `top_k` per request (1–20) or `DEFAULT_TOP_K`; `tests/test_chat.py`, `tests/test_answering.py::test_keyword_query_has_no_user_operators` | DONE |
| REQ-011 | Access filters applied before retrieval | 4 | Workspace, index config, `active`, access levels and `deleted_at` are in the `WHERE` of both queries (`app/retrieval.py::_base_filter`); `tests/test_chat.py::test_reader_never_retrieves_editor_only_document`, `::test_admins_only_document_hidden_from_editor`, `::test_identical_text_in_other_workspace_never_leaks` | DONE |
| REQ-012 | Optional reranking, transparent configuration, fallback | 4 | `app/rerank.py` (`none` default, `voyage` optional); failure → fused order with `rerank_fallback=true` stored on the message and returned in `run`; `tests/test_answering.py::test_voyage_reranker_reorders_and_falls_back` (fake client). Live Voyage rerank not verified (no key) | DONE |
| REQ-013 | Passages returned with title, page, section, score, source link | 4 | `/chat/query` `passages[]`: id, document title/id/version, page, section, offsets, text, vector/keyword/fused/rerank scores, flags. Source link UI in Phase 5 | DONE |

## C. Grounded answer experience

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-014 | Answer from retrieved context only; abstain when evidence is insufficient | 4 | Evidence gate (`MIN_RETRIEVAL_SCORE` on best cosine) + answerer abstention + grounding validator (`app/answering/grounding.py`); reasons `no_passages`/`low_retrieval_score`/`model_abstained`/`no_supported_claims`; `tests/test_chat.py::test_unanswerable_questions_abstain`, `::test_invented_claims_are_dropped_and_answer_abstains` | DONE |
| REQ-015 | Every factual claim cited to document and page/section | 4 | Claims carry passage ids; validator maps each to a citation with document, page, section and exact page offsets; `tests/test_chat.py::test_answer_has_citations_that_point_into_the_page` | DONE |
| REQ-016 | Clicking a citation opens the source location | 5 | Citation markers link to `/documents/{id}/pages/{page}?version_id=&start=&end=`; `SourcePage.tsx` highlights exactly that range (`<mark>`); vitest `source viewer` tests; E2E `reader: ask → cited answer → open highlighted source` | DONE |
| REQ-017 | Retrieved passages shown separately and inspectable | 5 | `AskPage.tsx` `PassagesPanel`: every retrieved passage with document, page, section, vector/keyword/fused/rerank scores, instruction-like-text warning, link to source | DONE |
| REQ-018 | Conversation history and follow-up questions | 4–5 | API: conversations/messages, follow-up retrieval (`run.follow_up`); UI: conversation list, `?c=` history, follow-ups in the same conversation; `tests/test_chat.py`, vitest `hides a stored answer…` | DONE |
| REQ-019 | Feedback and report-answer action | 4–5 | API `/feedback` + review queue; UI Helpful / Not helpful / Report answer (`AskPage.tsx`) and `FeedbackPage.tsx`; E2E `admin: reported answer reaches the review queue` | DONE |
| REQ-020 | Prompt-injection defence: documents cannot override policy or invoke tools | 4 | No tools; passages escaped inside `<passage>` delimiters; system policy treats documents as data; JSON-schema output; grounding validator; injection detector flags passages and the extractive answerer never quotes flagged sentences; `tests/test_chat.py::test_planted_injection_does_not_change_the_answer`, `::test_question_that_targets_the_injection_is_not_obeyed`, `tests/test_answering.py::test_rendered_passages_cannot_close_or_forge_delimiters` | DONE |
| REQ-021 | Answers labelled as generated, with model/provider shown | 5 | Answer header: extractive answers say they are quoted text with no model; generated answers show provider and model id (`AskPage.tsx::AnswerLabel`); vitest `ask` test | DONE |

## D. Admin and evaluation

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-022 | Manage workspaces, users, roles | 2/5 | API (`app/api/workspaces.py`, 16 tests) + `WorkspacePage.tsx` (settings, add/remove members, change role). Workspace creation is API-only (platform admin) | DONE |
| REQ-023 | Manage documents and indexing jobs from admin UI | 5 | `DocumentsPage.tsx` (upload, status polling), `DocumentDetailPage.tsx` (versions, replace, access level, re-index, delete), `JobsPage.tsx`; E2E `editor: upload → indexed → … → delete` | DONE |
| REQ-024 | Retention settings | 6 | Per-workspace `retention_days` (fallback `RETENTION_DAYS`); `app/services/retention.py::purge_conversations` run hourly by the worker and by `python -m app.cli purge`; audit event with count only; `tests/test_evaluation.py::test_retention_purges_only_expired_conversations` | DONE |
| REQ-025 | Curated evaluation set: questions, expected passages, answer points | 2/6 | `eval/sets/quillmoor-v1.json` (47 cases, 7 categories, expected evidence, answer points, forbidden phrases); evaluation.md; `tests/test_evaluation.py::test_every_evidence_phrase_is_on_its_page` | DONE |
| REQ-026 | Recall@k / Precision@k, citation coverage, human faithfulness, latency, cost | 6 | `app/evaluation.py::score_case`, `aggregate` (recall@k, precision@k, MRR, abstention, citation validity, answer-point coverage, injection violations, latency p50/p95, tokens, human faithfulness counts); Evaluation page review; `tests/test_evaluation.py`. Cost only from usage records when a paid provider is used | DONE |
| REQ-027 | Compare chunk sizes, embedding models, top-k, reranker; store experiment config | 6–7 | `POST /index-configs` + `python -m app.cli eval-grid` (chunk 400/800/1200 × overlap 0/15% × top-k 3/5/8); runs store config, top-k, reranker, answerer, gate, git SHA; grid in `docs/evaluation-report.md`. Embedding model and reranker comparison NOT RUN (needs a paid key) | PARTIAL |
| REQ-028 | Feedback review and failure examples | 5–7 | Feedback review page (`/feedback`, report → admin queue → audit); 'Cases that did not fully pass' section in `docs/evaluation-report.md`; Evaluation page failure filter | DONE |
| REQ-029 | No metric without a reproducible evaluation set | 7 | `docs/evaluation-report.md` rendered by `app/eval_report.py` from stored runs only (run id + git SHA per row); `tests/test_evaluation.py::test_evaluation_run_through_the_api` checks the report against the stored run | DONE |

## Data model and API

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-030 | Tables: users … evaluation_runs as listed in the blueprint | 2 | `app/db/models.py` (all blueprint tables + document_pages, index_configs, retrieval_results, evaluation_results, usage_records, audit_events), `alembic/versions/0001_initial_schema.py`; `tests/test_platform.py` | DONE |
| REQ-031 | Chunks carry document, version, page/section, access scope, text, vector; vector + filter indexes | 2 | `chunks`: document/version/page/section/offsets/access_level/text/`vector(512)`/generated `tsvector`; indexes HNSW cosine, GIN, partial btree filter; `tests/test_platform.py::test_migration_creates_pgvector_and_indexes` | DONE |
| REQ-032 | Checksum and parser/chunker/embedding versions retained | 2–3 | `document_versions.sha256`, `parser`, `parser_version`; `index_configs.chunker_version`, `embedding_provider`, `embedding_model`, `embedding_dim` | DONE |
| REQ-033 | POST/GET /documents, POST /documents/{id}/reindex | 3 | `app/api/documents.py`; `tests/test_ingestion.py` | DONE |
| REQ-034 | POST /chat/query with answer, citations, passages, abstention reason, run metadata | 4 | `app/api/chat.py::chat_query` → `{status, reason, answer, claims, citations, passages, run, conversation_id, message_id}` | DONE |
| REQ-035 | GET /documents/{id}/pages/{page}, POST /feedback, POST /evaluations/run | 4–6 | `GET /documents/{id}/pages/{page}`, `POST /feedback`, `POST /evaluations/run` (202, background); `tests/test_evaluation.py` | DONE |
| REQ-036 | OpenAPI docs, health/readiness, background ingestion jobs | 2–3 | `/docs`, `/health`, `/ready` (DB + pgvector + storage), Postgres `SKIP LOCKED` worker `app/ingest/worker.py` + `python -m app.cli worker`; `tests/test_platform.py::test_health_and_ready`, `tests/test_ingestion.py` | DONE |

## Security, reliability and responsible use

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-037 | Workspace authorization before retrieval; explicit cross-tenant leakage tests | 4/6 | Retrieval filter in SQL; every id route returns 404 across workspaces and changes nothing; lists never show foreign objects; `tests/test_security.py::test_cross_workspace_ids_are_404`, `::test_lists_never_show_other_workspaces`, `tests/test_chat.py::test_identical_text_in_other_workspace_never_leaks` | DONE |
| REQ-038 | Upload validation, malware-scan integration point, size limits, safe parsers | 3 | Size cap, magic bytes, ZIP entry/size caps, page/chunk caps, parse time limit, filename metadata only, malware hook `app/ingest/scan.py` (`none`/`clamd`); `tests/test_parsing.py::test_docx_zip_bomb_guards`, `tests/test_ingestion.py::test_filename_is_metadata_only`. clamd path not exercised in CI | DONE |
| REQ-039 | No API key exposure; log redaction; deletion and retention controls | 2/6 | Keys only from env; JSON logs redact bearer tokens, keys, emails, cards, phones; question text logged only with `LOG_CONTENT=true` (still redacted); conversation delete + retention purge; `tests/test_security.py::test_question_and_token_are_not_logged`, `::test_content_logging_is_opt_in_and_still_redacted` | DONE |
| REQ-040 | No tools or external actions in the answer path | 4 | `app/answering/anthropic_answerer.py` sends no `tools`; output is data only; `tests/test_answering.py::test_anthropic_request_shape_and_parse` asserts no tools | DONE |
| REQ-041 | Rate limits on ingestion and chat; token, file, concurrency, cost limits | 4/6 | Upload/h and chat/min rate limits, max question length, top-k ≤ 20, `ANTHROPIC_MAX_TOKENS`, per-workspace daily token budget checked before each paid call, usage records (`GET /usage`); `tests/test_chat.py::test_question_limits`, `::test_paid_answers_record_usage_and_respect_the_daily_budget`. In-memory limiter (single process) | DONE |
| REQ-042 | No training on user documents; no false private-deployment claims | 8 | README § Data flow and privacy: offline by default; with paid providers only question + retrieved passages / chunk text are sent; no training; no private-deployment or compliance claim | DONE |

## Testing and quality gates

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-043 | Parser tests: each type, empty, corrupt, long, duplicate | `tests/test_parsing.py` (each type, empty, corrupt, long, zip bomb), `tests/test_ingestion.py::test_duplicate_checksum_is_409_with_existing_ids` | DONE |
| REQ-044 | Retrieval tests with known relevant chunks and access filters | `tests/test_chat.py` (known relevant chunks for pack questions; workspace and role filters) | DONE |
| REQ-045 | Citation mapping tests | `tests/test_chat.py::test_answer_has_citations_that_point_into_the_page`, `tests/test_answering.py::test_grounding_keeps_supported_claim_with_exact_offsets` | DONE |
| REQ-046 | Hallucination guard (abstention) tests | `tests/test_chat.py::test_unanswerable_questions_abstain`, `::test_invented_claims_are_dropped_and_answer_abstains`, `tests/test_answering.py::test_grounding_drops_unsupported_claims` | DONE |
| REQ-047 | Prompt-injection test documents | `sample_data/knowledge_pack/vendor-onboarding-notes.md` (planted instructions); `tests/test_chat.py::test_planted_injection_does_not_change_the_answer`, `tests/test_answering.py::test_injection_detector_flags` | DONE |
| REQ-048 | E2E upload → index → query → citation click → delete/re-index | `frontend/e2e/knowledge.spec.ts`: upload → ready → answer cites it → re-index → job succeeded → delete → abstains; citation click → highlighted source; reader access; mobile. plus admin evaluation run + faithfulness review. 5/5 passed locally (real API + worker + Postgres/pgvector) | DONE |

## Definition of Done and common standards

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-049 | Sample knowledge pack, upload and ask | 2/5 | Knowledge pack seeded by `python -m app.cli seed` (7 files indexed, scanned memo `needs_ocr`); E2E asks questions on it | DONE |
| REQ-050 | Evaluation report reproducible from versioned set + config | 7 | `python -m app.cli eval-grid` + `eval-report`; set file SHA-256 and version in the report header; each row has run id and commit | DONE |
| REQ-051 | Mock mode: CI without paid LLM or embedding keys | 4/7 | Defaults `EMBEDDING_PROVIDER=hash`, `ANSWER_PROVIDER=extractive`, `RERANK_PROVIDER=none`; CI sets them explicitly and has no API keys; paid adapters tested with fake transports | DONE |
| REQ-052 | README: ingestion, chunking, retrieval, evaluation, cost controls, limitations | README: what it does (ingestion, chunking, retrieval, answers, abstention, cost controls, retention, evaluation), evaluation results with caveats, architecture, data flow, run, tests, limitations; `docs/case-study.md` | DONE |
| REQ-053 | CI: lint, types, tests, build, E2E, Docker smoke, secret scan | `.github/workflows/ci.yml`: backend (ruff, mypy, pytest on pgvector, migration round-trip, pack reproducibility), frontend, Playwright E2E, Docker compose smoke (cited answer through nginx), gitleaks — all green on GitHub (run 49809448450) | DONE |
| REQ-054 | Dockerfile, compose, .env.example, migrations, seed, reset | `backend/Dockerfile`, `backend/docker-entrypoint.sh`, `frontend/Dockerfile`, `compose.yaml` (pgvector/pgvector:pg16), `.env.example` + `backend/.env.example`, Alembic 0001–0002, `python -m app.cli migrate|seed|reset-db --yes`; images built and smoke-tested in CI (run 49809448450) | DONE |
| REQ-055 | Screenshots: answer with citations; correct abstention | `docs/screenshots/01-answer-with-citations.png`, `02-source-viewer.png`, `03-abstention.png` (taken by the Playwright suite), shown in the README | DONE |
| REQ-056 | Accessible UI states: loading, empty, success, validation error, server error, mobile | `components/States.tsx` (Loading, Empty, ErrorState with retry, Notice), field errors with `role=alert`, skip link, labelled controls; vitest (`pages.test.tsx`: validation and server errors), Playwright mobile test + `08-mobile-ask.png` | DONE |
| REQ-057 | Live deployment (only linked if verified) | 7 | https://ragkb-web.onrender.com: Render free plan + Neon Postgres with pgvector. Verified 2026-12-17: site 200, API `/ready` reports database, pgvector and storage ok, demo sign-in 200, 7 sample documents listed. Uploaded originals do not survive a free-plan restart | DONE |
| REQ-058 | LICENSE | 1 | `LICENSE` (MIT); knowledge pack CC BY 4.0 | DONE |

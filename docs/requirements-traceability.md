# Requirements Traceability Matrix — Project 3

Source: Portfolio Master Blueprint, Project 3 (Enterprise RAG Knowledge Platform) and the common standards.

Status values: `TODO`, `PARTIAL`, `DONE`, `BLOCKED`, `NOT IMPLEMENTED`. The Evidence column names real files and tests and is filled in only once they exist. "Plan" names the design document and the phase that will build it.

## A. Knowledge ingestion

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-001 | Upload PDF, DOCX, TXT, Markdown, CSV with size/type limits | 3 | document-model.md § Supported files | TODO |
| REQ-002 | Clearly report unsupported and scanned documents | 3 | status `needs_ocr` / rejection reasons | TODO |
| REQ-003 | Extract text, preserve page/section metadata, normalise whitespace | 3 | document-model.md § Normalisation | TODO |
| REQ-004 | Record source document version and checksum | 2–3 | `document_versions.sha256`, `version_no` | TODO |
| REQ-005 | Configurable chunk size and overlap; keep page, heading and source offsets | 3 | `index_configs`, chunker `sections-v1` | TODO |
| REQ-006 | Re-index, delete, replace, ingestion status | 3 | API `/reindex`, `/versions`, `DELETE`, `/ingestion-jobs` | TODO |
| REQ-007 | Avoid duplicate ingestion by checksum | 3 | 409 on same SHA-256 in a workspace | TODO |
| REQ-008 | OCR as an optional separately configured feature; never pretend OCR happened | 3 | `OCR_PROVIDER=none` slot; scanned PDFs → `needs_ocr`. A real OCR engine is not planned for v1 | TODO (engine: NOT IMPLEMENTED by design) |

## B. Retrieval

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-009 | Embeddings through a provider adapter; local/mock mode for tests | 4 | `hash` (default) and `voyage` embedders | TODO |
| REQ-010 | Vector similarity search; optional keyword/hybrid; configurable top-k | 4 | pgvector HNSW + Postgres FTS + RRF | TODO |
| REQ-011 | Access filters applied before retrieval | 4 | filter inside the SQL `WHERE` | TODO |
| REQ-012 | Optional reranking, transparent configuration, fallback | 4 | `RERANK_PROVIDER`, `rerank_fallback` flag in run metadata | TODO |
| REQ-013 | Passages returned with title, page, section, score, source link | 4 | `/chat/query` `passages[]` | TODO |

## C. Grounded answer experience

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-014 | Answer from retrieved context only; abstain when evidence is insufficient | 4 | score threshold + grounding validator | TODO |
| REQ-015 | Every factual claim cited to document and page/section | 4 | claims schema with `passage_ids` | TODO |
| REQ-016 | Clicking a citation opens the source location | 5 | source viewer with highlight | TODO |
| REQ-017 | Retrieved passages shown separately and inspectable | 5 | passages panel | TODO |
| REQ-018 | Conversation history and follow-up questions | 4–5 | conversations/messages; previous question joins the retrieval query | TODO |
| REQ-019 | Feedback and report-answer action | 4–5 | `/feedback` kind `feedback`/`report` | TODO |
| REQ-020 | Prompt-injection defence: documents cannot override policy or invoke tools | 4 | security.md T3; injection fixtures | TODO |
| REQ-021 | Answers labelled as generated, with model/provider shown | 5 | answer header with provider/model | TODO |

## D. Admin and evaluation

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-022 | Manage workspaces, users, roles | 2/5 | `/workspaces`, `/members` | TODO |
| REQ-023 | Manage documents and indexing jobs from admin UI | 5 | documents + jobs pages | TODO |
| REQ-024 | Retention settings | 6 | `retention_days`, purge command | TODO |
| REQ-025 | Curated evaluation set: questions, expected passages, answer points | 2/6 | evaluation.md; `eval/sets/quillmoor-v1.json` | TODO |
| REQ-026 | Recall@k / Precision@k, citation coverage, human faithfulness, latency, cost | 6 | evaluation.md § Metrics | TODO |
| REQ-027 | Compare chunk sizes, embedding models, top-k, reranker; store experiment config | 6–7 | `index_configs`, `evaluation_runs` | TODO |
| REQ-028 | Feedback review and failure examples | 5–7 | feedback review page; failures section in the evaluation report | TODO |
| REQ-029 | No metric without a reproducible evaluation set | 7 | report generated from stored runs with git SHA | TODO |

## Data model and API

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-030 | Tables: users … evaluation_runs as listed in the blueprint | 2 | data-model.md | TODO |
| REQ-031 | Chunks carry document, version, page/section, access scope, text, vector; vector + filter indexes | 2 | `chunks` HNSW + GIN + btree | TODO |
| REQ-032 | Checksum and parser/chunker/embedding versions retained | 2–3 | `document_versions.parser_version`, `index_configs` | TODO |
| REQ-033 | POST/GET /documents, POST /documents/{id}/reindex | 3 | api.md | TODO |
| REQ-034 | POST /chat/query with answer, citations, passages, abstention reason, run metadata | 4 | api.md | TODO |
| REQ-035 | GET /documents/{id}/pages/{page}, POST /feedback, POST /evaluations/run | 4–6 | api.md | TODO |
| REQ-036 | OpenAPI docs, health/readiness, background ingestion jobs | 2–3 | `/docs`, `/health`, `/ready`, worker | TODO |

## Security, reliability and responsible use

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-037 | Workspace authorization before retrieval; explicit cross-tenant leakage tests | 4/6 | security.md T1–T2 | TODO |
| REQ-038 | Upload validation, malware-scan integration point, size limits, safe parsers | 3 | security.md T5; scan adapters | TODO |
| REQ-039 | No API key exposure; log redaction; deletion and retention controls | 2/6 | security.md T7, T11 | TODO |
| REQ-040 | No tools or external actions in the answer path | 4 | answer adapters have no tools | TODO |
| REQ-041 | Rate limits on ingestion and chat; token, file, concurrency, cost limits | 4/6 | security.md T8 | TODO |
| REQ-042 | No training on user documents; no false private-deployment claims | 8 | README data-flow section | TODO |

## Testing and quality gates

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-043 | Parser tests: each type, empty, corrupt, long, duplicate | 3 | | TODO |
| REQ-044 | Retrieval tests with known relevant chunks and access filters | 4 | | TODO |
| REQ-045 | Citation mapping tests | 4 | | TODO |
| REQ-046 | Hallucination guard (abstention) tests | 4 | | TODO |
| REQ-047 | Prompt-injection test documents | 4 | | TODO |
| REQ-048 | E2E upload → index → query → citation click → delete/re-index | 5 | | TODO |

## Definition of Done and common standards

| ID | Requirement | Phase | Plan / Evidence | Status |
|---|---|---|---|---|
| REQ-049 | Sample knowledge pack, upload and ask | 2/5 | self-authored pack, CC BY 4.0 | TODO |
| REQ-050 | Evaluation report reproducible from versioned set + config | 7 | `docs/evaluation-report.md` | TODO |
| REQ-051 | Mock mode: CI without paid LLM or embedding keys | 4/7 | `hash` + `extractive` defaults | TODO |
| REQ-052 | README: ingestion, chunking, retrieval, evaluation, cost controls, limitations | 8 | | TODO |
| REQ-053 | CI: lint, types, tests, build, E2E, Docker smoke, secret scan | 7 | | TODO |
| REQ-054 | Dockerfile, compose, .env.example, migrations, seed, reset | 2/7 | | TODO |
| REQ-055 | Screenshots: answer with citations; correct abstention | 8 | | TODO |
| REQ-056 | Accessible UI states: loading, empty, success, validation error, server error, mobile | 5 | | TODO |
| REQ-057 | Live deployment (only linked if verified) | 7 | Render + Neon (Neon supports pgvector) | TODO (needs the owner's accounts) |
| REQ-058 | LICENSE | 1 | `LICENSE` (MIT); knowledge pack CC BY 4.0 | DONE |

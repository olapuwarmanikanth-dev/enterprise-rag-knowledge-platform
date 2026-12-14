# Data Model

Every workspace-owned table carries `workspace_id`; all reads go through helpers that take the caller's membership. Timestamps are UTC (`timestamptz`).

```mermaid
erDiagram
  users ||--o{ memberships : has
  workspaces ||--o{ memberships : has
  workspaces ||--o{ documents : owns
  workspaces ||--o{ index_configs : "active + experiments"
  documents ||--o{ document_versions : versions
  document_versions ||--o{ document_pages : pages
  document_versions ||--o{ ingestion_jobs : jobs
  document_versions ||--o{ chunks : chunks
  index_configs ||--o{ chunks : "built with"
  workspaces ||--o{ conversations : has
  conversations ||--o{ messages : has
  messages ||--o{ citations : cites
  chunks ||--o{ citations : "cited by"
  messages ||--o{ retrieval_results : "passages shown"
  messages ||--o{ feedback : rated
  workspaces ||--o{ evaluation_sets : has
  evaluation_sets ||--o{ evaluation_cases : has
  evaluation_sets ||--o{ evaluation_runs : runs
  index_configs ||--o{ evaluation_runs : "configuration"
  evaluation_runs ||--o{ evaluation_results : "per case"
  workspaces ||--o{ usage_records : usage
  workspaces ||--o{ audit_events : logs
```

| Table | Key columns | Notes |
|---|---|---|
| users | id, email (unique), full_name, password_hash (argon2), is_active, is_platform_admin | |
| workspaces | id, slug (unique), name, active_index_config_id, retention_days (nullable), daily_token_budget, created_at | |
| memberships | user_id, workspace_id, role | unique (user, workspace); role ∈ admin, editor, reader |
| documents | id, workspace_id, title, access_level, current_version_id, created_by, deleted_at | access_level ∈ `all_members`, `editors_and_admins`, `admins_only` |
| document_versions | id, document_id, workspace_id, version_no, original_filename, mime_type, size_bytes, sha256, storage_key, parser, parser_version, page_count, status, failure_reason, scan_status, uploaded_by, created_at | unique (workspace_id, sha256) among non-deleted versions |
| document_pages | id, version_id, page_number, text (normalised), char_count | backs the source viewer |
| ingestion_jobs | id, workspace_id, version_id, index_config_id, kind (ingest/reindex), status, attempts, lease_until, error, created_at, started_at, finished_at | queue with `SKIP LOCKED` |
| index_configs | id, workspace_id, name, chunk_size_chars, chunk_overlap_chars, chunker_version, embedding_provider, embedding_model, embedding_dim, created_at | immutable once used |
| chunks | id, workspace_id, document_id, version_id, index_config_id, ordinal, page_number, section, char_start, char_end, text, token_estimate, access_level, embedding `vector(512)`, tsv `tsvector` (generated) | HNSW on embedding (cosine); GIN on tsv; btree (workspace_id, index_config_id, access_level); btree (version_id) |
| conversations | id, workspace_id, user_id, title, created_at | private to the user |
| messages | id, conversation_id, role (user/assistant), content, status (answered/insufficient_evidence/refused/error), reason, provider, model, index_config_id, top_k, latency_ms, input_tokens, output_tokens, created_at | |
| citations | id, message_id, chunk_id, version_id, page_number, char_start, char_end, excerpt, claim_index | chunk_id kept (`ON DELETE SET NULL`) so deletion shows "source deleted" |
| retrieval_results | id, message_id, chunk_id, rank, vector_score, keyword_score, fused_score, rerank_score | passages shown next to the answer |
| feedback | id, message_id, user_id, rating (up/down), kind (feedback/report), comment, status (open/reviewed), reviewed_by | |
| evaluation_sets | id, workspace_id, name, version, source_file_sha256, created_at | loaded from a versioned JSON file |
| evaluation_cases | id, set_id, case_key, question, answerable, expected_evidence JSONB, answer_points JSONB, must_not_contain JSONB | evidence = list of {document_title, page, must_contain} |
| evaluation_runs | id, set_id, index_config_id, answer_provider, answer_model, rerank_provider, top_k, git_sha, status, metrics JSONB, started_at, finished_at | |
| evaluation_results | id, run_id, case_id, retrieved JSONB, answer_status, answer_text, citations JSONB, recall_at_k, precision_at_k, citations_valid, citations_total, answer_point_hits, answer_points_total, forbidden_hits JSONB, latency_ms, tokens, human_faithfulness (nullable), reviewed_by | human score filled from the review page |
| usage_records | id, workspace_id, kind (embed/answer/rerank), provider, model, input_tokens, output_tokens, cost_usd (nullable), created_at | cost only when a price is configured |
| audit_events | id, workspace_id, actor_id, action, entity_type, entity_id, details JSONB, created_at | append-only |

The fixed `vector(512)` dimension is a deliberate constraint: the `hash` embedder produces 512 dimensions and Voyage models are called with `output_dimension=512`. Supporting other dimensions would need one column or partial index per dimension; that is listed as a limitation.

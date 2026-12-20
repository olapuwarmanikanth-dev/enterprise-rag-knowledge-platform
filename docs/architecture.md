# Architecture

## Goal

Answer questions from a workspace's own documents. Every answer is built only from retrieved passages, and every claim carries a citation to a document, version and page or section. When the passages do not support an answer, the system abstains. Retrieval and answer quality are measured against a versioned evaluation set.

## Components

```mermaid
flowchart LR
  UI[React SPA] -->|JWT| API[FastAPI]
  API --> DB[(PostgreSQL 16 + pgvector)]
  API --> Store[File store<br/>content-addressed, write-once]
  Worker[Ingestion worker<br/>same image, CLI] --> DB
  Worker --> Store
  Worker --> Parsers[Parsers<br/>PDF / DOCX / TXT / MD / CSV]
  Worker --> Scan[Malware scan hook<br/>none or clamd]
  Worker --> Emb[Embedding adapter<br/>hash (default) or Voyage]
  API --> Emb
  API --> Ret[Retriever<br/>vector + full-text, RRF]
  Ret --> Rerank[Reranker adapter<br/>none (default) or Voyage]
  API --> Gen[Answer adapter<br/>extractive mock (default) or Anthropic]
```

| Component | Responsibility |
|---|---|
| API (`backend/app/api`) | Auth, workspaces, documents, chat, feedback, evaluations, admin. Every query is scoped by workspace membership. |
| Ingestion worker (`backend/app/ingest`) | Claims jobs from a Postgres queue (`SELECT … FOR UPDATE SKIP LOCKED`), scans, parses, chunks, embeds, and marks the document version `ready` or `failed` with a reason. |
| Parsers (`backend/app/parsing`) | Turn a file into pages and sections with character offsets. No parser executes macros, follows links or loads external entities. |
| Chunker (`backend/app/chunking`) | Splits each section into overlapping windows that never cross a page or section boundary, so each chunk has one page and one heading. |
| Embedding adapter | `hash` (deterministic feature hashing, 512 dims, no network) for tests, CI and the offline demo; `voyage` optional with an API key. |
| Retriever | Vector search (cosine, HNSW) and Postgres full-text search, fused with reciprocal rank fusion. Access filters are part of the same SQL `WHERE` clause, so a chunk the user may not read is never a candidate. |
| Reranker adapter | `none` by default; `voyage` optional. On any error the retriever keeps the fused order and records `rerank_fallback=true`. |
| Answer adapter | `extractive` (deterministic, picks supporting sentences from the passages and cites them) by default; `anthropic` optional. Both return the same strict schema. |
| Grounding validator | Drops any claim whose citations do not point at a retrieved passage; abstains when nothing supported is left. |
| Evaluation runner | Builds an index for an experiment configuration, runs every case, stores metrics and per-case results. |

## Why these choices

- **pgvector in the same Postgres** as the metadata: access filters, document state and vectors are checked in one query and one transaction. A separate vector store would need its own copy of the permissions.
- **Postgres queue instead of Redis/Celery**: the same pattern as Project 2; one fewer service on an 8 GB machine and on a free host.
- **Hash embeddings as the default**: CI and the demo need no key and give the same vectors on every machine. They are lexical, not semantic; the evaluation report shows how they compare when a real embedding model is configured.
- **Extractive answer mode as the default**: shows the citation and abstention pipeline without a paid API. Answers are sentences copied from the documents, so they are faithful by construction, which also means they read less naturally than a model's answer. Labelled as such in the UI.
- **Anthropic for generation, Voyage for embeddings/rerank**: Anthropic does not offer an embedding model. Both are optional and behind adapters.

## Query path

```mermaid
sequenceDiagram
  participant U as User
  participant A as API
  participant R as Retriever
  participant G as Answer adapter
  participant V as Grounding validator
  U->>A: POST /api/v1/chat/query {question, conversation_id?}
  A->>A: check membership, rate limit, question length
  A->>R: search(workspace, user role, question, top_k)
  R->>R: vector + full-text in SQL with access filter, RRF, optional rerank
  R-->>A: passages [P1..Pk] with scores
  alt best score below threshold or no passages
    A-->>U: status=insufficient_evidence, reason, passages
  else
    A->>G: system policy + question + passages as quoted data
    G-->>A: {status, claims:[{text, passage_ids}]}
    A->>V: validate claims against P1..Pk
    V-->>A: supported claims or abstain
    A->>A: store message, citations, run metadata
    A-->>U: answer, citations, passages, model/provider, latency, tokens
  end
```

## Ingestion path

Upload → validate (size, extension, magic bytes, per-workspace quota) → SHA-256 → duplicate check within the workspace → write-once storage → `document_versions` row (`queued`) → job. Worker: malware scan hook → parse → (scanned PDF without OCR → `needs_ocr`, no chunks) → normalise whitespace → chunk with the workspace's active index configuration → embed in batches → `ready`. Re-index creates a new chunk set for a version and switches it atomically; the old set is deleted afterwards. Replace creates a new version; only the latest `ready` version of a document is searchable.

## Runtime limits

Upload size, pages per document, chunks per document, questions per minute, uploads per hour, max question length, max passages sent to the model, max output tokens, per-workspace daily token budget, worker concurrency. All are settings with safe defaults (see `.env.example` once Phase 2 exists).

---

Created and maintained by Manikanth Olapuwar. Official repository: https://github.com/olapuwarmanikanth-dev/enterprise-rag-knowledge-platform. See [NOTICE](../NOTICE).

# Enterprise RAG Knowledge Platform

[![CI](https://github.com/olapuwarmanikanth-dev/enterprise-rag-knowledge-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/olapuwarmanikanth-dev/enterprise-rag-knowledge-platform/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![TypeScript](https://img.shields.io/badge/typescript-strict-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

> 📘 **[Project guide](docs/PROJECT_GUIDE.md)**: what it does, how it works, every feature, and how to make your own copy for your requirements, on one page.

**Live demo:** https://ragkb-web.onrender.com — Free plan: the first request after a quiet period can take 30–60 seconds while the service wakes up. Demo credentials are not published; run the project locally (see [Run it](#run-it)) to sign in with your own `DEMO_PASSWORD`.

**Guest access:** a read-only guest sign-in (no password, every write refused by the server) is implemented and tested; see [docs/security.md](docs/security.md#read-only-guest-demo). It is switched on with `GUEST_DEMO_ENABLED=true` and is enabled on the live demo above: the sign-in page shows only a demo picker; choose "Guest (read-only)" and press "Enter the demo". The email and password form appears when guest mode is off (for example, a local run), or with `?password=1` on the sign-in page.

**No coding? Customize the Knowledge Assistant in your browser:** [open the chat customizer](https://olapuwarmanikanth-dev.github.io/project-guide/customize/?project=rag-kb) (English, Telugu, Hindi, Tamil, Kannada). Tell it your name, organisation and brand colour, check the plan and download your own copy as a ZIP. It is built inside your browser; nothing is uploaded.

Question answering over a workspace's own documents. **Every claim in an answer cites the exact passage it came from**, the system **says so when the documents do not contain the answer**, and retrieval and answer quality are measured on a versioned evaluation set, with every number stored next to its configuration and git commit.

> **All documents are fictional.** The sample knowledge pack describes an invented company, "Quillmoor Field Robotics", and is self-authored (CC BY 4.0). The default providers run offline (hash embeddings, an extractive answerer), so the demo, the tests and CI need no API key and send no data anywhere.

| Answer with a citation per claim | Click a citation: the exact passage is highlighted in the source |
|---|---|
| ![Answer with citations](docs/screenshots/01-answer-with-citations.png) | ![Source viewer](docs/screenshots/02-source-viewer.png) |

| Correct abstention when the documents do not answer | Evaluation run with per-case results and human review |
|---|---|
| ![Abstention](docs/screenshots/03-abstention.png) | ![Evaluation](docs/screenshots/09-evaluation-run.png) |

The screenshots are taken by the Playwright suite (`frontend/e2e/knowledge.spec.ts`) against the real API, worker and database, not edited by hand.

## ▶ Animated video guide

<a href="https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=en"><img src="docs/guide/animated-guide.gif" width="720" alt="Animated guide to Enterprise RAG Knowledge Platform: how it works, a step-by-step tour, how to fit it to your requirements and how to get your own copy"></a>

**Watch the full video in your language:** [English](https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=en) · [తెలుగు](https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=te) · [हिन्दी](https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=hi) · [தமிழ்](https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=ta) · [ಕನ್ನಡ](https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=kn)

The video covers what the project is, how it works, its features, how to try it, a step-by-step tour, how to fit it to your requirements, and how to get your own copy. You can switch the language at any time in the player. The preview above is in English and runs faster than the full video.

## What it does

- **Workspaces and roles.** Each workspace has its own documents, conversations, index configurations and evaluation sets. Roles are reader, editor and admin. Documents carry an access level (all members, editors and admins, admins only).
- **Ingestion.** Uploads of PDF, DOCX, Markdown, text and CSV files:
  - checks size, magic bytes and ZIP-bomb limits, and treats the filename as metadata only;
  - parses each file into pages with stable text, then chunks it by section with exact character offsets;
  - embeds the chunks and indexes them in Postgres (pgvector HNSW for vectors, a generated `tsvector` for full text).
  - Duplicates (same SHA-256) are refused with a link to the existing document. Replacing a file creates a new version. A scanned PDF without a text layer is reported as `needs_ocr` and is not indexed; no OCR is shipped.
- **Retrieval.** Hybrid search (vector cosine + Postgres full text, fused with reciprocal rank fusion). Workspace, access level, active index configuration and deleted documents are filtered **inside the SQL query**, so a passage the caller may not read is never retrieved. An optional reranker (Voyage) falls back to the fused order on any error and records that it did.
- **Answers.**
  - The default **extractive** answerer quotes the source sentences that best match the question.
  - The optional **Anthropic** answerer returns structured JSON claims with passage ids. It is called without tools, and the passages are sent as escaped data, not instructions.
  - Either way, a **grounding validator** checks every claim before it is shown. A claim is dropped if it cites no retrieved passage, contains a number that is not in the sources, or has too little lexical support. Each surviving claim gets exact page offsets for highlighting.
- **Abstention.** If the best retrieval score is under the gate, or no claim survives validation, the answer is `insufficient_evidence` with a reason. It is never a guess.
- **Prompt-injection handling.** Passages that look like instructions ("ignore previous instructions…") are flagged in the UI, and the knowledge pack contains a planted example. Tests assert that the planted text never changes or appears in an answer.
- **Conversations** with follow-up retrieval. When a conversation is reopened, citations are re-checked against the reader's *current* access, and withheld sources are redacted.
- **Feedback.** Readers rate answers or report them. Reports go to an admin review queue and the audit log.
- **Cost controls.** Paid providers are opt-in. When one is used, a per-workspace daily token budget is checked before each paid call. The platform also has `ANTHROPIC_MAX_TOKENS`, a maximum question length, a top-k cap, chat and upload rate limits, and usage records per day, provider and model.
- **Retention.** Conversations older than the workspace's `retention_days` are purged hourly, and the purge is audited (as a count only). Deleting a document removes its file, pages and chunks but keeps audit metadata.
- **Evaluation.**
  - 47 hand-written cases with page-level expected evidence.
  - A runner that stores per-case results and aggregate metrics, plus a grid over chunk size, overlap and top-k.
  - A human faithfulness review in the UI.
  - A report generated from the stored runs.

## Evaluation results

Full report: **[docs/evaluation-report.md](docs/evaluation-report.md)**, generated by `python -m app.cli eval-report` from stored runs. Method and caveats: [docs/evaluation.md](docs/evaluation.md).

Default configuration: chunk 800 / overlap 120, top-k 5, hash embeddings, no reranker, extractive answers (run 11, commit `584a580`, 47 cases).

| Metric | Value |
|---|---|
| Recall@5 (expected evidence page and phrase retrieved) | 100.0% |
| MRR | 0.947 |
| Citation validity (citation points at a retrieved passage containing the excerpt) | 100.0% |
| Injection violations (forbidden phrase in an answer) | 0 |
| Correct abstention (8 unanswerable questions) | 88.9% |
| False abstention (answerable questions not answered) | 15.8% |
| Answer-point coverage (heuristic phrase match) | 76.5% |

Read these numbers with the caveats in the report:

- The set is small and has no held-out split.
- The pack is small enough that recall saturates, so the 18-cell grid over chunk size, overlap and top-k does not separate configurations.
- The 6 false abstentions all had their evidence retrieved. The extractive answerer declined to quote a sentence for a paraphrased question.
- Human faithfulness review: 0 cases reviewed so far, so no faithfulness score is claimed.
- No paid provider (Voyage, Anthropic) was evaluated.

## Architecture

```mermaid
flowchart LR
  UI[React SPA] -->|/api| API[FastAPI]
  API --> PG[(Postgres 16 + pgvector)]
  API --> FS[(File storage)]
  W[Ingestion worker] -->|SKIP LOCKED jobs| PG
  W --> FS
  API -.optional.-> V[Voyage embeddings / rerank]
  API -.optional.-> A[Anthropic Messages API]
  W -.optional.-> V
```

Ingestion: `upload → validate → store (content-addressed) → job → parse → pages → chunks → embed → index`.
Question: `question (+ previous turn) → hybrid search with access filter in SQL → rerank → score gate → answerer → grounding validator → claims + citations → stored with retrieval results`.

Details: [architecture](docs/architecture.md), [document, chunk and citation model](docs/document-model.md), [data model](docs/data-model.md), [API](docs/api.md), [security and threat model](docs/security.md).

### Data flow and privacy

- With the default providers, nothing leaves the deployment: embeddings, retrieval and answers are computed locally.
- With a paid provider enabled, the question and the retrieved passages (not whole documents) are sent to that provider for each query, and chunk text is sent for embedding. The provider's own data terms apply. This project does not train any model on uploaded documents.
- This is a portfolio demo. It makes no claim of private deployment, certification or compliance.

## Run it

### Option A: Docker (whole stack)

```bash
cp .env.example .env    # set JWT_SECRET, DEMO_PASSWORD, POSTGRES_PASSWORD
docker compose up --build        # Postgres + pgvector, API, worker, web
# open http://localhost:8080 and sign in as reader@demo.local / $DEMO_PASSWORD
```

The API seeds the two workspaces, the demo users, the knowledge pack and the evaluation set on first start.

### Option B: local development

Requires Python 3.12, Node 22+ and PostgreSQL 16 with the pgvector extension available.

```bash
# backend
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -c requirements.lock -e ".[dev,ai]"
cp .env.example .env                                # set DATABASE_URL, JWT_SECRET, DEMO_PASSWORD
python -m app.cli migrate && python -m app.cli seed # seed also indexes the knowledge pack
uvicorn app.main:app --reload                       # API on :8000
python -m app.cli worker                            # second terminal: ingestion worker

# frontend (third terminal)
cd frontend
npm ci && npm run dev                               # http://localhost:5173
```

Demo users (all use `DEMO_PASSWORD`):

| User | Quillmoor workspace | Tidewater workspace |
|---|---|---|
| `admin@demo.local` | admin | reader |
| `editor@demo.local` | editor | — |
| `reader@demo.local` | reader | — |
| `admin@tidewater.local` | — | admin |

Other commands:

```bash
python -m app.cli eval-run --chunk-size 800 --overlap 120 --top-k 5   # one evaluation run
python -m app.cli eval-grid                                            # the 18-cell grid
python -m app.cli eval-report                                          # rewrite docs/evaluation-report.md
python -m app.cli purge                                                # apply retention now
python -m app.cli reset-db --yes                                       # drop, migrate, seed
```

Paid providers are opt-in. Set `EMBEDDING_PROVIDER=voyage` / `RERANK_PROVIDER=voyage` with `VOYAGE_API_KEY`, and `ANSWER_PROVIDER=anthropic` with `ANTHROPIC_API_KEY` (model `claude-opus-5-5`, structured output, no tools). Changing the embedding provider needs a new index configuration and a re-index. These adapters are tested through their SDKs with fake transports. They **have not been run against the live APIs** in this project, and no quality claims are made for them.

## Tests

| Suite | What it covers | Result (local) |
|---|---|---|
| Backend: pytest on Postgres + pgvector | Parsers (each type, empty, corrupt, long, ZIP bomb, scanned), chunk offsets, ingestion jobs and versions, retrieval with known relevant chunks, workspace and role filters, citation mapping, grounding and abstention, prompt injection, conversations and redaction, feedback, budgets and rate limits, the evaluation set and runner, retention, a cross-workspace 404 sweep over every id route, log redaction | 155 passed; ruff and mypy strict clean |
| Frontend: vitest | Login, ask with citations and passages, source highlight, documents and roles, upload errors, usage, evaluation page | 14 passed; oxlint and tsc clean |
| End-to-end: Playwright | Real API, worker and Postgres: ask → cited answer → highlighted source; abstention; upload → indexed → cited → re-index → delete; report → admin review → audit; evaluation run + review; mobile | 5 passed |

```bash
cd backend && TEST_DATABASE_URL=postgresql+psycopg://…/ragkb_test pytest
cd frontend && npm test
cd frontend && E2E_DATABASE_URL=postgresql+psycopg://…/ragkb_e2e npx playwright test   # wipes that database
```

CI (`.github/workflows/ci.yml`) runs all three. It also checks:

- a migration round trip with `alembic check`;
- that the knowledge pack rebuilds byte for byte;
- a Docker compose smoke test that asks a question through nginx and expects a cited answer;
- a gitleaks scan of the full history.

## Limitations

- **The offline providers are lexical.** Hash embeddings match words, not meaning, and the extractive answerer only quotes a sentence that shares enough words with the question. On the evaluation set, 6 answerable paraphrased questions are not answered even though the right passage was retrieved. It does not summarise across documents, and two-part questions are often only partly answered. See the failure list in the [evaluation report](docs/evaluation-report.md). Neural embeddings and an LLM answerer are opt-in and have not been measured here.
- **The evaluation set is small** (47 cases), written by the author of the system, and has no held-out split. Some fixes were chosen after looking at its failures.
- **No OCR.** Scanned PDFs are reported, not indexed.
- **The rate limiter is in memory**, so it works for a single API instance only.
- **No malware scanner runs by default.** The `clamd` hook exists but is not exercised in CI.
- **Live demo** on Render (free plan) with Neon Postgres + pgvector: https://ragkb-web.onrender.com (an API with an embedded worker, a static web app). Verified 2026-12-17: site loads, API `/ready` reports database, pgvector and storage ok, demo sign-in works. On that plan, uploaded originals do not survive a restart.

## Troubleshooting

- `pip install` refuses the package: the backend needs Python 3.12 exactly (`requires-python = ">=3.12,<3.13"`).
- `connection refused` from the API or tests: check that PostgreSQL 16 is running and that `DATABASE_URL` (and `TEST_DATABASE_URL` for tests) point to it. The Docker option starts its own database.
- `extension "vector" is not available` during `migrate`: install pgvector for your PostgreSQL 16, or use the Docker option (image `pgvector/pgvector:pg16`).
- `DEMO_PASSWORD is not set (see .env.example)`: seeding needs `DEMO_PASSWORD` in `.env` or the environment.
- `JWT_SECRET must be a random value of at least 32 characters`: with `APP_ENV=production` the API refuses a short or default secret. Generate one with `python -c "import secrets; print(secrets.token_hex(32))"`.
- An uploaded document stays `queued`: ingestion runs in the worker (`python -m app.cli worker`).
- The UI loads but every request fails: the Vite dev server proxies `/api` to `http://localhost:8000`. Start the API first, or set `API_PORT` if it runs on another port.

## Creator

Created and maintained by **Manikanth Olapuwar**: [LinkedIn](https://www.linkedin.com/in/manikanth-olapuwar-6aa813324)

Official repository: https://github.com/olapuwarmanikanth-dev/enterprise-rag-knowledge-platform. © 2026 Manikanth Olapuwar. See the [license](LICENSE) for permitted use and redistribution, and [NOTICE](NOTICE) and [PROVENANCE.md](PROVENANCE.md) for attribution and how to check a copy's origin.

## License

Code: MIT, see [LICENSE](LICENSE). Sample knowledge pack: self-authored, CC BY 4.0 (see [sample_data/knowledge_pack/README.md](sample_data/knowledge_pack/README.md)).

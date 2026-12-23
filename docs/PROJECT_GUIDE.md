# Enterprise RAG Knowledge Platform: project guide

One page for anyone, technical or not: **what it does, how it works, every feature, and how to make your own copy for your requirements.** The technical details are in the [README](https://github.com/olapuwarmanikanth-dev/enterprise-rag-knowledge-platform#readme).

## In one minute

An AI assistant that answers questions from an organisation's own documents and cites the exact passage for every claim. When the documents do not contain the answer, it says so instead of guessing.

**Who it is for:** Teams with policies, manuals, contracts or procedures that staff keep searching through.

## How it works

1. An editor uploads documents (PDF, DOCX, Markdown, text, CSV). Each file is checked, split into pages and sections, and indexed.
2. A user asks a question in plain language.
3. Hybrid search finds the best passages (meaning + keywords), only among documents that user is allowed to read.
4. The answer is built from those passages. Every claim is checked against its source; claims without support are dropped.
5. The user clicks a citation and sees the exact passage highlighted in the original page. If nothing supports an answer, the reply is "insufficient evidence" with the reason.

## All features

| Feature | What it means |
|---|---|
| Workspaces and roles | separate documents per workspace; reader, editor, admin; per-document access levels |
| Ingestion | PDF, DOCX, MD, TXT, CSV; file checks; duplicates refused; new versions on replace |
| Search | vector + full-text, access filtered inside the database query; optional reranker |
| Answers | extractive by default (no key needed) or an optional AI model; every claim validated and cited |
| Abstention | "insufficient evidence" instead of a guess |
| Prompt-injection handling | suspicious passages are flagged; tests prove planted instructions never change an answer |
| Conversations | follow-up questions; citations re-checked against current access |
| Feedback | ratings and reports go to an admin review queue |
| Cost controls | daily token budget, limits, rate limits, usage records |
| Retention | old conversations purged automatically, audited |
| Evaluation | 47 hand-written test questions, a settings grid, human review, generated report |
| Guest demo | read-only guest sign-in on the live demo |

## Try it

- **Live demo:** https://ragkb-web.onrender.com (free hosting: the first visit after a quiet period can take 30–60 seconds). Choose **Guest (read-only)** on the sign-in page; no password needed.
- **Animated video guide:** [English](https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=en) · [తెలుగు](https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=te) · [हिन्दी](https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=hi) · [தமிழ்](https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=ta) · [ಕನ್ನಡ](https://olapuwarmanikanth-dev.github.io/project-guide/?p=rag&lang=kn)
- **Run it yourself:** follow [the README](https://github.com/olapuwarmanikanth-dev/enterprise-rag-knowledge-platform#run-it). All sample data is fictional.

## Make your own copy for your requirements

### Option 1: no coding (about 5 minutes)

Open the [chat customizer for this app](https://olapuwarmanikanth-dev.github.io/project-guide/customize/?project=rag-kb) and describe what you need in English, Telugu, Hindi, Tamil or Kannada. It shows the plan, then builds your copy in your browser and downloads it as a ZIP. Nothing is uploaded.

It can change:

- the product name in the title, header, sign-in page and API
- the organisation name in the demo data
- the accent colours (checked for readable contrast)

### Option 2: with a developer (bigger changes)

1. Fork or clone https://github.com/olapuwarmanikanth-dev/enterprise-rag-knowledge-platform.
2. Run it locally ([README](https://github.com/olapuwarmanikanth-dev/enterprise-rag-knowledge-platform#run-it)) and run its tests, so you know the starting point works.
3. Change what you need:

| Requirement | Where |
|---|---|
| Use your own documents | upload them in the app as an editor; set each document's access level |
| Choose AI providers | settings in `backend/.env.example` (embeddings, reranking, answers); the default needs no key |
| Measure quality on your questions | write an evaluation set like the one in `eval/`, see [docs/evaluation.md](evaluation.md) |
| Understand the design | [docs/architecture.md](architecture.md), [docs/security.md](security.md) |

4. Run the tests again before you use your copy.

**Before you use real data:** the demo uses only fictional data. Put real personal or company data in it only after your own security, privacy and legal checks.

## Licence

MIT: you may copy, change and use it, including commercially, as long as you keep the copyright and licence notice. See [LICENSE](../LICENSE).

Created and maintained by **Manikanth Olapuwar**: [LinkedIn](https://www.linkedin.com/in/manikanth-olapuwar-6aa813324) · [all projects](https://github.com/olapuwarmanikanth-dev)

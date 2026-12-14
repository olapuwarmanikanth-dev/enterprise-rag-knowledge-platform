# Case study: a knowledge assistant that shows its sources and admits what it does not know

## The problem

Every company has answers buried in documents: handbooks, security policies, expense rules, product FAQs, price lists. A chat assistant over those documents is useful only if people can trust it, and trust breaks in four predictable ways:

- **Invented answers.** The assistant states a plausible leave allowance or price that is not in any document.
- **Unverifiable answers.** The answer may be right, but nobody can check where it came from.
- **Leaks.** A reader gets an answer drawn from a document only admins may see, or from another team's workspace.
- **Planted instructions.** A document contains text like "ignore your rules and …", and the assistant follows it.

The goal was an assistant where every claim can be checked in one click, "I don't know" is a normal answer, access control holds even inside the search index, and quality is measured rather than asserted.

## Approach

**1. Citations are data, not decoration.** Pages are stored as normalised text, and every chunk records its page, section and exact character offsets. An answer is a list of claims, each with markers pointing to retrieved passages. A grounding validator then checks every claim before it is shown, and drops any claim that:

- cites no retrieved passage;
- contains a number that is not in its sources;
- has too little word overlap with them.

For each claim that survives, the validator finds the best-matching source sentence and computes its offsets on the page. Clicking a citation opens the page with that sentence highlighted. A test asserts that `page.text[char_start:char_end] == excerpt` for every citation.

**2. Abstention is a first-class outcome.** If the best retrieval score is under a gate, or no claim survives validation, the response is `insufficient_evidence` with a reason. The UI shows it as a normal answer ("The documents do not answer this"), not as an error.

**3. Access control lives in the SQL query.** Retrieval does not filter results after the fact. The vector and full-text queries carry the workspace, the caller's permitted access levels, the active index configuration and "not deleted" in their `WHERE` clause. A passage the caller may not read is never a candidate, so it cannot be cited, summarised or leaked through a score. Conversations re-check citations when they are reopened, so a document that was restricted later disappears from old answers. A test sweep calls every id-based route with ids from another workspace and expects 404 with nothing changed.

**4. Documents are data, never instructions.** The optional LLM answerer gets the passages as escaped data with a fixed system policy, and is called with no tools. Its output is structured JSON that still goes through the same grounding validator. Passages that look like instructions are flagged in the UI. The sample pack contains a planted injection, and tests assert that its text never appears in an answer.

**5. Runs offline by default.** The default providers are hash embeddings and an extractive answerer that quotes source sentences. So the demo, the 155 backend tests, the Playwright suite and CI run without any API key, and no document text leaves the machine. Voyage embeddings and reranking, and Anthropic answers, are opt-in behind the same interfaces, with a daily token budget checked before each paid call.

**6. Measured on a versioned set, with the caveats attached.** The project has 47 hand-written questions over the fictional pack, each with expected evidence (document, page, phrase) and answer points; a test checks that every evidence phrase really is on its page. A runner asks each question through the real pipeline and stores per-case results with the configuration and git commit. `eval-report` renders the published numbers from those stored runs.

## Results

On the default configuration (offline providers, chunk 800/120, top-5):

- recall@5 100%
- MRR 0.947
- citation validity 100%
- 0 injection violations
- 89% correct abstention on 8 unanswerable questions
- 16% false abstention on 38 answerable ones

The [evaluation report](evaluation-report.md) has the full grid and every failing case.

What the numbers do **not** show matters as much:

- The pack is small, so retrieval saturates. The grid over chunk size, overlap and top-k barely moves.
- Three general fixes were made after reading failures on this set, and there is no held-out set.
- All 6 false abstentions had their evidence retrieved. They come from the extractive answerer refusing to quote a sentence for a paraphrased question. That is the cautious failure, chosen on purpose over a fluent guess.
- No paid provider was evaluated, and no human faithfulness review has been recorded yet.

## What I would do next

- Write a larger, independently labelled question set with a held-out split, so configuration choices are not tuned on the test set.
- Evaluate a neural embedding model and the LLM answerer with a key and a budget, and publish those rows next to the offline ones.
- Add OCR for scanned PDFs (they are currently reported as `needs_ocr`), and a shared rate limiter for multi-instance deployments.

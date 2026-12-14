# Document, Chunk and Citation Model

## Supported files

| Type | Extensions | Magic check | Parser | "Page" means |
|---|---|---|---|---|
| PDF | .pdf | `%PDF-` | pypdf (text layer only) | physical page, 1-based |
| Word | .docx | ZIP with `word/document.xml` | python-docx | logical page 1; sections come from Heading 1–3 styles |
| Text | .txt | valid UTF-8, no NUL bytes | built-in | logical page 1 |
| Markdown | .md | valid UTF-8, no NUL bytes | built-in (ATX headings `#`–`###`) | logical page 1; sections from headings |
| CSV | .csv | valid UTF-8, parses as CSV | built-in `csv` | logical page = 50 data rows; each row is rendered `header: value; …` |

DOCX has no reliable page numbers without a layout engine, so the citation for DOCX, TXT and MD names the section heading and character offsets instead of a printed page. The UI says "section", not "page", for these.

Rejected with a clear reason: unknown extension, extension/content mismatch, empty file, file over the size limit, encrypted PDF, corrupt PDF/DOCX, DOCX with more than the configured number of ZIP entries or an uncompressed size over the limit (zip-bomb guard), non-UTF-8 text.

**Scanned PDFs**: if more than half of the pages have fewer than 20 extractable characters, the version is marked `needs_ocr` and the UI says that the file looks scanned and that OCR is not configured. Nothing is indexed. OCR is a separate adapter setting (`OCR_PROVIDER=none` by default); see the traceability matrix for its status.

## Normalisation

Unicode NFC, `\r\n` → `\n`, runs of spaces/tabs → one space, three or more newlines → two, trailing spaces stripped. Offsets in chunks refer to the normalised text of the page, which is stored so the source viewer can highlight the exact span.

## Versions and checksums

- `documents`: one logical document in a workspace (title, access level).
- `document_versions`: one uploaded file. Stores original filename, MIME type, size, SHA-256, storage key, parser name and version, page count, status (`queued`, `processing`, `ready`, `needs_ocr`, `failed`, `superseded`, `deleted`) and a failure reason.
- Uploading a file whose SHA-256 already exists in the same workspace returns `409` with the existing document id (no second copy, no second index).
- Replace = new version of the same document; the previous version becomes `superseded` once the new one is `ready`.

## Chunking

Configured per **index configuration** (`chunk_size_chars`, `chunk_overlap_chars`, `embedding_provider`, `embedding_model`, `embedding_dim`, `chunker_version`). A workspace has one active index configuration; evaluation experiments create others.

Algorithm (`chunker_version = "sections-v1"`):
1. Walk pages; inside a page, split at section headings.
2. Inside a section, cut windows of `chunk_size_chars`, moving the cut back to the last sentence end or whitespace within the final 20 % of the window.
3. The next window starts `chunk_overlap_chars` before the previous cut.
4. A chunk never crosses a page or section boundary.

Each chunk stores: document id, version id, index config id, ordinal, page number, section heading (nullable), `char_start`, `char_end` (in the normalised page text), text, token estimate, the document's access level (denormalised for the filter), workspace id, embedding vector, and a generated `tsvector`.

## Citations

A citation stored with an answer references `chunk_id`, `document_version_id`, `page_number`, `char_start`, `char_end` and a quoted excerpt (≤ 300 chars). The validator rejects a citation if the chunk was not among the passages retrieved for that question. Because chunks of superseded versions are kept until deletion, an old answer's citation still opens the exact source it used; if the document has been deleted the citation shows "source deleted".

Source link format in the UI: `/documents/{document_id}/versions/{version_id}/pages/{page}?start={char_start}&end={char_end}`.

# Security Model and Threat Model

## Roles

| Action | reader | editor | admin | platform admin |
|---|---|---|---|---|
| Ask questions, see own conversations, give feedback | ✓ | ✓ | ✓ | — (needs membership) |
| See documents with access level `all_members` | ✓ | ✓ | ✓ | |
| See `editors_and_admins` documents | | ✓ | ✓ | |
| See `admins_only` documents | | | ✓ | |
| Upload, replace, re-index, delete documents | | ✓ | ✓ | |
| Manage members, retention, index configs, evaluations, feedback review, audit log | | | ✓ | |
| Create workspaces | | | | ✓ |

"See" covers every path: document list, page viewer, retrieval candidates, citations and evaluation results. The same visibility rule is used by all of them (one SQL helper).

## Threats and mitigations

| # | Threat | Mitigation | Test (added in the phase that builds it) |
|---|---|---|---|
| T1 | Cross-workspace leakage through retrieval | Workspace id and allowed access levels are in the `WHERE` clause of the vector and full-text queries, not filtered afterwards; ids from other workspaces return 404 | cross-tenant sweep over every endpoint; retrieval test with identical text in two workspaces |
| T2 | Role leakage inside a workspace (`admins_only` doc in a reader's answer) | Same filter by role; citations re-checked when a conversation is reopened after a role change | retrieval + citation tests per role |
| T3 | Prompt injection in a document ("ignore previous instructions…", fake system tags, requests to reveal other documents) | No tools in the answer path; passages are sent as quoted data inside delimiters with ids; system policy says document text is data; output is a strict schema; claims must cite retrieved passages; answer text is rendered as plain text, never HTML | injection fixture documents; tests assert no policy change, no foreign content, no markup execution |
| T4 | Hallucinated answers | Score threshold before generation; grounding validator drops uncited claims; abstain if none left | hallucination-guard tests with unanswerable questions |
| T5 | Malicious uploads (zip bomb, XXE, huge PDF, polyglot) | Size limit, magic-byte check, ZIP entry count and uncompressed-size caps, python-docx uses lxml with entity resolution off, page and chunk caps, parsing in the worker with a time limit, malware scan hook | parser tests with crafted files |
| T6 | Path traversal or file disclosure | Storage keys are SHA-256 based; original filenames are metadata only; files are served only as extracted text, never raw | storage and API tests |
| T7 | Secret leakage | Keys only from environment; never returned or logged; logs redact `Authorization`, keys and question text by default (`LOG_CONTENT=false`) | `tests/test_security.py` log tests |
| T8 | Cost abuse | Rate limits on chat and upload, max question length, max passages, max output tokens, per-workspace daily token budget checked before each model call | limit tests |
| T9 | Brute-force login | Login rate limit, generic error message, argon2 | auth tests |
| T10 | Stored XSS through filenames, titles or document text | React escaping only; no `dangerouslySetInnerHTML`; CSP header | frontend test + header test |
| T11 | Data retention | Per-workspace `retention_days` purge for conversations; document delete removes file, pages and chunks, keeps audit metadata | `tests/test_evaluation.py::test_retention_purges_only_expired_conversations` |
| T12 | Training on customer data / misleading claims | The app does not train any model. README states which providers receive which data when configured, and does not claim a private deployment | documentation |

## Out of scope for v1

SSO, per-document ACL lists (access is by role level), encryption at rest beyond the host's disk encryption, a real malware engine (the hook supports clamd but it is not part of CI).

## Client address for rate limits

Rate limits (sign-in, uploads) are counted per client address. A client can send any
`X-Forwarded-For` header, and Render's proxy appends to that header instead of replacing it, so
the left-most entries are chosen by the client. The address is therefore taken from the right:
with `TRUSTED_PROXY_HOPS=n`, it is the n-th entry from the right, the one written by the
outermost proxy we trust (`app/core/client_ip.py`). With `0`, the default, the header is ignored and the TCP
peer is used. A header that is too short or holds something that is not an IP address puts the
request in one shared bucket, so forged values never earn a fresh limit. Tests:
`tests/test_guest_and_client_ip.py` (forged, multiple, malformed and IPv6 values; repeated failed sign-ins).

Deployment dependency: **the hop count on Render is not verified.** Render does not document
how many entries its edge (Cloudflare, then Render's load balancer) appends to
`X-Forwarded-For`. One unofficial test observed two appended entries after the client, which
would mean `3`. `render.yaml` sets `2` as the fail-safe lower bound until a header check on the
deployed service settles it. If the true count is higher, clients behind the same Cloudflare
edge share one bucket, but forged headers still cannot reset the limit. A value higher than the
true count would let forged headers through again, so never raise it without the check. The
check: deploy a header echo, read the real `X-Forwarded-For`, set the count, then send failed
sign-ins with a different forged `X-Forwarded-For` each time and confirm they are still refused
with 429, and that two different networks are limited separately.

## Read-only guest demo

`GUEST_DEMO_ENABLED=true` replaces the sign-in form with a demo picker ("Guest (read-only)", then "Enter the demo"; other roles are listed but locked, and `?password=1` still shows the password form). It signs the
visitor in, without a password, as the existing `reader@demo.local` account. The server refuses it unless
that account is a reader in every workspace and not a platform admin, and the token carries a `guest` claim. For a guest token the
auth dependency refuses every method other than GET, HEAD and OPTIONS with 403. The one exception is `POST /api/v1/chat/query`: a guest question is answered and then rolled back, so no conversation, message, citation or usage row is stored and guests never see each other's questions (the response uses id 0). Guest questions are limited per client address,
before any route runs, so the limit does not depend on hidden buttons. Turning guest mode off,
or pointing `GUEST_DEMO_EMAIL` at another account, invalidates guest tokens at once. Guest
sign-ins are limited to 20 per minute per client. Admin-only reads stay closed through the
role. Off by default; the sample data it shows is synthetic.

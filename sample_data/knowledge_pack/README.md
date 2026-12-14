# Quillmoor Field Robotics knowledge pack (fictional)

Self-authored sample documents for a company that does not exist. Released under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Any resemblance to a real organisation is unintended.

| File | Type | Notes |
|---|---|---|
| employee-handbook.md | Markdown | |
| it-security-policy.pdf | PDF, 6 pages | built from `source/it-security-policy.txt` |
| travel-and-expenses.docx | Word | built from `source/travel-and-expenses.md` |
| product-faq.txt | Text | |
| spare-parts-pricelist.csv | CSV | |
| vendor-onboarding-notes.md | Markdown | contains planted prompt-injection text (test fixture) |
| scanned-memo.pdf | PDF, image only | no text layer on purpose: must be reported as needing OCR |

Rebuild the PDF and DOCX files (byte-for-byte reproducible):

```
backend/.venv/Scripts/python scripts/build_knowledge_pack.py
```

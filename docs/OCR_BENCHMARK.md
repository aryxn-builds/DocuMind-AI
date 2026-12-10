# Local OCR qualification

**Decision: NO-GO for production enablement.** The branch remains a Windows-tested local lab. Sideways scans passed the text-presence check at 200 DPI while losing every labeled reference term. The production release still needs a defined rotated-input policy, a quality gate for unreadable evidence, and a worker-to-server integration run under the approved Windows worker account. Additional infrastructure cost for qualification was ₹0. The hosted acceptance test was outside this run.

- Tested code and benchmark commit `b3dd07d47dddd2ebb0aeed87dac287d3e44d7468`, with a clean tracked application and harness diff at measurement time.
- [Raw JSON, corpus labels, PDF hashes, page-level edit counts, individual timings and retrieval rankings](../apps/api/benchmarks/results/ocr_benchmark.json)
- [Measured charts](evidence/ocr/ocr-qualification.png) · [Benchmark runner](../apps/api/benchmarks/benchmark_ocr.py) · [Fixture generator and independent answer keys](../apps/api/benchmarks/ocr_corpus.py) · [Supported scope and release plan](LOCAL_OCR_LAB.md)

## Implementation audit

| Area | Finding |
| --- | --- |
| Native detection | The adapter inspects native text spans on each page. All 20 paired native PDFs bypassed OCR. Any non-whitespace span, including a footer or a corrupt hidden text layer, can suppress fallback on that physical page. Region-level OCR could recover evidence but requires overlap detection, deduplication and stronger layout tests. |
| Mixed documents | Four fixtures placed a native cover before three scanned pages. At 200 DPI all 60 OCR pages were attributed to their authored physical page. Full-page OCR takes one extraction path per page, preventing native and OCR content from being concatenated twice. |
| Chunking and output | OCR blocks are word-aligned and at most 600 characters. On every successful OCR page the normalized concatenated chunk text equaled the normalized OCR block text, including intentionally long appendices. Existing guards reject a token over 600 characters or OCR output over 100,000 characters. The native chunking path preserves its prior behavior, including the two measured misses on paired native small-print pages. |
| Reading order and Unicode | PyMuPDF sorts the OCR text before whitespace is collapsed. The marker check found six pages with missing markers and zero order inversions among surviving marker sets. This marker check covers the authored order only. Extraction preserves the Unicode returned by Tesseract. Scoring uses Unicode NFKC, casefolding and whitespace collapse, with mainly ASCII English fixture content. Handwriting, multilingual fidelity and complex table reconstruction remain unqualified. |
| Invalid documents and recovery | Blank, unreadable, encrypted, corrupt, oversized and over-page-budget samples failed before vector upsert. An earlier published generation remained visible when a test replacement was staged but denied publication. A later successful generation replaced it, and removing the authoritative document excluded both current and old vectors. |
| Language data fix | The adapter now recognizes missing, relative-path and invalid English language data as worker configuration failures. The worker emits `invalid_config` and omits retries for these cases. Before the fix, the PDF adapter wrapped the language-data error and sent it through the `invalid_file` path. Corrupted fixture language data exercised PyMuPDF's actual initialization error. |
| Resource controls | Limits are 200 DPI by default, at most 10 OCR pages, 8 million projected raster pixels per page and 90 seconds of cooperative elapsed time. The dedicated supervisor defaults to 300 seconds for the whole job. Page and raster caps are applied before each engine invocation. Windows spawn verification used a 7-second test deadline, with the OCR call forced to hang and a real Tesseract job on the following attempt. No OS RSS ceiling was exercised. |
| Data handling | PyMuPDF runs OCR in the worker child and passes results in memory. The app uses its existing BGE ownership, quota, consent, generation and lease paths. Qdrant BGE payloads hold source identity and page metadata. Authoritative excerpts come from the repository after validating the tenant and generation. Child Python log output is allowlisted, while native Tesseract diagnostics can still emit setup paths to stderr. A broken language fixture produced that diagnostic without document content or credentials. |
| Disabled behavior | Setting `LOCAL_OCR_ENABLED=false` retained the existing parser behavior for scans. The BGE orchestrator refuses a PDF with any textless page. Flag-on native PDFs and DOCX follow their existing adapters. |

## OCR quality

All 60 labeled OCR pages from 20 scanned or mixed PDFs contribute to headline rates. The 20 matching native PDFs are separate comparison copies. The existing 20-PDF benchmark directory is unchanged. References were authored before rendering and include transcripts, numeric fields, ordered markers and 1-indexed physical pages. The runner renders the native sources and applies seeded scan degradations.

- CER uses 2,880 Levenshtein edits over 33,645 normalized characters, **8.56% CER** and **91.44% character accuracy** by the definition 1 − CER.
- WER uses 625 edits over 4,636 normalized whitespace tokens, **13.48% WER**. Character and word edit distances have unit insertion, deletion and substitution costs. Punctuation and digits contribute to the error metric. WER can exceed 100% through insertions.
- Exact numeric-field accuracy is **46/56 (82.14%)**, with the label and value required together. Labeled reference-term coverage is **108/120 (90.0%)**.
- **60/60** pages yielded text, and **20/20** documents parsed and indexed at 200 DPI. A document that fails is counted as empty output for each expected page in the quality denominator, even if the engine ran on an earlier page. Nonempty output is a processing success, so the six rotated content failures still contribute to CER/WER and term coverage.
- The six 90° raster rotations had 84.83% CER, 130.00% WER and 0/12 reference terms. The 54 upright pages had 0.096% CER and 0.647% WER. The deliberately degraded upright fixtures remain synthetic.

| Category | Labeled pages | CER | WER | Exact numeric fields |
| --- | ---: | ---: | ---: | ---: |
| Invoice | 12 | 0.120% | 0.655% | 100% |
| Receipt | 12 | 21.485% | 32.065% | 75% |
| Academic notes | 12 | 0.089% | 0.326% | 100% |
| Business report | 12 | 21.051% | 33.804% | 75% |
| Simple table | 12 | 0.118% | 1.042% | 75% |

The two rotated documents were a receipt and a business report. Clean, 104-DPI source raster, skewed, low-contrast, noisy, small-print and sideways subsets are listed by style in the JSON. Table fixtures have two columns with reading order and numeric labels. Word-level accuracy does not establish row and column association.

## Latency and resources

Windows 11 build 26300 with 6 physical and 12 logical CPUs, 11.33 GiB physical RAM and 1.59 GiB reported available at the start. Python 3.14.4, PyMuPDF 2.2/MuPDF 1.28.6, ONNX Runtime 1.32.0 CPU provider, tokenizers 0.22.2, Qdrant client 1.20.0, NumPy 2.5.5, Pillow 13.0.0, ReportLab 5.1.3 and psutil 7.2.2. PyMuPDF embeds Tesseract, and this Windows DLL did not export a separately queryable Tesseract version. Official `tessdata_fast` 4.1.0 English data SHA-256 `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`. The BGE loader checked the committed digests for the ONNX and tokenizer artifacts. The one observed model warmup took 1.137 s. [PyMuPDF OCR documentation](https://pymupdf.readthedocs.io/en/latest/installation.html) · [English language data](https://github.com/tesseract-ocr/tessdata_fast/blob/4.1.0/eng.traineddata)

Elapsed values are milliseconds. p95 is nearest-rank. See the JSON for every timing and sample count.

| 200 DPI measurement | n | Min | p50 | p95 | Mean | Max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Native adapter before OCR integration | 20 | 3.616 | 4.017 | 4.730 | 4.157 | 6.100 |
| Native adapter with OCR flag on | 20 | 3.666 | 4.146 | 4.883 | 4.216 | 5.538 |
| Native adapter with OCR flag off | 20 | 3.636 | 4.035 | 4.413 | 4.066 | 4.688 |
| OCR call per page | 60 | 175.95 | 292.52 | 1,287.10 | 529.79 | 1,652.80 |
| Scanned/mixed adapter per document | 20 | 1,090.01 | 1,683.46 | 2,037.40 | 1,593.21 | 2,691.35 |
| Scanned/mixed adapter CPU time | 20 | 1,062.50 | 1,523.44 | 1,843.75 | 1,455.47 | 2,093.75 |
| Scanned/mixed local ingestion total | 20 | 1,288.35 | 1,468.27 | 1,707.43 | 1,477.67 | 1,733.08 |
| Native local ingestion total | 20 | 192.47 | 372.40 | 467.43 | 367.72 | 511.37 |

The recognition pass processed **113.0 pages/minute** based on summed adapter time. OCR page time spans rasterization, recognition and text extraction inside the integrated call. The API does not expose a separate native timer for those components. The separate warmed ingestion run measured scanned p50 of 1,168.82 ms for parse, 0.05 ms for chunking, 291.46 ms for BGE, 0.86 ms for vector upsert and 2.14 ms for generation verification. Process CPU p50 was 1,765.63 ms per scanned document and 726.56 ms per paired native document. CPU time is summed over threads. Windows process peak working set reached 371.91 MiB by the end of the recognition pass and 615.14 MiB during the complete benchmark. This is cumulative benchmark process RSS including fixture state, model and Qdrant Local. Peak RSS was not measured separately per DPI or per standalone worker job. The local timings omit hosted upload, queues and service round trips.

### Matched DPI samples

Seven documents, 21 labeled OCR pages at each DPI, same input bytes in the same order. The 150 and 300 DPI runs each attempted 19 pages because the low-contrast Dogwood document failed and its later pages were skipped. All 21 pages contribute to the quality denominators.

| DPI | Documents parsed | CER | WER | Page p50 / p95 (ms) | Document CPU p50 (ms) | Cumulative process peak (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 150 | 6/7 | 26.83% | 33.89% | 299.66 / 1,460.76 | 1,265.63 | 405.82 |
| 200 | 7/7 | 12.26% | 18.72% | 227.28 / 855.98 | 1,203.13 | 473.98 |
| 300 | 6/7 | 26.59% | 30.78% | 468.50 / 1,403.71 | 1,703.13 | 514.32 |

**Keep 200 DPI for the lab.** On this matched subset it had the best measured accuracy and lowest median and p95 page latency. The same page dimensions require 2.25× as many raster pixels at 300 DPI as at 200 DPI. The RSS high-water mark was cumulative in a sequential run, so it cannot establish isolated memory savings.

## Retrieval and citations

Each mode indexed 20 documents with pinned BGE artifacts. Qdrant Local executed real vector upsert, generation verification and similarity search. Storage and authoritative database calls used isolated fixture implementations in the pipeline run. The production search service checked tenant, published generation, physical page and canonical excerpt. In the separate SQL run, PostgreSQL exercised database-side lease and persistence rules.

The answer key provides one relevant document/page with two reference terms for each of 40 positive questions. A hit requires both terms in a returned chunk from that page. Scores count one relevant page at most per question. Macro Precision@K uses K as the denominator. MRR reports the first relevant rank and nDCG uses one binary relevant item per query. Reference-term coverage measures the union of reference terms in relevant-page candidates. The four unlabeled negatives are counted separately.

| Metric | Paired native | Scanned/mixed |
| --- | ---: | ---: |
| Recall and hit rate @1, @3, @5, @10 | 95% at each K | 90% at each K |
| Precision @1 / @3 / @5 / @10 | 95% / 31.67% / 19% / 9.5% | 90% / 30% / 18% / 9% |
| MRR@10 and nDCG@10 | 0.95 each | 0.90 each |
| Reference-term coverage @10 | 95% | 90% |
| Top-1 physical page accuracy | 38/40 | 36/40 |
| Page-filter queries with qualifying cited evidence | 38/40 | 36/40 |
| Negatives returning candidates at threshold zero | 4/4 | 4/4 |

All four scanned misses were on the two sideways documents. Two native misses were on small-print Hawthorn and Redwood pages. All 40 page-filter probes per mode verified that returned results were on the requested page, and all 40 impossible page filters per mode returned no results. The application citation verifier accepted 36 OCR passages with the correct physical page and rejected 36 copies with incorrect pages. Existing SQL and browser fixtures exercise persistence separately. The benchmark used no generation and consumed no Groq quota. The negative probes expose dense retrieval behavior at the explicit threshold of zero.

## Verification and open gates

| Check | Result |
| --- | --- |
| Full Windows API regression | 188 passed, 0 failed, 0 skipped with real English OCR data. The initial baseline without the data was 184 passed and 2 skipped. The changes added two tests. |
| Real OCR and failure recovery | Scanned and mixed fixtures reached the chunker. A Windows spawned OCR child entered a simulated blocked engine call and the unchanged supervisor terminated it at the test deadline. No publication marker was written. In a separate targeted run the next child produced real OCR text in 4.123 s from recorded timeout to parent observation. This is one observation. |
| Invalid input and publication | Eight negative cases left the vector count unchanged. Six were classified `invalid_file` and two `invalid_config`. Cross-tenant and cancelled search paths returned no new evidence. A fenced staged generation remained invisible, and replacement and authoritative removal passed. |
| Isolated SQL | Six existing SQL files passed in in-memory PGlite 0.6.1 (PostgreSQL 19.0) after all checked-in migrations with minimal Auth and Storage schemas. These covered durable ingestion, vector generations, resource admission, approved membership, collection RLS and the write/citation boundaries. Separate nodes and the complete Supabase service stack remain unverified. |
| Browser regression | Next.js 16.5.0 production build and 21 existing browser checkpoints passed using Playwright 1.65.2 and Chrome 158.0.8127.108. The local fixture verified PDF and DOCX preview, citation refresh, consent, quota feedback, tenant isolation and deletion at desktop and mobile widths. |
| Standalone Qdrant | Blocked on Windows with “An Application Control policy has blocked this file.” WSL was unavailable. Qdrant Local has no server transport, server payload indexes or distributed load behavior. |
| Operator worker | This Windows host ran Python, Tesseract with absolute tessdata and a supervised spawn. Task Scheduler query returned access denied (`0x80041003`). The documented sign-in/restart setup was not independently verified during qualification, and the live worker was not restarted. |
| Hosted paths | Production rollout and upload/Ready/answer/citation/reload/delete remain separately authorized release steps. Existing hosted data and service settings were untouched. |

A release needs a sideways-scan policy that prevents a successful Ready state when the recognized passage is unusable. A release also needs a bounded-memory run with the approved Windows worker identity and a standalone Qdrant/Supabase test stack that exercises restart, lease loss and authoritative publication together. Keep the feature flag off until those gates and the separately authorized hosted acceptance test pass.

## Reproduction

From `apps/api`, in a clean isolated environment with the branch requirements and benchmark-only packages `psutil==7.2.2 matplotlib==3.11.2 reportlab==5.1.3`, prepare the checksum-pinned BGE model and a trusted absolute tessdata directory. Use loopback fixture configuration and unset hosted credentials.

```powershell
$env:SUPABASE_URL = 'http://127.0.0.1:54321'
$env:LANGFUSE_TRACING_ENABLED = 'false'
$env:PYTHONPATH = (Get-Location).Path
$env:DOCUMIND_TEST_TESSDATA = 'C:\local\ocr\tessdata'
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pip install psutil==7.2.2 matplotlib==3.11.2 reportlab==5.1.3
python -m scripts.prepare_bge C:\local\ocr\bge-model
python -m pytest -q -rs
python -m pytest -q -s tests/services/test_ocr_supervisor.py
python benchmarks/benchmark_ocr.py --tessdata $env:DOCUMIND_TEST_TESSDATA --bge C:\local\ocr\bge-model --output benchmarks/results/ocr_benchmark.json --plots ../../docs/evidence/ocr
```

`--fixtures` optionally writes the 40 generated PDF copies to a separate directory. The original 20 benchmark PDFs stay untouched. The adapter comparison requires the local Git object for `353c932`. Reproduction on a different wheel or different model pack may yield different results.

Run the six SQL regressions from the repository root with Node and `@electric-sql/pglite@0.6.1`. Set `DOCUMIND_PGLITE` to its local package directory and run `node docs/evidence/ocr/sql-regression.cjs`. The fixture bootstraps minimal Auth and Storage schemas before applying the committed migrations. [SQL runner](evidence/ocr/sql-regression.cjs)

For the browser regression, build `apps/web` with `npm ci` and `npm run build -- --webpack`, using loopback `http://127.0.0.1:48321` for both public API and Supabase URLs, synthetic public keys, `DOCUMIND_AUTH_SITE_URL=http://127.0.0.1:48322`, and `DOCUMIND_PUBLIC_SIGNUP=true`. Set `DOCUMIND_PLAYWRIGHT` and `DOCUMIND_BROWSER_EXE` to local install paths and run `node tests/p0-browser.mjs`. [Browser contract](../apps/web/tests/p0-browser.mjs)

## Resume options

- Qualified CPU-only Tesseract OCR for automatic scanned-page fallback in a hybrid PDF pipeline. Measured 91.44% character accuracy across 60 independently labeled synthetic pages and 0.096% CER on the 54 upright pages.
- Verified page-aware RAG with pinned BGE embeddings and isolated Qdrant Local. Measured 90% Recall@10 on 40 OCR retrieval questions and validated 36 physical-page citations through the application's evidence check.
- Benchmarked 150, 200 and 300 DPI for bounded Windows OCR. At 200 DPI measured 293 ms median recognition per page and 113 pages/minute, and verified that a supervised child timeout allowed the next real OCR job to complete.

## Interview questions and answers

1. **Why combine native PDF extraction with OCR?** Native spans preserve text and coordinates directly. Raster recognition recovers text from image-only pages at a much higher compute cost.
2. **What selects fallback?** The BGE worker must have OCR enabled, and the physical page must lack non-whitespace native spans.
3. **What case does that selection miss?** A scanned page with a native footer or an unusable hidden text layer can look as though text is already available.
4. **How is duplicate evidence avoided?** Each page follows one extraction path. The whole-page OCR branch appends OCR text blocks and skips the native block assembly for that page.
5. **How do citations keep physical page numbers?** The adapter enumerates physical PDF pages starting at one, passes the number through chunks, and corroborates it against authoritative evidence before citation persistence.
6. **How are recognized blocks kept under the chunker's limit?** The adapter forms word-aligned blocks of up to 600 characters. The chunker flushes before crossing the page boundary and bounds stored excerpt length.
7. **What measures accidental OCR truncation?** For every successfully recognized page, the test compares normalized concatenated adapter text against normalized concatenated chunk text, including long synthetic appendices.
8. **Why keep 200 DPI?** It led the 21-page matched comparison in both observed error rates and p95 OCR latency while avoiding the larger raster allocation of 300 DPI.
9. **How does the raster cap work?** The adapter projects width and height from PDF points at the selected DPI with a small rounding allowance. It rejects the page before invoking Tesseract when the pixel count exceeds the configured cap.
10. **What can stop an OCR call stuck in native code?** The parent supervisor terminates the spawned worker, then escalates to kill if it stays alive. The cooperative OCR timer can only be checked when Python has control.
11. **Why separate document errors from OCR setup errors?** Malformed input and invalid local language data need different recovery. An operator can fix the second by changing the worker configuration and retrying the failed document.
12. **How do you know a timed-out worker cannot publish stale evidence?** PostgreSQL checks the attempt lease at stage transitions and publication. Retrieval filters to the published generation, leaving staged points invisible.
13. **How are tenant boundaries enforced in search?** The service establishes authority from the user's ready documents, applies user/document/generation filters in Qdrant, and rereads candidate excerpts under the same owner.
14. **What changes after a document is removed?** The authoritative scope excludes the document immediately, so any remaining vectors are ineligible while asynchronous cleanup completes.
15. **How did you compute CER and WER?** Unit-cost Levenshtein edits on normalized code points and whitespace tokens, summed over the corpus and divided by total reference characters or words.
16. **Why can WER exceed 100%?** The edit count can contain more insertions than there are reference words, especially when orientation fails and creates extra tokens.
17. **Why do page success and accuracy differ?** The worker currently accepts any alphanumeric OCR output. All six sideways pages at the 200-DPI default satisfied that condition while losing all reference terms.
18. **What does the BGE test establish?** The actual checksum-pinned CPU model produced vectors that passed generation verification and supported the measured retrieval ranks in Qdrant Local.
19. **Why include negative questions?** They show how often the configured dense search returns candidates when the corpus contains no labeled answer. They do not measure whether generation would abstain.
20. **How is rollback performed?** Drain or requeue active attempts using the normal lease flow, disable the worker's OCR flag, and restart the pinned worker while preserving published evidence and existing citation rows.

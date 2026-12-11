# OCR release qualification · follow-up

**NO-GO for production enablement.** The accuracy targets passed, and the isolated Windows worker recovered from a stalled OCR call under the task owner. Scheduled launch and a Windows connection to an authorized isolated service stack remain unverified. Test code and the Windows benchmark ran at `84475555dab93ba1a03e62055dc5fcd7e80c15d5`. The previous run used `b3dd07d47dddd2ebb0aeed87dac287d3e44d7468`. The 20 source PDFs, their 20 native counterparts, transcripts, page labels and hashes match the baseline manifest. Production acceptance requires separate authorization. Additional infrastructure cost was ₹0.

[Corrected raw JSON](../apps/api/benchmarks/results/ocr_benchmark_v2.json) · [Before and after chart](evidence/ocr-v2/ocr-followup-comparison.png) · [Retained baseline](OCR_BENCHMARK.md) · [Release procedure](LOCAL_OCR_LAB.md)

## Recognition and retrieval

| Measure | Previous | Corrected |
| --- | ---: | ---: |
| OCR pages with published-ready parsed text | 60/60 | 60/60 |
| Sideways pages with all labeled evidence | 0/6 | **6/6** |
| CER on all 60 pages | 8.560% | **0.086%** |
| WER on all 60 pages | 13.481% | **0.582%** |
| Character accuracy (1 − CER) | 91.440% | **99.914%** |
| Exact numeric fields | 46/56 (82.14%) | **50/56 (89.29%)** |
| Reference terms | 108/120 | **120/120** |
| Recall and Hit Rate at 1, 3, 5 and 10 | 90% at each K | **100% at each K** |
| MRR@10 / nDCG@10 | 0.90 / 0.90 | **1.00 / 1.00** |
| Top-1 physical page and validated citations | 36/40 | **40/40** |
| Wrong-page citation postchecks | 36/36 blocked | **40/40 blocked** |
| Four negative queries with candidates at threshold zero | 4/4 | 4/4 |

The corrected run recovered all 12 reference terms on the six sideways pages. It selected a 270° counterclockwise correction for each. The seven new held-out pages preserved all seven terms and all seven numeric fields. This set checked the four orientations separately and covered a sparse native header, sparse footer, and corrupt hidden text layer over scans. All 20 paired native PDFs and both held-out short native cases bypassed OCR. One short native case contained a dominant decorative raster background. The seven invalid-document cases, including readable-looking alphanumeric nonwords, published no vectors. Missing and invalid English engine data produced the separate worker configuration classification.

Scoring uses the original reference transcripts, unit-cost Levenshtein, Unicode NFKC, casefolding and whitespace collapse. All pages contribute. A failed document would contribute empty text for each labeled page. Numeric correctness requires both the exact field label and value. Six numeric fields remained incorrect across the full corpus, including table cases. Corrected retrieval used the pinned BGE encoder and real Qdrant search in local mode. It scored 40 positive questions with two reference terms on one labeled page each. The four negative probes measured candidate behavior only. This run used no Groq generation.

## Latency and Windows resources

| 200 DPI measurement | Previous p50 / p95 | Corrected p50 / p95 |
| --- | ---: | ---: |
| OCR per page (60) | 293 / 1,287 ms | 306 / 1,399 ms |
| Scanned or mixed PDF extraction (20) | 1,683 / 2,037 ms | 1,421 / 7,607 ms |
| Scanned or mixed local ingestion (20) | 1,468 / 1,707 ms | 1,601 / 7,454 ms |
| OCR-enabled native extraction (20) | 4.15 / 4.88 ms | 4.80 / 5.92 ms |
| Scanned extraction CPU (20) | 1,523 / 1,844 ms | 1,391 / 7,281 ms |
| Scanned full local ingestion CPU (20) | 1,766 / 1,953 ms | 1,883 / 7,688 ms |
| OCR throughput by summed extraction time | 113.0 pages/min | 87.3 pages/min |

All corrected measurements used 200 DPI. The previous three-DPI comparison is preserved. The sideways tail accounts for most of the added latency. These are single-host, non-controlled scheduling comparisons, and the latency excludes hosted queues and service round trips. The corrected benchmark process had a 636.53 MiB cumulative peak. That process includes the whole corpus, model, and index.

A fresh supervised Windows child processed 10 inverted pages of 7,717,284 raster pixels each, taking all 40 recognition attempts. It used **599.80 MiB peak working set**, 18.06 seconds of CPU time, and 18.67 seconds inside the worker pipeline. Spawn plus pipeline took 21.67 seconds. Under the verified scheduled task account, the repeat used **598.89 MiB**, 17.88 seconds of CPU time, and 18.18 seconds inside the pipeline. A separate Windows child loaded the baseline application at `ec237b7` and ran the same fixture recipe without orientation correction. It peaked at **587.51 MiB**, used 3.67 seconds of CPU time, and took 3.63 seconds inside the pipeline. The runs used real Tesseract and pinned BGE with Qdrant Local and fixture Storage and repository boundaries. Baseline workload timings do not imply valid recognition of the inverted pages. [Fresh-child measurements](evidence/ocr-v2/windows-operator.json)

## Engineering and safeguards

The fallback reuses embedded Tesseract and preserves the physical page number while rotating only the temporary raster. A strong upright read skips extra candidates. Otherwise, the worker scores the remaining orientations by distinct known English words, dictionary ratio, readable characters and function words. It rejects candidates when these signals are insufficient. The scoring thresholds are fixed across the original and held-out fixtures. This finite English fixture set cannot establish calibrated production confidence. Unusual vocabulary, numerics-only scans, dense native overlays, multi-image scans, and more complex mixed-content pages may still require a native document or manual correction. PyMuPDF on this Windows wheel needed RGB for the reusable OCR raster. Embedded OSD and token confidence were unavailable through its Python OCR entry point. [PyMuPDF OCR docs](https://pymupdf.readthedocs.io/en/latest/ocr/index.html) · [Tesseract CLI OSD modes](https://github.com/tesseract-ocr/tesseract/blob/main/doc/tesseract.1.asc)

The English vocabulary is derived from [Carnegie Mellon’s dictionary at revision 7479086](https://github.com/cmusphinx/cmudict/tree/74790861f652b15e4ac49015a90074ad62a27690). It strips pronunciation columns and numbered variants, deduplicates lowercase ASCII word forms and compresses the sorted list with gzip mtime zero. The resulting 124,885-word file has SHA-256 `ae208274d67b2dedecb885258511d7d24659ba22b3f49fd4b7a903d20e58cff3`. The original license ships alongside it. The Windows test used Python 3.14.4, PyMuPDF 2.2/MuPDF 1.28.6 and official tessdata_fast 4.1.0 English SHA-256 `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`.

The full API suite passed on Windows and Linux, with **197 passed, 0 failed, and 0 skipped** on each. The six SQL suites passed in PGlite, and 21 browser checkpoints passed on the existing production build with loopback fixtures. They exercised native PDF and DOCX, application citation validation, consent and quota behavior, and two distinct tenants. Under the verified task account the timeout regression terminated a child blocked in OCR. The next child completed real OCR in **4.668 seconds** after the timeout was recorded. No document or credential was sent to an external inference service. Hard timeouts and lease/generation checks use the existing worker paths.

## Windows operator and standalone services

The Windows host had no usable Docker executable or service, and WSL was absent. Read-only inspection under the task owner found an interactive logon trigger for `DocuMind Admitted BGE Worker`, Python 3.14.4, and an existing launcher that invokes the ingestion module. Scheduler has zero retries configured and reports last result `0x41303` (task has never run). This record verifies the configured task and leaves scheduled launch and restart recovery open. The live task and worker were not changed. [Windows Task Scheduler result codes](https://learn.microsoft.com/en-us/windows/win32/taskschd/task-scheduler-error-and-success-constants)

**Standalone Linux CI passed** at `bde6f12729311d2aa1a2d1160c57e51088f02de1`. The branch provisioned disposable Supabase Auth, Storage, PostgreSQL and PostgREST with CLI 2.118.0 and a loopback Qdrant 1.19.0 server. All six SQL suites passed against the real database. The actual worker verified the Storage object, claimed and published a new generation after an expired attempt, rejected cancellation and stale completion, survived a worker restart, and preserved owner-only retrieval and physical page 2. The unreadable document added no vector points. Deletion removed authoritative retrieval and the Storage object immediately. The test checked the deferred cleanup timestamp, advanced only the synthetic ledger entry, and confirmed that the actual worker removed its vectors. An authorized Windows-reachable isolated Supabase/Qdrant environment was not supplied. [GitHub Actions run](https://github.com/aryxn-builds/DocuMind-AI/actions/runs/48739908947) · [Standalone evidence](evidence/ocr-v2/ocr-service-qualification.json)

### Minimum operator verification

From a session under the existing task owner, inspect only the task state, principal, triggers, retry settings and last result. This leaves configured arguments and environment values private.

```powershell
$task = Get-ScheduledTask -TaskName 'DocuMind Admitted BGE Worker'
$task | Select-Object TaskName,State
$task.Principal | Select-Object UserId,LogonType
$task.Triggers | Select-Object Enabled
$task.Settings | Select-Object RestartCount,RestartInterval
$task | Get-ScheduledTaskInfo | Select-Object LastRunTime,LastTaskResult
```

Verify launch and restart using a separate test task under the same account, approved interpreter, and isolated loopback Supabase/Qdrant environment. Verify the exact `eng.traineddata` hash and confirm that the launch script selects the isolated URLs and no production keys. Run the supervised timeout test and standalone harness using synthetic data. Then use the documented drain, flag, acceptance and rollback sequence after separate production authorization.

## Reproduction

Use the API environment described in the [baseline reproduction](OCR_BENCHMARK.md#reproduction). From `apps/api`, with pinned BGE and the official English tessdata staged in an isolated location:

```powershell
$env:SUPABASE_URL = 'http://127.0.0.1:54321'
$env:LANGFUSE_TRACING_ENABLED = 'false'
$env:PYTHONPATH = (Get-Location).Path
$env:DOCUMIND_TEST_TESSDATA = 'C:\local\ocr\tessdata'
python -m pytest -q -rs
python benchmarks/benchmark_ocr.py --tessdata $env:DOCUMIND_TEST_TESSDATA --bge C:\local\ocr\bge-model --previous benchmarks/results/ocr_benchmark.json --output benchmarks/results/ocr_benchmark_v2.json --plots ../../docs/evidence/ocr-v2
```

For standalone checks, use the branch workflow and [disposable-service harness](../apps/api/benchmarks/ocr_service_qualification.py). The harness requires loopback services and a fresh vector store. The six regressions run again on the local PostgreSQL server.

For a fresh-child-only result, use `--max-worker-only` with the same tessdata and model arguments. To reproduce the baseline resource sample, extract `apps/api/app` from `ec237b7` to a separate directory via `git archive`. Point `PYTHONPATH` at that archive’s `apps/api` while launching the current benchmark script, which reuses the same ten-page synthetic fixture.

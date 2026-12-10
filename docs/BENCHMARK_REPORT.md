# Benchmarks · local results and production freeze

**49/49 answerable questions retrieved a reference page in the first three distinct pages. Five missed at rank one.** The local test issued all 56 queries against the shipping BGE encoder and a disposable Qdrant index. It measured retrieval within the selected document. The retrieval and latency results below are the historical 9 December local measurements. The 10 December release preflight submitted zero hosted generation requests. Hosted answer quality, hosted generation performance and real-user reliability remain unmeasured. [Production preflight and regressions](FEATURE_FREEZE.md) · [Hosted protocol](HOSTED_EVALUATION.md)

[Protocol, frozen commits and reproduction](EVALUATION.md) · [Per-query ranks and scores](../apps/api/benchmarks/results/final_local.json) · [HTTP and DOCX observations](../apps/api/benchmarks/results/final_components.json) · [Test cases and browser profiles](evidence/final-regression.json) · [SQL outcomes and latencies](evidence/final-sql.json)

![Page relevance at four cutoffs and cumulative warm embedding and retrieval latency](evidence/final-evaluation.png)

## Retrieval and evidence quality

| Physical page cutoff | Mean recall | Mean precision | Hit rate |
|---:|---:|---:|---:|
| 1 | 85.81% | 89.80% | 44/49 |
| 3 | 97.22% | 35.37% | 49/49 |
| 5 | 98.42% | 22.45% | 49/49 |
| 10 | 98.89% | 12.24% | 49/49 |

**MRR@10 0.9490 · nDCG@10 0.9598.** Top-ten chunk term coverage averaged 100%. Short documents make fixed-denominator precision fall as k increases. The 22 repeated reference pages for q45 make complete page recall impossible at k=10. Five rank-one misses (q07, q09, q10, q15, q16) returned page 1 when page 2 contained the full reference terms. Each recovered by rank three. All 56 searches completed, including seven without a positive page label. The misleading-instruction case measures evidence retrieval only.

| Stratum | Answerable n | Hit@1 | MRR@10 |
|---|---:|---:|---:|
| Published factual / table / analytical | 30 / 6 / 9 | 86.7% / 100% / 88.9% | .933 / 1 / .944 |
| Held-out calculation, numerical, summary, misleading instruction | 1 each | 1/1 each | 1 each |
| Easy / medium / hard | 20 / 24 / 5 | 85.0% / 95.8% / 80.0% | .925 / .979 / .900 |
| Published / held-out | 45 / 4 | 88.9% / 100% | .944 / 1 |

The held-out multi-hop query retrieved one of two necessary pages at rank one. All relevant pages arrived by rank five. Four answerable held-out examples are too few to characterize generalization. All cutoffs for each stratum are in the raw aggregates. The original historical document-hit results and this page-ranking experiment have different denominators and search scopes. No performance improvement is inferred.

## Performance

Elapsed times below are milliseconds. The 20 synthetic PDFs yielded 209 physical pages and 228 indexed chunks. Each completed parsing, chunking, encoding, indexing and a generation check. The PDF embedding sample includes first model load. Query timings use an already-loaded encoder. Lab measurements include ordinary host scheduling noise.

| Local operation | n | Mean | Median | p95 | Min–max |
|---|---:|---:|---:|---:|---:|
| PDF parse | 20 | 12.66 | 10.41 | 22.61 | 5.46–24.18 |
| PDF chunk | 20 | 0.13 | 0.12 | 0.20 | 0.07–0.21 |
| PDF embed | 20 | 633.51 | 530.25 | 1,244.49 | 191.26–1,707.64 |
| In-memory vector write | 20 | 5.84 | 5.29 | 12.29 | 2.50–13.52 |
| Query embed | 56 | 10.68 | 10.31 | 14.58 | 6.85–19.03 |
| Filtered local vector search | 56 | 6.56 | 5.04 | 10.71 | 4.02–42.91 |
| ASGI /health, one concurrent request | 40 | 1.81 | 0.81 | 1.75 | 0.77–36.56 |
| ASGI /health, four concurrent requests | 40 | 2.70 | 2.65 | 3.50 | 2.09–3.59 |

- Summed parse, chunk, embed and write time corresponds to 92.0 documents/min and 1,048.9 chunks/min. These are component rates for this corpus. They exclude transfer, queueing, publication and cleanup. A separate DOCX smoke parsed and indexed one chunk, verified the generation and deleted it, leaving zero points.
- The two in-process health workloads completed 40/40 requests each at 536.0 and 1,126.8 req/s. This lightweight endpoint excludes sockets, database access and model work. The SQL fixture performed 40 primary-key lookups over two synthetic profiles. Median was 0.65 ms and p95 1.18 ms. Cloud database and network latency remain unmeasured.
- The separate cold encoder process took 1,980.4 ms for imports, model load and first encode. Twelve warm queries had a 10.9 ms median and 14.7 ms maximum. Peak working set was 292,192,256 bytes. The full retrieval experiment used 26.75 process CPU seconds and ended at 326,090,752 resident bytes. These are distinct processes. No service-level CPU utilization, peak worker memory or p99 is inferred.

### Browser laboratory

Eight scripted interaction cycles per width used Edge and real production-built Next.js code with loopback fixture dependencies and injected service delays. Values are the harness's median. LCP/CLS were sampled after dashboard render. The INP proxy is the maximum observed Event Timing duration during each cycle. It omits interactions below the observer threshold and differs from field INP.

| Dashboard and workspace | 1,366 px | 390 px |
|---|---:|---:|
| TTFB / LCP (ms) | 140.8 / 564 | 133.3 / 544 |
| CLS / interaction proxy (ms for interaction only) | 0 / 48 | 0 / 40 |
| Reload to dashboard action (ms) | 586.2 | 566.5 |
| Open workspace to enabled composer (ms) | 405.2 | 449.3 |
| Switch to another thread (ms) | 223.5 | 239.1 |
| Return to cached thread (ms) | 20.1 | 23.3 |

The workflow test also asserted that enabling AI moved the composer by at most one CSS pixel in x and y at both widths. Field Core Web Vitals, mobile hardware behavior and an authenticated Render/Vercel cold start were outside the lab.

![Local document stage timing, browser performance and regression counts](evidence/freeze-performance.png)

## Regression outcomes

On the December 10 production source, a fixture-configured production build passed, all 21 browser checkpoints passed, and six Node checks passed. The browser run includes 17 earlier checkpoints and four recovery additions. The Node run includes the same three citation checks and three cold-read recovery checks. The historical API and SQL counts below are carried forward. [Fresh raw results](evidence/feature-freeze.json)

### Final handoff rerun

| Suite | Passed | Failed | Skipped | Blocked |
|---|---:|---:|---:|---:|
| API pytest, release defaults and fixture dependencies | 179 | 0 | 0 | 0 |
| PGlite 0.6.1, committed migrations and six SQL suites | 6 | 0 | 0 | 0 |

Three SSE and conversation tests now model an admitted BGE user. The admission test uses the current BGE worker-and-seat predicate. Two worker tests exercise BGE startup and child recovery with a synthetic encoder check. Existing tests still assert default denial. The collection test now seeds its own accounts and expects PostgreSQL SQLSTATE 42501. The new migration ports the API write restrictions into the clean-install sequence. The restoration test exercises direct Storage write denial, owner read access, service-role Storage writes and verified citation persistence. PGlite supplies fixture Auth and Storage schemas. Signed HTTP upload and hosted policy state were outside this rerun. The migration was exercised only on the disposable SQL instance. [API evidence](evidence/handoff-api.json) · [SQL evidence](evidence/handoff-sql.json)

### Original evaluation baseline

The units differ by row. Browser workflow counts are named checkpoints emitted by the harness. SQL counts are files. The same 179 pytest cases ran twice.

| Executed suite | Passed | Failed | Skipped | Blocked |
|---|---:|---:|---:|---:|
| API pytest, release defaults with synthetic connection settings | 173 | 6 | 0 | 0 |
| API pytest, repository CI legacy-compatibility flag | 179 | 0 | 0 | 0 |
| Node physical citation navigation | 3 | 0 | 0 | 0 |
| Browser workflow checkpoints, both widths | 17 | 0 | 0 | 0 |
| PGlite release migrations and six SQL test files | 4 | 2 | 0 | 0 |

The browser observed signup, simulated CAPTCHA failure/retry, fixture confirmation and recovery, login, upload/register, simulated worker failure/retry/Ready, consent, SSE content, citation navigation, reload, history switching, revocation, quota feedback, two-account isolation, deletion and logout. The React page and layout are real. Identity, mail, upload, worker responses and AI content are fixtures. Five hosted scenario groups are recorded separately as outside local-only scope. No hosted pass/fail ratio exists.

**Failure analysis.** Under release defaults three SSE/conversation assertions encountered the closed search/chat gate, one worker-admission assertion expected an enabled pipeline, and two worker tests stopped at the disabled legacy pipeline. The repository's isolated CI flag allowed the older test contracts to run. Production controls were unchanged. Four SQL suites passed for generation publication, durable job transitions, resource reservations and verified seat admission. The collection RLS test used an unrecognized PL/pgSQL exception condition. The restoration test allowed a synthetic owner Storage delete with only the committed migration set installed. Its documented prerequisite includes deployment-specific emergency policies and the separate restoration SQL. The result exposes a clean-install qualification gap. Production policy state was not inspected. [Restoration prerequisites](evidence/restoration-write-boundary.sql)

## Metrics without a fresh measurement

| Boundary | Unmeasured outcomes and reason |
|---|---|
| Groq generation | 0 hosted attempts. Provider TTFT, first verified answer, generation and end-to-end latency, token usage, tokens/s, rate limits, success/failure rates have no sample. |
| Generated answers | 0 answers graded. Correctness, faithfulness, groundedness, relevancy, completeness, citation accuracy/coverage/page accuracy, unsupported claims, hallucinations, abstention and injection resistance have no denominator. Citation mapping and reference term overlap are measured separately. |
| Hosted ingestion and reliability | Upload-to-Ready, actual queue wait, heartbeat availability, recovery time, authenticated cold-workspace timing, authentication reliability and email delivery remain unmeasured as distributions. The local suites cover transition logic and failures with controlled inputs. |
| Context | Page relevance and top-ten expected-term coverage measured. Per-claim sufficiency of the final routed context and human-judged semantic relevance remain ungraded. |
| Operations | Real-user vitals, sustained system throughput, SQL on production-sized tables, provider throttling incidence and production uptime unmeasured. |

[Portfolio bullets and interview notes](LEARNING_LOG.md) · [Historical benchmark report](https://github.com/aryxn-builds/DocuMind-AI/blob/6fdaddcd829498fb3aa8508e74e5d0b93e0bf604/docs/BENCHMARK_REPORT.md)

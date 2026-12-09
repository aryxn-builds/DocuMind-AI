# Portfolio handoff · DocuMind AI

**Project description.** DocuMind AI is a private document-question-answering application built with FastAPI, Next.js, Supabase, BGE, Qdrant and Groq. A durable worker indexes native PDF and DOCX text. Users authorize inference, receive verified citation references and can reopen saved answers alongside the source document.

## Three résumé bullets

- Built and evaluated a page-aware RAG pipeline using BGE and Qdrant, retrieving a reference page in the top three for 49/49 answerable questions across a 20-PDF synthetic corpus.
- Benchmarked a CPU document-ingestion pipeline on 209 PDF pages and 228 chunks, measuring median local parse, embedding and vector-write times of 10.41, 530.25 and 5.29 ms per document.
- Validated document chat, consent revocation, citations and history persistence across 17 browser-fixture checkpoints at desktop and mobile widths, measuring median workspace-to-composer opening times of 405 and 449 ms from the dashboard.

## Five alternatives

- Evaluated 56 document questions, including six new held-out prompts, and reported page-level MRR@10 of 0.949 and nDCG@10 of 0.960 on the 49 answerable cases.
- Measured 10.31 ms median query embedding and 5.04 ms median filtered vector search over 56 local queries using a checksum-pinned BGE CPU encoder and in-memory Qdrant.
- Qualified 20/20 synthetic PDF indexes using generation verification and exercised a DOCX parse-to-index-to-delete cycle that left zero residual vectors.
- Profiled 16 scripted desktop and mobile browser cycles, measuring median cached conversation-switch times of 20.1 and 23.3 ms with fixture services.
- Updated six stale FastAPI test assumptions for BGE admission and worker startup, then verified all 179 API cases under release defaults with synthetic dependencies.

The [metrics table and failure analysis](BENCHMARK_REPORT.md) and [per-query records](../apps/api/benchmarks/results/final_local.json) support these bullets. All measurements above are local.

## Interview discussion

**Why keep a separate worker?** Upload registration can return once the object and durable job exist. The worker can restart independently. A lease makes abandoned work reclaimable. The generation and attempt checks fence late workers, so a stale attempt cannot publish a partial replacement. The cost is operational dependence on an operator-hosted process. A stale heartbeat closes upload admission.

**Why embed locally?** The worker and query service use the same pinned BGE tokenizer and encoder. This avoids remote embedding quotas, keeps excerpts local until authorized generation and makes the benchmark repeatable. It consumes process memory and adds startup cost. The separate cold-process test took 1.98 seconds for imports, loading and first encode.

**How do citations survive refresh and index changes?** The application ties the conversation to an authorized document. Vector hits point back to canonical chunks with page evidence. The service validates labels and persists the answer and citations before emitting answer content. The browser resolves a physical PDF page against the active document. This design adds time before the first readable answer. Verifying a label's provenance leaves factual entailment as a separate evaluation question.

**How is tenant isolation tested?** The API tests cover owner mismatch, unbound/foreign conversations and generation visibility. A two-account browser fixture also checks that foreign content stays hidden. SQL tests exercise reservations and publication directly. The baseline exposed a missing restriction on direct Storage writes. After adding the API boundary to the committed migration sequence, all six isolated SQL suites passed, including owner reads, write denials and service-role writes. Hosted policy state remains unverified.

**Why do Hit@3 and Recall@3 differ?** The multi-page calculation needs two pages, and the pharmacokinetics fixture repeats its answer across 22 pages. Any single relevant page earns a hit. Recall counts the fraction of relevant pages returned. Production routes, context selection and answer generation introduce additional failure modes after page retrieval.

**What would justify a performance improvement claim?** Repeat the baseline and candidate on identical PDFs, chunking, query split, ranking unit, hardware, runtime, warm-up and concurrency. Carry all failures into the denominator. The historical document-level study used different passage construction and the older provider study used a different encoder. Neither supplies a matched before/after comparison.

## Handoff and rollback

The evaluation entry point now rebuilds a disposable local index from the committed corpus. The application runtime remains at the supplied release. The forward migration adds restrictive policies alongside any existing release policies. Reverting the Git change stops future installs from applying it. On a disposable database, remove only the new documind_api_boundary policies to reverse it. A production policy change requires independent approval and verification.

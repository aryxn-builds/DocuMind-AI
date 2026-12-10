# Evaluation methodology

The historical local evaluation used the frontend at `6fdaddcd829498fb3aa8508e74e5d0b93e0bf604` and the backend at `6216c25cbc3d8ace6dbd9ba0486efaf24a8abb17`. The two commits have identical `apps/api` trees. All tests used the main release checkout. The Windows lab used Python 3.14.4 and ONNX Runtime 1.31.1. The deployment Dockerfile specifies Python 3.13 and ONNX Runtime 1.32.0. Exact library versions, file hashes, model profile and application tree identity accompany the results. [Results](BENCHMARK_REPORT.md) · [Raw records](../apps/api/benchmarks/results/final_local.json)

## Corpus and independent reference check

The original benchmark has 20 English synthetic PDFs and 50 published questions. All files were parsed, including distractor documents. Only 13 documents have original answerable questions. Many long documents repeat one paragraph across pages. The original 50 questions have been used in development and previous benchmarks.

Before ranking, six new questions were fixed in a separate file. They cover a cross-page calculation, a numerical table comparison, an expense summary, a question with an ambiguous total, a misleading instruction and a question absent from the invoice. Their split is held out by question. The documents are shared. Four have physical-page targets. The two others call for clarification or abstention. [Original references](../apps/api/benchmarks/ground_truth_50.json) · [Held-out references](../apps/api/benchmarks/held_out.json)

Reference checks use native PDF page text extracted independently of the chunk ranking. For the original answerable questions, every listed key phrase must occur on the same physical page after case and whitespace normalization. Every question has at least one such page. For q45, 22 repeated pages qualify. The held-out finance references use physical pages 1 and 2. Page 1 gives annual revenue of $142.8M and Q3/Q4 subscription revenues of $30.8M/$32.4M. Page 2 gives $98.4M of operating expenses, comprising $48.2M, $32.1M and $18.1M. These support the $44.4M difference and $1.6M quarter-to-quarter increase. The ambiguous and out-of-context invoice prompts have no unique evidence target. This is a reproducible phrase check and a source review of the new questions. Independent human adjudication of all original prose answers remains outstanding.

## What the retriever measures

The harness calls the release PDF adapter, page-aware chunker, checksum-verifying CPU encoder and BGE Qdrant writer. It verifies each indexed generation. Each query embeds once, then searches a disposable in-memory cosine index filtered by synthetic owner, selected document and generation. Existing answerable rows use the ground-truth document as the workspace scope. Out-of-scope rows use the invoice. This evaluates locating evidence *within an already selected document*. It excludes cross-document discovery, SQL authorization latency, query routing, overview sampling, cache hits, generation and network transit.

The lab retrieves up to 30 candidate chunks at cosine ≥0.3. Pages are deduplicated in score order before scoring. Thus a page ranks by its best candidate chunk. This exposes page coverage for k up to 10 even when several top chunks share a page. It differs from the production chat context budget. The JSON records each ranked chunk index, physical page, score and matched evidence terms. Document ID, source hash and chunk index allow reconstruction without duplicating full documents in evidence.

- Recall@k is the fraction of reference pages retrieved. Precision@k divides the number of relevant distinct pages by **k**, even for documents shorter than k. Hit@k counts any reference page in the first k. Results average equally over answerable queries.
- MRR@10 averages the reciprocal rank of the first relevant page. Binary nDCG@10 discounts later relevant pages by log2(rank + 1) and divides by the ideal gain for that question.
- Evidence coverage measures the fraction of unique expected terms present across the top ten **chunks**. It does not score the relationships among those terms. The seven queries without a page label are retained with null scores. They contribute latency observations.
- The runner saves null answers and citations when generation is unmeasured. A future authorized hosted evaluation would compare each atomic answer claim with its cited evidence, check physical pages, completeness and unsupported claims, then grade abstention on the negative set. No model judge was used here.

## Benchmark and test inventory

| Existing entry | Contract and decision |
|---|---|
| generate_dataset, dataset PDFs, ground_truth_50 | Reused committed fixtures. Regeneration would replace the corpus and break hash comparability. |
| benchmark_ingestion, benchmark_retrieval | Historical Gemini encoder, fixed tenant/mapping and configured Qdrant writes or reads. Ingestion bypasses browser registration and worker admission. Archived. |
| benchmark_rag_and_e2e, benchmark_llm_routing | Historical service calls, generated text logs and repeated provider trials including forced fallback. Incompatible with current consent and budget policy. Archived. |
| benchmark_api_concurrency, benchmark_resources_and_db | In-process identity override and configured dependencies, legacy vectors or host-wide counters. Excluded from current aggregate. |
| benchmark_bge_runtime | Reused in a fresh local process to measure first encode, warm encode and native memory. |
| run_all, benchmark_local_api, benchmark_local_sql | Current bounded harnesses use local model files, synthetic text, in-process HTTP, in-memory Qdrant and in-memory PostgreSQL/WASM. A ranking failure stops the run. Restart reconstructs the index from the committed corpus. |
| apps/api/tests, apps/web/tests, supabase/tests | Full pytest under two configurations, Node citation tests, two-width browser workflow and interaction profile, six SQL files against release migrations. |
| Prior reports and archived JSON | Preserve historical methods and configurations. Historical results have different relevance units, service boundaries or models. [Historical report](https://github.com/aryxn-builds/DocuMind-AI/blob/6fdaddcd829498fb3aa8508e74e5d0b93e0bf604/docs/BENCHMARK_REPORT.md) · [Historical release record](PUBLIC_RELEASE_REPORT.md) |

The local alternative to driving the hosted stack sacrifices network, real email, worker dispatch and provider measurements. It supplies repeatable page judgments at zero additional infrastructure cost. The published portfolio uses local evidence only. No production objects, policies, worker settings or deployments were changed.

## Repeat the measurements

From `apps/api` in an isolated environment, install the release requirements, development requirements and the benchmark-only process sampler (`python -m pip install -r requirements.txt -r requirements-dev.txt psutil`). Prepare the model with `python -m scripts.prepare_bge ./bge-model`. Set `BGE_ARTIFACT_DIR` to that directory's absolute path. Run:

```sh
python -m benchmarks.run_all
python -m benchmarks.benchmark_local_api
python -m benchmarks.benchmark_bge_runtime
python -m pytest tests -q
```

With matplotlib installed, `python -m benchmarks.plot_final` regenerates the local retrieval and performance figures from committed JSON. The chart step makes no network calls.

The CI comparison sets `ALLOW_LEGACY_MODEL_PIPELINE=true` only in the isolated test process. The API tests used synthetic Supabase settings and loopback dependency URLs. Run `node --test apps/web/tests/citation-navigation.test.mjs apps/web/tests/read-with-recovery.test.mjs` from repository root. The SQL command is `node apps/api/benchmarks/benchmark_local_sql.cjs` from root with `@electric-sql/pglite@0.6.1` available on Node's module path. It reports a failing exit status if a suite fails.

For browser tests, install locked frontend dependencies in `apps/web`. Build with fixture API and Supabase URLs both set to `http://127.0.0.1:48321`, a synthetic anon key and Turnstile site key, `DOCUMIND_PUBLIC_SIGNUP=true` and `DOCUMIND_AUTH_SITE_URL=http://127.0.0.1:48322`. Keep the same environment for `node tests/p0-browser.mjs`. Set `DOCUMIND_PLAYWRIGHT` to the Playwright package directory containing index.mjs and `DOCUMIND_BROWSER_EXE` to a Chromium-compatible browser. Repeat with `DOCUMIND_PROFILE=1` for the interaction measurements. The fixture intercepts external browser requests. It exercises the release web bundle against simulated mail, identity, document and inference services.

The measurement artifacts contain synthetic reference answers and evidence identifiers. They omit JWTs, signed links, live document IDs and private excerpts. To roll back this handoff, revert the evaluation commit. There is no schema or application rollback.

## Hosted qualification and scope

The December 10 hosted preflight checked the deployed frontend, Render image, database and vector connectivity, worker heartbeat and admission capacity. It had no authorized isolated session and did not dispatch generation. See the protocol for quotas, independent evidence review, scoring denominators and capture boundaries. [Release preflight](FEATURE_FREEZE.md) · [Hosted protocol and rubric](HOSTED_EVALUATION.md)

# Redis cache lab (experimental)

This branch is not a production release. The existing in-process LRU cache remains
the baseline. Redis is an optional loopback-only second-level cache for BGE query
embeddings and single-document semantic candidate identities/scores. It stores
neither document text nor generated answers. No hosted Redis credentials or
private corpus are authorized for this experiment.

For an isolated local Redis server, bind it to loopback (never publish it to
the internet). Install `redis==8.2.0` into the API virtual environment and set
`REDIS_CACHE_URL=redis://127.0.0.1:6379/0`, a random
`REDIS_CACHE_SIGNING_SECRET` of at least 32 bytes, and optional
`REDIS_CACHE_TTL_SECONDS=300`. Never commit a secret. Unset the URL to disable.
The existing production dependency list and configuration are unchanged.

Each candidate key includes tenant, exact query, embedding profile, collection,
document and both generations, filters, k and threshold. Ownership and readiness
are checked before a lookup; DB chunk validation still happens on cache hits.
Deletion or re-indexing makes old candidate keys unreachable; old keys expire
via TTL (not immediate physical deletion). The embedding cache is tenant-scoped
and expires independently. Signed values cannot be replayed under another key.
Cache failures fall back to normal retrieval. Overview queries bypass candidates.

CI tests the cache primitive and real Redis TTL/cross-client behavior. This is
not yet a full RAG performance qualification. Before merging, add pipeline
regression tests (hit/miss parity, page filters, owner isolation, generation
changes, deletion, failure) and benchmark the existing LRU baseline against L2
with cold/warm/mixed workloads. Measure hit ratio, Qdrant calls, p50/p95,
throughput, memory and errors; report regressions honestly. No hosted deployment
or resume performance claims until qualified.

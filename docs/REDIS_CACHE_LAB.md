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
The existing production dependency list is unchanged. Use a disposable,
memory-bounded instance with persistence disabled for the lab. The qualification
server uses a 16 MiB cap and allkeys-LRU eviction. The cache reuses a nonblocking
pool of 16 connections, with 150 ms connect and read timeouts and no retries.
An I/O failure pauses Redis attempts in that API process for one second.

Each candidate key includes tenant, exact query, embedding profile, collection,
document and both generations, filters, k and threshold. Ownership and readiness
are checked before a lookup; DB chunk validation still happens on cache hits.
Deletion or re-indexing makes old candidate keys unreachable; old keys expire
via TTL (not immediate physical deletion). The embedding cache is tenant-scoped
and expires independently. Signed values cannot be replayed under another key.
Cache failures fall back to normal retrieval. Overview queries bypass candidates.

When a cached candidate fails authoritative validation, retrieval runs a fresh
scoped Qdrant search. Cache entries are written only after the complete candidate
set passes validation. Cache URL options and fragments are rejected to preserve
the configured socket and pool limits.

The [qualification report](REDIS_CACHE_BENCHMARK.md) records the real-service
tests, A/B/C benchmark, rollback and hosted **NO-GO** decision.

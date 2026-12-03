"""Bounded lexical retrieval and rank fusion for the Phase 3 experiment."""

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from itertools import islice

from app.ai.experimental_chunking import ExperimentalChunk

SPARSE_VERSION = "bm25-identifiers-v1"
TERMS = re.compile(r"[^\W_]+(?:[-_/][^\W_]+)*")


class BM25Index:
    def __init__(self, chunks: Iterable[ExperimentalChunk]):
        self.rows: dict[str, dict[str, ExperimentalChunk]] = defaultdict(dict)
        self.postings: dict[str, dict[str, dict[str, int]]] = {}
        self.lengths: dict[str, int] = {}
        for chunk in chunks:
            self.rows[chunk.user_id][chunk.chunk_id] = chunk
        for user, rows in self.rows.items():
            postings: dict[str, dict[str, int]] = defaultdict(dict)
            for chunk_id, chunk in rows.items():
                counts = Counter(TERMS.findall(chunk.content.casefold()))
                self.lengths[chunk_id] = counts.total()
                for term, frequency in counts.items():
                    postings[term][chunk_id] = frequency
            self.postings[user] = postings

    def search(
        self, query: str, user: str, published: Mapping[str, str], *,
        pages: list[int] | None, limit: int, k1: float = 1.2, b: float = 0.75,
    ) -> list[str]:
        if not 1 <= limit <= 50 or not 0 < k1 <= 5 or not 0 <= b <= 1:
            raise ValueError("Invalid BM25 bounds")
        eligible = {
            chunk_id for chunk_id, chunk in self.rows.get(user, {}).items()
            if published.get(chunk.document_id) == chunk.index_generation
            and (not pages or chunk.page_number in pages)
        }
        if not eligible:
            return []
        average = sum(self.lengths[chunk_id] for chunk_id in eligible) / len(eligible)
        if not average:
            return []
        scores: dict[str, float] = defaultdict(float)
        terms = dict.fromkeys(match.group() for match in islice(TERMS.finditer(query.casefold()), 64))
        for term in terms:
            posting = self.postings[user].get(term, {})
            visible = eligible.intersection(posting)
            if not visible:
                continue
            idf = math.log1p((len(eligible) - len(visible) + 0.5) / (len(visible) + 0.5))
            for chunk_id in visible:
                tf = posting[chunk_id]
                length = self.lengths[chunk_id]
                scores[chunk_id] += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / average))
        return sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))[:limit]


def reciprocal_rank_fusion(rankings: Iterable[Iterable[str]], *, constant: int = 60, limit: int = 10) -> list[str]:
    """Sum rank contributions using one-based ranks and a stable ID tie-break."""
    if not 1 <= constant <= 1000 or not 1 <= limit <= 50:
        raise ValueError("Invalid rank fusion bounds")
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, chunk_id in enumerate(dict.fromkeys(ranking), 1):
            scores[chunk_id] += 1 / (constant + rank)
    return sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))[:limit]

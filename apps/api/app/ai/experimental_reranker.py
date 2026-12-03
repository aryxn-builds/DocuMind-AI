"""An optional, single-lane reranker for an isolated local scorer."""

import math
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Lock

from app.ai.experimental_chunking import ExperimentalChunk
from app.ai.experimental_context import Route

Scorer = Callable[[list[tuple[str, str]]], Sequence[float]]


class ConditionalReranker:
    def __init__(
        self, load: Callable[[], Scorer] | None = None, *,
        timeout: float = 0.25, candidates: int = 10, top_n: int = 5,
    ):
        if not 0 < timeout <= 10 or not 1 <= top_n <= candidates <= 30:
            raise ValueError("Invalid reranking bounds")
        self.load = load
        self.timeout = timeout
        self.candidates = candidates
        self.top_n = top_n
        self._scorer: Scorer | None = None
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._lock = Lock()
        self._pending: Future | None = None

    def _score(self, query: str, candidates: Sequence[ExperimentalChunk]) -> list[float]:
        if self._scorer is None:
            self._scorer = self.load()
        return [float(value) for value in self._scorer([(query, chunk.content) for chunk in candidates])]

    def rank(
        self, query: str, route: Route, ordered: Sequence[ExperimentalChunk],
    ) -> list[ExperimentalChunk]:
        fallback = list(ordered[:self.top_n])
        if self.load is None or route in {Route.PAGE, Route.PAGE_COMPARISON, Route.PAGE_SUMMARY} or len(ordered) < 2:
            return fallback
        candidates = ordered[:self.candidates]
        with self._lock:
            if self._pending is not None and not self._pending.done():
                return fallback
            self._pending = pending = self._executor.submit(self._score, query, candidates)
        try:
            values = pending.result(timeout=self.timeout)
            if len(values) != len(candidates) or not all(map(math.isfinite, values)):
                return fallback
        except Exception:
            # Running native work cannot always be cancelled. The single lane stays occupied.
            pending.cancel()
            return fallback
        by_score = sorted(range(len(values)), key=lambda i: (-values[i], i))
        return [candidates[i] for i in by_score[:self.top_n]]

    def close(self):
        self._executor.shutdown(wait=False, cancel_futures=True)

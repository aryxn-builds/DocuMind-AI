"""Versioned routing and evidence handling for offline experiments."""

import hashlib
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Callable, Mapping, Sequence

from app.ai.experimental_chunking import ExperimentalChunk, ParentContext, token_count

CONTEXT_VERSION = "scoped-evidence-v1"
MAX_PAGE_SELECTION = 24
PAGE_PHRASE = re.compile(r"\bpages?\s+([0-9]+(?:\s*(?:,\s*(?:and\s+)?|and\s+|to\s+|-)\s*[0-9]+)*)", re.I)
IDENTIFIER = re.compile(r"\b[A-Z]{1,12}[-_/][0-9][A-Z0-9_-]{0,23}\b", re.I)
SPAN_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\r?\n+")
WORDS = re.compile(r"[^\W_]+(?:[-_/][^\W_]+)*", re.UNICODE)
QUESTION_WORDS = frozenset("a an and at are by did do does for from give how in is it of on or s the to was were what when where which who why with many much long page pages".split())
REQUESTED_UNIT = re.compile(r"\bhow many\s+([a-z]+)\b", re.I)
SECOND_QUESTION = re.compile(r",?\s+and\s+(?=(?:what|when|where|who|which|how)\b)", re.I)


def evidence_terms(text: str) -> set[str]:
    return {term for term in WORDS.findall(text.casefold()) if term not in QUESTION_WORDS and not term.isdecimal()}


def relevant_span(query: str, text: str, measure: Callable[[str], int], budget: int) -> str:
    """Select an intact source sentence or row anywhere in a bounded child."""
    terms = evidence_terms(query)
    options = [span.strip() for span in SPAN_BOUNDARY.split(text) if span.strip() and measure(span.strip()) <= budget]
    if not options:
        return ""
    unit = REQUESTED_UNIT.search(query)
    quantity = re.compile(r"\b\d+(?:[.,]\d+)*\s+" + re.escape(unit[1]) + r"\b", re.I) if unit else None
    return max(options, key=lambda span: (bool(quantity and quantity.search(span)),
                                          len(terms & evidence_terms(span)), -measure(span)))


def question_parts(question: str) -> tuple[str, ...]:
    return tuple(part.strip(" ?,.") for part in SECOND_QUESTION.split(question, maxsplit=1))


def coverage_span(query: str, text: str, measure: Callable[[str], int], budget: int) -> str:
    """Keep the smallest contiguous excerpt covering both explicit subquestions if it fits."""
    parts = question_parts(query)
    if len(parts) == 1:
        return relevant_span(query, text, measure, budget)
    candidates = [relevant_span(part, text, measure, budget) for part in parts]
    selected = [span for part, span in zip(parts, candidates, strict=True)
                if span and evidence_terms(part) & evidence_terms(span)]
    if selected:
        starts = [text.index(span) for span in selected]
        end = max(start + len(span) for start, span in zip(starts, selected, strict=True))
        excerpt = text[min(starts):end]
        if measure(excerpt) <= budget:
            return excerpt
    return relevant_span(query, text, measure, budget)


class Route(StrEnum):
    PAGE = "page"
    PAGE_COMPARISON = "page-comparison"
    PAGE_SUMMARY = "page-summary"
    IDENTIFIER = "identifier"
    DOCUMENT_SUMMARY = "document-summary"
    MULTI_DOCUMENT = "multi-document"
    SEMANTIC = "semantic"
    CLARIFY = "clarify"


@dataclass(frozen=True)
class Intent:
    route: Route
    pages: tuple[int, ...] = ()


def route_query(query: str, document_count: int = 1) -> Intent:
    if not query.strip() or len(query) > 4096:
        return Intent(Route.CLARIFY)
    summary = bool(re.search(r"\b(?:summari[sz]e|summary|overview|main points)\b", query, re.I))
    pages: set[int] = set()
    for match in PAGE_PHRASE.finditer(query):
        for part in re.split(r",\s*(?:and\s+)?|\band\b", match[1], flags=re.I):
            numbers = re.findall(r"[0-9]+", part)
            if any(len(number) > 4 for number in numbers):
                return Intent(Route.CLARIFY)
            values = [int(number) for number in numbers]
            start, end = values[0], values[-1]
            if not 1 <= start <= end or end - start >= MAX_PAGE_SELECTION:
                return Intent(Route.CLARIFY)
            pages.update(range(start, end + 1))
            if len(pages) > MAX_PAGE_SELECTION:
                return Intent(Route.CLARIFY)
    if pages:
        route = Route.PAGE if len(pages) == 1 else Route.PAGE_SUMMARY if summary else Route.PAGE_COMPARISON
        return Intent(route, tuple(sorted(pages)))
    if re.search(r"\bpages?\s+[0-9]", query, re.I):
        return Intent(Route.CLARIFY)
    if IDENTIFIER.search(query):
        return Intent(Route.IDENTIFIER)
    if document_count > 1 and re.fullmatch(
        r"\s*(?:what is|what's) (?:the )?(?:budget|policy|status|total)\s*[?\.]?\s*", query, re.I,
    ):
        return Intent(Route.CLARIFY)
    if document_count > 1 and re.search(r"\b(?:compare|across)\b", query, re.I):
        return Intent(Route.MULTI_DOCUMENT)
    return Intent(Route.DOCUMENT_SUMMARY if summary else Route.SEMANTIC)


@dataclass(frozen=True)
class Evidence:
    chunk: ExperimentalChunk
    text: str
    tokens: int


@dataclass(frozen=True)
class Context:
    evidence: tuple[Evidence, ...]
    tokens: int
    sufficient: bool
    missing_pages: tuple[int, ...]


def evidence_status(query: str, intent: Intent, context: Context) -> str:
    """Predictable sufficiency checks that never widen retrieval scope."""
    if intent.route is Route.CLARIFY or not context.evidence:
        return "abstain"
    identifiers = {match.group().casefold() for match in IDENTIFIER.finditer(query)}
    visible = {match.group().casefold() for entry in context.evidence
               for match in IDENTIFIER.finditer(entry.text)}
    if identifiers and not identifiers.intersection(visible):
        return "abstain"
    if context.missing_pages or not identifiers.issubset(visible):
        return "partial"
    return "available"


def build_context(
    ranked: Sequence[ExperimentalChunk], parents: Mapping[str, ParentContext],
    *, user: str, published: Mapping[str, str], pages: tuple[int, ...] = (),
    token_budget: int = 1200, top_n: int = 8, expand: bool = False,
    published_generations: Mapping[str, str] | None = None,
    measure: Callable[[str], int] = token_count, order: str = "rank",
    drop_overlap: bool = False, expansion_limit: int | None = None, focus_query: str | None = None,
    excerpt_budget: int | None = None, preserve_parts: bool = False,
) -> Context:
    if (not 1 <= token_budget <= 8000 or not 1 <= top_n <= 50
            or order not in {"rank", "page", "diverse"}):
        raise ValueError("Invalid context bounds")
    eligible = [
        chunk for chunk in ranked if chunk.user_id == user
        and published.get(chunk.document_id) == chunk.document_version
        and (published_generations is None or
             published_generations.get(chunk.document_id) == chunk.index_generation)
        and (not pages or chunk.page_number in pages)
    ]
    # Reserve the best child from each requested page before adding extra evidence.
    first_by_page: dict[int, ExperimentalChunk] = {}
    for chunk in eligible:
        if chunk.page_number in pages:
            first_by_page.setdefault(chunk.page_number, chunk)
    priority = [first_by_page[page] for page in pages if page in first_by_page]
    a_priority = {chunk.chunk_id for chunk in priority}
    rest = [chunk for chunk in eligible if chunk.chunk_id not in a_priority]
    if order == "page":
        rest.sort(key=lambda chunk: (chunk.document_id, chunk.page_number or 0))
    if order == "diverse":
        seen = {(chunk.document_id, chunk.page_number) for chunk in priority}
        initial, repeated = [], []
        for chunk in rest:
            key = (chunk.document_id, chunk.page_number)
            (repeated if key in seen else initial).append(chunk)
            seen.add(key)
        rest = initial + repeated
    ordered = priority + rest
    selected: list[Evidence] = []
    fingerprints: set[tuple[str, int | None, str]] = set()
    expanded_parents: set[str] = set()
    used = 0
    budget_for_expansion = max(0, token_budget - sum(measure(chunk.content) for chunk in priority))
    if expansion_limit is not None:
        budget_for_expansion = min(budget_for_expansion, expansion_limit)
    for chunk in ordered:
        fingerprint = (chunk.document_id, chunk.page_number, chunk.content_hash)
        remaining = token_budget - used
        if excerpt_budget is not None:
            remaining = min(remaining, excerpt_budget)
        select_span = coverage_span if preserve_parts else relevant_span
        text = chunk.content if focus_query is None else select_span(focus_query, chunk.content, measure, remaining)
        size = measure(text)
        if not text or fingerprint in fingerprints or used + size > token_budget:
            continue
        if any(
            row.chunk.document_id == chunk.document_id
            and row.chunk.span.page_number == chunk.span.page_number
            and row.chunk.span.block_id == chunk.span.block_id
            and (
                row.chunk.span.start <= chunk.span.start and row.chunk.span.end >= chunk.span.end
                or drop_overlap and chunk.chunk_id not in a_priority and
                min(row.chunk.span.end, chunk.span.end) - max(row.chunk.span.start, chunk.span.start)
                >= 0.75 * (chunk.span.end - chunk.span.start)
            )
            for row in selected
        ):
            continue
        parent = parents.get(chunk.parent_id) if expand else None
        if (
            parent is not None and parent.user_id == user and parent.document_id == chunk.document_id
            and parent.document_version == chunk.document_version and parent.span.page_number == chunk.page_number
            and parent.span.block_id == chunk.span.block_id
            and parent.span.start <= chunk.span.start < chunk.span.end <= parent.span.end
            and parent.text[chunk.span.start - parent.span.start:chunk.span.end - parent.span.start] == chunk.content
            and parent.parent_id not in expanded_parents
        ):
            parent_size = measure(parent.text)
            if used + parent_size <= token_budget and parent_size - size <= budget_for_expansion:
                budget_for_expansion -= parent_size - size
                text, size = parent.text, parent_size
                expanded_parents.add(parent.parent_id)
        selected.append(Evidence(chunk, text, size))
        fingerprints.add(fingerprint)
        used += size
        if len(selected) == top_n:
            break
    present = {row.chunk.page_number for row in selected}
    missing = tuple(page for page in pages if page not in present)
    return Context(tuple(selected), used, bool(selected) and not missing, missing)


@dataclass(frozen=True)
class Claim:
    chunk_id: str
    page: int | None
    document_version: str
    quote: str


def validate_extracts(context: Context, claims: Sequence[Claim]) -> bool:
    """Verify reference and literal evidence for extractive answers."""
    if not context.sufficient or not claims:
        return False
    visible = {item.chunk.chunk_id: item for item in context.evidence}
    for claim in claims:
        item = visible.get(claim.chunk_id)
        if item is None:
            return False
        chunk = item.chunk
        quote = claim.quote.strip()
        if (
            claim.page != chunk.page_number or claim.document_version != chunk.document_version
            or not quote or quote not in chunk.content or quote not in item.text
        ):
            return False
    return True


def cache_namespace(
    *, user: str, published: Mapping[str, str], chunking: str, embedding: str,
    retrieval: str, sparse: str, reranker: str,
    pages: Sequence[int] = (), routing: str = "default", context: str = CONTEXT_VERSION,
    index_generations: Mapping[str, str] | None = None,
) -> str:
    """Version synthetic result-cache fixtures and any future document-derived cache."""
    if index_generations is not None and published.keys() != index_generations.keys():
        raise ValueError("Document versions and index generations must have the same scope")
    pairs = sorted((doc, version, (index_generations or {}).get(doc)) for doc, version in published.items())
    parts = ["retrieval-cache-v2", user, pairs, chunking, embedding, retrieval, sparse, reranker,
             sorted(set(pages)), routing, context]
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()

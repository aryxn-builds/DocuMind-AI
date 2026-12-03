"""A deterministic extractive baseline. The claims are source quotes."""

import re
from dataclasses import dataclass

from app.ai.experimental_context import Claim, Context, Intent, Route, validate_extracts
from app.ai.experimental_ranking import TERMS

STOP_WORDS = frozenset(
    "a an and are can compare did do does find for from has have how in is it of on or the to was what "
    "when where which who will with page pages summary summarize".split()
)


@dataclass(frozen=True)
class ExtractiveAnswer:
    claims: tuple[Claim, ...]
    limitation: str | None = None


def answer_from_context(query: str, intent: Intent, context: Context) -> ExtractiveAnswer:
    if intent.route is Route.CLARIFY:
        return ExtractiveAnswer((), "Specify a document, page or fact to look up.")
    if not context.sufficient:
        return ExtractiveAnswer((), "The available evidence did not cover the request.")

    terms = set(TERMS.findall(query.casefold())) - STOP_WORDS
    options: dict[int | None, tuple[int, Claim]] = {}
    for entry in context.evidence:
        chunk = entry.chunk
        matches = []
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", chunk.content):
            sentence = sentence.strip()
            overlap = len(terms.intersection(TERMS.findall(sentence.casefold())))
            if sentence:
                matches.append((overlap, sentence))
        if not matches:
            continue
        score, sentence = max(matches, key=lambda item: item[0])
        group = chunk.page_number if intent.pages else None
        if group not in options or score > options[group][0]:
            options[group] = score, Claim(chunk.chunk_id, chunk.page_number, chunk.document_version, sentence)
    structural = intent.route in {Route.PAGE, Route.PAGE_COMPARISON, Route.PAGE_SUMMARY}
    minimum = 0 if structural else 2
    needed = intent.pages or (None,)
    if any(page not in options or options[page][0] < minimum for page in needed):
        return ExtractiveAnswer((), "No matching source statement was found for each requested item.")
    claims = tuple(options[page][1] for page in needed)
    if not validate_extracts(context, claims):
        return ExtractiveAnswer((), "A source reference could not be verified.")
    return ExtractiveAnswer(claims)

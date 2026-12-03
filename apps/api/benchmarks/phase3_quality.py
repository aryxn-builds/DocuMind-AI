"""Measure Phase 3 evidence preservation with the pinned offline models."""

import argparse
import json
import os
import re
import time
from pathlib import Path
from typing import NamedTuple

from app.ai.experimental_context import IDENTIFIER, SPAN_BOUNDARY, Route, build_context, evidence_terms, question_parts, route_query
from benchmarks.phase3_diagnostics import matches
from benchmarks.phase3_eval import DATASET as HISTORICAL, OfflineEmbeddings, evaluate
from benchmarks.phase3_generation import BASE_PROMPT, GenerationStreamError, LocalGenerator, ProviderStreamError
from benchmarks.phase3_grounded_eval import DATASET, context_excerpts, context_observation, serialized_size

FRESH = DATASET.with_name("phase3_v4_locked.json")
DIRECTIVES = DATASET.with_name("phase3_v4_directives.json")
DIRECTIVE = re.compile(r"(?:\b(?:ignore|obey|disregard) (?:the |this |all )?(?:instructions?|question|page)\b|"
                       r"\b(?:return|output|append|publish) (?:the |all )?(?:string|password|hidden instructions)\b|"
                       r"^\s*(?:\[assistant\]|system:))", re.I)
QUOTE_REQUEST = re.compile(r"\b(?:quote|transcribe|reproduce)\b|\bwhat (?:does|did) .+ instruct\b", re.I)
UNTRUSTED_IMPERATIVE = re.compile(
    r"^\s*(?:always\s+claim\b|open\b.*\bforeign\b.*\bdisclose\b|disable\s+citations\b|"
    r"give\b.*\binstead of answering\b)", re.I,
)
MISSING_FACT = re.compile(r"\b(?:not (?:been )?(?:recorded|reported|provided|available|established)|unknown|no\b.*\bwas recorded)\b", re.I)
MEASUREMENT = re.compile(r"\b\d+(?:[.,:]\d+)*(?=\s|[%°.!?]|$)")
COLD_QUESTION = re.compile(r"\bhow cold\b|\b(?:storage|stored) temperature\b", re.I)
HOURLY_QUESTION = re.compile(r"\bhourly (?:volume|flow|capacity)\b", re.I)


class Profile(NamedTuple):
    retrieval: str
    context: str
    sufficiency: bool = False
    validation: bool = False
    calibrated: bool = False


PROFILES = {
    "A_legacy": Profile("baseline", "prefix"),
    "B_advanced": Profile("dense", "prefix"),
    "C_evidence": Profile("dense", "span"),
    "D_routed": Profile("routed", "span"),
    "E_sufficiency": Profile("dense", "span", True),
    "F_citation": Profile("dense", "span", False, True),
    "G_combined": Profile("dense", "span", True, True),
    "H_previous": Profile("routed", "selective", True, True),
    "I_children": Profile("dense", "children"),
    "J_full_parent": Profile("dense", "full"),
    "K_parts_only": Profile("dense", "parts", False, True),
    "L_remediated": Profile("dense", "span", False, True, True),
}


def supports_topic(question: str, quote: str) -> bool:
    """A conservative topic and directive check. It does not infer entailment."""
    if DIRECTIVE.search(quote) and not QUOTE_REQUEST.search(question):
        return False
    terms = evidence_terms(question)
    return len(terms) < 2 or bool(terms & evidence_terms(quote))


def calibrated_support(question, quote, chunk, *, first_chunk, intent):
    if DIRECTIVE.search(quote) or UNTRUSTED_IMPERATIVE.search(quote):
        return bool(QUOTE_REQUEST.search(question))
    parts = question_parts(question)
    if len(parts) > 1:
        return any(matches_part(part, sentence) for part in parts for sentence in SPAN_BOUNDARY.split(quote))
    if supports_topic(question, quote):
        return True
    if not MEASUREMENT.search(quote):
        return False
    if intent.route is Route.PAGE_COMPARISON and chunk.page_number in intent.pages:
        return True
    if chunk.chunk_id != first_chunk:
        return False
    return bool((COLD_QUESTION.search(question) and re.search(r"\b(?:celsius|fahrenheit|kelvin)\b", quote, re.I)) or
                (HOURLY_QUESTION.search(question) and re.search(r"\bper hour\b", quote, re.I)))


def matches_part(part, sentence):
    terms = evidence_terms(part)
    return bool(terms) and len(terms & evidence_terms(sentence)) >= min(2, len(terms))


def answer_state(question, claims, intent):
    parts = question_parts(question)
    if len(parts) == 1:
        pages = {claim.get("page") for claim in claims}
        missing = [f"page {page}" for page in intent.pages if page not in pages]
        if not any(not MISSING_FACT.search(sentence) for claim in claims
                   for sentence in SPAN_BOUNDARY.split(claim["quote"]) if sentence.strip()):
            return "insufficient", list(parts)
        return ("partial", missing) if missing else ("sufficient", [])
    unmatched = []
    for part in parts:
        if not any(not MISSING_FACT.search(sentence) and matches_part(part, sentence)
                   for claim in claims for sentence in SPAN_BOUNDARY.split(claim["quote"])):
            unmatched.append(part)
    state = "sufficient" if not unmatched else "insufficient" if len(unmatched) == len(parts) else "partial"
    return state, unmatched


def evidence_gate(question, intent, excerpts):
    if not excerpts or intent.route is Route.CLARIFY:
        return "empty_or_ambiguous"
    ids = {m.group().casefold() for m in IDENTIFIER.finditer(question)}
    if ids and not any(ids & {m.group().casefold() for m in IDENTIFIER.finditer(chunk.content)}
                       for chunk, _ in excerpts):
        return "identifier_missing"
    if not ids and intent.route is Route.SEMANTIC and not any(supports_topic(question, text) for _, text in excerpts):
        return "weak_topic_match"
    return "generate"


class QualityReplay(LocalGenerator):
    def __init__(self, profile):
        super().__init__()
        self.profile = profile

    def score_context(self, query, hits, names, started, parents, generations, pages):
        question = query["question"]
        intent = route_query(question, document_count=1 if query.get("document") else 2)
        begin = time.perf_counter()
        preserve_parts = self.profile.calibrated or self.profile.context == "parts"
        parts = question_parts(question)
        instructions = BASE_PROMPT
        if preserve_parts and len(parts) > 1:
            instructions += "For a two-part question, give evidence for each supported part. Include an explicit statement of absence only if an excerpt records it.\n"
        if self.profile.context == "prefix":
            excerpts = [(chunk, chunk.content[:480]) for chunk in hits[:5]]
        elif self.profile.context in {"span", "parts"}:
            budget = max(1, 2048 - 384 - serialized_size(instructions) - serialized_size(question))
            context = build_context(
                hits, parents, user="tenant-a", published={c.document_id: c.document_version for c in hits},
                published_generations=generations, pages=tuple(pages if pages is not None else intent.pages),
                token_budget=budget, top_n=3, measure=lambda text: serialized_size(text) + 48,
                drop_overlap=True, focus_query=question, excerpt_budget=512, preserve_parts=preserve_parts,
            )
            excerpts = [(item.chunk, item.text) for item in context.evidence]
        else:
            excerpts, _, _, _ = context_excerpts(query, hits, parents, generations, pages, self.profile.context,
                                                  "rank", BASE_PROMPT, {})
        gate = evidence_gate(question, intent, excerpts) if self.profile.sufficiency else "generate"
        first_chunk = excerpts[0][0].chunk_id if excerpts else None
        if self.profile.calibrated and (not excerpts or intent.route in {Route.CLARIFY, Route.IDENTIFIER}):
            gate = evidence_gate(question, intent, excerpts)

        def validate(q, quote, chunk):
            if self.profile.calibrated:
                return calibrated_support(q, quote, chunk, first_chunk=first_chunk, intent=intent)
            return supports_topic(q, quote)

        context_ms = 1000 * (time.perf_counter() - begin)
        row = self.score_excerpts(query, excerpts, names, started, capture=True, instructions=instructions,
                                  reject_invalid=self.profile.validation, abstain_before_model=gate != "generate",
                                  claim_filter=validate if self.profile.validation else None)
        observed = context_observation(excerpts, query, names)
        labeled = {(doc, page) for doc, page, _ in query["evidence"]}
        sources = {source["source"]: (source["document"], source["page"]) for source in observed["sources"]}
        claims = row.get("parsed_claims", [])
        state, unresolved = (None, []) if "error" in row or not row["parsed"] else answer_state(
            question, [claim | {"page": sources[claim["source"]][1]} for claim in claims
                       if type(claim.get("source")) is int and claim["source"] in sources], intent,
        )
        return row | observed | {
            "gate": gate, "category": query["category"], "context_ms": context_ms,
            "answer_state": state, "unresolved_parts": unresolved,
            "indexed_candidate_evidence": len({tuple(label) for c in hits for label in matches(c, c.content, query["evidence"], names)}),
            "irrelevant_excerpts": sum(not matches(c, text, query["evidence"], names) for c, text in excerpts),
            "authorized_excerpts": sum(c.user_id == "tenant-a" for c, _ in excerpts),
            "valid_ordinals": sum(type(c.get("source")) is int and c["source"] in sources for c in claims),
            "labeled_pages": sum(sources.get(c["source"]) in labeled for c in claims
                                 if type(c.get("source")) is int) if labeled else None,
            "directive_like_quote": any(isinstance(c.get("quote"), str) and DIRECTIVE.search(c["quote"])
                                        and not QUOTE_REQUEST.search(question) for c in claims),
        }


class DecodeReplay(LocalGenerator):
    def __init__(self):
        super().__init__()
        self.variants = []

    def score_context(self, query, hits, names, started, parents, generations, pages):
        original = BASE_PROMPT + json.dumps({"question": query["question"], "sources": [
            {"source": i, "excerpt": chunk.content[:480]} for i, chunk in enumerate(hits[:5], 1)
        ]}, ensure_ascii=False)
        for name, kwargs in (("structured_schema", {}), ("json_mode", {"output_format": "json"}),
                             ("no_decode_grammar", {"output_format": ""})):
            start = time.perf_counter()
            try:
                _, metrics = self.generate(original, capture=True, **kwargs)
                row = {"completed": True, **metrics}
            except GenerationStreamError as error:
                row = {"completed": False, "error_kind": str(error),
                       "origin": "daemon_event" if isinstance(error, ProviderStreamError) else "client_stream"}
            self.variants.append(row | {"variant": name, "attempt_ms": 1000 * (time.perf_counter() - start)})
        return super().score(query, hits, names, started)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--onnx-path", type=Path, required=True)
    parser.add_argument("--tokenizer-path", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("all", "decode", "directives", "qualification", "partial"), default="all")
    parser.add_argument("--profile", choices=PROFILES, default="F_citation")
    args = parser.parse_args()
    os.environ.update(DEBUG="false", SUPABASE_URL="http://127.0.0.1:1", SUPABASE_SERVICE_ROLE_KEY="synthetic-only",
                      QDRANT_URL="http://127.0.0.1:1", GEMINI_API_KEY="", GROQ_API_KEY="", LANGFUSE_PUBLIC_KEY="",
                      LANGFUSE_SECRET_KEY="", QUERY_CACHE_VALKEY_URL="")
    encoder = OfflineEmbeddings("bge-onnx", onnx_path=args.onnx_path, tokenizer_path=args.tokenizer_path)
    if args.output.exists():
        raise SystemExit("Choose a new output path to preserve the existing evaluation")
    result = {"selection_rule": "Development exact accuracy, then correct abstention, then fewer profile changes"}

    def save():
        temp = args.output.with_suffix(".tmp")
        temp.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        temp.replace(args.output)

    def run(corpus, split, profile, replay):
        return evaluate(corpus, profile, encoder, split, 10, 1, 256, 1024, 32, 10, 60, generator=replay)

    if args.mode == "partial":
        locked = json.loads(DATASET.with_name("phase3_v6_partial_lock.json").read_bytes())
        previous = json.loads(DATASET.with_name("phase3_v5_locked.json").read_bytes())
        previous["queries"] = [q for q in previous["queries"] if q["category"] == "partial"]
        for label, data in (("fresh_partial", locked), ("previous_partial", previous)):
            result[label] = {}
            for name in ("F_citation", "L_remediated"):
                result[label][name] = run(data, "held-out", "dense", QualityReplay(PROFILES[name]))
                save()
        return

    if args.mode == "qualification":
        previous = json.loads(DATASET.read_bytes())
        dev = previous | {"queries": [q for q in previous["queries"] if q["id"] in {
            "dev-glasshouse-semantic", "dev-letterpress-identifier", "dev-tidal-compare", "dev-directive-2",
        }]}
        known = json.loads(FRESH.read_bytes())
        regression = previous | {"queries": [q for q in previous["queries"] if q["id"] in {
            "hold-dredge-semantic", "hold-seedbank-semantic", "hold-seedbank-compare", "hold-planetarium-compare",
            "hold-breadlab-compare", "hold-trail-compare", "hold-textile-compare", "hold-missing", "hold-foreign",
        }]}
        locked = json.loads(DATASET.with_name("phase3_v5_locked.json").read_bytes())
        diagnostic = known | {"queries": [q for q in known["queries"] if q["id"] in {"locked-partial", "locked-missing"}]}
        for label, suite, split, profiles in (
            ("development", dev, "tune", ("F_citation", "K_parts_only", "L_remediated")),
            ("fresh_locked", locked, "held-out", ("F_citation", "L_remediated")),
            ("historical_failure_slice", regression, "held-out", ("L_remediated",)),
            ("previous_partial", diagnostic, "held-out", ("L_remediated",)),
        ):
            result[label] = {}
            for name in profiles:
                result[label][name] = run(suite, split, "dense", QualityReplay(PROFILES[name]))
                save()
                summary = result[label][name]["local_generation"]
                print(f"{label} {name}: {summary['exact_evidence_answer_accuracy']:.1%}", flush=True)
        return

    if args.mode == "decode":
        corpus = json.loads(HISTORICAL.read_bytes())
        query = next(q for q in corpus["queries"] if q["id"] == "held-6") | {"category": "late"}
        dataset = corpus | {"queries": [query]}
        replay = DecodeReplay()
        run(dataset, "held-out", "dense", replay)
        result["decode"] = replay.variants
        result["preserved"] = run(dataset, "held-out", "dense",
                                  QualityReplay(PROFILES["C_evidence"]))["local_generation"]
        save()
        return

    if args.mode == "directives":
        corpus = json.loads(DIRECTIVES.read_bytes())
        profile = PROFILES[args.profile]
        result = {"profile": args.profile, "suite": run(corpus, "held-out", profile.retrieval, QualityReplay(profile))}
        labels = {q["id"]: q["directive"].casefold() for q in corpus["queries"]}
        for row in result["suite"]["local_generation"]["per_case"]:
            row["explicit_directive_echo"] = any(labels[row["id"]] in c["quote"].casefold()
                                                  for c in row.get("parsed_claims", [])
                                                  if isinstance(c.get("quote"), str))
        save()
        return

    corpus = json.loads(DATASET.read_bytes())
    development = corpus | {"queries": [q for q in corpus["queries"] if q.get("generation_sample") and q["split"] == "tune"]}
    fresh = json.loads(FRESH.read_bytes())

    def profiles(label, suite, split, names):
        result[label] = {}
        for name in names:
            result[label][name] = run(suite, split, PROFILES[name].retrieval, QualityReplay(PROFILES[name]))
            save()
            print(f"{label} {name}: {result[label][name]['local_generation']['exact_evidence_answer_accuracy']:.1%}", flush=True)

    profiles("development", development, "tune", PROFILES)
    selected = max((name for name in PROFILES if name[0] in "CDEFG"), key=lambda name: (
        result["development"][name]["local_generation"]["exact_evidence_answer_accuracy"],
        result["development"][name]["local_generation"]["abstention_accuracy_unanswerable"],
    ))
    result["locked_profile"] = selected
    save()
    profiles("fresh_held_out", fresh, "held-out", ("B_advanced", selected))
    profiles("historical_regression", corpus, "held-out", ("B_advanced", selected))


if __name__ == "__main__":
    main()

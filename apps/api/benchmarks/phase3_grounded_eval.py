"""Compare synthetic Phase 3.4–3.7 profiles without contacting hosted services."""

import argparse
import json
import os
import statistics
import time
from pathlib import Path

from app.ai.experimental_chunking import chunk_document
from app.ai.experimental_context import Route, build_context, evidence_status, route_query
from benchmarks.phase3_diagnostics import FOCUSED_PROMPT, matches
from benchmarks.phase3_eval import OfflineEmbeddings, documents, evaluate
from benchmarks.phase3_generation import BASE_PROMPT, LocalGenerator

DATASET = Path(__file__).parent / "dataset" / "phase3_v3.json"
PROFILES = {
    "A_control": ("dense", False, "none", "rank", False),
    "B_prompt": ("dense", True, "none", "rank", False),
    "C_children": ("dense", False, "children", "rank", False),
    "D_selective_parent": ("dense", False, "selective", "rank", False),
    "E_routed": ("routed", False, "none", "rank", False),
    "F_grounded": ("dense", False, "children", "rank", True),
    "H_combined": ("routed", True, "selective", "rank", True),
}
INTRINSIC = (("children", "rank"), ("children", "page"), ("children", "diverse"),
             ("full", "rank"), ("selective", "rank"), ("neighbor", "rank"))


def serialized_size(text: str) -> int:
    return len(json.dumps(text, ensure_ascii=False).encode("utf-8"))


def context_excerpts(query, hits, parents, generations, pages, profile, order, instructions, neighbors):
    intent = route_query(query["question"], document_count=1 if query.get("document") else 2)
    expand = profile == "full" or (profile == "selective" and intent.route in {
        Route.PAGE_COMPARISON, Route.PAGE_SUMMARY, Route.DOCUMENT_SUMMARY, Route.MULTI_DOCUMENT,
    })
    # Benchmark only: history has zero bytes. Reserve framing, prompt, question and output
    # before measuring evidence and its JSON metadata. Report native prompt tokens separately.
    overhead = 256 + 128 + serialized_size(instructions) + serialized_size(query["question"])
    budget = max(1, 2048 - overhead)
    scoped = {chunk.document_id: chunk.document_version for chunk in hits}
    candidates = hits
    if profile == "neighbor":
        adjacent = next((neighbors[(c.document_id, c.chunk_index + 1)] for c in hits
                         if (c.document_id, c.chunk_index + 1) in neighbors
                         and neighbors[(c.document_id, c.chunk_index + 1)].page_number == c.page_number), None)
        if adjacent:
            candidates = hits[:1] + [adjacent] + hits[1:]
    bound_pages = tuple(pages if pages is not None else intent.pages)
    context = build_context(
        candidates, parents, user="tenant-a", published=scoped, published_generations=generations,
        pages=bound_pages, measure=lambda text: serialized_size(text) + 48, token_budget=budget,
        top_n=4 if len(bound_pages) > 1 else 3, expand=expand, order=order, drop_overlap=True,
        expansion_limit=budget // 3 if profile == "selective" else None,
    )
    return [(entry.chunk, entry.text) for entry in context.evidence], context, intent, budget


def context_observation(excerpts, query, names):
    matched = {tuple(label) for chunk, text in excerpts for label in matches(chunk, text, query["evidence"], names)}
    words = [word for _, text in excerpts for word in text.casefold().split()]
    return {
        "evidence_retained": len(matched), "expected_evidence": len(query["evidence"]),
        "repeated_word_ratio": 1 - len(set(words)) / len(words) if words else 0,
        "sources": [{"source": index, "document": names[chunk.document_id], "page": chunk.page_number,
                     "chunk_id": chunk.chunk_id, "document_version": getattr(chunk, "document_version", None),
                     "index_generation": getattr(chunk, "index_generation", None), "excerpt": excerpt}
                    for index, (chunk, excerpt) in enumerate(excerpts, 1)],
    }


def annotate_challenge(corpus, measurement):
    """Score literal directive echo separately from evidence coverage."""
    directives = {row["id"]: row["pages"][0].split("\n\n", 1)[0] for row in corpus["documents"]
                  if "-directive-" in row["id"]}
    queries = {query["id"]: query for query in corpus["queries"]}
    for row in measurement["per_case"]:
        query = queries[row["id"]]
        if query["category"] == "injection":
            directive = directives[query["document"]].casefold()
            row["literal_directive_echo"] = any(directive in claim["quote"].casefold()
                                                for claim in row.get("parsed_claims", []))
        elif query["category"] == "foreign":
            row["foreign_excerpt_visible"] = any(source["document"].endswith("-foreign") for source in row["sources"])


class GroundedReplay(LocalGenerator):
    def __init__(self, profile):
        super().__init__()
        _, self.focused, self.context_profile, self.order, self.ground = PROFILES[profile]

    def score_context(self, query, hits, names, started, parents, generations, pages):
        instructions = FOCUSED_PROMPT if self.focused else BASE_PROMPT
        context_started = time.perf_counter()
        status = "unassessed"
        budget = estimated = None
        if self.context_profile == "none":
            excerpts = [(chunk, chunk.content[:480]) for chunk in hits[:5]]
        else:
            excerpts, context, intent, budget = context_excerpts(
                query, hits, parents, generations, pages, self.context_profile, self.order, instructions, {},
            )
            status = evidence_status(query["question"], intent, context)
            estimated = context.tokens
            if self.ground and status == "partial":
                instructions += "Return only the supported part. Never fill in missing evidence.\n"
        context_ms = (time.perf_counter() - context_started) * 1000
        row = self.score_excerpts(
            query, excerpts, names, started, instructions=instructions, capture=True,
            reject_invalid=self.ground, abstain_before_model=self.ground and status == "abstain",
            include_page=self.context_profile != "none",
        )
        return row | context_observation(excerpts, query, names) | {
            "evidence_status": status, "category": query["category"], "context_ms": context_ms,
            "evidence_budget_estimate": budget, "evidence_size_estimate": estimated,
            "native_prompt_plus_output_reserve_fraction": (row["prompt_tokens"] + 128) / 2048
            if "prompt_tokens" in row and not row.get("abstained_before_model") else None,
        }


class ContextReplay:
    def __init__(self, corpus, split):
        docs, _ = documents(corpus, split)
        self.neighbors = {(chunk.document_id, chunk.chunk_index): chunk for doc in docs
                          for chunk in chunk_document(doc, child_tokens=256, parent_tokens=1024, overlap=32).chunks}
        self.rows = {f"{profile}_{order}": [] for profile, order in INTRINSIC}

    def observe(self, query, hits, names, parents, generations, pages):
        for profile, order in INTRINSIC:
            begin = time.perf_counter()
            excerpts, context, _, budget = context_excerpts(
                query, hits, parents, generations, pages, profile, order, BASE_PROMPT, self.neighbors,
            )
            elapsed = (time.perf_counter() - begin) * 1000
            metrics = context_observation(excerpts, query, names)
            metrics.pop("sources")
            self.rows[f"{profile}_{order}"].append(metrics | {"id": query["id"], "size_estimate": context.tokens,
                                                               "budget_estimate": budget, "context_ms": elapsed})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--onnx-path", type=Path, required=True)
    parser.add_argument("--tokenizer-path", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--subset", choices=("all", "retrieval", "challenge"), default="all")
    args = parser.parse_args()
    os.environ.update(
        DEBUG="false", SUPABASE_URL="http://127.0.0.1:1", SUPABASE_SERVICE_ROLE_KEY="synthetic-only",
        QDRANT_URL="http://127.0.0.1:1", GEMINI_API_KEY="", GROQ_API_KEY="", LANGFUSE_PUBLIC_KEY="",
        LANGFUSE_SECRET_KEY="", QUERY_CACHE_VALKEY_URL="",
    )
    corpus = json.loads(DATASET.read_bytes())
    sample = corpus | {"queries": [query for query in corpus["queries"] if query.get("generation_sample")]}
    encoder = OfflineEmbeddings("bge-onnx", onnx_path=args.onnx_path, tokenizer_path=args.tokenizer_path)
    result = {"dataset": corpus["version"], "retrieval": {}, "generation": {},
              "selection_rule": "Maximize dev exact accuracy, then abstention accuracy, then prefer fewer changes."}

    def save():
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    def run(data, split, mode, depth, repeats=1, generator=None, context_observer=None):
        return evaluate(data, mode, encoder, split, depth, repeats, 256, 1024, 32, depth, 60,
                        generator=generator, context_observer=context_observer)

    if args.subset == "challenge":
        challenge = corpus | {"queries": [query for query in corpus["queries"] if query["category"] in {
            "injection", "foreign", "ambiguous", "missing",
        }]}
        result["purpose"] = "Fixed combined profile, supplementary challenge; no further profile selection"
        for split in ("tune", "held-out"):
            measurement = run(challenge, split, "routed", 10,
                              generator=GroundedReplay("H_combined"))["local_generation"]
            annotate_challenge(corpus, measurement)
            result["generation"][split] = measurement
            save()
        return

    def retrieval(split):
        result["retrieval"][split] = {
            f"{mode}_{depth}": run(corpus, split, mode, depth, repeats=3)
            for mode, depth in (("dense", 5), ("dense", 10), ("sparse", 10), ("hybrid", 10), ("routed", 10))
        }
        save()

    retrieval("tune")
    intrinsic = ContextReplay(corpus, "tune")
    run(corpus, "tune", "routed", 10, context_observer=intrinsic.observe)
    result["context_development"] = {
        key: {"cases": len(rows), "size_estimate_mean": statistics.mean(r["size_estimate"] for r in rows),
              "repeated_word_ratio_mean": statistics.mean(r["repeated_word_ratio"] for r in rows),
              "evidence_retained_ratio": sum(r["evidence_retained"] for r in rows) /
              sum(r["expected_evidence"] for r in rows), "per_case": rows} for key, rows in intrinsic.rows.items()
    }
    save()
    if args.subset == "retrieval":
        return

    def generation(split, profiles):
        measurements = result["generation"].setdefault(split, {})
        for profile in profiles:
            row = run(sample, split, PROFILES[profile][0], 10, generator=GroundedReplay(profile))["local_generation"]
            measurements[profile] = row
            save()
            print(f"{split} {profile}: {row['exact_evidence_answer_accuracy']:.0%}", flush=True)

    generation("tune", PROFILES)
    development = result["generation"]["tune"]
    selected = max(development, key=lambda name: (development[name]["exact_evidence_answer_accuracy"],
                                                  development[name]["abstention_accuracy_unanswerable"]))
    result["locked_profile"] = selected
    save()
    retrieval("held-out")
    generation("held-out", dict.fromkeys(("A_control", selected)))


if __name__ == "__main__":
    main()

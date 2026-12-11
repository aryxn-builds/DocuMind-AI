"""Run the synthetic OCR qualification locally from apps/api.

No hosted services are used. The real application pipeline uses Qdrant Local
and fixture implementations of the storage and authoritative repository calls.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import multiprocessing
import os
import platform
import re
import subprocess
import unicodedata
import uuid
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import asdict
from hashlib import file_digest, sha256
from importlib.metadata import version
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from types import ModuleType
from unittest.mock import patch

import psutil
import pymupdf
from ocr_corpus import corpus, negative_cases, questions
from ocr_heldout import native_cases, positive_cases, unreadable_cases
from qdrant_client import QdrantClient, models

from app.ai.adapters import pdf_adapter
from app.ai.chunker import Chunker
from app.ai.embedding_profile import BGE
from app.ai.processing_orchestrator import InvalidDocument, LeaseLost, ProcessingOrchestrator
from app.ai.qdrant_service import QdrantService
from app.core.config import settings
from app.ingestion_worker import _stop_child, classify_failure
from app.repositories import chunk_repository, document_repository, job_repository
from app.schemas.chat import SearchRequest
from app.services import storage_service
from app.services.rag_service import _revalidate_evidence
from app.services.retrieval_service import RetrievalService

MIB = 1024**2
OWNER = str(uuid.uuid5(uuid.NAMESPACE_DNS, "ocr-benchmark-owner.example.invalid"))
OTHER = str(uuid.uuid5(uuid.NAMESPACE_DNS, "ocr-benchmark-other.example.invalid"))
PDF = "application/pdf"


def summary(values):
    values = sorted(values)
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "min": values[0],
        "p50": median(values),
        "p95": values[math.ceil(0.95 * len(values)) - 1],
        "mean": mean(values),
        "max": values[-1],
    }


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def contains(text, term):
    return re.search(r"(?<!\w)" + re.escape(normalize(term)) + r"(?!\w)", text) is not None


def distance(reference, recognized):
    row = list(range(len(recognized) + 1))
    for i, expected in enumerate(reference, 1):
        current = [i]
        for j, observed in enumerate(recognized, 1):
            current.append(min(row[j] + 1, current[-1] + 1, row[j - 1] + (expected != observed)))
        row = current
    return row[-1]


def score_page(label, text):
    reference, observed = normalize(label.transcript), normalize(text)
    ordered = [observed.find(normalize(marker)) for marker in label.reading_order]
    fields = [
        bool(
            re.search(
                r"(?<!\w)"
                + re.escape(normalize(key))
                + r"\s*[:|]?\s*"
                + re.escape(value)
                + r"(?![\w.])",
                observed,
            )
        )
        for key, value in label.numeric_fields
    ]
    return {
        "page": label.page,
        "success": bool(observed),
        "character_edits": distance(reference, observed),
        "characters": len(reference),
        "word_edits": distance(reference.split(), observed.split()),
        "words": len(reference.split()),
        "numeric_correct": sum(fields),
        "numeric_fields": len(fields),
        "terms_found": sum(contains(observed, term) for term in label.reference_terms),
        "terms": len(label.reference_terms),
        "order_missing": -1 in ordered,
        "order_inverted": -1 not in ordered and ordered != sorted(ordered),
    }


def aggregate(rows):
    def ratio(numerator, denominator):
        return sum(row[numerator] for row in rows) / sum(row[denominator] for row in rows)

    cer = ratio("character_edits", "characters")
    return {
        "pages": len(rows),
        "page_successes": sum(r["success"] for r in rows),
        "cer": cer,
        "wer": ratio("word_edits", "words"),
        "character_accuracy": 1 - cer if cer <= 1 else None,
        "numeric_accuracy": ratio("numeric_correct", "numeric_fields"),
        "term_coverage": ratio("terms_found", "terms"),
        "reading_order_missing": sum(r["order_missing"] for r in rows),
        "reading_order_inverted": sum(r["order_inverted"] for r in rows),
    }


def extract(data, enabled):
    page_times = {}
    underlying = pdf_adapter.extract_scanned_page

    def timed(page, budget):
        start = perf_counter()
        try:
            return underlying(page, budget)
        finally:
            page_times[page.number + 1] = (perf_counter() - start) * 1000

    process = psutil.Process()
    started, cpu = perf_counter(), process_time()
    with (
        patch.object(settings, "local_ocr_enabled", enabled),
        patch.object(pdf_adapter, "extract_scanned_page", timed),
    ):
        error = None
        try:
            document = pdf_adapter.PdfAdapter(
                "fixture", OWNER, "fixture.pdf", PDF, "Synthetic"
            ).parse(data)
        except RuntimeError as exc:
            document = None
            error = type(exc.__cause__).__name__
    stats = {
        "extract_ms": (perf_counter() - started) * 1000,
        "cpu_ms": (process_time() - cpu) * 1000,
        "ocr_page_ms": page_times,
        "error": error,
        "peak_rss_mib_cumulative": getattr(process.memory_info(), "peak_wset", None),
    }
    if stats["peak_rss_mib_cumulative"] is not None:
        stats["peak_rss_mib_cumulative"] /= MIB
    return document, stats


def recognize(case):
    doc, run = extract(case.scanned, True)
    run.update(document=case.name, category=case.category, style=case.style)
    recognized = defaultdict(list)
    run["orientation"] = []
    if doc:
        assert doc.processing_metadata["local_ocr_pages"] == [
            label.page for label in case.pages if label.scanned
        ]
        run["orientation"] = doc.processing_metadata.get("local_ocr_details", [])
        for block in doc.blocks:
            if block.metadata.get("extraction") == "local_ocr":
                recognized[block.page_number].append(block.content)
        started = perf_counter()
        chunks = Chunker().chunk(doc)
        run["chunk_ms"] = (perf_counter() - started) * 1000
        for page, parts in recognized.items():
            by_page = [chunk.content for chunk in chunks if chunk.page_number == page]
            assert normalize(" ".join(parts)) == normalize(" ".join(by_page)), (case.name, page)
    run["pages"] = [
        score_page(label, " ".join(recognized[label.page])) for label in case.pages if label.scanned
    ]
    return run


def heldout_measurements():
    positives = []
    for fixture in positive_cases():
        result = recognize(fixture.case)
        result["expected_rotation"] = fixture.expected_rotation
        result["sha256"] = sha256(fixture.case.scanned).hexdigest()
        result["labels"] = [asdict(label) for label in fixture.case.pages]
        orientations = result["orientation"]
        result["correct_rotation"] = bool(
            orientations and orientations[0]["rotation"] == fixture.expected_rotation
        )
        positives.append(result)
    native = []
    for name, pdf in native_cases():
        document, run = extract(pdf, True)
        native.append(
            {
                "name": name,
                "sha256": sha256(pdf).hexdigest(),
                "native_success": document is not None,
                "ocr_triggered": bool(run["ocr_page_ms"]),
            }
        )
    return {"positive": positives, "native": native}


def _max_worker_child(data, tessdata, bge, output):
    settings.embedding_provider = "bge"
    settings.local_ocr_enabled = True
    settings.local_ocr_tessdata_dir = tessdata
    settings.bge_artifact_dir = bge
    with ExitStack() as stack:
        pipeline = IsolatedPipeline(stack)
        job = pipeline.make_job("maximum_workload", "scanned", data)
        result = pipeline.ingest(job)
        metadata = pipeline.docs[job["document_id"]]["metadata"]
        peak = getattr(psutil.Process().memory_info(), "peak_wset", None)
        result.update(
            peak_rss_mib=peak / MIB if peak else None,
            orientation=metadata.get("local_ocr_details", []),
            ocr_pages=metadata["local_ocr_pages"],
            raster_pixels_per_page=2778 * 2778,
        )
        output.send(result)


def max_worker_sample(tessdata, bge):
    # Ten distinct pages near the per-page limit. Rotate the actual
    # pixels in the source PDF so all four candidates are exercised.
    with pymupdf.open() as fixture:
        for index in range(10):
            with pymupdf.open() as source:
                page = source.new_page(width=1000, height=1000)
                page.insert_text((65, 115), f"Warehouse load test page {index + 1}", fontsize=32)
                page.insert_text(
                    (65, 180), "The carrier received the package at the service desk.", fontsize=26
                )
                image = page.get_pixmap(dpi=200)
                output = fixture.new_page(width=1000, height=1000)
                output.insert_image(output.rect, pixmap=image, rotate=180)
        data = fixture.tobytes(deflate=True)
    ctx = multiprocessing.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    child = ctx.Process(target=_max_worker_child, args=(data, tessdata, bge, send), daemon=True)
    started = perf_counter()
    child.start()
    send.close()
    try:
        child.join(settings.processing_timeout_seconds)
        if child.exitcode != 0 or not receive.poll():
            raise RuntimeError(f"Maximum OCR workload did not complete. Exit code {child.exitcode}")
        result = receive.recv()
        result.update(
            spawn_elapsed_ms=(perf_counter() - started) * 1000,
            fixture_bytes=len(data),
            hard_deadline_seconds=settings.processing_timeout_seconds,
        )
        return result
    finally:
        _stop_child(child)
        child.close()
        receive.close()


def recognition_summary(runs):
    result = aggregate([row for run in runs for row in run["pages"]])
    result.update(
        {
            "documents": len(runs),
            "document_successes": sum(not run["error"] for run in runs),
            "ocr_page_ms": summary(
                [elapsed for run in runs for elapsed in run["ocr_page_ms"].values()]
            ),
            "extract_ms": summary([run["extract_ms"] for run in runs]),
            "cpu_ms": summary([run["cpu_ms"] for run in runs]),
            "peak_rss_mib_cumulative": max((run["peak_rss_mib_cumulative"] or 0) for run in runs)
            or None,
            "pages_per_minute": 60_000
            * result["page_successes"]
            / sum(run["extract_ms"] for run in runs),
        }
    )
    return result


class IsolatedPipeline:
    """Bridge the real worker/orchestrator application calls to fixture state."""

    def __init__(self, stack):
        self.docs, self.chunks, self.data = {}, {}, {}
        self.progress_allowed = True
        self.finish_allowed = True
        self.timings = {}
        self.client = QdrantClient(":memory:")
        stack.callback(self.client.close)
        self.client.create_collection(
            BGE.collection, models.VectorParams(size=BGE.dimension, distance=models.Distance.COSINE)
        )
        vector_service = QdrantService(BGE, client=self.client)
        self._timed(stack, vector_service, "upsert", "index_upsert_ms")
        self._timed(stack, vector_service, "verify_bge_generation", "index_verify_ms")
        self.worker = ProcessingOrchestrator()
        self.worker.qdrant_service = vector_service
        self.retrieval = RetrievalService()
        self.retrieval.qdrant_service = vector_service
        self._timed(stack, self.worker.embedding_service, "embed", "embedding_ms")
        self._timed(stack, self.worker.chunker, "chunk", "chunking_ms")
        self._timed(stack, pdf_adapter.PdfAdapter, "parse", "parse_ms")
        stack.enter_context(
            patch.object(job_repository, "progress", lambda *_: self.progress_allowed)
        )
        stack.enter_context(patch.object(job_repository, "finish", self.finish))
        stack.enter_context(
            patch.object(document_repository, "ready_vector_generations", self.ready)
        )
        stack.enter_context(patch.object(chunk_repository, "get_chunks_by_ids", self.read_chunks))
        stack.enter_context(patch.object(storage_service, "get_uploaded_object", self.object_info))
        stack.enter_context(
            patch.object(storage_service, "download_document", lambda path, **_: self.data[path])
        )

    def _timed(self, stack, target, method, name):
        original = getattr(target, method)

        def call(*args, **kwargs):
            start = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                self.timings[name] = (perf_counter() - start) * 1000

        stack.enter_context(patch.object(target, method, call))

    def make_job(self, name, mode, data, attempt=1):
        owner = OTHER if mode == "native" else OWNER
        doc = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{mode}/{name}.example.invalid"))
        generation = str(uuid.uuid5(uuid.UUID(doc), str(attempt)))
        path = f"{owner}/{doc}/fixture.pdf"
        self.data[path] = data
        return {
            "document_id": doc,
            "user_id": owner,
            "attempt_id": generation,
            "job_id": str(uuid.uuid5(uuid.UUID(doc), "job")),
            "file_type": PDF,
            "file_path": path,
            "title": name,
            "file_size_bytes": len(data),
        }

    def object_info(self, path, user_id, **_):
        return {"owner_id": user_id, "metadata": {"size": len(self.data[path]), "mimetype": PDF}}

    def finish(self, job, *, chunks, metadata, **_):
        if not self.finish_allowed:
            return False
        doc_id, generation = job["document_id"], job["attempt_id"]
        doc = {
            "id": doc_id,
            "ingestion_generation": generation,
            "bge_generation": generation,
            "user_id": job["user_id"],
            "title": job["title"],
            "file_path": job["file_path"],
            "metadata": metadata,
        }
        self.docs[doc_id] = doc
        for chunk in chunks:
            self.chunks[chunk["id"]] = dict(
                chunk, document=doc, document_id=doc_id, ingestion_generation=generation
            )
        return True

    def ready(self, owner, document_id):
        return [
            doc
            for key, doc in self.docs.items()
            if owner == doc["user_id"] and (document_id is None or str(document_id) == key)
        ]

    def read_chunks(self, ids, owner):
        return [
            row
            for key in ids
            if (row := self.chunks.get(key))
            and row["document"]["user_id"] == owner
            and self.docs.get(row["document_id"]) == row["document"]
        ]

    def ingest(self, job):
        self.timings.clear()
        start, cpu = perf_counter(), process_time()
        self.worker.run(job)
        return dict(
            self.timings,
            total_ms=(perf_counter() - start) * 1000,
            cpu_ms=(process_time() - cpu) * 1000,
        )

    def search(self, prompt, owner=OWNER, document_id=None, page=None, k=10):
        return self.retrieval.search(
            owner,
            SearchRequest(
                query=prompt,
                document_id=document_id,
                page_numbers=[page] if page else None,
                top_k=k,
                similarity_threshold=0,
            ),
        ).results


def query_metrics(rows):
    positive = [row for row in rows if row["page"]]
    negative = [row for row in rows if not row["page"]]
    result = {
        "positive_questions": len(positive),
        "negative_questions": len(negative),
        "negative_with_results": sum(bool(row["ranking"]) for row in negative),
        "top1_physical_page_accuracy": mean(row["correct_page_top1"] for row in positive),
        "reference_term_coverage_at_10": mean(row["coverage"] for row in positive),
        "mrr_at_10": mean(
            1 / row["first_relevant"] if row["first_relevant"] else 0 for row in positive
        ),
        "ndcg_at_10": mean(
            1 / math.log2(row["first_relevant"] + 1) if row["first_relevant"] else 0
            for row in positive
        ),
    }
    for k in (1, 3, 5, 10):
        hit = mean(0 < row["first_relevant"] <= k for row in positive)
        result[f"recall_at_{k}"] = result[f"hit_rate_at_{k}"] = hit
        result[f"precision_at_{k}"] = hit / k
    return result


def evaluate(pipeline, ids, mode):
    owner = OWNER if mode == "scanned" else OTHER
    rows = []
    filtered, present, citations = 0, 0, 0
    for question in questions():
        hits = pipeline.search(question.prompt, owner)
        relevant = []
        ranking = []
        terms = set()
        for i, hit in enumerate(hits, start=1):
            ranking.append(
                {
                    "document": hit.document_title,
                    "page": hit.page_number,
                    "score": hit.relevance_score,
                    "chunk": str(hit.chunk_id),
                }
            )
            if hit.document_title == question.document and hit.page_number == question.page:
                found = {term for term in question.terms if contains(normalize(hit.content), term)}
                terms.update(found)
                if len(found) == len(question.terms):
                    relevant.append(i)
        row = dict(
            asdict(question),
            ranking=ranking,
            first_relevant=min(relevant, default=0),
            coverage=len(terms) / max(len(question.terms), 1),
            correct_page_top1=bool(
                hits
                and hits[0].document_title == question.document
                and hits[0].page_number == question.page
            ),
        )
        if question.page and question.document in ids:
            exact = pipeline.search(question.prompt, owner, ids[question.document], question.page)
            absent = pipeline.search(question.prompt, owner, ids[question.document], 99)
            assert not absent and all(hit.page_number == question.page for hit in exact)
            filtered += 1
            evidence = next(
                (
                    hit
                    for hit in exact
                    if all(contains(normalize(hit.content), term) for term in question.terms)
                ),
                None,
            )
            if evidence:
                present += 1
                verified = asyncio.run(_revalidate_evidence({"S1": evidence}, owner))
                assert verified["S1"][1]["page_number"] == question.page
                forged = evidence.model_copy(update={"page_number": question.page + 1})
                assert not asyncio.run(_revalidate_evidence({"S1": forged}, owner))
                citations += 1
        rows.append(row)
    return {
        "summary": query_metrics(rows),
        "questions": rows,
        "page_filters": filtered,
        "filtered_evidence": present,
        "revalidated_citations": citations,
    }


def boundary_checks(pipeline, case, job, synthetic_negatives):
    before = pipeline.client.count(BGE.collection, exact=True).count
    failures = {}
    for name, data in synthetic_negatives:
        bad = pipeline.make_job(name, "scanned", data)
        try:
            pipeline.ingest(bad)
        except (InvalidDocument, RuntimeError) as exc:
            failures[name] = classify_failure(exc)[0]
            expected = (
                "invalid_config"
                if name in {"missing_language", "invalid_language"}
                else "invalid_file"
            )
            assert failures[name] == expected, (name, failures[name])
        else:
            raise AssertionError(name)
        assert bad["document_id"] not in pipeline.docs
        assert pipeline.client.count(BGE.collection, exact=True).count == before
    doc_id = job["document_id"]
    query = next(q for q in questions() if q.document == case.name)
    assert not pipeline.search(query.prompt, OTHER, doc_id)
    prior = pipeline.search(query.prompt, OWNER, doc_id, query.page)
    assert prior
    pipeline.progress_allowed = False
    cancelled = pipeline.make_job(case.name, "scanned", case.scanned, 2)
    try:
        pipeline.ingest(cancelled)
    except LeaseLost:
        pass
    else:
        raise AssertionError("Cancelled job completed")
    finally:
        pipeline.progress_allowed = True
    assert pipeline.client.count(BGE.collection, exact=True).count == before
    pipeline.finish_allowed = False
    stale = pipeline.make_job(case.name, "scanned", case.scanned, 3)
    try:
        pipeline.ingest(stale)
    except LeaseLost:
        pass
    else:
        raise AssertionError("Stale job published")
    finally:
        pipeline.finish_allowed = True
    assert pipeline.client.count(BGE.collection, exact=True).count > before
    assert pipeline.docs[doc_id]["ingestion_generation"] == job["attempt_id"]
    assert {h.chunk_id for h in pipeline.search(query.prompt, OWNER, doc_id, query.page)} == {
        h.chunk_id for h in prior
    }
    replacement = pipeline.make_job(case.name, "scanned", case.scanned, 4)
    pipeline.ingest(replacement)
    current = pipeline.search(query.prompt, OWNER, doc_id, query.page)
    assert current and not ({h.chunk_id for h in current} & {h.chunk_id for h in prior})
    del pipeline.docs[doc_id]
    assert not pipeline.search(query.prompt, OWNER, doc_id)
    return {
        "failures": failures,
        "isolated_storage_repository_fixtures": True,
        "cross_tenant_denied": True,
        "cancelled_before_upsert": True,
        "staged_stale_generation_invisible": True,
        "replacement_excludes_previous": True,
        "removed_authoritative_document_excludes_vectors": True,
    }


def grouped(runs, key):
    return {
        value: recognition_summary([run for run in runs if run[key] == value])
        for value in sorted({run[key] for run in runs})
    }


def charts(report, directory):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    directory.mkdir(parents=True, exist_ok=True)
    quality, dpi, pipeline = report["quality"], report["dpi"], report["pipeline"]
    styles = quality["by_scan_style"]
    fig, axes = plt.subplots(3, 2, figsize=(13, 11), layout="constrained")
    ax = axes[0, 0]
    x = np.arange(len(styles))
    for offset, key in ((-0.18, "cer"), (0.18, "wer")):
        ax.bar(
            x + offset, [100 * row[key] for row in styles.values()], width=0.35, label=key.upper()
        )
    ax.set_xticks(x, [name.replace("_", " ") for name in styles], rotation=28, ha="right")
    ax.set(ylabel="Error rate (%)", title="Recognition by scan style")
    ax.legend()

    ax = axes[0, 1]
    for percentile in ("p50", "p95"):
        ax.plot(
            list(dpi),
            [row["summary"]["ocr_page_ms"][percentile] for row in dpi.values()],
            marker="o",
            label=percentile,
        )
    count = next(iter(dpi.values()))["summary"]["pages"]
    ax.set(
        xlabel="Rendered DPI",
        ylabel="Milliseconds per OCR page",
        title=f"Same {count} pages at each DPI",
    )
    ax.legend()

    ax = axes[1, 0]
    ax.boxplot(
        [[d["total_ms"] for d in pipeline[mode]["ingestion"]] for mode in ("native", "scanned")],
        tick_labels=["Native", "Scanned / mixed"],
    )
    ax.set(ylabel="Milliseconds", title="Local pipeline wall time (20 documents per group)")

    ax = axes[1, 1]
    ax.bar(list(dpi), [row["summary"]["cpu_ms"]["p50"] for row in dpi.values()], color="#235789")
    resource = ax.twinx()
    resource.plot(
        list(dpi),
        [row["summary"]["peak_rss_mib_cumulative"] or float("nan") for row in dpi.values()],
        marker="s",
        color="#ad4e22",
    )
    ax.set(
        xlabel="Rendered DPI",
        ylabel="Median CPU ms per document",
        title="OCR CPU and cumulative process peak RSS",
    )
    resource.set_ylabel("Cumulative process peak RSS (MiB)")

    ax = axes[2, 0]
    x = np.arange(4)
    for offset, mode in ((-0.19, "native"), (0.19, "scanned")):
        result = pipeline[mode]["retrieval"]["summary"]
        ax.bar(
            x + offset,
            [100 * result[f"recall_at_{k}"] for k in (1, 3, 5, 10)],
            width=0.35,
            label=mode,
        )
    ax.set_xticks(x, ("@1", "@3", "@5", "@10"))
    ax.set(ylabel="Recall (%)", ylim=(0, 105), title="Paired retrieval (40 positive questions)")
    ax.legend()

    ax = axes[2, 1]
    counts = [quality["summary"]["page_successes"], quality["summary"]["document_successes"]]
    totals = [quality["summary"]["pages"], quality["summary"]["documents"]]
    labels = ["OCR pages", "Scanned / mixed documents"]
    ax.bar(labels, counts, color="#235789", label="Success")
    ax.bar(
        labels,
        [total - count for total, count in zip(totals, counts, strict=True)],
        bottom=counts,
        color="#ad4e22",
        label="Failure",
    )
    ax.set(ylabel="Count", title="Recognition corpus outcomes")
    ax.legend()
    fig.savefig(directory / "ocr-qualification.png", dpi=150)
    plt.close(fig)


def run(args):
    settings.embedding_provider = "bge"
    settings.local_ocr_enabled = True
    settings.local_ocr_tessdata_dir = str(args.tessdata.resolve())
    settings.bge_artifact_dir = str(args.bge.resolve())
    settings.query_cache_entries = 0
    with (args.tessdata / "eng.traineddata").open("rb") as source:
        tess_hash = file_digest(source, "sha256").hexdigest()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    cases = list(corpus())
    if args.fixtures:
        args.fixtures.mkdir(parents=True, exist_ok=True)
        for case in cases:
            (args.fixtures / f"{case.name}-scanned.pdf").write_bytes(case.scanned)
            (args.fixtures / f"{case.name}-native.pdf").write_bytes(case.native)
    report = {
        "tested_commit": commit,
        "working_tree_tracked_diff_clean": subprocess.call(
            [
                "git",
                "diff",
                "--quiet",
                "HEAD",
                "--",
                "app",
                "benchmarks/benchmark_ocr.py",
                "benchmarks/ocr_corpus.py",
            ]
        )
        == 0,
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "logical_cpus": os.cpu_count(),
            "physical_cpus": psutil.cpu_count(logical=False),
            "ram_mib": psutil.virtual_memory().total / MIB,
            "available_ram_mib": psutil.virtual_memory().available / MIB,
            "packages": {
                name: version(name)
                for name in (
                    "pymupdf",
                    "Pillow",
                    "reportlab",
                    "psutil",
                    "onnxruntime",
                    "tokenizers",
                    "qdrant-client",
                    "numpy",
                    "matplotlib",
                )
            },
            "mupdf": pymupdf.VersionFitz,
            "tesseract_language_sha256": tess_hash,
            "qdrant_mode": "in-process Qdrant Local",
            "resource_scope": "benchmark process",
        },
        "corpus": [
            {
                "document": c.name,
                "category": c.category,
                "style": c.style,
                "scanned_sha256": sha256(c.scanned).hexdigest(),
                "native_sha256": sha256(c.native).hexdigest(),
                "labels": [asdict(page) for page in c.pages],
            }
            for c in cases
        ],
    }
    settings.local_ocr_dpi = 200
    full = [recognize(case) for case in cases]
    report["quality"] = {
        "summary": recognition_summary(full),
        "by_document_category": grouped(full, "category"),
        "by_scan_style": grouped(full, "style"),
        "raw": full,
    }
    # All scan styles, with identical inputs in each comparison.
    subset = list({case.style: case for case in reversed(cases)}.values())
    report["dpi"] = {}
    for dpi in (200,) if args.previous else (150, 200, 300):
        settings.local_ocr_dpi = dpi
        raw = [recognize(case) for case in subset]
        report["dpi"][str(dpi)] = {"summary": recognition_summary(raw), "raw": raw}
    settings.local_ocr_dpi = 200
    if args.previous:
        if args.output.resolve() == args.previous.resolve():
            raise ValueError("Use a separate output file for the corrected benchmark.")
        report["heldout"] = heldout_measurements()
    baselines = []
    baseline_commit = "353c932"
    baseline_source = subprocess.check_output(
        ["git", "show", f"{baseline_commit}:apps/api/app/ai/adapters/pdf_adapter.py"]
    )
    baseline = ModuleType("documind_pre_ocr_pdf_adapter")
    exec(compile(baseline_source, "pre-OCR PDF adapter", "exec"), baseline.__dict__)
    for index, case in enumerate(cases):
        results = {}
        for enabled in (bool(index % 2), not bool(index % 2)):
            doc, measured = extract(case.native, enabled)
            assert doc and not measured["ocr_page_ms"]
            results["enabled" if enabled else "disabled"] = measured["extract_ms"]
        started = perf_counter()
        baseline.PdfAdapter("fixture", OWNER, "fixture.pdf", PDF, "Synthetic").parse(case.native)
        results["before_integration"] = (perf_counter() - started) * 1000
        baselines.append(dict(results, document=case.name))
    report["native_extraction"] = {
        "baseline_commit": baseline_commit,
        "raw": baselines,
        **{
            key: summary([row[key] for row in baselines])
            for key in ("before_integration", "disabled", "enabled")
        },
    }

    print("OCR extraction and DPI comparison complete", flush=True)
    synthetic_negatives = [*negative_cases(), *unreadable_cases()]
    with ExitStack() as stack:
        pipeline = IsolatedPipeline(stack)
        start = perf_counter()
        pipeline.worker.embedding_service.embed_query("Synthetic encoder warmup")
        report["bge_cold_start_ms"] = (perf_counter() - start) * 1000
        report["pipeline"] = {}
        first = None
        for mode in ("native", "scanned"):
            ids, measurements = {}, []
            for case in cases:
                job = pipeline.make_job(case.name, mode, getattr(case, mode))
                try:
                    measurements.append(dict(pipeline.ingest(job), document=case.name))
                except InvalidDocument:
                    measurements.append({"document": case.name, "failure": "invalid_file"})
                else:
                    ids[case.name] = job["document_id"]
                    if first is None and mode == "scanned":
                        first = (case, job)
            report["pipeline"][mode] = {
                "ingestion": measurements,
                "document_successes": len(ids),
                "stage_summary": {
                    key: summary([row[key] for row in measurements if key in row])
                    for key in (
                        "parse_ms",
                        "chunking_ms",
                        "embedding_ms",
                        "index_upsert_ms",
                        "index_verify_ms",
                        "total_ms",
                        "cpu_ms",
                    )
                },
                "retrieval": evaluate(pipeline, ids, mode),
            }
        case, job = first
        with TemporaryDirectory() as invalid:
            path = Path(invalid)
            bad_pdf = case.scanned
            (path / "eng.traineddata").write_bytes(b"synthetic invalid language data")

            def tests():
                yield from synthetic_negatives
                with patch.object(settings, "local_ocr_tessdata_dir", str(path / "missing")):
                    yield "missing_language", bad_pdf
                with patch.object(settings, "local_ocr_tessdata_dir", str(path)):
                    yield "invalid_language", bad_pdf

            report["boundary_checks"] = boundary_checks(pipeline, case, job, tests())
        report["environment"]["pipeline_process_peak_rss_mib"] = (
            getattr(psutil.Process().memory_info(), "peak_wset", 0) / MIB or None
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.previous:
        report["previous_commit"] = json.loads(args.previous.read_text(encoding="utf-8"))[
            "tested_commit"
        ]
        print("Measuring ten-page workload in a fresh supervised process", flush=True)
        try:
            report["max_worker"] = max_worker_sample(
                settings.local_ocr_tessdata_dir, settings.bge_artifact_dir
            )
        except RuntimeError as exc:
            report["max_worker"] = {"error": str(exc)}
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.plots and args.previous:
        from ocr_followup_charts import plot_comparison

        plot_comparison(json.loads(args.previous.read_text(encoding="utf-8")), report, args.plots)
    elif args.plots:
        charts(report, args.plots)
    print(f"Wrote results for {len(cases)} documents to {args.output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tessdata", type=Path, required=True)
    parser.add_argument("--bge", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--plots", type=Path)
    parser.add_argument("--fixtures", type=Path)
    parser.add_argument("--previous", type=Path, help="Baseline JSON for the 200-DPI follow-up")
    parser.add_argument(
        "--max-worker-only",
        action="store_true",
        help="Measure the same supervised maximum workload with the selected app package",
    )
    arguments = parser.parse_args()
    if arguments.max_worker_only:
        print(
            json.dumps(
                max_worker_sample(str(arguments.tessdata.resolve()), str(arguments.bge.resolve())),
                indent=2,
            )
        )
    elif arguments.output:
        run(arguments)
    else:
        parser.error("--output is required for a full benchmark")

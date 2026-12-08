"""Measure the shipping encoder in a fresh process with synthetic document text."""

import json
import os
import statistics
import time
from pathlib import Path
from uuid import uuid4


def peak_rss_bytes() -> int:
    if os.name == "nt":
        import psutil

        return psutil.Process().memory_info().peak_wset
    status = Path("/proc/self/status").read_text()
    return int(next(line for line in status.splitlines() if line.startswith("VmHWM:")).split()[1]) * 1024


def main() -> None:
    start = time.perf_counter()
    cpu_start = time.process_time()
    import pymupdf

    from app.ai.adapters.factory import get_adapter
    from app.ai.bge_embedding import BgeEmbeddingService
    from app.ai.chunker import Chunker

    encoder = BgeEmbeddingService()
    question = "What changed in the Beacon library's shelf search pilot?"
    encoder.embed_query(question)
    cold_ms = (time.perf_counter() - start) * 1000
    cold_cpu_ms = (time.process_time() - cpu_start) * 1000
    cold_peak = peak_rss_bytes()
    warm = []
    cpu_start = time.process_time()
    for index in range(12):
        start = time.perf_counter()
        assert len(encoder.embed_query(f"{question} Trial {index}")) == 384
        warm.append((time.perf_counter() - start) * 1000)
    warm_cpu_ms = (time.process_time() - cpu_start) * 1000 / len(warm)
    with pymupdf.open() as pdf:
        for page in range(1, 11):
            pdf.new_page().insert_textbox(pymupdf.Rect(40, 40, 500, 780),
                f"Beacon pilot - physical page {page}\n\n" +
                ("Staff measured manual and barcode-assisted shelf searches. "
                 "They compared the median search duration across twelve trials.\n\n") * 12, fontsize=10)
        data = pdf.tobytes()
    start = time.perf_counter()
    cpu_start = time.process_time()
    document = get_adapter(str(uuid4()), str(uuid4()), "synthetic.pdf", "application/pdf", "Beacon").parse(data)
    chunks = Chunker().chunk(document)
    embedded = encoder.embed(chunks)
    assert len(embedded) == len(chunks) > 0 and {chunk.page_number for chunk in chunks} == set(range(1, 11))
    output = {
        "cold_ms": round(cold_ms, 1), "cold_cpu_ms": round(cold_cpu_ms, 1), "cold_peak_rss_bytes": cold_peak,
        "warm_query_p50_ms": round(statistics.median(warm), 1), "warm_query_max_ms": round(max(warm), 1),
        "warm_query_mean_cpu_ms": round(warm_cpu_ms, 1), "pages": 10, "chunks": len(chunks),
        "parse_chunk_embed_ms": round((time.perf_counter() - start) * 1000, 1),
        "parse_chunk_embed_cpu_ms": round((time.process_time() - cpu_start) * 1000, 1),
        "peak_rss_bytes": peak_rss_bytes(),
    }
    peak = Path("/sys/fs/cgroup/memory.peak")
    if peak.is_file():
        output["cgroup_peak_bytes"] = int(peak.read_text())
    print(json.dumps(output), flush=True)


if __name__ == "__main__":
    main()

"""Run the Phase 3.1–3.3 synthetic ablation with development-only selection."""

import argparse
import json
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--onnx-path", required=True, type=Path)
    parser.add_argument("--tokenizer-path", required=True, type=Path)
    parser.add_argument("--repeats", type=int, default=10)
    args = parser.parse_args()
    benchmark = Path(__file__).with_name("phase3_eval.py").resolve()
    common = [
        "--embedding", "bge-onnx", "--onnx-path", str(args.onnx_path.resolve()),
        "--tokenizer-path", str(args.tokenizer_path.resolve()), "--k", "10",
        "--repeats", str(args.repeats),
    ]

    def run(split, mode, *, child=256, candidates=10, constant=60):
        # Use a fresh process so peak RSS and CPU measurements are profile-specific.
        output = subprocess.check_output([
            sys.executable, "-m", "benchmarks.phase3_eval", *common, "--split", split,
            "--mode", mode, "--child", str(child), "--candidates", str(candidates),
            "--rrf-k", str(constant),
        ], cwd=benchmark.parents[1], text=True, encoding="utf-8")
        return json.loads(output)

    def quality(row):
        at_five = row["at_k"]["5"]
        return at_five["recall_at_k"], at_five["mrr_at_k"]

    tuning_dense = [run("tune", "dense", child=size) for size in (256, 384, 512)]
    child = max(tuning_dense, key=lambda row: (*quality(row), -row["child"]))["child"]
    tuning_hybrid = [
        run("tune", "hybrid", child=child, candidates=depth, constant=constant)
        for depth in (10, 16) for constant in (60, 10)
    ]
    selected = max(tuning_hybrid, key=lambda row: (*quality(row), -row["candidates"], row["rrf_k"]))
    hybrid = {"child": child, "candidates": selected["candidates"], "constant": selected["rrf_k"]}
    held_out = {
        "A_legacy_dense": run("held-out", "baseline"),
        "C_advanced_dense": run("held-out", "dense", child=child),
        "D_advanced_sparse": run("held-out", "sparse", child=child),
        "E_advanced_hybrid": run("held-out", "hybrid", **hybrid),
    }
    baseline = held_out["A_legacy_dense"]
    advanced = held_out["C_advanced_dense"]
    print(json.dumps({
        "selection_rule": "Maximize development Recall@5, then MRR@5; tie-break by smaller child, lower candidate depth and k=60",
        "tuning": {"dense": tuning_dense, "hybrid": tuning_hybrid},
        "held_out": {
            **held_out,
            "B_chunking_coverage": {
                "legacy": {key: baseline[key] for key in ("indexed_evidence_coverage", "chunks", "chunking_ms")},
                "advanced": {key: advanced[key] for key in ("indexed_evidence_coverage", "chunks", "chunking_ms")},
            },
        },
        "existing_extractive_diagnostic": run("held-out", "adaptive", **hybrid),
    }, indent=2))


if __name__ == "__main__":
    main()

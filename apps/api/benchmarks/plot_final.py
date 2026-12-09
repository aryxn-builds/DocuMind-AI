"""Render the portfolio chart from the saved local measurement, using matplotlib."""

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


def main():
    directory = Path(__file__).resolve().parent
    report = json.loads((directory / "results/final_local.json").read_text(encoding="utf-8"))
    ranked = report["aggregates"]["all/all"]
    queries = report["queries"]
    fig, (quality, latency) = plt.subplots(1, 2, figsize=(10, 3.5), layout="constrained")
    cutoffs = (1, 3, 5, 10)
    for metric, color in (("recall", "#155e75"), ("precision", "#a84b20")):
        quality.plot(
            [str(k) for k in cutoffs],
            [ranked[f"{metric}@{k}"] for k in cutoffs],
            marker="o",
            label=metric.title(),
            color=color,
        )
    quality.set(
        xlabel="Distinct physical pages (k)",
        ylabel="Macro average",
        ylim=(0, 1.05),
        title=f"Page relevance ({ranked['n']} answerable queries)",
    )
    for key, label, color in (
        ("embed_ms", "BGE query embedding", "#155e75"),
        ("search_ms", "Local Qdrant search", "#a84b20"),
    ):
        values = sorted(row[key] for row in queries)
        latency.step(
            values,
            np.arange(1, len(values) + 1) / len(values),
            where="post",
            label=label,
            color=color,
        )
    latency.set(
        xlabel="Elapsed time (ms)",
        ylabel="Fraction of queries completed",
        title=f"Warm query latency ({len(queries)} queries)",
    )
    for panel in (quality, latency):
        panel.legend(frameon=False)
        panel.grid(axis="y", alpha=0.2)
        panel.spines[["top", "right"]].set_visible(False)
    fig.savefig(directory.parents[2] / "docs/evidence/final-evaluation.png", dpi=160)


if __name__ == "__main__":
    main()

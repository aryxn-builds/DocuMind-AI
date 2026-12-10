"""Render the portfolio chart from the saved local measurement, using matplotlib."""

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import FuncFormatter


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
    evidence = directory.parents[2] / "docs/evidence"
    fig.savefig(evidence / "final-evaluation.png", dpi=160)
    plt.close(fig)
    plot_performance(report, evidence)


def plot_performance(report, evidence):
    def read(name):
        return json.loads((evidence / name).read_text(encoding="utf-8"))

    api = read("handoff-api.json")
    sql = read("handoff-sql.json")
    baseline = read("final-regression.json")
    freeze = read("feature-freeze.json")
    profile = {item["width"]: item["metrics"] for item in baseline["profile"] if "metrics" in item}

    fig, (processing, frontend, tests) = plt.subplots(1, 3, figsize=(13.5, 4.5), layout="constrained")
    fig.suptitle("DocuMind AI | Local performance and release qualification", fontweight="bold")
    stages = ("Parse", "Chunk", "Encode", "Vector write")
    timings = [report["timing_ms"][f"document_{stage}_ms"] for stage in ("parse", "chunk", "embed", "index")]
    for index, timing in enumerate(timings):
        processing.hlines(index, timing["min"], timing["max"], color="#a5c5cf", lw=3, zorder=1, label="Min to max" if index == 0 else None)
        processing.scatter(timing["median"], index, color="#155e75", s=34, zorder=2, label="Median" if index == 0 else None)
        processing.scatter(timing["p95"], index, marker="|", color="#a84b20", s=140, label="p95" if index == 0 else None)
    processing.set(xscale="log", yticks=range(4), yticklabels=stages, xlabel="Elapsed ms (log scale)", title="PDF stages (20 synthetic PDFs)")
    processing.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}"))
    processing.invert_yaxis()
    processing.legend(frameon=False, loc="lower right", fontsize=8)

    positions = np.arange(3)
    for offset, width, label, color in ((-0.19, 1366, "Desktop", "#155e75"), (0.19, 390, "Mobile", "#a84b20")):
        medians = [profile[width][key]["p50"] for key in ("openReady", "switchComplete", "warmSwitchComplete")]
        bars = frontend.barh(positions + offset, medians, height=0.34, color=color, label=label)
        frontend.bar_label(bars, fmt="%.0f", padding=3, fontsize=8)
    frontend.set(xlim=(0, 570), yticks=positions, yticklabels=["Open workspace", "Switch thread", "Cached switch"], xlabel="Median ms (8 cycles per width)", title="Browser interaction lab")
    frontend.invert_yaxis()
    frontend.legend(frameon=False, loc="lower right", fontsize=8)

    counts = [
        sum(row["status"] == "passed" for row in api["tests"]),
        freeze["browser_fixture"]["passed"],
        sum(row["status"] == "passed" for row in sql["tests"]),
        freeze["fresh_node_tests"]["citation_navigation"]["passed"],
        freeze["fresh_node_tests"]["cold_read_recovery"]["passed"],
    ]
    bars = tests.barh(
        ["API tests", "Browser checkpoints", "SQL suites", "Citation tests", "Cold-retry tests"],
        counts,
        color=["#52717a", "#155e75", "#52717a", "#155e75", "#155e75"],
    )
    tests.bar_label(bars, padding=3, fontsize=9)
    tests.set(xlim=(0, 205), xlabel="Passed within each suite", title="Historical and fresh regressions")
    tests.invert_yaxis()

    for panel in (processing, frontend, tests):
        panel.spines[["top", "right", "left"]].set_visible(False)
        panel.set_axisbelow(True)
        panel.grid(axis="x", alpha=0.19)
        panel.tick_params(axis="y", length=0)
    fig.savefig(evidence / "freeze-performance.png", dpi=165, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    main()

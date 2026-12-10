"""Render the measured A/B/C comparisons from a qualification JSON file."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from matplotlib import pyplot as plt
from matplotlib.patches import Patch

PROFILES = {
    "A_no_cache": ("A · No cache", "#64748b"),
    "B_lru": ("B · LRU only", "#175ea8"),
    "C_lru_redis": ("C · LRU + Redis", "#087f6e"),
}


def rate(numerator, total):
    return 100 * numerator / total if total else 0


def chart(report, path):
    workloads = report["workloads"]
    mixed = workloads["mixed_c1"]["runs"]
    redis_mode = "C_lru_redis"
    base = "B_lru"
    modes = list(PROFILES)
    palette = [item[1] for item in PROFILES.values()]
    fig, grid = plt.subplots(3, 2, figsize=(13, 13))
    fig.subplots_adjust(left=0.1, right=0.97, top=0.88, bottom=0.06, hspace=0.57, wspace=0.32)
    fig.suptitle("DocuMind AI · Redis cache qualification", y=0.97, size=23, weight="bold")
    fig.text(
        0.1,
        0.921,
        f"20 synthetic PDFs · Real loopback services · Tested commit {report['tested_commit'][:12]}",
        fontsize=11,
        color="#475569",
    )
    fig.legend(
        handles=[Patch(color=color, label=label) for label, color in PROFILES.values()],
        loc="center",
        bbox_to_anchor=(0.71, 0.908),
        ncols=3,
        frameon=False,
    )
    for ax in grid.flat:
        ax.spines[["top", "right"]].set_visible(False)
        ax.set_axisbelow(True)
        ax.grid(axis="y", alpha=0.21)

    ax = grid[0, 0]
    for i, mode in enumerate(modes):
        run = mixed[mode]
        ax.bar(i - 0.16, run["retrieval_ms"]["median"], 0.30, color=palette[i])
        ax.bar(i + 0.16, run["retrieval_ms"]["p95"], 0.30, color=palette[i], alpha=0.48)
    ax.set(
        xticks=range(3),
        xticklabels=["No cache", "LRU", "LRU + Redis"],
        ylabel="Milliseconds",
        title="Mixed workload latency · 160 requests",
    )
    ax.plot([], [], color="#475569", linewidth=6, label="Median")
    ax.plot([], [], color="#475569", linewidth=6, alpha=0.48, label="p95")
    ax.set_ylim(0, 1.28 * max(mixed[mode]["retrieval_ms"]["p95"] for mode in modes))
    ax.legend(frameon=False, ncols=2, loc="upper left")

    ax = grid[0, 1]
    for i, mode in enumerate(modes):
        medians = [
            workloads[key]["runs"][mode]["retrieval_ms"]["median"]
            for key in ("cold_unique", "warm_repeated")
        ]
        ax.bar([i * 0.25, 1 + i * 0.25], medians, 0.23, color=palette[i])
    ax.set(
        xticks=[0.25, 1.25],
        xticklabels=["Cold · 56", "Warm · 160"],
        ylabel="Median milliseconds",
        title="Cold and warm retrieval",
    )

    ax = grid[1, 0]
    b, c = mixed[base], mixed[redis_mode]
    hits = [
        rate(b["l1_hits"], b["l1_lookups"]),
        rate(c["l1_hits"], c["l1_lookups"]),
        rate(c["embedding_l2_hits"], c["embedding_l2_lookups"]),
        rate(c["candidate_hits"], c["candidate_lookups"]),
    ]
    bars = ax.bar(range(4), hits, color=[palette[1], *[palette[2]] * 3])
    ax.bar_label(bars, fmt="%.1f%%", padding=3)
    ax.set(
        xticks=range(4),
        xticklabels=["B · L1", "C · L1", "C · L2 vector", "C · L2 candidates"],
        ylabel="Hits per lookup (%)",
        ylim=(0, 112),
        title="Mixed workload cache hit ratios",
    )

    ax = grid[1, 1]
    concurrency = (1, 5, 10, 20)
    for mode, (label, color) in PROFILES.items():
        ax.plot(
            concurrency,
            [workloads[f"mixed_c{i}"]["runs"][mode]["requests_per_s"] for i in concurrency],
            "o-",
            color=color,
            label=label,
            linewidth=2,
        )
    ax.set(
        xticks=concurrency,
        xlabel="Concurrent retrieval requests",
        ylabel="Successful requests/s",
        title="Throughput under concurrency",
    )
    ax.set_ylim(bottom=0)

    ax = grid[2, 0]
    comparisons = ("cold_unique", "warm_repeated", "mixed_c1", "mixed_c20")
    avoided = [
        workloads[key]["runs"][base]["qdrant_calls"]
        - workloads[key]["runs"][redis_mode]["qdrant_calls"]
        for key in comparisons
    ]
    bars = ax.bar(range(4), avoided, color=palette[2])
    ax.bar_label(bars, padding=3)
    ax.set_ylim(min(0, min(avoided) - 10), max(avoided) * 1.18 + 1)
    ax.set(
        xticks=range(4),
        xticklabels=["Cold", "Warm", "Mixed · 1", "Mixed · 20"],
        ylabel="Searches avoided",
        title="Redis Qdrant savings versus LRU",
    )

    ax = grid[2, 1]
    snapshots = [workloads[key]["runs"][redis_mode]["redis_after"] for key in comparisons]
    bars = ax.bar(range(4), [row["memory_bytes"] / 1024**2 for row in snapshots], color=palette[2])
    ax.bar_label(bars, labels=[f"{row['entries']} keys" for row in snapshots], padding=3)
    ax.set_ylim(0, max(row["memory_bytes"] for row in snapshots) / 1024**2 * 1.22)
    ax.set(
        xticks=range(4),
        xticklabels=["Cold", "Warm", "Mixed · 1", "Mixed · 20"],
        ylabel="Redis used memory (MiB)",
        title="Redis memory · cumulative server snapshots",
    )
    fig.savefig(path, dpi=160, facecolor="white")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("chart", type=Path)
    args = parser.parse_args()
    chart(json.loads(args.evidence.read_text(encoding="utf-8")), args.chart)


if __name__ == "__main__":
    main()

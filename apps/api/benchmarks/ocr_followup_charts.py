"""Plot the retained baseline and the corrected 200-DPI run."""

from pathlib import Path


def plot_comparison(before, after, directory: Path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    def bars(ax, labels, values, title, units):
        x = range(len(labels))
        for offset, series, name, color in zip(
            (-0.18, 0.18), values, ("Previous", "Corrected"), ("#8795a9", "#11756f"), strict=True
        ):
            bar = ax.bar([i + offset for i in x], series, width=0.34, label=name, color=color)
            ax.bar_label(bar, fmt="%.2f" if units == "%" else "%g", padding=2, fontsize=8)
        ax.set_xticks(x, labels)
        ax.set_title(title, loc="left", fontweight="bold")
        ax.set_ylabel(units)
        ax.set_ylim(0, max(max(v) for v in values) * 1.22)
        ax.spines[["top", "right"]].set_visible(False)

    directory.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(2, 2, figsize=(11, 7), layout="constrained")
    fig.suptitle("OCR qualification at 200 DPI", fontsize=17, fontweight="bold")
    quality = [result["quality"]["summary"] for result in (before, after)]
    bars(
        axes[0, 0],
        ("CER", "WER"),
        [[100 * q[k] for k in ("cer", "wer")] for q in quality],
        "Recognition errors · 60 labeled pages",
        "%",
    )
    axes[0, 0].legend(frameon=False)
    bars(
        axes[0, 1],
        ("Numeric fields", "Reference terms"),
        [[100 * q[k] for k in ("numeric_accuracy", "term_coverage")] for q in quality],
        "Evidence preserved",
        "%",
    )
    bars(
        axes[1, 0],
        ("Page p50", "Page p95", "Document p95"),
        [
            [
                round(q["ocr_page_ms"]["p50"]),
                round(q["ocr_page_ms"]["p95"]),
                round(q["extract_ms"]["p95"]),
            ]
            for q in quality
        ],
        "Extraction latency on Windows",
        "ms",
    )
    retrieval = [
        result["pipeline"]["scanned"]["retrieval"]["summary"] for result in (before, after)
    ]
    bars(
        axes[1, 1],
        ("Recall@1", "Recall@10", "Physical page@1"),
        [
            [100 * q[k] for k in ("recall_at_1", "recall_at_10", "top1_physical_page_accuracy")]
            for q in retrieval
        ],
        "Retrieval · 40 positive questions",
        "%",
    )
    fig.savefig(directory / "ocr-followup-comparison.png", dpi=160)
    plt.close(fig)

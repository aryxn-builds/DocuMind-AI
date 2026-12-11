"""Stage a synthetic-only Vercel probe from tracked API source."""

from argparse import ArgumentParser
from hashlib import file_digest
import json
from pathlib import Path
from shutil import copyfile
import subprocess

from vercel_ocr_probe import ENGLISH_SHA256, PROBE_MAX_DURATION_SECONDS


API_ROOT = Path(__file__).resolve().parents[1]


def stage(destination: Path, english: Path, *, worker: bool = False, canary: bool = False) -> None:
    with english.open("rb") as language_data:
        if file_digest(language_data, "sha256").hexdigest() != ENGLISH_SHA256:
            raise ValueError("Unexpected English language artifact checksum")

    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "app"], cwd=API_ROOT,
    ).decode().split("\0")
    if "app/ai/local_ocr.py" not in tracked:
        raise ValueError("The checked-out Git branch must contain the OCR implementation")

    requirements = (API_ROOT / "requirements.txt").read_text(encoding="utf-8")
    if "pymupdf>=1.24.0" not in requirements:
        raise ValueError("Recheck the qualified PyMuPDF version against the current requirements")

    destination.mkdir(parents=True)
    for relative in filter(None, tracked):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(API_ROOT / relative, target)
    if canary:
        entry, entry_source = "api/canary.py", "vercel/canary.py"
    elif worker:
        entry, entry_source = "api/ingest.py", "vercel/ingest.py"
    else:
        entry, entry_source = "api/probe.py", "benchmarks/vercel_ocr_probe.py"
    for source, relative in (
        (API_ROOT / entry_source, entry),
        (english, "tessdata/eng.traineddata"),
    ):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(source, target)

    (destination / "requirements.txt").write_text(
        requirements.replace("pymupdf>=1.24.0", "pymupdf==2.2"), encoding="utf-8"
    )
    (destination / ".python-version").write_text("3.13\n", encoding="utf-8")
    config = {
        "framework": None,
        "fluid": True,
        "functions": {
            entry: {
                "maxDuration": PROBE_MAX_DURATION_SECONDS,
                "includeFiles": "{app,tessdata}/**",
            },
        },
    }
    (destination / "vercel.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New directory outside the deployed application")
    parser.add_argument("english", type=Path, help="Verified eng.traineddata input file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--worker", action="store_true", help="Stage only the real ingestion handler")
    mode.add_argument("--canary", action="store_true", help="Stage only the protected synthetic canary")
    args = parser.parse_args()
    stage(args.destination, args.english, worker=args.worker, canary=args.canary)


if __name__ == "__main__":
    main()

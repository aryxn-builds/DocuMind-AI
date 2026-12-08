"""Install only the two pinned public BGE artifacts. Runtime has no model download."""

import argparse
from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from app.ai.embedding_profile import BGE_ARTIFACTS, BGE_REVISION


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    args.destination.mkdir(parents=True, exist_ok=True)
    base = f"https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/{BGE_REVISION}/"
    for name, (source, expected) in BGE_ARTIFACTS.items():
        destination = args.destination / name
        if destination.is_file():
            with destination.open("rb") as current:
                if file_digest(current, "sha256").hexdigest() == expected:
                    continue
        temporary = NamedTemporaryFile(dir=args.destination, delete=False)
        downloaded = Path(temporary.name)
        try:
            with temporary:
                with urlopen(base + source, timeout=60) as response:
                    copyfileobj(response, temporary)
                temporary.flush()
                temporary.seek(0)
                if file_digest(temporary, "sha256").hexdigest() != expected:
                    raise ValueError(f"Pinned digest mismatch for {name}.")
            downloaded.chmod(0o644)
            downloaded.replace(destination)
        finally:
            downloaded.unlink(missing_ok=True)


if __name__ == "__main__":
    main()

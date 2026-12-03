"""Run the packaged worker with the experimental chunker in isolated Linux CI."""

import os
import sys
from urllib.parse import urlsplit

from app.ai import processing_orchestrator
from app.ai.experimental_chunking import IndexProfile, chunk_document
from app.ingestion_worker import main


class FixtureChunker:
    def chunk(self, document):
        profile = IndexProfile("ci-fixture-dense-v1", 768, "shadow-sparse-v1", "phase3-ci-v1")
        indexed = chunk_document(document, index_profile=profile)
        assert all(chunk.page_number == indexed.parents[chunk.parent_id].span.page_number
                   for chunk in indexed.chunks)
        return indexed.chunks


if sys.platform != "linux" or os.environ.get("DOCUMIND_PHASE3_PROBE") != "isolated-linux":
    raise SystemExit("The advanced worker wrapper requires the isolated Linux replay")
if any(urlsplit(os.environ.get(key, "")).hostname != "127.0.0.1" for key in ("SUPABASE_URL", "QDRANT_URL")):
    raise SystemExit("The advanced worker wrapper requires loopback-only services")

# Spawned worker children re-import this wrapper before they execute a job.
processing_orchestrator.Chunker = FixtureChunker

if __name__ == "__main__":
    main()

"""Operator commands and lease-fenced re-indexing of canonical text evidence."""

import argparse
from itertools import batched
from uuid import UUID

from app.ai.bge_embedding import bge_embeddings
from app.ai.embedding_profile import BGE
from app.ai.processing_orchestrator import InvalidDocument, LeaseLost
from app.ai.qdrant_service import QdrantService
from app.repositories import chunk_repository, job_repository
from app.services.storage_service import require_document_path


def migrate_document(job: dict, vectors: QdrantService) -> None:
    owner, document, generation = job["user_id"], job["document_id"], job["attempt_id"]
    require_document_path(job["file_path"], user_id=owner, document_id=document)

    def fence() -> None:
        if not job_repository.heartbeat(job):
            raise LeaseLost

    fence()
    ids = []
    source = chunk_repository.migration_chunks(document, owner, job["source_generation"])
    for group in batched(source, 32):
        if any(not chunk.content.strip() for chunk in group):
            raise InvalidDocument("A source chunk has no canonical evidence text.")
        fence()
        encoded = bge_embeddings.embed(list(group))
        vectors.upsert(encoded, owner, generation=generation, before_batch=fence)
        ids.extend(chunk.chunk_id for chunk in group)
    if not ids:
        raise InvalidDocument("The source generation has no canonical evidence text.")
    fence()
    vectors.verify_bge_generation(document, owner, generation, ids)
    if not job_repository.finish_migration(job, chunk_ids=ids):
        raise LeaseLost


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("provision")
    for name in ("enqueue", "unpublish"):
        command = commands.add_parser(name)
        command.add_argument("--owner", type=UUID, required=True)
        command.add_argument("--document", type=UUID, required=True)
        if name == "unpublish":
            command.add_argument("--generation", type=UUID, required=True)
    args = parser.parse_args()
    if args.command == "provision":
        QdrantService(BGE).provision_bge()
    elif args.command == "enqueue":
        if not job_repository.enqueue_migration(args.document, args.owner):
            raise SystemExit("No matching ready document.")
    elif not job_repository.unpublish_migration(args.document, args.owner, args.generation):
        raise SystemExit("No matching published BGE migration generation.")


if __name__ == "__main__":
    main()

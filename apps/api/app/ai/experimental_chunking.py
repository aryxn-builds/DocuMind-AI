"""Page-bounded token windows for isolated Phase 3 experiments."""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Iterator
from uuid import NAMESPACE_URL, uuid5

from app.ai.models import BlockType, BoundingBox, Chunk, NormalizedDocument

CHUNKING_VERSION = "page-windows-v1"
TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9]{1,4}|[^a-zA-Z0-9\s]")


def token_count(text: str) -> int:
    """Estimate tokens without a provider dependency or an unbounded vocabulary."""
    return sum(1 for _ in TOKEN_PATTERN.finditer(text))


@dataclass(frozen=True)
class SourceSpan:
    block_id: str
    page_number: int | None
    start: int
    end: int
    block_bbox: BoundingBox | None


@dataclass(frozen=True)
class ParentContext:
    parent_id: str
    text: str
    span: SourceSpan
    user_id: str
    document_id: str
    document_version: str
    section: tuple[str, ...]


@dataclass(kw_only=True)
class ExperimentalChunk(Chunk):
    document_version: str
    chunking_version: str
    index_generation: str
    parent_id: str
    token_count: int
    content_hash: str
    span: SourceSpan


@dataclass(frozen=True)
class ChunkedDocument:
    chunks: list[ExperimentalChunk]
    parents: dict[str, ParentContext]


@dataclass(frozen=True)
class IndexProfile:
    embedding_revision: str
    vector_dimensions: int
    sparse_revision: str
    schema_revision: str
    distance: str = "cosine"

    def generation(self, chunking_namespace: str) -> str:
        if self.vector_dimensions < 1 or not all((self.embedding_revision, self.sparse_revision,
                                                  self.schema_revision, self.distance)):
            raise ValueError("An index profile must identify each representation")
        return str(uuid5(NAMESPACE_URL, json.dumps([
            "index-profile-v1", chunking_namespace, self.embedding_revision, self.vector_dimensions,
            self.sparse_revision, self.schema_revision, self.distance,
        ], separators=(",", ":"))))


def _windows(
    text: str, tokens: list[tuple[int, int]], first: int, last: int, size: int, overlap: int,
) -> Iterator[tuple[int, int]]:
    start = first
    while start < last:
        end = min(start + size, last)
        if end < last:
            # Prefer a nearby sentence or row boundary without exceeding the cap.
            for boundary in range(end, max(start + overlap, end - size // 4), -1):
                gap = text[tokens[boundary - 1][1]:tokens[boundary][0]]
                if "\n" in gap or (gap and text[tokens[boundary - 1][1] - 1] in ".?!"):
                    end = boundary
                    break
        yield start, end
        if end == last:
            break
        start = end - overlap


def chunk_document(
    document: NormalizedDocument, *, child_tokens: int = 256, parent_tokens: int = 1024, overlap: int = 32,
    index_profile: IndexProfile | None = None,
) -> ChunkedDocument:
    if not (8 <= child_tokens <= parent_tokens <= 1500 and 0 <= overlap <= child_tokens // 2):
        raise ValueError("Expected 8 <= child <= parent <= 1500 and overlap <= half a child")
    digest = hashlib.sha256()
    for block in document.blocks:
        digest.update(json.dumps(
            [block.page_number, block.block_type.value, block.section_path, block.content],
            ensure_ascii=False,
        ).encode())
    document_version = digest.hexdigest()
    namespace = uuid5(
        NAMESPACE_URL,
        json.dumps([document.user_id, document.document_id, document_version,
                    CHUNKING_VERSION, child_tokens, parent_tokens, overlap]),
    )
    # Preserve logical citations when only the embedding or index representation changes.
    generation = index_profile.generation(str(namespace)) if index_profile else str(namespace)
    chunks: list[ExperimentalChunk] = []
    parents: dict[str, ParentContext] = {}
    previous_page = None
    heading = ""
    for position, block in enumerate(document.blocks):
        if block.page_number != previous_page:
            heading = ""
            previous_page = block.page_number
        if block.block_type == BlockType.HEADING:
            heading = block.content.strip()[:160]
        section = tuple(block.section_path or ([heading] if heading else []))
        text = block.content
        tokens = [match.span() for match in TOKEN_PATTERN.finditer(text)]
        for first, last in _windows(text, tokens, 0, len(tokens), parent_tokens, overlap):
            parent_start, parent_end = tokens[first][0], tokens[last - 1][1]
            parent_id = str(uuid5(namespace, f"parent/{position}/{parent_start}/{parent_end}"))
            parents[parent_id] = ParentContext(
                parent_id, text[parent_start:parent_end],
                SourceSpan(block.block_id, block.page_number, parent_start, parent_end, block.bbox),
                document.user_id, document.document_id, document_version, section,
            )
            for start, end in _windows(text, tokens, first, last, child_tokens, overlap):
                offset_start, offset_end = tokens[start][0], tokens[end - 1][1]
                content = text[offset_start:offset_end]
                whole_block = start == 0 and end == len(tokens)
                chunks.append(ExperimentalChunk(
                    chunk_id=str(uuid5(namespace, f"child/{position}/{parent_start}/{offset_start}/{offset_end}")),
                    document_id=document.document_id, user_id=document.user_id,
                    chunk_index=len(chunks), chunk_type=block.block_type.value, content=content,
                    page_number=block.page_number, section_path=list(section),
                    bbox=block.bbox if whole_block else None,
                    table_data=block.table_data if whole_block else None,
                    source_block_ids=[block.block_id], content_preview=content[:200],
                    document_version=document_version, chunking_version=CHUNKING_VERSION, parent_id=parent_id,
                    index_generation=generation,
                    token_count=end - start, content_hash=hashlib.sha256(content.encode()).hexdigest(),
                    span=SourceSpan(block.block_id, block.page_number, offset_start, offset_end, block.bbox),
                ))
    return ChunkedDocument(chunks, parents)

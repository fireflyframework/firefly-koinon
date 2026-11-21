# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Replay a bounded native document extraction without publishing a new version."""

import asyncio
import hashlib
import json
from dataclasses import asdict, dataclass
from itertools import islice
from pathlib import Path

from flycanon.core.services.ingestion.chunker import ParagraphChunker
from flycanon.core.services.ingestion.file_parser import DocumentFilePolicy, parse_document_file
from flycanon.core.services.ingestion.loaders import LoadedDocument, Section
from flycanon.core.services.sources.lineage.capture import signature

from koinon.integrations.content_sources.file_intake_port import changed


@dataclass(frozen=True, slots=True)
class NativePart:
    id: str
    ordinal: int
    sha256: str
    path: tuple[str, ...] | str | None
    page: int | None
    parent_id: str | None = None
    start: int | None = None
    end: int | None = None


@dataclass(frozen=True, slots=True)
class DocumentManifest:
    version: str
    extraction: str
    filename: str
    sha256: str
    size: int
    parser: dict
    chunker: dict
    sections: tuple[NativePart, ...]
    chunks: tuple[NativePart, ...]


@dataclass(frozen=True, slots=True)
class NativeCompleteness:
    identity: str
    sha256: str


def _digest(path):
    with path.open("rb") as contents:
        return hashlib.file_digest(contents, "sha256").hexdigest()


def _document_policy(observed):
    options = observed.get("configuration")
    if (
        not isinstance(options, dict)
        or set(options) != {"raw_max_bytes", "text_max_bytes", "expanded_max_bytes", "chunks_max"}
        or observed
        != {**signature(parse_document_file), "configuration_recorded": True, "configuration": options}
    ):
        raise changed()
    return DocumentFilePolicy(**options)


def _chunker(observed):
    options = observed.get("configuration")
    if not isinstance(options, dict) or set(options) != {
        "chunk_size_tokens",
        "overlap_tokens",
        "tokens_per_char",
    }:
        raise changed()
    size, overlap, rate = (
        options[name] for name in ("chunk_size_tokens", "overlap_tokens", "tokens_per_char")
    )
    if (
        type(size) is not int
        or type(overlap) is not int
        or not 0 <= overlap < size <= 65536
        or type(rate) not in (int, float)
        or not 0.01 <= rate <= 1
    ):
        raise changed()
    chunker = ParagraphChunker(**options)
    if observed != signature(chunker):
        raise changed()
    return chunker


async def verify_document(original: Path, manifest: DocumentManifest) -> NativeCompleteness:
    """Compare the actual parser output and chunk ancestry with the persisted manifest."""
    try:
        policy = _document_policy(manifest.parser)
        chunker = _chunker(manifest.chunker)
        if (
            not 0 < manifest.size == original.stat().st_size <= policy.raw_max_bytes
            or not (
                0 < len(manifest.sections) <= policy.chunks_max
                and 0 < len(manifest.chunks) <= policy.chunks_max
            )
            or len({part.id for part in (*manifest.sections, *manifest.chunks)})
            != len(manifest.sections) + len(manifest.chunks)
        ):
            raise changed()
        if await asyncio.to_thread(_digest, original) != manifest.sha256:
            raise changed()
        parsed = await parse_document_file(original, filename=manifest.filename, policy=policy)
        sections = [Section(**row) for row in parsed.sections]
        if parsed.raw_bytes != manifest.size or len(sections) != len(manifest.sections):
            raise changed()
        for ordinal, (section, saved) in enumerate(zip(sections, manifest.sections, strict=True)):
            expected = NativePart(
                saved.id,
                ordinal,
                hashlib.sha256(section.body.encode()).hexdigest(),
                tuple(section.path),
                section.page,
            )
            if expected != saved:
                raise changed()
        # The native chunker materializes its result. Count at most one more than the
        # recorded manifest before allowing that allocation, including high-overlap profiles.
        budget = max(1, int(chunker.chunk_size_tokens / chunker.tokens_per_char))
        overlap = int(chunker.overlap_tokens / chunker.tokens_per_char)
        if overlap >= budget:
            raise changed()
        pieces = (piece for section in sections for piece in chunker._pack_section(section, budget, overlap))
        if sum(1 for _ in islice(pieces, len(manifest.chunks) + 1)) != len(manifest.chunks):
            raise changed()
        chunks = chunker.chunk(LoadedDocument(sections=sections))
        if len(chunks) != len(manifest.chunks):
            raise changed()
        for ordinal, (chunk, saved) in enumerate(zip(chunks, manifest.chunks, strict=True)):
            if chunk.section_index is None:
                raise changed()
            expected = NativePart(
                saved.id,
                ordinal,
                hashlib.sha256(chunk.content.encode()).hexdigest(),
                chunk.section_path,
                chunk.page,
                manifest.sections[chunk.section_index].id,
                chunk.char_start,
                chunk.char_end,
            )
            if expected != saved:
                raise changed()
    except (OSError, KeyError, TypeError, ValueError, IndexError):
        raise changed() from None
    canonical = json.dumps(
        asdict(manifest), sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()
    return NativeCompleteness(manifest.extraction, hashlib.sha256(canonical).hexdigest())

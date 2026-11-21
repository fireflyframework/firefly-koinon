# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A retained document must still contain every native section and searchable chunk."""

from dataclasses import replace
from hashlib import sha256

import pytest
from flycanon.core.services.ingestion.chunker import ParagraphChunker
from flycanon.core.services.ingestion.file_parser import parse_document_file
from flycanon.core.services.sources.lineage.capture import signature
from pyfly.kernel import ConflictException


async def test_partial_native_extraction_cannot_qualify_the_same_original(tmp_path):
    from koinon.integrations.content_sources.adoption_documents import (
        DocumentManifest,
        NativePart,
        verify_document,
    )

    raw = b"# First\n\nAlpha.\n\n# Second\n\nBravo."
    original = tmp_path / "notes.md"
    original.write_bytes(raw)
    raw_digest = sha256(raw).hexdigest()
    parser = {
        **signature(parse_document_file),
        "configuration_recorded": True,
        "configuration": {
            "raw_max_bytes": 10000,
            "text_max_bytes": 8000,
            "expanded_max_bytes": 12000,
            "chunks_max": 8,
        },
    }
    chunks = signature(ParagraphChunker())
    sections = (
        NativePart("s1", 0, sha256(b"Alpha.").hexdigest(), ("First",), None),
        NativePart("s2", 1, sha256(b"Bravo.").hexdigest(), ("Second",), None),
    )
    emitted = (
        NativePart("c1", 0, sections[0].sha256, "First", None, "s1", 0, 6),
        NativePart("c2", 1, sections[1].sha256, "Second", None, "s2", 7, 13),
    )
    manifest = DocumentManifest(
        "version", "extract", original.name, raw_digest, len(raw), parser, chunks, sections, emitted
    )
    proof = await verify_document(original, manifest)
    assert proof.identity == "extract"
    assert len(proof.sha256) == 64
    for partial in (
        replace(manifest, chunks=emitted[:-1]),
        replace(manifest, sections=sections[:-1]),
        replace(manifest, chunks=(emitted[0], replace(emitted[1], parent_id="s1"))),
    ):
        with pytest.raises(ConflictException):
            await verify_document(original, partial)

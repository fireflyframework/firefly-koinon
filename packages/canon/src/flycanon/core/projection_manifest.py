# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Fingerprint the exact ordered chunks prepared for a Canon search generation."""

import hashlib
import json
import math
import struct
from collections.abc import Mapping, Sequence

_FIELDS = {"id", "text", "metadata", "embedding"}


def canonical_vector_metadata(
    source_id: str, section_path: str | None, page: int | None, *, tenant_id: str, workspace_id: str
) -> dict[str, str]:
    """Metadata persisted by the canonical scoped writer and the immutable projection."""
    return {
        "source_id": source_id,
        "doc_id": source_id,
        "section_path": section_path or "",
        "page": str(page) if page is not None else "",
        "tenant_id": tenant_id,
        "workspace_id": workspace_id,
    }


def _metadata(values: object) -> dict:
    if not isinstance(values, dict):
        raise ValueError("Expected scalar projection metadata")
    result = {}
    for key, value in values.items():
        if not isinstance(key, str) or not key or key == "_namespace" or key.startswith("_koinon_"):
            raise ValueError("Invalid projection metadata key")
        if type(value) is float:
            if not math.isfinite(value):
                raise ValueError("Nonfinite projection metadata")
            value = value or 0.0
        elif type(value) is int:
            if not -(2**63) <= value < 2**63:
                raise ValueError("Projection metadata integer is out of range")
        elif type(value) not in (str, bool):
            raise ValueError("Expected scalar projection metadata")
        result[key] = value
    return result


def _vector_bytes(values: object) -> bytes:
    if not isinstance(values, (list, tuple)) or not values:
        raise ValueError("Expected a nonempty projection vector")
    vector = bytearray()
    for value in values:
        if type(value) not in (float, int):
            raise ValueError("Expected finite projection coordinates")
        try:
            if not math.isfinite(value):
                raise ValueError("Expected finite projection coordinates")
            coordinate = struct.pack(">f", value)
        except (OverflowError, struct.error):
            raise ValueError("Projection coordinate exceeds float32 range") from None
        # Signed zero can also result from float32 underflow on readback.
        vector.extend(b"\x00" * 4 if coordinate == b"\x80\x00\x00\x00" else coordinate)
    return bytes(vector)


def projection_manifest_sha256(records: Sequence[Mapping]) -> str:
    """Hash a v1 prefix followed by two length-prefixed byte strings per ordered record.

    Each record contributes compact sorted UTF-8 JSON [id, text, metadata], then
    big-endian IEEE 754 binary32 coordinates. Lengths are unsigned 64-bit big-endian.
    """
    if not isinstance(records, (tuple, list)):
        raise ValueError("Expected an ordered collection of projection records")
    digest = hashlib.sha256(b"koinon.canon.projection-manifest.v1\x00")
    seen = set()
    vector_size = None
    for record in records:
        if not isinstance(record, Mapping) or record.keys() != _FIELDS:
            raise ValueError("Invalid projection record fields")
        key = record["id"]
        if not isinstance(key, str) or not key or key in seen or not isinstance(record["text"], str):
            raise ValueError("Invalid or repeated projection record identity or text")
        seen.add(key)
        descriptor = json.dumps(
            [key, record["text"], _metadata(record["metadata"])],
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("utf-8")
        vector = _vector_bytes(record["embedding"])
        if vector_size is not None and len(vector) != vector_size:
            raise ValueError("Projection records have different embedding dimensions")
        vector_size = len(vector)
        for field in (descriptor, vector):
            digest.update(len(field).to_bytes(8, "big"))
            digest.update(field)
    return digest.hexdigest()

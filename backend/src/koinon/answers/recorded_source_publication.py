# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Original source translations live only for their verified memory publication."""

import json
from dataclasses import asdict
from weakref import WeakKeyDictionary

from sqlalchemy import text

from koinon.knowledge.source_integrity import SourceOccurrences, capture_result_occurrences

_originals = WeakKeyDictionary()


def bind_source_originals(verified, permit, rows):
    from koinon.answers.release_proofs import ProjectionUnavailable, _check_memory_verification_permit

    _check_memory_verification_permit(permit, permit.session)
    by_id = {row.id: row for row in rows}
    bounded = SourceOccurrences()
    proposed = []
    translations = {}
    by_source = {}
    for dep in verified.capture.dependencies:
        for pin_ordinal, pin in enumerate(dep.result_pins):
            row = by_id[pin.id]
            manifest = row.payload.get("source_manifest", {})
            if not isinstance(manifest, dict) or not isinstance(manifest.get("sources", []), list):
                raise ProjectionUnavailable()
            sources = manifest.get("sources", [])
            if not sources:
                continue
            bounded.reserve(len(sources))
            key = (pin.id, pin.run_id, pin.kind, pin.sha256, pin.native_sha256)
            if key not in translations:
                translations[key] = capture_result_occurrences(pin, row)
            for original in translations[key]:
                if by_source.setdefault(original.id, original.reference_sha256) != original.reference_sha256:
                    raise ProjectionUnavailable()
                fields = asdict(original)
                for name in ("parent", "ordinal", "reference_sha256", "quote_sha256", "quote_octets"):
                    fields.pop(name)
                proposed.append(
                    {
                        "dep": dep.ordinal,
                        "pin": pin_ordinal,
                        "ord": original.ordinal,
                        "id": pin.id,
                        "parent": pin.sha256,
                        "native": pin.native_sha256,
                        "canonical": original.reference_sha256,
                        "qhash": original.quote_sha256,
                        "qbytes": original.quote_octets,
                        "identity": {k: v for k, v in fields.items() if v is not None},
                    }
                )
    if proposed:
        encoded = json.dumps(proposed, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 4 * 1024 * 1024:
            raise ProjectionUnavailable()
        _originals[verified] = encoded


async def publish_source_originals(session, verified, permit):
    """Called only after the original issuer capability is consumed in this same transaction."""
    from koinon.answers.release_proofs import ProjectionUnavailable

    proposed = _originals.pop(verified, None)
    if proposed is None:
        return
    claim = permit.maintenance
    n = await session.scalar(
        text("""
        SELECT public.koinon_publish_source_originals(:release,CAST(:proposed AS jsonb),
            :job,:claim,:revision,:worker,:attempt)
    """),
        {
            "release": permit.release_id,
            "proposed": proposed,
            "job": claim.job_id if claim else None,
            "claim": claim.claim_token if claim else None,
            "revision": claim.revision if claim else None,
            "worker": permit.worker_id,
            "attempt": permit.attempt,
        },
    )
    if n != len(json.loads(proposed)):
        raise ProjectionUnavailable()

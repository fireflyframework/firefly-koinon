# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Release, hold, or collect one superseded search generation after its retention obligations end."""

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol
from uuid import UUID

import psycopg
from flycanon.core.projection_manifest import projection_manifest_sha256
from flycanon.core.services.retrieval.chroma_store import JsonChromaVectorStore
from projection_recovery import scoped
from pyfly.agentic.vectorstores.scoped import scope_namespace


@dataclass(frozen=True)
class Generation:
    tenant: str
    workspace: str
    generation: UUID
    revision: int
    incarnation: str
    collection: UUID

    @property
    def scope(self):
        return self.tenant, self.workspace

    @property
    def parameters(self):
        return (
            *self.scope,
            self.generation,
            self.revision,
            self.incarnation,
            self.collection,
        )


class GenerationRemoval(Protocol):
    async def remove(self, generation: Generation, ids: list[str]) -> None: ...


class ChromaGenerationRemoval:
    def __init__(self, config):
        self.config = config

    async def remove(self, generation, ids):
        if UUID(self.config["collection_id"]) != generation.collection:
            raise ValueError("Collection differs from the retention release")
        namespace = scope_namespace(*generation.scope)
        address = {
            "namespace": namespace,
            "generation_id": str(generation.generation),
            "incarnation": generation.incarnation,
        }
        async with JsonChromaVectorStore(**self.config) as store:
            await store.delete_generation(ids, **address)
            await store.verify_generation(
                [], manifest_sha256=projection_manifest_sha256([]), **address
            )


def release(conn, generation, after_time):
    if after_time.tzinfo is None:
        raise ValueError("A time zone is required for the release date")
    with conn.transaction():
        scoped(conn, generation.scope)
        return conn.execute(
            "SELECT canon_revision.release_projection_retention(%s,%s,%s,%s,%s,%s,%s)",
            (*generation.parameters, after_time),
        ).fetchone()[0]


def hold(conn, generation):
    with conn.transaction():
        scoped(conn, generation.scope)
        return conn.execute(
            "SELECT canon_revision.hold_projection_retention(%s,%s,%s)",
            (*generation.scope, generation.generation),
        ).fetchone()[0]


async def collect(conn, generation: Generation, removal: GenerationRemoval) -> bool:
    # The permanent fence must be visible before the first irreversible remote write.
    if (
        not conn.autocommit
        or conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE
    ):
        raise ValueError(
            "Retirement requires an independent connection in autocommit mode"
        )
    with conn.transaction():
        scoped(conn, generation.scope)
        token = conn.execute(
            "SELECT canon_revision.claim_projection_retirement(%s,%s,%s,%s,%s,%s)",
            generation.parameters,
        ).fetchone()[0]
    if token is None:
        return False
    with conn.transaction():
        scoped(conn, generation.scope)
        args = (*generation.parameters, token)
        details = conn.execute(
            "SELECT canon_revision.open_projection_retirement(%s,%s,%s,%s,%s,%s,%s)",
            args,
        ).fetchone()[0]
        if details is None:
            return False
        ids = details["ids"]
        if (
            not isinstance(ids, list)
            or len(ids) != details["record_count"]
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("Retained projection membership is inconsistent")
        # Hold only this irreversible claim and its shared route while a bounded
        # remote attempt runs. Restore and fence takeover serialize with the delete.
        async with asyncio.timeout(45):
            await removal.remove(generation, ids)
        return conn.execute(
            "SELECT canon_revision.finish_projection_retirement(%s,%s,%s,%s,%s,%s,%s)",
            args,
        ).fetchone()[0]


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "All generations start on hold. Use release only after approving the end of legal, "
            "operational and replay retention for this exact generation. A hold cancels a pending release. "
            "Once collection has claimed the generation its removal is irreversible. "
            "A failed collect can be retried with the same inputs after the two-minute lease. "
            "The command retains originals and SQL replay history. Exit 2 means no change."
        ),
    )
    parser.add_argument("operation", choices=["release", "hold", "collect"])
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--generation", required=True, type=UUID)
    parser.add_argument("--epoch", required=True, type=Path)
    parser.add_argument("--release-after", type=datetime.fromisoformat)
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    epoch = json.loads(args.epoch.read_text())
    generation = Generation(
        args.tenant,
        args.workspace,
        args.generation,
        epoch["revision"],
        epoch["incarnation"],
        UUID(epoch["collection_id"]),
    )
    with psycopg.connect(
        os.environ["KOINON_PROJECTION_OPERATOR_DSN"], autocommit=True
    ) as conn:
        if args.operation == "release":
            if args.release_after is None:
                parser.error("release requires --release-after")
            return release(conn, generation, args.release_after)
        if args.operation == "hold":
            return hold(conn, generation)
        if args.config is None:
            parser.error("collect requires --config")
        config = json.loads(args.config.read_text())
        if any(
            config[k] != epoch[k]
            for k in ("collection_id", "profile_sha256", "dimension")
        ):
            raise ValueError(
                "The supplied configuration differs from the deployment epoch"
            )
        config.pop("fixture", None)
        config["api_key"] = Path(config.pop("token_file")).read_text().strip()
        return asyncio.run(collect(conn, generation, ChromaGenerationRemoval(config)))


def report_failure(kind, exc, traceback):
    # Driver diagnostics can include customer data.
    print(json.dumps({"error": kind.__name__}), file=sys.stderr)


if __name__ == "__main__":
    sys.excepthook = report_failure
    changed = main()
    print(json.dumps({"applied": changed}))
    sys.exit(0 if changed else 2)

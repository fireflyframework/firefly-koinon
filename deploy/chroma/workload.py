# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Measure scoped writes and queries against an explicitly selected collection."""

import argparse
import asyncio
import json
import time
from pathlib import Path
from uuid import uuid4

from flycanon.core.services.retrieval.chroma_store import JsonChromaVectorStore
from pyfly.agentic.vectorstores.types import VectorDocument


async def run(config, records, queries, batch):
    config = dict(config)
    config.pop("fixture", None)
    config["api_key"] = Path(config.pop("token_file")).read_text().strip()
    dimension = config["dimension"]
    namespace = "capacity/" + uuid4().hex
    documents = []
    for index in range(records):
        vector = [0.0] * dimension
        vector[index % dimension] = 1.0
        documents.append(
            VectorDocument(
                id=str(index),
                text=f"Capacity sample {index}",
                embedding=vector,
                metadata={"source_id": "capacity-sample"},
            )
        )
    batches = [
        documents[start : start + batch] for start in range(0, len(documents), batch)
    ]
    durations = {}
    async with JsonChromaVectorStore(**config) as store:
        try:
            started = time.monotonic()
            for group in batches:
                await store.upsert(group, namespace=namespace)
            durations["upsert"] = time.monotonic() - started
            started = time.monotonic()
            for index in range(queries):
                rows = await store.search(
                    documents[index % records].embedding, top_k=1, namespace=namespace
                )
                if (
                    len(rows) != 1
                    or rows[0].document.metadata["source_id"] != "capacity-sample"
                ):
                    raise RuntimeError("Capacity query returned unexpected records")
            durations["query"] = time.monotonic() - started
        finally:
            started = time.monotonic()
            for group in batches:
                await store.delete([record.id for record in group], namespace=namespace)
            durations["delete"] = time.monotonic() - started
        if await store.search(documents[0].embedding, top_k=1, namespace=namespace):
            raise RuntimeError("Capacity records remained after deletion")
    operations = {"upsert": len(batches), "query": queries, "delete": len(batches)}
    return {
        "dataset_records": records,
        "embedding_dimension": dimension,
        "batch_size": batch,
        "operations": operations,
        "completed_operations": sum(operations.values()),
        "seconds": durations,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--records", type=int, required=True)
    parser.add_argument("--queries", type=int, required=True)
    parser.add_argument("--batch", type=int, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    if (
        not 1 <= args.batch <= min(args.records, 128)
        or not 1 <= args.queries
        or args.records * config["dimension"] > 2**24
    ):
        parser.error(
            "Choose positive counts, batch <= 128 and at most 2^24 vector elements"
        )
    print(json.dumps(asyncio.run(run(config, args.records, args.queries, args.batch))))

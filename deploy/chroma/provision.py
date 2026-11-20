# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Provision a new, explicitly named collection over the private Docker network."""

import argparse
import json
import os
from uuid import UUID

from deployment import (
    COLLECTIONS,
    admit_storage,
    compose,
    docker,
    pack_config,
    validate_collection,
)


def provision(image, platform, network, collection, dimension):
    if not 1 <= dimension <= 65536:
        raise ValueError("Dimension must be between 1 and 65536")
    # Validate the name before constructing any URL or creating a collection.
    validate_collection(collection)

    def request(method, path, body=None):
        args = [
            "run",
            "--rm",
            "-i",
            "--platform",
            platform,
            "--pull=never",
            "--network",
            network,
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--entrypoint=curl",
            image,
            "--noproxy",
            "*",
            "--silent",
            "--show-error",
            "--fail",
            "--max-time",
            "10",
            "-X",
            method,
            "http://chroma:8000" + path,
        ]
        payload = None
        if body is not None:
            args.extend(["-H", "Content-Type: application/json", "--data-binary", "@-"])
            payload = json.dumps(body).encode()
        return docker(*args, input=payload, capture_output=True).stdout

    row = json.loads(
        request(
            "POST",
            COLLECTIONS,
            {
                "name": collection,
                "get_or_create": False,
                "metadata": {"_koinon_profile": "koinon.chroma-record.v1"},
                "configuration": {
                    "hnsw": {"space": "cosine", "num_threads": 1},
                    "embedding_function": {"type": "legacy"},
                },
            },
        )
    )
    identity = str(UUID(row["id"]))
    base = f"{COLLECTIONS}/{identity}"
    seed = "koinon-provision-dimension"
    request(
        "POST",
        base + "/upsert",
        {
            "ids": [seed],
            "embeddings": [[1.0] + [0.0] * (dimension - 1)],
            "documents": ["Dimension initialization"],
            "metadatas": [{"fixture": True}],
        },
    )
    request("POST", base + "/delete", {"ids": [seed]})
    return json.loads(request("GET", f"{COLLECTIONS}/{collection}"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--dimension", required=True, type=int)
    args = parser.parse_args()
    image = os.environ["CHROMA_INGRESS_IMAGE"]
    admit_storage(image)
    pack_config(
        image,
        os.environ["CHROMA_CONFIG_VOLUME"],
        {"chroma.yaml": b"persist_path: /data\nport: 8000\n"},
    )
    compose("up", "-d", "--wait", "--wait-timeout", "90", "chroma")
    collection = provision(
        image,
        os.environ["CHROMA_PLATFORM"],
        os.environ["COMPOSE_PROJECT_NAME"] + "_backend",
        args.collection,
        args.dimension,
    )
    from flycanon.core.services.retrieval.chroma_store import chroma_profile_sha256

    print(
        json.dumps(
            {
                "collection_name": collection["name"],
                "collection_id": collection["id"],
                "dimension": collection["dimension"],
                "profile_sha256": chroma_profile_sha256(
                    collection["configuration_json"], collection["schema"]
                ),
            },
            indent=2,
        )
    )

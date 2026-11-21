# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Paused policy actions can requalify the exact publication under an isolated service identity."""

import asyncio
import json
import os
from dataclasses import asdict, replace
from hashlib import sha256
from uuid import uuid4

import pytest
from flycanon.core.services.ingestion.chunker import ParagraphChunker
from flycanon.core.services.ingestion.file_parser import parse_document_file
from flycanon.core.services.sources.lineage.capture import signature
from pyfly.kernel import ConflictException

from koinon.integrations.content_sources.adoption_documents import DocumentManifest, NativePart
from koinon.integrations.content_sources.adoption_verification import ObservedProviderFile
from koinon.integrations.content_sources.adoption_work import PausedVerificationWork


@pytest.mark.parametrize(
    "change", ["unchanged", "new_bytes", "partial_chunks", "lost_retention", "replacement_action"]
)
async def test_paused_publication_requires_retained_native_and_fresh_provider_proof(change):
    from koinon.integrations.content_sources.adoption_verification import PausedFolderVerification

    work = PausedVerificationWork(str(uuid4()), "object")
    raw = b"# First\n\nAlpha."
    digest = sha256(raw).hexdigest()
    section = NativePart("s1", 0, sha256(b"Alpha.").hexdigest(), ("First",), None)
    chunk = NativePart("c1", 0, section.sha256, "First", None, "s1", 0, 6)
    manifest = DocumentManifest(
        "version",
        "extract",
        "notes.md",
        digest,
        len(raw),
        {
            **signature(parse_document_file),
            "configuration_recorded": True,
            "configuration": dict(
                raw_max_bytes=1024, text_max_bytes=1024, expanded_max_bytes=1024, chunks_max=8
            ),
        },
        signature(ParagraphChunker()),
        (section,),
        (chunk,),
    )
    remote = ObservedProviderFile("google_drive", "alice", None, "drive", "item", "v3", 4, digest, len(raw))
    candidate = dict(
        action="replace" if change == "replacement_action" else "settle",
        route="retained",
        endpoint="local",
        namespace="bucket",
        key="original",
        version_id="held",
        provider=remote.provider,
        remote_subject=remote.subject,
        remote_tenant=None,
        drive_id=remote.drive_id,
        item_id=remote.item_id,
        remote_version=remote.remote_version,
        connection_revision=4,
        producer=dict(native_domain="canon", attempt_id="abc", sha256=digest, size_bytes=len(raw)),
    )
    completed = []

    class Records:
        async def candidate(self, identity):
            return candidate if identity == work else None

        async def document(self, item):
            return (replace(manifest, chunks=()) if change == "partial_chunks" else manifest), {"epoch": 6}

        async def finish(self, identity, item, stamp, proof, observed):
            completed.append((identity, stamp["epoch"], proof.identity, observed.sha256))
            return "settled"

    class Retention:
        async def open_reader(self):
            return "retained", self

        async def read_file(self, original, reference, path, *, max_bytes):
            assert (original.sha256, reference.version_id, max_bytes) == (digest, "held", len(raw))
            path.write_bytes(raw)

        async def verify(self, original, reference):
            if change == "lost_retention":
                raise OSError("held version unavailable")

    class Provider:
        async def observe(self, identity):
            assert identity == work
            return replace(remote, sha256="0" * 64) if change == "new_bytes" else remote

    service = PausedFolderVerification(Records(), Retention(), Provider())
    if change == "unchanged":
        assert await service.verify(work)
        assert completed == [(work, 6, "extract", digest)]
    elif change == "replacement_action":
        assert not await service.verify(work)
        assert completed == []
    else:
        with pytest.raises((ConflictException, OSError)):
            await service.verify(work)
        assert completed == []


async def test_api_socket_accepts_only_challenge_and_object_from_its_peer(tmp_path, monkeypatch):
    from koinon.integrations.content_sources.paused_verification_socket import (
        PausedVerificationClient,
        PausedVerificationSocket,
    )

    monkeypatch.chdir(tmp_path)
    challenge = uuid4()
    work = PausedVerificationWork(str(challenge), "object")
    calls = []

    class Service:
        async def verify(self, identity):
            calls.append(identity)
            return identity == work

    path = "paused.sock"
    uid = os.getuid()
    endpoint = PausedVerificationSocket(Service(), peer_uid=uid)
    async with await asyncio.start_unix_server(endpoint.handle, path, limit=1024):
        client = PausedVerificationClient(path, expected_uid=uid)
        assert await client.verify(challenge, work.object_id)
        assert not await client.verify(uuid4(), work.object_id)
        for extra in ({"digest": "0" * 64}, {"worker_id": "worker"}, {"challenge_id": "wrong"}):
            reader, writer = await asyncio.open_unix_connection(path)
            writer.write(json.dumps({**asdict(work), **extra}).encode() + b"\n")
            await writer.drain()
            assert await reader.readline() == b"unavailable\n"
            writer.close()
            await writer.wait_closed()
        assert not await PausedVerificationClient(path, expected_uid=uid + 1).verify(
            challenge, work.object_id
        )
        endpoint.peer_uid = uid + 1
        assert not await client.verify(challenge, work.object_id)
    assert len(calls) == 2 and calls[0] == work


async def test_busy_verifier_refuses_additional_work_without_queueing(tmp_path, monkeypatch):
    from koinon.integrations.content_sources.paused_verification_socket import (
        PausedVerificationClient,
        PausedVerificationSocket,
    )

    monkeypatch.chdir(tmp_path)
    started = asyncio.Queue()
    release = asyncio.Event()

    class Service:
        async def verify(self, work):
            started.put_nowait(work.object_id)
            await release.wait()
            return True

    uid, path = os.getuid(), "paused.sock"
    endpoint = PausedVerificationSocket(Service(), peer_uid=uid)
    async with await asyncio.start_unix_server(endpoint.handle, path, limit=1024):
        client = PausedVerificationClient(path, expected_uid=uid)
        async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(client.verify(uuid4(), "one"))
            second = tasks.create_task(client.verify(uuid4(), "two"))
            assert {await started.get(), await started.get()} == {"one", "two"}
            try:
                assert not await client.verify(uuid4(), "three")
                assert started.empty()
            finally:
                release.set()
        assert first.result() and second.result()


async def test_active_workers_and_paused_reviews_share_the_verifier_capacity(tmp_path, monkeypatch):
    from koinon.integrations.content_sources.adoption_socket import AdoptionClient, AdoptionSocket
    from koinon.integrations.content_sources.adoption_work import AdoptionWork
    from koinon.integrations.content_sources.paused_verification_socket import (
        PausedVerificationClient,
        PausedVerificationSocket,
    )

    monkeypatch.chdir(tmp_path)
    entered = asyncio.Event()
    release = asyncio.Event()
    uid = os.getuid()

    class Service:
        async def verify_work(self, work):
            entered.set()
            await release.wait()
            return "settled"

        async def verify(self, work):
            return True

    service = Service()
    capacity = asyncio.Semaphore(1)
    worker = AdoptionSocket(service, peer_uid=uid, slots=capacity)
    policy = PausedVerificationSocket(service, peer_uid=uid, slots=capacity)
    async with (
        await asyncio.start_unix_server(worker.handle, "worker.sock", limit=1024),
        await asyncio.start_unix_server(policy.handle, "policy.sock", limit=1024),
        asyncio.timeout(5),
        asyncio.TaskGroup() as tasks,
    ):
        active = tasks.create_task(
            AdoptionClient("worker.sock", expected_uid=uid).verify_work(
                AdoptionWork("tenant", "run", "work", "observation", "worker", 1)
            )
        )
        await entered.wait()
        client = PausedVerificationClient("policy.sock", expected_uid=uid)
        try:
            assert not await client.verify(uuid4(), "object")
        finally:
            release.set()
        assert await active == "settled"
        assert await client.verify(uuid4(), "object")

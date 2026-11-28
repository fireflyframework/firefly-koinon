# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Drive a fixed DOCX corpus through independent bulk executor processes on an owned database."""

import asyncio
import hashlib
import json
import math
import os
import platform
import sys
import time
import zipfile
from contextlib import AsyncExitStack, suppress
from io import BytesIO
from pathlib import Path

import psutil
from alembic import command
from docx import Document
from pyfly.kernel.exceptions import RateLimitException
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from test_bulk_native import request
from test_bulk_pinned_postgres import load

from koinon.assistants.entities import Provider
from koinon.assistants.repositories import ProviderRepository
from koinon.catalog.entities import Membership, Tenant
from koinon.catalog.repositories import TenantRepository
from koinon.knowledge.bulk.dtos import BulkAction
from koinon.knowledge.connections.entities import KnowledgeConnection
from koinon.knowledge.connections.repositories import KnowledgeConnectionRepository
from koinon.knowledge.entities import DomainBinding
from koinon.knowledge.repositories import DomainBindingRepository

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
SUBJECT = "issuer|editor"
COUNT = 12


async def destination(bulk, tenant):
    if tenant == "north":
        return bulk.target
    await bulk.context.get_bean(TenantRepository).save(Tenant(id=tenant, name=tenant))
    await bulk.members.save(
        Membership(id=f"editor-{tenant}", subject=SUBJECT, tenant_id=tenant, role="editor")
    )
    workspace = await bulk.catalog.create(SUBJECT, tenant, kind="workspace", name="Workspace")
    project = await bulk.catalog.create(
        SUBJECT, tenant, kind="project", name="Project", parent_id=workspace.id
    )
    parent = await bulk.catalog.create(
        SUBJECT, tenant, kind="collection", name="Collection", parent_id=project.id
    )
    provider = f"embedding-{tenant}"
    await bulk.context.get_bean(ProviderRepository).save(
        Provider(
            id=provider,
            tenant_id=tenant,
            name="Local qualification",
            kind="ollama",
            model_ids=["embedding"],
            base_url="http://unresolved.invalid",
            enabled=True,
            revision=1,
            validated_revision=1,
        )
    )
    await bulk.context.get_bean(KnowledgeConnectionRepository).save(
        KnowledgeConnection(
            id=f"connection-{tenant}",
            tenant_id=tenant,
            workspace_id=workspace.id,
            scope_key=workspace.id,
            domain="documents",
            role="documents.embedding",
            mode="provider",
            provider_id=provider,
            model_id="embedding",
            dimensions=768,
            embedding_fingerprint="f" * 64,
            created_by=SUBJECT,
            updated_by=SUBJECT,
        )
    )
    return {"workspace_id": workspace.id, "project_id": project.id, "parent_id": parent.id}


def study_document():
    document = Document()
    for n in range(20):
        document.add_paragraph(
            f"Local ingestion throughput study. Paragraph {n} contains known searchable text."
        )
    output = BytesIO()
    document.save(output)
    normalized = BytesIO()
    with zipfile.ZipFile(output) as original, zipfile.ZipFile(normalized, "w") as stable:
        for name in original.namelist():
            entry = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            stable.writestr(entry, original.read(name))
    return normalized.getvalue()


async def destinations(bulk, tenants):
    targets = {}
    for tenant in tenants:
        target = await destination(bulk, tenant)
        native_id = f"workspace-{tenant}"
        await bulk.context.get_bean(DomainBindingRepository).save(
            DomainBinding(
                id=f"binding-{tenant}",
                tenant_id=tenant,
                catalog_id=target["workspace_id"],
                workspace_id=target["workspace_id"],
                domain="canon",
                entity_kind="workspace",
                native_id=native_id,
                native_workspace_id=native_id,
                created_by=SUBJECT,
            )
        )
        targets[tenant] = target
    return targets


async def submit_documents(bulk, targets, content, start, count, submitted):
    waits = 0
    for tenant_index, (tenant, target) in enumerate(targets.items()):
        template = request(target, content)
        manifest = template.model_copy(
            update={
                "items": [
                    template.items[0].model_copy(
                        update={"filename": f"report-{n}.docx", "client_item_id": str(n)}
                    )
                    for n in range(start + tenant_index, start + count, len(targets))
                ]
            }
        )
        key = f"create-{tenant}-{start}"
        delay = 0.1
        async with asyncio.timeout(30):
            while True:
                try:
                    batch = await bulk.service.create(SUBJECT, tenant, manifest, key)
                    break
                except RateLimitException as exc:
                    if exc.code != "BULK_BATCH_LIMIT":
                        raise
                    waits += 1
                    await asyncio.sleep(delay)
                    delay = min(1.0, delay * 2)
        first_page = await bulk.service.items(SUBJECT, tenant, batch.id)
        items = list(first_page.items)
        for page_number in range(2, first_page.pages + 1):
            page = await bulk.service.items(SUBJECT, tenant, batch.id, page=page_number)
            items.extend(page.items)
        assert len(items) == first_page.total == len(manifest.items)
        for item in items:
            await bulk.service.stage(SUBJECT, tenant, batch.id, item.id, content, f"upload-{item.id}")
        current = await bulk.service.get(SUBJECT, tenant, batch.id)
        submitted.update(dict.fromkeys((item.id for item in items), time.monotonic()))
        await bulk.service.submit(
            SUBJECT, tenant, batch.id, BulkAction(expected_revision=current.revision), "submit"
        )

    return waits


async def stop_process(process):
    if process.returncode is None:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 10)
        except TimeoutError:
            process.kill()
            await process.wait()


async def message(process):
    while line := await asyncio.wait_for(process.stdout.readline(), 120):
        if line.startswith(b"{"):
            event = json.loads(line)
            if "event" in event:
                return event
    raise RuntimeError(f"Worker {process.pid} exited with {await process.wait()}")


async def start_process(stack, config, directory, index):
    path = directory / f"worker-{index}.json"
    with open(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        json.dump({**config, "worker": f"qualified-{index}", "bootstrap": index == 0}, f)
    stderr = stack.enter_context((directory / f"worker-{index}.log").open("wb"))
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        (
            str(ROOT / "backend"),
            str(HERE),
            str(ROOT / "backend/tests/integrations/content_sources"),
            env.get("PYTHONPATH", ""),
        )
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(HERE / "worker_load_process.py"),
        str(path),
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=stderr,
    )
    stack.push_async_callback(stop_process, process)
    ready = await message(process)
    assert ready == {"event": "ready"}
    path.unlink()
    return process


def rss_tree(processes):
    value = 0
    for process in processes:
        with suppress(psutil.NoSuchProcess, psutil.ZombieProcess):
            parent = psutil.Process(process.pid)
            for child in [parent, *parent.children(recursive=True)]:
                with suppress(psutil.NoSuchProcess, psutil.ZombieProcess):
                    value += child.memory_info().rss
    return value


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p) - 1]


async def run_study(
    bulk, uri, directory, replicas, *, tenants=("north", "south"), count=COUNT, contend=False, batch_size=None
):
    url = make_url(uri)
    assert url.host is None and url.database.startswith("pinned_bulk_")
    engine = create_engine(url.set(drivername="postgresql+psycopg"))
    try:
        with engine.connect() as db:
            migrate = load(ROOT / "deploy/migrate.py", "study_migrate")
            config = migrate.history_config("canon", ROOT / "packages/canon/migrations/versions", db)
            command.upgrade(config, "head")
            db.commit()
        content = study_document()
        targets = await destinations(bulk, tenants)
        submitted = {}
        batch_size = batch_size or count
        admission_retries = await submit_documents(bulk, targets, content, 0, batch_size, submitted)
        items = submitted.keys()
        config = {
            "url": uri,
            "tenants": tenants,
            "contend": contend,
            "root": str(directory),
            "staging": bulk.service.settings.storage_root,
        }
        async with AsyncExitStack() as stack:
            processes = [await start_process(stack, config, directory, i) for i in range(replicas)]
            host_load = os.getloadavg()
            started = time.monotonic()
            completions = {}
            progress = asyncio.Condition()
            backlog_on_arrival = []

            async def replenish():
                nonlocal admission_retries
                for start in range(batch_size, count, batch_size):
                    async with progress:
                        await progress.wait_for(
                            lambda threshold=start - batch_size: len(completions) > threshold
                        )
                        backlog_on_arrival.append(start - len(completions))
                    admission_retries += await submit_documents(
                        bulk, targets, content, start, min(batch_size, count - start), submitted
                    )

            lock_refusals = []
            service = []
            peak = 0
            max_busy = 0
            max_tenant_busy = 0
            monitor = stack.enter_context(engine.connect().execution_options(isolation_level="AUTOCOMMIT"))

            async def consume(process):
                while len(completions) < count:
                    process.stdin.write(b"claim\n")
                    await process.stdin.drain()
                    result = await message(process)
                    if result["event"] == "idle":
                        await asyncio.sleep(0.05)
                        continue
                    assert result["event"] == "processed" and result["item"] in items
                    assert result["item"] not in completions
                    async with progress:
                        completions[result["item"]] = time.monotonic() - started
                        progress.notify_all()
                    service.append(result["seconds"])
                    lock_refusals.append(result["lock_refusals"])

            async def observe():
                nonlocal peak, max_busy, max_tenant_busy
                while len(completions) < count:
                    peak = max(peak, rss_tree(processes))
                    busy = (
                        monitor.execute(
                            text(
                                "SELECT count(*) FROM lattice_jobs WHERE kind='knowledge.bulk.intake' "
                                "AND status='running' AND lease_until>CURRENT_TIMESTAMP GROUP BY tenant_id"
                            )
                        )
                        .scalars()
                        .all()
                    )
                    max_busy = max(max_busy, sum(busy))
                    max_tenant_busy = max(max_tenant_busy, max(busy, default=0))
                    await asyncio.sleep(0.05)

            async with asyncio.timeout(max(180, count)), asyncio.TaskGroup() as tasks:
                for process in processes:
                    tasks.create_task(consume(process))
                tasks.create_task(observe())
                tasks.create_task(replenish())
            elapsed = max(completions.values())
        with engine.connect() as db:
            rows = db.execute(
                text("""
                SELECT i.id, i.status, j.status, j.attempts, i.error_code, i.sha256,
                       i.receipt_json->>'sha256', v.id, a.sha256, i.receipt_json->>'source_version_id'
                  FROM koinon_bulk_items i JOIN lattice_jobs j ON j.id=i.job_id
                  LEFT JOIN canon_source_versions v ON v.operation_id=('upload:' || i.source_id)
                  LEFT JOIN canon_source_artifacts a ON a.id=v.artifact_id
            """)
            ).all()
            version_num, is_superuser = db.execute(
                text("SELECT current_setting('server_version_num')::integer, current_setting('is_superuser')")
            ).one()
            version_count = db.scalar(text("SELECT count(*) FROM canon_source_versions"))
            worker_indexes = db.scalars(
                text(
                    "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
                    "AND tablename = 'canon_chunk_vectors' AND indexname IN "
                    "('canon_chunk_vectors_hnsw_set_north', 'canon_chunk_vectors_hnsw_set_south')"
                )
            ).all()
            assert not worker_indexes, f"Ingestion created search indexes: {worker_indexes}"
            assert version_count == count
            assert len(rows) == count and {row[0] for row in rows} == items
            digest = hashlib.sha256(content).hexdigest()
            for identifier, item, job, attempts, error, staged, receipt, version, original, recorded in rows:
                assert attempts == 1
                assert (item, job, error) == ("succeeded", "succeeded", None), (identifier, item, job, error)
                assert version and version == recorded and staged == receipt == original == digest
        submit_to_completion = [started + elapsed - submitted[item] for item, elapsed in completions.items()]
        result = dict(
            replicas=replicas,
            tenants=len(tenants),
            documents=count,
            host_system=platform.system(),
            host_arch=platform.machine(),
            host_logical_cpus=os.cpu_count(),
            host_memory_gib=round(psutil.virtual_memory().total / 2**30, 2),
            host_load_at_start=host_load,
            postgres_version_num=version_num,
            fixture_database_superuser=is_superuser == "on",
            bytes_per_document=len(content),
            sha256=digest,
            lock_refusals=max(lock_refusals),
            sampled_peak_busy=max_busy,
            sampled_peak_busy_per_tenant=max_tenant_busy,
            max_workers_global=bulk.service.settings.max_workers_global,
            max_workers_per_tenant=bulk.service.settings.max_workers_per_tenant,
            admitted=len(items),
            admission_retries=admission_retries,
            backlog_on_arrival=backlog_on_arrival,
            succeeded=sum(row[1] == "succeeded" for row in rows),
            max_attempts=max(row[3] for row in rows),
            native_versions=version_count,
            unique_version_receipts=len({row[7] for row in rows}),
            unique_completions=len(completions),
            mode="warm_bulk_executor",
            embedding="deterministic_local_64_dimensions",
            elapsed_seconds=elapsed,
            peak_worker_tree_mib=peak / 2**20,
            throughput_per_second=count / elapsed,
            service_p50_seconds=percentile(service, 0.5),
            service_p95_seconds=percentile(service, 0.95),
            submit_to_completion_p50_seconds=percentile(submit_to_completion, 0.5),
            submit_to_completion_p95_seconds=percentile(submit_to_completion, 0.95),
            drain_to_completion_p50_seconds=percentile(completions.values(), 0.5),
            drain_to_completion_p95_seconds=percentile(completions.values(), 0.95),
        )
        print("KOINON_WORKER_LOAD " + json.dumps(result, sort_keys=True), flush=True)
        return result
    finally:
        engine.dispose()

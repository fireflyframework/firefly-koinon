# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Run the bulk executor against private PostgreSQL and a deterministic local embedding port."""

import asyncio
import json
import sys
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

from bulk_fixture_network import restrict_owned_sockets
from bulk_process_fixture import context_for


def report(**values):
    print(json.dumps(values), flush=True)


def contend_once(port, primary, url, observations):
    """Release a genuine conflicting transaction when the runtime sees its first lock refusal."""
    import psycopg
    from sqlalchemy import event
    from sqlalchemy.engine import make_url

    acknowledge = port.acknowledge
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)

    async def contested(lease, receipt):
        if observations:
            return await acknowledge(lease, receipt)
        with psycopg.connect(dsn) as blocker:
            blocker.execute("SELECT revision FROM koinon_release_integrity_revision WHERE id=1 FOR UPDATE")

            def release(context):
                if getattr(context.original_exception, "sqlstate", None) == "55P03":
                    blocker.rollback()
                    observations.append(receipt.source_version_id)

            event.listen(primary.engine.sync_engine, "handle_error", release)
            try:
                return await acknowledge(lease, receipt)
            finally:
                event.remove(primary.engine.sync_engine, "handle_error", release)

    port.acknowledge = contested


async def main(config_path):
    config = json.loads(Path(config_path).read_text())
    restrict_owned_sockets(config["url"])

    from flycanon.config import CanonSettings
    from flycanon.data import TenantGucCustomizer
    from pyfly.data.relational.datasource_registry import DataSourceRegistry
    from test_folder_sync_execution_postgres import document_pipeline

    from koinon.catalog.service import CatalogService
    from koinon.knowledge.bulk.execution import BulkExecutor
    from koinon.knowledge.bulk.queue import BulkQueue
    from koinon.knowledge.bulk.service import FileBatches
    from koinon.workers.admission import WorkAdmission, WorkAdmissionSettings

    context = context_for(config["url"], config["staging"])
    context.container.register_instance(CanonSettings, CanonSettings(), name="canon.settings")
    await context.start()
    try:
        registry = context.get_bean(DataSourceRegistry)
        native = registry.register("source_native", config["url"])
        registry.add_customizer(TenantGucCustomizer(native.name), datasource=native.name)
        files = context.get_bean(FileBatches)
        queue = context.get_bean(BulkQueue)
        # The executor persists a public error code. Keep the underlying exception in the private test log.
        fail = queue.failed

        async def record_failure(*args, **kwargs):
            if error := sys.exception():
                traceback.print_exception(error, file=sys.stderr)
            return await fail(*args, **kwargs)

        queue.failed = record_failure
        producer = SimpleNamespace(
            review=SimpleNamespace(context=context),
            writer=SimpleNamespace(authority=SimpleNamespace(catalog=context.get_bean(CatalogService))),
        )
        executors = {}
        lock_refusals = []
        for tenant in config["tenants"]:
            current = SimpleNamespace(
                producer=producer,
                files=files,
                queue=queue,
                lease=SimpleNamespace(tenant_id=tenant, subject="issuer|editor"),
            )
            port, _, _ = await document_pipeline(
                current,
                native,
                Path(config["root"]),
                create_schema=False,
                initialize_workspace=config["bootstrap"],
                workspace_id=f"workspace-{tenant}",
                embedding_set_id=f"set-{tenant}",
            )
            if config.get("contend"):
                contend_once(port, registry.primary, config["url"], lock_refusals)
            executors[tenant] = BulkExecutor(
                queue, files.storage, SimpleNamespace(get=lambda port=port: port)
            )
        report(event="ready")
        admission = WorkAdmission(WorkAdmissionSettings(worker_capacity=1))
        while command := await asyncio.to_thread(sys.stdin.readline):
            if command.strip() == "stop":
                return
            if command.strip() != "claim":
                raise ValueError("Unexpected load command")
            started = time.monotonic()
            async with admission.hold("bulk"):
                lease = await queue.claim(config["worker"])
                if lease is None:
                    report(event="idle")
                    continue
                await executors[lease.tenant_id].execute(lease)
                report(
                    event="processed",
                    item=lease.item_id,
                    seconds=time.monotonic() - started,
                    lock_refusals=len(lock_refusals),
                )
    finally:
        await context.stop()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))

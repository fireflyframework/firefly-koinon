# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Restore independently timed PostgreSQL and Chroma 1.5.9 snapshots with the collection UUID preserved."""

import json
import os
import secrets
import socket
import subprocess
from contextlib import contextmanager
from dataclasses import asdict
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb
from sqlalchemy.engine import make_url

from flycanon.core.projection_manifest import projection_manifest_sha256
from flycanon.core.services.retrieval.chroma_store import (
    ChromaContractError,
    JsonChromaVectorStore,
    chroma_profile_sha256,
)

from .test_projection_journal import journal, native_write, prepare, runtime
from .test_projection_journal import route as route
from .test_source_head_revision import ROOT, seed
from .test_source_head_revision import database as database

SCOPE = ("tenant", "docs")


@pytest.fixture
def operator(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "deploy/chroma"))
    import projection_recovery

    return projection_recovery


@pytest.fixture
def chroma(tmp_path, monkeypatch, operator):
    server = os.getenv("KOINON_RECOVERY_CHROMA_IMAGE")
    ingress = os.getenv("KOINON_RECOVERY_INGRESS_IMAGE")
    if not server or not ingress:
        pytest.skip("Requires explicitly selected local Chroma and ingress fixture images")
    from deployment import compose, docker, pack_config, tls_config
    from provision import provision
    from recovery import backup, restore

    platform = os.environ["CHROMA_PLATFORM"]
    revision = (
        docker(
            "image",
            "inspect",
            "--format",
            '{{index .Config.Labels "org.opencontainers.image.revision"}}',
            server,
            capture_output=True,
        )
        .stdout.decode()
        .strip()
    )
    assert revision == "11f3c7435e71024aa0a2b53710a28d3289d922d1"
    project = "canon-restore-" + uuid4().hex
    volumes = {role: project + "-" + role for role in ("data", "config", "tls", "restored")}
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    for key, value in {
        "COMPOSE_PROJECT_NAME": project,
        "CHROMA_PORT": str(port),
        "CHROMA_IMAGE": server,
        "CHROMA_INGRESS_IMAGE": ingress,
        "CHROMA_DATA_VOLUME": volumes["data"],
        "CHROMA_CONFIG_VOLUME": volumes["config"],
        "CHROMA_TLS_VOLUME": volumes["tls"],
    }.items():
        monkeypatch.setenv(key, value)
    cert, key = tmp_path / "server.crt", tmp_path / "server.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-keyout",
            key,
            "-out",
            cert,
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost,IP:127.0.0.1",
        ],
        capture_output=True,
        check=True,
    )
    created = []
    try:
        for volume in volumes.values():
            docker("volume", "create", volume, capture_output=True)
            created.append(volume)
        pack_config(ingress, volumes["config"], {"chroma.yaml": b"persist_path: /data\nport: 8000\n"})
        compose("up", "-d", "--wait", "--wait-timeout", "90", "chroma")
        name = "koinon_runtime_qualification"
        collection = provision(ingress, platform, project + "_backend", name, 64)
        token = secrets.token_hex(32)
        files = tls_config(name, collection["id"], token)
        files.update(
            {"server.crt": cert.read_bytes(), "ca.crt": cert.read_bytes(), "server.key": key.read_bytes()}
        )
        pack_config(ingress, volumes["tls"], files)

        def start():
            compose("up", "-d", "--wait", "--wait-timeout", "90")
            # The VM's host forwarding can start after in-container readiness.
            subprocess.run(
                [
                    "curl",
                    "--disable",
                    "--noproxy",
                    "*",
                    "--cacert",
                    cert,
                    "--silent",
                    "--output",
                    os.devnull,
                    "--retry",
                    "10",
                    "--retry-connrefused",
                    "--retry-max-time",
                    "30",
                    "--max-time",
                    "2",
                    f"https://127.0.0.1:{port}/",
                ],
                check=True,
            )

        start()
        config = {
            "endpoint": f"https://127.0.0.1:{port}",
            "ca_file": str(cert),
            "api_key": token,
            "collection_name": name,
            "collection_id": collection["id"],
            "dimension": 64,
            "tenant": "default_tenant",
            "database": "default_database",
            "profile_sha256": chroma_profile_sha256(collection["configuration_json"], collection["schema"]),
        }
        archive = tmp_path / "collection.tar"

        def checkpoint():
            compose("stop", "chroma")
            digest = backup(server, volumes["data"], archive)
            start()
            return digest

        def rewind(digest):
            compose("down")
            restore(server, volumes["restored"], archive, digest)
            monkeypatch.setenv("CHROMA_DATA_VOLUME", volumes["restored"])
            start()

        yield config, checkpoint, rewind
    finally:
        compose("down", "--timeout", "5")
        for volume in reversed(created):
            docker("volume", "rm", volume, capture_output=True)


@contextmanager
def sql_snapshot(db):
    url = make_url(db)
    name = "restore_point_" + uuid4().hex
    with psycopg.connect(os.environ["KOINON_CONTENT_SOURCES_TEST_PG_URL"], autocommit=True) as admin:
        # The shared migration fixture keeps one idle SQLAlchemy connection to this private test database.
        assert url.database.startswith("canon_guard_")
        admin.execute(
            "SELECT pg_terminate_backend(pid,5000) FROM pg_stat_activity "
            "WHERE datname=%s AND state='idle' AND usename=current_user",
            (url.database,),
        )
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(url.database)
            )
        )
        try:
            yield url.set(database=name).render_as_string(hide_password=False)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@contextmanager
def restricted_operator(db):
    """Exercise cutover without superuser, BYPASSRLS, or database/schema ownership."""
    role = sql.Identifier("restore_operator_" + uuid4().hex)
    with psycopg.connect(db, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS").format(role))
        try:
            for grant in (
                "USAGE ON SCHEMA canon_revision",
                "SELECT,UPDATE ON public.canon_workspaces,public.canon_sources,public.canon_source_heads",
                "SELECT,UPDATE ON canon_revision.source_roots,canon_revision.vector_sources",
                "SELECT ON canon_revision.promotions,canon_revision.writer_policy",
                "SELECT,INSERT,UPDATE ON canon_revision.vector_scopes,canon_revision.projection_routes",
                "SELECT,UPDATE ON canon_revision.projection_targets",
                "SELECT,DELETE ON canon_revision.projection_readers",
                "SELECT,INSERT ON canon_revision.projection_recovery_history",
                "EXECUTE ON FUNCTION canon_revision.hold_promotion(text,text,text,text,text,text,text,text)",
            ):
                admin.execute(sql.SQL("GRANT {} TO {}").format(sql.SQL(grant), role))
            with psycopg.connect(db, autocommit=True) as conn:
                conn.execute(sql.SQL("SET ROLE {}").format(role))
                assert conn.execute(
                    "SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user"
                ).fetchone() == (False, False)
                yield conn
        finally:
            admin.execute(sql.SQL("DROP OWNED BY {}").format(role))
            admin.execute(sql.SQL("DROP ROLE {}").format(role))


async def stage_and_promote(db, role, embedding_set, source, config):
    with psycopg.connect(db, autocommit=True) as conn:
        with conn.transaction():
            target, body = prepare(conn, embedding_set, source)
        descriptor = Jsonb(asdict(target))
        with conn.transaction():
            runtime(conn, role)
            token = journal(conn, "claim", descriptor, 60)
        async with JsonChromaVectorStore(**config) as store:
            verified = await store.publish_generation(
                json.loads(body)["records"],
                namespace="t/tenant/w/docs",
                generation_id=target.generation_id,
                manifest_sha256=target.manifest_digest,
                incarnation="blue",
            )
        with conn.transaction():
            runtime(conn, role)
            journal(conn, "begin", descriptor, token)
            conn.execute("RESET ROLE")
            native_write(conn, target, body)
            runtime(conn, role)
            journal(conn, "activate", descriptor, token, verified.manifest_sha256, verified.record_count)
        return target, json.loads(body)["records"]


async def assert_pinned(db, role, config, epoch, original, records):
    with psycopg.connect(db) as conn:
        runtime(conn, role)
        result = journal(conn, "pin", *SCOPE, [original.source_id], epoch.revision, epoch.incarnation, 60)
        (target,) = result["targets"]
        assert target["generation_id"] != original.generation_id
        assert target["version_id"] == original.version_id
        assert journal(conn, "ready", Jsonb(target))
        assert not journal(conn, "ready", Jsonb(asdict(original)))
        assert journal(conn, "lookup", *SCOPE, original.operation_id)["target"] == target
        assert journal(conn, "release", *SCOPE, result["lease_id"])
    async with JsonChromaVectorStore(**config) as store:
        verified = await store.verify_generation(
            records,
            namespace="t/tenant/w/docs",
            generation_id=target["generation_id"],
            manifest_sha256=target["manifest_digest"],
            incarnation=epoch.incarnation,
        )
        assert verified.collection_id == config["collection_id"]
        hits = await store.search_generations(
            records[0]["embedding"],
            namespace="t/tenant/w/docs",
            incarnation=epoch.incarnation,
            generations={target["generation_id"]: (target["manifest_digest"], len(records))},
            top_k=1,
        )
        assert [hit.chunk_id for hit in hits] == [records[0]["id"]]


async def test_differently_timed_restores_and_same_uuid_cannot_reuse_remote_or_sql_receipts(
    route, database, chroma, operator
):
    db, role, embedding_set = route
    config, checkpoint, rewind = chroma
    source = str(uuid4())
    with psycopg.connect(db) as conn:
        # The migration fixture deliberately creates a historical publication without a retained generation.
        conn.execute("DELETE FROM canon_sources WHERE id=%s", (database[2][0],))
        seed(conn, source)
    first, old_records = await stage_and_promote(db, role, embedding_set, source, config)
    backup_digest = checkpoint()
    with sql_snapshot(db) as earlier_db:
        latest, new_records = await stage_and_promote(db, role, embedding_set, source, config)
        # A verified missing member invalidates only its exact current target. Other sources stay available.
        other = str(uuid4())
        with psycopg.connect(earlier_db) as conn:
            seed(conn, other)
        unaffected, _ = await stage_and_promote(earlier_db, role, embedding_set, other, config)
        async with JsonChromaVectorStore(**config) as store:
            await store.delete_generation(
                [r["id"] for r in old_records],
                namespace="t/tenant/w/docs",
                generation_id=first.generation_id,
                incarnation="blue",
            )
            with pytest.raises(ChromaContractError) as missing:
                await store.verify_generation(
                    old_records,
                    namespace="t/tenant/w/docs",
                    generation_id=first.generation_id,
                    manifest_sha256=first.manifest_digest,
                    incarnation="blue",
                )
            assert missing.value.code == "generation_missing"
        with psycopg.connect(earlier_db) as conn:
            runtime(conn, role)
            both = journal(conn, "pin", *SCOPE, [source, other], 1, "blue", 60)
            assert not journal(conn, "invalidate", Jsonb(asdict(latest)))
            assert journal(conn, "invalidate", Jsonb(asdict(first)))
            assert not journal(conn, "invalidate", Jsonb(asdict(first)))
            assert not journal(conn, "pin_valid", *SCOPE, both["lease_id"])
            assert not journal(conn, "ready", Jsonb(asdict(first)))
            assert journal(conn, "ready", Jsonb(asdict(unaffected)))
            assert journal(conn, "pin", *SCOPE, [other], 1, "blue", 60)["targets"] == [asdict(unaffected)]
        # The SQL snapshot predates Chroma's second complete generation for the restored source.
        epoch = operator.new_epoch(config, 3)
        with restricted_operator(earlier_db) as conn:
            operator.disable(conn, SCOPE, epoch)
            assert (await operator.reconcile(conn, SCOPE, epoch, config))["published_sources"] == 2
        await assert_pinned(earlier_db, role, config, epoch, first, old_records)
        with psycopg.connect(earlier_db) as conn:
            history = conn.execute(
                "SELECT previous FROM canon_revision.projection_recovery_history WHERE generation_id=%s",
                (first.generation_id,),
            ).fetchone()[0]
            assert history["state"] == "failed" and history["invalidated_at"] and history["verified_at"]
            runtime(conn, role)
            assert not journal(conn, "invalidate", Jsonb(asdict(first)))

        # Restore Chroma's cold backup. Its collection UUID survives; its latest generation does not.
        new_epoch = operator.new_epoch(config, 5)
        with psycopg.connect(db, autocommit=True) as conn:
            with conn.transaction():
                runtime(conn, role)
                old_pin = journal(conn, "pin", *SCOPE, [source], 1, "blue", 60)
            with conn.transaction():
                candidate, _ = prepare(conn, embedding_set, source)
                token = journal(conn, "claim", Jsonb(asdict(candidate)), 60)
            operator.disable(conn, SCOPE, new_epoch)
            rewind(backup_digest)
            with conn.transaction():
                runtime(conn, role)
                assert not journal(conn, "pin_valid", *SCOPE, old_pin["lease_id"])
                assert not journal(conn, "ready", Jsonb(asdict(latest)))
                assert journal(conn, "claim", Jsonb(asdict(candidate)), 60) is None
            # An unexpected writer has already occupied one recovery ID with different content.
            damaged = [dict(record, text="unexpected") for record in new_records]
            gen = operator.replacement(latest, new_epoch).generation_id
            async with JsonChromaVectorStore(**config) as store:
                await store.publish_generation(
                    damaged,
                    namespace="t/tenant/w/docs",
                    generation_id=gen,
                    manifest_sha256=projection_manifest_sha256(damaged),
                    incarnation=new_epoch.incarnation,
                )
            with pytest.raises(ChromaContractError):
                await operator.reconcile(conn, SCOPE, new_epoch, config)
            with conn.transaction():
                runtime(conn, role)
                assert not journal(conn, "ready", Jsonb(asdict(latest)))
            superseded = new_epoch
            new_epoch = operator.new_epoch(config, 7)
            operator.disable(conn, SCOPE, new_epoch)
            with pytest.raises(operator.RecoveryError, match="disabled route"):
                await operator.reconcile(conn, SCOPE, superseded, config)
            recovered = await operator.reconcile(conn, SCOPE, new_epoch, config)
            assert recovered == {"published_sources": 1, "prepared_operations": 1, "enabled": True}
            with conn.transaction():
                runtime(conn, role)
                next_candidate = journal(conn, "lookup", *SCOPE, candidate.operation_id)
                assert next_candidate["state"] == "prepared"
                assert next_candidate["target"]["collection_incarnation"] == new_epoch.incarnation
                assert journal(conn, "claim", Jsonb(next_candidate["target"]), 60) > token
            archived = conn.execute(
                "SELECT previous,payload FROM canon_revision.projection_recovery_history WHERE generation_id=%s",
                (latest.generation_id,),
            ).fetchone()
            assert archived[0]["target"] == asdict(latest)
            assert json.loads(archived[1])["records"] == new_records
            with pytest.raises(psycopg.errors.CheckViolation, match="cannot be reused"), conn.transaction():
                conn.execute(
                    "UPDATE canon_revision.projection_targets SET generation_id=%s WHERE operation_id=%s",
                    (latest.generation_id, latest.operation_id),
                )
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                runtime(conn, role)
                conn.execute("SELECT payload FROM canon_revision.projection_recovery_history")
        await assert_pinned(db, role, config, new_epoch, latest, new_records)


async def test_bootstrap_rechecks_workspace_completeness_and_operator_epoch_at_cutover(
    database, chroma, operator, monkeypatch
):
    db, _, _ = database
    config, _, _ = chroma
    workspace = "empty-" + uuid4().hex
    scope = ("tenant", workspace)
    epoch = operator.new_epoch(config, 2)
    with psycopg.connect(db, autocommit=True) as conn, psycopg.connect(db, autocommit=True) as concurrent:
        conn.execute(
            "INSERT INTO canon_workspaces(id,tenant_id,name,status) VALUES(%s,'tenant','Documents','active')",
            (workspace,),
        )
        with pytest.raises(operator.RecoveryError, match="disabled route"):
            await operator.reconcile(conn, scope, epoch, config)
        operator.disable(conn, scope, epoch)
        source = str(uuid4())
        enable = operator.enable_verified

        def insert_before_cutover(*args):
            concurrent.execute(
                """INSERT INTO canon_sources(id,tenant_id,workspace_id,kind,status,content_sha256,content_bytes,
                                             n_chunks,metadata_json)
                   VALUES(%s,'tenant',%s,'text','ingested',%s,4,1,'{}')""",
                (source, workspace, "b" * 64),
            )
            return enable(*args)

        with monkeypatch.context() as patch:
            patch.setattr(operator, "enable_verified", insert_before_cutover)
            with pytest.raises(operator.RecoveryError, match="lacks its exact retained projection"):
                await operator.reconcile(conn, scope, epoch, config)
        assert conn.execute(
            "SELECT enabled FROM canon_revision.projection_routes WHERE tenant_id=%s AND workspace_id=%s",
            scope,
        ).fetchone() == (False,)
        concurrent.execute("DELETE FROM canon_sources WHERE id=%s", (source,))
        fresh = operator.new_epoch(config, 4)

        def supersede_before_cutover(*args):
            operator.disable(concurrent, scope, fresh)
            return enable(*args)

        with monkeypatch.context() as patch:
            patch.setattr(operator, "enable_verified", supersede_before_cutover)
            with pytest.raises(operator.RecoveryError, match="disabled route"):
                await operator.reconcile(conn, scope, epoch, config)
        result = await operator.reconcile(conn, scope, fresh, config)
        assert result == {"published_sources": 0, "prepared_operations": 0, "enabled": True}
        with pytest.raises(operator.RecoveryError, match="fresh"):
            operator.disable(conn, scope, fresh)

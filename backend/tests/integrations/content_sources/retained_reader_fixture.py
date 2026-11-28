# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Install an original Google document import before upgrading its database for reader tests."""

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, text

from koinon.catalog.entities import CatalogEntry, Tenant
from koinon.integrations.content_sources.entities import PersonalSourceConnection
from koinon.integrations.content_sources.sync_entities import SourceImportedAsset, SourceImportedVersion
from koinon.knowledge.bulk.dtos import FileBatchCreate
from koinon.knowledge.bulk.entities import BulkBatch, BulkItem, BulkQuota
from koinon.knowledge.bulk.repositories import BulkRepository
from koinon.knowledge.bulk.service import digest, key_digest
from tests.integrations.content_sources.test_source_migration_postgres import upgrade_sources


def single_item_batch(
    batch_id,
    subject,
    *,
    client_item_id,
    filename,
    mode,
    size_bytes,
    sha256,
    destination=("workspace", "project", "folder"),
    admission=None,
):
    request = FileBatchCreate.model_validate(
        {
            "destination": dict(zip(("workspace_id", "project_id", "parent_id"), destination, strict=True)),
            "items": [
                {
                    "client_item_id": client_item_id,
                    "filename": filename,
                    "mode": mode,
                    "size_bytes": size_bytes,
                    "sha256": sha256,
                }
            ],
        }
    ).model_dump(mode="json")
    hash_input = [subject, None, request]
    if admission is not None:
        evidence = asdict(admission)
        hash_input.append(evidence)
        manifest = {**request, "_source_admission": evidence}
    else:
        manifest = request
    return {
        "id": batch_id,
        "subject": subject,
        **request["destination"],
        "key_hash": key_digest(batch_id),
        "request_hash": digest(hash_input),
        "request_json": manifest,
        "total_bytes": size_bytes,
    }


async def charge_seeded_batch(session, tenant, batch):
    repository = BulkRepository(session=session)
    quota = await repository.quota("tenant:" + tenant)
    quota.reserved_bytes += batch["total_bytes"]
    await session.flush()
    await repository.charge_batch(tenant, batch["id"])


def migrate_retained_reader_database(target):
    engine = create_engine(target.set(drivername="postgresql+psycopg"))
    try:
        upgrade_sources(engine, "koinon_0051_audit_provenance")
        with engine.begin() as db:
            seed_document(db)
        upgrade_sources(engine)
    finally:
        engine.dispose()


def seed_document(db):
    now = datetime.now(UTC)
    db.execute(Tenant.__table__.insert().values(id="north", name="North"))
    parent = None
    for identifier, kind in (
        ("workspace", "workspace"),
        ("project", "project"),
        ("folder", "folder"),
        ("source", "source"),
        ("asset", "document"),
    ):
        db.execute(
            CatalogEntry.__table__.insert().values(
                id=identifier,
                tenant_id="north",
                kind=kind,
                name=identifier,
                workspace_id="workspace",
                project_id="project",
                parent_id=parent,
                created_by="owner",
            )
        )
        parent = identifier
    db.execute(
        PersonalSourceConnection.__table__.insert().values(
            id="connection",
            tenant_id="north",
            owner="owner",
            provider="google_drive",
            status="connected",
            external_subject="remote-owner",
            issuer="https://accounts.google.com",
            config_fingerprint="f" * 64,
            scopes=["https://www.googleapis.com/auth/drive.readonly"],
        )
    )
    db.execute(
        text("""
        INSERT INTO koinon_content_mappings(id,tenant_id,owner,connection_id,provider,external_subject,
            issuer,config_fingerprint,drive_id,root_id,workspace_id,project_id,parent_id,request_json,
            request_sha256,status,revision,reviewed_at,created_at,updated_at)
        VALUES ('mapping','north','owner','connection','google_drive','remote-owner',
            'https://accounts.google.com',:fingerprint,'drive','root','workspace','project','folder',
            '{}',:request,'active',1,now(),now(),now())
    """),
        {"fingerprint": "f" * 64, "request": "a" * 64},
    )
    db.execute(
        text("""
        INSERT INTO koinon_content_objects(id,tenant_id,mapping_id,item_id,generation,mapping_revision,
            remote_version,state,updated_at)
        VALUES ('object','north','mapping','file',1,1,'v1','imported',now())
    """)
    )
    batch = single_item_batch(
        "batch",
        "owner",
        client_item_id="file",
        filename="file.txt",
        mode="document",
        size_bytes=1,
        sha256="d" * 64,
    )
    db.execute(BulkQuota.__table__.insert().values(id="tenant:north", reserved_bytes=batch["total_bytes"]))
    db.execute(
        BulkBatch.__table__.insert().values(**batch, tenant_id="north", expires_at=now + timedelta(days=1))
    )
    receipt = {
        "domain": "canon",
        "native_workspace_id": "native-space",
        "native_source_id": "native-doc",
        "native_asset_id": "native-doc",
        "source_version_id": "v1",
        "extraction_id": "extraction",
    }
    db.execute(
        BulkItem.__table__.insert().values(
            id="item",
            batch_id="batch",
            ordinal=0,
            **batch["request_json"]["items"][0],
            source_id="source",
            asset_id="asset",
            status="succeeded",
            native_workspace_id="native-space",
            native_id="native-doc",
            receipt_json=receipt,
        )
    )

    db.execute(
        text("""
        INSERT INTO koinon_content_imports(id,tenant_id,mapping_id,mapping_revision,object_id,generation,
            intake_item_id,provider,external_subject,drive_id,remote_item_id,remote_version,source_id,asset_id,
            sha256,size_bytes,created_at,receipt_json,committed_at)
        VALUES('attempt','north','mapping',1,'object',1,'item','google_drive','remote-owner','drive',
            'file','v1','source','asset',:digest,1,now(),CAST(:receipt AS json),now())
    """),
        {"digest": "d" * 64, "receipt": json.dumps(receipt)},
    )
    db.execute(
        SourceImportedAsset.__table__.insert().values(
            asset_id="asset", tenant_id="north", source_id="source", initial_attempt_id="attempt"
        )
    )
    db.execute(
        SourceImportedVersion.__table__.insert().values(
            attempt_id="attempt",
            tenant_id="north",
            source_id="source",
            asset_id="asset",
            domain="canon",
            native_workspace_id="native-space",
            native_source_id="native-doc",
            native_asset_id="native-doc",
            native_version_id="v1",
            extraction_id="extraction",
        )
    )

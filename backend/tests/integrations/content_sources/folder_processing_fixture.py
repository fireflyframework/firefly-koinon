# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Start folder API and worker processes with the native document publication profile."""

import json
from contextlib import AsyncExitStack, asynccontextmanager, closing
from hashlib import sha256
from uuid import uuid4

import pytest
from flycanon.core.services.embeddings.embedding_sets import EmbeddingSetService

from koinon.catalog.service import CatalogService
from koinon.integrations.content_sources.mapping_repository import SourceMappingRepository
from koinon.knowledge.adapters import native_scope
from koinon.knowledge.beans import native_bean
from koinon.knowledge.connections.entities import KnowledgeConnection
from koinon.knowledge.service import KnowledgeFacade
from koinon.security.authority import primary_authority


def configure_claimed_source(monkeypatch, roles, tmp_path, retention):
    for key, value in {
        "KOINON_ANSWER_PROOFS_ENABLED": "true",
        "KOINON_ANSWER_PROOFS_API_ROLE": roles["KOINON_DATABASE_URL"].username,
        "KOINON_ANSWER_PROOFS_PUBLISHER_ROLE": roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].username,
        "KOINON_OIDC_ISSUER": "https://identity.example.test/realms/koinon",
        "KOINON_SCHEMA_POLICY": "none",
        "KOINON_DOCUMENT_STORAGE_ROOT": str(tmp_path / "native-originals"),
        "KOINON_STRUCTURED_STORAGE_ROOT": str(tmp_path / "tables"),
        "PYFLY_KOINON_KNOWLEDGE_BULK_STORAGE_ROOT": str(tmp_path / "private"),
        "KOINON_RETAINED_ORIGINALS_BACKEND": "s3",
        "KOINON_RETAINED_ORIGINALS_S3_BUCKET": retention.s3_bucket,
        "KOINON_RETAINED_ORIGINALS_S3_PREFIX": retention.s3_prefix,
        "KOINON_RETAINED_ORIGINALS_S3_ENDPOINT_URL": retention.s3_endpoint_url,
        "KOINON_RETAINED_ORIGINALS_S3_REGION": retention.s3_region,
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("FLYCANON_EMBEDDING_DIMENSIONS", "64")


def document_profiles(minio, retention):
    import boto3

    admin, connection = minio
    bucket, prefix = retention.s3_bucket, uuid4().hex
    admin.put_object_lock_configuration(
        Bucket=bucket,
        ObjectLockConfiguration={
            "ObjectLockEnabled": "Enabled",
            "Rule": {"DefaultRetention": {"Mode": "COMPLIANCE", "Days": 1}},
        },
    )
    marker = json.dumps({"account": "minio-local", "installation": str(uuid4())}).encode()
    version = admin.put_object(Bucket=bucket, Key=f"{prefix}/.koinon/installation", Body=marker)["VersionId"]
    profile = {
        "backend": "s3",
        "s3_bucket": bucket,
        "s3_prefix": prefix,
        "s3_region": retention.s3_region,
        "s3_endpoint_url": retention.s3_endpoint_url,
        "s3_installation_version": version,
        "s3_installation_sha256": sha256(marker).hexdigest(),
    }
    arn = f"arn:aws:s3:::{bucket}"
    retained = f"{retention.s3_prefix}/retained-originals/"

    def allow(actions, resource, **conditions):
        return {"Effect": "Allow", "Action": actions, "Resource": resource, **conditions}

    read = [allow(["s3:GetObject", "s3:GetObjectVersion", "s3:GetObjectRetention"], f"{arn}/{prefix}/*")]
    write = [
        *read,
        allow("s3:PutObject", f"{arn}/{prefix}/koinon/*"),
        allow(["s3:GetObject", "s3:GetObjectVersion", "s3:GetObjectLegalHold"], f"{arn}/{retained}*"),
        allow(
            ["s3:PutObject", "s3:PutObjectLegalHold"],
            f"{arn}/{retained}*",
            Condition={"StringEquals": {"s3:object-lock-legal-hold": "ON"}},
        ),
        allow("s3:ListBucketVersions", arn, Condition={"StringLike": {"s3:prefix": retained + "*"}}),
    ]
    with closing(boto3.client("sts", **connection)) as sts:

        def role(name, statements):
            return sts.assume_role(
                RoleArn=f"arn:aws:iam::123456789012:role/{name}",
                RoleSessionName=name,
                DurationSeconds=900,
                Policy=json.dumps({"Version": "2012-10-17", "Statement": statements}),
            )["Credentials"]

        return profile, role("document-reader", read), role("document-writer", write)


def use_credential(environment, credentials):
    import boto3

    for key, field in (
        ("AWS_ACCESS_KEY_ID", "AccessKeyId"),
        ("AWS_SECRET_ACCESS_KEY", "SecretAccessKey"),
        ("AWS_SESSION_TOKEN", "SessionToken"),
    ):
        environment.setenv(key, credentials[field])
    environment.setattr(boto3, "DEFAULT_SESSION", None)


async def bind_document_index(api, workspace):
    actor = "issuer|alice"
    entry = await api.get_bean(CatalogService).get(actor, "tenant", workspace)
    native = await api.get_bean(KnowledgeFacade)._workspace(actor, "tenant", entry, "canon")
    with native_scope("canon", "tenant", native.native_id, actor):
        index = await native_bean(api.container, EmbeddingSetService).ensure_active(
            tenant_id="tenant", workspace_id=native.native_id
        )
    async with primary_authority(read_only=False):
        session = api.get_bean(SourceMappingRepository)._require_session()
        assignment = await session.get(KnowledgeConnection, "folder-documents")
        assignment.space_id = index.set_id


@pytest.fixture
async def publishing_process(folder_process, folder_roles, managed_originals, minio, tmp_path, monkeypatch):
    retention = managed_originals().resource.settings
    documents, reader, writer = document_profiles(minio, retention)
    configure_claimed_source(monkeypatch, folder_roles, tmp_path, retention)
    staging = tmp_path / "private"
    staging.mkdir(mode=0o700)
    child_profile = tmp_path / "claimed-documents.json"
    child_profile.write_text(json.dumps({"koinon": {"storage": {"documents": documents}}}))
    child_profile.chmod(0o600)
    monkeypatch.setenv("KOINON_CLAIMED_CONFIG_FILE", str(child_profile))
    monkeypatch.setenv("KOINON_ASSISTANTS_ALLOWED_PROVIDER_HOSTS", '["127.0.0.1"]')
    monkeypatch.setenv("FLYCANON_EMBEDDING_MODEL", "ollama:embedding")
    use_credential(monkeypatch, reader)

    @asynccontextmanager
    async def start(role):
        def configure(config):
            config["koinon"]["storage"]["documents"] = documents
            config["koinon"]["assistants"] = {"allowed_provider_hosts": ["127.0.0.1"]}
            if role == "worker":
                local.setenv("PYFLY_KOINON_CONTENT_SOURCES_ENABLED", "true")
                local.setenv("PYFLY_KOINON_CONTENT_SOURCES_SYNCHRONIZATION_ENABLED", "true")
                config["koinon"]["knowledge"]["bulk"] = {"storage_root": str(staging), "worker_enabled": True}
                config["koinon"]["storage"]["structured"] = {"root": str(tmp_path / "structured")}

        async with AsyncExitStack() as resources:
            with monkeypatch.context() as local:
                if role == "worker":
                    use_credential(local, writer)
                context = await resources.enter_async_context(folder_process(role, configure=configure))
            yield context

    return start

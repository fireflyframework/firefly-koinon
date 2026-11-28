# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Apply current private-file policy to original, independently verified run attachments."""

from koinon.assistants.memory.integrity import original_attachment_digest
from koinon.evidence.access import unavailable
from koinon.knowledge.attachments.ports import AttachmentPolicyRef


async def authorize_recorded_attachments(access, manifest, dependency, group):
    if (
        group.generation_id != manifest.generation_id
        or group.dependency_run_id != dependency.run_id
        or group.original_attachment_sha256 != dependency.attachment_sha256
    ):
        raise unavailable()
    refs = []
    for ordinal, link in enumerate(group.links):
        if (link.ordinal, link.run_id, link.message_id, link.tenant_id, link.subject, link.thread_id) != (
            ordinal,
            dependency.run_id,
            dependency.user_message_id,
            manifest.tenant_id,
            manifest.subject,
            dependency.thread_id,
        ):
            raise unavailable()
        refs.append(
            AttachmentPolicyRef(
                id=link.attachment_id,
                tenant_id=link.tenant_id,
                thread_id=link.thread_id,
                subject=link.subject,
                sha256=link.sha256,
                revision=link.revision,
                filename_native_sha256=link.filename_native_sha256,
                media_type=link.media_type,
                kind=link.kind,
                size_bytes=link.size_bytes,
                expires_at=link.expires_at,
            )
        )
    if not refs and group.original_attachment_sha256 != original_attachment_digest(()):
        raise unavailable()
    if access is None:
        if refs:
            raise unavailable()
    else:
        await access.authorize_identity(
            manifest.subject, manifest.tenant_id, dependency.thread_id, tuple(refs)
        )

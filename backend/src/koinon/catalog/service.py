# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Catalog operations enforce persisted membership and complete ancestry."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pyfly.container import Provider, service
from pyfly.data.relational.sqlalchemy import LockMode, transactional
from pyfly.data.transaction import current_unit_of_work
from pyfly.kernel import ConflictException, InvalidRequestException

from koinon.catalog.ancestry import MAX_ANCESTRY, MAX_FOLDER_ANCESTRY, validated_ancestry
from koinon.catalog.entities import INTERNAL_METADATA_KEYS, AuditEvent, CatalogEntry, Membership
from koinon.catalog.errors import AccessDenied, InvalidHierarchy
from koinon.catalog.membership_lookup import ManagedMembershipLookup
from koinon.catalog.ports import (
    ManagedMembershipReader,
    MembershipEventRecorder,
    MembershipRecord,
    SourceCatalogPolicy,
)
from koinon.catalog.repositories import (
    AuditRepository,
    CatalogIdentity,
    CatalogRepository,
    MembershipRepository,
    TenantRepository,
)
from koinon.catalog.source_mutations import source_mutation
from koinon.security.authority import primary_authority
from koinon.security.policy_reads import policy_read, snapshot_values
from koinon.tokens.authorization import TokenRestriction
from koinon.tokens.entities import PersonalToken

_READ = frozenset(
    {
        "catalog:read",
        "knowledge:search",
        "chat:use",
        "exports:read",
        "exports:write",
        "shares:read",
        "shares:write",
        "evidence:read",
        "activity:read",
    }
)
_OPERATOR = _READ | {
    "query:execute",
    "catalog:write",
    "ingest:write",
    "providers:write",
    "agents:write",
    "jobs:manage",
    "sources:configure",
    "indexes:manage",
    "audit:read",
}
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "viewer": _READ,
    "analyst": _READ | {"query:execute"},
    "editor": _READ | {"query:execute", "catalog:write", "ingest:write"},
    "operator": _OPERATOR,
    "admin": _OPERATOR | {"members:write", "settings:write", "identity:manage"},
}

PARENTS: dict[str, frozenset[str | None]] = {
    "workspace": frozenset({None}),
    "project": frozenset({"workspace"}),
    "collection": frozenset({"project", "collection", "corpus"}),
    "corpus": frozenset({"project", "collection", "corpus"}),
    "source": frozenset({"collection", "corpus"}),
    "document": frozenset({"source"}),
    "dataset": frozenset({"source"}),
    "knowledge_item": frozenset({"collection", "corpus"}),
    "chunk": frozenset({"document"}),
    "table": frozenset({"dataset"}),
    "index_version": frozenset({"collection", "corpus", "source", "dataset"}),
    "query_session": frozenset({"project"}),
}


@dataclass(frozen=True, slots=True)
class _MembershipObservation:
    tenant_id: str
    workspace_id: str | None
    role: str
    expires_at: datetime | None = None


@service
class CatalogService:
    def __init__(
        self,
        tenant_repository: TenantRepository,
        membership_repository: MembershipRepository,
        catalog_repository: CatalogRepository,
        audit_repository: AuditRepository | None = None,
        restriction: TokenRestriction | None = None,
        managed_memberships: ManagedMembershipReader | None = None,
        managed_provider: Provider[ManagedMembershipReader | None] | None = None,
        membership_events: MembershipEventRecorder | None = None,
        source_policy: Provider[SourceCatalogPolicy | None] | None = None,
        managed_lookup: ManagedMembershipLookup | None = None,
    ):
        self.tenant_repository = tenant_repository
        self.membership_repository = membership_repository
        self.catalog_repository = catalog_repository
        self.audit_repository = audit_repository
        self.restriction = restriction
        self._managed_memberships = managed_memberships
        self._managed_provider = managed_lookup if managed_lookup is not None else managed_provider
        self.membership_events = membership_events
        self.source_policy = source_policy

    @staticmethod
    def require_knowledge_review(kind):
        if kind == "knowledge_item":
            raise InvalidHierarchy(
                "Use an explicitly confirmed knowledge intent for repository changes",
                code="KNOWLEDGE_REVIEW_REQUIRED",
            )

    async def _publication_state(self, permit, target_id):
        from koinon.integrations.content_sources.source_publication import publication_state

        return await publication_state(permit, self.catalog_repository._require_session(), target_id)

    @property
    def managed_memberships(self) -> ManagedMembershipReader | None:
        if self._managed_provider is not None:
            return self._managed_provider.get()
        return self._managed_memberships

    def effective_membership_rows(self):
        if self.managed_memberships is not None:
            return self.managed_memberships.effective_membership_rows()
        from sqlalchemy import select

        return select(Membership).where(Membership.active.is_(True)).subquery("effective_memberships")

    async def _refresh_managed_memberships(self, subject: str) -> None:
        # Directory observations must finish before a policy snapshot or tenant write unit begins.
        if current_unit_of_work("primary") is None and self.managed_memberships is not None:
            await self.managed_memberships.load_managed_memberships(subject)

    async def memberships(self, subject: str) -> list[MembershipRecord]:
        await self._refresh_managed_memberships(subject)
        return await self._memberships(subject)

    @primary_authority()
    async def _memberships(self, subject: str) -> list[MembershipRecord]:
        observed = snapshot_values(self, "memberships")
        records = observed.get(subject) if observed is not None else None
        if records is None:
            records = list(await self.membership_repository.find_all(subject=subject, active=True))
            if self.managed_memberships is not None:
                records.extend(await self.managed_memberships.load_managed_memberships(subject))
            if observed is not None:
                observed[subject] = records
        grant = await self.restriction.grant(subject) if self.restriction else None
        now = datetime.now(UTC)
        return [
            row
            for row in records
            if (grant is None or row.tenant_id == grant.tenant_id)
            and (getattr(row, "expires_at", None) is None or row.expires_at > now)
        ]

    async def permissions(
        self, subject: str, tenant_id: str, workspace_id: str | None = None
    ) -> frozenset[str]:
        await self._refresh_managed_memberships(subject)
        return await self._permissions(subject, tenant_id, workspace_id)

    @primary_authority()
    async def _permissions(
        self, subject: str, tenant_id: str, workspace_id: str | None = None
    ) -> frozenset[str]:
        memberships = await self.memberships(subject)
        grant = await self.restriction.grant(subject) if self.restriction else None
        return self._resolved_permissions(memberships, tenant_id, workspace_id, grant)

    @staticmethod
    def _resolved_permissions(
        memberships: Sequence[MembershipRecord | _MembershipObservation],
        tenant_id: str,
        workspace_id: str | None = None,
        grant: PersonalToken | None = None,
    ) -> frozenset[str]:
        granted: set[str] = set()
        for member in memberships:
            if member.tenant_id == tenant_id and (
                member.workspace_id is None or member.workspace_id == workspace_id
            ):
                granted.update(ROLE_PERMISSIONS.get(member.role, frozenset()))
        if grant is not None:
            if grant.tenant_id != tenant_id or (
                workspace_id is not None
                and grant.workspace_ids is not None
                and workspace_id not in grant.workspace_ids
            ):
                return frozenset()
            granted.intersection_update(grant.scopes)
            if workspace_id is None and (grant.workspace_ids is not None or grant.asset_ids is not None):
                granted.intersection_update({"catalog:read"})
        return frozenset(granted)

    async def authorize(
        self, subject: str, tenant_id: str, permission: str, workspace_id: str | None = None
    ) -> None:
        await self._refresh_managed_memberships(subject)
        await self._authorize(subject, tenant_id, permission, workspace_id)

    @primary_authority()
    async def _authorize(
        self, subject: str, tenant_id: str, permission: str, workspace_id: str | None = None
    ) -> None:
        await self._validate_workspace(tenant_id, workspace_id)
        memberships = await self.memberships(subject)
        grant = await self.restriction.grant(subject) if self.restriction else None
        self._require_permission(memberships, tenant_id, permission, workspace_id, grant)

    def _require_permission(self, memberships, tenant_id, permission, workspace_id, grant):
        if permission not in self._resolved_permissions(memberships, tenant_id, workspace_id, grant):
            if (
                grant is not None
                and grant.tenant_id == tenant_id
                and grant.asset_ids is None
                and (grant.workspace_ids is None or workspace_id in grant.workspace_ids)
                and permission not in grant.scopes
                and permission in self._resolved_permissions(memberships, tenant_id, workspace_id)
            ):
                raise AccessDenied("API token lacks the required permission", code="TOKEN_INSUFFICIENT_SCOPE")
            raise AccessDenied("Resource is not accessible in the selected context", code="ACCESS_DENIED")

    async def authorized_identity_paths(
        self, subject: str, tenant_id: str, entry_ids: tuple[str, ...]
    ) -> tuple[CatalogIdentity, ...]:
        """Authorize selected entries and their parents using fresh call-local observations."""
        await self._refresh_managed_memberships(subject)
        async with policy_read():
            return await self._authorize_identity_batch(subject, tenant_id, entry_ids, paths=True)

    async def authorize_identities(self, subject: str, tenant_id: str, entry_ids: tuple[str, ...]) -> None:
        """Authorize exact candidates; parents support resource checks, not additional grants."""
        await self._refresh_managed_memberships(subject)
        async with policy_read():
            await self._authorize_identity_batch(subject, tenant_id, entry_ids, paths=False)

    async def _authorize_identity_batch(self, subject, tenant_id, entry_ids, *, paths):
        roots = tuple(dict.fromkeys(entry_ids))
        if not roots:
            return ()
        identities = await self.catalog_repository.identity_ancestry(tenant_id, roots)
        graph = {entry.id: entry for entry in identities}
        if any(identifier not in graph for identifier in roots):
            raise AccessDenied("Resource is not accessible in the selected context", code="ACCESS_DENIED")
        checked = identities if paths else tuple(graph[identifier] for identifier in roots)
        workspaces = {entry.id: entry.kind for entry in identities}
        missing = tuple(
            sorted({entry.workspace_id for entry in checked if entry.workspace_id} - workspaces.keys())
        )
        workspaces.update(await self.catalog_repository.workspace_kinds(tenant_id, missing))
        native = await self.membership_repository.policy_rows(subject)
        observations = tuple(_MembershipObservation(*row) for row in native)
        if self.managed_memberships is not None:
            observations += tuple(
                _MembershipObservation(row.tenant_id, row.workspace_id, row.role, row.expires_at)
                for row in await self.managed_memberships.load_managed_memberships(subject)
            )

        async def parent_reader(identifier):
            return graph.get(identifier)

        async def validate(entry):
            self._require_workspace_kind(entry.workspace_id, workspaces.get(entry.workspace_id))
            grant = await self.restriction.grant(subject) if self.restriction else None
            now = datetime.now(UTC)
            memberships = tuple(
                row
                for row in observations
                if (grant is None or row.tenant_id == grant.tenant_id)
                and (row.expires_at is None or row.expires_at > now)
            )
            self._require_permission(memberships, tenant_id, "catalog:read", entry.workspace_id, grant)
            if self.restriction is not None:
                await self.restriction.resource(subject, entry, parent_reader=parent_reader)
            if entry.kind == "knowledge_item":
                bounds = self._curated_bounds(memberships, tenant_id, grant)
                if not await self.catalog_repository.curated_visible(tenant_id, entry.id, **bounds):
                    raise AccessDenied("Knowledge source roots are unavailable", code="ACCESS_DENIED")

        for entry in checked:
            await validate(entry)
        # A qualifying membership or token may expire while another resource is evaluated.
        # Recheck every resource, using the current clock and actual credential policy.
        for entry in checked:
            await validate(entry)
        return identities

    async def _prefetch_ancestry(self, tenant_id: str, entry_ids) -> None:
        observed = snapshot_values(self, "entries")
        kinds = snapshot_values(self, "workspace-kinds")
        if observed is None or kinds is None:
            return
        missing = tuple(dict.fromkeys(value for value in entry_ids if (tenant_id, value) not in observed))
        if not missing:
            return
        for value in missing:
            observed[(tenant_id, value)] = []
        for start in range(0, len(missing), 200):
            rows = await self.catalog_repository.ancestry_rows(tenant_id, missing[start : start + 200])
            for row in rows:
                observed[(tenant_id, row.id)] = [row]
                kinds[(tenant_id, row.id)] = row.kind

    async def _scoped_entry(self, tenant_id: str, entry_id: str, *, lock=False) -> CatalogEntry:
        observed = snapshot_values(self, "entries") if not lock else None
        key = (tenant_id, entry_id)
        if observed is not None and key not in observed:
            await self._prefetch_ancestry(tenant_id, (entry_id,))
        rows = observed.get(key) if observed is not None else None
        if rows is None:
            rows = await self.catalog_repository.find_all(id=entry_id, tenant_id=tenant_id)
            if observed is not None:
                observed[key] = rows
        if not rows:
            raise AccessDenied("Resource is not accessible in the selected context", code="ACCESS_DENIED")
        return (
            await self.catalog_repository.find_by_id(entry_id, lock=LockMode.PESSIMISTIC_WRITE)
            if lock
            else rows[0]
        )

    async def get_identity(self, subject: str, tenant_id: str, entry_id: str):
        """Authorize a path without loading its name, metadata or retained payload."""
        entry = await self.catalog_repository.identity(tenant_id, entry_id)
        if entry is None:
            raise AccessDenied("Resource is not accessible in the selected context", code="ACCESS_DENIED")
        await self.authorize(subject, tenant_id, "catalog:read", entry.workspace_id)
        if self.restriction:
            await self.restriction.resource(
                subject,
                entry,
                parent_reader=lambda identifier: self.catalog_repository.identity(tenant_id, identifier),
            )
        if entry.kind == "knowledge_item":
            bounds = await self.curated_read_bounds(subject, tenant_id)
            if not await self.catalog_repository.curated_visible(tenant_id, entry.id, **bounds):
                raise AccessDenied("Knowledge source roots are unavailable", code="ACCESS_DENIED")
        return entry

    async def get(self, subject: str, tenant_id: str, entry_id: str) -> CatalogEntry:
        entry = await self._scoped_entry(tenant_id, entry_id)
        await self.authorize(subject, tenant_id, "catalog:read", entry.workspace_id)
        if self.restriction:
            await self.restriction.resource(
                subject, entry, parent_reader=lambda identifier: self._scoped_entry(tenant_id, identifier)
            )
        if entry.kind == "knowledge_item":
            bounds = await self.curated_read_bounds(subject, tenant_id)
            if not await self.catalog_repository.curated_visible(tenant_id, entry.id, **bounds):
                raise AccessDenied("Knowledge source roots are unavailable", code="ACCESS_DENIED")
        return entry

    async def curated_read_bounds(self, subject, tenant_id):
        memberships = await self.memberships(subject)
        grant = await self.restriction.grant(subject) if self.restriction else None
        return self._curated_bounds(memberships, tenant_id, grant)

    @staticmethod
    def _curated_bounds(memberships, tenant_id, grant):
        grants = [
            member
            for member in memberships
            if member.tenant_id == tenant_id and "catalog:read" in ROLE_PERMISSIONS.get(member.role, ())
        ]
        allowed = (
            None
            if any(member.workspace_id is None for member in grants)
            else [member.workspace_id for member in grants if member.workspace_id is not None]
        )
        if grant is not None and grant.workspace_ids is not None:
            allowed = (
                grant.workspace_ids if allowed is None else sorted(set(allowed) & set(grant.workspace_ids))
            )
        return {
            "allowed_workspaces": allowed,
            "allowed_assets": grant.asset_ids if grant else None,
            "allowed_resources": grant.resource_ids if grant else None,
        }

    async def list(
        self,
        subject: str,
        tenant_id: str,
        *,
        parent_id: str | None = None,
        kind: str | None = None,
        workspace_id: str | None = None,
        include_archived: bool = False,
        _include_imported: bool = False,
    ) -> list[CatalogEntry]:
        if parent_id is not None:
            parent = await self.get(subject, tenant_id, parent_id)
            if workspace_id is not None and workspace_id != parent.workspace_id:
                raise InvalidHierarchy("Parent and selected workspace disagree", code="INVALID_WORKSPACE")
            workspace_id = parent.workspace_id
        grants = [
            m
            for m in await self.memberships(subject)
            if m.tenant_id == tenant_id and "catalog:read" in ROLE_PERMISSIONS.get(m.role, frozenset())
        ]
        if not grants:
            raise AccessDenied("Resource is not accessible in the selected context", code="ACCESS_DENIED")
        if workspace_id is not None:
            await self.authorize(subject, tenant_id, "catalog:read", workspace_id)
        filters: dict = {"tenant_id": tenant_id}
        if parent_id is not None:
            filters["parent_id"] = parent_id
        if kind is not None:
            filters["kind"] = kind
        if workspace_id is not None:
            filters["workspace_id"] = workspace_id
        rows = (
            await self.catalog_repository.find_all(**filters)
            if _include_imported
            else await self.catalog_repository.local_list(**filters)
        )
        tenant_wide = any(m.workspace_id is None for m in grants)
        allowed_workspaces = {m.workspace_id for m in grants}
        visible = [entry for entry in rows if tenant_wide or entry.workspace_id in allowed_workspaces]
        grant = await self.restriction.grant(subject) if self.restriction else None
        if grant is not None and self.restriction is not None:
            if "catalog:read" not in grant.scopes:
                raise AccessDenied("API token lacks catalog access", code="TOKEN_SCOPE_DENIED")
            await self._prefetch_ancestry(tenant_id, [entry.id for entry in visible])
            restricted = []
            for entry in visible:
                try:
                    await self.restriction.resource(
                        subject,
                        entry,
                        parent_reader=lambda identifier: self._scoped_entry(tenant_id, identifier),
                    )
                except AccessDenied:
                    continue
                restricted.append(entry)
            visible = restricted
        if any(entry.kind == "knowledge_item" for entry in visible):
            admitted = await self.catalog_repository.curated_ids(
                tenant_id, **await self.curated_read_bounds(subject, tenant_id)
            )
            visible = [entry for entry in visible if entry.kind != "knowledge_item" or entry.id in admitted]
        if include_archived:
            return visible
        ancestry = {entry.id: entry for entry in await self.catalog_repository.ancestry_identities(tenant_id)}

        def active(entry):
            seen = set()
            while entry is not None:
                if entry.id in seen or len(seen) >= 16 or entry.status == "archived":
                    return False
                seen.add(entry.id)
                if entry.parent_id is not None and entry.parent_id not in ancestry:
                    return False
                entry = ancestry.get(entry.parent_id)
            return True

        return [entry for entry in visible if active(entry)]

    @source_mutation
    @transactional
    async def create(
        self,
        subject: str,
        tenant_id: str,
        *,
        kind: str,
        name: str,
        parent_id: str | None = None,
        metadata: dict | None = None,
        description: str = "",
        _source_create_id: str | None = None,
    ) -> CatalogEntry:
        await self._lock_tenant(tenant_id)
        self.require_knowledge_review(kind)
        if kind not in PARENTS or not name.strip() or len(name.strip()) > 255:
            raise InvalidHierarchy(
                "Choose a valid kind and a name from 1 to 255 characters", code="INVALID_RESOURCE"
            )
        parent = await self._scoped_entry(tenant_id, parent_id) if parent_id is not None else None
        if self.restriction and parent:
            await self.restriction.resource(subject, parent, write=True)
        workspace_id = parent.workspace_id if parent else None
        await self.authorize(subject, tenant_id, "catalog:write", workspace_id)
        return await self._write_create(
            subject,
            tenant_id,
            kind=kind,
            name=name,
            parent_id=parent_id,
            metadata=metadata,
            description=description,
            create_id=_source_create_id,
            source_write=_source_create_id is not None,
        )

    async def _write_create(
        self,
        actor: str,
        tenant_id: str,
        *,
        kind: str,
        name: str,
        parent_id: str | None = None,
        metadata: dict | None = None,
        description: str = "",
        create_id: str | None = None,
        source_write: bool = False,
        installation_run_id: str | None = None,
        system_key: str | None = None,
    ) -> CatalogEntry:
        """Shared domain write; callers admit public authority or the installation ledger first."""
        self.require_knowledge_review(kind)
        if kind not in PARENTS or not name.strip() or len(name.strip()) > 255:
            raise InvalidHierarchy(
                "Choose a valid kind and a name from 1 to 255 characters", code="INVALID_RESOURCE"
            )
        if system_key is not None and (
            kind not in {"workspace", "project", "collection", "corpus"}
            or not installation_run_id
            or not system_key.strip()
            or len(system_key) > 64
        ):
            raise InvalidHierarchy(
                "System identity requires an installed folder", code="INVALID_SYSTEM_SPACE"
            )
        parent = await self._scoped_entry(tenant_id, parent_id) if parent_id is not None else None
        workspace_id = parent.workspace_id if parent else None
        if (parent.kind if parent else None) not in PARENTS[kind]:
            raise InvalidHierarchy("This resource requires a compatible parent", code="INVALID_PARENT")
        if parent is not None:

            async def read(identifier: str) -> CatalogEntry:
                return await self._scoped_entry(tenant_id, identifier)

            chain = await validated_ancestry(parent, read, PARENTS)
            limit = MAX_FOLDER_ANCESTRY if kind in {"collection", "corpus"} else MAX_ANCESTRY
            if len(chain) >= limit:
                raise InvalidHierarchy("Choose a shallower folder", code="INVALID_ANCESTRY")
        if metadata and INTERNAL_METADATA_KEYS.intersection(metadata):
            raise InvalidHierarchy("Reserved catalog metadata", code="RESERVED_METADATA")
        identifier = create_id or str(uuid4())
        entry = CatalogEntry(
            id=identifier,
            tenant_id=tenant_id,
            kind=kind,
            name=name.strip(),
            parent_id=parent_id,
            workspace_id=identifier if kind == "workspace" else workspace_id,
            project_id=identifier if kind == "project" else (parent.project_id if parent else None),
            description=description,
            metadata_json=metadata or {},
            system_key=system_key,
            installation_run_id=installation_run_id,
            created_by=actor,
            updated_by=actor,
        )
        if source_write:
            entry.created_at = entry.updated_at = self.catalog_repository.source_write_timestamp()
        saved = await self.catalog_repository.save(entry)
        await self._audit(actor, tenant_id, "catalog.created", entry.id, {"kind": kind})
        return saved

    async def context(self, subject: str) -> dict:
        await self._refresh_managed_memberships(subject)
        return await self._context(subject)

    @primary_authority()
    async def _context(self, subject: str) -> dict:
        memberships = await self.memberships(subject)
        grant = await self.restriction.grant(subject) if self.restriction else None
        tenants, workspaces = [], []
        for tenant_id in sorted({member.tenant_id for member in memberships}):
            tenant = await self.tenant_repository.find_by_id(tenant_id)
            if tenant is None:
                continue
            grants = [member for member in memberships if member.tenant_id == tenant_id]
            tenants.append(
                {
                    "id": tenant.id,
                    "name": tenant.name,
                    "roles": sorted({member.role for member in grants}),
                    "permissions": sorted(self._resolved_permissions(memberships, tenant_id, grant=grant)),
                }
            )
            workspaces.extend(await self.list(subject, tenant_id, kind="workspace"))
        workspace_permissions = {
            entry.id: sorted(self._resolved_permissions(memberships, entry.tenant_id, entry.id, grant))
            for entry in workspaces
        }
        return {
            "subject": subject,
            "tenants": tenants,
            "memberships": memberships,
            "workspaces": workspaces,
            "workspace_permissions": workspace_permissions,
        }

    async def _audit(self, subject: str, tenant_id: str, action: str, resource_id: str, details=None) -> None:
        if self.audit_repository is None:
            raise RuntimeError("Catalog mutations require the native audit repository")
        await self.audit_repository.append(
            AuditEvent(
                id=str(uuid4()),
                tenant_id=tenant_id,
                subject=subject,
                action=action,
                resource_id=resource_id,
                details=details or {},
            )
        )

    @staticmethod
    def _check_expected_update(entry: CatalogEntry, expected_updated_at: datetime | None) -> None:
        if expected_updated_at is None:
            return
        if expected_updated_at.tzinfo is None or expected_updated_at.utcoffset() is None:
            raise InvalidRequestException(
                "The expected catalog timestamp requires a timezone", code="INVALID_CATALOG_PRECONDITION"
            )
        if entry.updated_at != expected_updated_at:
            raise ConflictException(
                "This catalog entry changed. Refresh it before continuing", code="CATALOG_CHANGED"
            )

    @source_mutation
    @transactional
    async def update(
        self,
        subject: str,
        tenant_id: str,
        entry_id: str,
        changes: dict,
        *,
        expected_updated_at: datetime | None = None,
        _source_expected_revision: int | None = None,
        _source_write=None,
    ) -> CatalogEntry:
        await self._lock_tenant(tenant_id)
        entry = await self._scoped_entry(tenant_id, entry_id, lock=True)
        await self.authorize(subject, tenant_id, "catalog:write", entry.workspace_id)
        if self.restriction:
            await self.restriction.resource(subject, entry, write=True)
        self.require_knowledge_review(entry.kind)
        self._check_expected_update(entry, expected_updated_at)
        if _source_expected_revision is not None and entry.mutation_revision != _source_expected_revision:
            raise ConflictException("Source publication target changed", code="SOURCE_PUBLICATION_DENIED")
        if set(changes) - {"name", "description", "status", "metadata"}:
            raise InvalidHierarchy("Resource scope and ancestry are immutable", code="IMMUTABLE_SCOPE")
        if "name" in changes:
            name = changes["name"].strip()
            if not name or len(name) > 255:
                raise InvalidHierarchy("Choose a name from 1 to 255 characters", code="INVALID_RESOURCE")
            entry.name = name
        for field in ("description", "status"):
            if field in changes:
                if field == "status" and entry.status == "archived":
                    entry.metadata_json = {
                        **entry.metadata_json,
                        "_koinon_lifecycle": {"previous_status": changes[field]},
                    }
                else:
                    setattr(entry, field, changes[field])
        if "metadata" in changes:
            if INTERNAL_METADATA_KEYS.intersection(changes["metadata"]):
                raise InvalidHierarchy("Reserved catalog metadata", code="RESERVED_METADATA")
            internal = {
                key: value for key, value in entry.metadata_json.items() if key in INTERNAL_METADATA_KEYS
            }
            entry.metadata_json = {**changes["metadata"], **internal}
        entry.updated_at = (
            self.catalog_repository.source_write_timestamp()
            if _source_write is not None
            else datetime.now(UTC)
        )
        entry.updated_by = subject
        saved = await self.catalog_repository.save(entry)
        await self._audit(subject, tenant_id, "catalog.updated", entry.id, {"fields": sorted(changes)})
        return saved

    @source_mutation
    @transactional
    async def _merge_latest(
        self,
        subject: str,
        tenant_id: str,
        entry_id: str,
        version_id: str,
        *,
        _source_expected_revision: int | None = None,
        _source_write=None,
    ):
        """Merge one admitted server pointer without loading retained metadata."""
        from sqlalchemy import cast, func, select, update
        from sqlalchemy.dialects.postgresql import JSONB

        from koinon.integrations.content_sources.source_publication import publication_target

        session = self.catalog_repository._require_session()
        admission, _ = publication_target(_source_write, session, entry_id)
        await self.authorize(subject, tenant_id, "catalog:write", admission.destination[0])
        target = (
            await session.execute(
                select(
                    CatalogEntry.id,
                    CatalogEntry.parent_id,
                    CatalogEntry.kind,
                    CatalogEntry.mutation_revision,
                    CatalogEntry.workspace_id,
                    CatalogEntry.project_id,
                ).where(CatalogEntry.id == entry_id, CatalogEntry.tenant_id == tenant_id)
            )
        ).one_or_none()
        version = (
            await session.execute(
                select(
                    CatalogEntry.parent_id,
                    CatalogEntry.kind,
                    CatalogEntry.workspace_id,
                    CatalogEntry.project_id,
                ).where(CatalogEntry.id == version_id, CatalogEntry.tenant_id == tenant_id)
            )
        ).one_or_none()
        if (
            target is None
            or version is None
            or target.mutation_revision != _source_expected_revision
            or target.kind not in {"source", "document", "dataset", "table"}
            or version.kind != "index_version"
            or version.parent_id != (target.parent_id if target.kind in {"document", "table"} else target.id)
            or (target.workspace_id, target.project_id) != admission.destination[:2]
            or (version.workspace_id, version.project_id) != admission.destination[:2]
        ):
            raise ConflictException("Source content version changed", code="SOURCE_PUBLICATION_DENIED")
        changed = await session.scalar(
            update(CatalogEntry)
            .where(
                CatalogEntry.id == entry_id,
                CatalogEntry.tenant_id == tenant_id,
                CatalogEntry.mutation_revision == _source_expected_revision,
            )
            .values(
                metadata_json=cast(CatalogEntry.metadata_json, JSONB).op("||")(
                    func.jsonb_build_object("latest_content_version_id", version_id)
                ),
                updated_at=self.catalog_repository.source_write_timestamp(),
                updated_by=subject,
            )
            .returning(CatalogEntry.id)
            .execution_options(synchronize_session=False)
        )
        if changed is None:
            raise ConflictException("Source publication target changed", code="SOURCE_PUBLICATION_DENIED")
        await self._audit(
            subject,
            tenant_id,
            "catalog.updated",
            entry_id,
            {
                "fields": ["latest_content_version_id"],
            },
        )
        return await self._publication_state(_source_write, entry_id)

    @source_mutation
    @transactional
    async def delete(self, subject: str, tenant_id: str, entry_id: str) -> None:
        await self._lock_tenant(tenant_id)
        entry = await self._scoped_entry(tenant_id, entry_id, lock=True)
        await self.authorize(subject, tenant_id, "catalog:write", entry.workspace_id)
        if self.restriction:
            await self.restriction.resource(subject, entry, write=True)
        self.require_knowledge_review(entry.kind)
        if entry.metadata_json.get("_koinon_intake") or entry.metadata_json.get("_koinon_external_review"):
            raise ConflictException(
                "Retained intake receipts cannot be deleted", code="INTAKE_RECEIPT_IMMUTABLE"
            )
        children = await self.catalog_repository.find_all(tenant_id=tenant_id, parent_id=entry_id)
        grants = await self.membership_repository.find_all(tenant_id=tenant_id, workspace_id=entry_id)
        if children or grants:
            raise ConflictException(
                "Remove dependent resources and memberships first", code="RESOURCE_NOT_EMPTY"
            )
        await self.catalog_repository.delete_by_id(entry.id)
        await self._audit(subject, tenant_id, "catalog.deleted", entry.id, {"kind": entry.kind})

    async def _validate_workspace(self, tenant_id: str, workspace_id: str | None) -> None:
        if workspace_id is not None:
            observed = snapshot_values(self, "workspace-kinds")
            key = (tenant_id, workspace_id)
            if observed is not None and key in observed:
                kind = observed[key]
            else:
                kind = await self.catalog_repository.scope_kind(tenant_id, workspace_id)
                if observed is not None:
                    observed[key] = kind
            self._require_workspace_kind(workspace_id, kind)

    @staticmethod
    def _require_workspace_kind(workspace_id, kind):
        if workspace_id is not None:
            if kind is None:
                raise AccessDenied("Resource is not accessible in the selected context", code="ACCESS_DENIED")
            if kind != "workspace":
                raise InvalidHierarchy("Select a workspace in this tenant", code="INVALID_WORKSPACE")

    async def list_members(
        self, subject: str, tenant_id: str, workspace_id: str | None = None
    ) -> list[Membership]:
        await self._validate_workspace(tenant_id, workspace_id)
        await self.authorize(subject, tenant_id, "members:write", workspace_id)
        filters = {"tenant_id": tenant_id, "active": True}
        if workspace_id is not None:
            filters["workspace_id"] = workspace_id
        return await self.membership_repository.find_all(**filters)

    @primary_authority()
    async def member_page(
        self,
        subject: str,
        tenant_id: str,
        *,
        q: str = "",
        role: str | None = None,
        workspace_id: str | None = None,
        scope: str = "all",
        page: int = 1,
        page_size: int = 25,
    ) -> dict:
        if (
            len(q) > 80
            or page < 1
            or page_size < 1
            or page_size > 100
            or scope not in {"all", "tenant", "workspace"}
            or (role is not None and role not in ROLE_PERMISSIONS)
            or (scope == "workspace" and not workspace_id)
            or (scope == "tenant" and workspace_id is not None)
        ):
            raise InvalidRequestException(
                "Choose supported membership filters", code="INVALID_MEMBERSHIP_FILTER"
            )
        await self.authorize(subject, tenant_id, "members:write", workspace_id)
        if self.managed_memberships is not None:
            return await self.managed_memberships.effective_membership_page(
                tenant_id,
                q=q,
                role=role,
                workspace_id=workspace_id,
                scope=scope,
                page=page,
                page_size=page_size,
            )
        return await self.membership_repository.find_page(
            tenant_id, q=q, role=role, workspace_id=workspace_id, scope=scope, page=page, page_size=page_size
        )

    async def _lock_tenant(self, tenant_id: str) -> None:
        tenant = await self.tenant_repository.find_by_id(tenant_id, lock=LockMode.PESSIMISTIC_WRITE)
        if tenant is None:
            raise AccessDenied("Resource is not accessible in the selected context", code="ACCESS_DENIED")

    @transactional
    async def create_member(
        self, actor: str, tenant_id: str, *, subject: str, role: str, workspace_id: str | None = None
    ) -> Membership:
        issuer, separator, principal = subject.partition("|")
        parsed = urlsplit(issuer)
        if (
            not separator
            or not principal
            or not parsed.hostname
            or parsed.scheme not in ("http", "https")
            or len(subject) > 512
            or role not in ROLE_PERMISSIONS
        ):
            raise InvalidHierarchy(
                "Use a canonical issuer|subject and a supported role", code="INVALID_MEMBERSHIP"
            )
        await self._lock_tenant(tenant_id)
        await self._validate_workspace(tenant_id, workspace_id)
        await self.authorize(actor, tenant_id, "members:write", workspace_id)
        existing = await self.membership_repository.find_all(
            subject=subject, tenant_id=tenant_id, workspace_id=workspace_id
        )
        if any(member.active for member in existing):
            raise ConflictException(
                "Identity already has a membership in this scope", code="MEMBERSHIP_EXISTS"
            )
        member = (
            existing[0]
            if existing
            else Membership(
                id=str(uuid4()), subject=subject, tenant_id=tenant_id, workspace_id=workspace_id, role=role
            )
        )
        before = (member.active, member.role) if existing else None
        member.active, member.role = True, role
        saved = await self.membership_repository.save(member)
        await self._audit(
            actor, tenant_id, "membership.created", member.id, {"subject": subject, "role": role}
        )
        if self.membership_events is not None:
            await self.membership_events.membership_changed(actor, saved, before)
        return saved

    @transactional
    async def update_member(
        self,
        actor: str,
        tenant_id: str,
        member_id: str,
        *,
        role: str | None = None,
        active: bool | None = None,
    ) -> Membership:
        await self._lock_tenant(tenant_id)
        rows = await self.membership_repository.find_all(id=member_id, tenant_id=tenant_id)
        if not rows:
            raise AccessDenied("Resource is not accessible in the selected context", code="ACCESS_DENIED")
        member = rows[0]
        await self.authorize(actor, tenant_id, "members:write", member.workspace_id)
        if role is not None and role not in ROLE_PERMISSIONS:
            raise InvalidHierarchy("Choose a supported role", code="INVALID_MEMBERSHIP")
        demoting = role not in (None, "admin") or active is False
        if member.active and member.role == "admin" and member.workspace_id is None and demoting:
            admins = await self.membership_repository.find_all(
                tenant_id=tenant_id, workspace_id=None, role="admin", active=True
            )
            if len(admins) <= 1:
                raise ConflictException("Tenant must retain an active administrator", code="LAST_ADMIN")
        before = (member.active, member.role)
        if role is not None:
            member.role = role
        if active is not None:
            member.active = active
        saved = await self.membership_repository.save(member)
        await self._audit(
            actor, tenant_id, "membership.updated", member.id, {"role": member.role, "active": member.active}
        )
        if self.membership_events is not None:
            await self.membership_events.membership_changed(actor, saved, before)
        return saved

    @primary_authority()
    async def audit(self, subject: str, tenant_id: str) -> list[AuditEvent]:
        await self.authorize(subject, tenant_id, "audit:read")
        if self.audit_repository is None:
            raise RuntimeError("Audit repository is unavailable")
        return await self.audit_repository.local_list(tenant_id)

    @primary_authority()
    async def audit_page(
        self,
        actor: str,
        tenant_id: str,
        *,
        q: str = "",
        action: str | None = None,
        subject: str | None = None,
        from_date: date | str | None = None,
        through_date: date | str | None = None,
        time_zone: str = "UTC",
        page: int = 1,
        page_size: int = 25,
        sort: str = "created_at",
        order: str = "desc",
        _identities_only: bool = False,
    ) -> dict:
        await self.authorize(actor, tenant_id, "audit:read")

        def calendar_day(value):
            if not isinstance(value, str):
                return value
            if len(value) != 10 or value[4] != "-" or value[7] != "-":
                raise ValueError("Use an ISO calendar date")
            return date.fromisoformat(value)

        try:
            from_date, through_date = calendar_day(from_date), calendar_day(through_date)
        except ValueError as exc:
            raise InvalidRequestException(
                "Choose valid audit calendar dates", code="INVALID_AUDIT_FILTER"
            ) from exc
        if (
            len(q) > 80
            or (action is not None and len(action) > 64)
            or (subject is not None and len(subject) > 512)
            or page < 1
            or not 1 <= page_size <= 100
            or sort not in {"created_at", "action"}
            or order not in {"asc", "desc"}
            or len(time_zone) > 64
            or (from_date is not None and not isinstance(from_date, date))
            or (through_date is not None and not isinstance(through_date, date))
            or (from_date and through_date and from_date > through_date)
        ):
            raise InvalidRequestException("Choose supported audit filters", code="INVALID_AUDIT_FILTER")
        try:
            zone = ZoneInfo(time_zone)
            start = datetime.combine(from_date, time.min, zone).astimezone(UTC) if from_date else None
            end = (
                datetime.combine(through_date + timedelta(days=1), time.min, zone).astimezone(UTC)
                if through_date
                else None
            )
        except (ValueError, ZoneInfoNotFoundError, OverflowError) as exc:
            raise InvalidRequestException(
                "Choose a valid audit date window and timezone", code="INVALID_AUDIT_FILTER"
            ) from exc
        if self.audit_repository is None:
            raise RuntimeError("Audit repository is unavailable")
        return await self.audit_repository.find_page(
            tenant_id,
            identities_only=_identities_only,
            q=q.strip(),
            action=action,
            subject=subject,
            start=start,
            end=end,
            page=page,
            page_size=page_size,
            sort=sort,
            order=order,
            members=self.effective_membership_rows(),
        )

    @source_mutation
    @transactional
    async def archive(
        self,
        subject: str,
        tenant_id: str,
        entry_id: str,
        *,
        expected_updated_at: datetime | None = None,
    ) -> CatalogEntry:
        await self._lock_tenant(tenant_id)
        entry = await self._scoped_entry(tenant_id, entry_id, lock=True)
        await self.authorize(subject, tenant_id, "catalog:write", entry.workspace_id)
        if self.restriction:
            await self.restriction.resource(subject, entry, write=True)
        self.require_knowledge_review(entry.kind)
        self._check_expected_update(entry, expected_updated_at)
        if entry.status != "archived":
            entry.metadata_json = {
                **entry.metadata_json,
                "_koinon_lifecycle": {"previous_status": entry.status},
            }
            entry.status, entry.updated_at, entry.updated_by = "archived", datetime.now(UTC), subject
            await self.catalog_repository.save(entry)
            await self._audit(subject, tenant_id, "catalog.archived", entry.id)
        return entry

    @source_mutation
    @transactional
    async def restore(
        self,
        subject: str,
        tenant_id: str,
        entry_id: str,
        *,
        expected_updated_at: datetime | None = None,
    ) -> CatalogEntry:
        await self._lock_tenant(tenant_id)
        entry = await self._scoped_entry(tenant_id, entry_id, lock=True)
        await self.authorize(subject, tenant_id, "catalog:write", entry.workspace_id)
        if self.restriction:
            await self.restriction.resource(subject, entry, write=True)
        self.require_knowledge_review(entry.kind)
        self._check_expected_update(entry, expected_updated_at)
        if entry.status != "archived":
            raise ConflictException("This knowledge is not archived", code="RESOURCE_NOT_ARCHIVED")
        metadata = dict(entry.metadata_json)
        previous = metadata.pop("_koinon_lifecycle", {}).get("previous_status", "draft")
        entry.status, entry.metadata_json, entry.updated_at, entry.updated_by = (
            previous,
            metadata,
            datetime.now(UTC),
            subject,
        )
        await self.catalog_repository.save(entry)
        await self._audit(subject, tenant_id, "catalog.restored", entry.id)
        return entry

    async def page(
        self,
        subject: str,
        tenant_id: str,
        *,
        parent_id=None,
        workspace_id=None,
        project_id=None,
        kind=None,
        include_archived=False,
        view="raw",
        q="",
        status=None,
        format=None,
        tag=None,
        page=1,
        page_size=100,
        sort="name",
        order="asc",
        _include_imported=False,
        _identities_only=False,
    ) -> dict:
        from koinon.catalog.summaries import FORMATS

        if (
            type(page) is not int
            or not 1 <= page <= 1000000
            or type(page_size) is not int
            or not 1 <= page_size <= 100
            or sort not in {"name", "kind", "created_at", "updated_at"}
            or order not in {"asc", "desc"}
            or view not in {"raw", "library"}
            or len(q) > 255
            or (kind is not None and kind not in PARENTS)
            or (
                status is not None
                and status not in {"ready", "draft", "pending", "disabled", "archived", "error"}
            )
            or (format is not None and format.strip().lower() not in FORMATS)
            or (tag is not None and not 1 <= len(tag.strip()) <= 64)
        ):
            raise InvalidHierarchy("Choose valid filters and a page size from 1 to 100", code="INVALID_PAGE")
        parent = await self.get_identity(subject, tenant_id, parent_id) if parent_id else None
        if parent:
            if workspace_id is not None and workspace_id != parent.workspace_id:
                raise InvalidHierarchy("Parent and selected workspace disagree", code="INVALID_WORKSPACE")
            workspace_id = parent.workspace_id
        if project_id:
            project = await self.get_identity(subject, tenant_id, project_id)
            if project.kind != "project":
                raise InvalidHierarchy("Choose a project in this organization", code="INVALID_PROJECT")
            if workspace_id is not None and project.workspace_id != workspace_id:
                raise InvalidHierarchy("Project and selected workspace disagree", code="INVALID_WORKSPACE")
            if parent is not None and parent.project_id != project.id:
                raise InvalidHierarchy("Parent and selected project disagree", code="INVALID_PROJECT")
            workspace_id = project.workspace_id
        grants = [
            member
            for member in await self.memberships(subject)
            if member.tenant_id == tenant_id and "catalog:read" in ROLE_PERMISSIONS.get(member.role, ())
        ]
        if not grants:
            raise AccessDenied("Resource is not accessible in the selected context", code="ACCESS_DENIED")
        if workspace_id:
            await self.authorize(subject, tenant_id, "catalog:read", workspace_id)
        allowed = (
            None
            if any(member.workspace_id is None for member in grants)
            else [member.workspace_id for member in grants]
        )
        grant = await self.restriction.grant(subject) if self.restriction else None
        if grant is not None and self.restriction is not None:
            if "catalog:read" not in grant.scopes:
                raise AccessDenied("API token lacks catalog access", code="TOKEN_SCOPE_DENIED")
            if grant.workspace_ids is not None:
                allowed = (
                    grant.workspace_ids
                    if allowed is None
                    else sorted({value for value in allowed if value is not None} & set(grant.workspace_ids))
                )
        return await self.catalog_repository.find_page(
            tenant_id,
            allowed_workspaces=allowed,
            parent=parent,
            allowed_resources=grant.resource_ids if grant else None,
            allowed_assets=grant.asset_ids if grant else None,
            kind=kind,
            workspace_id=workspace_id,
            project_id=project_id,
            include_archived=include_archived,
            view=view,
            q=q.strip(),
            status=status,
            format=format.strip().lower() if format else None,
            tag=tag.strip().lower() if tag else None,
            page=page,
            page_size=page_size,
            sort=sort,
            order=order,
            _include_imported=_include_imported,
            _identities_only=_identities_only,
        )

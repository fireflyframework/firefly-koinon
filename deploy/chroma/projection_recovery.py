# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Disable and reconcile a scoped Canon search projection after an independent restore."""

import argparse
import asyncio
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import psycopg
from flycanon.core.services.retrieval.chroma_store import JsonChromaVectorStore
from flycanon.core.services.sources.lineage.projection_journal import ProjectionTarget
from psycopg.types.json import Jsonb
from pyfly.agentic.vectorstores.scoped import scope_namespace


class RecoveryError(Exception):
    """A safe operator diagnostic."""


@dataclass(frozen=True)
class Epoch:
    revision: int
    incarnation: str
    collection_id: str
    profile_sha256: str
    dimension: int

    def __post_init__(self):
        if (
            type(self.revision) is not int
            or not 2 <= self.revision < 2**63
            or UUID(self.incarnation).version != 4
            or str(UUID(self.incarnation)) != self.incarnation
            or str(UUID(self.collection_id)) != self.collection_id
            or not re.fullmatch("[0-9a-f]{64}", self.profile_sha256)
            or type(self.dimension) is not int
            or self.dimension <= 0
        ):
            raise RecoveryError("Invalid deployment epoch")


def new_epoch(config, revision):
    return Epoch(
        revision,
        str(uuid4()),
        config["collection_id"],
        config["profile_sha256"],
        config["dimension"],
    )


def scoped(conn, scope):
    conn.execute(
        "SELECT set_config('app.tenant_id',%s,true), set_config('app.workspace_id',%s,true)",
        scope,
    )
    conn.execute("SET LOCAL lock_timeout = '5s'")


def disable(conn, scope, epoch):
    """Reserve a disabled revision. A higher revision supersedes an interrupted recovery."""
    scope_namespace(*scope)
    with conn.transaction():
        scoped(conn, scope)
        if not conn.execute(
            "SELECT 1 FROM public.canon_workspaces WHERE tenant_id=%s AND id=%s FOR SHARE",
            scope,
        ).fetchone():
            raise RecoveryError("Unknown workspace")
        reserved = epoch.revision - 1
        row = conn.execute(
            """INSERT INTO canon_revision.projection_routes AS r
                      (tenant_id,workspace_id,route_revision,collection_incarnation,enabled)
               VALUES (%s,%s,%s,%s,false)
               ON CONFLICT (tenant_id,workspace_id) DO UPDATE
               SET route_revision=excluded.route_revision,collection_incarnation=excluded.collection_incarnation,
                   enabled=false
               WHERE (r.route_revision < excluded.route_revision
                      AND r.collection_incarnation <> excluded.collection_incarnation)
                  OR (r.route_revision=excluded.route_revision AND NOT r.enabled
                      AND r.collection_incarnation=excluded.collection_incarnation)
               RETURNING route_revision""",
            (*scope, reserved, epoch.incarnation),
        ).fetchone()
        if row is None:
            raise RecoveryError(
                "The deployment epoch must be fresh and exceed the current revision by two"
            )
        # Invalidate complete multi-source leases, including those pinned to a now-deleted source.
        conn.execute(
            "DELETE FROM canon_revision.projection_readers WHERE tenant_id=%s AND workspace_id=%s",
            scope,
        )


def require_disabled(conn, scope, epoch):
    row = conn.execute(
        """SELECT route_revision,collection_incarnation,enabled FROM canon_revision.projection_routes
           WHERE tenant_id=%s AND workspace_id=%s FOR UPDATE""",
        scope,
    ).fetchone()
    if row != (epoch.revision - 1, epoch.incarnation, False):
        raise RecoveryError("Recovery requires this epoch's disabled route")


def inventory(conn, scope):
    # Match the application reader, including pre-lineage sources with existing chunks.
    rows = conn.execute(
        """SELECT s.id, p.target FROM public.canon_sources s
           LEFT JOIN public.canon_source_heads h ON (h.tenant_id,h.workspace_id,h.source_id)=
               (s.tenant_id,s.workspace_id,s.id)
           LEFT JOIN canon_revision.projection_targets p ON
               (p.tenant_id,p.workspace_id,p.source_id)=(s.tenant_id,s.workspace_id,s.id)
               AND (p.state='ready' OR (p.state='failed' AND p.invalidated_at IS NOT NULL))
               AND (p.target->>'version_id',p.target->>'extraction_id')=
                   (h.version_id,h.extraction_id)
           WHERE s.tenant_id=%s AND s.workspace_id=%s AND (h.extraction_id IS NOT NULL OR s.n_chunks>0)
           ORDER BY s.id""",
        scope,
    )
    result = []
    for source, row in rows:
        if row is None:
            raise RecoveryError(
                "A published source lacks its exact retained projection"
            )
        target = ProjectionTarget(**row)
        if (target.tenant_id, target.workspace_id, target.source_id) != (
            *scope,
            source,
        ):
            raise RecoveryError("Retained projection scope mismatch")
        result.append(target)
    return result


def replacement(target, epoch):
    # Retrying the same disabled epoch must address exactly the same remote rows.
    return replace(
        target,
        generation_id=str(uuid5(UUID(epoch.incarnation), target.generation_id)),
        route_revision=epoch.revision,
        collection_incarnation=epoch.incarnation,
    )


def rebind(conn, old, new, state):
    saved = conn.execute(
        """INSERT INTO canon_revision.projection_recovery_history (generation_id,previous,payload)
           SELECT generation_id,to_jsonb(p)-'payload',payload FROM canon_revision.projection_targets p
           WHERE generation_id=%s AND target=%s
             AND (state=%s OR (%s='ready' AND state='failed' AND invalidated_at IS NOT NULL))
           RETURNING generation_id""",
        (old.generation_id, Jsonb(asdict(old)), state, state),
    ).fetchone()
    if not saved:
        raise RecoveryError("The projection changed during recovery")
    conn.execute(
        """UPDATE canon_revision.projection_targets
           SET generation_id=%s,target=%s,fence=fence+1,lease_until=NULL,retry_after=NULL,promotion_tx=NULL,
               state=CASE WHEN %s='prepared' AND attempts>=12 THEN 'failed' ELSE %s END,
               invalidated_at=NULL,verified_at=CASE WHEN %s='ready' THEN clock_timestamp() ELSE NULL END
           WHERE generation_id=%s""",
        (new.generation_id, Jsonb(asdict(new)), state, state, state, old.generation_id),
    )


def enable_verified(conn, scope, epoch, verified):
    with conn.transaction():
        scoped(conn, scope)
        # Protect against newly inserted sources/heads as well as changes to existing heads.
        # Only this short cutover transaction blocks other workspaces' source writers.
        conn.execute(
            "LOCK TABLE public.canon_sources,public.canon_source_heads IN SHARE MODE"
        )
        require_disabled(conn, scope, epoch)
        if inventory(conn, scope) != verified:
            raise RecoveryError("Published sources changed during verification")
        for target in verified:
            held = conn.execute(
                """SELECT canon_revision.hold_promotion(%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    *scope,
                    target.source_id,
                    target.operation_id,
                    target.attempt_id,
                    target.descriptor_sha256,
                    target.version_id,
                    target.extraction_id,
                ),
            ).fetchone()[0]
            if not held:
                raise RecoveryError(
                    "A retained projection lacks a current native promotion"
                )
            rebind(conn, target, replacement(target, epoch), "ready")
        # Prepared payloads keep their admission and retry budget. Only a fresh worker may stage and promote.
        pending = conn.execute(
            """SELECT target FROM canon_revision.projection_targets WHERE tenant_id=%s AND workspace_id=%s
               AND state='prepared' ORDER BY generation_id FOR UPDATE""",
            scope,
        ).fetchall()
        for (row,) in pending:
            old = ProjectionTarget(**row)
            rebind(conn, old, replacement(old, epoch), "prepared")
        conn.execute(
            """UPDATE canon_revision.projection_routes SET route_revision=%s,enabled=true
               WHERE tenant_id=%s AND workspace_id=%s""",
            (epoch.revision, *scope),
        )
    return {
        "published_sources": len(verified),
        "prepared_operations": len(pending),
        "enabled": True,
    }


async def reconcile(conn, scope, epoch, config):
    """Stage retained generations without holding SQL locks across remote I/O."""
    if (config["collection_id"], config["profile_sha256"], config["dimension"]) != (
        epoch.collection_id,
        epoch.profile_sha256,
        epoch.dimension,
    ):
        raise RecoveryError("Deployment epoch and Chroma descriptor differ")
    namespace = scope_namespace(*scope)
    with conn.transaction():
        scoped(conn, scope)
        require_disabled(conn, scope, epoch)
        targets = inventory(conn, scope)
    async with JsonChromaVectorStore(**config) as store:
        for old in targets:
            target = replacement(old, epoch)
            with conn.transaction():
                scoped(conn, scope)
                row = conn.execute(
                    """SELECT payload FROM canon_revision.projection_targets WHERE generation_id=%s
                       AND target=%s AND (state='ready' OR (state='failed' AND invalidated_at IS NOT NULL))""",
                    (old.generation_id, Jsonb(asdict(old))),
                ).fetchone()
            if row is None or old.dimensions != epoch.dimension:
                raise RecoveryError(
                    "Retained projection or embedding dimensions changed"
                )
            receipt = await store.publish_generation(
                json.loads(row[0])["records"],
                namespace=namespace,
                generation_id=target.generation_id,
                manifest_sha256=target.manifest_digest,
                incarnation=epoch.incarnation,
            )
            if (
                receipt.namespace,
                receipt.generation_id,
                receipt.incarnation,
                receipt.collection_id,
                receipt.record_count,
                receipt.manifest_sha256,
            ) != (
                namespace,
                target.generation_id,
                epoch.incarnation,
                epoch.collection_id,
                target.record_count,
                target.manifest_digest,
            ):
                raise RecoveryError(
                    "External verification did not match the retained target"
                )
    return enable_verified(conn, scope, epoch, targets)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    create = commands.add_parser("new-epoch")
    create.add_argument("--revision", required=True, type=int)
    reserve = commands.add_parser("disable")
    recover = commands.add_parser("reconcile")
    for cmd in (create, reserve, recover):
        cmd.add_argument("--epoch", required=True, type=Path)
    for cmd in (create, recover):
        cmd.add_argument("--config", required=True, type=Path)
    for cmd in (reserve, recover):
        cmd.add_argument("--tenant", required=True)
        cmd.add_argument("--workspace", required=True)
    args = parser.parse_args()
    if args.operation != "disable":
        config = json.loads(args.config.read_text())
    if args.operation == "new-epoch":
        epoch = new_epoch(config, args.revision)
        with args.epoch.open("x") as file:
            json.dump(asdict(epoch), file)
            file.flush()
            os.fsync(file.fileno())
        directory = os.open(args.epoch.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return asdict(epoch)
    epoch = Epoch(**json.loads(args.epoch.read_text()))
    scope = (args.tenant, args.workspace)
    with psycopg.connect(
        os.environ["KOINON_PROJECTION_OPERATOR_DSN"], autocommit=True
    ) as conn:
        if args.operation == "disable":
            disable(conn, scope, epoch)
            return {"enabled": False, "reserved_revision": epoch.revision - 1}
        config.pop("fixture", None)
        config["api_key"] = Path(config.pop("token_file")).read_text().strip()
        return asyncio.run(reconcile(conn, scope, epoch, config))


def report_failure(kind, exc, traceback):
    # Driver exceptions and tracebacks can contain DSNs, parameters or customer documents.
    detail = str(exc) if isinstance(exc, RecoveryError) else kind.__name__
    print(json.dumps({"error": detail}), file=sys.stderr)


if __name__ == "__main__":
    sys.excepthook = report_failure
    print(json.dumps(main()))

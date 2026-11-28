# Copyright 2024-2026 Firefly Software Foundation
# Modifications Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Async repository for :class:`KnowledgeChunkRow`."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import asynccontextmanager

from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.transaction import infrastructure_unit
from sqlalchemy import and_, column, delete, func, or_, select, table, text
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from flycanon.core.services.query import provenance
from flycanon.models.entities.knowledge_chunk import KnowledgeChunkRow
from flycanon.models.entities.source import SourceRow
from flycanon.models.repositories._engine import build_session_factory
from flycanon.models.repositories.native_writers import claim_source_writes, source_writers_enforced


class ChunkRepository:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        engine: AsyncEngine | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._engine = engine

    @property
    def engine(self) -> AsyncEngine | None:
        return self._engine

    @classmethod
    def from_url(
        cls,
        database_url: str,
        *,
        echo: bool = False,
        registry: DataSourceRegistry | None = None,
        datasource_name: str = "canon",
    ) -> ChunkRepository:
        factory, engine = build_session_factory(
            database_url, echo=echo, registry=registry, datasource_name=datasource_name
        )
        return cls(factory, engine=engine)

    @asynccontextmanager
    async def session(self):
        async with infrastructure_unit(self._session_factory) as session:
            yield session

    async def list_for_source(self, source_id: str) -> list[KnowledgeChunkRow]:
        async with infrastructure_unit(self._session_factory) as session:
            result = await session.execute(
                select(KnowledgeChunkRow)
                .where(KnowledgeChunkRow.source_id == source_id)
                .order_by(KnowledgeChunkRow.index_in_source.asc())
            )
            return list(result.scalars().all())

    async def get_many(self, chunk_ids: Sequence[str]) -> list[KnowledgeChunkRow]:
        if not chunk_ids:
            return []
        async with infrastructure_unit(self._session_factory) as session:
            result = await session.execute(
                select(KnowledgeChunkRow).where(KnowledgeChunkRow.id.in_(list(chunk_ids)))
            )
            rows = list(result.scalars().all())
            await provenance.database(session, rows)
            return rows

    @staticmethod
    def _candidate_join():
        from flycanon.models.entities.source_lineage import source_heads, source_parts

        chunk = KnowledgeChunkRow
        head_match = and_(
            source_heads.c.tenant_id == chunk.tenant_id,
            source_heads.c.workspace_id == chunk.workspace_id,
            source_heads.c.source_id == chunk.source_id,
        )
        part_match = and_(
            source_parts.c.tenant_id == chunk.tenant_id,
            source_parts.c.workspace_id == chunk.workspace_id,
            source_parts.c.source_id == chunk.source_id,
            source_parts.c.projection_chunk_id == chunk.id,
            source_parts.c.extraction_id == source_heads.c.extraction_id,
            source_parts.c.kind == "chunk",
        )
        return source_heads, source_parts, head_match, part_match

    async def candidate_pins(self, chunk_ids, *, tenant_id, workspace_id):
        """Read only identities before the caller performs remote authorization."""
        if not chunk_ids:
            return ()
        head, part, head_match, part_match = self._candidate_join()
        statement = (
            select(
                KnowledgeChunkRow.id,
                KnowledgeChunkRow.source_id,
                head.c.version_id,
                head.c.extraction_id,
                part.c.id.label("part_id"),
            )
            .outerjoin(head, head_match)
            .outerjoin(part, part_match)
            .where(
                KnowledgeChunkRow.tenant_id == tenant_id,
                KnowledgeChunkRow.workspace_id == workspace_id,
                KnowledgeChunkRow.id.in_(chunk_ids),
            )
        )
        async with infrastructure_unit(self._session_factory) as session:
            rows = (await session.execute(statement)).all()
        pins = tuple(
            provenance.DocumentCandidatePin(
                row.id, row.source_id, row.version_id, row.extraction_id, row.part_id
            )
            for row in rows
        )
        if len({pin.chunk_id for pin in pins}) != len(pins) or any(
            (pin.source_version_id is not None or pin.extraction_id is not None) and not pin.source_part_id
            for pin in pins
        ):
            from pyfly.kernel import ServiceUnavailableException

            raise ServiceUnavailableException(
                "Exact document candidates are unavailable", code="EVIDENCE_UNAVAILABLE"
            )
        by_id = {pin.chunk_id: pin for pin in pins}
        return tuple(by_id[identifier] for identifier in chunk_ids if identifier in by_id)

    async def get_pinned_chunks(self, pins, *, tenant_id, workspace_id):
        """Hydrate exactly the admitted extraction; a changed projection never substitutes."""
        if not pins:
            return []
        from pyfly.kernel import ServiceUnavailableException

        head, part, head_match, part_match = self._candidate_join()
        predicates = [
            and_(
                KnowledgeChunkRow.id == pin.chunk_id,
                KnowledgeChunkRow.source_id == pin.source_id,
                head.c.version_id == pin.source_version_id,
                head.c.extraction_id == pin.extraction_id,
                part.c.id == pin.source_part_id,
                *([KnowledgeChunkRow.content == part.c.text] if pin.source_part_id else []),
            )
            for pin in pins
        ]
        statement = (
            select(KnowledgeChunkRow)
            .outerjoin(head, head_match)
            .outerjoin(part, part_match)
            .where(
                KnowledgeChunkRow.tenant_id == tenant_id,
                KnowledgeChunkRow.workspace_id == workspace_id,
                or_(*predicates),
            )
        )
        async with infrastructure_unit(self._session_factory) as session:
            rows = list((await session.scalars(statement)).all())
            if len(rows) != len(pins) or {row.id for row in rows} != {pin.chunk_id for pin in pins}:
                raise ServiceUnavailableException(
                    "The admitted document extraction changed", code="EVIDENCE_UNAVAILABLE"
                )
            await provenance.database(session, rows)
        return rows

    async def reindex_sources(self, batch, *, tenant_id: str, workspace_id: str, lock: bool = False):
        statement = (
            select(
                SourceRow.id,
                SourceRow.content_sha256,
                SourceRow.status,
                SourceRow.updated_at,
                SourceRow.metadata_json,
                SourceRow.object_store_key,
            )
            .where(
                SourceRow.tenant_id == tenant_id,
                SourceRow.workspace_id == workspace_id,
                SourceRow.id.in_({chunk.source_id for chunk in batch}),
            )
            .order_by(SourceRow.id)
        )
        if lock:
            statement = statement.with_for_update(read=True)
        async with infrastructure_unit(self._session_factory) as session:
            return [tuple(row) for row in (await session.execute(statement)).all()]

    async def matches_reindex_batch(
        self, batch: Sequence[KnowledgeChunkRow], *, tenant_id: str, workspace_id: str
    ) -> bool:
        """Lock and compare the exact text and citation positions before publishing vectors."""
        fields = (
            "id",
            "source_id",
            "content",
            "index_in_source",
            "total_chunks",
            "char_start",
            "char_end",
            "page",
            "section_path",
            "metadata_json",
        )
        expected = {row.id: tuple(getattr(row, key) for key in fields) for row in batch}
        async with infrastructure_unit(self._session_factory) as session:
            rows = await session.scalars(
                select(KnowledgeChunkRow)
                .where(
                    KnowledgeChunkRow.tenant_id == tenant_id,
                    KnowledgeChunkRow.workspace_id == workspace_id,
                    KnowledgeChunkRow.id.in_(expected),
                )
                .order_by(KnowledgeChunkRow.id)
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
            current = {row.id: tuple(getattr(row, key) for key in fields) for row in rows}
            return expected == current

    # ------------------------------------------------------------------
    # The reindex reads -- keyset-paged over a whole workspace
    # ------------------------------------------------------------------

    async def list_for_workspace(
        self,
        *,
        tenant_id: str,
        workspace_id: str,
        after_id: str | None = None,
        limit: int = 256,
    ) -> list[KnowledgeChunkRow]:
        """One batch of a workspace's chunks, ordered by id, after ``after_id``.

        Keyset pagination rather than OFFSET: a re-embed of a large workspace
        walks the whole table and an OFFSET scan would re-read everything it
        has already passed on every batch. The id order is arbitrary but
        stable, which is all a resume cursor needs.
        """
        async with infrastructure_unit(self._session_factory) as session:
            statement = (
                select(KnowledgeChunkRow)
                .where(
                    KnowledgeChunkRow.tenant_id == tenant_id,
                    KnowledgeChunkRow.workspace_id == workspace_id,
                )
                .order_by(KnowledgeChunkRow.id.asc())
                .limit(limit)
            )
            if after_id is not None:
                statement = statement.where(KnowledgeChunkRow.id > after_id)
            result = await session.execute(statement)
            return list(result.scalars().all())

    async def list_missing_for_set(
        self, *, tenant_id: str, workspace_id: str, set_id: str, limit: int = 32
    ) -> list[KnowledgeChunkRow]:
        """Current chunks without an equal-content vector in the target set."""
        from pyfly.agentic.vectorstores.scoped import scope_namespace

        namespace = scope_namespace(tenant_id, workspace_id)
        vectors = table(
            "canon_chunk_vectors", column("id"), column("set_id"), column("namespace"), column("text")
        )
        async with infrastructure_unit(self._session_factory) as session:
            if session.get_bind().dialect.name != "postgresql":
                raise ValueError("Versioned vector coverage requires the native PostgreSQL source")
            await session.execute(
                text("SELECT set_config('app.scope_namespace', :namespace, true)"), {"namespace": namespace}
            )
            statement = (
                select(KnowledgeChunkRow)
                .outerjoin(
                    vectors,
                    and_(
                        vectors.c.id == KnowledgeChunkRow.id,
                        vectors.c.set_id == set_id,
                        vectors.c.namespace == namespace,
                        vectors.c.text == KnowledgeChunkRow.content,
                    ),
                )
                .where(
                    KnowledgeChunkRow.tenant_id == tenant_id,
                    KnowledgeChunkRow.workspace_id == workspace_id,
                    vectors.c.id.is_(None),
                )
                .order_by(KnowledgeChunkRow.id)
                .limit(limit)
            )
            return list((await session.scalars(statement)).all())

    async def coverage_counts(self, *, tenant_id: str, workspace_id: str, set_id: str) -> dict[str, int]:
        from pyfly.agentic.vectorstores.scoped import scope_namespace

        namespace = scope_namespace(tenant_id, workspace_id)
        async with infrastructure_unit(self._session_factory) as session:
            await session.execute(
                text("SELECT set_config('app.scope_namespace', :namespace, true)"), {"namespace": namespace}
            )
            row = (
                (
                    await session.execute(
                        text("""
                SELECT count(*) AS chunk_count,count(v.id) AS vector_count
                FROM canon_chunks c LEFT JOIN canon_chunk_vectors v
                  ON v.id=c.id AND v.set_id=:set_id AND v.namespace=:namespace AND v.text=c.content
                WHERE c.tenant_id=:tenant AND c.workspace_id=:workspace
            """),
                        {
                            "tenant": tenant_id,
                            "workspace": workspace_id,
                            "set_id": set_id,
                            "namespace": namespace,
                        },
                    )
                )
                .mappings()
                .one()
            )
            return dict(row)

    async def count_for_workspace(self, *, tenant_id: str, workspace_id: str) -> int:
        async with infrastructure_unit(self._session_factory) as session:
            result = await session.execute(
                select(func.count())
                .select_from(KnowledgeChunkRow)
                .where(
                    KnowledgeChunkRow.tenant_id == tenant_id,
                    KnowledgeChunkRow.workspace_id == workspace_id,
                )
            )
            return int(result.scalar_one() or 0)

    async def input_chars_for_workspace(
        self, *, tenant_id: str, workspace_id: str, max_input_chars: int
    ) -> int:
        """Total characters the embedder would actually see for this workspace.

        ``LEAST(length(content), max_input_chars)`` because
        :attr:`EmbeddingService._MAX_INPUT_CHARS` truncates every input before
        it is sent -- an estimate that ignores the truncation overstates the
        bill, sometimes by a lot on a corpus with a few very long chunks.
        """
        async with infrastructure_unit(self._session_factory) as session:
            # Postgres spells the two-argument minimum LEAST (``min`` there is
            # the aggregate); SQLite spells it ``min``. The unit tests run on
            # SQLite and the reindex runs on Postgres, so both are wired.
            scalar_min = func.least if session.get_bind().dialect.name == "postgresql" else func.min
            capped = scalar_min(func.length(KnowledgeChunkRow.content), max_input_chars)
            result = await session.execute(
                select(func.coalesce(func.sum(capped), 0)).where(
                    KnowledgeChunkRow.tenant_id == tenant_id,
                    KnowledgeChunkRow.workspace_id == workspace_id,
                )
            )
            return int(result.scalar_one() or 0)

    async def scopes_with_chunks(self, *, tenant_id: str | None = None) -> list[tuple[str, str]]:
        """Every ``(tenant_id, workspace_id)`` that holds chunks.

        A cross-workspace read: under a NOBYPASSRLS role the policy collapses
        it to the scope in the GUCs, which is why ``flycanon reindex`` runs it
        on the admin engine and says so when that engine is the request one.
        """
        async with infrastructure_unit(self._session_factory) as session:
            statement = select(KnowledgeChunkRow.tenant_id, KnowledgeChunkRow.workspace_id).distinct()
            if tenant_id is not None:
                statement = statement.where(KnowledgeChunkRow.tenant_id == tenant_id)
            result = await session.execute(statement.order_by(KnowledgeChunkRow.tenant_id))
            return [(str(t), str(w)) for t, w in result.all()]

    async def stamp_embedding_model(self, *, chunk_ids: Sequence[str], embedding_model: str) -> int:
        """Record which embedder produced the vectors for ``chunk_ids``.

        Written in the same unit of work as the vectors themselves, because a
        resume cursor that disagrees with the rows it is pointing at is worse
        than no cursor.
        """
        if not chunk_ids:
            return 0
        async with infrastructure_unit(self._session_factory) as session:
            if await source_writers_enforced(session):
                existing = (
                    await session.execute(
                        select(
                            KnowledgeChunkRow.tenant_id,
                            KnowledgeChunkRow.workspace_id,
                            KnowledgeChunkRow.source_id,
                        )
                        .where(KnowledgeChunkRow.id.in_(chunk_ids))
                        .distinct()
                    )
                ).all()
                if not existing:
                    return len(chunk_ids)
                groups: dict[tuple[str, str], list[str]] = {}
                for tenant, workspace, source_id in existing:
                    groups.setdefault((tenant, workspace), []).append(source_id)
                for (tenant, workspace), roots in sorted(groups.items()):
                    await claim_source_writes(session, tenant, workspace, roots)
            await session.execute(
                sa_update(KnowledgeChunkRow)
                .where(KnowledgeChunkRow.id.in_(list(chunk_ids)))
                .values(embedding_model=embedding_model)
            )
            return len(list(chunk_ids))

    async def replace_for_source(
        self,
        source_id: str,
        rows: Iterable[KnowledgeChunkRow],
    ) -> int:
        """Replace every chunk for ``source_id`` with ``rows`` atomically.

        The unit-of-work: delete every existing chunk for the source,
        then bulk-insert the new set. Returns the number of inserted
        rows.
        """
        prepared = list(rows)
        async with infrastructure_unit(self._session_factory) as session:
            if await source_writers_enforced(session):
                if prepared:
                    scope = (prepared[0].tenant_id, prepared[0].workspace_id)
                else:
                    scope = (
                        await session.execute(
                            select(KnowledgeChunkRow.tenant_id, KnowledgeChunkRow.workspace_id)
                            .where(KnowledgeChunkRow.source_id == source_id)
                            .limit(1)
                        )
                    ).one_or_none()
                    if scope is None:
                        return 0
                await claim_source_writes(session, scope[0], scope[1], [source_id])
            await session.execute(delete(KnowledgeChunkRow).where(KnowledgeChunkRow.source_id == source_id))
            if prepared:
                session.add_all(prepared)
                await session.flush()
            return len(prepared)

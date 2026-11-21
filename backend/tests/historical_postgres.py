# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Provision a private database at a real application migration revision for integration tests."""

import os
from contextlib import ExitStack, contextmanager
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from tests.integrations.content_sources.test_source_migration_postgres import (
    process_role_urls,
    upgrade_sources,
)


@contextmanager
def historical_control_database(prefix, revision):
    uri = os.getenv("KOINON_CONTENT_SOURCES_TEST_PG_URL")
    if not uri:
        pytest.skip("Requires an explicitly owned local PostgreSQL test service")
    base = make_url(uri)
    if base.host != "127.0.0.1" or base.port in (None, 18783) or base.database != "postgres" or base.query:
        pytest.fail("Expected a dedicated loopback test server and its postgres maintenance database")

    suffix = uuid4().hex
    database = prefix + suffix
    with psycopg.connect(uri, autocommit=True) as admin, ExitStack() as cleanup:
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(database))
        )
        cleanup.callback(
            admin.execute, sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database))
        )
        owner = base.set(database=database)
        engine = create_engine(owner.set(drivername="postgresql+psycopg"))
        cleanup.callback(engine.dispose)
        upgrade_sources(engine, revision)
        yield engine


@contextmanager
def deployed_test_roles(engine, directory):
    maintenance = engine.url.set(drivername="postgresql")
    with (
        pytest.MonkeyPatch.context() as environment,
        process_role_urls(maintenance, directory, environment) as urls,
    ):
        yield urls


def seed_conversation(connection):
    connection.execute("""INSERT INTO koinon_providers
        (id,tenant_id,name,kind,base_url,model_ids,enabled,validated_revision,checks,revision,
         created_at,updated_at)
        VALUES('provider','retained','Local','openai','https://model.invalid','[]',true,1,'[]',1,
               now(),now())""")
    connection.execute("""INSERT INTO koinon_agents
        (id,tenant_id,provider_id,name,description,model_id,tools,scope,instructions,enabled,
         revision,created_at,updated_at)
        VALUES('agent','retained','provider','Assistant','','model','[]','{}','',true,1,now(),now())""")
    connection.execute("""INSERT INTO koinon_chat_threads
        (id,tenant_id,subject,title,scope,created_at,updated_at)
        VALUES('thread','retained','issuer|reader','Retained conversation','{}',now(),now())""")
    connection.execute("""INSERT INTO koinon_chat_messages
        (id,thread_id,role,text,status,presentation,citations,artifacts,created_at)
        VALUES('question','thread','user','Question','completed','{}','[]','[]',now()),
              ('answer','thread','assistant','','pending','{}','[]','[]',now())""")

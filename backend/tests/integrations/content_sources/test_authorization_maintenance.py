# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Consent cleanup is composed independently of provider and synchronization services."""

import base64

import pytest
from pyfly.context import ApplicationContext
from pyfly.core import Config

from koinon.integrations.content_sources.configuration import register_source_accounts
from koinon.integrations.content_sources.credentials import SourceCredentialVault


@pytest.mark.parametrize("enabled,synchronization", [(False, False), (True, False), (True, True)])
def test_worker_accounts_compose_cleanup_independently_of_synchronization(enabled, synchronization):
    values = {
        "koinon": {
            "process": {"role": "worker"},
            "content_sources": {
                "enabled": enabled,
                "synchronization_enabled": synchronization,
                "master_key": base64.b64encode(bytes(range(32))).decode(),
            },
        }
    }
    context = ApplicationContext(Config(values))
    register_source_accounts(context, values, controllers=False)
    cleanup = context.get_bean_by_name("content_sources.authorization_maintenance")
    assert cleanup.settings.authorization_cleanup_batch_size == 100
    assert cleanup.settings.authorization_cleanup_interval_seconds == 30
    assert context.container.contains_type(SourceCredentialVault) is enabled


@pytest.mark.parametrize(
    "name,value",
    [
        ("authorization_cleanup_batch_size", 0),
        ("authorization_cleanup_batch_size", 1001),
        ("authorization_cleanup_batch_size", True),
        ("authorization_cleanup_interval_seconds", 4),
        ("authorization_cleanup_interval_seconds", 301),
        ("authorization_cleanup_interval_seconds", 5.5),
    ],
)
def test_invalid_cleanup_budget_is_rejected_even_without_synchronization(name, value):
    values = {"koinon": {"process": {"role": "worker"}, "content_sources": {name: value}}}
    context = ApplicationContext(Config(values))
    with pytest.raises(ValueError, match="authorization cleanup"):
        register_source_accounts(context, values, controllers=False)


def test_cleanup_interval_is_owned_by_each_application_context():
    from datetime import timedelta

    from pyfly.scheduling import TaskScheduler

    cleanups = []
    for seconds in (5, 300):
        values = {
            "koinon": {
                "process": {"role": "worker"},
                "content_sources": {
                    "authorization_cleanup_interval_seconds": seconds,
                },
            }
        }
        context = ApplicationContext(Config(values))
        register_source_accounts(context, values, controllers=False)
        cleanups.append(context.get_bean_by_name("content_sources.authorization_maintenance"))
    assert TaskScheduler().discover(cleanups) == 2
    assert [cleanup.tick.__pyfly_scheduled_fixed_delay__ for cleanup in cleanups] == [
        timedelta(seconds=5),
        timedelta(seconds=300),
    ]

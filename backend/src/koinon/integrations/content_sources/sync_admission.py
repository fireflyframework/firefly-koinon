# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Validate the complete source admission before dispatch or publication."""

from pyfly.kernel import ConflictException

from koinon.integrations.content_sources.dtos import MAX_CHILDREN_PER_PAGE
from koinon.knowledge.bulk.ports import SourceIntakeAdmission, SourceIntakeItem


def _denied():
    return ConflictException("The source intake authority changed", code="SOURCE_PUBLICATION_DENIED")


def retained_admission(value: object) -> SourceIntakeAdmission:
    try:
        if not isinstance(value, dict):
            raise ValueError
        data = dict(value)
        data["items"] = tuple(SourceIntakeItem(**item) for item in data["items"])
        data["destination"] = tuple(data["destination"])
        admission = SourceIntakeAdmission(**data)
        if (
            not 1 <= len(admission.items) <= 100
            or len(admission.destination) != 3
            or len({item.object_id for item in admission.items}) != len(admission.items)
            or any(
                type(number) is not int or not 1 <= number <= 2147483647
                for number in (
                    admission.mapping_revision,
                    admission.connection_revision,
                    *(item.generation for item in admission.items),
                    *(item.page_sequence for item in admission.items),
                )
            )
            or any(
                not isinstance(identifier, str) or not identifier or len(identifier) > 2048
                for identifier in (
                    admission.tenant_id,
                    admission.owner,
                    admission.mapping_id,
                    admission.run_id,
                    *admission.destination,
                    *(part for item in admission.items for part in (item.object_id, item.remote_version)),
                    *(part for item in admission.items for part in (item.observation_id, item.work_id)),
                )
            )
            or any(
                type(item.item_sequence) is not int or not 0 <= item.item_sequence < MAX_CHILDREN_PER_PAGE
                for item in admission.items
            )
            or any(
                len(item.event_sha256) != 64 or any(c not in "0123456789abcdef" for c in item.event_sha256)
                for item in admission.items
            )
        ):
            raise ValueError
        return admission
    except (TypeError, KeyError, ValueError):
        raise _denied() from None

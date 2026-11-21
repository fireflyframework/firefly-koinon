# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bind the transaction owner to one publication writer and native resource."""

from contextlib import AbstractAsyncContextManager
from typing import Protocol

from pyfly.kernel import ConflictException

from koinon.knowledge.bulk.ports import (
    NativePublicationLocation,
    SourceAcknowledgementUnit,
    SourceIntakeAdmission,
)


class PublicationFences(Protocol):
    def prepare(
        self, admission: SourceIntakeAdmission, *, execution: object
    ) -> AbstractAsyncContextManager: ...
    def fence(self, admission: SourceIntakeAdmission) -> AbstractAsyncContextManager: ...
    def owns_publication_resource(self, resource: object) -> bool: ...


class SourceAcknowledgements(Protocol):
    def for_writer(
        self, writer: PublicationFences, location: NativePublicationLocation
    ) -> SourceAcknowledgementUnit: ...


def unavailable():
    return ConflictException(
        "The current native publication cannot be acknowledged", code="SOURCE_ACKNOWLEDGEMENT_UNAVAILABLE"
    )

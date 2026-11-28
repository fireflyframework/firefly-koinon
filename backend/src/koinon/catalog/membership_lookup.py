# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Resolve the optional corporate membership port in the current application context."""

from pyfly.container import Container, Provider, component

from koinon.catalog.ports import ManagedMembershipReader


@component
class ManagedMembershipLookup:
    def __init__(self, container: Container, reader: Provider[ManagedMembershipReader | None]):
        self.container = container
        self.reader = reader

    def get(self) -> ManagedMembershipReader | None:
        # An interface can acquire a binding after the catalog has been constructed.
        if self.container.contains_type(ManagedMembershipReader) or self.container._bound_registrations(
            ManagedMembershipReader
        ):
            return self.reader.get()
        return None

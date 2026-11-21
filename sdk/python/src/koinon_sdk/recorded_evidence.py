# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Generated wire fields.

Source: backend/src/koinon/evidence/recorded_dtos.py
SHA256: 2069ecf7ccc9ed2c5b50bced5ccf454ccaff53cfb5415a0d988be2143aeb960b

Source dependency: backend/src/koinon/integrations/content_sources/read_dtos.py
SHA256: 110960ab7031bbd0015f0346e5e7ba70eac133397a7e09060ec16307e1b0d8c5

Server authorization and semantic validation remain authoritative.
"""

from typing import Annotated, Literal

from pydantic import Field, field_validator

from koinon_sdk._base import InputModel
from koinon_sdk.evidence import Identifier, Revision
from koinon_sdk.reader_sources import ReaderSourceSelection


def validate_selections(selections: tuple[ReaderSourceSelection, ...]) -> None:
    if len(selections) > 100 or len({(s.provider, s.external_tenant) for s in selections}) != len(selections):
        raise ValueError("Choose at most one account for each provider and organization")


class RecordedRunContext(InputModel):
    kind: Literal["run"]
    run_id: Identifier
    message_id: Identifier


class RecordedMessageSelection(InputModel):
    message_ids: list[Identifier] = Field(min_length=1, max_length=200)

    @field_validator("message_ids")
    @classmethod
    def distinct_messages(cls, value: list[Identifier]) -> list[Identifier]:
        if len(set(value)) != len(value):
            raise ValueError("Choose distinct messages")
        return value


class RecordedConversationContext(RecordedMessageSelection):
    kind: Literal["conversation"]
    thread_id: Identifier
    expected_manifest_revision: Revision


class RecordedShareContext(RecordedMessageSelection):
    kind: Literal["share"]
    share_id: Identifier
    expected_revision: Revision
    reader_source_connections: list[ReaderSourceSelection] | None = Field(max_length=100)

    @field_validator("reader_source_connections")
    @classmethod
    def distinct_choices(
        cls, value: list[ReaderSourceSelection] | None
    ) -> list[ReaderSourceSelection] | None:
        if value is not None:
            validate_selections(tuple(value))
        return value


class RecordedDocumentReadInput(InputModel):
    source_reference_id: Identifier
    context: Annotated[
        RecordedRunContext | RecordedConversationContext | RecordedShareContext, Field(discriminator="kind")
    ]

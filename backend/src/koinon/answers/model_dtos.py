# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""New model outputs require language; retained answer plans remain readable."""

from pydantic import Field

from koinon.answers.dtos import EvidenceAnswerPlan
from koinon.answers.language import AnswerLanguage


class ModelAnswerPlan(EvidenceAnswerPlan):
    language: AnswerLanguage = Field(
        description=(
            "Required answer language: en or es. Follow an explicit language request in the current "
            "message first, otherwise its language, then the saved preference. Never omit this field."
        )
    )

    passages: list[str] = Field(
        default_factory=list,
        max_length=16,
        description=(
            "For documents, select the short IDs of the document_passages that answer ALL requested items. "
            "Copy each full ID, including its words."
        ),
    )

    def _validate_evidence(self) -> None:
        if not self.passages:
            return super()._validate_evidence()
        if (
            self.outcome != "answer"
            or self.help_topic is not None
            or len(self.quotes) + len(self.passages) > 16
        ):
            raise ValueError("Document passages require a factual answer with at most 16 quotations")

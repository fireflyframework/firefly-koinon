# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Recorded document reads use the live deployment at every proof comparison."""

from koinon.answers.memory_origin_publication import MemoryOriginEnvironment
from koinon.answers.recorded_context_repository import RecordedReleaseContext
from koinon.answers.release_proof_repository import AnswerReleaseProofRepository
from koinon.assistants.memory.egress import MemoryEgress
from koinon.evidence.recorded_documents import RecordedDocumentProofs, RecordedDocumentReader


class ConfiguredRecordedProofs(RecordedReleaseContext):
    def __init__(self, proofs: AnswerReleaseProofRepository, memory: MemoryEgress):
        super().__init__(proofs, lambda: MemoryOriginEnvironment.from_memory(memory.memory.get()))


def register_recorded_document_reader(context):
    context.register_bean(ConfiguredRecordedProofs)
    context.container.bind(RecordedDocumentProofs, ConfiguredRecordedProofs)
    context.register_bean(RecordedDocumentReader)

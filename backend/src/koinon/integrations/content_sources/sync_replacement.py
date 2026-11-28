# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Replace retained originals under an exact source execution and publication baseline."""

import json
from dataclasses import asdict

from pyfly.container import service

from koinon.integrations.content_sources.replacement_operations import (
    ReplacementAttempts,
    SourceReplacementResult,
    changed,
)
from koinon.integrations.content_sources.sync_execution import SourceRunLease
from koinon.knowledge.bulk.ports import SourceIntakeAdmission


@service(name="content_sources.replacements")
class SourceReplacements:
    def __init__(self, attempts: ReplacementAttempts):
        self.attempts = attempts

    async def execute(
        self, admission: SourceIntakeAdmission, execution: SourceRunLease
    ) -> SourceReplacementResult:
        if (
            not isinstance(admission, SourceIntakeAdmission)
            or not isinstance(execution, SourceRunLease)
            or len(admission.items) != 1
            or (
                execution.tenant_id,
                execution.owner,
                execution.mapping_id,
                execution.run_id,
                execution.mapping_revision,
                execution.connection_revision,
            )
            != (
                admission.tenant_id,
                admission.owner,
                admission.mapping_id,
                admission.run_id,
                admission.mapping_revision,
                admission.connection_revision,
            )
        ):
            raise changed()
        work = self.attempts.for_execution(admission, execution)
        recovered = await work.recover()
        if recovered is not None:
            return recovered
        pending = await work.pending()
        if pending is None:
            reserved = await work.reserve()
            await reserved.retain_original()
            return await reserved.publish()
        observed = await pending.inspect()
        if observed.status == "committed" and observed.receipt is not None:
            acknowledged = pending.acknowledged_receipt
            if acknowledged is None:
                return await pending.acknowledge(observed.receipt)
            if acknowledged != json.loads(json.dumps(asdict(observed.receipt))):
                raise changed()
            return SourceReplacementResult("acknowledged", pending.operation_id, pending.attempt_id)
        if observed.status == "prepared" and pending.dataset:
            await pending.verify_original()
            return await pending.finish_prepared()
        if observed.status == "absent" or observed.status == "admitted" and pending.dataset:
            return await pending.resume_original()
        return SourceReplacementResult("unresolved", pending.operation_id, pending.attempt_id)

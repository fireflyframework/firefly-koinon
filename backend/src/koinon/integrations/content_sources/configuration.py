# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Register account and browsing services without activating synchronization."""

from pyfly.context import ApplicationContext
from pyfly.core import Config

from koinon.catalog.ports import SourceCatalogPolicy
from koinon.integrations.content_sources.account_operation_maintenance import SourceAccountMaintenance
from koinon.integrations.content_sources.account_operation_repository import SourceAccountOperationRepository
from koinon.integrations.content_sources.authorization_maintenance import SourceAuthorizationMaintenance
from koinon.integrations.content_sources.browse import PersonalSourceBrowser
from koinon.integrations.content_sources.controllers import (
    ContentConnectionsController,
    SourceCapabilitiesController,
)
from koinon.integrations.content_sources.credentials import SourceCredentialVault
from koinon.integrations.content_sources.lifecycle import SourceConnectionService
from koinon.integrations.content_sources.mapping_validation_repository import (
    SourceMappingValidationRepository,
)
from koinon.integrations.content_sources.presentation import SourcePresentation
from koinon.integrations.content_sources.process_readiness import register_source_process
from koinon.integrations.content_sources.processing_presentation import SourceProcessing
from koinon.integrations.content_sources.provider_factory import DelegatedSourceFactory
from koinon.integrations.content_sources.provider_ports import ContentSourceFactory
from koinon.integrations.content_sources.read_authority import SourceReadAuthority
from koinon.integrations.content_sources.read_cursors import SourceBrowseCursors
from koinon.integrations.content_sources.read_native import SourceReadNative
from koinon.integrations.content_sources.read_repository import SourceReadRepository
from koinon.integrations.content_sources.read_service import SourceReader
from koinon.integrations.content_sources.reader_access import PersonalSourceAccess
from koinon.integrations.content_sources.reader_selection_controller import SourceReaderSelectionController
from koinon.integrations.content_sources.reader_selection_repository import SourceReaderSelectionRepository
from koinon.integrations.content_sources.reader_selection_service import SourceReaderSelections
from koinon.integrations.content_sources.registrations import SourceRegistrations
from koinon.integrations.content_sources.repositories import (
    SourceChallengeRepository,
    SourceConnectionRepository,
)
from koinon.integrations.content_sources.sessions import SourceBrowserSessions
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.sync_intake import SourceSyncIntake
from koinon.integrations.content_sources.validation_maintenance import SourceValidationMaintenance
from koinon.knowledge.bulk.ports import SourceIntakeGuard, SourcePublicationFence
from koinon.web.projection import register_controller
from koinon.workers.admission import WorkAdmission, WorkAdmissionSettings


class PostgresPublicationLocations:
    def locate(self, admission, receipt, domains, structured_operations):
        from koinon.integrations.content_sources.acknowledgement import PostgresNativePublicationLocation

        return PostgresNativePublicationLocation(admission, receipt, domains, structured_operations)


def _bind_default(context: ApplicationContext, port: type, adapter: type) -> None:
    # Explicit bindings and direct registrations are distinct in PyFly.
    # Inspect both without constructing clients ahead of application startup.
    if context.container.contains_type(port) or context.container._bound_registrations(port):
        return
    if not context.container.contains_type(adapter):
        context.register_bean(adapter)
    context.container.bind(port, adapter)


def register_source_accounts(context: ApplicationContext, config: dict, *, controllers: bool) -> None:
    if not context.container.contains_type(WorkAdmissionSettings):
        context.container.register_instance(WorkAdmissionSettings, Config(config).bind(WorkAdmissionSettings))
    if not context.container.contains_type(WorkAdmission):
        context.register_bean(WorkAdmission)
    # Retained imports keep their source fences when account management is disabled.
    for cls in (
        SourceReadRepository,
        SourceReadAuthority,
        SourceReaderSelectionRepository,
        SourceReaderSelections,
        SourceReadNative,
        SourceBrowseCursors,
        SourceReader,
        SourceSyncIntake,
        SourceMappingValidationRepository,
    ):
        context.register_bean(cls)
    if Config(config).get("koinon.process.role") == "worker":
        context.register_bean(SourceChallengeRepository)
        context.register_bean(SourceAuthorizationMaintenance)
        context.register_bean(SourceAccountOperationRepository)
        context.register_bean(SourceAccountMaintenance)
        context.register_bean(SourceValidationMaintenance)
    context.container.bind(SourceCatalogPolicy, SourceReader)
    context.container.bind(SourceIntakeGuard, SourceSyncIntake)
    context.container.bind(SourcePublicationFence, SourceSyncIntake)
    settings = Config(config).bind(ContentSourceSettings)
    settings.authorization_cleanup_options()
    context.container.register_instance(ContentSourceSettings, settings)
    context.register_bean(SourcePresentation)
    context.register_bean(SourceProcessing)
    if controllers:
        register_controller(context, SourceCapabilitiesController)
    if not settings.enabled or context.config.get("koinon.process.role") == "claimed":
        return
    settings.transport_options()
    registrations = SourceRegistrations(settings)
    for provider in settings.providers:
        registrations.get(provider)
    _bind_default(context, ContentSourceFactory, DelegatedSourceFactory)
    # Reject invalid encryption before making any account endpoint available.
    SourceCredentialVault(settings)._cipher("validation", "validation", "validation", "validation")
    for cls in (
        SourceRegistrations,
        SourceCredentialVault,
        SourceConnectionRepository,
    ):
        context.register_bean(cls)
    if context.config.get("koinon.process.role") == "supervisor":
        return
    for cls in (
        SourceChallengeRepository,
        SourceBrowserSessions,
        SourceConnectionService,
        PersonalSourceBrowser,
        PersonalSourceAccess,
    ):
        context.register_bean(cls)
    if controllers:
        register_controller(context, ContentConnectionsController)
        register_controller(context, SourceReaderSelectionController)


def register_source_synchronization(context: ApplicationContext, *, controllers: bool) -> None:
    """Compose the qualified source layer; deployment activation is a separate gate."""
    from koinon.integrations.content_sources.account_operations import SourceAccountOperations
    from koinon.integrations.content_sources.acknowledgement import PostgresAcknowledgements
    from koinon.integrations.content_sources.acknowledgement_port import SourceAcknowledgements
    from koinon.integrations.content_sources.file_intake_port import FileIntakeRecords
    from koinon.integrations.content_sources.file_intake_repository import SqlFileIntakeRecords
    from koinon.integrations.content_sources.folder_execution_readiness import FolderExecutionReadiness
    from koinon.integrations.content_sources.folder_publication import (
        FolderPublicationHistory,
        FolderPublications,
    )
    from koinon.integrations.content_sources.folder_readiness_repository import SqlFolderExecutionReadiness
    from koinon.integrations.content_sources.folder_readiness_worker import FolderReadinessObserver
    from koinon.integrations.content_sources.lifecycle import SourceReadGrants
    from koinon.integrations.content_sources.mapping_api import SourceMappingController
    from koinon.integrations.content_sources.mapping_policies import SourcePolicies, SourcePolicyRepository
    from koinon.integrations.content_sources.mapping_preview import SourceMappingPreview
    from koinon.integrations.content_sources.mapping_preview_port import MappingPreviewRecords
    from koinon.integrations.content_sources.mapping_preview_repository import SqlMappingPreviewRecords
    from koinon.integrations.content_sources.mapping_repository import SourceMappingRepository
    from koinon.integrations.content_sources.mapping_review import SourceMappingReviews
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.mapping_v2_api import (
        FolderCapabilitiesController,
        FolderMappingController,
        FolderMappingValidationController,
    )
    from koinon.integrations.content_sources.mapping_v2_service import (
        FolderMappings,
        FolderMappingValidations,
        FolderPolicies,
    )
    from koinon.integrations.content_sources.mapping_validation import SourceMappingValidations
    from koinon.integrations.content_sources.mapping_validation_api import SourceMappingValidationController
    from koinon.integrations.content_sources.metadata_publication import (
        MetadataPublications,
        MetadataReadGrants,
        SourceMetadata,
    )
    from koinon.integrations.content_sources.metadata_repository import SqlMetadataPublications
    from koinon.integrations.content_sources.publication_authority import (
        MappingPublicationAuthority,
        PublicationMappingReads,
    )
    from koinon.integrations.content_sources.replacement_operations import (
        ReplacementAttempts,
        ReplacementOperations,
    )
    from koinon.integrations.content_sources.replacement_preview import SourceReplacementPreviews
    from koinon.integrations.content_sources.replacement_preview_port import ReplacementPreviewRecords
    from koinon.integrations.content_sources.replacement_preview_repository import (
        SqlReplacementPreviewRecords,
    )
    from koinon.integrations.content_sources.replacement_repository import SqlReplacementAttempts
    from koinon.integrations.content_sources.source_publication import SourcePublicationWriter
    from koinon.integrations.content_sources.sync_controls import SourceControlRepository
    from koinon.integrations.content_sources.sync_files import SourceFiles
    from koinon.integrations.content_sources.sync_folders import SourceFolders
    from koinon.integrations.content_sources.sync_heartbeat import SourceSyncHeartbeat
    from koinon.integrations.content_sources.sync_replacement import SourceReplacements
    from koinon.integrations.content_sources.sync_runs import SourceRunRepository
    from koinon.integrations.content_sources.sync_scheduler import SourceScheduler
    from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
    from koinon.integrations.content_sources.worker_ports import (
        SourceWorkerOperations,
        WorkerAccounts,
        WorkerAdmission,
        WorkerCheckpoints,
        WorkerFileIntake,
        WorkerHeartbeat,
        WorkerMappingReads,
        WorkerMetadata,
    )
    from koinon.integrations.content_sources.worker_repository import SqlWorkerOperations
    from koinon.knowledge.bulk.authority import BulkAuthority
    from koinon.knowledge.bulk.ports import NativePublicationLocations, SourceIntakeWriter
    from koinon.knowledge.bulk.repositories import BulkRepository

    context.get_bean(ContentSourceSettings).synchronization_options()
    if context.get_bean(ContentSourceSettings).synchronization_enabled:
        register_source_process(context)
    for dependency in (BulkRepository, BulkAuthority):
        if not context.container.contains_type(dependency):
            context.register_bean(dependency)

    role = context.config.get("koinon.process.role")
    if role in {"worker", "supervisor"} and context.get_bean(ContentSourceSettings).synchronization_enabled:
        from koinon.integrations.content_sources.child_database_topology import FolderClaimedProfileCheck
        from koinon.knowledge.bulk.worker import ClaimedFileProfileCheck

        _bind_default(context, ClaimedFileProfileCheck, FolderClaimedProfileCheck)
    context.register_bean(SourcePublicationWriter)
    _bind_default(context, NativePublicationLocations, PostgresPublicationLocations)
    _bind_default(context, SourceAcknowledgements, PostgresAcknowledgements)
    context.container.bind(SourceIntakeWriter, SourcePublicationWriter)
    if role in {"claimed", "worker"} and context.get_bean(ContentSourceSettings).synchronization_enabled:
        from koinon.knowledge.bulk.retained_originals import RetentionResource
        from koinon.storage.retained_originals import ManagedRetentionResource

        _bind_default(context, RetentionResource, ManagedRetentionResource)
    if role == "claimed":
        from koinon.knowledge.bulk.ports import SourceExecutionAuthority
        from koinon.workers.source_authority import ClaimedSourceAuthority

        _bind_default(context, SourceExecutionAuthority, ClaimedSourceAuthority)
        # The exact-lease executor cannot open the provider vault or manage mappings.
        return
    _bind_default(context, MetadataReadGrants, SourceReadGrants)
    _bind_default(context, PublicationMappingReads, MappingPublicationAuthority)
    if role == "supervisor":
        return
    for cls in (
        SourceMappingRepository,
        SourcePolicyRepository,
        SourceMappingReviews,
        SourceMappingPreview,
        SourcePolicies,
        SourceControlRepository,
        SourceMappings,
        SourceMappingValidations,
        SourceAccountOperations,
        SourceReplacementPreviews,
        FolderMappingValidations,
        FolderPolicies,
        FolderMappings,
    ):
        context.register_bean(cls)
    _bind_default(context, FolderExecutionReadiness, SqlFolderExecutionReadiness)
    _bind_default(context, FolderPublicationHistory, SourceMappingRepository)
    _bind_default(context, ReplacementPreviewRecords, SqlReplacementPreviewRecords)
    _bind_default(context, MappingPreviewRecords, SqlMappingPreviewRecords)
    if role == "worker" and context.get_bean(ContentSourceSettings).synchronization_enabled:
        _bind_default(context, MetadataPublications, SqlMetadataPublications)
        _bind_default(context, FileIntakeRecords, SqlFileIntakeRecords)
        _bind_default(context, FolderPublications, SourceFolders)
        _bind_default(context, SourceWorkerOperations, SqlWorkerOperations)
        _bind_default(context, WorkerAccounts, SourceAccountOperations)
        _bind_default(context, WorkerAdmission, WorkAdmission)
        _bind_default(context, WorkerCheckpoints, SourceCredentialVault)
        _bind_default(context, WorkerFileIntake, SourceFiles)
        _bind_default(context, WorkerHeartbeat, SourceSyncHeartbeat)
        _bind_default(context, WorkerMappingReads, SourceMappings)
        from koinon.integrations.content_sources.adoption_socket import ConfiguredAdoptionClient
        from koinon.integrations.content_sources.adoption_work import FolderAdoptionVerifier
        from koinon.integrations.content_sources.folder_policy_upgrades import UpgradeVerifier, UpgradeWork
        from koinon.integrations.content_sources.folder_upgrade_worker import (
            DatabaseUpgradeWork,
            FolderUpgradeScheduler,
        )
        from koinon.integrations.content_sources.folder_upgrade_worker_socket import (
            ConfiguredOperationVerifier,
        )

        _bind_default(context, UpgradeWork, DatabaseUpgradeWork)
        _bind_default(context, UpgradeVerifier, ConfiguredOperationVerifier)
        context.register_bean(FolderUpgradeScheduler)
        _bind_default(context, FolderAdoptionVerifier, ConfiguredAdoptionClient)
        _bind_default(context, WorkerMetadata, SourceMetadata)
        _bind_default(context, ReplacementAttempts, SqlReplacementAttempts)
        _bind_default(context, ReplacementOperations, SourceReplacements)
        for cls in (
            SourceRunRepository,
            SourceScheduler,
            SourceSyncWorker,
            FolderReadinessObserver,
        ):
            context.register_bean(cls)
    if controllers:
        from koinon.integrations.content_sources.folder_upgrade_api import FolderUpgradeController
        from koinon.integrations.content_sources.folder_upgrade_authority import FolderUpgradeAuthority
        from koinon.integrations.content_sources.folder_upgrade_postgres import SqlFolderUpgradeOperations
        from koinon.integrations.content_sources.paused_policy_verification import PausedPolicyVerifier
        from koinon.integrations.content_sources.paused_verification_socket import ConfiguredPausedVerifier

        context.register_bean(SqlFolderUpgradeOperations)
        context.register_bean(FolderUpgradeAuthority)
        register_controller(context, FolderUpgradeController)
        _bind_default(context, PausedPolicyVerifier, ConfiguredPausedVerifier)
        register_controller(context, SourceMappingController)
        register_controller(context, SourceMappingValidationController)
        register_controller(context, FolderMappingController)
        register_controller(context, FolderMappingValidationController)
        register_controller(context, FolderCapabilitiesController)

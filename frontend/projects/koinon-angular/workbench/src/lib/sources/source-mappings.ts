// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { Injectable, OnDestroy, computed, effect, inject, signal } from '@angular/core';
import { createContentSourcesApi } from '@fireflyframework/koinon-sdk/content-sources';
import { completeCorrespondence } from './table-correspondence';
import type {
  SourceReplacementPreview,
  ReplacementResolutionInput,
  FolderRunItem,
  SourceMappingValidationOutput,
  FolderValidationItemPage as SourceMappingValidationItemPage,
  SourceRunOutput,
  FolderRunItemPage as SourceRunItemPage,
  FolderCapabilitiesOutput,
  HttpMethod,
  RequestOptions,
} from '@fireflyframework/koinon-sdk';
import {
  KoinonClientContext,
  KoinonFacade,
  organizationContextKey,
} from '@fireflyframework/koinon-angular/workbench/core';
import type {
  ControlReceipt,
  FolderUpgradeStatus,
  FolderUpgradeItem,
  CursorPage,
  MappingPolicy,
  MappingSummary,
  PolicyReceipt,
  ReviewPage,
  SourceMapping,
} from './mapping-contracts';
interface Authority {
  generation: number;
  key: string;
  context: ReturnType<KoinonFacade['context']>;
}
interface PendingOperation {
  apiVersion?: 1 | 2;
  path: string;
  body: Record<string, unknown>;
  kind: 'review' | 'apply' | 'control';
  authority: Authority;
  mappingId?: string;
}
interface UpgradeHandle {
  mappingId: string;
  clientKey: string;
  operationId?: string;
  validationId: string;
  expectedRevision: number;
  renewal: boolean;
}
const operationUuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
@Injectable()
export class KoinonSourceMappings implements OnDestroy {
  private readonly f = inject(KoinonFacade);
  private readonly clients = inject(KoinonClientContext);
  readonly identity = computed(() =>
    JSON.stringify([organizationContextKey(this.f, this.clients), this.f.authRequired()]),
  );
  private readonly authority = signal<Authority | null>(null);
  private readonly folderCapabilities = signal<FolderCapabilitiesOutput | null>(null);
  readonly capabilities = computed(() => (this.current() ? this.folderCapabilities() : null));
  readonly canReviewFolder = computed(
    () => !!this.capabilities()?.folder_processing?.routes.length,
  );
  private alive = true;
  private sequence = 0;
  private generation = 0;
  private abort?: AbortController;
  private readonly tablePreview = signal<SourceReplacementPreview | null>(null);
  private readonly tableItem = signal<FolderRunItem | null>(null);
  readonly replacementAccepted = signal(false);
  readonly replacement = computed(() => (this.current() ? this.tablePreview() : null));
  readonly replacementFile = computed(() => (this.current() ? this.tableItem() : null));
  private replacementSequence = 0;
  private readonly rows = signal<CursorPage<MappingSummary>>({ items: [], next_cursor: null });
  private readonly mapping = signal<SourceMapping | null>(null);
  private readonly receipt = signal<PolicyReceipt | null>(null);
  private readonly preview = signal<ReviewPage | null>(null);
  private readonly pendingOperation = signal<PendingOperation | null>(null);
  private readonly prepared = signal<SourceMappingValidationOutput | null>(null);
  private readonly upgradeHandle = signal<UpgradeHandle | null>(null);
  private readonly upgradeStatus = signal<FolderUpgradeStatus | null>(null);
  readonly upgrade = computed(() =>
    this.current() && this.upgradeHandle()?.mappingId === this.detail()?.id
      ? this.upgradeHandle()
      : null,
  );
  private readonly upgradeItems = signal<CursorPage<FolderUpgradeItem> | null>(null);
  readonly verificationItems = computed(() => (this.verification() ? this.upgradeItems() : null));
  readonly verification = computed(() => (this.upgrade() ? this.upgradeStatus() : null));
  private readonly candidates = signal<SourceMappingValidationItemPage | null>(null);
  private selection: MappingPolicy | null = null;
  private readonly selectionCurrent = signal(false);
  private preparationOperation: { operationId: string; validationId?: string } | null = null;
  private readonly preparationUnknown = signal(false);
  private readonly runRows = signal<CursorPage<SourceRunOutput>>({ items: [], next_cursor: null });
  private readonly selectedRun = signal<SourceRunOutput | null>(null);
  private readonly itemRows = signal<SourceRunItemPage>({ items: [], next_cursor: null });
  private runItemCursor: string | null = null;
  private refreshingRun = false;
  private refreshFailures = 0;
  private readonly refreshNotBefore = signal(0);
  private readonly refreshFailure = signal('');
  private readonly checkedAt = signal<number | null>(null);
  readonly refreshError = computed(() => (this.current() ? this.refreshFailure() : ''));
  readonly statusCheckedAt = computed(() =>
    this.current() && this.checkedAt() !== null ? new Date(this.checkedAt()!).toISOString() : null,
  );
  readonly refreshWaiting = computed(
    () => this.current() && this.refreshNotBefore() > this.clock(),
  );
  readonly preparation = computed(() => (this.current() ? this.prepared() : null));
  readonly preparationItems = computed(() => (this.current() ? this.candidates() : null));
  readonly preparationUncertain = computed(() => this.current() && this.preparationUnknown());
  readonly runs = computed(() =>
    this.current() ? this.runRows() : { items: [], next_cursor: null },
  );
  readonly run = computed(() => (this.current() ? this.selectedRun() : null));
  readonly runItems = computed(() =>
    this.current() ? this.itemRows() : { items: [], next_cursor: null },
  );
  readonly canResumePreparation = computed(
    () =>
      this.selectionCurrent() &&
      !!this.preparation()?.continuation_token &&
      !this.loading() &&
      !this.uncertain() &&
      ['scanning', 'verifying', 'checking_changes'].includes(this.preparation()!.state),
  );
  readonly preparationComplete = computed(
    () =>
      this.selectionCurrent() &&
      this.preparation()?.state === 'complete' &&
      this.preparation()?.enumeration_complete &&
      !!this.preparation()?.manifest_sha256 &&
      Date.parse(this.preparation()!.expires_at) > this.clock(),
  );
  private readonly busy = signal(false);
  private readonly failure = signal('');
  private readonly message = signal('');
  readonly clock = signal(Date.now());
  private readonly clockTimer = setInterval(() => this.clock.set(Date.now()), 1000);
  readonly accessChanged = signal(0);
  readonly page = computed(() => (this.current() ? this.rows() : { items: [], next_cursor: null }));
  readonly detail = computed(() => (this.current() ? this.mapping() : null));
  readonly review = computed(() => (this.current() ? this.preview() : null));
  readonly reviewReceipt = computed(() => (this.current() ? this.receipt() : null));
  readonly loading = computed(() => this.current() && this.busy());
  readonly error = computed(() => (this.current() ? this.failure() : ''));
  readonly notice = computed(() => (this.current() ? this.message() : ''));
  readonly uncertain = computed(
    () => this.current() && (!!this.pendingOperation() || this.preparationUnknown()),
  );
  readonly pendingLabel = computed(() => {
    const operation = this.current() ? this.pendingOperation() : null;
    return operation?.kind === 'review'
      ? 'Preparing review…'
      : operation?.kind === 'apply'
        ? 'Approving synchronization…'
        : operation?.path.endsWith('/sync')
          ? 'Starting synchronization…'
          : operation
            ? 'Updating synchronization…'
            : 'Loading…';
  });
  readonly canApprove = computed(() => {
    const page = this.review(),
      receipt = this.reviewReceipt();
    return (
      !!page &&
      !!receipt &&
      !this.loading() &&
      !this.uncertain() &&
      page.can_apply &&
      (!page.normalized_policy.replacement_resolutions?.length || this.replacementAccepted()) &&
      page.enumeration_complete &&
      page.review_id === receipt.policy_id &&
      Date.parse(receipt.review_expires_at) > this.clock() &&
      page.review_digest === receipt.review_digest &&
      page.policy_revision === receipt.result_policy_revision &&
      Date.parse(page.expires_at) > this.clock()
    );
  });
  constructor() {
    effect(() => {
      const review = this.review();
      if (this.replacementAccepted() && review && Date.parse(review.expires_at) <= this.clock())
        this.clearReplacement();
    });
    effect(() => {
      this.identity();
      this.f.context();
      if (!this.current()) this.reset();
    });
  }
  generationVersion() {
    return this.generation;
  }
  private current(authority = this.authority()) {
    return (
      !!authority &&
      this.alive &&
      !this.f.authRequired() &&
      authority.generation === this.generation &&
      authority.key === this.identity() &&
      authority.context === this.f.context()
    );
  }
  private capture() {
    if (!this.current()) this.reset();
    const authority = {
      key: this.identity(),
      context: this.f.context(),
      generation: this.generation,
    };
    this.authority.set(authority);
    return authority;
  }
  private reset() {
    this.clearReplacement();
    this.upgradeHandle.set(null);
    this.upgradeStatus.set(null);
    this.upgradeItems.set(null);
    ++this.generation;
    ++this.sequence;
    this.abort?.abort();
    this.rows.set({ items: [], next_cursor: null });
    this.folderCapabilities.set(null);
    this.prepared.set(null);
    this.candidates.set(null);
    this.selection = null;
    this.selectionCurrent.set(false);
    this.preparationOperation = null;
    this.preparationUnknown.set(false);
    this.runRows.set({ items: [], next_cursor: null });
    this.selectedRun.set(null);
    this.itemRows.set({ items: [], next_cursor: null });
    this.runItemCursor = null;
    this.resetRefresh();
    this.mapping.set(null);
    this.receipt.set(null);
    this.preview.set(null);
    this.pendingOperation.set(null);
    this.busy.set(false);
    this.failure.set('');
    this.message.set('');
    this.authority.set(null);
  }
  private path(suffix: string) {
    return '/tenants/' + encodeURIComponent(this.f.tenantId()) + '/content-sources' + suffix;
  }
  private request<T>(
    method: HttpMethod,
    path: string,
    options: Omit<RequestOptions, 'apiVersion'> & { apiVersion?: 1 | 2 } = {},
  ) {
    const transport = this.clients.getTransport();
    if (!transport) throw Error('Source synchronization is unavailable.');
    const { apiVersion, ...request } = options;
    return transport.request<T>(method, this.path(path), {
      ...request,
      ...(apiVersion === 1 ? {} : { apiVersion: 2 as const }),
    });
  }
  clearReplacement() {
    ++this.replacementSequence;
    this.tablePreview.set(null);
    this.tableItem.set(null);
    this.replacementAccepted.set(false);
  }
  canReviewTables(item: FolderRunItem) {
    return (
      this.detail()?.policy.schema_version === 2 &&
      item.status === 'conflict' &&
      item.error_code === 'SOURCE_MEMBER_REVIEW_REQUIRED' &&
      item.resolved_mode === 'dataset' &&
      !!item.remote_version
    );
  }
  private checkReplacementItems(items: SourceRunItemPage) {
    const preview = this.replacement(),
      selected = this.replacementFile();
    if (
      preview &&
      !items.items.some(
        (item) =>
          item.object_id === preview.object_id &&
          item.remote_version === preview.remote_version &&
          item.generation === selected?.generation &&
          item.processing_revision === selected?.processing_revision,
      )
    )
      this.clearReplacement();
  }
  private fetchReplacement(mapping: SourceMapping, item: FolderRunItem) {
    const transport = this.clients.getTransport();
    if (!transport || !item.remote_version) throw Error('Replacement unavailable');
    return createContentSourcesApi(transport).folderReplacementPreview(
      this.f.tenantId(),
      mapping.id,
      item.object_id,
      { expected_revision: mapping.revision, remote_version: item.remote_version },
    );
  }
  async reviewTables(item: FolderRunItem) {
    if (!this.canReviewTables(item) || this.loading() || this.uncertain()) return false;
    const mapping = this.detail()!,
      authority = this.capture();
    this.clearReplacement();
    const sequence = this.replacementSequence;
    this.busy.set(true);
    this.failure.set('');
    try {
      const preview = await this.fetchReplacement(mapping, item);
      if (
        !this.current(authority) ||
        sequence !== this.replacementSequence ||
        this.detail() !== mapping
      )
        return false;
      if (
        preview.object_id !== item.object_id ||
        preview.remote_version !== item.remote_version ||
        preview.mapping_revision !== mapping.revision
      ) {
        this.failure.set('Table details changed. Review the file again.');
        return false;
      }
      this.tableItem.set(item);
      this.tablePreview.set(preview);
      return true;
    } catch (error) {
      if (this.current(authority) && sequence === this.replacementSequence) this.fail(error);
      return false;
    } finally {
      if (this.current(authority)) this.busy.set(false);
    }
  }
  async reviewReplacement(resolution: ReplacementResolutionInput) {
    const mapping = this.detail(),
      preview = this.replacement(),
      item = this.replacementFile();
    if (
      !mapping ||
      !preview ||
      !item ||
      this.loading() ||
      this.uncertain() ||
      this.replacementAccepted()
    )
      return false;
    const choices = Object.fromEntries(
      resolution.replacements.map((member) => [
        member.new_locator,
        member.previous_table_id ?? 'new',
      ]),
    );
    const complete = completeCorrespondence(preview, choices, resolution.removed_table_ids ?? []);
    if (!complete || JSON.stringify(complete) !== JSON.stringify(resolution)) return false;
    const authority = this.capture(),
      sequence = this.replacementSequence;
    this.busy.set(true);
    this.failure.set('');
    try {
      const fresh = await this.fetchReplacement(mapping, item);
      if (
        !this.current(authority) ||
        sequence !== this.replacementSequence ||
        this.detail() !== mapping
      )
        return false;
      if (JSON.stringify(fresh) !== JSON.stringify(preview)) {
        this.clearReplacement();
        this.failure.set('Table details changed. Review the file again.');
        return false;
      }
      this.busy.set(false);
      const policy = structuredClone(mapping.policy);
      if (policy.schema_version === 2) {
        const processing = policy.processing_policy;
        policy.processing_policy = {
          kind: processing.kind,
          routing_revision: processing.routing_revision,
          included_formats: [...processing.included_formats],
        };
      }
      const result = await this.prepare({
        ...policy,
        replacement_resolutions: [
          ...(mapping.policy.replacement_resolutions ?? []).filter(
            (value) => value.object_id !== resolution.object_id,
          ),
          complete,
        ],
      });
      if (this.current(authority) && sequence === this.replacementSequence)
        this.replacementAccepted.set(result);
      return result;
    } catch (error) {
      if (this.current(authority) && sequence === this.replacementSequence) {
        this.clearReplacement();
        this.fail(error);
      }
      return false;
    } finally {
      if (this.current(authority)) this.busy.set(false);
    }
  }
  async loadCapabilities() {
    const authority = this.capture();
    this.folderCapabilities.set(null);
    try {
      const result = await this.request<FolderCapabilitiesOutput>('GET', '/capabilities');
      if (this.current(authority)) this.folderCapabilities.set(result);
    } catch (error) {
      if (this.current(authority)) this.fail(error);
    }
  }
  invalidateReview() {
    this.receipt.set(null);
    this.preview.set(null);
    this.message.set('');
  }
  private fail(error: unknown) {
    const status = error instanceof Error && 'status' in error ? error.status : null;
    const code = error instanceof Error && 'code' in error ? error.code : null;
    if (code === 'SOURCE_PROCESSING_UNAVAILABLE') {
      this.failure.set('Folder synchronization is not available. Contact your administrator.');
      return;
    }
    if (status === 401) {
      this.reset();
      this.accessChanged.update((value) => value + 1);
      this.f.authRequired.set(true);
      return;
    }
    if (status === 403) {
      this.reset();
      this.capture();
      this.accessChanged.update((value) => value + 1);
      this.failure.set('Access changed. Check your account and try again.');
      return;
    }
    if (status === 409) {
      this.clearReplacement();
      this.invalidateReview();
      if (code === 'SOURCE_PUBLICATION_REVIEW_REQUIRED') {
        this.failure.set(
          'Some existing imports could not be verified. Keep this synchronization paused and ask your administrator to check the imported files.',
        );
        return;
      }
      this.mapping.set(null);
      this.rows.set({ items: [], next_cursor: null });
      this.accessChanged.update((value) => value + 1);
      this.failure.set(
        'This synchronization changed elsewhere. Reload its current settings before continuing.',
      );
      return;
    }
    this.failure.set('Could not load synchronizations. Try again.');
  }
  async load(more = false) {
    if (this.loading()) return;
    const cursor = more ? this.page().next_cursor : null;
    if (more && !cursor) return;
    const authority = this.capture(),
      sequence = ++this.sequence;
    this.busy.set(true);
    this.failure.set('');
    try {
      const result = await this.request<CursorPage<MappingSummary>>('GET', '/mappings', {
        query: { limit: 25, ...(cursor ? { cursor } : {}) },
      });
      if (this.current(authority) && sequence === this.sequence)
        this.rows.set({
          ...result,
          items: more ? [...this.rows().items, ...result.items] : result.items,
        });
    } catch (error) {
      if (this.current(authority) && sequence === this.sequence) {
        this.rows.set({ items: [], next_cursor: null });
        this.fail(error);
      }
    } finally {
      if (this.current(authority) && sequence === this.sequence) this.busy.set(false);
    }
  }
  async open(id: string) {
    if (this.loading() || this.uncertain()) return null;
    const authority = this.capture(),
      sequence = ++this.sequence;
    this.clearReplacement();
    const previousUpgrade = this.upgradeHandle();
    if (previousUpgrade && previousUpgrade.mappingId !== id) {
      this.upgradeHandle.set(null);
      this.upgradeStatus.set(null);
      this.upgradeItems.set(null);
      this.prepared.set(null);
      this.preparationOperation = null;
      this.selection = null;
      this.selectionCurrent.set(false);
    }
    this.mapping.set(null);
    this.invalidateReview();
    this.busy.set(true);
    this.failure.set('');
    try {
      const result = await this.request<SourceMapping>(
        'GET',
        '/mappings/' + encodeURIComponent(id),
      );
      if (this.current(authority) && sequence === this.sequence) {
        if (result.presentation?.unavailable_reason) {
          this.clearUnavailablePresentation();
          return null;
        }
        this.mapping.set(result);
        return result;
      }
      return null;
    } catch (error) {
      if (this.current(authority) && sequence === this.sequence) this.fail(error);
      return null;
    } finally {
      if (this.current(authority) && sequence === this.sequence) this.busy.set(false);
    }
  }
  async prepare(policy: MappingPolicy, validationId?: string) {
    if (this.loading() || this.uncertain()) return false;
    const detail = this.detail();
    const upgrading = detail?.policy.schema_version === 1 && policy.schema_version === 2;
    const handle = this.upgrade();
    if (
      upgrading &&
      (!handle?.operationId ||
        this.verification()?.state !== 'ready' ||
        handle.renewal ||
        !validationId ||
        validationId !== handle.validationId)
    )
      return false;
    this.invalidateReview();
    return this.mutate({
      kind: 'review',
      mappingId: detail?.id,
      path: upgrading
        ? this.upgradePath(handle!) + '/review'
        : detail
          ? '/mappings/' + encodeURIComponent(detail.id) + '/reviews'
          : '/mapping-reviews',
      body: {
        ...structuredClone(policy),
        ...(validationId ? { validation_id: validationId } : {}),
        operation_id: crypto.randomUUID(),
        ...(detail ? { expected_revision: detail.latest_review_revision } : {}),
      },
      authority: this.capture(),
    });
  }
  selectionChanged() {
    this.clearReplacement();
    this.selection = null;
    this.selectionCurrent.set(false);
    this.invalidateReview();
    this.persistRecovery();
  }
  leaveSetup() {
    if (this.loading() || this.uncertain() || this.upgrade()) return false;
    this.clearReplacement();
    // Forget local setup handles without abandoning server work or changing accepted rules.
    this.selection = null;
    this.selectionCurrent.set(false);
    this.prepared.set(null);
    this.candidates.set(null);
    this.preparationOperation = null;
    this.invalidateReview();
    this.persistRecovery();
    return true;
  }
  async beginPreparation(policy: MappingPolicy, renew = false) {
    if (this.loading() || this.uncertain()) return false;
    if (this.upgrade() && !renew) return false;
    if (
      !renew &&
      this.preparation() &&
      !['abandoned', 'cleaning', 'expired'].includes(this.preparation()!.state)
    ) {
      this.failure.set('Abandon the current preparation before preparing another selection.');
      return false;
    }
    this.capture();
    this.selection = structuredClone(policy);
    this.selectionCurrent.set(true);
    this.invalidateReview();
    this.prepared.set(null);
    this.candidates.set(null);
    this.preparationOperation = { operationId: crypto.randomUUID() };
    const detail = this.detail();
    return this.preparationRequest('POST', '/mapping-validations', {
      ...policy,
      operation_id: this.preparationOperation.operationId,
      ...(detail
        ? { mapping_id: detail.id, expected_revision: detail.latest_review_revision }
        : {}),
    });
  }
  async resumePreparation() {
    if (!this.canResumePreparation()) return false;
    // One deliberate resume advances one bounded slice. Recovery never calls this method.
    const value = this.preparation()!;
    this.invalidateReview();
    return this.preparationRequest(
      'POST',
      '/mapping-validations/' + encodeURIComponent(value.validation_id) + '/continue',
      {
        expected_revision: value.revision,
        continuation_token: value.continuation_token,
      },
    );
  }
  async checkPreparation() {
    if (this.loading()) return false;
    const operation = this.preparationOperation;
    if (!operation) return false;
    const suffix = operation.validationId
      ? encodeURIComponent(operation.validationId)
      : 'operations/' + encodeURIComponent(operation.operationId);
    return this.preparationRequest('GET', '/mapping-validations/' + suffix);
  }
  async abandonPreparation() {
    const value = this.preparation();
    if (!value || this.loading() || this.uncertain()) return false;
    this.invalidateReview();
    this.candidates.set(null);
    return this.preparationRequest(
      'POST',
      '/mapping-validations/' + encodeURIComponent(value.validation_id) + '/abandon',
      { expected_revision: value.revision },
    );
  }
  private upgradePath(handle: UpgradeHandle) {
    const path = '/mappings/' + encodeURIComponent(handle.mappingId) + '/upgrade-operations';
    return handle.operationId ? path + '/' + encodeURIComponent(handle.operationId) : path;
  }
  async startVerification() {
    const detail = this.detail();
    if (
      !this.preparationComplete() ||
      this.selection?.schema_version !== 2 ||
      detail?.policy.schema_version !== 1 ||
      detail.status !== 'paused' ||
      this.upgrade()
    )
      return false;
    this.upgradeHandle.set({
      mappingId: detail.id,
      clientKey: crypto.randomUUID(),
      validationId: this.preparation()!.validation_id,
      expectedRevision: detail.latest_review_revision,
      renewal: false,
    });
    return this.verificationRequest('start');
  }
  async finishVerification() {
    const handle = this.upgrade(),
      state = this.verification()?.state;
    if (
      !handle ||
      this.loading() ||
      this.uncertain() ||
      !state ||
      !['applied', 'canceled', 'expired', 'access_required', 'needs_review'].includes(state)
    )
      return false;
    this.forgetVerification();
    this.leaveSetup();
    return !!(await this.open(handle.mappingId));
  }
  async prepareVerificationAgain() {
    const handle = this.upgrade();
    const selection = this.preparedPolicy();
    if (!handle?.operationId || !selection || this.loading() || this.uncertain()) return false;
    const state = this.verification()?.state;
    if (state === 'applied') return false;
    if (state && ['expired', 'canceled', 'access_required', 'needs_review'].includes(state)) {
      this.forgetVerification();
    } else {
      this.upgradeHandle.set({ ...handle, renewal: true });
    }
    return this.beginPreparation(selection, true);
  }
  async loadVerificationItems(more = false) {
    const handle = this.upgrade();
    const cursor = more ? this.verificationItems()?.next_cursor : null;
    if (
      !handle?.operationId ||
      !this.verification() ||
      this.loading() ||
      this.uncertain() ||
      (more && !cursor)
    )
      return;
    const authority = this.capture();
    this.busy.set(true);
    this.failure.set('');
    this.upgradeItems.set(null);
    try {
      const page = await this.request<CursorPage<FolderUpgradeItem>>(
        'GET',
        this.upgradePath(handle) + '/items',
        { query: { limit: 25, ...(cursor ? { cursor } : {}) } },
      );
      if (this.current(authority) && this.upgrade() === handle) this.upgradeItems.set(page);
    } catch (error) {
      if (this.current(authority)) this.fail(error);
    } finally {
      if (this.current(authority)) this.busy.set(false);
    }
  }
  async verificationRequest(action: 'start' | 'status' | 'renew' | 'cancel') {
    const handle = this.upgrade();
    if (
      !handle ||
      this.loading() ||
      this.uncertain() ||
      !this.selection ||
      (action === 'start' && !!handle.operationId) ||
      (action !== 'start' && !handle.operationId) ||
      (action === 'renew' && (!handle.renewal || !this.preparationComplete()))
    )
      return false;
    const authority = this.capture();
    const validationId =
      action === 'renew' ? this.preparation()!.validation_id : handle.validationId;
    this.upgradeItems.set(null);
    const path =
      this.upgradePath(handle) + (action === 'renew' || action === 'cancel' ? '/' + action : '');
    const body =
      action === 'start' || action === 'renew'
        ? {
            ...this.selection,
            expected_revision: handle.expectedRevision,
            operation_id: handle.clientKey,
            validation_id: validationId,
          }
        : undefined;
    this.busy.set(true);
    this.failure.set('');
    this.invalidateReview();
    this.persistRecovery();
    try {
      const status = await this.request<FolderUpgradeStatus>(
        action === 'status' ? 'GET' : 'POST',
        path,
        { body },
      );
      if (!this.current(authority) || this.upgrade() !== handle) return false;
      if (
        !operationUuid.test(status.operation_id) ||
        (handle.operationId && handle.operationId !== status.operation_id)
      )
        throw Error('Verification identity changed');
      this.upgradeHandle.set({
        ...handle,
        operationId: status.operation_id,
        validationId,
        renewal: action === 'renew' ? false : handle.renewal,
      });
      this.upgradeStatus.set(status);
      this.persistRecovery();
      return true;
    } catch (error) {
      if (!this.current(authority)) return false;
      this.upgradeStatus.set(null);
      this.upgradeItems.set(null);
      const status = error instanceof Error && 'status' in error ? error.status : null;
      if (status === 401) this.fail(error);
      else if (status === 403 && handle.operationId)
        this.failure.set(
          'Access to this verification could not be confirmed. Check your access and prepare the folder again.',
        );
      else if (typeof status === 'number' && status >= 400 && status < 500) {
        if (action === 'start') this.forgetVerification();
        this.fail(error);
      } else
        this.failure.set('Verification could not be confirmed. Check again before continuing.');
      this.persistRecovery();
      return false;
    } finally {
      if (this.current(authority)) this.busy.set(false);
    }
  }
  async reviewPreparation() {
    const handle = this.upgrade();
    if (handle && !handle.renewal && this.verification()?.state === 'ready' && this.selection)
      return this.prepare(this.selection, handle.validationId);
    if (!this.preparationComplete() || !this.selection) return false;
    return this.prepare(this.selection, this.preparation()!.validation_id);
  }
  private async preparationRequest(
    method: HttpMethod,
    path: string,
    body?: Record<string, unknown>,
  ) {
    const authority = this.capture();
    this.busy.set(true);
    this.failure.set('');
    this.persistRecovery();
    try {
      const result = await this.request<SourceMappingValidationOutput>(method, path, { body });
      if (!this.current(authority)) return false;
      if (
        this.preparationOperation?.validationId &&
        result.validation_id !== this.preparationOperation.validationId
      )
        throw Error('Preparation identity changed');
      this.prepared.set(result);
      this.candidates.set(null);
      this.preparationOperation = {
        operationId: this.preparationOperation!.operationId,
        validationId: result.validation_id,
      };
      this.preparationUnknown.set(false);
      this.persistRecovery();
      return true;
    } catch (error) {
      if (this.current(authority)) {
        const status = error instanceof Error && 'status' in error ? error.status : null;
        if (status === 401 || status === 403) this.fail(error);
        else if (status === 429 && path === '/mapping-validations') {
          this.preparationOperation = null;
          this.preparationUnknown.set(false);
          this.failure.set(
            'Preparation capacity is full. Check your existing preparation before trying again.',
          );
          this.persistRecovery();
        } else {
          this.preparationUnknown.set(true);
          this.candidates.set(null);
          this.invalidateReview();
          this.failure.set(
            status === 429
              ? 'Preparation capacity is full. Check your existing preparation before trying again.'
              : 'Preparation needs to be checked. Check status before resuming.',
          );
        }
      }
      return false;
    } finally {
      if (this.current(authority)) this.busy.set(false);
    }
  }
  async loadPreparationItems(more = false) {
    const value = this.preparation();
    if (!value || this.loading()) return;
    const cursor = more ? this.preparationItems()?.next_cursor : null;
    if (more && !cursor) return;
    const authority = this.capture();
    this.busy.set(true);
    this.candidates.set(null);
    try {
      const result = await this.request<SourceMappingValidationItemPage>(
        'GET',
        '/mapping-validations/' + encodeURIComponent(value.validation_id) + '/items',
        { query: { limit: 25, ...(cursor ? { cursor } : {}) } },
      );
      if (
        this.current(authority) &&
        result.validation_id === value.validation_id &&
        result.revision === value.revision
      )
        this.candidates.set(result);
    } catch (error) {
      if (this.current(authority)) this.fail(error);
    } finally {
      if (this.current(authority)) this.busy.set(false);
    }
  }
  private recoveryKey() {
    return organizationContextKey(this.f, this.clients);
  }
  private persistRecovery() {
    // Only input IDs/settings and operation identities survive reload. Never retain names,
    // review payloads, tokens, cursors, provider content, or a continuation token.
    try {
      const pending = this.pendingOperation();
      const handle = this.upgrade();
      const record = JSON.stringify({
        apiVersion: pending?.apiVersion ?? 2,
        key: this.recoveryKey(),
        preparation: this.preparationOperation,
        upgrade: handle,
        selection: this.selection,
        mappingId: this.detail()?.id ?? pending?.mappingId,
        pending: pending
          ? {
              path: pending.path,
              kind: pending.kind,
              mappingId: pending.mappingId,
              operationId: pending.body['operation_id'],
            }
          : null,
        runId: this.run()?.id,
      });
      sessionStorage.setItem('koinon-source-recovery', record);
      if (handle) sessionStorage.setItem(this.upgradeStorageKey(handle.mappingId), record);
    } catch {
      /* Storage may be unavailable; in-memory recovery still works. */
    }
  }
  private upgradeStorageKey(mappingId: string) {
    return 'koinon-folder-verification:' + JSON.stringify([this.recoveryKey(), mappingId]);
  }
  private forgetVerification() {
    const handle = this.upgradeHandle();
    if (handle) {
      try {
        sessionStorage.removeItem(this.upgradeStorageKey(handle.mappingId));
      } catch {
        /* Optional storage. */
      }
    }
    this.upgradeHandle.set(null);
    this.upgradeStatus.set(null);
    this.upgradeItems.set(null);
  }
  preparedPolicy() {
    return this.current() && this.selectionCurrent() && this.selection
      ? structuredClone(this.selection)
      : null;
  }
  async restoreRecovery(mappingId?: string): Promise<SourceMapping | null> {
    if (this.f.authRequired() || !this.f.context()?.subject || this.loading()) return null;
    try {
      const key = mappingId ? this.upgradeStorageKey(mappingId) : 'koinon-source-recovery';
      const raw = sessionStorage.getItem(key);
      if (!raw || raw.length > 65536) return null;
      const saved = JSON.parse(raw);
      if (saved.key !== this.recoveryKey() || (mappingId && mappingId !== saved.mappingId)) {
        sessionStorage.removeItem(key);
        return null;
      }
      const authority = this.capture();
      if (saved.apiVersion !== 2) {
        const pending = saved.pending;
        const knownShape =
          (saved.apiVersion === undefined || saved.apiVersion === 1) &&
          ['key', 'preparation', 'selection', 'mappingId', 'pending', 'runId', 'apiVersion'].every(
            (key) => key in saved || key === 'apiVersion' || key === 'mappingId' || key === 'runId',
          );
        if (!knownShape || (saved.selection && saved.selection.schema_version !== 1)) return null;
        if (
          pending &&
          ['review', 'apply', 'control'].includes(pending.kind) &&
          typeof pending.operationId === 'string' &&
          /^[\w-]{1,256}$/.test(pending.operationId) &&
          typeof pending.path === 'string' &&
          /^\/(mapping-reviews|mappings(?:\/[\w-]+(?:\/(reviews|apply|sync|pause|resume|retire))?)?|runs\/[\w-]+\/(cancel|retry))$/.test(
            pending.path,
          ) &&
          (!pending.mappingId ||
            (typeof pending.mappingId === 'string' && /^[\w-]{1,256}$/.test(pending.mappingId)))
        ) {
          this.pendingOperation.set({
            ...pending,
            apiVersion: 1,
            body: { operation_id: pending.operationId },
            authority,
          });
          await this.checkOperation();
        } else if (
          !pending &&
          saved.preparation &&
          typeof saved.preparation.operationId === 'string' &&
          /^[\w-]{1,256}$/.test(saved.preparation.operationId)
        ) {
          this.busy.set(true);
          try {
            await this.request(
              'GET',
              '/mapping-validations/operations/' +
                encodeURIComponent(saved.preparation.operationId),
              { apiVersion: 1 },
            );
            if (this.current(authority))
              this.message.set(
                'Preparation from the previous client was checked. Review the synchronization before starting new work.',
              );
          } catch (error) {
            if (this.current(authority)) this.fail(error);
          } finally {
            if (this.current(authority)) this.busy.set(false);
          }
        }
        return null;
      }
      if (saved.mappingId && !(mappingId && this.detail()?.id === mappingId))
        await this.open(saved.mappingId);
      if (!this.current(authority) || (saved.mappingId && saved.mappingId !== this.detail()?.id))
        return null;
      const handle: UpgradeHandle | undefined = saved.upgrade;
      if (
        handle &&
        handle.mappingId === this.detail()?.id &&
        operationUuid.test(handle.clientKey) &&
        (!handle.operationId || operationUuid.test(handle.operationId)) &&
        typeof handle.validationId === 'string' &&
        Number.isSafeInteger(handle.expectedRevision)
      ) {
        this.upgradeHandle.set(handle);
      }
      this.preparationOperation = saved.preparation;
      this.selection = saved.selection;
      this.selectionCurrent.set(!!saved.selection);
      if (saved.pending) {
        this.pendingOperation.set({
          ...saved.pending,
          body: { operation_id: saved.pending.operationId },
          authority,
        });
        await this.checkOperation();
      } else if (this.upgrade()?.operationId && !this.upgrade()?.renewal)
        await this.verificationRequest('status');
      else if (this.preparationOperation && (!this.upgrade() || this.upgrade()?.renewal))
        await this.checkPreparation();
      if (saved.runId && this.current(authority)) await this.openRun(saved.runId);
      if (this.current(authority) && saved.mappingId === this.detail()?.id) return this.detail();
    } catch {
      /* An invalid retained identity never authorizes a mutation. */
    }
    return null;
  }
  async loadRuns(more = false) {
    const mapping = this.detail();
    if (!mapping || this.loading()) return;
    const cursor = more ? this.runs().next_cursor : null;
    if (more && !cursor) return;
    const authority = this.capture();
    this.busy.set(true);
    this.runRows.set({ items: [], next_cursor: null });
    try {
      const result = await this.request<CursorPage<SourceRunOutput>>(
        'GET',
        '/mappings/' + encodeURIComponent(mapping.id) + '/runs',
        { query: { limit: 25, ...(cursor ? { cursor } : {}) } },
      );
      if (this.current(authority)) {
        this.runRows.set(result);
        const selected = this.run();
        const summary = result.items.find((row) => row.id === selected?.id);
        if (selected && summary) this.selectedRun.set({ ...selected, counters: summary.counters });
      }
    } catch (error) {
      if (this.current(authority)) this.fail(error);
    } finally {
      if (this.current(authority)) this.busy.set(false);
    }
  }
  async openRun(id: string, more = false) {
    if (this.loading() || (this.run()?.id === id && Date.now() < this.refreshNotBefore())) return;
    const cursor = more ? this.runItems().next_cursor : null;
    const authority = this.capture();
    this.busy.set(true);
    if (this.run()?.id !== id) {
      this.selectedRun.set(null);
      this.itemRows.set({ items: [], next_cursor: null });
      this.resetRefresh();
    }
    try {
      const run = await this.request<SourceRunOutput>('GET', '/runs/' + encodeURIComponent(id));
      const items = await this.request<SourceRunItemPage>(
        'GET',
        '/runs/' + encodeURIComponent(id) + '/items',
        { query: { limit: 25, ...(cursor ? { cursor } : {}) } },
      );
      if (this.current(authority) && run.mapping_id === this.detail()?.id) {
        this.checkReplacementItems(items);
        this.itemRows.set(items);
        this.runItemCursor = cursor;
        this.acceptRefresh(run);
        this.persistRecovery();
      }
    } catch (error) {
      if (this.current(authority)) this.fail(error);
    } finally {
      if (this.current(authority)) this.busy.set(false);
    }
  }
  async refreshRun(signal: AbortSignal) {
    const run = this.run(),
      mapping = this.detail(),
      authority = this.authority();
    if (
      !run ||
      !mapping ||
      !authority ||
      this.loading() ||
      this.uncertain() ||
      this.refreshingRun ||
      Date.now() < this.refreshNotBefore() ||
      signal.aborted
    )
      return;
    const current = () =>
      !signal.aborted &&
      this.current(authority) &&
      this.run() === run &&
      this.detail() === mapping &&
      !this.loading() &&
      !this.uncertain();
    this.refreshingRun = true;
    try {
      const refreshed = await this.request<SourceRunOutput>(
        'GET',
        '/runs/' + encodeURIComponent(run.id),
        { signal },
      );
      if (!current() || refreshed.id !== run.id || refreshed.mapping_id !== mapping.id) return;
      const items = await this.request<SourceRunItemPage>(
        'GET',
        '/runs/' + encodeURIComponent(run.id) + '/items',
        {
          signal,
          query: { limit: 25, ...(this.runItemCursor ? { cursor: this.runItemCursor } : {}) },
        },
      );
      if (!current()) return;
      const detail = await this.request<SourceMapping>(
        'GET',
        '/mappings/' + encodeURIComponent(mapping.id),
        { signal },
      );
      if (!current() || detail.id !== mapping.id) return;
      if (detail.presentation.unavailable_reason) {
        this.clearUnavailablePresentation();
        return;
      }
      if (this.replacement() && detail.revision !== this.replacement()!.mapping_revision)
        this.clearReplacement();
      this.checkReplacementItems(items);
      this.mapping.set(detail);
      this.itemRows.set(items);
      this.acceptRefresh(refreshed);
    } catch (error) {
      if (current()) {
        const status = error instanceof Error && 'status' in error ? error.status : null;
        if (status === 401 || status === 403 || status === 409) this.fail(error);
        else {
          this.refreshFailures = Math.min(this.refreshFailures + 1, 2);
          const retryAfterMs =
            error instanceof Error && 'retryAfterMs' in error ? error.retryAfterMs : undefined;
          const serverDelay =
            typeof retryAfterMs === 'number' &&
            Number.isSafeInteger(retryAfterMs) &&
            retryAfterMs >= 0
              ? retryAfterMs
              : 0;
          const retryAt = Date.now() + Math.max(15000 * 2 ** this.refreshFailures, serverDelay);
          this.refreshNotBefore.set(Number.isSafeInteger(retryAt) ? retryAt : Infinity);
          this.refreshFailure.set(
            'Status could not be refreshed. Showing the last checked status.',
          );
        }
      }
    } finally {
      this.refreshingRun = false;
    }
  }
  private resetRefresh() {
    this.refreshFailures = 0;
    this.refreshNotBefore.set(0);
    this.refreshFailure.set('');
    this.checkedAt.set(null);
  }
  private clearUnavailablePresentation() {
    this.close();
    this.capture();
    this.accessChanged.update((value) => value + 1);
    this.failure.set('Source access could not be checked. Try again.');
  }
  private acceptRefresh(run: SourceRunOutput) {
    this.selectedRun.set(run);
    this.runRows.update((page) => ({
      ...page,
      items: page.items.map((row) => (row.id === run.id ? run : row)),
    }));
    this.resetRefresh();
    this.checkedAt.set(Date.now());
  }
  async runCommand(action: 'cancel' | 'retry') {
    const run = this.run(),
      mapping = this.detail();
    if (
      !run ||
      !mapping ||
      !run[action === 'cancel' ? 'can_cancel' : 'can_retry'] ||
      this.loading() ||
      this.uncertain()
    )
      return false;
    return this.mutate({
      kind: 'control',
      mappingId: mapping.id,
      path: '/runs/' + encodeURIComponent(run.id) + '/' + action,
      body: { expected_revision: run.control_revision, operation_id: crypto.randomUUID() },
      authority: this.capture(),
    });
  }
  async loadReview(more = false) {
    const receipt = this.reviewReceipt();
    if (!receipt || this.loading()) return;
    const cursor = more ? this.review()?.next_cursor : null;
    if (more && !cursor) return;
    const authority = this.capture(),
      sequence = ++this.sequence;
    this.busy.set(true);
    this.preview.set(null);
    try {
      const result = await this.request<ReviewPage>(
        'GET',
        '/mapping-reviews/' + encodeURIComponent(receipt.policy_id) + '/items',
        { query: { limit: 25, ...(cursor ? { cursor } : {}) } },
      );
      if (!this.current(authority) || sequence !== this.sequence) return;
      if (
        !result.normalized_policy ||
        ![1, 2].includes(result.normalized_policy.schema_version) ||
        result.review_id !== receipt.policy_id ||
        result.review_digest !== receipt.review_digest ||
        result.policy_revision !== receipt.result_policy_revision
      ) {
        this.invalidateReview();
        this.failure.set('This preview has changed. Review the latest changes before starting.');
        return;
      }
      this.preview.set({
        ...result,
        items: result.items,
      });
    } catch (error) {
      if (this.current(authority) && sequence === this.sequence) {
        this.invalidateReview();
        this.fail(error);
      }
    } finally {
      if (this.current(authority) && sequence === this.sequence) this.busy.set(false);
    }
  }
  async approve() {
    if (!this.canApprove()) return false;
    const receipt = this.reviewReceipt()!;
    const upgrading =
      this.detail()?.policy.schema_version === 1 &&
      this.review()?.normalized_policy.schema_version === 2;
    const handle = this.upgrade();
    if ((upgrading || handle) && (!upgrading || !handle?.operationId || handle.renewal))
      return false;
    const authority = this.capture();
    const accepted = await this.mutate({
      kind: 'apply',
      mappingId: receipt.mapping_id,
      path: upgrading
        ? this.upgradePath(handle!) + '/apply'
        : this.detail()
          ? '/mappings/' + encodeURIComponent(receipt.mapping_id) + '/apply'
          : '/mappings',
      body: {
        expected_revision: receipt.result_policy_revision,
        review_id: receipt.policy_id,
        review_digest: receipt.review_digest,
        operation_id: crypto.randomUUID(),
      },
      authority,
    });
    if (!accepted || !this.current(authority)) return false;
    const mapping = this.detail();
    if (
      !upgrading &&
      mapping?.can_sync &&
      mapping.id === receipt.mapping_id &&
      mapping.policy_revision === receipt.result_policy_revision &&
      Date.parse(receipt.review_expires_at) > Math.max(this.clock(), Date.now())
    )
      await this.command('sync');
    return this.current(authority);
  }
  async command(action: 'sync' | 'pause' | 'resume' | 'retire') {
    const detail = this.detail();
    if (
      !detail ||
      this.loading() ||
      this.uncertain() ||
      detail.control_revision === null ||
      !detail[('can_' + action) as 'can_sync' | 'can_pause' | 'can_resume' | 'can_retire']
    )
      return false;
    return this.mutate({
      kind: 'control',
      mappingId: detail.id,
      path: '/mappings/' + encodeURIComponent(detail.id) + '/' + action,
      body: { expected_revision: detail.control_revision, operation_id: crypto.randomUUID() },
      authority: this.capture(),
    });
  }
  private approvalNotice(mapping: SourceMapping) {
    return mapping.status === 'paused'
      ? 'Processing updated. Resume the synchronization when you are ready.'
      : 'Rules approved. Start a sync when you are ready.';
  }
  async checkOperation() {
    if (this.preparationUnknown()) return this.checkPreparation();
    const pending = this.pendingOperation();
    if (!pending || this.loading() || !this.current(pending.authority)) return false;
    this.busy.set(true);
    try {
      const action = pending.kind === 'control' ? pending.path.split('/').at(-1)! : pending.kind;
      const result = await this.request<
        { kind: 'policy'; receipt: PolicyReceipt } | { kind: 'control'; receipt: ControlReceipt }
      >(
        'GET',
        (pending.mappingId ? '/mappings/' + encodeURIComponent(pending.mappingId) : '') +
          '/operations/' +
          encodeURIComponent(String(pending.body['operation_id'])),
        { query: { action }, apiVersion: pending.apiVersion ?? 2 },
      );
      if (!this.current(pending.authority)) return false;
      if (
        result.receipt.operation_id !== pending.body['operation_id'] ||
        result.receipt.action !== action ||
        (pending.kind === 'control' ? result.kind !== 'control' : result.kind !== 'policy') ||
        (result.kind === 'policy' &&
          pending.mappingId &&
          result.receipt.mapping_id !== pending.mappingId)
      )
        throw Error('Operation receipt does not match the request');
      this.pendingOperation.set(null);
      this.failure.set('');
      this.busy.set(false);
      if (pending.apiVersion === 1) {
        this.invalidateReview();
        this.selection = null;
        this.preparationOperation = null;
        this.message.set(
          'Request from the previous client was checked. Review the synchronization before starting new work.',
        );
        this.persistRecovery();
        return true;
      }
      if (pending.kind === 'review' && result.kind === 'policy') {
        this.receipt.set(result.receipt);
        await this.loadReview();
        if (
          !this.current(pending.authority) ||
          this.reviewReceipt()?.policy_id !== result.receipt.policy_id ||
          !this.review()
        )
          return false;
      } else {
        if (pending.kind === 'apply') {
          this.forgetVerification();
          this.preparationOperation = null;
          this.prepared.set(null);
          this.selection = null;
        }
        const refreshed = pending.mappingId ? await this.open(pending.mappingId) : null;
        if (
          !this.current(pending.authority) ||
          !refreshed ||
          refreshed.id !== pending.mappingId ||
          this.detail()?.id !== pending.mappingId
        )
          return false;
        this.message.set(
          pending.kind === 'apply'
            ? this.approvalNotice(refreshed)
            : 'Synchronization request accepted.',
        );
        if (result.kind === 'control' && result.receipt.run_id)
          await this.openRun(result.receipt.run_id);
      }
      this.persistRecovery();
      return true;
    } catch (error) {
      if (this.current(pending.authority)) {
        const status = error instanceof Error && 'status' in error ? error.status : null;
        if (status === 401 || status === 403) this.fail(error);
        else
          this.failure.set(
            'The request outcome is not available. Check again before starting another operation.',
          );
      }
      return false;
    } finally {
      if (this.current(pending.authority)) this.busy.set(false);
    }
  }
  private async mutate(operation: PendingOperation) {
    this.pendingOperation.set(operation);
    this.persistRecovery();
    this.busy.set(true);
    this.failure.set('');
    this.message.set('');
    try {
      const result = await this.request<PolicyReceipt | ControlReceipt>('POST', operation.path, {
        body: operation.body,
      });
      if (!this.current(operation.authority)) return false;
      if (operation.kind === 'apply') {
        const receipt = result as PolicyReceipt;
        if (
          receipt.operation_id !== operation.body['operation_id'] ||
          receipt.action !== 'apply' ||
          receipt.disposition !== 'accepted' ||
          receipt.mapping_id !== operation.mappingId ||
          receipt.policy_id !== operation.body['review_id'] ||
          receipt.review_digest !== operation.body['review_digest'] ||
          receipt.result_policy_revision !== operation.body['expected_revision']
        )
          throw Error('Operation receipt does not match the request');
      }
      this.pendingOperation.set(null);
      this.busy.set(false);
      if (operation.kind === 'review') {
        this.receipt.set(result as PolicyReceipt);
        await this.loadReview();
        return (
          this.current(operation.authority) &&
          !!this.review() &&
          this.reviewReceipt()?.policy_id === (result as PolicyReceipt).policy_id
        );
      }
      if (operation.kind === 'apply') {
        const receipt = result as PolicyReceipt;
        this.forgetVerification();
        this.invalidateReview();
        const refreshed = await this.open(receipt.mapping_id);
        if (
          !this.current(operation.authority) ||
          !refreshed ||
          refreshed.id !== receipt.mapping_id ||
          this.detail()?.id !== receipt.mapping_id
        )
          return false;
        this.message.set(this.approvalNotice(refreshed));
        this.preparationOperation = null;
        this.prepared.set(null);
        this.selection = null;
        this.persistRecovery();
        return true;
      }
      const id = operation.mappingId;
      const refreshed = id ? await this.open(id) : null;
      if (
        !this.current(operation.authority) ||
        !refreshed ||
        refreshed.id !== id ||
        this.detail()?.id !== id
      )
        return false;
      this.message.set('Synchronization request accepted.');
      this.persistRecovery();
      const runId = (result as ControlReceipt).run_id;
      if (runId) await this.openRun(runId);
      return true;
    } catch (error) {
      if (this.current(operation.authority)) {
        const status = error instanceof Error && 'status' in error ? error.status : null;
        const code = error instanceof Error && 'code' in error ? error.code : null;
        if (
          (typeof status === 'number' && status >= 400 && status < 500) ||
          code === 'SOURCE_PROCESSING_UNAVAILABLE'
        ) {
          this.pendingOperation.set(null);
          const page = this.review();
          if (
            code === 'SOURCE_PROCESSING_UNAVAILABLE' &&
            operation.kind === 'apply' &&
            page?.normalized_policy.schema_version === 2 &&
            page.review_id === operation.body['review_id']
          ) {
            this.preview.set({
              ...page,
              can_apply: false,
              processing_unavailable_reason: 'unavailable',
            });
          } else {
            this.fail(error);
          }
          this.persistRecovery();
        } else
          this.failure.set(
            operation.kind === 'apply'
              ? 'Approval result is unknown. Check the request before starting a sync.'
              : operation.path.endsWith('/sync')
                ? 'Sync start result is unknown. Check the request before trying again.'
                : 'Checking whether the request completed…',
          );
      }
      return false;
    } finally {
      if (this.current(operation.authority)) this.busy.set(false);
    }
  }
  close() {
    const capabilities = this.capabilities();
    try {
      sessionStorage.removeItem('koinon-source-recovery');
    } catch {
      /* optional storage */
    }
    this.reset();
    if (capabilities) {
      this.capture();
      this.folderCapabilities.set(capabilities);
    }
  }
  ngOnDestroy() {
    this.alive = false;
    clearInterval(this.clockTimer);
    this.reset();
  }
}

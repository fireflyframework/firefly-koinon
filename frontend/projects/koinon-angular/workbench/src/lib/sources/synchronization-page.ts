// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { DOCUMENT } from '@angular/common';
import { KoinonTableCorrespondence } from './table-correspondence';
import type { FolderRunItem, ReplacementResolutionInput } from '@fireflyframework/koinon-sdk';
import { A11yModule } from '@angular/cdk/a11y';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  EventEmitter,
  Injector,
  Input,
  Output,
  PendingTasks,
  afterNextRender,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';
import {
  KoinonClientContext,
  KoinonDatePipe,
  KoinonFacade,
  KoinonI18n,
  formatFileSize,
  KoinonTextPipe,
  registerKoinonSpanish,
  type FolderPageState,
} from '@fireflyframework/koinon-angular/workbench/core';
import { KoinonFolderTree } from '@fireflyframework/koinon-angular/workbench/panels';
import type { CatalogEntry } from '@fireflyframework/koinon-sdk';
import { KoinonSourceAccounts } from './source-accounts';
import { KoinonSourceMappings } from './source-mappings';
import { KoinonSourceBrowser, type SourceSelection } from './source-browser';
import { SOURCE_SPANISH } from './source-spanish';
import { providerName } from './source-presentation';
import type { SourceConnection } from './source-contracts';
import type {
  Destination,
  MappingPolicy,
  MappingPresentation,
  SourceMapping,
  SourceSchedule,
} from './mapping-contracts';
import { policyFormats } from './mapping-contracts';
registerKoinonSpanish(SOURCE_SPANISH);
const capacityMessages = [
  {
    code: 'BULK_RETAINED_ITEM_LIMIT',
    guidance: 'Ask an administrator to review the retained item limit.',
    usage: 'Retained files: {used} of {limit}.',
  },
  {
    code: 'BULK_HISTORY_LIMIT',
    guidance: 'Batch history is full. Ask an administrator to review the recorded batches.',
    usage: 'Batch history slots used: {used} of {limit}.',
  },
  {
    code: 'BULK_BATCH_LIMIT',
    guidance: 'Wait for active imports to finish before more files can be imported.',
    usage: 'Active batches: {used} of {limit}.',
  },
  {
    code: 'BULK_QUOTA_EXCEEDED',
    guidance:
      'This import would exceed the storage limit. Ask an administrator to review storage capacity.',
    usage: 'Storage used: {used} of {limit} bytes.',
  },
];
type Screen = 'list' | 'detail' | 'content' | 'structure' | 'updates' | 'review';
interface SynchronizationDraft {
  authority: string;
  screen: Screen;
  mappingId: string | null;
  selection: { driveId: string; rootId: string; excludedIds: string[] } | null;
  inputs: {
    connectionId: string;
    destination: Destination | null;
    mode: 'document' | 'dataset';
    upgradeProcessing?: boolean;
    hierarchy: 'preserve' | 'flatten';
    recursive: boolean;
    formats: string[];
    removal: 'retire' | 'pause_for_review';
    scheduleKind: 'manual' | 'interval' | 'daily' | 'weekly';
    intervalMinutes: number;
    timezone: string;
    localTime: string;
    weekdays: number[];
  };
}
@Component({
  selector: 'ffk-synchronization-page',
  imports: [
    KoinonTableCorrespondence,
    A11yModule,
    KoinonTextPipe,
    KoinonDatePipe,
    KoinonFolderTree,
    KoinonSourceBrowser,
  ],
  providers: [KoinonSourceAccounts, KoinonSourceMappings],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './synchronization-page.html',
  styleUrls: ['./source-controls.scss', './synchronization-page.scss'],
})
export class KoinonSynchronizationPage {
  readonly f = inject(KoinonFacade);
  private readonly i18n = inject(KoinonI18n);
  readonly accounts = inject(KoinonSourceAccounts);
  readonly state = inject(KoinonSourceMappings);
  private readonly clients = inject(KoinonClientContext);
  private readonly tasks = inject(PendingTasks);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly document = inject(DOCUMENT);
  private readonly visible = signal(this.document.visibilityState === 'visible');
  @Output() libraryRequested = new EventEmitter<void>();
  @Input() canOpenModelAssignments = false;
  @Output() modelAssignmentsRequested = new EventEmitter<void>();
  @Input() returnDraft: SynchronizationDraft | null = null;
  @Output() accountsRequested = new EventEmitter<void>();
  @Output() setupAccountsRequested = new EventEmitter<SynchronizationDraft>();
  @Output() returnDraftConsumed = new EventEmitter<void>();
  private restoredDraft: SynchronizationDraft | null = null;
  private readonly pendingSelection = signal<SynchronizationDraft['selection']>(null);
  readonly sourceRecheck = signal(false);
  readonly missingModelMessage = computed(() => {
    const review = this.state.review();
    if (review?.processing_unavailable_reason !== 'not_configured') return '';
    const roles = review.missing_processing_roles;
    const documents = roles?.includes('documents.embedding');
    const tables = roles?.includes('structured.embedding');
    if (documents && tables)
      return 'This workspace needs embedding models for documents and tables before synchronization can start.';
    if (documents)
      return 'This workspace needs an embedding model for documents before synchronization can start.';
    if (tables)
      return 'This workspace needs an embedding model for tables before synchronization can start.';
    return '';
  });
  readonly summaryOpen =
    inject(DOCUMENT).defaultView?.matchMedia?.('(min-width: 761px)').matches ?? true;
  readonly screen = signal<Screen>('list');
  readonly editingId = signal<string | null>(null);
  readonly retainedPolicy = signal<MappingPolicy | null>(null);
  readonly legacyFile = signal(false);
  readonly retainedPresentation = signal<MappingPresentation | null>(null);
  readonly source = signal<SourceSelection | null>(null);
  readonly connectionId = signal('');
  readonly mode = signal<'document' | 'dataset'>('document');
  readonly hierarchy = signal<'preserve' | 'flatten'>('preserve');
  readonly recursive = signal(true);
  readonly formats = signal<string[]>([]);
  readonly destination = signal<Destination | null>(null);
  readonly destinationName = signal('');
  readonly destinations = signal<CatalogEntry[]>([]);
  readonly removal = signal<'retire' | 'pause_for_review'>('pause_for_review');
  readonly scheduleKind = signal<'manual' | 'interval' | 'daily' | 'weekly'>('manual');
  readonly intervalMinutes = signal(15);
  readonly timezone = signal(Intl.DateTimeFormat().resolvedOptions().timeZone);
  readonly localTime = signal('09:00');
  readonly weekdays = signal<number[]>([1]);
  readonly validation = signal('');
  readonly creating = signal(false);
  readonly createdFolder = signal<CatalogEntry | null>(null);
  folderName = '';
  private confirmationTrigger?: HTMLElement;
  private tableReviewTrigger?: HTMLElement;
  readonly confirmation = signal<
    'pause' | 'retire' | 'abandon' | 'cancel' | 'cancel-verification' | null
  >(null);
  readonly account = computed(
    () => this.accounts.page().items.find((row) => row.id === this.connectionId()) ?? null,
  );
  accountLabel(account: SourceConnection) {
    const identity = account.display_address_verified ? account.display_address : null;
    return [providerName(account.provider), account.display_name, identity]
      .filter(Boolean)
      .join(' · ');
  }
  readonly policyFormats = policyFormats;
  readonly legacy = computed(() => this.retainedPolicy()?.schema_version === 1);
  readonly upgrading = computed(
    () =>
      this.state.detail()?.policy.schema_version === 1 &&
      (this.retainedPolicy()?.schema_version === 2 ||
        this.state.review()?.normalized_policy.schema_version === 2),
  );
  canUpgrade(mapping: SourceMapping) {
    return (
      mapping.status === 'paused' &&
      mapping.policy.schema_version === 1 &&
      mapping.compatibility === 'legacy_single_mode' &&
      !!mapping.presentation.source_root &&
      !mapping.presentation.unavailable_reason &&
      this.state.canReviewFolder()
    );
  }
  private upgradePolicy(mapping: SourceMapping): MappingPolicy | null {
    const routes = this.state.capabilities()?.folder_processing;
    if (!this.canUpgrade(mapping) || mapping.policy.schema_version !== 1 || !routes) return null;
    const current = mapping.policy;
    return {
      connection_id: current.connection_id,
      drive_id: current.drive_id,
      root_id: current.root_id,
      destination: current.destination,
      recursive: current.recursive,
      hierarchy: current.hierarchy,
      excluded_ids: [...current.excluded_ids],
      removal_policy: current.removal_policy,
      schedule: current.schedule,
      schema_version: 2,
      source_kind: 'folder',
      processing_policy: {
        kind: 'by_file_type',
        routing_revision: routes.routing_revision,
        included_formats: routes.routes.map((route) => route.format),
      },
    };
  }
  readonly availableFormats = computed(() =>
    this.legacy()
      ? (this.accounts.capabilities()?.formats.filter((format) => format.mode === this.mode()) ??
        [])
      : (this.state.capabilities()?.folder_processing?.routes.map((route) => ({
          extension: route.format,
          mode: route.mode,
        })) ?? []),
  );
  processingLabel(policy?: MappingPolicy | null) {
    return policy?.schema_version === 1
      ? policy.mode === 'document'
        ? 'Legacy document synchronization'
        : 'Legacy table synchronization'
      : 'Automatic processing by file type';
  }
  readonly steps = [
    { screen: 'content', label: 'Content' },
    { screen: 'structure', label: 'Structure' },
    { screen: 'updates', label: 'Updates' },
    { screen: 'review', label: 'Review' },
  ] as const;
  readonly days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
  readonly stepNumber = computed(
    () => this.steps.findIndex((step) => step.screen === this.screen()) + 1,
  );
  private readonly draftIdentity = signal('');
  private readonly draftContext = signal<ReturnType<KoinonFacade['context']>>(null);
  readonly authorized = computed(
    () =>
      this.draftIdentity() === this.state.identity() &&
      this.draftContext() === this.f.context() &&
      !this.f.authRequired(),
  );
  private loadedIdentity = '';
  private loadedContext: ReturnType<KoinonFacade['context']> = null;
  constructor() {
    const visibilityChanged = () => this.visible.set(this.document.visibilityState === 'visible');
    this.document.addEventListener('visibilitychange', visibilityChanged);
    inject(DestroyRef).onDestroy(() =>
      this.document.removeEventListener('visibilitychange', visibilityChanged),
    );
    effect((onCleanup) => {
      const run = this.state.run();
      if (
        !this.visible() ||
        !this.authorized() ||
        this.screen() !== 'detail' ||
        this.state.uncertain() ||
        !run ||
        !['queued', 'running', 'reconciling'].includes(run.status)
      )
        return;
      const controller = new AbortController();
      // The state enforces the retry deadline; short ticks never overflow a long Retry-After.
      const timer = setInterval(() => {
        void this.state.refreshRun(controller.signal);
      }, 15000);
      onCleanup(() => {
        clearInterval(timer);
        controller.abort();
      });
    });
    effect((onCleanup) => {
      const status = this.state.verification();
      if (
        !this.visible() ||
        !this.authorized() ||
        this.screen() !== 'review' ||
        this.state.upgrade()?.renewal ||
        this.state.review() ||
        this.state.verificationItems() ||
        (status?.state !== 'enumerating' && status?.state !== 'verifying')
      )
        return;
      const delay = Math.max(15000, (status.retry_after ?? 0) * 1000);
      // A long server retry deadline leaves the manual check available without overflowing a browser timer.
      if (delay > 2147483647) return;
      const timer = setInterval(() => void this.state.verificationRequest('status'), delay);
      onCleanup(() => clearInterval(timer));
    });
    effect(() => {
      this.state.identity();
      this.f.context();
      this.state.accessChanged();
      this.resetDraft();
      this.screen.set('list');
      const identity = this.state.identity(),
        context = this.f.context();
      if (
        !this.f.authRequired() &&
        (identity !== this.loadedIdentity || context !== this.loadedContext)
      ) {
        this.loadedIdentity = identity;
        this.loadedContext = context;
        untracked(() => this.reload());
      }
    });
  }
  tableChangeCount(resolution: ReplacementResolutionInput, kind: 'retain' | 'add') {
    return resolution.replacements.filter((member) =>
      kind === 'retain' ? member.previous_table_id !== null : member.previous_table_id === null,
    ).length;
  }
  reviewTables(item: FolderRunItem, event: Event) {
    this.tableReviewTrigger = event.currentTarget as HTMLElement;
    this.tasks.run(async () => {
      if (await this.state.reviewTables(item))
        afterNextRender(
          () =>
            this.host.nativeElement.querySelector<HTMLElement>('#table-review-heading')?.focus(),
          { injector: this.injector },
        );
    });
  }
  reviewReplacement(resolution: ReplacementResolutionInput) {
    this.tasks.run(async () => {
      if (await this.state.reviewReplacement(resolution)) {
        this.editingId.set(this.state.detail()?.id ?? null);
        this.show('review');
      }
    });
  }
  cancelTableReview() {
    this.state.clearReplacement();
    afterNextRender(() => this.tableReviewTrigger?.focus(), { injector: this.injector });
  }
  returnToTables() {
    this.state.invalidateReview();
    this.state.clearReplacement();
    this.show('detail');
  }
  reload() {
    this.tasks.run(async () => {
      await Promise.all([
        this.accounts.load(),
        this.accounts.loadCapabilities(),
        this.state.loadCapabilities(),
      ]);
      if (this.accounts.capabilities()?.synchronization_available) {
        await this.state.load();
        const restoredMapping = await this.state.restoreRecovery();
        this.restorePreparedInputs(restoredMapping);
        if (
          this.state.upgrade() ||
          this.state.preparation() ||
          this.state.preparationUncertain() ||
          this.state.review()
        )
          this.show('review');
        else if (this.state.detail()) this.show('detail');
        await this.restoreReturnDraft(restoredMapping);
      }
    });
  }
  private restorePreparedInputs(restoredMapping: SourceMapping | null) {
    const policy = this.state.preparedPolicy();
    if (policy) {
      if (restoredMapping) {
        this.editingId.set(restoredMapping.id);
        this.legacyFile.set(restoredMapping.compatibility === 'legacy_file');
        this.retainedPolicy.set(policy);
        this.retainedPresentation.set(restoredMapping.presentation);
        if (policy.destination.parent_id === restoredMapping.policy.destination.parent_id) {
          this.destinationName.set(
            restoredMapping.presentation.destination?.segments
              .map((segment) => segment.name)
              .join(' / ') ?? '',
          );
        }
      }
      this.connectionId.set(policy.connection_id);
      if (policy.schema_version === 1) this.mode.set(policy.mode);
      this.hierarchy.set(policy.hierarchy);
      this.recursive.set(policy.recursive);
      this.formats.set([...policyFormats(policy)]);
      this.removal.set(policy.removal_policy);
      this.destination.set(policy.destination);
      this.scheduleKind.set(
        policy.schedule.kind === 'calendar'
          ? policy.schedule.weekdays.length === 7
            ? 'daily'
            : 'weekly'
          : policy.schedule.kind,
      );
      if (policy.schedule.kind === 'interval')
        this.intervalMinutes.set(policy.schedule.seconds / 60);
      if (policy.schedule.kind === 'calendar') {
        this.timezone.set(policy.schedule.timezone);
        this.localTime.set(policy.schedule.time);
        this.weekdays.set([...policy.schedule.weekdays]);
      }
    }
  }
  private resetDraft() {
    this.draftIdentity.set(this.state.identity());
    this.draftContext.set(this.f.context());
    this.source.set(null);
    this.pendingSelection.set(null);
    this.sourceRecheck.set(false);
    this.editingId.set(null);
    this.retainedPolicy.set(null);
    this.legacyFile.set(false);
    this.retainedPresentation.set(null);
    this.connectionId.set('');
    this.destination.set(null);
    this.destinationName.set('');
    this.destinations.set([]);
    this.formats.set([]);
    this.recursive.set(true);
    this.mode.set('document');
    this.hierarchy.set('preserve');
    this.removal.set('pause_for_review');
    this.scheduleKind.set('manual');
    this.validation.set('');
    this.confirmation.set(null);
    this.folderName = '';
    this.createdFolder.set(null);
    this.creating.set(false);
  }
  begin() {
    if (
      !this.accounts.capabilities()?.synchronization_available ||
      !this.state.canReviewFolder() ||
      this.state.loading() ||
      this.state.uncertain()
    )
      return;
    this.state.close();
    this.resetDraft();
    this.formats.set(this.availableFormats().map((item) => item.extension));
    this.show('content');
  }
  show(screen: Screen) {
    this.screen.set(screen);
    this.validation.set('');
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>('h1')?.focus(), {
      injector: this.injector,
    });
  }
  chooseAccount(id: string) {
    if (this.editingId()) return;
    this.connectionId.set(id);
    this.source.set(null);
    this.retainedPolicy.set(null);
    this.retainedPresentation.set(null);
    this.changed();
  }
  chooseSource(value: SourceSelection | null) {
    if (value && value.root.kind !== 'folder') return;
    this.source.set(value);
    if (value) {
      this.pendingSelection.set(null);
      this.sourceRecheck.set(false);
    }
    this.changed();
  }
  changed() {
    this.state.selectionChanged();
    this.validation.set('');
  }
  setMode(mode: 'document' | 'dataset') {
    if (this.editingId()) return;
    this.mode.set(mode);
    this.formats.set(this.availableFormats().map((item) => item.extension));
    this.changed();
  }
  toggleFormat(value: string, checked: boolean) {
    this.formats.update((rows) =>
      checked ? [...new Set([...rows, value])] : rows.filter((row) => row !== value),
    );
    this.changed();
  }
  toggleDay(day: number, checked: boolean) {
    this.weekdays.update((days) =>
      checked ? [...new Set([...days, day])].sort() : days.filter((value) => value !== day),
    );
    this.changed();
  }
  next() {
    if (this.screen() === 'content') {
      if (
        (!this.source() && !this.retainedPolicy()) ||
        !this.account() ||
        this.account()?.status !== 'connected' ||
        !this.formats().length
      ) {
        this.invalid('Choose a source and at least one supported file format.');
        return;
      }
      this.show('structure');
    } else if (this.screen() === 'structure') {
      if (!this.destination()) {
        this.invalid('Choose a writable destination folder.');
        return;
      }
      this.show('updates');
    }
  }
  back() {
    if (
      this.screen() === 'review' &&
      this.state.review()?.normalized_policy.replacement_resolutions?.length
    ) {
      this.returnToTables();
      return;
    }
    const index = this.stepNumber();
    if (index > 1) this.show(this.steps[index - 2].screen);
    else if (this.editingId()) this.cancelEdit();
    else this.show('list');
  }
  private invalid(message: string) {
    this.validation.set(message);
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLElement>('[role=alert]')?.focus(),
      { injector: this.injector },
    );
  }
  private schedule(): SourceSchedule | null {
    if (this.scheduleKind() === 'manual') return { kind: 'manual' };
    if (this.scheduleKind() === 'interval') {
      const seconds = this.intervalMinutes() * 60,
        bounds = this.accounts.capabilities()?.schedule;
      if (
        !bounds ||
        !Number.isInteger(seconds) ||
        seconds < bounds.min_interval_seconds ||
        seconds > bounds.max_interval_seconds
      ) {
        this.invalid('Choose an interval within the supported limits.');
        return null;
      }
      return { kind: 'interval', seconds };
    }
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(this.localTime())) {
      this.invalid('Choose a valid local time.');
      return null;
    }
    try {
      new Intl.DateTimeFormat('en', { timeZone: this.timezone() }).format();
    } catch {
      this.invalid('Choose a valid IANA timezone.');
      return null;
    }
    const weekdays = this.scheduleKind() === 'daily' ? [1, 2, 3, 4, 5, 6, 7] : this.weekdays();
    if (!weekdays.length) {
      this.invalid('Choose at least one weekday.');
      return null;
    }
    return {
      kind: 'calendar',
      timezone: this.timezone(),
      time: this.localTime(),
      weekdays: [...weekdays],
    };
  }
  private policy(): MappingPolicy | null {
    const source = this.source(),
      retained = this.retainedPolicy(),
      destination = this.destination(),
      schedule = this.schedule();
    if ((!source && !retained) || !destination || !schedule || !this.authorized()) return null;
    const selection = {
      connection_id: this.connectionId(),
      drive_id: source?.driveId ?? retained!.drive_id,
      root_id: source?.root.item_id ?? retained!.root_id,
      destination,
      recursive: this.legacyFile() ? false : this.recursive(),
      hierarchy: this.hierarchy(),
      excluded_ids: source
        ? source.root.kind === 'file'
          ? []
          : source.excluded.map((item) => item.item_id)
        : [...retained!.excluded_ids],
      schedule,
      removal_policy: this.removal(),
    };
    if (retained?.schema_version === 1)
      return { ...selection, schema_version: 1, mode: retained.mode, formats: this.formats() };
    const routing = this.state.capabilities()?.folder_processing;
    if (!routing || !this.state.canReviewFolder()) {
      this.invalid('Folder synchronization is not available. Contact your administrator.');
      return null;
    }
    return {
      ...selection,
      schema_version: 2,
      source_kind: 'folder',
      processing_policy: {
        kind: 'by_file_type',
        routing_revision: routing.routing_revision,
        included_formats: [...this.formats()],
      },
    };
  }
  prepareReview() {
    const policy = this.policy();
    if (!policy) return;
    this.tasks.run(async () => {
      this.show('review');
      if (await this.state.beginPreparation(policy)) await this.continuePreparation();
    });
  }
  resumePreparation() {
    this.tasks.run(() => this.continuePreparation());
  }
  private async continuePreparation() {
    const generation = this.state.generationVersion();
    while (
      this.screen() === 'review' &&
      this.state.canResumePreparation() &&
      generation === this.state.generationVersion()
    ) {
      if (!(await this.state.resumePreparation())) break;
    }
  }
  private focusVerification() {
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLElement>('#verification-heading')?.focus(),
      { injector: this.injector },
    );
  }
  startVerification() {
    this.tasks.run(async () => {
      if (await this.state.startVerification()) this.focusVerification();
    });
  }
  checkVerification() {
    this.tasks.run(() =>
      this.state.verificationRequest(this.state.upgrade()?.operationId ? 'status' : 'start'),
    );
  }
  renewVerification() {
    this.tasks.run(async () => {
      if (await this.state.verificationRequest('renew')) this.focusVerification();
    });
  }
  finishVerification() {
    this.tasks.run(async () => {
      if (await this.state.finishVerification()) {
        this.show('detail');
        await this.state.loadRuns();
      }
    });
  }
  prepareVerificationAgain() {
    this.tasks.run(async () => {
      if (await this.state.prepareVerificationAgain()) await this.continuePreparation();
    });
  }
  verificationItemLabel(state: string) {
    const labels: Record<string, string> = {
      pending: 'Waiting to verify',
      checking: 'Checking file',
      retrying: 'Waiting to retry',
      verified: 'Verified',
      stopped: 'Stopped',
      access_required: 'Access required',
      needs_review: 'Needs review',
      expired: 'Expired',
      canceled: 'Canceled',
    };
    return labels[state] ?? 'Status unavailable';
  }
  verificationLabel(state: string) {
    const labels: Record<string, string> = {
      enumerating: 'Finding existing imports…',
      verifying: 'Verifying existing imports…',
      ready: 'Verification complete. Review the proposed changes.',
      needs_review:
        'The existing imports have changed or need attention. Check the imported files before preparing again.',
      access_required:
        'Access to existing imports is required. Restore access before preparing again.',
      canceled: 'Verification canceled. The synchronization is paused.',
      expired: 'Verification expired. Prepare the folder again.',
      applied: 'Processing updated. Resume the synchronization when you are ready.',
    };
    return labels[state] ?? 'Check verification';
  }
  reviewPreparation() {
    this.tasks.run(() => this.state.reviewPreparation());
  }
  checkPreparation() {
    this.tasks.run(() => this.state.checkPreparation());
  }
  confirmChange() {
    const action = this.confirmation();
    this.confirmation.set(null);
    if (action === 'cancel-verification')
      this.tasks.run(async () => {
        if (await this.state.verificationRequest('cancel')) this.focusVerification();
      });
    else if (action === 'abandon') this.tasks.run(() => this.state.abandonPreparation());
    else if (action === 'cancel') this.tasks.run(() => this.state.runCommand('cancel'));
    else if (action) this.command(action);
  }
  phaseLabel(state: string) {
    const labels: Record<string, string> = {
      reviewed: 'Awaiting approval',
      active: 'Active',
      paused: 'Paused',
      scanning: 'Finding selected content…',
      verifying: 'Verifying selected content…',
      checking_changes: 'Checking for changes…',
      complete: 'Preparation complete',
      blocked: 'Preparation needs attention',
      stale: 'The selection changed. Prepare it again.',
      cleaning: 'Cleaning preparation…',
      abandoned: 'Preparation abandoned',
      expired: 'Preparation expired',
      queued: 'Queued',
      running: 'Running',
      reconciling: 'Checking the result',
      reconnect_required: 'Reconnect required',
      succeeded: 'Completed',
      partial: 'Completed with issues',
      failed: 'Failed',
      cancelled: 'Cancelled',
      observed: 'Discovered',
      downloading: 'Downloading',
      processing: 'Processing',
      synchronized: 'Synchronized',
      searchable: 'Searchable',
      skipped: 'Skipped',
      conflict: 'Needs attention',
      retired: 'Retired',
      indeterminate: 'Checking the result',
    };
    return labels[state] ?? 'Needs attention';
  }
  preparationReason(reason: string | null | undefined) {
    const reasons: Record<string, string> = {
      SOURCE_NAME_COLLISION: 'Source files resolve to the same destination path.',
      SOURCE_DESTINATION_COLLISION: 'An item already exists at this destination path.',
      SOURCE_LOCAL_EDIT: 'Local changes were found. Koinon will keep them.',
      SOURCE_CHANGED: 'The selection changed. Prepare it again.',
      SOURCE_AUTHORITY_CHANGED: 'Access changed. Check your account and try again.',
      SOURCE_SCAN_LIMIT_EXCEEDED: this.editingId()
        ? 'This selection exceeds the preparation limit. Ask an administrator to review the limit.'
        : 'This folder exceeds the preparation limit. Choose a smaller subfolder.',
      SOURCE_VALIDATION_CAPACITY:
        'Preparation capacity is full. Check your existing preparation before trying again.',
      SOURCE_UNAVAILABLE: 'Source access could not be checked. Try again.',
      SOURCE_VALIDATION_REFRESH_REQUIRED: 'The selection changed. Prepare it again.',
      SOURCE_INVALID_SELECTION: this.editingId()
        ? 'Check that your connected account can still access the original source.'
        : 'Choose a source folder your connected account can access.',
    };
    return reasons[reason ?? ''] ?? '';
  }
  capacityMessage(counters: Record<string, number> | undefined) {
    if (!counters) return '';
    const capacity = capacityMessages.find(({ code }) => counters[code] > 0);
    if (!capacity) return '';
    const message = this.i18n.text(capacity.guidance);
    const used = counters['capacity_used'],
      limit = counters['capacity_limit'];
    if (!Number.isSafeInteger(used) || !Number.isSafeInteger(limit)) return message;
    const usage = this.i18n.text(capacity.usage);
    return (
      message +
      ' ' +
      usage.replace('{used}', this.i18n.value(used)).replace('{limit}', this.i18n.value(limit))
    );
  }
  itemReason(code: string | null | undefined) {
    const reasons: Record<string, string> = {
      SOURCE_FORMAT_UNSUPPORTED: 'This file format is not supported.',
      SOURCE_FORMAT_UNSELECTED: 'This file format is not included in the accepted rules.',
      SOURCE_PARSER_UNAVAILABLE: 'Processing is not available for this file format.',
      SOURCE_DOWNLOAD_DENIED: 'Access to this source file could not be verified.',
      SOURCE_NAME_UNSUPPORTED: 'This file name cannot be imported.',
      SOURCE_HIERARCHY_FLATTENED: 'The folder structure is flattened by the accepted rules.',
      SOURCE_LOCAL_CONFLICT: 'Local changes were preserved. Review this item before replacing it.',
      SOURCE_MEMBER_REVIEW_REQUIRED: 'Review table correspondence before replacing this dataset.',
      SOURCE_PROCESSING_KIND_CHANGED:
        'The file type changed. Automatic conversion is not supported.',
      SOURCE_METADATA_PENDING: 'Waiting for processing information. Check the result again.',
      SOURCE_PROCESSING_FAILED: 'Processing failed. Retry eligible items when available.',
      SOURCE_NO_TABLES:
        'No tables were recognized. Check headers and table layout; Excel needs at least two populated header cells.',
      SOURCE_NATIVE_OUTCOME_UNRESOLVED:
        'The previous result is still being checked. Do not start another import.',
      SOURCE_ITEM_FAILED: 'This item could not be imported. Check its status before retrying.',
    };
    return (
      reasons[code ?? ''] ??
      (code ? 'This item needs attention. Check its status before retrying.' : '')
    );
  }
  approve() {
    const generation = this.state.generationVersion(),
      mappingId = this.state.reviewReceipt()?.mapping_id;
    if (!mappingId) return;
    const identity = this.state.identity(),
      context = this.f.context();
    this.tasks.run(async () => {
      const accepted = await this.state.approve();
      if (
        !accepted ||
        generation !== this.state.generationVersion() ||
        this.state.detail()?.id !== mappingId ||
        identity !== this.state.identity() ||
        context !== this.f.context()
      )
        return;
      this.show('detail');
      await this.state.loadRuns();
    });
  }
  checkRequest() {
    this.tasks.run(async () => {
      if (!(await this.state.checkOperation())) return;
      if (this.state.review() || this.state.preparation()) this.show('review');
      else if (this.state.detail()) this.show('detail');
    });
  }
  open(id: string) {
    this.tasks.run(async () => {
      if (await this.state.open(id)) {
        const restored = await this.state.restoreRecovery(id);
        if (restored && this.state.upgrade()) {
          this.restorePreparedInputs(restored);
          this.show('review');
          return;
        }
        this.show('detail');
        await this.state.loadRuns();
      }
    });
  }
  openAccounts() {
    if (!this.authorized() || this.state.loading()) return;
    const source = this.source(),
      retained = this.retainedPolicy();
    this.setupAccountsRequested.emit({
      authority: this.state.identity(),
      screen: this.screen(),
      mappingId: this.editingId() ?? this.state.detail()?.id ?? null,
      selection: source
        ? {
            driveId: source.driveId,
            rootId: source.root.item_id,
            excludedIds: source.excluded.map((item) => item.item_id),
          }
        : retained
          ? {
              driveId: retained.drive_id,
              rootId: retained.root_id,
              excludedIds: [...retained.excluded_ids],
            }
          : this.pendingSelection(),
      inputs: this.draftInputs(),
    });
    this.accountsRequested.emit();
  }
  private draftInputs(): SynchronizationDraft['inputs'] {
    return {
      connectionId: this.connectionId(),
      destination: this.destination() ? { ...this.destination()! } : null,
      mode: this.mode(),
      upgradeProcessing: this.upgrading(),
      hierarchy: this.hierarchy(),
      recursive: this.recursive(),
      formats: [...this.formats()],
      removal: this.removal(),
      scheduleKind: this.scheduleKind(),
      intervalMinutes: this.intervalMinutes(),
      timezone: this.timezone(),
      localTime: this.localTime(),
      weekdays: [...this.weekdays()],
    };
  }
  private async restoreReturnDraft(restoredMapping?: SourceMapping | null) {
    const draft = this.returnDraft;
    if (
      !draft ||
      draft === this.restoredDraft ||
      draft.authority !== this.state.identity() ||
      this.f.authRequired()
    )
      return;
    this.restoredDraft = draft;
    this.returnDraftConsumed.emit();
    if (this.state.uncertain()) return;
    const resumeReview =
      draft.screen === 'review' &&
      !!(this.state.upgrade() || this.state.preparation() || this.state.review());
    const inputs = resumeReview ? this.draftInputs() : draft.inputs;
    const preparedPolicy = resumeReview ? this.state.preparedPolicy() : null;
    const context = this.f.context();
    this.resetDraft();
    const current = () =>
      draft.authority === this.state.identity() &&
      context === this.f.context() &&
      !this.f.authRequired();
    if (draft.screen === 'list') {
      this.show('list');
      return;
    }
    let mapping = null;
    if (draft.mappingId) {
      mapping =
        resumeReview && restoredMapping?.id === draft.mappingId
          ? restoredMapping
          : await this.state.open(draft.mappingId);
      if (!current() || !mapping) return;
      if (draft.screen === 'detail') {
        this.show('detail');
        await this.state.loadRuns();
        return;
      }
      this.editingId.set(mapping.id);
      this.legacyFile.set(mapping.compatibility === 'legacy_file');
      const draftPolicy = inputs.upgradeProcessing ? this.upgradePolicy(mapping) : mapping.policy;
      if (!draftPolicy) {
        this.show('detail');
        return;
      }
      this.retainedPolicy.set({
        ...structuredClone(draftPolicy),
        excluded_ids: [...(preparedPolicy?.excluded_ids ?? mapping.policy.excluded_ids)],
      });
      this.retainedPresentation.set(mapping.presentation);
    }
    if (!current()) return;
    this.connectionId.set(mapping?.policy.connection_id ?? inputs.connectionId);
    this.mode.set(mapping?.policy.schema_version === 1 ? mapping.policy.mode : inputs.mode);
    this.hierarchy.set(inputs.hierarchy);
    this.recursive.set(inputs.recursive);
    this.formats.set([...inputs.formats]);
    this.removal.set(inputs.removal);
    this.scheduleKind.set(inputs.scheduleKind);
    this.intervalMinutes.set(inputs.intervalMinutes);
    this.timezone.set(inputs.timezone);
    this.localTime.set(inputs.localTime);
    this.weekdays.set([...inputs.weekdays]);
    this.pendingSelection.set(draft.selection ? structuredClone(draft.selection) : null);
    if (inputs.destination) {
      try {
        const entry = await this.clients
          .get()
          .catalog.read(this.f.tenantId(), inputs.destination.parent_id, {});
        if (!current()) return;
        if (
          this.canSelect(entry) &&
          entry.workspace_id === inputs.destination.workspace_id &&
          entry.project_id === inputs.destination.project_id
        ) {
          this.destination.set({ ...inputs.destination });
          this.destinationName.set(entry.name);
        }
      } catch (error) {
        if (current() && error instanceof Error && 'status' in error && error.status === 401)
          this.f.authRequired.set(true);
        if (!current()) return;
      }
    }
    if (!current()) return;
    this.sourceRecheck.set(!mapping && !!draft.selection);
    this.show(resumeReview ? 'review' : 'content');
  }
  edit(upgradeProcessing = false) {
    const current = this.state.detail();
    if (!current || this.state.loading() || this.state.uncertain()) return;
    const identity = this.state.identity(),
      context = this.f.context();
    this.resetDraft();
    this.tasks.run(async () => {
      const fresh = await this.state.open(current.id);
      if (
        !fresh ||
        fresh.id !== current.id ||
        identity !== this.state.identity() ||
        context !== this.f.context()
      )
        return;
      this.editingId.set(fresh.id);
      const policy = upgradeProcessing ? this.upgradePolicy(fresh) : fresh.policy;
      if (!policy) {
        this.show('detail');
        return;
      }
      this.legacyFile.set(fresh.compatibility === 'legacy_file');
      this.retainedPolicy.set(structuredClone(policy));
      this.retainedPresentation.set(fresh.presentation);
      this.destination.set({ ...fresh.policy.destination });
      this.destinationName.set(
        fresh.presentation.destination?.segments.map((segment) => segment.name).join(' / ') ?? '',
      );
      this.connectionId.set(fresh.policy.connection_id);
      if (fresh.policy.schema_version === 1) this.mode.set(fresh.policy.mode);
      this.hierarchy.set(fresh.policy.hierarchy);
      this.recursive.set(fresh.policy.recursive);
      this.formats.set([...policyFormats(policy)]);
      this.removal.set(fresh.policy.removal_policy);
      const schedule = fresh.policy.schedule;
      this.scheduleKind.set(
        schedule.kind === 'calendar'
          ? schedule.weekdays.length === 7
            ? 'daily'
            : 'weekly'
          : schedule.kind,
      );
      if (schedule.kind === 'interval') this.intervalMinutes.set(schedule.seconds / 60);
      if (schedule.kind === 'calendar') {
        this.timezone.set(schedule.timezone);
        this.localTime.set(schedule.time);
        this.weekdays.set([...schedule.weekdays]);
      }
      this.show('content');
    });
  }
  cancelEdit() {
    if (!this.editingId() || !this.state.leaveSetup()) return;
    this.resetDraft();
    this.show('detail');
  }
  confirm(action: 'pause' | 'retire' | 'abandon' | 'cancel' | 'cancel-verification', event: Event) {
    this.confirmationTrigger = event.currentTarget as HTMLElement;
    this.confirmation.set(action);
  }
  cancelConfirmation(event?: Event) {
    event?.preventDefault();
    event?.stopPropagation();
    this.confirmation.set(null);
    this.confirmationTrigger?.focus();
  }
  command(action: 'sync' | 'pause' | 'resume' | 'retire') {
    this.confirmation.set(null);
    this.tasks.run(() => this.state.command(action));
  }
  readonly canSelect = (entry: CatalogEntry) => {
    const permissions = new Set([
      ...this.f.tenantPermissions(),
      ...(this.f.context()?.workspace_permissions?.[entry.workspace_id ?? ''] ?? []),
    ]);
    return (
      ['collection', 'corpus'].includes(entry.kind) &&
      entry.status !== 'archived' &&
      !!entry.workspace_id &&
      !!entry.project_id &&
      permissions.has('catalog:write') &&
      permissions.has('ingest:write')
    );
  };
  readonly loadChildren = async (parentId: string, page = 1): Promise<FolderPageState | null> => {
    const identity = this.state.identity(),
      context = this.f.context(),
      parent = this.destinations().find((entry) => entry.id === parentId);
    let result;
    try {
      result = await this.clients.get().catalog.list(this.f.tenantId(), {
        parent_id: parentId || undefined,
        kind: parentId ? undefined : 'workspace',
        view: 'library',
        page,
        page_size: 50,
        ...(parent?.workspace_id ? { workspace_id: parent.workspace_id } : {}),
      });
    } catch (error) {
      if (identity === this.state.identity() && context === this.f.context()) {
        this.destinations.set([]);
        this.destination.set(null);
        this.destinationName.set('');
        this.state.invalidateReview();
      }
      throw error;
    }
    if (identity !== this.state.identity() || context !== this.f.context()) return null;
    this.destinations.update((rows) => [
      ...new Map([...rows, ...result.items].map((entry) => [entry.id, entry])).values(),
    ]);
    return {
      ids: result.items.map((item) => item.id),
      page: result.page,
      pages: result.pages,
      total: result.total,
    };
  };
  chooseDestination(id: string) {
    const entry = this.destinations().find((row) => row.id === id);
    if (!entry || !this.canSelect(entry)) {
      this.invalid('You cannot add knowledge here. Choose another destination.');
      return;
    }
    this.destination.set({
      workspace_id: entry.workspace_id!,
      project_id: entry.project_id!,
      parent_id: id,
    });
    this.destinationName.set(entry.name);
    this.createdFolder.set(null);
    this.changed();
  }
  createFolder() {
    const destination = this.destination(),
      name = this.folderName.trim(),
      identity = this.state.identity(),
      context = this.f.context();
    if (!destination || !name || this.creating()) return;
    this.creating.set(true);
    this.tasks.run(async () => {
      try {
        const entry = await this.clients.get().catalog.create(this.f.tenantId(), {
          kind: 'collection',
          name,
          parent_id: destination.parent_id,
        });
        if (identity !== this.state.identity() || context !== this.f.context()) return;
        this.destinations.update((rows) => [...rows, entry]);
        this.createdFolder.set(entry);
        this.folderName = '';
        this.validation.set('Folder created. Select it to confirm your destination.');
      } catch {
        if (identity === this.state.identity() && context === this.f.context())
          this.invalid('The folder could not be created. Try again.');
      } finally {
        if (identity === this.state.identity() && context === this.f.context())
          this.creating.set(false);
      }
    });
  }
  fileSize(bytes: number) {
    return formatFileSize(bytes, this.i18n.preferences().locale);
  }
  previewAction(action: string) {
    const labels: Record<string, string> = {
      create: 'Create',
      replace: 'Replace',
      move: 'Move',
      skip: 'Skip',
      conflict: 'Conflict',
      retire: 'Retire',
    };
    return labels[action] ?? 'Needs attention';
  }
  scheduleLabel(schedule: SourceSchedule) {
    return schedule.kind === 'manual'
      ? 'Only when I start a sync'
      : schedule.kind === 'interval'
        ? 'Every…'
        : schedule.weekdays.length === 7
          ? 'Daily'
          : 'Weekly';
  }
  scheduledTime(raw: string, schedule?: SourceSchedule) {
    const preferences = this.i18n.preferences();
    const zone = schedule?.kind === 'calendar' ? schedule.timezone : preferences.time_zone;
    return `${this.i18n.date(raw, { ...preferences, time_zone: zone }, 'datetime')} (${zone})`;
  }
}

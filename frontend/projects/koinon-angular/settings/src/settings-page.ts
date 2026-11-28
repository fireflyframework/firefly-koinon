// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { statusTone } from '@fireflyframework/koinon-angular/workbench/core';
import { KoinonTextPipe, KoinonI18n, KoinonValuePipe } from '@fireflyframework/koinon-angular';
import {
  Component,
  ChangeDetectionStrategy,
  Input,
  OnInit,
  PendingTasks,
  inject,
  signal,
  computed,
  viewChild,
  ElementRef,
  Injector,
  afterNextRender,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import {
  KoinonFacade,
  KoinonClientContext,
  KoinonButton,
  KoinonBadge,
  KoinonSkeleton,
  KoinonIcon,
  KoinonFormField,
  KoinonSearchField,
  KoinonPagination,
  KoinonFolderTree,
  friendlyStatus,
} from '@fireflyframework/koinon-angular';
import { KoinonCommunicationsSettings } from '@fireflyframework/koinon-angular/communications/admin';
import { KoinonModelOptionsForm } from './model-options-form';
import { describeModelOptions, parseModelOptions, type ModelOptionValues } from './model-options';
import { KoinonOrganizationPeople } from './organization-directory';
import { KoinonOrganizationStructure } from './organization-structure';
import { KoinonPeopleAccess } from './people-access';
import { KoinonAuditPanel } from './audit-panel';
import { knowledgeDomainRegistered, type KnowledgeSectionRequest } from './knowledge-navigation';
import { KoinonKnowledgeOverview } from './knowledge-overview';
import { KoinonWorkspaceQueryAccess } from './workspace-query-access';
import { KoinonKnowledgeModels } from './knowledge-models';
import { KoinonKnowledgeBehavior } from './knowledge-behavior';
import { KoinonDeploymentPanel } from './deployment-panel';
import type {
  CapabilityState,
  ModelConnection,
  ModelApi,
  AgentConfiguration,
  AgentInput,
  AgentTool,
  FieldSchema,
  ModelProvider,
  ProviderInput,
  KnowledgeScope,
  CatalogEntry,
  Page,
} from '@fireflyframework/koinon-sdk';
import { KoinonOrganizationChatSettings } from './organization-chat-settings';
import { KoinonIdentityAppearance } from './identity-appearance';
import { KoinonMcpApplications } from './mcp-applications';
import { KoinonConfiguration } from './configuration';
import { platformHealthAccess } from './platform-health-access';
import { KoinonPlatformHealthPanel } from './platform-health-panel';
import { KoinonIndexManagementPanel } from './index-management-panel';
import { registerKoinonSpanish } from '@fireflyframework/koinon-angular/workbench';
import { KNOWLEDGE_JOURNEYS_SPANISH } from './knowledge-journeys-spanish';
import { ORGANIZATION_SPANISH } from './organization-spanish';
registerKoinonSpanish({
  ...ORGANIZATION_SPANISH,
  ...KNOWLEDGE_JOURNEYS_SPANISH,
  Applications: 'Aplicaciones',
  'Platform health': 'Salud de la plataforma',
});
@Component({
  selector: 'ffk-settings-page',
  imports: [
    KoinonIndexManagementPanel,
    KoinonCommunicationsSettings,
    KoinonPlatformHealthPanel,
    KoinonIdentityAppearance,
    KoinonMcpApplications,
    KoinonTextPipe,
    KoinonValuePipe,
    FormsModule,
    KoinonButton,
    KoinonBadge,
    KoinonSkeleton,
    KoinonIcon,
    KoinonFormField,
    KoinonSearchField,
    KoinonPagination,
    KoinonFolderTree,
    KoinonDeploymentPanel,
    KoinonKnowledgeOverview,
    KoinonKnowledgeModels,
    KoinonWorkspaceQueryAccess,
    KoinonKnowledgeBehavior,
    KoinonPeopleAccess,
    KoinonOrganizationPeople,
    KoinonOrganizationStructure,
    KoinonAuditPanel,
    KoinonModelOptionsForm,
    KoinonOrganizationChatSettings,
  ],
  providers: [KoinonConfiguration],
  templateUrl: './settings-page.html',
  styleUrl: './settings-page.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class KoinonSettingsPage implements OnInit {
  readonly tone = statusTone;
  @Input() actions?: {
    chat: (id: string) => void;
    section?: () => string;
    addKnowledge?: () => void;
    resource?: (id: string) => void;
    invitationBaseUrl?: () => string;
    workspaceQueryAccessOnly?: () => boolean;
    navigationCollapsed?: () => boolean;
    toggleNavigation?: () => void;
  };
  private readonly collapsed = signal(false);
  navigationCollapsed() {
    return this.actions?.navigationCollapsed?.() ?? this.collapsed();
  }
  toggleNavigation() {
    if (this.actions?.toggleNavigation) this.actions.toggleNavigation();
    else this.collapsed.update((value) => !value);
  }
  readonly c = inject(KoinonConfiguration);
  readonly f = inject(KoinonFacade);
  private readonly i18n = inject(KoinonI18n);
  private readonly clients = inject(KoinonClientContext);
  private readonly tasks = inject(PendingTasks);
  private deferredProviderMetadata = false;
  private readonly knowledgeSelection = signal<{
    owner: ReturnType<KoinonFacade['context']>;
    tenantId: string;
    clientRevision: number;
    scope: string;
    index: { workspaceId: string; domain: 'documents' | 'structured' } | null;
  } | null>(null);
  private currentKnowledgeSelection() {
    const selection = this.knowledgeSelection();
    return selection &&
      selection.owner === this.f.context() &&
      selection.tenantId === this.f.tenantId() &&
      selection.clientRevision === this.clients.revision()
      ? selection
      : null;
  }
  readonly knowledgeScope = computed(() => this.currentKnowledgeSelection()?.scope ?? '');
  readonly knowledgeIndexSelection = computed(
    () => this.currentKnowledgeSelection()?.index ?? null,
  );
  private knowledgeWorkspaceAllowed(scope: string | null) {
    return (
      !scope ||
      this.f
        .context()
        ?.workspaces.some(
          (row) =>
            row.id === scope &&
            row.tenant_id === this.f.tenantId() &&
            row.kind === 'workspace' &&
            row.status !== 'archived',
        ) === true
    );
  }
  rememberKnowledgeScope(scope: string) {
    if (!this.knowledgeWorkspaceAllowed(scope)) return;
    this.knowledgeSelection.set({
      owner: this.f.context(),
      tenantId: this.f.tenantId(),
      clientRevision: this.clients.revision(),
      scope,
      index: null,
    });
  }
  async openKnowledgeSection(request: KnowledgeSectionRequest) {
    if (!this.tabs.some((tab) => tab.id === request.section && this.tabAllowed(tab))) return;
    if (!this.knowledgeWorkspaceAllowed(request.workspaceId)) return;
    if (
      request.section === 'storage' &&
      (!request.domain || !knowledgeDomainRegistered(this.f.capabilities(), request.domain))
    )
      return;
    this.knowledgeSelection.set({
      owner: this.f.context(),
      tenantId: this.f.tenantId(),
      clientRevision: this.clients.revision(),
      scope: request.workspaceId ?? '',
      index:
        request.section === 'storage' && request.domain
          ? { workspaceId: request.workspaceId ?? '', domain: request.domain }
          : null,
    });
    await this.openSection(request.section, true);
  }
  readonly section = signal('providers');
  readonly editor = signal<'provider' | 'agent' | null>(null);
  readonly additionalAgentsExpanded = signal(false);
  readonly step = signal(1);
  readonly providerRecord = signal<ModelProvider | null>(null);
  readonly agentRecord = signal<AgentConfiguration | null>(null);
  readonly formError = signal('');
  readonly providerFieldErrors = signal<Record<string, string>>({});
  readonly providerQuery = signal('');
  agentQuery = '';
  readonly providerKind = signal('');
  providerValues: Record<string, string> = {};
  providerEnabled = true;
  removeProviderSecret = false;
  modelOptionValues: ModelOptionValues = {};
  readonly modelOptionErrors = signal<Record<string, string>>({});
  agentName = '';
  agentDescription = '';
  agentInstructions = '';
  agentProvider = '';
  agentModel = '';
  agentEnabled = true;
  agentTools: AgentTool[] = [];
  agentScope: KnowledgeScope = {};
  readonly scopePicker = signal(false);
  readonly selectedType = computed(() =>
    this.c.configuration()?.provider_types.find((type) => type.id === this.providerKind()),
  );
  readonly providers = computed(
    () =>
      this.c
        .configuration()
        ?.providers.filter((provider) =>
          provider.name.toLowerCase().includes(this.providerQuery().toLowerCase()),
        ) ?? [],
  );
  readonly usableProviders = computed(
    () =>
      this.c
        .configuration()
        ?.providers.filter(
          (provider) => provider.enabled && (provider.discovered ?? provider.validated),
        ) ?? [],
  );
  readonly groups = [
    {
      id: 'organization',
      label: 'Organization',
      sections: ['people', 'structure', 'access', 'communications', 'identity', 'applications'],
    },
    {
      id: 'knowledge',
      label: 'Knowledge & AI',
      sections: ['knowledge', 'providers', 'models', 'answers', 'query-access', 'agents', 'storage'],
    },
    {
      id: 'operations',
      label: 'Operations',
      sections: ['health', 'sources', 'audit', 'operations'],
    },
  ];
  readonly tabs = [
    {
      id: 'identity',
      label: 'Identity & appearance',
      permission: 'settings:write',
      icon: 'palette',
    },
    { id: 'people', label: 'People', permission: 'members:write', icon: 'users' },
    {
      id: 'structure',
      label: 'Organization structure',
      permission: 'members:write',
      icon: 'lineage',
    },
    { id: 'communications', label: 'Communications', permission: 'members:write', icon: 'mail' },
    { id: 'access', label: 'Access', permission: 'members:write', icon: 'shield' },
    { id: 'applications', label: 'Applications', permission: 'identity:manage', icon: 'grid' },
    {
      id: 'sources',
      label: 'Source processing',
      permission: 'sources:configure',
      icon: 'link',
    },
    { id: 'knowledge', label: 'Overview', permission: 'providers:write', icon: 'spark' },
    { id: 'providers', label: 'Model connections', permission: 'providers:write', icon: 'spark' },
    { id: 'models', label: 'Model assignments', permission: 'providers:write', icon: 'link' },
    { id: 'answers', label: 'Knowledge answers', permission: 'settings:write', icon: 'search' },
    { id: 'query-access', label: 'Workspace query access', permission: 'settings:write', icon: 'table' },
    { id: 'agents', label: 'Assistant', permission: 'agents:write', icon: 'chat' },
    { id: 'storage', label: 'Storage & indexing', permission: 'indexes:manage', icon: 'table' },
    { id: 'health', label: 'Platform health', permission: 'audit:read', icon: 'info' },
    { id: 'audit', label: 'Audit', permission: 'audit:read', icon: 'shield' },
    { id: 'operations', label: 'Operations', permission: 'jobs:manage', icon: 'jobs' },
  ];
  ngOnInit() {
    this.tasks.run(async () => {
      const requested = this.actions?.section?.() || 'knowledge';
      const initial =
        this.tabs.find((tab) => tab.id === requested && this.tabAllowed(tab)) ??
        this.tabs.find((tab) => this.tabAllowed(tab));
      this.deferredProviderMetadata = initial?.id === 'health';
      const metadata =
        !this.actions?.workspaceQueryAccessOnly?.() && !this.deferredProviderMetadata && this.allowed('providers:write')
          ? this.c.load()
          : undefined;
      if (initial) await this.openSection(initial.id);
      await metadata;
    });
  }
  allowed(permission: string) {
    return (permission === 'members:write' ? this.f.permissions() : this.f.tenantPermissions()).has(
      permission,
    );
  }
  tabAllowed(tab: { id: string; permission: string }) {
    if (tab.id === 'query-access') return this.f.queryAccessWorkspaces().length > 0;
    if (this.actions?.workspaceQueryAccessOnly?.()) return false;
    if (tab.id === 'knowledge')
      return ['providers:write', 'settings:write', 'agents:write', 'indexes:manage'].some(
        (permission) => this.allowed(permission),
      );
    if (tab.id === 'answers')
      return this.allowed('settings:write') || (this.allowed('providers:write') && ['knowledge:search', 'query:execute', 'chat:use'].some((permission) => this.allowed(permission)));
    if (tab.id === 'health') return platformHealthAccess(this.f.context(), this.f.tenantId());
    if (['people', 'structure'].includes(tab.id))
      return this.f.tenantPermissions().has('members:write');
    return this.allowed(tab.permission);
  }
  knowledgeConnectionSummary() {
    const configuration = this.c.configuration();
    return this.allowed('providers:write') && configuration
      ? {
          saved: configuration.providers.length,
          checked: configuration.providers.filter((provider) => this.generationVerified(provider))
            .length,
        }
      : null;
  }
  knowledgeTaskSections() {
    return this.tabsFor(this.groups.find((group) => group.id === 'knowledge')!).map(
      (tab) => tab.id,
    );
  }
  tabsFor(group: { sections: string[] }) {
    return this.tabs.filter((tab) => group.sections.includes(tab.id) && this.tabAllowed(tab));
  }
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  readonly displayedSection = computed(() => this.actions?.workspaceQueryAccessOnly?.() ? 'query-access' : this.section());
  private readonly queryEditor = viewChild(KoinonWorkspaceQueryAccess);
  private readonly modelEditor = viewChild(KoinonKnowledgeModels);
  private readonly answerEditor = viewChild(KoinonKnowledgeBehavior);
  private readonly chatEditor = viewChild(KoinonOrganizationChatSettings);
  private readonly requestedDeparture = signal<{
    section: string;
    agentId?: string | null;
    owner: ReturnType<KoinonFacade['context']>;
    tenantId: string;
    revision: number;
  } | null>(null);
  readonly departureReview = computed(() => {
    const request = this.requestedDeparture();
    return request &&
      request.owner === this.f.context() &&
      request.tenantId === this.f.tenantId() &&
      request.revision === this.clients.revision()
      ? request
      : null;
  });
  private hasSettingsDraft() {
    const chat = this.chatEditor();
    return (
      this.editor() === 'agent' ||
      (this.editor() === 'provider' && this.step() !== 3) ||
      !!this.queryEditor()?.dirty() ||
      !!this.modelEditor()?.editing() ||
      this.answerEditor()?.c.dirty() ||
      !!(
        chat?.settings() &&
        (chat.memoryChanged() || (chat.selectedId() || null) !== chat.settings()?.default_agent_id)
      )
    );
  }
  keepSectionEditing() {
    this.requestedDeparture.set(null);
    queueMicrotask(() =>
      this.host.nativeElement
        .querySelector<HTMLElement>(
          'form input:not([disabled]), form select:not([disabled]), form textarea:not([disabled])',
        )
        ?.focus(),
    );
  }
  async confirmSectionDeparture() {
    const request = this.departureReview();
    this.requestedDeparture.set(null);
    if (
      !request ||
      request.owner !== this.f.context() ||
      request.tenantId !== this.f.tenantId() ||
      request.revision !== this.clients.revision()
    )
      return;
    if (request.agentId !== undefined) {
      if (!this.allowed('agents:write')) return;
      const agent = request.agentId ? this.c.agents().items.find((row) => row.id === request.agentId) : undefined;
      if (request.agentId && !agent) {
        this.formError.set('This agent configuration is no longer available. Reload this section before editing.');
        return;
      }
      this.beginAgent(agent, true);
    } else await this.openSection(request.section, true);
  }
  private reviewDeparture(section: string, agentId?: string | null) {
    this.requestedDeparture.set({ section, ...(agentId !== undefined ? { agentId } : {}), owner: this.f.context(), tenantId: this.f.tenantId(), revision: this.clients.revision() });
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLButtonElement>('[data-keep-settings] button')?.focus(), { injector: this.injector });
  }
  async openSection(section: string, reviewed = false) {
    if (!this.tabs.some((tab) => tab.id === section && this.tabAllowed(tab))) return;
    if (!reviewed && this.hasSettingsDraft()) {
      this.reviewDeparture(section);
      return;
    }
    this.requestedDeparture.set(null);
    this.providerValues['secret'] = '';
    this.section.set(section);
    this.editor.set(null);
    this.formError.set('');
    const metadata =
      this.deferredProviderMetadata &&
      ['knowledge', 'providers', 'agents', 'models', 'sources'].includes(section) &&
      this.allowed('providers:write') &&
      !this.c.configuration() &&
      !this.c.pending()
        ? this.c.load()
        : undefined;
    if (metadata) this.deferredProviderMetadata = false;
    if (section === 'agents') await this.c.loadAgents();
    if (section === 'access') await this.f.loadMembers();
    if (section === 'operations') await this.f.loadJobs();
    if (section === 'storage') await this.c.load();
    if (section === 'sources') await this.loadSources();
    await metadata;
  }
  beginProvider(provider?: ModelProvider) {
    this.providerRecord.set(provider ?? null);
    this.providerValues = {};
    this.removeProviderSecret = false;
    this.providerFieldErrors.set({});
    this.providerEnabled = provider?.enabled ?? true;
    this.providerKind.set(provider?.kind ?? '');
    if (provider) {
      this.providerValues = {
        name: provider.name,
        base_url: provider.base_url,
        model_ids: provider.model_ids.join('\n'),
        secret: '',
        api:
          provider.api ??
          this.c
            .configuration()
            ?.provider_types.find((type) => type.id === provider.kind)
            ?.fields.find((field) => field.name === 'api')?.default ??
          '',
      };
    }
    this.step.set(provider ? 2 : 1);
    this.editor.set('provider');
    this.formError.set('');
    this.c.error.set('');
    this.c.notice.set('');
    this.c.validation.set(null);
  }
  chooseProvider(kind: string) {
    const type = this.c.configuration()?.provider_types.find((value) => value.id === kind);
    if (!type) return;
    if (kind !== this.providerKind())
      this.providerValues = Object.fromEntries(
        type.fields.map((field) => [field.name, field.default ?? '']),
      );
    this.providerKind.set(kind);
    this.step.set(2);
  }
  backProvider() {
    if (!this.providerRecord()) {
      this.providerValues['secret'] = '';
      this.step.set(1);
      this.providerFieldErrors.set({});
      this.formError.set('');
    }
  }
  fieldHint(field: FieldSchema) {
    return field.type === 'string_list'
      ? 'Enter one model name per line. Use models available to this provider.'
      : field.type === 'secret' && this.removeProviderSecret
        ? 'The current key will be removed.'
        : field.type === 'secret' && this.providerRecord()?.secret_configured
          ? 'Leave blank to keep the current key.'
          : '';
  }
  requiredField(field: FieldSchema) {
    return (
      field.required &&
      !(
        field.type === 'secret' &&
        (this.providerRecord()?.secret_configured || this.removeProviderSecret)
      )
    );
  }
  async saveProvider() {
    const type = this.selectedType();
    if (!type) return;
    const errors: Record<string, string> = {};
    for (const field of type.fields) {
      const value = this.providerValues[field.name]?.trim() ?? '';
      if (this.requiredField(field) && !value) errors[field.name] = 'This field is required.';
      if (
        field.type === 'select' &&
        value &&
        !field.options?.some((option) => option.value === value)
      )
        errors[field.name] = 'Choose one of the available values.';
      if (field.type === 'url' && value) {
        try {
          const url = new URL(value);
          if (!['http:', 'https:'].includes(url.protocol))
            errors[field.name] = 'Enter an HTTP or HTTPS address.';
        } catch {
          errors[field.name] = 'Enter an HTTP or HTTPS address.';
        }
      }
    }
    this.providerFieldErrors.set(errors);
    if (Object.keys(errors).length) {
      this.formError.set('Complete the required provider fields.');
      return;
    }
    this.formError.set('');
    const value: ProviderInput = {
      kind: this.providerKind() as ModelProvider['kind'],
      name: this.providerValues['name']?.trim(),
      base_url: this.providerValues['base_url']?.trim(),
      model_ids: (this.providerValues['model_ids'] ?? '')
        .split('\n')
        .map((model) => model.trim())
        .filter(Boolean),
      enabled: this.providerEnabled,
    };
    if (this.providerValues['api']) value.api = this.providerValues['api'] as ModelApi;
    if (this.removeProviderSecret) value.secret = null;
    else if (this.providerValues['secret']?.trim())
      value.secret = this.providerValues['secret'].trim();
    const saved = await this.c.saveProvider(this.providerRecord()?.id ?? null, value);
    if (saved) {
      this.providerValues['secret'] = '';
      this.providerRecord.set(saved);
      this.step.set(3);
    }
  }
  async checkProvider() {
    const provider = this.providerRecord();
    if (!provider) return;
    const result = await this.c.validateProvider(provider.id);
    if (result) this.providerRecord.set(this.c.provider(provider.id) ?? provider);
  }
  finish() {
    this.providerValues['secret'] = '';
    this.editor.set(null);
    this.formError.set('');
  }
  beginAgent(agent?: AgentConfiguration, reviewed = false) {
    if (!this.allowed('agents:write')) return;
    if (!reviewed && this.hasSettingsDraft()) {
      this.reviewDeparture('agents', agent?.id ?? null);
      return;
    }
    this.additionalAgentsExpanded.set(true);
    this.agentRecord.set(agent ?? null);
    this.agentName = agent?.name ?? '';
    this.agentDescription = agent?.description ?? '';
    this.agentInstructions = agent?.instructions ?? '';
    this.agentProvider = agent?.provider_id ?? '';
    this.agentModel = agent?.model_id ?? '';
    this.agentEnabled = agent?.enabled ?? true;
    this.agentTools = [...(agent?.tools ?? [])];
    this.modelOptionValues = Object.fromEntries(
      Object.entries(agent?.model_options ?? {}).map(([key, value]) => [
        key,
        Array.isArray(value) ? [...value] : String(value),
      ]),
    );
    this.modelOptionErrors.set({});
    const folder = this.f.entries().find((entry) => entry.id === this.f.parentId());
    this.agentScope = agent?.scope ?? {
      ...(this.f.workspaceId() ? { workspace_id: this.f.workspaceId() } : {}),
      ...(this.f.projectId() ? { project_id: this.f.projectId() } : {}),
      ...(folder && (folder.kind === 'collection' || folder.kind === 'corpus')
        ? { collection_id: folder.id }
        : {}),
    };
    this.step.set(2);
    this.editor.set('agent');
    this.formError.set('');
    this.c.error.set('');
    this.c.notice.set('');
  }
  modelOptionFields() {
    const supported =
      this.c
        .provider(this.agentProvider)
        ?.model_capabilities?.find((model) => model.model_id === this.agentModel)?.option_fields ??
      this.agentRecord()?.model_options_supported ??
      [];
    return describeModelOptions(this.c.configuration()?.model_options_schema, supported);
  }
  resetModelOptions() {
    this.modelOptionValues = {};
    this.modelOptionErrors.set({});
  }
  canRun(agent: AgentConfiguration | null | undefined) {
    return !!agent && (agent.can_run ?? agent.status === 'ready');
  }
  capabilityLabel(state: CapabilityState | undefined) {
    return state?.verified && state.supported === true
      ? 'Verified'
      : state?.supported === false
        ? 'Not supported'
        : 'Not checked';
  }
  generationVerified(provider: ModelProvider) {
    return (
      provider.enabled &&
      !!provider.model_capabilities?.length &&
      provider.model_capabilities.every(
        (model) =>
          model.chat.verified &&
          model.chat.supported === true &&
          model.streaming.verified &&
          model.streaming.supported === true,
      )
    );
  }
  providerLabel(provider: ModelProvider) {
    return !provider.enabled
      ? 'Disabled'
      : this.generationVerified(provider)
        ? 'Generation checked'
        : (provider.discovered ?? provider.validated)
          ? 'Models found'
          : provider.connected
            ? 'Connected'
            : 'Not checked';
  }
  apiLabel(value: string) {
    return (
      (
        { chat: 'Chat completions', responses: 'Responses', messages: 'Messages' } as Record<
          string,
          string
        >
      )[value] ?? value
    );
  }
  connectionLabel(connection: ModelConnection) {
    return (
      (
        {
          'documents.embedding': 'Document embeddings',
          'documents.answer': 'Document answers',
          'documents.rlm_root': 'Document reasoning',
          'documents.rlm_sub': 'Document analysis',
          'documents.datasource': 'Document database',
          'structured.datasource': 'Dataset database',
          'structured.grounding': 'Dataset grounding',
          'structured.generation': 'Dataset query generation',
          'structured.critic': 'Dataset query review',
          'structured.explainer': 'Dataset explanations',
        } as Record<string, string>
      )[connection.id] ?? 'Model connection'
    );
  }
  models() {
    return this.c.provider(this.agentProvider)?.model_ids ?? [];
  }
  toggleTool(tool: AgentTool, enabled: boolean) {
    this.agentTools = enabled
      ? [...new Set([...this.agentTools, tool])]
      : this.agentTools.filter((value) => value !== tool);
  }
  readonly tools: { id: AgentTool; name: string; description: string }[] = [
    {
      id: 'search_knowledge',
      name: 'Search knowledge',
      description: 'Find passages in documents the caller can access.',
    },
    {
      id: 'inspect_schema',
      name: 'Inspect datasets',
      description: 'Read dataset tables and column definitions.',
    },
    {
      id: 'query_dataset',
      name: 'Query datasets',
      description: 'Answer questions using authorized dataset queries.',
    },
  ];
  async saveAgent() {
    if (!this.agentName.trim() || !this.agentProvider || !this.agentModel) {
      this.formError.set('Enter an agent name and choose an available model.');
      return;
    }
    const options = parseModelOptions(this.modelOptionFields(), this.modelOptionValues);
    this.modelOptionErrors.set(options.errors);
    if (Object.keys(options.errors).length) {
      this.formError.set('Review the model options.');
      return;
    }
    const value: AgentInput = {
      model_options: options.value,
      name: this.agentName.trim(),
      description: this.agentDescription.trim(),
      provider_id: this.agentProvider,
      model_id: this.agentModel,
      tools: this.agentTools,
      scope: this.agentScope,
      instructions: this.agentInstructions.trim(),
      enabled: this.agentEnabled,
    };
    const saved = await this.c.saveAgent(this.agentRecord()?.id ?? null, value);
    if (saved) {
      this.agentRecord.set(saved);
      this.step.set(3);
    }
  }
  async checkAgent() {
    const agent = this.agentRecord();
    if (!agent) return;
    const checked = await this.c.validateAgent(agent.id);
    if (checked) this.agentRecord.set(checked);
  }
  useScope(id: string) {
    const entry =
      this.f.entries().find((row) => row.id === id) ||
      this.f.context()?.workspaces.find((row) => row.id === id);
    if (!entry) return;
    this.agentScope =
      entry.kind === 'workspace'
        ? { workspace_id: entry.id }
        : entry.kind === 'project'
          ? { workspace_id: entry.workspace_id ?? undefined, project_id: entry.id }
          : {
              workspace_id: entry.workspace_id ?? undefined,
              project_id: entry.project_id ?? undefined,
              collection_id: entry.id,
            };
    this.scopePicker.set(false);
  }
  scopeName() {
    const id =
      this.agentScope.collection_id || this.agentScope.project_id || this.agentScope.workspace_id;
    return id
      ? this.f.entries().find((row) => row.id === id)?.name ||
          this.f.context()?.workspaces.find((row) => row.id === id)?.name ||
          this.i18n.text('Selected knowledge')
      : this.i18n.text('Knowledge the caller can access');
  }
  readonly loadTreeChildren = (id: string, page = 1) => this.f.loadChildren(id, page);
  readonly status = friendlyStatus;
  workspaceName(id: string | null) {
    return id
      ? this.f.context()?.workspaces.find((workspace) => workspace.id === id)?.name ||
          'Selected space'
      : 'Organization';
  }
  actorName(subject: string) {
    return this.i18n.text(subject === this.f.context()?.subject ? 'You' : 'Name unavailable');
  }
  connectionName(value: unknown) {
    return value && typeof value === 'object' && 'name' in value && typeof value.name === 'string'
      ? value.name
      : 'Connection';
  }
  workspaceNames() {
    return Object.fromEntries(
      (this.f.context()?.workspaces ?? []).map((row) => [row.id, row.name]),
    );
  }
  readonly sources = signal<Page<CatalogEntry>>({ items: [] });
  sourceQuery = '';
  async loadSources(page = 1) {
    try {
      this.sources.set(
        await this.clients.get().catalog.list(this.f.tenantId(), {
          kind: 'source',
          q: this.sourceQuery,
          page,
          page_size: 25,
          workspace_id: this.f.workspaceId() || undefined,
        }),
      );
    } catch (error) {
      this.c.error.set(error instanceof Error ? error.message : 'Sources could not be loaded.');
    }
  }
}

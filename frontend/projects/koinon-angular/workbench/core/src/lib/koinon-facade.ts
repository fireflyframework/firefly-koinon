// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { computed, effect, inject, Injectable, signal, untracked } from '@angular/core';
import {
  type KoinonClient,
  KoinonError,
  type AuditEvent,
  type Capabilities,
  type CatalogEntry,
  type CatalogFilter,
  type CatalogBrowseInput,
  type ReaderSourceSelection,
  type Page,
  type ContextResponse,
  type DatasetSchema,
  type EntryCreate,
  type EntryUpdate,
  type HttpMethod,
  type Job,
  type Lineage,
  type Membership,
  type MemberInput,
  type QueryResponse,
  type RequestOptions,
  type KoinonTransport,
  type SearchResponse,
} from '@fireflyframework/koinon-sdk';
import { KOINON_TENANT_RESOLVER } from './client-provider';
import {catalogBrowsePage, type FolderPageState} from './models';
import {isFolder} from './services/library-tree';
import { KoinonClientContext } from './services/client-context';

@Injectable()
export class KoinonFacade {
  private readonly clientContext=inject(KoinonClientContext);
  private get transport(){return this.clientContext.getTransport();}
  private readonly tenantResolver = inject(KOINON_TENANT_RESOLVER, { optional: true });
  private revision = 0;
  private initialization = 0;
  readonly context = signal<ContextResponse | null>(null);
  readonly tenantId = signal('');
  readonly workspaceId = signal('');
  readonly projectId = signal('');
  readonly parentId = signal('');
  readonly entries = signal<CatalogEntry[]>([]);
  readonly readerSources = signal<ReaderSourceSelection[] | null>(null);
  readonly readerRevision = signal(0);
  private readonly childCursors = new Map<string, {page:number;next:string|null}>();
  readonly readerContextKey = computed(()=>JSON.stringify([this.context()?.subject,this.tenantId(),this.authRequired(),[...this.permissions()].sort(),this.readerSources()]));
  private observedContext:ContextResponse|null|undefined;
  private observedReaderKey:string|undefined;
  constructor(){
    effect(()=>{
      const context=this.context(),key=this.readerContextKey();
      untracked(()=>{
        if(this.observedReaderKey!==undefined && (key!==this.observedReaderKey || context!==this.observedContext)){
          ++this.revision;this.clearReaderState();this.pending.set(false);
        }
        this.observedReaderKey=key;this.observedContext=context;
      });
    });
  }
  readonly libraryPage=signal<Page<CatalogEntry>>({items:[]});
  readonly libraryFilter=signal<CatalogFilter>({view:"library",page:1,page_size:25,q:"",sort:"name",order:"asc"});
  readonly archivedPage=signal<Page<CatalogEntry>>({items:[]});
  readonly archivedFilter=signal<CatalogFilter>({page:1,page_size:25,q:"",sort:"name",order:"asc"});
  readonly selected = signal<CatalogEntry | null>(null);
  private selectionRevision=0;
  setSelection(entry:CatalogEntry|null){++this.selectionRevision;this.selected.set(entry);}
  readonly error = signal('');
  readonly pending = signal(false);
  readonly initializing = signal(true);
  readonly authRequired = signal(false);
  readonly notice = signal('');
  readonly capabilities = signal<Capabilities | null>(null);
  readonly capabilitiesError = signal('');
  readonly searchResult = signal<SearchResponse | null>(null);
  private searchSequence = 0;
  readonly queryResult = signal<QueryResponse | null>(null);
  readonly schema = signal<DatasetSchema | null>(null);
  readonly jobs = signal<Job[]>([]);
  readonly lineage = signal<Lineage | null>(null);
  readonly members = signal<Membership[]>([]);
  readonly audit = signal<AuditEvent[]>([]);
  readonly advancedResult = signal<unknown>(undefined);
  readonly tenant = computed(() => this.context()?.tenants.find((t) => t.id === this.tenantId()));
  readonly tenantPermissions = computed(() => new Set(this.tenant()?.permissions ?? []));
  readonly permissions = computed(() => {
    const permissions = new Set(this.tenantPermissions());
    const context = this.context(), workspaceId = this.workspaceId();
    const workspace = context?.workspaces.find(row => row.id === workspaceId && row.tenant_id === this.tenantId() && row.kind === 'workspace' && row.status !== 'archived');
    const scopes = context && 'workspace_permissions' in context ? context.workspace_permissions : undefined;
    if (!workspace || !scopes || typeof scopes !== 'object' || !(workspaceId in scopes)) return permissions;
    const scoped: unknown = Reflect.get(scopes, workspaceId);
    if (Array.isArray(scoped) && scoped.every(value => typeof value === 'string')) for (const permission of scoped) permissions.add(permission);
    return permissions;
  });
  readonly queryAccessWorkspaces = computed(() => {
    const context = this.context();
    const tenant = this.tenant();
    if (!context?.subject || !tenant || this.authRequired()) return [];
    return context.workspaces.filter(workspace =>
      workspace.tenant_id === tenant.id && workspace.id === workspace.workspace_id &&
      workspace.kind === 'workspace' && workspace.status !== 'archived' &&
      (context.workspace_permissions
        ? context.workspace_permissions[workspace.id]
        : tenant.permissions)?.includes('settings:write'),
    );
  });
  readonly canWrite = computed(() => this.permissions().has('catalog:write'));
  readonly canUpload = computed(() => this.permissions().has('ingest:write'));
  readonly canQuery = computed(() => this.permissions().has('query:execute'));
  readonly canManageMembers = computed(() => this.permissions().has('members:write'));
  readonly canAudit = computed(() => this.permissions().has('audit:read'));
  get advancedAvailable(){return !!this.transport;}
  bindClient(client: KoinonClient,transport?:KoinonTransport|null): void {
    this.clientContext.bind(client,transport);
    ++this.initialization;
    ++this.revision;
    this.context.set(null);
    this.readerSources.set(null);
    this.clearReaderState();
    this.libraryPage.set({items:[]});
    this.archivedPage.set({items:[]});
    this.entries.set([]);
    this.selected.set(null);
    this.clearResults();
  }
  private api():KoinonClient {return this.clientContext.get();}
  private message(error: unknown): string {
    if (error instanceof KoinonError || (error instanceof Error && 'status' in error)) {
      if (error.status === 401) this.authRequired.set(true);
      return error.message;
    }
    return error instanceof Error ? error.message : 'The request could not be completed.';
  }
  async revalidateSession(subject:string):Promise<boolean>{
    const initialization=++this.initialization;
    ++this.revision;
    this.clearReaderState();
    try{
      const context=await this.api().context();
      if(initialization!==this.initialization)return false;
      if(context.subject!==subject){
        this.context.set(null);this.entries.set([]);this.selected.set(null);this.clearResults();
        this.authRequired.set(true);return false;
      }
      this.context.set(context);this.authRequired.set(false);
      if(!context.tenants.some(tenant=>tenant.id===this.tenantId())){await this.selectTenant('');return false;}
      if(this.workspaceId()&&!context.workspaces.some(workspace=>workspace.id===this.workspaceId()&&workspace.tenant_id===this.tenantId())){
        await this.selectTenant(this.tenantId());return false;
      }
      return true;
    }catch(error){if(initialization===this.initialization)this.error.set(this.message(error));return false;}
    finally{if(initialization===this.initialization)this.pending.set(false);}
  }
  async bootstrap(tenantId = ''): Promise<void> {
    const initialization = ++this.initialization;
    const previousSubject = this.context()?.subject;
    this.initializing.set(true);
    this.error.set('');
    this.authRequired.set(false);
    try {
      const context = await this.api().context();
      if (initialization !== this.initialization) return;
      this.context.set(context);
      const requested = this.tenantResolver
        ? this.tenantResolver(context, tenantId)
        : tenantId || (previousSubject === context.subject ? this.tenantId() : '');
      const id = context.tenants.find(tenant => tenant.id === requested)?.id || context.tenants[0]?.id;
      await this.selectTenant(id || '');
    } catch (error) {
      if (initialization === this.initialization) this.error.set(this.message(error));
    } finally {
      if (initialization === this.initialization) this.initializing.set(false);
    }
  }
  async selectTenant(id: string): Promise<void> {
    const revision = ++this.revision;
    if (id !== this.tenantId()) this.readerSources.set(null);
    this.tenantId.set(id);
    this.workspaceId.set('');
    this.projectId.set('');
    this.parentId.set('');
    this.clearReaderState();
    this.entries.set([]);
    this.libraryPage.set({items:[]});
    this.libraryFilter.set({view:"library",page:1,page_size:25,q:"",sort:"name",order:"asc"});
    this.selected.set(null);
    this.clearResults();
    this.error.set('');
    this.notice.set('');
    if (!id) {
      this.pending.set(false);
      return;
    }
    const context=this.context(),key=this.readerContextKey();
    const current=()=>revision===this.revision && context===this.context() && key===this.readerContextKey();
    this.pending.set(true);
    try {
      const result = await this.api().catalog.browse(id,this.libraryQuery());
      if (current()) this.acceptLibraryPage(catalogBrowsePage(result));
    } catch (error) {
      if (current()) this.error.set(this.message(error));
    } finally {
      if (current()) this.pending.set(false);
    }
  }
  async setWorkspace(id: string): Promise<void> {
    this.workspaceId.set(id);
    this.projectId.set('');
    this.parentId.set(id);
    this.selected.set(null);
    this.clearResults();
    await this.loadLibrary({page:1,q:"",kind:undefined,status:undefined,tag:undefined,format:undefined});
  }
  private libraryQuery(cursor?:string):CatalogBrowseInput {
    const filter={...this.libraryFilter()};
    delete filter.page;
    const home=!this.parentId()&&!this.workspaceId()&&!this.projectId();
    return {...filter,kind:home?'workspace':filter.kind,parent_id:this.parentId()||undefined,workspace_id:this.workspaceId()||undefined,cursor,reader_source_connections:this.readerSources()};
  }
  async refresh(cursor?: string, completionNotice = ''): Promise<void> {
    const selectedId=this.selected()?.id,selectionRevision=this.selectionRevision;
    const revision = ++this.revision;
    this.clearReaderState();
    this.notice.set('');
    const tenantId=this.tenantId(), context=this.context(), key=this.readerContextKey();
    const selection=this.readerSources(), parentId=this.parentId()||this.projectId()||this.workspaceId();
    const current=()=>revision===this.revision && context===this.context() && key===this.readerContextKey();
    this.pending.set(true);
    this.error.set('');
    try {
      const page = await this.api().catalog.browse(
        this.tenantId(),
        this.libraryQuery(cursor),
      );
      if (!current()) return;
      const ancestors:CatalogEntry[]=[];
      let id=parentId;
      while(id){
        if(ancestors.length>=16 || ancestors.some(row=>row.id===id))throw new Error('The folder path could not be verified.');
        const entry=await this.api().catalog.read(tenantId,id,{reader_source_connections:selection});
        if(!current())return;
        if(entry.id!==id || entry.tenant_id!==tenantId || !isFolder(entry))throw new Error('The folder path could not be verified.');
        ancestors.push(entry);id=entry.parent_id??'';
      }
      const result=catalogBrowsePage(page),retained=result.items.find(row=>row.id===selectedId);
      const canRestore=()=>selectionRevision===this.selectionRevision && this.selected()===null;
      const schema=retained?.kind==='dataset' && canRestore()?await this.api().dataset.readSchema(tenantId,retained.id,{reader_source_connections:selection}):null;
      if(current()){
        this.acceptLibraryPage(result);
        this.notice.set(completionNotice);
        this.entries.update(rows=>[...new Map([...rows,...ancestors].map(row=>[row.id,row])).values()]);
        if(selectedId && canRestore()){
          this.selected.set(retained??null);this.schema.set(schema);
          if(!retained)this.notice.set('The available items changed.');
        }
      }
    } catch (error) {
      if (current()) this.error.set(this.message(error));
    } finally {
      if (current()) this.pending.set(false);
    }
  }
  private acceptLibraryPage(page:Page<CatalogEntry>){this.libraryPage.set({...page,page_size:this.libraryFilter().page_size});this.entries.set(page.items);}
  async loadLibrary(filter: CatalogFilter = {}, completionNotice = ''): Promise<void> {
    this.libraryFilter.update(current => ({ ...current, ...filter, view: 'library' }));
    await this.refresh(undefined, completionNotice);
  }
  async nextLibraryPage():Promise<void>{const cursor=this.libraryPage().next_cursor;if(cursor&&!this.pending())await this.refresh(cursor);}
  async selectReaderSources(selection:ReaderSourceSelection[]|null):Promise<void>{
    this.readerSources.set(selection?.map(row=>({...row}))??null);
    this.observedReaderKey=this.readerContextKey();this.observedContext=this.context();
    await this.refresh();
  }
  private clearReaderState():void{
    this.observedReaderKey=this.readerContextKey();this.observedContext=this.context();
    this.readerRevision.update(value=>value+1);
    this.childCursors.clear();
    this.libraryPage.set({items:[]});this.entries.set([]);this.selected.set(null);this.clearResults();
  }
  private clearResults(): void {
    this.archivedPage.set({items:[]});
    this.archivedFilter.set({page:1,page_size:25,q:"",sort:"name",order:"asc"});
    this.searchResult.set(null);
    this.queryResult.set(null);
    this.schema.set(null);
    this.jobs.set([]);
    this.lineage.set(null);
    this.members.set([]);
    this.audit.set([]);
    this.advancedResult.set(undefined);
  }
  async action<T>(
    operation: () => Promise<T>,
    apply: (value: T) => void,
    notice = '',
    handlers?: { current: () => boolean; onError: (error: unknown) => void },
  ): Promise<boolean> {
    const revision = this.revision, context=this.context(), key=this.readerContextKey();
    const current=()=>revision===this.revision && context===this.context() &&
      key===this.readerContextKey() && (handlers?.current() ?? true);
    this.pending.set(true);
    this.error.set('');
    this.notice.set('');
    try {
      const result = await operation();
      if (current()) {
        apply(result);
        this.notice.set(notice);
        return true;
      }
      return false;
    } catch (error) {
      if (current()) {
        handlers?.onError(error);
        this.error.set(this.message(error));
      }
      return false;
    } finally {
      if (current()) this.pending.set(false);
    }
  }
  async create(input: EntryCreate): Promise<boolean> {
    const scope=this.scopeStamp();
    const done=await this.action(
      () => this.api().catalog.create(this.tenantId(), input),
      (entry) => {
        this.entries.update((rows) => [...rows, entry]);
        this.selected.set(entry);
      },
      'Created',
    );
    return this.finishMutation(done,scope);
  }
  async update(id: string, input: EntryUpdate): Promise<boolean> {
    const scope=this.scopeStamp();
    const done=await this.action(
      () => this.api().catalog.update(this.tenantId(), id, input),
      (entry) => {
        this.entries.update((rows) => rows.map((row) => (row.id === entry.id ? entry : row)));
        this.selected.set(entry);
      },
      'Changes saved',
    );
    return this.finishMutation(done,scope);
  }
  private scopeStamp(){return JSON.stringify([this.tenantId(),this.workspaceId(),this.parentId()]);}
  private async finishMutation(done: boolean, scope: string): Promise<boolean> {
    if (!done || scope !== this.scopeStamp()) return false;
    await this.loadLibrary({ page: 1 }, this.notice());
    return scope === this.scopeStamp();
  }
  async archive(entry:CatalogEntry):Promise<boolean>{const scope=this.scopeStamp();const done=await this.action(()=>this.api().catalog.archive(this.tenantId(),entry.id),archived=>{this.entries.update(rows=>[...rows.filter(x=>x.id!==archived.id),archived]);},'Archived');const confirmed=await this.finishMutation(done,scope);if(confirmed)this.selected.set(null);return confirmed;}
  async loadArchived(filter:CatalogFilter={},cursor?:string){
    this.archivedFilter.update(current=>({...current,...filter}));
    const query={...this.archivedFilter()};delete query.page;
    this.archivedPage.set({items:[]});
    return this.action(()=>this.api().catalog.browse(this.tenantId(),{...query,cursor,workspace_id:this.workspaceId()||undefined,view:'raw',include_archived:true,status:'archived',reader_source_connections:this.readerSources()}),page=>this.archivedPage.set({...catalogBrowsePage(page),page_size:this.archivedFilter().page_size}));
  }
  async nextArchivedPage(){const cursor=this.archivedPage().next_cursor;if(cursor&&!this.pending())await this.loadArchived({},cursor);}
  async restore(entry:CatalogEntry):Promise<boolean>{const scope=this.scopeStamp();const done=await this.action(()=>this.api().catalog.restore(this.tenantId(),entry.id),restored=>{this.entries.update(rows=>[...rows.filter(x=>x.id!==restored.id),restored]);},'Restored');return this.finishMutation(done,scope);}
  async loadCapabilities(): Promise<void> {
    try {
      this.capabilities.set(await this.api().capabilities());
      this.capabilitiesError.set('');
    } catch (error) {
      this.capabilitiesError.set(this.message(error));
    }
  }
  async upload(form: FormData, options: RequestOptions = {}): Promise<boolean> {
    const scope=this.scopeStamp();
    const done=await this.action(
      () => this.api().sources.upload(this.tenantId(), form, options),
      (response) => {
        const added = [response.source, ...response.assets];
        this.entries.update((rows) => [
          ...rows.filter((row) => !added.some((x) => x.id === row.id)),
          ...added,
        ]);
        this.selected.set(response.assets[0]??response.source);
      },
      'Source received',
    );
    return this.finishMutation(done,scope);
  }
  async search(question: string, answer: boolean): Promise<boolean> {
    const sequence = ++this.searchSequence;
    return this.action(
      () =>
        this.api().search(this.tenantId(), {
          question,
          answer,
          reader_source_connections: this.readerSources(),
          ...(this.workspaceId() ? { workspace_id: this.workspaceId() } : {}),
          ...(this.projectId() ? { project_id: this.projectId() } : {}),
          limit: 20,
        }),
      (result) => this.searchResult.set(result),
      '',
      {
        current: () => sequence === this.searchSequence,
        onError: (error) => {
          if (error instanceof Error && 'status' in error &&
              (error.status === 401 || error.status === 403)) {
            this.searchResult.set(null);
          }
        },
      },
    );
  }
  async query(datasetId: string, question: string, conversationId?: string): Promise<boolean> {
    return this.action(
      () =>
        this.api().query(this.tenantId(), {
          dataset_id: datasetId,
          question,
          reader_source_connections: this.readerSources(),
          ...(conversationId ? { conversation_id: conversationId } : {}),
        }),
      (result) => this.queryResult.set(result),
    );
  }
  async loadSchema(datasetId: string): Promise<boolean> {
    const selectionRevision=this.selectionRevision;
    this.schema.set(null);
    return this.action(
      () => this.api().dataset.readSchema(this.tenantId(), datasetId,{reader_source_connections:this.readerSources()}),
      (schema) => {if(selectionRevision===this.selectionRevision)this.schema.set(schema);},
    );
  }
  async loadJobs(): Promise<boolean> {
    return this.action(
      () => this.api().jobs.list(this.tenantId()),
      (page) => this.jobs.set(page.items),
    );
  }
  async cancelJob(id: string): Promise<boolean> {
    return this.action(
      () => this.api().jobs.cancel(this.tenantId(), id),
      (job) => this.jobs.update((rows) => rows.map((row) => (row.id === id ? job : row))),
      'Cancellation requested',
    );
  }
  async loadLineage(assetId?: string): Promise<boolean> {
    const selectionRevision=this.selectionRevision;this.lineage.set(null);
    return this.action(
      () => this.api().readLineage(this.tenantId(),{asset_id:assetId,reader_source_connections:this.readerSources()}),
      (value) => {if(selectionRevision===this.selectionRevision)this.lineage.set(value);},
    );
  }
  async loadMembers(): Promise<boolean> {
    return this.action(
      () => this.api().members.list(this.tenantId()),
      (page) => this.members.set(page.items),
    );
  }
  async addMember(member: MemberInput): Promise<boolean> {
    return this.action(
      () => this.api().members.add(this.tenantId(), member),
      (value) => this.members.update((rows) => [...rows, value]),
      'Member added',
    );
  }
  async updateMember(id: string, role: Membership['role']): Promise<boolean> {
    return this.action(
      () => this.api().members.update(this.tenantId(), id, { role }),
      (value) => this.members.update((rows) => rows.map((row) => (row.id === id ? value : row))),
      'Role updated',
    );
  }
  async removeMember(id: string): Promise<boolean> {
    return this.action(
      () => this.api().members.remove(this.tenantId(), id),
      () => this.members.update((rows) => rows.filter((row) => row.id !== id)),
      'Membership removed',
    );
  }
  async loadAudit(): Promise<boolean> {
    return this.action(
      () => this.api().audit.list(this.tenantId()),
      (page) => this.audit.set(page.items),
    );
  }
  async execute(method: HttpMethod, path: string, options: RequestOptions): Promise<boolean> {
    if (!this.transport) {
      this.error.set('The host has not provided an advanced API transport.');
      return false;
    }
    return this.action(
      () => this.transport!.request<unknown>(method, path, options),
      (value) => this.advancedResult.set(value),
    );
  }
  async loadChildren(parentId:string,page=1):Promise<FolderPageState|null>{
    const parent=[...(this.context()?.workspaces??[]),...this.entries()].find(x=>x.id===parentId);
    const workspaceId=parent?.kind==='workspace'?parent.id:parent?.workspace_id;
    const observed=this.childCursors.get(parentId);
    if(page!==1 && (!observed?.next || page!==observed.page+1))return null;
    let pagination:FolderPageState|null=null;
    const done=await this.action(()=>this.api().catalog.browse(this.tenantId(),{view:'library',parent_id:parentId||undefined,kind:parentId?undefined:'workspace',cursor:page===1?undefined:observed?.next,page_size:100,reader_source_connections:this.readerSources(),...(workspaceId?{workspace_id:workspaceId}:{})}),value=>{
      const result=catalogBrowsePage(value);
      this.entries.update(rows=>[...new Map([...rows,...result.items].map(x=>[x.id,x])).values()]);
      this.childCursors.set(parentId,{page,next:result.next_cursor??null});
      pagination={ids:result.items.map(x=>x.id),page,next_cursor:result.next_cursor};
    });return done?pagination:null;
  }
  async loadResource(id: string): Promise<boolean> {
    const selectionRevision=++this.selectionRevision;this.selected.set(null);
    return this.action(
      async () => {
        const entry = await this.api().catalog.read(this.tenantId(), id,{reader_source_connections:this.readerSources()});
        if (this.workspaceId() && entry.workspace_id !== this.workspaceId())
          throw new Error('The resource is outside the selected workspace.');
        if (this.projectId() && entry.project_id !== this.projectId())
          throw new Error('The resource is outside the selected project.');
        return entry;
      },
      (entry) => {
        if(selectionRevision!==this.selectionRevision)return;
        this.selected.set(entry);
        if (!this.entries().some((x) => x.id === entry.id))
          this.entries.update((rows) => [...rows, entry]);
      },
    );
  }
}

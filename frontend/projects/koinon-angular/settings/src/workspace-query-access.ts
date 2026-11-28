// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  PendingTasks,
  computed,
  effect,
  inject,
  linkedSignal,
  signal,
  untracked,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import {
  KoinonButton,
  KoinonClientContext,
  KoinonFacade,
  KoinonTextPipe,
} from '@fireflyframework/koinon-angular';
import { KoinonError, type WorkspaceQueryAccess } from '@fireflyframework/koinon-sdk';

interface WorkspaceScope {
  tenant: string;
  workspace: string;
}

@Component({
  selector: 'ffk-workspace-query-access',
  imports: [FormsModule, KoinonTextPipe, KoinonButton],
  templateUrl: './workspace-query-access.html',
  styleUrl: './workspace-query-access.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class KoinonWorkspaceQueryAccess {
  private readonly f = inject(KoinonFacade);
  private readonly clients = inject(KoinonClientContext);
  private readonly tasks = inject(PendingTasks);
  private readonly lifetime = inject(DestroyRef);
  readonly workspaces = this.f.queryAccessWorkspaces;
  readonly selected = linkedSignal(() => {
    const workspaces = this.workspaces(),
      active = this.f.workspaceId();
    return (
      workspaces.find((row) => row.id === active)?.id ??
      (workspaces.length === 1 ? workspaces[0].id : '')
    );
  });
  readonly selectedWorkspace = computed(() =>
    this.workspaces().find((row) => row.id === this.selected()),
  );
  private readonly scope = computed(() => {
    const workspace = this.selectedWorkspace();
    if (!workspace) return null;
    return {
      tenant: workspace.tenant_id,
      workspace: workspace.id,
      context: this.f.context(),
      active: this.f.workspaceId(),
      client: this.clients.revision(),
    };
  });
  private sequence = 0;
  private readonly loaded = signal<{
    scope: WorkspaceScope;
    policy: WorkspaceQueryAccess;
  } | null>(null);
  readonly policy = computed(() => {
    const loaded = this.loaded();
    return loaded && loaded.scope === this.scope() ? loaded.policy : null;
  });
  readonly draft = signal(false);
  readonly dirty = computed(
    () => !!this.policy() && this.policy()!.allow_direct_sql !== this.draft(),
  );
  readonly busy = signal(false);
  readonly notice = signal('');
  readonly error = signal('');

  constructor() {
    effect(() => {
      this.scope();
      untracked(() => this.tasks.run(() => this.read()));
    });
  }

  private current(sequence: number, scope: WorkspaceScope | null) {
    return !this.lifetime.destroyed && sequence === this.sequence && scope === this.scope();
  }

  private accept(scope: WorkspaceScope, value: WorkspaceQueryAccess) {
    if (
      value?.tenant_id !== scope.tenant ||
      value.workspace_id !== scope.workspace ||
      typeof value.allow_direct_sql !== 'boolean' ||
      !Number.isSafeInteger(value.revision) ||
      value.revision < 0
    )
      throw new Error('Invalid workspace query access response');
    this.draft.set(value.allow_direct_sql);
    this.loaded.set({ scope, policy: value });
  }

  async read(conflict = false) {
    const scope = this.scope(),
      sequence = ++this.sequence;
    this.loaded.set(null);
    this.notice.set('');
    this.error.set('');
    this.busy.set(!!scope);
    if (!scope) return;
    try {
      const value = await this.clients
        .get()
        .workspaceQueryAccess.get(scope.tenant, scope.workspace);
      if (!this.current(sequence, scope)) return;
      this.accept(scope, value);
      if (conflict)
        this.notice.set(
          'Another administrator changed query access. Review the current setting before saving.',
        );
    } catch (error) {
      if (this.current(sequence, scope)) this.showError(error);
    } finally {
      if (this.current(sequence, scope)) this.busy.set(false);
    }
  }

  async save() {
    const scope = this.scope(),
      policy = this.policy();
    if (!scope || !policy || this.busy() || !this.dirty()) return;
    const sequence = ++this.sequence;
    this.busy.set(true);
    this.notice.set('');
    this.error.set('');
    try {
      const value = await this.clients
        .get()
        .workspaceQueryAccess.update(scope.tenant, scope.workspace, {
          allow_direct_sql: this.draft(),
          expected_revision: policy.revision,
        });
      if (!this.current(sequence, scope)) return;
      this.accept(scope, value);
      this.notice.set('Query access saved.');
    } catch (error) {
      if (!this.current(sequence, scope)) return;
      if (error instanceof KoinonError && error.status === 409) await this.read(true);
      else this.showError(error);
    } finally {
      if (this.current(sequence, scope)) this.busy.set(false);
    }
  }

  private showError(error: unknown) {
    this.loaded.set(null);
    this.error.set(
      error instanceof KoinonError && [401, 403, 404].includes(error.status)
        ? 'You do not have permission to manage query access for this workspace.'
        : 'Query access could not be confirmed. Reload the setting before editing.',
    );
  }
}

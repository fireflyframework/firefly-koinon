// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import {
  ChangeDetectionStrategy,
  Component,
  EventEmitter,
  computed,
  effect,
  input,
  untracked,
  OnDestroy,
  Output,
  PendingTasks,
  inject,
} from '@angular/core';
import {
  KoinonFacade,
  KoinonButton,
  KoinonIcon,
  KoinonSkeleton,
  KoinonTextPipe,
} from '@fireflyframework/koinon-angular/workbench/core';
import { KoinonSidePanel } from '@fireflyframework/koinon-angular/workbench/panels';
import type { RecordedDocumentReadInput } from '@fireflyframework/koinon-sdk';
import {
  KoinonRecordedDocumentSourceState,
  type RecordedSourceSelection,
} from './recorded-document-source-state';
import { registerKoinonSpanish } from '@fireflyframework/koinon-angular/workbench/core';
import { RECORDED_SOURCE_SPANISH } from './recorded-source-spanish';

registerKoinonSpanish(RECORDED_SOURCE_SPANISH);

@Component({
  selector: 'ffk-recorded-document-source',
  imports: [KoinonButton, KoinonIcon, KoinonSidePanel, KoinonSkeleton, KoinonTextPipe],
  providers: [KoinonRecordedDocumentSourceState],
  templateUrl: './recorded-document-source.html',
  styleUrl: './recorded-document-source.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class KoinonRecordedDocumentSource implements OnDestroy {
  readonly open = input(false);
  readonly selection = input<RecordedSourceSelection | null>(null);
  @Output() closed = new EventEmitter<void>();
  readonly state = inject(KoinonRecordedDocumentSourceState);
  private readonly tasks = inject(PendingTasks);
  private readonly facade = inject(KoinonFacade);
  private readonly readContext = computed<RecordedDocumentReadInput['context'] | null>(() => {
    const origin = this.selection()?.origin;
    return origin?.kind === 'share'
      ? { ...origin, reader_source_connections: this.facade.readerSources() }
      : (origin ?? null);
  });

  constructor() {
    effect(() => {
      const selection = this.open() ? this.selection() : null;
      const context = selection ? this.readContext() : null;
      untracked(() => {
        if (selection) this.tasks.run(() => this.state.open(selection.source, context));
        else this.state.clear();
      });
    });
  }
  retry() {
    const selection = this.selection();
    const context = this.readContext();
    if (selection && this.open()) this.tasks.run(() => this.state.open(selection.source, context));
  }
  close() {
    this.state.clear();
    this.closed.emit();
  }
  ngOnDestroy() {
    this.state.clear();
  }
}

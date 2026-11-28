// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  input,
  output,
  signal,
} from '@angular/core';
import { KoinonTextPipe } from '@fireflyframework/koinon-angular/workbench/core';
import type {
  ReplacementResolutionInput,
  SourceReplacementPreview,
} from '@fireflyframework/koinon-sdk';

/** Display only: raw locators remain the correspondence identity. */
export function tableLocation(
  locator: string,
): { kind: string; name?: string; header?: number; start?: number } | null {
  if (locator === 'root') return { kind: 'Whole file' };
  try {
    const colon = locator.indexOf(':');
    const kind = locator.slice(0, colon),
      value: unknown = JSON.parse(locator.slice(colon + 1));
    if (!Array.isArray(value) || typeof value[0] !== 'string' || !value[0]) return null;
    if (kind === 'json' && value.length === 1) return { kind: 'Data path', name: value[0] };
    if (kind !== 'worksheet') return null;
    if (value.length === 1) return { kind: 'Worksheet', name: value[0] };
    if (value.length === 3 && value.slice(1).every((n) => Number.isSafeInteger(n) && n >= 0))
      return { kind: 'Worksheet', name: value[0], header: value[1] + 1, start: value[2] + 1 };
  } catch {
    /* Unknown structure cannot identify a table safely. */
  }
  return null;
}
export function completeCorrespondence(
  preview: SourceReplacementPreview,
  choices: Record<string, string>,
  removed: string[],
): ReplacementResolutionInput | null {
  if (!preview.new_members.length || !preview.previous_members.length) return null;
  const used = preview.new_members.map((member) => choices[member.locator]);
  const prior = preview.previous_members.map((member) => member.table_id);
  const retained = used.filter((id) => id && id !== 'new');
  const accounted = [...retained, ...removed];
  if (
    used.some((id) => !id) ||
    new Set(accounted).size !== accounted.length ||
    accounted.length !== prior.length ||
    accounted.some((id) => !prior.includes(id)) ||
    new Set(preview.new_members.map((member) => member.locator)).size !== used.length
  )
    return null;
  return {
    object_id: preview.object_id,
    remote_version: preview.remote_version,
    content_sha256: preview.content_sha256,
    baseline_sha256: preview.baseline_sha256,
    new_locator_set_sha256: preview.new_locator_set_sha256,
    replacements: preview.new_members.map((member) => ({
      new_locator: member.locator,
      previous_table_id: choices[member.locator] === 'new' ? null : choices[member.locator],
    })),
    removed_table_ids: [...removed],
  };
}
@Component({
  selector: 'ffk-table-correspondence',
  imports: [KoinonTextPipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './table-correspondence.html',
  styleUrls: ['./source-controls.scss', './table-correspondence.scss'],
})
export class KoinonTableCorrespondence {
  readonly preview = input.required<SourceReplacementPreview>();
  readonly busy = input(false);
  readonly accepted = input(false);
  readonly selection = input<ReplacementResolutionInput | null>(null);
  readonly confirm = output<ReplacementResolutionInput>();
  readonly reviewCancelled = output<void>();
  readonly choices = signal<Record<string, string>>({});
  readonly removed = signal<string[]>([]);
  readonly location = tableLocation;
  selectedPrevious(locator: string) {
    return this.preview().previous_members.find(
      (member) => member.table_id === this.choices()[locator],
    );
  }
  readonly unmatched = computed(() =>
    this.preview().previous_members.filter(
      (member) => !Object.values(this.choices()).includes(member.table_id),
    ),
  );
  readonly retainedCount = computed(
    () => Object.values(this.choices()).filter((id) => id && id !== 'new').length,
  );
  readonly addedCount = computed(
    () => Object.values(this.choices()).filter((id) => id === 'new').length,
  );
  readonly identifiable = computed(() => {
    const preview = this.preview();
    return [preview.previous_members, preview.new_members].every((members) =>
      members.every((member) => {
        const place = tableLocation(member.locator);
        if ('ambiguous' in member && member.ambiguous && !place) return false;
        const sameName = members.filter((other) => other.name === member.name);
        return (
          sameName.length === 1 ||
          (!!place &&
            sameName.every(
              (other) =>
                other === member ||
                JSON.stringify(tableLocation(other.locator)) !== JSON.stringify(place),
            ))
        );
      }),
    );
  });
  readonly resolution = computed(() =>
    this.identifiable()
      ? completeCorrespondence(this.preview(), this.choices(), this.removed())
      : null,
  );
  constructor() {
    effect(() => {
      this.preview();
      const selected = this.selection();
      this.choices.set(
        selected
          ? Object.fromEntries(
              selected.replacements.map((member) => [
                member.new_locator,
                member.previous_table_id ?? 'new',
              ]),
            )
          : {},
      );
      this.removed.set(selected?.removed_table_ids ?? []);
    });
  }
  choose(locator: string, value: string) {
    this.choices.update((choices) => ({ ...choices, [locator]: value }));
    this.removed.set([]);
  }
  retire(id: string, checked: boolean) {
    this.removed.update((ids) =>
      checked ? [...new Set([...ids, id])] : ids.filter((value) => value !== id),
    );
  }
  submit() {
    const resolution = this.resolution();
    if (resolution && !this.busy() && !this.accepted()) this.confirm.emit(resolution);
  }
}

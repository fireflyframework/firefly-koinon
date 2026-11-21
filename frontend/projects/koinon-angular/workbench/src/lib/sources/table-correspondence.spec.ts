// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { TestBed } from '@angular/core/testing';
import type { SourceReplacementPreview } from '@fireflyframework/koinon-sdk';
import {
  KoinonTableCorrespondence,
  completeCorrespondence,
  tableLocation,
} from './table-correspondence';
const preview: SourceReplacementPreview = {
  object_id: 'object',
  remote_version: 'v2',
  mapping_revision: 4,
  processing_revision: 'process',
  content_sha256: 'content',
  baseline_sha256: 'baseline',
  new_locator_set_sha256: 'locators',
  parser_fingerprint: 'parser',
  previous_members: [
    {
      table_id: 'one',
      catalog_table_id: 'catalog-one',
      locator: 'worksheet:["Sales",0,1]',
      name: 'Sales',
    },
    {
      table_id: 'two',
      catalog_table_id: 'catalog-two',
      locator: 'worksheet:["Sales",10,11]',
      name: 'Sales',
    },
  ],
  new_members: [
    { locator: 'worksheet:["Current"]', name: 'Current', ambiguous: false },
    { locator: 'worksheet:["New"]', name: 'New', ambiguous: false },
  ],
};
async function mount() {
  const fixture = TestBed.createComponent(KoinonTableCorrespondence);
  fixture.componentRef.setInput('preview', structuredClone(preview));
  fixture.detectChanges();
  await fixture.whenStable();
  return fixture;
}
it('requires every incoming choice and explicit removal, then emits the exact retain/add/remove binding', async () => {
  const fixture = await mount(),
    component = fixture.componentInstance;
  const accepted: unknown[] = [];
  component.confirm.subscribe((value) => accepted.push(value));
  const button = () => fixture.nativeElement.querySelector('button.primary') as HTMLButtonElement;
  expect(button().disabled).toBe(true);
  const select = fixture.nativeElement.querySelectorAll('select') as NodeListOf<HTMLSelectElement>;
  select[0].value = 'one';
  select[0].dispatchEvent(new Event('change'));
  select[1].value = 'new';
  select[1].dispatchEvent(new Event('change'));
  fixture.detectChanges();
  expect(button().disabled).toBe(true);
  const checkbox = fixture.nativeElement.querySelector('input[type=checkbox]') as HTMLInputElement;
  checkbox.checked = true;
  checkbox.dispatchEvent(new Event('change'));
  fixture.detectChanges();
  expect(button().disabled).toBe(false);
  button().click();
  expect(accepted).toEqual([
    {
      object_id: 'object',
      remote_version: 'v2',
      content_sha256: 'content',
      baseline_sha256: 'baseline',
      new_locator_set_sha256: 'locators',
      replacements: [
        { new_locator: 'worksheet:["Current"]', previous_table_id: 'one' },
        { new_locator: 'worksheet:["New"]', previous_table_id: null },
      ],
      removed_table_ids: ['two'],
    },
  ]);
  expect(fixture.nativeElement.textContent).toContain('Tables removed: 1');
});
it('rejects duplicate prior identity and missing removal even when submitted without native controls', () => {
  expect(
    completeCorrespondence(
      preview,
      { 'worksheet:["Current"]': 'one', 'worksheet:["New"]': 'one' },
      ['two'],
    ),
  ).toBeNull();
  expect(
    completeCorrespondence(
      preview,
      { 'worksheet:["Current"]': 'one', 'worksheet:["New"]': 'new' },
      [],
    ),
  ).toBeNull();
});
it('distinguishes duplicate table names by worksheet and human row numbers without exposing raw locators', async () => {
  const fixture = await mount();
  const options = [...fixture.nativeElement.querySelectorAll('select:first-of-type option')].map(
    (option: unknown) => (option as HTMLOptionElement).textContent,
  );
  expect(options.join(' ')).toContain('Header row 1');
  expect(options.join(' ')).toContain('Header row 11');
  expect(fixture.nativeElement.textContent).not.toContain('worksheet:');
  expect(tableLocation('worksheet:["Sales",-1,2]')).toBeNull();
  expect(tableLocation('unknown:["Sales"]')).toBeNull();
});
it('clears choices and removal acknowledgments when a new preview arrives', async () => {
  const fixture = await mount(),
    component = fixture.componentInstance;
  component.choose('worksheet:["Current"]', 'one');
  component.choose('worksheet:["New"]', 'new');
  component.retire('two', true);
  expect(component.resolution()).not.toBeNull();
  fixture.componentRef.setInput('preview', { ...preview, baseline_sha256: 'changed' });
  fixture.detectChanges();
  await fixture.whenStable();
  expect(component.resolution()).toBeNull();
  expect(component.removed()).toEqual([]);
});
it('blocks indistinguishable names with unknown structural context', async () => {
  const fixture = await mount();
  fixture.componentRef.setInput('preview', {
    ...preview,
    previous_members: preview.previous_members.map((member, index) => ({
      ...member,
      locator: 'unknown-' + index,
    })),
  });
  fixture.detectChanges();
  await fixture.whenStable();
  expect(fixture.nativeElement.textContent).toContain('cannot be distinguished safely');
  expect(fixture.componentInstance.resolution()).toBeNull();
});
it('blocks an ambiguous incoming table whose locator has no supported structure', async () => {
  const fixture = await mount();
  fixture.componentRef.setInput('preview', {
    ...preview,
    new_members: [{ locator: 'unknown', name: 'Unique name', ambiguous: true }],
  });
  fixture.detectChanges();
  await fixture.whenStable();
  expect(fixture.componentInstance.identifiable()).toBe(false);
});
it('does not treat differently encoded locators with identical visible context as distinguishable', async () => {
  const fixture = await mount();
  fixture.componentRef.setInput('preview', {
    ...preview,
    previous_members: [
      { ...preview.previous_members[0], locator: 'worksheet:["Sales"]' },
      { ...preview.previous_members[1], locator: 'worksheet:[ "Sales" ]' },
    ],
  });
  fixture.detectChanges();
  await fixture.whenStable();
  expect(fixture.componentInstance.identifiable()).toBe(false);
});
it('refuses an empty preview instead of treating no choices as complete approval', () => {
  expect(
    completeCorrespondence({ ...preview, previous_members: [], new_members: [] }, {}, []),
  ).toBeNull();
});

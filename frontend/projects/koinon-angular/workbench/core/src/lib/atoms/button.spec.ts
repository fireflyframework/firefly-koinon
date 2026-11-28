// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { expect, it } from 'vitest';
import { KoinonButton } from './button';

@Component({
  imports: [KoinonButton],
  template: '<ffk-button icon="check" [label]="label()">@if (!label()) {Save changes}</ffk-button>',
})
class ButtonHost {
  readonly label = signal('');
}

it('removes the native tooltip when the button returns to its visible label', () => {
  const fixture = TestBed.createComponent(ButtonHost);
  fixture.detectChanges();
  const button: HTMLButtonElement = fixture.nativeElement.querySelector('button');
  expect(button.textContent?.trim()).toBe('Save changes');
  expect(button.getAttribute('title')).toBeNull();

  fixture.componentInstance.label.set('Confirm save');
  fixture.detectChanges();
  expect(button.textContent?.trim()).toBe('');
  expect(button.getAttribute('aria-label')).toBe('Confirm save');
  expect(button.title).toBe('Confirm save');

  fixture.componentInstance.label.set('');
  fixture.detectChanges();
  expect(button.textContent?.trim()).toBe('Save changes');
  expect(button.getAttribute('aria-label')).toBeNull();
  expect(button.getAttribute('title')).toBeNull();
});

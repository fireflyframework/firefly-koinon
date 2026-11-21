// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import {
  archiveInfo,
  prepareLock,
  verifyInstalled,
  verifyInstalledGraph,
  verifyLock,
} from './smoke-consumer.mjs';

const angular = '@fireflyframework/koinon-angular';
const sdk = '@fireflyframework/koinon-sdk';

function fixture(t) {
  const root = mkdtempSync(join(process.env.TMPDIR || tmpdir(), 'koinon-consumer-test-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  function archive(name, version = '26.11.12', body = 'export const value = 42;\n') {
    const folder = join(root, name.split('/')[1]);
    mkdirSync(join(folder, 'package'), { recursive: true });
    writeFileSync(join(folder, 'package/package.json'), JSON.stringify({ name, version }));
    writeFileSync(join(folder, 'package/index.js'), body);
    const path = join(root, name.split('/')[1] + '.tgz');
    execFileSync('tar', ['-czf', path, '-C', folder, 'package']);
    return archiveInfo(path, name, '26.11.12');
  }
  return { root, archive };
}

function sourceLock() {
  const dependencies = { [angular]: 'file:old-angular.tgz', [sdk]: 'file:../../../sdk/typescript' };
  return {
    manifest: { name: 'consumer', version: '1.0.0', dependencies },
    lock: {
      lockfileVersion: 3,
      packages: {
        '': { name: 'consumer', version: '1.0.0', dependencies },
        ['node_modules/' + angular]: {
          version: '26.11.12',
          resolved: 'file:old-angular.tgz',
          integrity: 'sha512-old',
        },
        ['node_modules/' + sdk]: { resolved: '../../../sdk/typescript', link: true },
        '../../../sdk/typescript': { name: sdk, version: '26.11.12' },
        'node_modules/registry-package': {
          version: '1.2.3',
          resolved: 'https://registry.npmjs.org/registry-package/-/registry-package-1.2.3.tgz',
          integrity: 'sha512-registry',
          optional: true,
          os: ['linux'],
          cpu: ['x64'],
          libc: ['glibc'],
        },
      },
    },
  };
}

test('replaces only product archive identities and preserves registry platform metadata', (t) => {
  const { archive } = fixture(t);
  const before = sourceLock();
  const original = structuredClone(before);
  const archives = [archive(angular), archive(sdk)];
  const after = prepareLock(before.manifest, before.lock, archives);
  assert.deepEqual(before, original);
  assert.deepEqual(
    after.lock.packages['node_modules/registry-package'],
    original.lock.packages['node_modules/registry-package'],
  );
  assert.equal(after.lock.packages['../../../sdk/typescript'], undefined);
  for (const item of archives) {
    const locked = after.lock.packages['node_modules/' + item.manifest.name];
    assert.equal(locked.integrity, item.integrity);
    assert.equal(locked.resolved, 'file:' + item.path);
    assert.equal(locked.link, undefined);
  }
});

test('rejects a mismatched archive name or release version', (t) => {
  const { root, archive } = fixture(t);
  const item = archive(angular);
  assert.throws(() => archiveInfo(item.path, sdk, '26.11.12'), /package name/);
  assert.throws(() => archiveInfo(item.path, angular, '26.11.13'), /release version/);
  assert.throws(() => archive(sdk, '26.11.13'), /release version/);
  assert.ok(readFileSync(join(root, 'koinon-sdk.tgz')).length > 0);
});

test('rejects a product dependency change requiring a reviewed lock update', (t) => {
  const { archive } = fixture(t);
  const before = sourceLock();
  const one = archive(angular);
  one.manifest.dependencies = { surprise: '1.0.0' };
  assert.throws(
    () => prepareLock(before.manifest, before.lock, [one, archive(sdk)]),
    /dependency contract/,
  );
});

test('detects registry version or integrity drift after installation', (t) => {
  const { root } = fixture(t);
  const expected = sourceLock().lock;
  writeFileSync(join(root, 'package-lock.json'), JSON.stringify(expected));
  verifyLock(root, expected);
  for (const change of [{ version: '1.2.4' }, { integrity: 'sha512-other' }, { libc: ['musl'] }]) {
    const drifted = structuredClone(expected);
    Object.assign(drifted.packages['node_modules/registry-package'], change);
    writeFileSync(join(root, 'package-lock.json'), JSON.stringify(drifted));
    assert.throws(() => verifyLock(root, expected), /lock changed/);
  }
});

test('verifies every installed archive byte and rejects changed or extra files', (t) => {
  const { root, archive } = fixture(t);
  const item = archive(sdk);
  const installed = join(root, 'node_modules', sdk);
  mkdirSync(installed, { recursive: true });
  for (const [path, bytes] of item.files) writeFileSync(join(installed, path), bytes);
  verifyInstalled(root, [item]);
  writeFileSync(join(installed, 'index.js'), 'tampered');
  assert.throws(() => verifyInstalled(root, [item]), /payload differs/);
  writeFileSync(join(installed, 'index.js'), item.files.get('index.js'));
  writeFileSync(join(installed, 'unexpected.js'), 'extra');
  assert.throws(() => verifyInstalled(root, [item]), /file inventory/);
});

test('rejects installed registry drift even when the input lock was preserved', (t) => {
  const { root } = fixture(t);
  const expected = {
    packages: {
      '': {},
      'node_modules/registry-package': {
        version: '1.2.3',
        integrity: 'sha512-reviewed',
        resolved: 'https://registry.npmjs.org/example.tgz',
      },
    },
  };
  mkdirSync(join(root, 'node_modules'));
  const actual = {
    packages: {
      'node_modules/registry-package': structuredClone(
        expected.packages['node_modules/registry-package'],
      ),
    },
  };
  writeFileSync(join(root, 'node_modules/.package-lock.json'), JSON.stringify(actual));
  verifyInstalledGraph(root, expected);
  actual.packages['node_modules/registry-package'].integrity = 'sha512-replaced';
  writeFileSync(join(root, 'node_modules/.package-lock.json'), JSON.stringify(actual));
  assert.throws(() => verifyInstalledGraph(root, expected), /Installed dependency differs/);
});

test('rejects archive links before the installer can use them', (t) => {
  const { root, archive } = fixture(t);
  const item = archive(sdk);
  symlinkSync('/outside', join(root, 'koinon-sdk/package/link'));
  execFileSync('tar', ['-czf', item.path, '-C', join(root, 'koinon-sdk'), 'package']);
  assert.throws(() => archiveInfo(item.path, sdk, '26.11.12'), /link or special file/);
});

test('accepts npm product path normalization but rejects another archive location', (t) => {
  const { root } = fixture(t);
  const key = 'node_modules/' + angular;
  const expected = {
    packages: {
      '': {},
      [key]: {
        version: '26.11.12',
        resolved: 'file:' + join(root, 'artifacts/angular.tgz'),
        integrity: 'sha512-reviewed',
      },
    },
  };
  mkdirSync(join(root, 'node_modules'));
  const actual = {
    packages: { [key]: { ...expected.packages[key], resolved: 'file:artifacts/angular.tgz' } },
  };
  writeFileSync(join(root, 'node_modules/.package-lock.json'), JSON.stringify(actual));
  verifyInstalledGraph(root, expected);
  actual.packages[key].resolved = 'file:artifacts/other.tgz';
  writeFileSync(join(root, 'node_modules/.package-lock.json'), JSON.stringify(actual));
  assert.throws(() => verifyInstalledGraph(root, expected), /Installed dependency differs/);
});

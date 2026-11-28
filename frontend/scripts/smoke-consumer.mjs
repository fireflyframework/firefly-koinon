// Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  cpSync,
  lstatSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { isDeepStrictEqual, parseArgs } from 'node:util';

const productNames = ['@fireflyframework/koinon-angular', '@fireflyframework/koinon-sdk'];
const dependencyFields = [
  'dependencies',
  'optionalDependencies',
  'peerDependencies',
  'peerDependenciesMeta',
];
const frontend = fileURLToPath(new URL('../', import.meta.url));
const json = (path) => JSON.parse(readFileSync(path, 'utf8'));
const requireValue = (condition, message) => {
  if (!condition) throw new Error(message);
};

/** Read the same archive bytes for hashing, metadata admission and payload verification. */
export function archiveInfo(path, expectedName, version) {
  const bytes = readFileSync(path);
  requireValue(bytes.length <= 64 * 1024 * 1024, 'Product archive exceeds 64 MiB');
  const tar = (args) => execFileSync('tar', args, { input: bytes, maxBuffer: 64 * 1024 * 1024 });
  const types = tar(['-tvzf', '-']).toString('utf8').trim().split('\n');
  requireValue(
    types.every((line) => line.startsWith('-') || line.startsWith('d')),
    'Product archive contains a link or special file',
  );
  const names = tar(['-tzf', '-']).toString('utf8').trim().split('\n');
  requireValue(names.length <= 10000, 'Product archive has too many members');
  const files = new Map();
  let total = 0;
  for (const name of names) {
    requireValue(
      name.startsWith('package/') && !name.split('/').includes('..') && !name.includes('\\'),
      'Unsafe archive member',
    );
    if (name.endsWith('/')) continue;
    const relative = name.slice('package/'.length);
    requireValue(relative && !files.has(relative), 'Duplicate archive member');
    const content = tar(['-xOzf', '-', name]);
    total += content.length;
    requireValue(total <= 128 * 1024 * 1024, 'Product archive payload exceeds 128 MiB');
    files.set(relative, content);
  }
  const manifest = JSON.parse(files.get('package.json')?.toString('utf8') || 'null');
  requireValue(manifest?.name === expectedName, 'Unexpected archive package name: ' + expectedName);
  requireValue(manifest.version === version, 'Unexpected archive release version: ' + expectedName);
  return {
    path: resolve(path),
    sourcePath: resolve(path),
    bytes,
    manifest,
    files,
    integrity: 'sha512-' + createHash('sha512').update(bytes).digest('base64'),
  };
}

/** Replace the two intentional product inputs without asking npm to resolve dependencies. */
export function prepareLock(manifest, lock, archives) {
  requireValue(
    lock.lockfileVersion === 3 && lock.packages?.[''],
    'A reviewed npm v3 consumer lock is required',
  );
  requireValue(
    isDeepStrictEqual(manifest.dependencies, lock.packages[''].dependencies),
    'Consumer manifest and lock dependencies differ',
  );
  requireValue(
    isDeepStrictEqual(manifest.devDependencies, lock.packages[''].devDependencies),
    'Consumer manifest and lock devDependencies differ',
  );
  requireValue(
    isDeepStrictEqual(archives.map((item) => item.manifest.name).sort(), [...productNames].sort()),
    'Exactly the Angular and SDK archives are required',
  );
  const next = { manifest: structuredClone(manifest), lock: structuredClone(lock) };
  for (const item of archives) {
    const name = item.manifest.name;
    const key = 'node_modules/' + name;
    const previous = lock.packages[key];
    requireValue(previous, 'Product is absent from reviewed consumer lock: ' + name);
    const contract = previous.link ? lock.packages[previous.resolved] : previous;
    requireValue(contract, 'Missing linked product lock metadata: ' + name);
    for (const field of dependencyFields) {
      requireValue(
        isDeepStrictEqual(contract[field] || {}, item.manifest[field] || {}),
        'Product dependency contract changed; review and update the consumer lock: ' +
          name +
          ' ' +
          field,
      );
    }
    const reference = 'file:' + item.path;
    next.manifest.dependencies[name] = reference;
    next.lock.packages[''].dependencies[name] = reference;
    const entry = {
      version: item.manifest.version,
      resolved: reference,
      integrity: item.integrity,
    };
    for (const field of ['license', 'engines', ...dependencyFields]) {
      if (item.manifest[field] !== undefined) entry[field] = item.manifest[field];
    }
    next.lock.packages[key] = entry;
    if (previous.link) delete next.lock.packages[previous.resolved];
  }
  return next;
}

export function verifyLock(host, expected) {
  requireValue(
    isDeepStrictEqual(json(join(host, 'package-lock.json')), expected),
    'Consumer lock changed during verification',
  );
}

function fileInventory(folder, prefix = '') {
  const result = [];
  for (const name of readdirSync(folder)) {
    const path = join(folder, name),
      relative = prefix + name,
      stat = lstatSync(path);
    requireValue(!stat.isSymbolicLink(), 'Installed product contains a symbolic link: ' + relative);
    if (stat.isDirectory()) result.push(...fileInventory(path, relative + '/'));
    else {
      requireValue(stat.isFile(), 'Unexpected installed product file type');
      result.push(relative);
    }
  }
  return result.sort();
}

export function verifyInstalled(host, archives) {
  for (const item of archives) {
    const installed = join(host, 'node_modules', item.manifest.name);
    requireValue(!lstatSync(installed).isSymbolicLink(), 'Product installed as a source link');
    requireValue(
      isDeepStrictEqual(fileInventory(installed), [...item.files.keys()].sort()),
      'Installed product file inventory differs: ' + item.manifest.name,
    );
    for (const [path, bytes] of item.files) {
      requireValue(
        readFileSync(join(installed, path)).equals(bytes),
        'Installed product payload differs: ' + item.manifest.name + '/' + path,
      );
    }
    requireValue(
      readFileSync(item.path).equals(item.bytes),
      'Input archive changed during verification',
    );
    requireValue(
      readFileSync(item.sourcePath).equals(item.bytes),
      'Original archive changed during verification',
    );
  }
}

export function verifyInstalledGraph(host, expected) {
  const actual = json(join(host, 'node_modules/.package-lock.json'));
  for (const [name, entry] of Object.entries(actual.packages)) {
    const reviewed = expected.packages[name];
    const product = productNames.some((productName) => name === 'node_modules/' + productName);
    // npm writes run-local product archives relative to the host in its hidden lock.
    const sameArchive =
      product &&
      entry.resolved?.startsWith('file:') &&
      reviewed?.resolved?.startsWith('file:') &&
      resolve(host, entry.resolved.slice(5)) === resolve(host, reviewed.resolved.slice(5));
    const compared = sameArchive ? { ...entry, resolved: reviewed.resolved } : entry;
    requireValue(
      isDeepStrictEqual(compared, reviewed),
      'Installed dependency differs from reviewed lock: ' + name,
    );
  }
  for (const [name, entry] of Object.entries(expected.packages)) {
    if (name && !entry.optional)
      requireValue(actual.packages[name], 'Locked dependency was not installed: ' + name);
  }
}

function pack(folder, destination) {
  const [result] = JSON.parse(
    execFileSync(
      'npm',
      ['pack', folder, '--ignore-scripts', '--pack-destination', destination, '--json'],
      { encoding: 'utf8' },
    ),
  );
  return join(destination, result.filename);
}

export function main(argv = process.argv.slice(2)) {
  const { values } = parseArgs({
    args: argv,
    options: {
      'angular-archive': { type: 'string' },
      'sdk-archive': { type: 'string' },
      host: { type: 'string' },
      'work-dir': { type: 'string' },
      version: { type: 'string' },
      help: { type: 'boolean' },
    },
  });
  if (values.help) {
    console.log(
      'Usage: node smoke-consumer.mjs [--angular-archive FILE --sdk-archive FILE --version VERSION] [--host FIXTURE] [--work-dir NEW_DIRECTORY]\nWithout archives, pack the current built Angular library and SDK. Install the reviewed dependency graph with npm ci, verify both complete payloads, and build an isolated host. A failed run retains its directory for diagnosis; retry with a new directory.',
    );
    return;
  }
  requireValue(
    Boolean(values['angular-archive']) === Boolean(values['sdk-archive']),
    'Supply both product archives together',
  );
  const fixture = resolve(values.host || join(frontend, 'smoke/angular-host'));
  const work = values['work-dir']
    ? resolve(values['work-dir'])
    : mkdtempSync(join(tmpdir(), 'koinon-consumer-'));
  if (values['work-dir']) mkdirSync(work);
  console.log('Consumer verification directory: ' + work);
  const version = values.version || json(join(frontend, 'package.json')).version;
  requireValue(/^\d{2}\.\d{1,2}\.\d+$/.test(version), 'A final CalVer release version is required');
  const artifactFolder = join(work, 'artifacts');
  mkdirSync(artifactFolder);
  const paths = values['angular-archive']
    ? [values['angular-archive'], values['sdk-archive']]
    : [
        pack(join(frontend, 'dist/koinon-angular'), artifactFolder),
        pack(join(frontend, '../sdk/typescript'), artifactFolder),
      ];
  const archives = paths.map((path, index) => archiveInfo(path, productNames[index], version));
  // Pin a run-local copy, so an external rebuild cannot alter npm's input.
  for (const [index, item] of archives.entries()) {
    item.path = join(artifactFolder, 'product-' + index + '.tgz');
    writeFileSync(item.path, item.bytes, { flag: 'wx', mode: 0o600 });
  }
  const originalManifest = readFileSync(join(fixture, 'package.json'));
  const originalLock = readFileSync(join(fixture, 'package-lock.json'));
  const prepared = prepareLock(JSON.parse(originalManifest), JSON.parse(originalLock), archives);
  const host = join(work, 'host');
  mkdirSync(host);
  for (const name of ['src', 'angular.json', 'tsconfig.json'])
    cpSync(join(fixture, name), join(host, name), { recursive: true });
  writeFileSync(join(host, 'package.json'), JSON.stringify(prepared.manifest, null, 2) + '\n');
  writeFileSync(join(host, 'package-lock.json'), JSON.stringify(prepared.lock, null, 2) + '\n');
  const env = { ...process.env, CI: 'true', NG_CLI_ANALYTICS: 'false' };
  execFileSync('npm', ['ci', '--ignore-scripts', '--no-audit', '--no-fund'], {
    cwd: host,
    env,
    stdio: 'inherit',
  });
  verifyLock(host, prepared.lock);
  verifyInstalledGraph(host, prepared.lock);
  verifyInstalled(host, archives);
  execFileSync('npm', ['run', 'build'], { cwd: host, env, stdio: 'inherit' });
  verifyLock(host, prepared.lock);
  verifyInstalledGraph(host, prepared.lock);
  verifyInstalled(host, archives);
  requireValue(
    readFileSync(join(fixture, 'package.json')).equals(originalManifest) &&
      readFileSync(join(fixture, 'package-lock.json')).equals(originalLock),
    'Source consumer fixture changed during verification',
  );
  writeFileSync(
    join(work, 'consumer-receipt.json'),
    JSON.stringify(
      {
        version,
        status: 'passed',
        archives: archives.map((item) => ({ name: item.manifest.name, integrity: item.integrity })),
        source_lock_sha256: createHash('sha256').update(originalLock).digest('hex'),
        third_party_graph: 'unchanged',
        installed_payloads: 'exact',
      },
      null,
      2,
    ) + '\n',
  );
  console.log('Consumer dependency graph and both complete product archives verified.');
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();

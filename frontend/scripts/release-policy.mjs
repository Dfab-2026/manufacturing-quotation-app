import { readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { createHash } from 'node:crypto';

// Release policy intentionally follows the application's committed framework
// generation. CI/Vercel must install the checked-in lockfile exactly and must
// not force a framework-major migration during deployment.
export const TARGET_RUNTIME = Object.freeze({ next: '16.4.6', react: '19.3.1', 'react-dom': '19.3.1' });
export const TARGET_OVERRIDES = Object.freeze({});
export const TARGET_TYPES = Object.freeze({ '@types/react': '19.3.0', '@types/react-dom': '19.3.0' });
const versionParts = value => /^\d+\.\d+\.\d+$/.test(String(value)) ? String(value).split('.').map(Number) : [];
export function supportedNext(value) {
  const [major, minor, patch] = versionParts(value);
  return major === 16 && (minor > 4 || (minor === 4 && patch >= 6));
}
export function supportedReact(value) {
  const [major, minor, patch] = versionParts(value);
  return major === 19 && (minor > 3 || (minor === 3 && patch >= 1));
}
export function nodeSupported(value) {
  return [22, 24].includes(Number(String(value).split('.')[0]));
}
export function lockVersion(lock, name) { return lock?.packages?.[`node_modules/${name}`]?.version || ''; }
export const CHECKED_PACKAGES = ['next', 'react', 'react-dom', '@types/react', '@types/react-dom', '@types/node', 'typescript', 'occt-import-js', 'ag-grid-community', 'ag-grid-react', 'three'];
export function releaseLockReady(manifest, lock) {
  if (lock?.lockfileVersion !== 3 || lock?.name !== manifest?.name || lock?.version !== manifest?.version) return false;
  const rootMetadata = lock?.packages?.[''];
  if (rootMetadata?.name !== manifest?.name || rootMetadata?.version !== manifest?.version ||
      rootMetadata?.engines?.node !== manifest?.engines?.node) return false;
  const react = lockVersion(lock, 'react');
  if (!supportedNext(lockVersion(lock, 'next')) || !supportedReact(react) || react !== lockVersion(lock, 'react-dom')) return false;
  if (!['@types/react', '@types/react-dom'].every(name => versionParts(lockVersion(lock,name))[0] === 19)) return false;
  const root = lock?.packages?.[''];
  if (!root) return false;
  // npm ci verifies the full graph. This early check catches manifest/lock drift
  // without contacting the registry or rewriting dependency files.
  for (const group of ['dependencies', 'devDependencies']) {
    const expected = manifest?.[group] || {}, actual = root[group] || {};
    if (Object.keys(expected).length !== Object.keys(actual).length || Object.entries(expected).some(([k,v]) => actual[k] !== v)) return false;
  }
  for (const [name, spec] of Object.entries({...manifest.dependencies, ...manifest.devDependencies})) {
    const installed = lockVersion(lock, name);
    if (!installed || (versionParts(spec).length && installed !== spec)) return false;
  }
  return true;
}

// A failed npm ci can leave package directories and even package.json files.
// Do not mistake those for a complete runtime or let a stale CAD asset pass.
export const REQUIRED_RUNTIME_FILES = Object.freeze([
  'node_modules/next/dist/bin/next',
  'node_modules/typescript/bin/tsc',
  'node_modules/typescript/lib/typescript.js',
  'node_modules/react/index.js',
  'node_modules/react-dom/index.js',
  'node_modules/@types/node/index.d.ts',
  'node_modules/@types/react/index.d.ts',
  'node_modules/@types/react-dom/index.d.ts',
  'node_modules/ag-grid-community/styles/ag-grid.css',
  'node_modules/ag-grid-community/styles/ag-theme-quartz.css',
  'node_modules/three/build/three.module.js',
]);
const CAD_FILES = ['occt-import-js.js', 'occt-import-js.wasm'];
const nonempty = path => { try { const stat = statSync(path); return stat.isFile() && stat.size > 0; } catch { return false; } };
const hash = path => createHash('sha256').update(readFileSync(path)).digest('hex');
export function installedRuntimeIssues(cwd, lock) {
  const issues = [];
  for (const [key, meta] of Object.entries(lock.packages || {})) {
    if (!key || meta.optional) continue; // platform-dependent optional packages are handled by npm/Next
    if (!key.startsWith('node_modules/') || key.split('/').includes('..')) { issues.push(`Invalid lock path: ${key}`); continue; }
    try {
      const actual = JSON.parse(readFileSync(join(cwd, key, 'package.json'), 'utf8'));
      if (actual.version !== meta.version) issues.push(`${key}: expected ${meta.version}, found ${actual.version}`);
    } catch { issues.push(`${key}: package missing or incomplete`); }
  }
  for (const key of REQUIRED_RUNTIME_FILES) if (!nonempty(join(cwd, key))) issues.push(`${key}: missing or empty`);
  for (const name of CAD_FILES) {
    const source = join(cwd, 'node_modules/occt-import-js/dist', name);
    const target = join(cwd, 'public/vendor/occt', name);
    try {
      if (!nonempty(source) || !nonempty(target) || hash(source) !== hash(target)) issues.push(`CAD runtime ${name}: missing or does not match installed package`);
    } catch { issues.push(`CAD runtime ${name}: could not verify`); }
  }
  return issues;
}
export function migrationManifest(manifest) {
  return { ...manifest, dependencies: { ...manifest.dependencies, ...TARGET_RUNTIME }, devDependencies: { ...manifest.devDependencies, ...TARGET_TYPES } };
}

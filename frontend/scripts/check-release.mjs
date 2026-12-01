import { fileURLToPath } from 'node:url';
import { readFileSync } from 'node:fs';
import { installedRuntimeIssues, lockVersion, nodeSupported, releaseLockReady } from './release-policy.mjs';
const readJSON = path=>JSON.parse(readFileSync(path,'utf8'));
try {
  const manifest=readJSON(new URL('../package.json',import.meta.url));
  const lock=readJSON(new URL('../package-lock.json',import.meta.url));
  if(!nodeSupported(process.versions.node)) throw new Error(`Use Node.js 22 or 24 LTS; found ${process.version}.`);
  if(!releaseLockReady(manifest,lock)) throw new Error('Unsupported or inconsistent dependency lock. Run npm run release:install.');
  const issues=installedRuntimeIssues(fileURLToPath(new URL('../',import.meta.url)),lock);
  if(issues.length) throw new Error('Incomplete dependency installation. Run npm run release:install.\n'+issues.join('\n'));
  console.log(`Next.js ${lockVersion(lock,'next')}: dependency security baseline and lockfile check passed.`);
} catch(error){ console.error(`Release blocked: ${error.message}`); process.exitCode=1; }

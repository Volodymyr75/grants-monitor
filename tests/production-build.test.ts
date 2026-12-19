import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

test('emitted JavaScript entry loads all API dependencies', () => {
  const root = fileURLToPath(new URL('../', import.meta.url));
  const directory = mkdtempSync(join(root, '.api-emit-test-'));
  try {
    execFileSync(process.execPath, [join(root, 'node_modules/typescript/bin/tsc'), '--project', join(root, 'tsconfig.json'), '--noEmit', 'false', '--outDir', directory], {cwd:root});
    const entry = pathToFileURL(join(directory, 'api/index.js')).href;
    const output = execFileSync(process.execPath, ['--input-type=module', '-e', `
      import api from ${JSON.stringify(entry)};
      const response = await api.fetch(new Request('https://catalog.test/api/status'));
      console.log(JSON.stringify({status:response.status,body:await response.json()}));
    `], {cwd:root,env:{...process.env,DATABASE_URL:''},encoding:'utf8'});
    assert.deepEqual(JSON.parse(output), {status:503,body:{error:'Базу даних не підключено.'}});
  } finally {
    rmSync(directory, {recursive:true,force:true});
  }
});

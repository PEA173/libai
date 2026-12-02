import fs from 'node:fs';
const rows = fs
  .readFileSync(new URL('../../../docs/全站实机验收-20261114/evidence/l1-routes.jsonl', import.meta.url), 'utf-8')
  .trim()
  .split('\n')
  .map((l) => JSON.parse(l));
for (const r of rows) {
  const api = (r.apiErrors || []).map((e) => `${e.status} ${e.url}`).join(', ');
  console.log(
    `${r.id.padEnd(28)} ${String(r.ms).padStart(6)}ms  ${r.heading.slice(0, 60).replace(/\s+/g, ' ')}  [console=${(r.consoleErrors || []).length}] [api=${api}]`,
  );
}

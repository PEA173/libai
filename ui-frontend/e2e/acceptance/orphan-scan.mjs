// 入口/接口对账：前端调用的 API vs 后端 OpenAPI；已登记路由 vs 源码引用
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..', '..');
const SRC = path.join(ROOT, 'ui-frontend', 'src');
const EVIDENCE = path.join(ROOT, 'docs', '全站实机验收-20261114', 'evidence');

function walk(dir, acc = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (['__tests__', 'node_modules', 'dist'].includes(entry.name)) continue;
      walk(p, acc);
    } else if (/\.(ts|tsx)$/.test(entry.name)) acc.push(p);
  }
  return acc;
}

const files = walk(SRC);
const fileText = new Map(files.map((f) => [f, fs.readFileSync(f, 'utf-8')]));

// ---------- 1. 后端 OpenAPI ----------
const spec = await (await fetch('http://127.0.0.1:8123/openapi.json')).json();
const backend = Object.keys(spec.paths || {});
const norm = (p) =>
  p
    .replace(/^\/api(?=\/|$)/, '')
    .replace(/\/+$/, '')
    .replace(/\{[^}]+\}/g, ':p')
    .toLowerCase() || '/';
const backendSet = new Set(backend.map(norm));

// ---------- 2. 前端 API 调用字符串 ----------
const apiCalls = [];
const strRe = /['"`](\/[a-zA-Z0-9_\-{}$\/.]*)['"`]/g;
for (const [file, text] of fileText) {
  if (!/src[\\/]api[\\/]/.test(file) && !/\/api\//.test(text)) continue;
  let m;
  while ((m = strRe.exec(text))) {
    let s = m[1];
    if (s.length < 3 || s.startsWith('//')) continue;
    if (/\.(png|svg|jpg|css|ts|tsx|json|md)$/i.test(s)) continue;
    if (s.startsWith('/src/') || s.startsWith('/node_modules/')) continue;
    if (!/[a-zA-Z]/.test(s)) continue;
    apiCalls.push({ file: path.relative(ROOT, file), raw: s });
  }
}
// 去重 + 归一化（模板变量 -> :p）
const uniq = new Map();
for (const c of apiCalls) {
  const cleaned = c.raw.replace(/\$\{[^}]+\}/g, ':p').replace(/^\/api(?=\/|$)/, '');
  const key = norm(cleaned);
  if (!uniq.has(key)) uniq.set(key, { ...c, norm: key });
}
const frontendSet = new Set(uniq.keys());
// 前端按 baseURL 不同会省略 /v1 前缀：匹配时两个变体都算命中
const hitBackend = (p) => backendSet.has(p) || backendSet.has(norm('/v1' + p));

// 路由文案（页面路径）不算 API：剔除明显是页面路由的
const PAGE_PREFIXES = ['/settings', '/chapters', '/books', '/incubate', '/cover', '/market', '/browser', '/mobile', '/m/memo', '/meme2', '/meme3', '/trope-library', '/inspirations', '/melt', '/fusion', '/ranking', '/ai/', '/learning', '/plugins', '/history', '/creative', '/404', '/500', '/mcp', '/mobile-sync'];
const looksApi = (p) => !PAGE_PREFIXES.some((x) => p === x || p.startsWith(x + '/'));

// 前端调、后端无（候选：死调用 / 拼错 / 已下线）
const missingInBackend = [...frontendSet]
  .filter((p) => looksApi(`/${p}`) || p.split('/').length > 2)
  .filter((p) => !hitBackend(p))
  .map((p) => uniq.get(p))
  .slice(0, 300);

// 后端有、前端无（候选：有接口没入口）
const backendOnly = backend
  .map((p) => ({ raw: p, norm: norm(p) }))
  .filter((p) => !frontendSet.has(p.norm) && !frontendSet.has(p.norm.replace(/^\/v1\//, '/')))
  .map((p) => p.raw);

const byModule = {};
for (const p of backendOnly) {
  const seg = p.replace(/^\/api\/?/, '').split('/')[0] || 'root';
  byModule[seg] = (byModule[seg] || 0) + 1;
}

// ---------- 3. 路由引用 ----------
const routeFile = fs.readFileSync(path.join(SRC, 'router', 'routePaths.ts'), 'utf-8');
const routeBlock = routeFile.slice(routeFile.indexOf('ROUTE_PATHS'), routeFile.indexOf('LEGACY_PATH_REDIRECTS'));
const routes = [...routeBlock.matchAll(/'(\/[^']*)'/g)].map((m) => m[1]);
const allText = [...fileText.entries()].filter(([f]) => !f.includes('routePaths.ts') && !f.includes('routeConsistency'));
const unusedRoutes = routes.map((r) => {
  const staticPrefix = r.split(':')[0].replace(/\/$/, '');
  const hits = allText.filter(([, t]) => t.includes(r) || (staticPrefix.length > 1 && t.includes(staticPrefix + '/')));
  return { route: r, referenced: hits.length > 0, hitFiles: hits.slice(0, 3).map(([f]) => path.relative(ROOT, f)) };
});

const result = {
  generatedAt: new Date().toISOString(),
  backendPathCount: backend.length,
  frontendPathCount: frontendSet.size,
  frontendCallsMissingInBackend: missingInBackend,
  backendOnlyCount: backendOnly.length,
  backendOnlyByModule: Object.entries(byModule)
    .map(([module, count]) => ({ module, count }))
    .sort((a, b) => b.count - a.count)
    .slice(0, 25),
  backendOnlySample: backendOnly.slice(0, 120),
  routes,
  unusedRoutes,
};

fs.mkdirSync(EVIDENCE, { recursive: true });
fs.writeFileSync(path.join(EVIDENCE, 'orphan-scan.json'), JSON.stringify(result, null, 2), 'utf-8');
console.log(
  JSON.stringify({
    backendPathCount: backend.length,
    frontendPathCount: frontendSet.size,
    missingInBackend: missingInBackend.length,
    backendOnlyCount: backendOnly.length,
    unusedRoutes: unusedRoutes.filter((r) => !r.referenced).map((r) => r.route),
  }),
);

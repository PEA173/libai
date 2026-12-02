/**
 * T-389 · 闸门的公共判定逻辑（worker 侧与 reporter 侧共用，避免两边口径漂移）。
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export type BaselineEntry = { signature: string; file?: string; reason?: string };

/* 定位基线文件踩过两个坑，都写在这里免得后人再踩：
   1. 不能直接拿 URL.pathname 去读：本仓库路径带中文，pathname 是百分号编码的，会静默 ENOENT，
      基线读成空表 → 已知类被误判成越界。必须 fileURLToPath()。
   2. vitest 的 SSR 变换里 import.meta.url 不一定是 file: URL（实测抛 "The URL must be of scheme file"），
      所以还要能退回 process.cwd()（vitest root = ui-frontend）。 */
function resolveBaselinePath(): string {
  try {
    const url = new URL('./unhandled-error-baseline.json', import.meta.url);
    if (url.protocol === 'file:') return fileURLToPath(url);
  } catch {
    /* 退回下面的 cwd 方案 */
  }
  const byCwd = [
    path.resolve(process.cwd(), 'src/test/unhandled-error-baseline.json'),
    path.resolve(process.cwd(), 'ui-frontend/src/test/unhandled-error-baseline.json'),
  ];
  return byCwd.find((p) => fs.existsSync(p)) ?? byCwd[0];
}

const BASELINE_PATH = resolveBaselinePath();

let warned = false;

export function loadBaseline(): BaselineEntry[] {
  try {
    const raw = fs.readFileSync(BASELINE_PATH, 'utf8');
    const parsed = JSON.parse(raw) as { allowed?: BaselineEntry[] };
    return parsed.allowed ?? [];
  } catch (err) {
    if (!warned) {
      warned = true;
      console.warn('[T-389][gate] 读不到基线 ' + BASELINE_PATH + '：' + String(err) + ' —— 按空基线处理（任何 unhandled error 都算越界）');
    }
    return [];
  }
}

export function baselinePath(): string {
  return BASELINE_PATH;
}

export function stackLines(err: unknown): string[] {
  const raw = err && typeof err === 'object' && typeof (err as { stack?: unknown }).stack === 'string'
    ? (err as { stack: string }).stack
    : '';
  const nl = String.fromCharCode(10);
  return raw.split(nl).map((l) => l.trimEnd()).filter((l) => l.length > 0);
}

export function normalizeSignature(err: unknown): string {
  const isObj = err !== null && typeof err === 'object';
  const name = isObj && 'name' in (err as object) ? String((err as { name: unknown }).name) : 'Error';
  const msg = isObj && 'message' in (err as object) ? String((err as { message: unknown }).message) : String(err);
  return name + ': ' + msg;
}

/** 栈里第一个落在本仓库源码里的帧：那条 unhandled error 就是它所在的用例文件漏下的活儿。 */
export function sourceFileOf(err: unknown): string {
  for (const line of stackLines(err)) {
    const m = /(?:at |\()([^()]*?(?:[\\/](?:src|tests)[\\/])[^():]*)[):]/.exec(line);
    if (m) return m[1].replace(/\\/g, '/');
  }
  return '<无源码帧：拆环境后才触发的调度器回调，栈里只有 react-dom/scheduler 内部帧>';
}

export type Verdict = {
  signature: string;
  file: string;
  inBaseline: boolean;
  reason?: string;
};

export function classify(err: unknown, baseline: BaselineEntry[]): Verdict {
  const signature = normalizeSignature(err);
  const file = sourceFileOf(err);
  const hit = baseline.find((b) => {
    if (b.signature !== signature) return false;
    if (!b.file || b.file === '*') return true;
    return file.includes(b.file);
  });
  return { signature, file, inBaseline: Boolean(hit), reason: hit?.reason };
}

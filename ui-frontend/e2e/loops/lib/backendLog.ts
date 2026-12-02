/**
 * 从后端真实访问日志里抠出「这一步真的打到了后端」的原始行。
 *
 * 为什么需要它：桩替换了模型输出，验收 c 要求"全绿也要贴出每条确实走了真实后端的证据"。
 * 光看界面和桩都证明不了后端参与了，只有后端自己的 access log 能。
 * 日志文件是启动脚本的重定向产物（logs/uvicorn-8000-loops.out.log），读不到就返回空数组，
 * 由调用方决定是否算失败。
 */
import fs from 'node:fs';
import path from 'node:path';
import { REPO_ROOT } from './paths';

const CANDIDATES = [
  path.join(REPO_ROOT, 'ui-frontend', 'e2e', 'loops', '.artifacts', 'backend.log'),
  path.join(REPO_ROOT, 'logs', 'uvicorn-8000-loops.out.log'),
];

/** 取日志尾部若干行（文件可能几百 MB，永远只读尾巴） */
function tailLines(file: string, bytes = 400_000): string[] {
  const stat = fs.statSync(file);
  const start = Math.max(0, stat.size - bytes);
  const fd = fs.openSync(file, 'r');
  try {
    const buf = Buffer.alloc(stat.size - start);
    fs.readSync(fd, buf, 0, buf.length, start);
    return buf.toString('utf8').split(/\r?\n/);
  } finally {
    fs.closeSync(fd);
  }
}

export interface AccessHit {
  file: string;
  line: string;
}

/**
 * 在最近的后端日志里找命中任一子串的请求行。
 * @param patterns 例如 ['/api/ai/chat/stream', '/api/cover/generate']
 */
export function findBackendRequests(patterns: string[], limit = 12): AccessHit[] {
  const hits: AccessHit[] = [];
  for (const file of CANDIDATES) {
    if (!fs.existsSync(file)) continue;
    let lines: string[] = [];
    try {
      lines = tailLines(file);
    } catch {
      continue;
    }
    for (let i = lines.length - 1; i >= 0 && hits.length < limit; i--) {
      const line = lines[i];
      if (!line) continue;
      if (!/"\/api\//.test(line) && !/\/api\//.test(line)) continue;
      if (patterns.some((p) => line.includes(p))) hits.push({ file: path.basename(file), line: line.trim().slice(0, 220) });
    }
    if (hits.length >= limit) break;
  }
  return hits;
}

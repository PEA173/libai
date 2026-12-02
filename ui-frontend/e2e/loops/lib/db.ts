/**
 * 落库断言的唯一入口：以只读方式直接打开后端真实 SQLite 文件。
 *
 * 为什么不经后端接口回读：那样只证明"接口说有"，证明不了"库里有"。
 * 闭环的第三段要的正是后者，所以这里绕过 HTTP，直接读 aiosqlite 写进去的那张表。
 * 只读打开（readOnly）——测试不许改库，只许看。
 */
import { DatabaseSync } from 'node:sqlite';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export interface Row {
  [key: string]: unknown;
}

const BUSY = /locked|busy/i;

/** 活库被后端握着 WAL 时，只读打开会撞 SQLITE_BUSY：先退避重试 */
function sleepSync(ms: number): void {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    /* 同步等待：这里在 Playwright worker 的同步上下文里 */
  }
}

/** 把 db + 两个 WAL 副文件复制到系统临时目录，读副本（不改原库、也不受锁影响） */
function copyForRead(dbPath: string): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'lzh-e2e-db-'));
  const target = path.join(dir, path.basename(dbPath));
  fs.copyFileSync(dbPath, target);
  for (const suffix of ['-wal', '-shm']) {
    const side = dbPath + suffix;
    if (fs.existsSync(side)) {
      try {
        fs.copyFileSync(side, target + suffix);
      } catch {
        /* 副本少一个副文件只影响"最后几个未 checkpoints 的事务"，断言会自己体现出来 */
      }
    }
  }
  return target;
}

function runReadOnly(file: string, sql: string, params: Array<string | number | null>): Row[] {
  const conn = new DatabaseSync(file, { readOnly: true });
  try {
    const stmt = conn.prepare(sql);
    return stmt.all(...params) as Row[];
  } finally {
    conn.close();
  }
}

/**
 * 打开一个数据库文件并跑一条查询；文件不存在直接抛（不是跳过）。
 *
 * 为什么这里要处理 SQLITE_BUSY：闭环栈的后端一直在写这份库（WAL 模式），
 * 只读打开仍可能被锁住；上一版就是在这里红了「database is locked」，
 * 那是测试自己的缺陷，不该记成产品断点。
 */
export function query(dbPath: string, sql: string, params: Array<string | number | null> = []): Row[] {
  if (!fs.existsSync(dbPath)) {
    throw new Error('数据库文件不存在：' + dbPath + '（后端没跑起来或数据目录变了，不是本用例的问题）');
  }
  let lastErr: unknown = null;
  for (let attempt = 0; attempt < 6; attempt++) {
    try {
      return runReadOnly(dbPath, sql, params);
    } catch (err) {
      lastErr = err;
      const msg = err instanceof Error ? err.message : String(err);
      if (!BUSY.test(msg)) throw err;
      sleepSync(150 * (attempt + 1));
    }
  }
  // 还锁着：读副本（原库一个字节都不动）
  try {
    return runReadOnly(copyForRead(dbPath), sql, params);
  } catch (err) {
    throw new Error(
      '读库失败（重试 6 次 + 读副本都不行）：' + dbPath + ' —— 原始错误：' + (lastErr instanceof Error ? lastErr.message : String(lastErr)) + '；副本错误：' + (err instanceof Error ? err.message : String(err)),
    );
  }
}

/** 表是否存在（用来在断言里区分"表没了"和"行没了"） */
export function tableExists(dbPath: string, table: string): boolean {
  const rows = query(dbPath, "SELECT name FROM sqlite_master WHERE type='table' AND name=?", [table]);
  return rows.length > 0;
}

/** 单值查询，取不到返回 undefined */
export function scalar(dbPath: string, sql: string, params: Array<string | number | null> = []): unknown {
  const rows = query(dbPath, sql, params);
  if (rows.length === 0) return undefined;
  const first = rows[0];
  const keys = Object.keys(first);
  return keys.length ? first[keys[0]] : undefined;
}
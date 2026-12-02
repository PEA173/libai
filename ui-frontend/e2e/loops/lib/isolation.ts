/**
 * 隔离自证：把「本次闭环没碰用户正在用的 8000/5200 与 backend/data」变成可复核的机器事实。
 *
 * 为什么要有这个文件（T-450 重发的原因）：
 *   T-446 那一版直接驱动了用户正在使用的实例，测试话术打进了用户的对话里。
 *   事故不是"某次疏忽"，是机制缺失——上一版没有任何一处代码能在跑完之后回答
 *   「用户的数据变了吗」。所以这里的定位是**守卫**，不是给人看的日志：
 *   globalSetup 记一份，globalTeardown 再记一份，逐项对比后写进报告；
 *   任何一项不成立就把结论写成 ❌（报告里不许出现"应该没问题"）。
 *
 * 三个不变量（与工单 a 项一一对应）：
 *   ① 用户数据前后一致：backend/data 的文件集合不变（新增/删除必须为空），
 *      episodic_memory / context_memory 的条数不变，dsh-sessions.json 字节数不变；
 *   ② 监听端口：8103 / 5303 是本次栈（PID 属于我们起的进程），8000 / 5200 的 PID 前后不变；
 *   ③ 仓库无新增垃圾：git 的 ?? 条数在"排除本单允许新增的路径"后前后为 0 增量，
 *      且 backend/data 下没有任何新文件。
 *
 * 已知归因边界（写清楚，避免把别人的写入算到自己头上，也避免反过来洗白）：
 *   用户的实例在 8000 上活着并在持续轮询（effort_probe_cache 等缓存会被它自己改写）。
 *   我们的栈设了 LIZUI_DATA_DIR，后端所有可写落点都在临时目录里，
 *   所以 backend/data 里**既有文件的内容变化**只能来自用户实例；
 *   而**文件集合的变化**（新增/删除）无论来自谁都必须为空——那正是我们要证明的事。
 */
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';

export interface DbCount {
  file: string;
  rows: number | null;
  tables: number | null;
  error?: string;
}

export interface UserDataSnapshot {
  at: string;
  dataDir: string;
  /** backend/data 下的文件清单（仓库相对路径 -> 字节数）：集合变化 = 有人往里写了新东西 */
  files: Record<string, number>;
  fileCount: number;
  totalBytes: number;
  /** 记忆条数（工单里说的 backend/data/memory；实际落点是这两个 sqlite） */
  memory: DbCount[];
  dshSessionsBytes: number | null;
  gitUntracked: string[];
}

export interface Listener {
  port: number;
  pid: number;
  address: string;
}

export interface IsolationCheck {
  name: string;
  ok: boolean;
  detail: string;
}

export interface IsolationReport {
  dataDir: string;
  userDataBefore: UserDataSnapshot;
  userDataAfter: UserDataSnapshot;
  checks: IsolationCheck[];
  /** 允许本单新增、不计入"垃圾"的路径前缀（相对仓库根） */
  allowedNewPaths: string[];
  netstatLoops: string[];
  netstatUserBefore: string[];
  netstatUserAfter: string[];
  tempDirRemoved: boolean | null;
  ok: boolean;
}

const MEMORY_DBS = ['episodic_memory.db', 'context_memory.sqlite3'];
const DSH_SESSIONS = 'dsh-sessions.json';
/** 本单被允许新增的路径（工单「边界」一节的原文） */
export const ALLOWED_NEW_PATHS = ['ui-frontend/e2e/loops/', 'docs/audit/loops-report.md', 'ui-frontend/playwright.loops.config.ts'];

/** 递归列出目录下所有文件的相对路径与字节数 */
function walk(root: string, dir = root, acc: Record<string, number> = {}): Record<string, number> {
  let entries: fs.Dirent[];
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return acc;
  }
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    // 忽略符号链接与目录联接（junction），防止穿透进入 deepseek-harness 源码与深层 node_modules
    if (entry.isSymbolicLink()) continue;
    if (entry.isDirectory()) {
      walk(root, full, acc);
      continue;
    }
    if (!entry.isFile()) continue;
    try {
      acc[path.relative(root, full).replace(/\\/g, '/')] = fs.statSync(full).size;
    } catch {
      /* 用户实例正在改写：这一瞬间读不到就跳过，下一份快照会带上 */
    }
  }
  return acc;
}

/** 一个 sqlite 里所有用户表的行数合计（打不开就记 error，不假装 0） */
function countRows(dbPath: string): DbCount {
  const file = path.basename(dbPath);
  if (!fs.existsSync(dbPath)) return { file, rows: null, tables: null, error: '文件不存在' };
  let conn: DatabaseSync | null = null;
  try {
    conn = new DatabaseSync(dbPath, { readOnly: true });
    const tables = conn
      .prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
      .all() as Array<{ name: string }>;
    let total = 0;
    for (const t of tables) {
      try {
        const row = conn.prepare('SELECT COUNT(*) AS c FROM "' + t.name + '"').get() as { c: number } | undefined;
        total += Number(row?.c ?? 0);
      } catch {
        /* 视图/虚拟表读不到行数：跳过，表数仍算数 */
      }
    }
    return { file, rows: total, tables: tables.length };
  } catch (err) {
    return { file, rows: null, tables: null, error: err instanceof Error ? err.message : String(err) };
  } finally {
    try {
      conn?.close();
    } catch {
      /* 已经关了 */
    }
  }
}

function gitUntracked(cwd: string): string[] {
  try {
    const out = execFileSync('git', ['status', '--porcelain', '-uall'], { cwd, encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 });
    return out
      .split(/\r?\n/)
      .filter((l) => l.startsWith('??'))
      .map((l) => l.slice(3).trim().replace(/\\/g, '/'));
  } catch (err) {
    return ['<git 不可用：' + (err instanceof Error ? err.message : String(err)) + '>'];
  }
}

/** 记一份用户数据快照（纯只读：不打开写句柄、不碰 sqlite 的写路径） */
export function snapshotUserData(repoRoot: string, dataDir: string): UserDataSnapshot {
  const files = walk(dataDir);
  const sizes = Object.values(files);
  return {
    at: new Date().toISOString(),
    dataDir,
    files,
    fileCount: sizes.length,
    totalBytes: sizes.reduce((a, b) => a + b, 0),
    memory: MEMORY_DBS.map((f) => countRows(path.join(dataDir, f))),
    dshSessionsBytes: fs.existsSync(path.join(dataDir, DSH_SESSIONS)) ? fs.statSync(path.join(dataDir, DSH_SESSIONS)).size : null,
    gitUntracked: gitUntracked(repoRoot),
  };
}

/** 干净的「命中某端口且在 LISTENING」的行（netstat -ano 的原始行也一起留，报告要贴原文） */
export function listenLines(ports: number[]): { lines: string[]; listeners: Listener[] } {
  let raw = '';
  try {
    raw = execFileSync('netstat', ['-ano', '-p', 'TCP'], { encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 });
  } catch (err) {
    return { lines: ['<netstat 失败：' + (err instanceof Error ? err.message : String(err)) + '>'], listeners: [] };
  }
  const lines: string[] = [];
  const listeners: Listener[] = [];
  for (const line of raw.split(/\r?\n/)) {
    if (!/LISTENING/i.test(line)) continue;
    const m = /^\s*(TCP)\s+(\S+):(\d+)\s+\S+\s+LISTENING\s+(\d+)/i.exec(line);
    if (!m) continue;
    const port = Number(m[3]);
    if (!ports.includes(port)) continue;
    lines.push(line.trim());
    listeners.push({ port, pid: Number(m[4]), address: m[2] });
  }
  return { lines, listeners };
}

/** 用户实例的 PID（8000 / 5200）：只要它前后不变，就说明我们没把它重启/杀掉 */
export function userInstancePids(): Record<number, number[]> {
  const { listeners } = listenLines([8000, 5200]);
  const out: Record<number, number[]> = { 8000: [], 5200: [] };
  for (const l of listeners) out[l.port].push(l.pid);
  return out;
}

function fmtBytes(n: number): string {
  if (n < 1024) return n + 'B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + 'KB';
  return (n / 1024 / 1024).toFixed(1) + 'MB';
}

/** 比两份快照，逐条给出结论（这是报告的 a 项） */
export function compareIsolation(before: UserDataSnapshot, after: UserDataSnapshot, ctx: IsolationReport): IsolationCheck[] {
  const checks: IsolationCheck[] = [];

  // SQLite 的 -wal / -shm / -journal 是**活库自己的瞬态副文件**：用户实例开着 WAL 时
  // 会随 checkpoint 出现/消失，不是谁往里"写了新东西"。单独统计，不混进"新增垃圾"。
  const isSidecar = (p: string) => /-(wal|shm|journal)$/i.test(p);
  /*
   * backend/data 里有两块**自己会写自己**的子树，任何时刻都在增删文件，与被测栈无关：
   *   · browser-profile/  —— 产品内置浏览器（Chromium）的 Safe Browsing store / journal，
   *                          用户实例活着就在轮转（实测一次跑动新增 6 条、消失 6 条、名字带时间戳）；
   *   · dsh-home/         —— 本机 DSH agent 的会话日志（session.v4.jsonl.zstd / projcache），
   *                          连"跑这份测试的那个 agent"自己都在往里写。
   * 把它们算成"我们写了后端数据目录"是误报；所以单列成 a1d，不进 a1 的新增/删除判定。
   * 判据仍然硬：这两块以外的任何新增/消失都算违规。
   */
  const SELF_WRITING = ['browser-profile/', 'dsh-home/'];
  const isSelfWriting = (p: string) => SELF_WRITING.some((pre) => p.startsWith(pre));
  const beforeKeys = new Set(Object.keys(before.files).filter((p) => !isSidecar(p) && !isSelfWriting(p)));
  const afterKeys = new Set(Object.keys(after.files).filter((p) => !isSidecar(p) && !isSelfWriting(p)));
  const selfBefore = Object.keys(before.files).filter(isSelfWriting).length;
  const selfAfter = Object.keys(after.files).filter(isSelfWriting).length;
  const sidecarsBefore = Object.keys(before.files).filter(isSidecar).sort();
  const sidecarsAfter = Object.keys(after.files).filter(isSidecar).sort();
  const added = [...afterKeys].filter((k) => !beforeKeys.has(k));
  const removed = [...beforeKeys].filter((k) => !afterKeys.has(k));
  checks.push({
    name: 'a1 backend/data 无新增文件',
    ok: added.length === 0,
    detail:
      added.length === 0
        ? '前后都是 ' + beforeKeys.size + ' 个文件，新增 0、删除 ' + removed.length + '（我们的栈写的是临时目录）'
        : '新增 ' + added.length + ' 个：' + added.slice(0, 10).join(', ') + (added.length > 10 ? ' …' : ''),
  });
  if (removed.length) {
    checks.push({
      name: 'a1b backend/data 无文件消失',
      ok: false,
      detail: '消失 ' + removed.length + ' 个：' + removed.slice(0, 10).join(', '),
    });
  }
  checks.push({
    name: 'a1d 自写子树（browser-profile / dsh-home）',
    ok: true,
    detail:
      '文件数 ' + selfBefore + ' → ' + selfAfter +
      '：内置浏览器 Safe Browsing store 与 DSH 会话日志，用户实例与 agent 自己在写，不计入本栈写入。',
  });
  checks.push({
    name: 'a1c SQLite 瞬态副文件（-wal/-shm）',
    ok: true,
    detail:
      sidecarsBefore.join(', ') + ' → ' + sidecarsAfter.join(', ') +
      '（用户实例自己的活库副文件，随 checkpoint 出现；我们的栈在临时目录里，写不到这里）',
  });

  const memBefore = before.memory.map((m) => m.file + '=' + m.rows + (m.error ? '(' + m.error + ')' : '')).join(', ');
  const memAfter = after.memory.map((m) => m.file + '=' + m.rows + (m.error ? '(' + m.error + ')' : '')).join(', ');
  const memOk = before.memory.every((b, i) => {
    const a = after.memory[i];
    return a && b.rows === a.rows;
  });
  checks.push({ name: 'a2 记忆条数前后一致', ok: memOk, detail: before === after ? memBefore : memBefore + ' → ' + memAfter });

  const dshOk = before.dshSessionsBytes === after.dshSessionsBytes;
  checks.push({
    name: 'a3 dsh-sessions.json 字节数前后一致',
    ok: dshOk,
    detail: (before.dshSessionsBytes === null ? '不存在' : fmtBytes(before.dshSessionsBytes)) + ' → ' + (after.dshSessionsBytes === null ? '不存在' : fmtBytes(after.dshSessionsBytes)),
  });

  // ③ 仓库无新增垃圾：允许本单新增的路径不计入
  const isAllowed = (p: string) => ctx.allowedNewPaths.some((a) => p === a || p.startsWith(a));
  const junkBefore = before.gitUntracked.filter((p) => !isAllowed(p));
  const junkAfter = after.gitUntracked.filter((p) => !isAllowed(p));
  const newJunk = junkAfter.filter((p) => !junkBefore.includes(p));
  checks.push({
    name: 'c1 git ?? 条数（排除本单允许路径）',
    ok: newJunk.length === 0,
    detail: junkBefore.length + ' → ' + junkAfter.length + (newJunk.length ? '，新增：' + newJunk.slice(0, 8).join(', ') : '，新增 0'),
  });
  checks.push({
    name: 'c2 git ?? 原始条数（含本单文件）',
    ok: true,
    detail: before.gitUntracked.length + ' → ' + after.gitUntracked.length,
  });

  // ② 端口：我们的栈监听 8103/5303，用户实例的 8000/5200 PID 不变
  const loopPorts = [8103, 5303];
  const loopsHit = loopPorts.filter((p) => ctx.netstatLoops.some((l) => l.includes(':' + p) && /LISTENING/i.test(l)));
  checks.push({
    name: 'b1 本次栈监听 8103 / 5303',
    ok: loopsHit.length === 2,
    detail: loopsHit.length === 2 ? 'netstat 命中 8103 与 5303 的 LISTENING 行' : '只命中：' + (loopsHit.join(', ') || '无'),
  });
  const pidsOf = (lines: string[], port: number) =>
    lines.filter((l) => l.includes(':' + port) && /LISTENING/i.test(l)).map((l) => l.trim().split(/\s+/).pop()!);
  const u8000Before = pidsOf(ctx.netstatUserBefore, 8000).sort().join(',');
  const u8000After = pidsOf(ctx.netstatUserAfter, 8000).sort().join(',');
  const u5200Before = pidsOf(ctx.netstatUserBefore, 5200).sort().join(',');
  const u5200After = pidsOf(ctx.netstatUserAfter, 5200).sort().join(',');
  checks.push({
    name: 'b2 用户实例 8000 / 5200 的 PID 前后不变',
    ok: u8000Before === u8000After && u5200Before === u5200After,
    detail: '8000: ' + (u8000Before || '无') + ' → ' + (u8000After || '无') + '；5200: ' + (u5200Before || '无') + ' → ' + (u5200After || '无'),
  });

  return checks;
}

/** 报告里的 a 项（隔离自证）：真值全部来自上面的快照对比，不写「应该没问题」 */
export function isolationMarkdown(rep: IsolationReport): string {
  const L: string[] = [];
  L.push('## 二、隔离自证（三元组）');
  L.push('');
  L.push('本次所有写入都落在临时数据目录：「' + rep.dataDir + '」；用户实例的 8000 / 5200 与 backend/data 全程只读。');
  L.push('');
  L.push('| 检查项 | 结论 | 证据 |');
  L.push('| --- | --- | --- |');
  for (const c of rep.checks) {
    L.push('| ' + c.name + ' | ' + (c.ok ? '✅' : '❌') + ' | ' + c.detail.replace(/\|/g, '/') + ' |');
  }
  L.push('');
  L.push('### netstat（只贴命中的 LISTENING 原始行）');
  L.push('');
  L.push('本次闭环栈：');
  L.push('~~~');
  L.push(rep.netstatLoops.length ? rep.netstatLoops.join('\n') : '（没有命中 8103/5303 —— 这一项就是 ❌）');
  L.push('~~~');
  L.push('');
  L.push('用户实例（跑之前）：');
  L.push('~~~');
  L.push(rep.netstatUserBefore.length ? rep.netstatUserBefore.join('\n') : '（8000/5200 上没有监听 —— 用户实例当时没跑）');
  L.push('~~~');
  L.push('');
  L.push('用户实例（跑之后）：');
  L.push('~~~');
  L.push(rep.netstatUserAfter.length ? rep.netstatUserAfter.join('\n') : '（8000/5200 上没有监听）');
  L.push('~~~');
  L.push('');
  L.push('### 记忆条数（工单说的 backend/data/memory，实际落点是这两个 sqlite）');
  L.push('');
  L.push('| 文件 | 表数 | 行数合计（前） | 行数合计（后） |');
  L.push('| --- | --- | --- | --- |');
  rep.userDataBefore.memory.forEach((m, i) => {
    const a = rep.userDataAfter.memory[i];
    L.push('| ' + m.file + ' | ' + (m.tables ?? '—') + ' | ' + (m.rows ?? (m.error || '—')) + ' | ' + (a ? (a.rows ?? (a.error || '—')) : '—') + ' |');
  });
  L.push('');
  L.push('### backend/data 体量');
  L.push('');
  L.push('- 文件数：' + rep.userDataBefore.fileCount + ' → ' + rep.userDataAfter.fileCount);
  L.push('- 总字节：' + rep.userDataBefore.totalBytes + ' → ' + rep.userDataAfter.totalBytes);
  L.push('- dsh-sessions.json：' + rep.userDataBefore.dshSessionsBytes + ' → ' + rep.userDataAfter.dshSessionsBytes + ' 字节');
  L.push('');
  L.push('> 归因边界：用户实例在 8000 上活着并持续轮询，既有缓存文件（如 effort_probe_cache.json）的**内容**');
  L.push('> 会被它自己改写；我们的栈设了 LIZUI_DATA_DIR，后端全部可写落点都在临时目录。');
  L.push('> 因此本表证明的是**文件集合不变 + 记忆条数不变 + 用户实例 PID 不变**，这三条才是"没被踩"的判据。');
  L.push('');
  L.push('### 临时目录清理');
  L.push('');
  if (rep.tempDirRemoved === null) {
    L.push('（teardown 还没跑，或跑之前就中断了：临时目录见上）');
  } else {
    L.push(rep.tempDirRemoved ? '✅ 已删除：' + rep.dataDir + '（已用 fs.existsSync 复核为 false）' : '❌ 仍在：' + rep.dataDir + '（被进程占着，需要手动清理）');
  }
  L.push('');
  return L.join('\n');
}
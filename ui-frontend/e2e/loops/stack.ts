/**
 * 闭环栈：一条命令把「后端 8103 + dev server 5303 + 一份全新的数据目录」拉起来，跑完拆掉。
 *
 * T-450 的第一要求是**隔离**（上一版 T-446 直接驱动了用户正在用的实例，测试话术打进了用户的对话）：
 *   · 后端数据目录：LIZUI_DATA_DIR=%TEMP%\lzh-e2e\<随机>\data（backend/app/core/paths.py 的唯一开关）；
 *   · 后端端口 8103、前端端口 5303，绝不碰 8000 / 5200；
 *   · 跑之前/之后各记一份用户数据快照（lib/isolation.ts），不一致就写进报告并让结论变红；
 *   · 跑完删临时目录，并复核 existsSync === false。
 *
 * 起不来就直接失败，绝不静默退回用户那套在跑的栈：静默回落会让「跑过了」变成「污染了还全绿」。
 */
import { spawn, type ChildProcess } from 'node:child_process';
import { mkdirSync, mkdtempSync, existsSync, writeFileSync, rmSync, readdirSync, statSync, readFileSync, cpSync } from 'node:fs';
import { createHash } from 'node:crypto';
import net from 'node:net';
import os from 'node:os';
import { join, resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { snapshotUserData, listenLines, compareIsolation, isolationMarkdown, ALLOWED_NEW_PATHS, type IsolationReport } from './lib/isolation';

/** 本文件是 ESM（package.json type=module）：__dirname 不存在，按 import.meta.url 算 */
const HERE = dirname(fileURLToPath(import.meta.url));
const FRONTEND_ROOT = resolve(HERE, '..', '..');
const REPO_ROOT = resolve(FRONTEND_ROOT, '..');
const BACKEND_ROOT = resolve(REPO_ROOT, 'backend');
const BACKEND_DATA = join(BACKEND_ROOT, 'data');
const BACKEND_CONFIG = join(BACKEND_ROOT, 'config');
/** 用户的真实模型配置（事故里被覆盖成 1 个假模型的那个文件） */
const USER_MODEL_CONFIG = join(BACKEND_CONFIG, 'model_config.json');
/** 用户真实的内核 home（profile 目录从这里复制一份进临时目录） */
const USER_DSH_PROFILES = join(BACKEND_DATA, 'dsh-home', 'profiles');

const BACKEND_PORT = Number(process.env.LOOPS_BACKEND_PORT || 8103);
const FRONT_PORT = Number(process.env.LOOPS_FRONT_PORT || 5303);
const BACKEND_URL = 'http://127.0.0.1:' + BACKEND_PORT;
const FRONT_URL = 'http://127.0.0.1:' + FRONT_PORT;
const ARTIFACTS = resolve(FRONTEND_ROOT, 'e2e', 'loops', '.artifacts');
const BACKEND_LOG = join(ARTIFACTS, 'backend.log');
const ACTIVE_DATA_DIR_FILE = join(ARTIFACTS, 'active-datadir.txt');
const STATE_FILE = join(ARTIFACTS, 'stack-state.json');

/** 临时根：%TEMP%\lzh-e2e（可在 LOOPS_TMP_DIR 覆盖） */
const TMP_ROOT = process.env.LOOPS_TMP_DIR || join(process.env.TEMP || process.env.TMP || '/tmp', 'lzh-e2e');

const procs: ChildProcess[] = [];
const log = (m: string) => console.log('[loops-stack] ' + m);
const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/** 文件的 sha256（只读，不存在返回空串）——「用户配置一个字节都没动」的机器事实 */
function sha256File(file: string): string {
  if (!existsSync(file)) return '';
  try {
    return createHash('sha256').update(readFileSync(file)).digest('hex');
  } catch {
    return '?!unreadable';
  }
}

async function waitForHttp(url: string, timeoutMs: number, label: string): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let lastError = '';
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(3000) });
      if (res.ok) return;
      lastError = 'HTTP ' + res.status;
    } catch (err) {
      lastError = err instanceof Error ? err.message : String(err);
    }
    await sleep(600);
  }
  throw new Error(label + ' 在 ' + timeoutMs + 'ms 内没有就绪：' + url + '（最后一次：' + lastError + '）');
}

/** 种子模型配置的 baseUrl：本机桩的局域网地址（回环地址会被后端归一成 localNoKey，前端守卫随即拦下发送） */
function lanAddress(): string {
  if (process.env.LOOPS_STUB_HOST) return process.env.LOOPS_STUB_HOST;
  for (const name of Object.keys(os.networkInterfaces())) {
    for (const addr of os.networkInterfaces()[name] || []) {
      if (addr.family === 'IPv4' && !addr.internal) return addr.address;
    }
  }
  return '127.0.0.1';
}
const stubBaseUrl = 'http://' + lanAddress() + ':' + (process.env.LOOPS_STUB_PORT || 8871) + '/v1';

/**
 * 种子模型：provider/model 与 profile 的 agent-default-model 逐字相同
 * （backend/data/dsh-home/profiles/lzh-brain-full/cordis.patch.yml: custom / gemini-3.8-flash），
 * 只有 baseUrl 指向本机桩。T-462 实测：不对齐时内核会被判「钉死的模型已不在模型配置里」
 * 而停掉重开，**重开的第一个回合零输出**（零 content 帧、done 永不出现）——
 * L5「引用没生效」/ L6「记忆没写进去」在闭环栈里全红就是这个原因。
 */
function loopsStubModelConfig(baseUrl: string) {
  const modelId = 'gemini-3.8-flash';
  return {
    models: [
      {
        id: modelId,
        name: 'loops 桩模型',
        provider: 'custom',
        model: modelId,
        modelId,
        baseUrl,
        apiKeys: [{ keyId: 'loop-key-1', key: 'sk-loops-stub-key', label: '闭环桩密钥', enabled: true, maskedKey: 'sk-****loop' }],
        enabled: true,
        capabilities: ['chat', 'stream'],
        maxTokens: 4096,
        temperature: 0.7,
      },
    ],
    defaultModelId: modelId,
    activeModelId: modelId,
  };
}

/** 种一条最小数据：一部作品（带章节）+ 一个孵化项目 + 一份可用的模型配置 */
async function seed(dataPath: string): Promise<void> {
  const novelRes = await fetch(BACKEND_URL + '/api/novel/create?mode=minimal', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ title: 'loops 闭环样书', description: '闭环栈自动种下的测试数据', genre: '都市', tags: [] }),
  });
  if (!novelRes.ok) throw new Error('种作品失败：' + novelRes.status + ' ' + (await novelRes.text()).slice(0, 200));
  await fetch(BACKEND_URL + '/api/novel/create?mode=minimal', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ title: 'loops 闭环样书-第二部', description: '闭环栈自动种下的对照测试数据', genre: '都市', tags: [] }),
  });
  const list: any = await (await fetch(BACKEND_URL + '/api/novel/list')).json();
  const novels: any[] = Array.isArray(list?.data?.novels) ? list.data.novels : Array.isArray(list?.data) ? list.data : [];
  if (novels.length === 0) throw new Error('种完作品后 /api/novel/list 仍为空');
  const novelId = String(novels[0].id ?? novels[0].novel_id);
  const chapters: any = await (await fetch(BACKEND_URL + '/api/novel/' + novelId + '/chapters')).json();
  const chCount = Array.isArray(chapters?.data) ? chapters.data.length : 0;
  log('种子作品 id=' + novelId + ' 章节数=' + chCount);

  const projectId = 'ip_loops_seed_0001';
  const payload = JSON.stringify({
    project_id: projectId,
    project_name: 'loops 闭环项目',
    status: 'in_progress',
    incubation_step: 1,
    current_step: 'workspace',
    current_stage: 'source',
    source_selection_status: 'pending',
    selected_sources: ['inspiration'],
    source_processing_status: {},
    stage_progress: { source: 'in_progress' },
    stage_contents: {},
    blueprint: { channel: 'male', category: '都市高武' },
  });
  const put = await fetch(BACKEND_URL + '/api/incubate/sync/projects/' + projectId, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ data: payload }),
  });
  if (!put.ok) log('种孵化项目返回 ' + put.status);

  // 桩模型与 profile 的 agent-default-model 对齐，只有 baseUrl 指向本机桩（见 loopsStubModelConfig）。
  const cfg = loopsStubModelConfig(stubBaseUrl);
  // 关键自检：接口说种好了，文件里也得真有 —— 否则说明「我们起的后端」与「我们解析到的数据目录」不是同一套
  {
    const { DatabaseSync } = await import('node:sqlite');
    const dbFile = join(dataPath, 'app.db');
    if (!existsSync(dbFile)) throw new Error('种完作品后数据目录里没有 app.db：' + dbFile);
    const conn = new DatabaseSync(dbFile, { readOnly: true });
    const row = conn.prepare('SELECT COUNT(*) AS c FROM novels WHERE title = ?').get('loops 闭环样书') as { c: number } | undefined;
    conn.close();
    if (!row || Number(row.c) === 0) {
      throw new Error('接口种下了作品，但数据目录 ' + dataPath + ' 的 app.db 里查不到它 —— 说明后端用的不是这套数据目录（端口上多半已经有别的栈）。');
    }
    log('自检通过：接口与数据目录是同一套（app.db 里查到了种子作品）');
  }

  const putCfg = await fetch(BACKEND_URL + '/api/ai/model-config', {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(cfg),
  });
  if (!putCfg.ok) throw new Error('种模型配置失败：' + putCfg.status + ' ' + (await putCfg.text()).slice(0, 200));
  const check: any = await (await fetch(BACKEND_URL + '/api/ai/model-config')).json();
  const count = Array.isArray(check?.data?.models) ? check.data.models.length : Array.isArray(check?.models) ? check.models.length : 0;
  log('种子模型配置：' + count + ' 个模型');
  if (count === 0) throw new Error('种完模型配置后 /api/ai/model-config 仍然为空');
}

/** 端口上有没有人在听（裸 TCP：对方可能端口已绑但 HTTP 还没通） */
function portOpen(port: number, timeoutMs = 800): Promise<boolean> {
  return new Promise((resolveP) => {
    const socket = new net.Socket();
    const done = (v: boolean) => {
      try {
        socket.destroy();
      } catch {
        /* 已经关了 */
      }
      resolveP(v);
    };
    socket.setTimeout(timeoutMs);
    socket.once('connect', () => done(true));
    socket.once('timeout', () => done(false));
    socket.once('error', () => done(false));
    socket.connect(port, '127.0.0.1');
  });
}

/**
 * T-453/D1：后端启动自检的**证据**必须出现在日志里，而且三个实际落点都在本次临时目录内。
 * 没有这一行 = 自检没跑 = 不允许当作通过（静默通过正是事故的成因）。
 */
async function assertIsolationSelfCheck(cfgPath: string, dshHome: string, dataPath: string): Promise<void> {
  let text = '';
  for (let i = 0; i < 20; i++) {
    text = existsSync(BACKEND_LOG) ? readFileSync(BACKEND_LOG, 'utf8') : '';
    if (text.includes('[隔离自检]')) break;
    await sleep(500);
  }
  const line = text.split(/\r?\n/).find((l) => l.includes('[隔离自检]')) || '';
  if (!line) {
    throw new Error('后端日志里没有隔离自检行（T-453/D1）：启动自检没跑就不算隔离成立。日志：' + BACKEND_LOG);
  }
  const missing = [dataPath, dshHome, cfgPath].filter((p) => !line.includes(p));
  if (missing.length) {
    throw new Error('隔离自检的实际落点与本次临时目录不符，缺：' + missing.join(' / ') + '；自检行：' + line.trim());
  }
  if (!line.includes('claim=strict')) {
    throw new Error('隔离自检没有认到 strict 声明（LIZUI_ISOLATION 没传到位）：' + line.trim());
  }
  log('隔离自检通过：' + line.trim());
}

/** 目录体量（报告里的临时目录自证） */
function dirSize(p: string): { files: number; bytes: number } {
  let files = 0;
  let bytes = 0;
  const walk = (dir: string) => {
    let entries: import('node:fs').Dirent[];
    try {
      entries = readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) {
      const full = join(dir, e.name);
      if (e.isDirectory()) walk(full);
      else if (e.isFile()) {
        files++;
        try {
          bytes += statSync(full).size;
        } catch {
          /* 正在被写 */
        }
      }
    }
  };
  walk(p);
  return { files, bytes };
}

export default async function globalSetup(): Promise<() => Promise<void>> {
  mkdirSync(ARTIFACTS, { recursive: true });
  const startedAt = new Date().toISOString();

  // ① 先记一份用户数据快照（在任何东西被启动之前）
  log('记录用户数据快照：' + BACKEND_DATA);
  const userBefore = snapshotUserData(REPO_ROOT, BACKEND_DATA);
  const netstatUserBefore = listenLines([8000, 5200]).lines;
  writeFileSync(
    join(ARTIFACTS, 'isolation-before.json'),
    JSON.stringify({ userBefore, netstatUserBefore, startedAt }, null, 2),
    'utf8',
  );
  log('用户数据：' + userBefore.fileCount + ' 个文件 / ' + userBefore.totalBytes + ' 字节；dsh-sessions.json=' + userBefore.dshSessionsBytes + 'B');

  for (const port of [BACKEND_PORT, FRONT_PORT]) {
    if (await portOpen(port)) {
      throw new Error('闭环栈端口 ' + port + ' 已被占用：先停掉占用的进程（本单绝不复用用户的 8000/5200，也不复用上一次的残留）。');
    }
  }

  if (!existsSync(join(BACKEND_ROOT, 'app', 'main.py'))) {
    throw new Error('找不到 backend/app/main.py（推断路径 ' + BACKEND_ROOT + '）；请从 ui-frontend 目录跑 npm run e2e:loops');
  }

  // ② 临时数据目录：%TEMP%\lzh-e2e\run-<随机>\{data,vaults}
  mkdirSync(TMP_ROOT, { recursive: true });
  const runDir = mkdtempSync(join(TMP_ROOT, 'run-'));
  const dataPath = join(runDir, 'data');
  const vaultsPath = join(runDir, 'vaults');
  mkdirSync(dataPath, { recursive: true });
  mkdirSync(vaultsPath, { recursive: true });
  writeFileSync(ACTIVE_DATA_DIR_FILE, dataPath, 'utf8');

  // ③ T-453：模型配置与内核 home 也必须搬进临时目录。
  //    事故实况：上一版只隔离了 LIZUI_DATA_DIR，而 /api/ai/model-config 写的是
  //    backend/config/model_config.json —— 于是闭环栈的桩模型（loops-stub-1 @ 局域网 8871）
  //    把用户 14 个模型覆盖成 1 个假模型，用户是事后才知道的。
  //    这里改成**复制一份**进临时目录：真配置只读，临时配置随 runDir 一起删掉。
  const dshHome = join(runDir, 'dsh-home');
  const cfgDir = join(runDir, 'config');
  const cfgPath = join(cfgDir, 'model_config.json');
  mkdirSync(dshHome, { recursive: true });
  mkdirSync(cfgDir, { recursive: true });
  if (existsSync(USER_DSH_PROFILES)) {
    cpSync(USER_DSH_PROFILES, join(dshHome, 'profiles'), {
      recursive: true,
      filter: (src) => !src.includes('node_modules'),
    });
  }
  // T-462：临时配置**开局就是桩模型**，不再「先复制用户配置、启动后再改」。
  // 后者会让预热出来的常驻内核被判「钉死的模型已不在模型配置里」而停掉重开，
  // 重开的第一个回合实测零输出（零 content 帧、done 永不出现），L5/L6 因此全红。
  writeFileSync(cfgPath, JSON.stringify(loopsStubModelConfig(stubBaseUrl), null, 2), 'utf8');
  const userCfgHashBefore = sha256File(USER_MODEL_CONFIG);
  log('临时内核 home：' + dshHome);
  log('临时模型配置：' + cfgPath + '（用户真实配置只读：sha256=' + userCfgHashBefore.slice(0, 12) + '…）');

  writeFileSync(STATE_FILE, JSON.stringify({ runDir, dataPath, dshHome, cfgPath, startedAt, backendPort: BACKEND_PORT, frontPort: FRONT_PORT }, null, 2), 'utf8');
  log('临时数据目录：' + dataPath);

  const backendEnv: NodeJS.ProcessEnv = {
    ...process.env,
    LIZUI_DATA_DIR: dataPath,
    LIZUI_VAULTS_DIR: vaultsPath,
    NOVEL_ASSISTANT_DB_PATH: join(dataPath, 'novel_assistant.db'),
    TESTING: '1',
    // T-453/D1：声明严格隔离 —— 后端启动自检会打印三个实际落点并断言它们都在本次临时目录里；
    // 任何一项落回用户目录，后端直接起不来（不许带病运行）。
    LIZUI_ISOLATION: 'strict',
    DSH_HOME: dshHome,
    LZH_MODEL_CONFIG_PATH: cfgPath,
    // T-453/D3：临时配置里只种 1 个桩模型，而复制来的用户配置有 13 个 ——「缩水过半」
    // 闸门会直接拒写（实测 500：模型 13 → 1）。这里缩水是**故意**的，写的又是随 runDir
    // 一起删掉的临时副本（用户那份只读、前后比对 sha256），所以显式放行。
    LZH_ALLOW_CONFIG_SHRINK: '1',
    // 内核启动闸门（dsh_bridge._inject_provider_key）要求「选中的模型」和「profile 的
    // agent-default-model」两条路由都拿得到 key。profile 默认那条是 agnes，而临时配置里
    // 只种了桩模型 —— 于是内核直接拒绝启动（实测：capability_gap / credentials_routes，
    // 一个 content 帧都不发，界面只长出 2 次短文本）。这里给那条路由一把假 key：
    // 随后路由同步会把 agent-default-model 改写成桩模型，agnes 不会被真的调用。
    LZH_LLM_KEY: 'sk-loops-stub-not-a-real-key',
    // T-453/D2：闭环栈是**故意**把内核指到本机测试桩（LAN:8871）的，所以显式声明白名单。
    // 生产运行没有这条声明，桩地址一律被拒（事故里正是它被当成真路由写进了内核）。
    LZH_ROUTE_ALLOW_HOSTS: lanAddress() + ',127.0.0.1',
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
  };
  // --log-level info 放在 app 路径前面：start-all.ps1 按命令行子串 'uvicorn app.main:app' 杀进程（不看端口）
  const backend = spawn('python', ['-m', 'uvicorn', '--log-level', 'info', 'app.main:app', '--host', '127.0.0.1', '--port', String(BACKEND_PORT)], {
    cwd: BACKEND_ROOT,
    env: backendEnv,
    shell: false,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  procs.push(backend);
  const logStream = (await import('node:fs')).createWriteStream(BACKEND_LOG, { flags: 'w' });
  backend.stdout?.pipe(logStream);
  backend.stderr?.pipe(logStream);
  backend.on('exit', (code) => log('后端退出 code=' + code));

  await waitForHttp(BACKEND_URL + '/api/health', 240_000, '闭环后端');
  log('后端就绪 ' + BACKEND_URL);
  await assertIsolationSelfCheck(cfgPath, dshHome, dataPath);
  await seed(dataPath);

  const viteBin = join(FRONTEND_ROOT, 'node_modules', 'vite', 'bin', 'vite.js');
  if (!existsSync(viteBin)) throw new Error('找不到 vite：' + viteBin + '（先 npm install）');
  const front = spawn(process.execPath, [viteBin, 'dev', '--port', String(FRONT_PORT), '--strictPort'], {
    cwd: FRONTEND_ROOT,
    env: { ...process.env, VITE_PORT: String(FRONT_PORT), VITE_API_TARGET: BACKEND_URL },
    shell: false,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  procs.push(front);
  front.on('exit', (code) => log('dev server 退出 code=' + code));
  await waitForHttp(FRONT_URL, 180_000, '闭环 dev server');
  log('dev server 就绪 ' + FRONT_URL);

  return async () => {
    // ③ teardown：先抓「跑着的时候」的 netstat（关掉之后就什么都看不到了）
    const netstatLoops = listenLines([BACKEND_PORT, FRONT_PORT]).lines;
    const netstatUserAfterListen = listenLines([8000, 5200]).lines;

    for (const p of procs) {
      if (p.exitCode !== null || !p.pid) continue;
      try {
        if (process.platform === 'win32') spawn('taskkill', ['/pid', String(p.pid), '/T', '/F'], { shell: false, stdio: 'ignore' });
        else p.kill('SIGTERM');
      } catch (err) {
        log('回收子进程失败：' + String(err));
      }
    }
    await sleep(2500);

    // ④ 再记一份用户数据快照并逐项对比
    const userAfter = snapshotUserData(REPO_ROOT, BACKEND_DATA);
    const tempState = dirSize(runDir);
    log('临时目录体量：' + tempState.files + ' 个文件 / ' + tempState.bytes + ' 字节');

    const report: IsolationReport = {
      dataDir: dataPath,
      userDataBefore: userBefore,
      userDataAfter: userAfter,
      checks: [],
      allowedNewPaths: ALLOWED_NEW_PATHS,
      netstatLoops,
      netstatUserBefore,
      netstatUserAfter: netstatUserAfterListen,
      tempDirRemoved: null,
      ok: false,
    };
    report.checks = compareIsolation(userBefore, userAfter, report);
    // T-453/D3：事故就是用户 backend/config/model_config.json 被覆盖成 1 个假模型，
    // 而 backend/data 一个文件都没变 —— 所以配置文件必须单独验一次哈希。
    const userCfgHashAfter = sha256File(USER_MODEL_CONFIG);
    report.checks.push({
      name: '用户模型配置未被改写',
      ok: userCfgHashAfter === userCfgHashBefore,
      detail:
        userCfgHashAfter === userCfgHashBefore
          ? 'backend/config/model_config.json 前后 sha256 一致（' + userCfgHashBefore.slice(0, 12) + '…）'
          : '前后 sha256 不一致：' + userCfgHashBefore + ' → ' + userCfgHashAfter,
    });

    // ⑤ 删临时目录并复核
    let removed = false;
    for (let i = 0; i < 10; i++) {
      try {
        rmSync(runDir, { recursive: true, force: true });
      } catch {
        /* 文件还被占着：等一下重试 */
      }
      if (!existsSync(runDir)) {
        removed = true;
        break;
      }
      await sleep(600);
    }
    report.tempDirRemoved = removed;
    report.ok = report.checks.every((c) => c.ok) && removed;

    writeFileSync(join(ARTIFACTS, 'isolation.json'), JSON.stringify(report, null, 2), 'utf8');
    writeFileSync(join(ARTIFACTS, 'isolation.md'), isolationMarkdown(report), 'utf8');
    log('隔离自证：' + (report.ok ? '✅ 全部通过' : '❌ 有检查项不成立（见 .artifacts/isolation.md）'));
    log('临时目录 ' + runDir + ' ' + (removed ? '已删除' : '未能删除（被进程占着）'));
  };
}
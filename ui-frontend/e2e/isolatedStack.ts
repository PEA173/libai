/**
 * e2e 独立数据栈：一条命令把「后端 + dev server + 一份空库」拉起来，跑完全部拆掉。
 *
 * 为什么需要：Playwright 起的浏览器连的是开发用后端，孵化项目走的是
 * 「IndexedDB + 轮询 PUT」双写，所以每跑一次门禁就往开发真库里留一个空壳
 * （实测一次 Create Novel +1 个，版本 666→668）。
 *
 * 隔离靠的是 backend/app/core/paths.py 上的两个开关：
 *   LIZUI_DATA_DIR   → app.db / crawler.db / incubation.db 全跟着走
 *   LIZUI_VAULTS_DIR → per-novel 的 world_model.db
 *
 * 起不来就**直接失败**，不悄悄退回开发栈：
 * 静默回落会让"跑过了"变成"污染了开发库还全绿"，那比红更糟。
 *
 * 用法：`E2E_ISOLATED=1 npx playwright test ...`（默认不设就是老行为，连你正在跑的 5200）。
 */
import { spawn, type ChildProcess } from 'node:child_process';
import { mkdtempSync, rmSync, existsSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

const BACKEND_PORT = Number(process.env.E2E_BACKEND_PORT) || 8123;
const FRONT_PORT = Number(process.env.E2E_FRONT_PORT) || 5300;
const BACKEND_URL = `http://127.0.0.1:${BACKEND_PORT}`;
const FRONT_URL = `http://127.0.0.1:${FRONT_PORT}`;

const REPO_FRONTEND = process.cwd();
const REPO_BACKEND = resolve(REPO_FRONTEND, '..', 'backend');

const procs: ChildProcess[] = [];
let dataDir: string | null = null;

const log = (msg: string) => console.log(`[e2e-isolated] ${msg}`);

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

async function waitForHttp(url: string, timeoutMs: number, label: string): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(2000) });
      if (res.ok) return;
    } catch {
      /* 还没起来，继续等 */
    }
    await sleep(500);
  }
  throw new Error(`${label} 在 ${timeoutMs}ms 内没有就绪：${url}`);
}

function start(cmd: string, args: string[], opts: { cwd: string; env: NodeJS.ProcessEnv; label: string }): ChildProcess {
  const p = spawn(cmd, args, {
    cwd: opts.cwd,
    env: opts.env,
    shell: false,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  const tag = opts.label;
  p.stdout?.on('data', (d) => process.stdout.write(`  [${tag}] ${d}`));
  p.stderr?.on('data', (d) => process.stderr.write(`  [${tag}] ${d}`));
  p.on('exit', (code) => log(`${tag} 退出，code=${code}`));
  procs.push(p);
  return p;
}

/** 种一条最小数据：一部作品 + 一个孵化项目。没有它们，一堆用例会静默 skip，隔离就变成"少测了" */
async function seedFixtures(): Promise<void> {
  // 端点是 POST /api/novel/create（AGENTS.md 表里写的 POST /api/novel 是错的，实测 404）。
  // mode=minimal 时后端会按项目模板自动带出第一章，所以不另外 POST 章节。
  const novelRes = await fetch(`${BACKEND_URL}/api/novel/create?mode=minimal`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ title: 'e2e 冒烟作品', description: '隔离栈自动种下的测试数据', genre: '都市', tags: [] }),
  });
  if (!novelRes.ok) throw new Error(`种作品失败：${novelRes.status} ${(await novelRes.text()).slice(0, 200)}`);

  const list = await (await fetch(`${BACKEND_URL}/api/novel/list`)).json();
  const novels = Array.isArray(list?.data?.novels) ? list.data.novels : Array.isArray(list?.data) ? list.data : [];
  if (novels.length === 0) throw new Error('种完作品后 /api/novel/list 仍然为空，后续用例会静默 skip');
  const novelId = String(novels[0].id ?? novels[0].novel_id);

  const chapters = await (await fetch(`${BACKEND_URL}/api/novel/${novelId}/chapters`)).json();
  const chCount = Array.isArray(chapters?.data) ? chapters.data.length : Array.isArray(chapters) ? chapters.length : 0;
  log(`种子作品 id=${novelId} 章节数=${chCount}`);

  // 孵化项目：客户端是 IndexedDB + 轮询 PUT，这里直接按同一份契约 PUT 一条
  const projectId = 'ip_e2e_seed_0001';
  const payload = JSON.stringify({
    project_id: projectId,
    project_name: 'e2e 冒烟项目',
    status: 'in_progress',
    incubation_step: 1,
    current_step: 'workspace',
    current_stage: 'source',
    source_selection_status: 'pending',
    selected_sources: ['inspiration'],
    source_processing_status: {},
    stage_progress: { source: 'in_progress' },
    stage_contents: {},
    // 孵化定位（频道 + 分类）必须有：没有它工作区会停在「请先选择频道」的前置门禁上，
    // 三列（含右侧 AI 助手面板）根本不挂载，任何要操作面板的用例都会扑空。
    blueprint: { channel: 'male', category: '都市高武' },
  });
  const put = await fetch(`${BACKEND_URL}/api/incubate/sync/projects/${projectId}`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ data: payload }),
  });
  if (!put.ok) log(`种孵化项目返回 ${put.status}`);
  log(`种子数据：novel=${novelId} project=${projectId}`);
}

export default async function globalSetup(): Promise<() => Promise<void>> {
  if (process.env.E2E_ISOLATED !== '1') {
    log('未开启（E2E_ISOLATED!=1）：沿用当前 dev server 与开发后端');
    return async () => {};
  }

  const baseTmp = process.env.E2E_TMP_DIR || resolve(REPO_FRONTEND, '..', '.tmp_e2e');
  if (!existsSync(baseTmp)) {
    try {
      const { mkdirSync } = await import('node:fs');
      mkdirSync(baseTmp, { recursive: true });
    } catch {}
  }
  dataDir = mkdtempSync(join(baseTmp, 'lizui-e2e-'));
  // 先确认找得到 backend：cwd 不对时报清楚，而不是等 uvicorn 以 90 秒超时收场
  if (!existsSync(join(REPO_BACKEND, 'app', 'main.py'))) {
    throw new Error(`找不到 backend/app/main.py（推断路径 ${REPO_BACKEND}）；请从 ui-frontend 目录跑 playwright`);
  }
  const vaultsDir = join(dataDir, 'vaults');
  const activeDataDir = join(dataDir, 'data');
  try {
    const { mkdirSync } = await import('node:fs');
    mkdirSync(activeDataDir, { recursive: true });
    mkdirSync(vaultsDir, { recursive: true });
    writeFileSync(join(baseTmp, 'lizui-e2e-active-datadir.txt'), activeDataDir, 'utf-8');
    writeFileSync(join(tmpdir(), 'lizui-e2e-active-datadir.txt'), activeDataDir, 'utf-8');
  } catch {}
  log(`隔离数据目录：${dataDir}`);

  const backendEnv: NodeJS.ProcessEnv = {
    ...process.env,
    LIZUI_DATA_DIR: activeDataDir,
    LIZUI_VAULTS_DIR: vaultsDir,
    NOVEL_ASSISTANT_DB_PATH: join(activeDataDir, 'novel_assistant.db'),
    TESTING: '1',
    E2E_ISOLATED: '1',
    // 不挂 --reload：它在这套环境里不可信，且测试期间根本不该改代码
    PYTHONIOENCODING: 'utf-8',
  };
  /* 参数顺序不是随手写的：`start-all.ps1` 的"清理旧实例"按命令行子串匹配杀进程
     （`$cl -match 'uvicorn app.main:app'`，**不看端口**），所以测试栈的 8123
     也会被它一起清掉——实测 02:20 那次跑到一半后端整个消失：
     所有 /api 同时 proxy error、/settings 抛 500、18 条项目级用例因为侧栏取不到
     数据而 skip。把 `--log-level info`（uvicorn 的默认值，行为零变化）放到 app 路径
     前面，命令行里就不再出现那个子串，扫不到我们。
     根治应在运维侧：清理要按端口/自己起的 PID 收口，而不是按模块名字串杀。 */
  start(
    'python',
    ['-m', 'uvicorn', '--log-level', 'info', 'app.main:app', '--host', '127.0.0.1', '--port', String(BACKEND_PORT)],
    {
      cwd: REPO_BACKEND,
      env: backendEnv,
      label: 'backend',
    },
  );
  // 实测冷启一次 `python -c "import app.main"` 就要 65s（crawler/glyph 词典 + 一堆单例），
  // 再加 init_db_tables 与 uvicorn 绑定 → 90s 的门槛在机器稍忙时就够不着
  // （实测 02:2x 那次直接超了）。这不是断言，是"服务起没起来"的门槛，抬到 180s；
  // 起不来仍然会抛错，不会把真坏的启动洗白。
  await waitForHttp(`${BACKEND_URL}/api/health`, 180_000, '测试后端');
  log(`测试后端就绪 ${BACKEND_URL}`);

  await seedFixtures();

  const frontEnv: NodeJS.ProcessEnv = {
    ...process.env,
    VITE_PORT: String(FRONT_PORT),
    VITE_API_TARGET: BACKEND_URL,
  };
  // 不用 npm：Node 18+ 对 spawn('.cmd') 直接抛 EINVAL（安全修复），
  // 而 shell:true 会把参数交给 cmd.exe，端口号这类数字参数容易被再解析一遍。
  // 直接用当前 node 跑 vite 的 bin，跨平台且少一层进程树。
  const viteBin = join(REPO_FRONTEND, 'node_modules', 'vite', 'bin', 'vite.js');
  if (!existsSync(viteBin)) throw new Error(`找不到 vite：${viteBin}（先 npm install）`);
  start(process.execPath, [viteBin, 'dev', '--port', String(FRONT_PORT), '--strictPort'], {
    cwd: REPO_FRONTEND,
    env: frontEnv,
    label: 'vite',
  });
  await waitForHttp(FRONT_URL, 90_000, '测试 dev server');
  log(`测试 dev server 就绪 ${FRONT_URL}`);

  // baseURL 由 playwright.config.ts 按同一个 E2E_FRONT_PORT 算出来
  // （配置文件先于 globalSetup 求值，在这里写 env 已经来不及）
  log(`测试将打到 ${FRONT_URL}`);

  return async () => {
    const alive: ChildProcess[] = [];
    for (const p of procs) {
      if (p.exitCode !== null) continue;
      try {
        // Windows 下 vite/node 会派生子进程树，只 kill 父进程会留下握着文件句柄的孤儿
        if (process.platform === 'win32' && p.pid) {
          spawn('taskkill', ['/pid', String(p.pid), '/T', '/F'], { shell: false });
        } else {
          p.kill('SIGTERM');
        }
        alive.push(p);
      } catch (e) {
        log(`回收子进程失败：${String(e)}`);
      }
    }
    // 等进程真的退了再删目录：Windows 上先 rm 会 EPERM（文件还被占着）
    const deadline = Date.now() + 8000;
    while (alive.some((p) => p.exitCode === null) && Date.now() < deadline) await sleep(200);

    if (dataDir) {
      let lastErr: unknown = null;
      for (let i = 0; i < 10; i++) {
        try {
          if (existsSync(dataDir)) rmSync(dataDir, { recursive: true, force: true });
          lastErr = null;
          break;
        } catch (e) {
          lastErr = e;
          await sleep(500);
        }
      }
      if (lastErr) log(`隔离目录删除失败（留手删）：${dataDir} —— ${String(lastErr)}`);
      else log(`已删除隔离数据目录 ${dataDir}`);
    }
    // Both marker files are written during setup; remove both during teardown.
    try {
      const tempMarkFile = join(tmpdir(), 'lizui-e2e-active-datadir.txt');
      const baseMarkFile = join(baseTmp, 'lizui-e2e-active-datadir.txt');
      if (existsSync(tempMarkFile)) rmSync(tempMarkFile, { force: true });
      if (existsSync(baseMarkFile)) rmSync(baseMarkFile, { force: true });
    } catch {}
  };
}

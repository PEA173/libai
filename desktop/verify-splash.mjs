/**
 * verify-splash.mjs — 桌面壳启动页的真机证据（T-365）
 *
 * 做三件事，全部是「跑真 Electron 拿真输出」，不靠读源码猜：
 *   A. 三阶段 + 超时态各截一张图（desktop/_t365-splash-*.png）——证明启动页真的能显示阶段；
 *   B. 真启动一次：断言壳先 loadFile('splash.html')，最后 loadURL 落到 5200；
 *   C. 超时路径：把后端判据指到一个死端口 + 把超时压到 2s，断言最后停在超时态、没有切页。
 *
 * 前提：B 需要后端 :8000 与前端 :5200 已在运行（先跑 .\start-all.ps1）。
 * 用法：node desktop/verify-splash.mjs
 */
import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ELECTRON = path.join(__dirname, 'node_modules', 'electron', 'dist', 'electron.exe');
const SPLASH = path.join(__dirname, 'splash.html');

let failures = 0;
const pass = (m, d) => console.log('PASS', m, d === undefined ? '' : JSON.stringify(d));
const fail = (m, d) => {
  failures += 1;
  console.error('FAIL', m, d === undefined ? '' : JSON.stringify(d));
};

const runElectron = (args, envExtra, timeoutMs) =>
  new Promise((resolve) => {
    const env = { ...process.env, ...envExtra };
    delete env.ELECTRON_RUN_AS_NODE; // 本机 shell 会带这个变量，不清掉 Electron 会退化成纯 Node
    const child = spawn(ELECTRON, ['.', ...args], { cwd: __dirname, env, windowsHide: true });
    let out = '';
    child.stdout.on('data', (d) => (out += d.toString()));
    child.stderr.on('data', (d) => (out += d.toString()));
    const timer = setTimeout(() => child.kill(), timeoutMs);
    child.on('exit', (code) => {
      clearTimeout(timer);
      resolve({ code, out });
    });
  });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

if (!fs.existsSync(ELECTRON)) {
  fail('桌面壳未安装（缺 desktop/node_modules/electron）');
  process.exit(1);
}
if (!fs.existsSync(SPLASH)) fail('缺 desktop/splash.html');

// ---------- A. 三阶段截图 ----------
console.log('--- A. 启动页三阶段 + 超时态截图 ---');
const shots = ['services', 'ui', 'ready', 'timeout'];
for (const stage of shots) fs.rmSync(path.join(__dirname, `_t365-splash-${stage}.png`), { force: true });
const shotRun = await runElectron(['--splash-shots'], {}, 60000);
for (const stage of shots) {
  const file = path.join(__dirname, `_t365-splash-${stage}.png`);
  const ok = fs.existsSync(file) && fs.statSync(file).size > 3000;
  if (ok) pass(`启动页 ${stage} 截图已生成`, { file: path.basename(file), bytes: fs.statSync(file).size });
  else fail(`启动页 ${stage} 截图缺失/过小`, { exit: shotRun.code });
}

// ---------- B. 真启动：先 splash，最后落 5200 ----------
console.log('--- B. 真启动顺序：splash.html → 5200 ---');
const evidenceFile = path.join(__dirname, '_t365-startup-evidence.json');
fs.rmSync(evidenceFile, { force: true });
const realRun = await runElectron([`--splash-evidence=${evidenceFile}`, '--splash-exit'], { LIZUI_SHELL_TIMEOUT_MS: '90000' }, 120000);
let evidence = null;
try {
  evidence = JSON.parse(fs.readFileSync(evidenceFile, 'utf8'));
} catch (e) {
  fail('启动证据没写出来', { exit: realRun.code, tail: realRun.out.slice(-400) });
}
if (evidence) {
  const events = evidence.events || [];
  const firstFile = events.find((e) => e.kind === 'loadFile');
  const navs = events.filter((e) => e.kind === 'loadURL');
  if (firstFile && firstFile.detail === 'splash.html') pass('第一条导航是启动页 loadFile(splash.html)');
  else fail('启动页没先加载', firstFile);

  if (navs.length > 0 && String(navs.at(-1).detail).includes('127.0.0.1:5200')) pass('最后一条 loadURL 落在 5200', navs.at(-1));
  else fail('最后一条 loadURL 不是 5200', navs);

  const stageNames = (evidence.stages || []).map((s) => s.stage);
  if (stageNames.includes('services') && stageNames.includes('ready')) pass('阶段文案走完 services → ready', stageNames);
  else fail('阶段没有从启动中走到就绪', stageNames);

  const stageAfterNav = (evidence.stages || []).filter((s) => navs.length && s.t > navs[0].t).map((s) => s.stage);
  if (stageAfterNav.length === 0) pass('切到 5200 之后不再改启动页（不会盖住应用）');
  else fail('切页后还在动启动页', stageAfterNav);
}

// ---------- C. 超时路径（真渲染，假服务） ----------
console.log('--- C. 超时兜底：后端指向死端口 + 超时压到 2s ---');
const timeoutFile = path.join(__dirname, '_t365-timeout-evidence.json');
fs.rmSync(timeoutFile, { force: true });
const timeoutRun = await runElectron(
  [`--splash-evidence=${timeoutFile}`, '--splash-exit'],
  { LIZUI_SHELL_BACKEND: 'http://127.0.0.1:59999', LIZUI_SHELL_TIMEOUT_MS: '2000' },
  60000,
);
let tev = null;
try {
  tev = JSON.parse(fs.readFileSync(timeoutFile, 'utf8'));
} catch (e) {
  fail('超时证据没写出来', { exit: timeoutRun.code });
}
if (tev) {
  const stages = (tev.stages || []).map((s) => s.stage);
  if (stages.includes('timeout')) pass('超时后进入兜底态（启动页显示中性提示 + 重试）', stages);
  else fail('超时没有进入兜底态', stages);
  const navs = (tev.events || []).filter((e) => e.kind === 'loadURL');
  if (navs.length === 0) pass('超时不许切到 5200（否则还是白屏）');
  else fail('超时后仍然切页了', navs);
}

console.log(failures === 0 ? '\n全部通过' : `\n${failures} 项失败`);
process.exit(failures === 0 ? 0 : 1);

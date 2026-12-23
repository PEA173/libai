/**
 * main.mjs — Electron 桌面壳主进程
 *
 * 形态：窗口只加载本机前端 dev server（默认 127.0.0.1:5200），页面里的内置浏览器用
 * <webview>（真 Chromium）渲染。这里负责渲染层做不到的那几件事：
 *   1. 新窗口落点：window.open / target=_blank → 应用内新标签（不弹系统窗口）
 *   2. 右键菜单：Electron 没有浏览器默认右键菜单，得自己按 Chromium 的 params 造一个
 *   3. 下载：will-download 直接落到系统下载目录
 *   4. 证书错误：只告警、不拦（内网/自签场景不要把用户卡在白屏）
 *   5. webview 安全校验：will-attach-webview 把 webPreferences 钉死
 *
 * 启动顺序（见 desktop/README.md）：backend :8000 + vite :5200 先跑起来，再 npm run dev。
 * 前端没起来时本进程每 500ms 重试并打印等待日志，不会静默白屏。
 */
import { app, BrowserWindow, Menu, Tray, nativeImage, clipboard, desktopCapturer, dialog, ipcMain, net as electronNet, protocol, safeStorage, session, shell } from 'electron';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import {
  OPEN_IN_NEW_TAB_CHANNEL,
  WEBVIEW_PARTITION,
  buildContextMenuTemplate,
  decideWindowOpen,
  sanitizeWebviewPreferences,
} from './windowOpenPolicy.mjs';
import {
  BROWSER_SHORTCUT_CHANNEL,
  isNavigationAction,
  resolveBrowserShortcut,
} from './shortcutPolicy.mjs';
import {
  SPLASH_FILE,
  SPLASH_STAGE,
  SPLASH_TEXT,
  createStartupGate,
  isRetrySignal,
  STARTUP_TIMEOUT_MS,
} from './splashPolicy.mjs';
import { createExtensionManager } from './extensions.mjs';
import {
  PDF_PROXY_PRIVILEGES,
  PDF_PROXY_SCHEME,
  buildPdfProxyErrorHeaders,
  buildPdfProxyResponseHeaders,
  parsePdfProxyUrl,
  pickPdfProxyRequestHeaders,
} from './pdfProxyPolicy.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
/** 软件根目录：正式版=安装目录（exe 所在目录），开发版=仓库根目录；所有数据与导出/下载/模型均落在软件根目录内 */
const SOFTWARE_ROOT_DIR = app.isPackaged ? path.dirname(app.getPath('exe')) : path.resolve(__dirname, '..');
const DEFAULT_EXPORTS_DIR = path.join(SOFTWARE_ROOT_DIR, 'exports');
const DOWNLOAD_PREFS_FILE = app.isPackaged
  ? path.join(SOFTWARE_ROOT_DIR, 'data', 'download_preferences.json')
  : path.join(SOFTWARE_ROOT_DIR, 'backend', 'data', 'download_preferences.json');

function readExportPrefs() {
  const fallback = { export_dir: DEFAULT_EXPORTS_DIR, export_ask_save_path: true };
  try {
    if (!fs.existsSync(DOWNLOAD_PREFS_FILE)) return fallback;
    const raw = JSON.parse(fs.readFileSync(DOWNLOAD_PREFS_FILE, 'utf8'));
    const dir = String(raw?.export_dir || '').trim() || DEFAULT_EXPORTS_DIR;
    const ask = typeof raw?.export_ask_save_path === 'boolean' ? raw.export_ask_save_path : true;
    return { export_dir: dir, export_ask_save_path: ask };
  } catch {
    return fallback;
  }
}

function ensureExportDir(dirPath) {
  const resolved = String(dirPath || '').trim() || DEFAULT_EXPORTS_DIR;
  try {
    fs.mkdirSync(resolved, { recursive: true });
    return resolved;
  } catch (e) {
    log('创建导出目录失败，回退默认 exports 目录:', resolved, e?.message ?? String(e));
    try {
      fs.mkdirSync(DEFAULT_EXPORTS_DIR, { recursive: true });
    } catch (e2) {
      log('创建默认导出目录也失败:', DEFAULT_EXPORTS_DIR, e2?.message ?? String(e2));
    }
    return DEFAULT_EXPORTS_DIR;
  }
}
/** T-365：壳内绝对时间基准，日志带上 +ms 与 epoch，便于和 start-all.ps1 的时间线对齐 */
const SHELL_T0 = Date.now();
let DEV_URL = process.env.LIZUI_SHELL_URL || 'http://127.0.0.1:5200';
const SMOKE = process.argv.includes('--smoke');
const SMOKE_URL = process.env.LIZUI_SHELL_SMOKE_URL || 'data:text/html,<title>smoke</title><h1>smoke</h1>';
/** 后端地址：启动页要等它 /api/health 起来才切到应用（正式打包版启动时动态分配端口） */
let BACKEND_BASE = process.env.LIZUI_SHELL_BACKEND || 'http://127.0.0.1:8000';
let packagedBackendProc = null;
let packagedAppReady = false;
let packagedFatalReported = false;
let packagedBackendPort = 18765;
let packagedBackendSpawnSpec = null;
let packagedBackendStopping = false;
let packagedBackendRestarting = false;
let packagedBackendRestartTimer = null;
let packagedBackendWatchdogTimer = null;
let packagedBackendRestartHistory = [];
let packagedBackendHealthFailCount = 0;

function reportPackagedStartupFailure(detail) {
  if (!app.isPackaged || SMOKE || packagedFatalReported) return;
  packagedFatalReported = true;
  log('正式版启动失败，弹窗告知并退出:', detail);
  try {
    dialog.showErrorBox(
      '梨白 · 笔最好使 — 启动失败',
      `${detail}\n\n常见原因：\n1. 安全软件误拦截了内置服务程序，请将安装目录加入信任区后重试；\n2. 安装目录缺少写入权限，建议重新安装到非系统盘目录。\n\n诊断日志：${LOG_FILE}`,
    );
  } catch (e) {
    log('弹出启动失败提示框异常:', e?.message ?? String(e));
  }
  stopPackagedBackend();
  app.exit(1);
}

function findFreePort(preferred = 18765, timeoutMs = 5000) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (port) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(port);
    };
    const timer = setTimeout(() => {
      log('探测空闲端口超时，回退默认端口:', preferred);
      finish(preferred);
    }, timeoutMs);

    const srv = net.createServer();
    srv.unref();
    srv.on('error', () => {
      const srv2 = net.createServer();
      srv2.unref();
      srv2.on('error', (err) => {
        log('随机端口探测失败，回退默认端口:', err?.message ?? String(err));
        finish(preferred);
      });
      srv2.listen(0, '127.0.0.1', () => {
        const addr = srv2.address();
        const port = typeof addr === 'object' && addr ? addr.port : preferred;
        srv2.close(() => finish(port));
      });
    });
    srv.listen(preferred, '127.0.0.1', () => {
      srv.close(() => finish(preferred));
    });
  });
}

async function startPackagedBackendIfNeeded() {
  if (!app.isPackaged || SMOKE) return;
  const backendExe = path.join(process.resourcesPath, 'backend', 'libai-backend.exe');
  if (!fs.existsSync(backendExe)) {
    log('未找到内置后端程序:', backendExe);
    reportPackagedStartupFailure('未找到软件核心服务组件，安装包可能不完整或已被安全软件移除。');
    return;
  }
  const port = await findFreePort(18765);
  packagedBackendPort = port;
  packagedBackendStopping = false;
  // 所有用户数据、下载、导出、本地模型、MCP 外部连接与插件全部落在软件安装目录内（与程序同目录）
  const userWorkspace = SOFTWARE_ROOT_DIR;
  const dataDir = path.join(userWorkspace, 'data');
  const downloadsDir = path.join(userWorkspace, 'downloads');
  const exportsDir = path.join(userWorkspace, 'exports');
  const modelsDir = path.join(userWorkspace, 'models');
  const mcpDir = path.join(userWorkspace, 'mcp');
  const pluginsDir = path.join(userWorkspace, 'plugins');
  for (const d of [dataDir, downloadsDir, exportsDir, modelsDir, mcpDir, pluginsDir]) {
    try { fs.mkdirSync(d, { recursive: true }); } catch (e) { log('创建用户目录失败:', d, e?.message ?? String(e)); }
  }

  const frontendDist = path.join(process.resourcesPath, 'frontend');
  const skillsDir = path.join(process.resourcesPath, 'skills');

  BACKEND_BASE = `http://127.0.0.1:${port}`;
  DEV_URL = BACKEND_BASE;
  process.env.LIZUI_ALLOW_BACKEND_STATIC = '1';

  packagedBackendSpawnSpec = {
    exe: backendExe,
    cwd: path.dirname(backendExe),
    env: {
      ...process.env,
      LIZUI_PACKAGED: '1',
      LIZUI_PORT: String(port),
      PORT: String(port),
      LIZUI_HOST: process.env.LIZUI_LAN_SHARE === '1' ? '0.0.0.0' : '127.0.0.1',
      LIZUI_OLLAMA_PORT: '11435',
      LIZUI_LLAMA_SERVER_PORT: '18080',
      LIZUI_DATA_DIR: dataDir,
      LIZUI_MODELS_DIR: modelsDir,
      LIZUI_VAULTS_DIR: path.join(dataDir, 'vaults'),
      LIZUI_SKILLS_DIR: skillsDir,
      LIZUI_MCP_DIR: mcpDir,
      LIZUI_PLUGINS_DIR: pluginsDir,
      LIZUI_DOWNLOADS_DIR: downloadsDir,
      LIZUI_EXPORTS_DIR: exportsDir,
      LZH_WEB_STATIC: 'on',
      LZH_WEB_DIST: frontendDist,
      // 后端热更新兼容判断的版本真源（冻结版读不到 desktop/package.json）
      LZH_APP_VERSION: app.getVersion(),
      LIBAI_DESKTOP_EXE: app.getPath('exe'),
      PYTHONIOENCODING: 'utf-8',
    },
  };

  log('启动内置后端:', backendExe, 'port=', port, 'workspace=', userWorkspace);
  spawnPackagedBackendProcess();
}

/**
 * 批次 S / P1-4：后端退出原因持久化。
 * 单条 JSONL 写入 data/logs/exit.log，含时间、pid、code、sig、原因分类与
 * backend.log 最后 40 行。原因只按可观测事实判定，不猜用户的操作意图：
 *   normal_shutdown = 应用主动停止（stopping=true）
 *   normal          = 进程自然退出（code=0）
 *   crash           = 非主动停止且非 0 退出码（含 taskkill /F 强杀）
 */
function recordBackendExit(code, sig, childPid) {
  try {
    const logsDir = path.join(SOFTWARE_ROOT_DIR, 'data', 'logs');
    fs.mkdirSync(logsDir, { recursive: true });
    const reason = packagedBackendStopping ? 'normal_shutdown' : (code === 0 ? 'normal' : 'crash');
    let tail = [];
    const backendLog = path.join(logsDir, 'backend.log');
    try {
      if (fs.existsSync(backendLog)) {
        const content = fs.readFileSync(backendLog, 'utf8');
        tail = content.split(/\r?\n/).filter(Boolean).slice(-40);
      }
    } catch (e) {
      tail = [`[读取最后日志失败] ${e?.message ?? String(e)}`];
    }
    const record = {
      at: new Date().toISOString(),
      pid: childPid ?? null,
      code: code ?? null,
      sig: sig ?? null,
      reason,
      stopping: Boolean(packagedBackendStopping),
      appReady: Boolean(packagedAppReady),
      tail,
    };
    fs.appendFileSync(path.join(logsDir, 'exit.log'), JSON.stringify(record) + '\n', 'utf8');
  } catch (e) {
    log('写入后端退出记录失败:', e?.message ?? String(e));
  }
}

function spawnPackagedBackendProcess() {
  if (!packagedBackendSpawnSpec || packagedBackendStopping) return;
  const { exe, cwd, env } = packagedBackendSpawnSpec;
  let logStream = null;
  try {
    const logsDir = path.join(SOFTWARE_ROOT_DIR, 'data', 'logs');
    fs.mkdirSync(logsDir, { recursive: true });
    const logFile = path.join(logsDir, 'backend.log');
    try {
      if (fs.existsSync(logFile) && fs.statSync(logFile).size > 10 * 1024 * 1024) {
        const bakFile = `${logFile}.bak`;
        if (fs.existsSync(bakFile)) fs.unlinkSync(bakFile);
        fs.renameSync(logFile, bakFile);
      }
    } catch {}
    logStream = fs.openSync(logFile, 'a');
  } catch (e) {
    log('打开后端日志文件失败，退回 ignore:', e?.message ?? String(e));
  }
  const child = spawn(exe, [], {
    cwd,
    windowsHide: true,
    stdio: logStream !== null ? ['ignore', logStream, logStream] : 'ignore',
    env,
  });
  if (logStream !== null) {
    try { fs.closeSync(logStream); } catch {}
  }
  child.on('exit', (code, sig) => {
    log('内置后端退出:', { code, sig, stopping: packagedBackendStopping, ready: packagedAppReady });
    recordBackendExit(code, sig, child.pid);
    if (packagedBackendProc === child) packagedBackendProc = null;
    if (packagedBackendStopping) return;
    if (!packagedAppReady && code !== 0) {
      reportPackagedStartupFailure(`软件核心服务意外退出（退出码 ${code ?? '未知'}），无法进入主界面。`);
      return;
    }
    if (packagedAppReady) {
      scheduleSilentBackendRestart(`exit(${code ?? sig ?? 'unknown'})`);
    }
  });
  packagedBackendProc = child;
  packagedBackendHealthFailCount = 0;
}

function scheduleSilentBackendRestart(reason) {
  if (!app.isPackaged || SMOKE || packagedBackendStopping || packagedBackendRestarting || !packagedBackendSpawnSpec) {
    return;
  }
  packagedBackendRestarting = true;
  if (packagedBackendRestartTimer) {
    clearTimeout(packagedBackendRestartTimer);
    packagedBackendRestartTimer = null;
  }
  const now = Date.now();
  packagedBackendRestartHistory = packagedBackendRestartHistory.filter((ts) => now - ts < 600_000);
  if (packagedBackendRestartHistory.length >= 5) {
    log(`内置后端在 10 分钟内已重启 ${packagedBackendRestartHistory.length} 次 (${reason})，停止自动重启并提示用户`);
    packagedBackendRestarting = false;
    if (packagedBackendWatchdogTimer) {
      clearInterval(packagedBackendWatchdogTimer);
      packagedBackendWatchdogTimer = null;
    }
    try {
      dialog.showErrorBox(
        '核心服务多次异常退出',
        '软件核心服务在短时间内多次异常退出，已停止自动重启。请重启软件或查看安装目录下 data/logs/backend.log 反馈给开发者。',
      );
    } catch (e) {
      log('弹出重启超限提示失败:', e?.message ?? String(e));
    }
    return;
  }
  const delayMs = packagedBackendRestartHistory.length >= 3 ? 5000 : 1200;
  log(`检测到内置后端离线 (${reason})，${delayMs}ms 后静默重启 (port=${packagedBackendPort})`);
  packagedBackendRestartTimer = setTimeout(() => {
    packagedBackendRestartTimer = null;
    if (packagedBackendStopping) {
      packagedBackendRestarting = false;
      return;
    }
    packagedBackendRestartHistory.push(Date.now());
    try {
      spawnPackagedBackendProcess();
      log('内置后端静默重启已拉起:', { pid: packagedBackendProc?.pid, port: packagedBackendPort });
    } catch (e) {
      log('内置后端静默重启失败:', e?.message ?? String(e));
    } finally {
      packagedBackendRestarting = false;
    }
  }, delayMs);
}

function probeBackendHealth(timeoutMs = 4000) {
  return new Promise((resolve) => {
    try {
      const req = http.get(`${BACKEND_BASE}/api/health`, { timeout: timeoutMs }, (res) => {
        res.resume();
        resolve(res.statusCode >= 200 && res.statusCode < 300);
      });
      req.on('timeout', () => {
        req.destroy();
        resolve(false);
      });
      req.on('error', () => resolve(false));
    } catch {
      resolve(false);
    }
  });
}

function startPackagedBackendWatchdog() {
  if (!app.isPackaged || SMOKE || packagedBackendWatchdogTimer) return;
  packagedBackendWatchdogTimer = setInterval(async () => {
    if (packagedBackendStopping || packagedBackendRestarting || !packagedAppReady) return;
    if (!packagedBackendProc) {
      scheduleSilentBackendRestart('watchdog_no_process');
      return;
    }
    const ok = await probeBackendHealth(4000);
    if (ok) {
      packagedBackendHealthFailCount = 0;
      return;
    }
    packagedBackendHealthFailCount += 1;
    log('内置后端健康探测失败:', { count: packagedBackendHealthFailCount });
    if (packagedBackendHealthFailCount >= 3) {
      packagedBackendHealthFailCount = 0;
      const stale = packagedBackendProc;
      packagedBackendProc = null;
      if (stale?.pid) {
        try {
          if (process.platform === 'win32') {
            spawnSync('taskkill', ['/pid', String(stale.pid), '/T', '/F'], {
              windowsHide: true,
              stdio: 'ignore',
              timeout: 4000,
            });
          } else {
            process.kill(stale.pid, 'SIGTERM');
          }
        } catch {}
      }
      scheduleSilentBackendRestart('watchdog_health_timeout');
    }
  }, 12_000);
}

function stopPackagedBackend() {
  packagedBackendStopping = true;
  if (packagedBackendWatchdogTimer) {
    clearInterval(packagedBackendWatchdogTimer);
    packagedBackendWatchdogTimer = null;
  }
  if (packagedBackendRestartTimer) {
    clearTimeout(packagedBackendRestartTimer);
    packagedBackendRestartTimer = null;
  }
  if (!packagedBackendProc || !packagedBackendProc.pid) return;
  const pid = packagedBackendProc.pid;
  packagedBackendProc = null;
  try {
    if (process.platform === 'win32') {
      // 同步结束后端进程树（含子进程 ollama/llama-server），避免覆盖安装/自动更新时锁住目录
      spawnSync('taskkill', ['/pid', String(pid), '/T', '/F'], {
        windowsHide: true,
        stdio: 'ignore',
        timeout: 4000,
      });
    } else {
      process.kill(pid, 'SIGTERM');
    }
  } catch (e) {
    log('关闭内置后端异常:', e?.message ?? String(e));
  }
}
/** T-365 证据/自测开关（正常启动时全部为空，不产生任何额外行为） */
const SPLASH_SHOTS = process.argv.includes('--splash-shots');
const EVIDENCE = (process.argv.find((a) => a.startsWith('--splash-evidence=')) || '').split('=')[1] || '';
const STARTUP_TIMEOUT = Number(process.env.LIZUI_SHELL_TIMEOUT_MS) || STARTUP_TIMEOUT_MS;

/**
 * 日志同时写 stderr 和 desktop/_shell.log：Windows 上 electron.exe 是 GUI 子系统程序，
 * 从终端重定向 stdout 时经常一个字节都拿不到（实测 2026-11-01），日志落文件才是可靠证据。
 */
const LOG_FILE = app.isPackaged
  ? path.join(SOFTWARE_ROOT_DIR, 'data', 'logs', '_shell.log')
  : path.join(path.dirname(fileURLToPath(import.meta.url)), '_shell.log');
try { fs.mkdirSync(path.dirname(LOG_FILE), { recursive: true }); } catch {}
const log = (...args) => {
  const now = Date.now();
  const body = args.map((a) => (typeof a === 'string' ? a : JSON.stringify(a))).join(' ');
  const line = `[shell] pid=${process.pid} +${now - SHELL_T0}ms epoch=${now} ${body}`;
  try {
    fs.appendFileSync(LOG_FILE, `${line}\n`, 'utf8');
  } catch (e) {
    console.error('写日志失败', e);
  }
  if (process.env.LIZUI_SHELL_VERBOSE === '1') {
    console.log(line);
  }
};

// 支持用户本机 VPN 代理与 TUN 虚拟网卡：
// 1. 禁用 QUIC（HTTP/3），避免在 VPN / TUN 环境下 UDP 丢包导致页面（如番茄扫码登录、内置浏览器）长时间白屏或超时
// 2. 放行本机回环地址直连，避免系统代理劫持本机后端（127.0.0.1）与本地推理引擎
app.commandLine.appendSwitch('disable-quic');
app.commandLine.appendSwitch('proxy-bypass-list', '<-loopback>;localhost;127.0.0.1;[::1]');
// P0-1 修复：仅当环境已配置代理环境变量或已有 NO_PROXY 时才合并回环绕过；
// 严禁在无 HTTP_PROXY/HTTPS_PROXY 时裸注 NO_PROXY，否则会毒化 Python 子进程：
// urllib.request.getproxies() 因 getproxies_environment() 非空而短路跳过 Windows 注册表系统代理。
const _hasEnvProxy = Boolean(
  process.env.HTTP_PROXY || process.env.http_proxy ||
  process.env.HTTPS_PROXY || process.env.https_proxy ||
  process.env.ALL_PROXY || process.env.all_proxy,
);
const _existingNoProxy = process.env.NO_PROXY || process.env.no_proxy || '';
if (_hasEnvProxy || _existingNoProxy) {
  const _mergedNoProxy = Array.from(
    new Set([..._existingNoProxy.split(',').map((s) => s.trim()).filter(Boolean), 'localhost', '127.0.0.1', '::1']),
  ).join(',');
  process.env.NO_PROXY = _mergedNoProxy;
  process.env.no_proxy = _mergedNoProxy;
}

/**
 * PDF 取字节的自定义协议必须**在 app ready 之前**declared，之后才有那一组能力位。
 * 晚一步注册的话页面里 fetch('lizui-pdf://…') 直接报未知协议。
 */
protocol.registerSchemesAsPrivileged([{ scheme: PDF_PROXY_SCHEME, privileges: PDF_PROXY_PRIVILEGES }]);

process.on('uncaughtException', (err) => {
  log('[FATAL uncaughtException]', err?.stack || String(err));
});
process.on('unhandledRejection', (reason) => {
  log('[FATAL unhandledRejection]', reason?.stack || String(reason));
});

// 正式版把 Electron userData（浏览器登录态、加密密码库、日志）也放进安装目录的 data/desktop-profile，
// 真正做到软件所有内容 100% 留在安装目录内；开发版独立放到 libai-desktop-dev 互不干扰。
if (app.isPackaged) {
  try {
    const portableUserData = path.join(SOFTWARE_ROOT_DIR, 'data', 'desktop-profile');
    fs.mkdirSync(portableUserData, { recursive: true });
    app.setPath('userData', portableUserData);
  } catch (e) {
    log('设置安装目录内 userData 失败，保留系统默认:', e?.message ?? String(e));
  }
} else {
  try {
    app.setPath('userData', path.join(app.getPath('appData'), 'libai-desktop-dev'));
  } catch (e) {
    log('设置开发版 userData 路径失败:', e?.message ?? String(e));
  }
}

// 单实例锁：严防多实例同时启动争抢 Chromium 用户数据目录与端口互斥锁
if (!SMOKE) {
  try {
    const gotTheLock = app.requestSingleInstanceLock();
    if (!gotTheLock) {
      log('已有桌面实例在运行，退出当前重复实例');
      app.quit();
      process.exit(0);
    }
    app.on('second-instance', () => {
      log('收到第二实例唤醒信号，激活主窗口并置顶呈现');
      if (mainWindow && !mainWindow.isDestroyed()) {
        if (mainWindow.isMinimized()) mainWindow.restore();
        if (!mainWindow.isVisible()) mainWindow.show();
        mainWindow.focus();
      }
    });
  } catch (e) {
    log('单实例锁请求异常:', e?.message ?? String(e));
  }
}

/** @type {BrowserWindow | null} */
let mainWindow = null;
/** @type {Tray | null} */
let appTray = null;
let isQuitting = false;
let closeToTrayEnabled = true;

function getTrayPrefsPath() {
  return path.join(app.getPath('userData'), 'tray-prefs.json');
}

function loadCloseToTrayPref() {
  try {
    const p = getTrayPrefsPath();
    if (fs.existsSync(p)) {
      const parsed = JSON.parse(fs.readFileSync(p, 'utf-8'));
      if (typeof parsed?.closeToTray === 'boolean') {
        closeToTrayEnabled = parsed.closeToTray;
      }
    }
  } catch (e) {
    log('读取托盘后台偏好失败，使用默认开启:', e?.message ?? String(e));
  }
}

function saveCloseToTrayPref(enabled) {
  closeToTrayEnabled = Boolean(enabled);
  try {
    const p = getTrayPrefsPath();
    fs.mkdirSync(path.dirname(p), { recursive: true });
    fs.writeFileSync(p, JSON.stringify({ closeToTray: closeToTrayEnabled }, null, 2), 'utf-8');
  } catch (e) {
    log('保存托盘后台偏好失败:', e?.message ?? String(e));
  }
}

/**
 * 升级后清主会话 HTTP 缓存（2026-12-22 图标旧图问题）。
 * 升级保留 data/desktop-profile，旧版缓存的 logo.png/favicon 等无哈希文件
 * 在有效期内会继续命中，界面显示旧图。版本一变就清一次 HTTP 缓存；
 * 只清缓存，不动 localStorage/登录态（clearStorageData 不在这里用）。
 * 无版本记录也清：老版本没写过记录，升级上来正是要清的那批；全新安装清空缓存无害。
 */
async function clearHttpCacheOnVersionChange() {
  if (!app.isPackaged || SMOKE) return;
  const version = app.getVersion();
  const markerPath = path.join(app.getPath('userData'), 'last-run-version.txt');
  let last = '';
  try { last = fs.readFileSync(markerPath, 'utf-8').trim(); } catch { /* 无记录按已变更处理 */ }
  if (last === version) return;
  try {
    await session.defaultSession.clearCache();
    fs.mkdirSync(path.dirname(markerPath), { recursive: true });
    fs.writeFileSync(markerPath, version, 'utf-8');
    log(`版本变化（${last || '无记录'} → ${version}），已清主会话 HTTP 缓存`);
  } catch (e) {
    // 清失败不写记录，下次启动再试；不挡启动
    log('版本变化清 HTTP 缓存失败，下次启动重试:', e?.message ?? String(e));
  }
}

function showAndFocusMainWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  if (!mainWindow.isVisible()) mainWindow.show();
  mainWindow.focus();
}

function createSystemTray() {
  if (SMOKE || appTray) return;
  try {
    const icoPath = path.join(__dirname, 'assets', 'icon.ico');
    const pngPath = path.join(__dirname, 'assets', 'icon.png');
    const iconFile = fs.existsSync(icoPath) ? icoPath : (fs.existsSync(pngPath) ? pngPath : '');
    if (!iconFile) {
      log('未找到托盘图标文件，跳过系统托盘创建');
      return;
    }
    const img = nativeImage.createFromPath(iconFile);
    appTray = new Tray(img);
    appTray.setToolTip(app.isPackaged ? '梨白 · 笔最好使' : '梨白 · 笔最好使（开发版）');
    const contextMenu = Menu.buildFromTemplate([
      {
        label: '显示主界面',
        click: () => showAndFocusMainWindow(),
      },
      {
        label: '隐藏到后台托盘',
        click: () => {
          if (mainWindow && !mainWindow.isDestroyed()) mainWindow.hide();
        },
      },
      { type: 'separator' },
      {
        label: '重启梨白',
        click: () => {
          void restartApp('tray');
        },
      },
      {
        label: '退出梨白',
        click: () => {
          isQuitting = true;
          app.quit();
        },
      },
    ]);
    appTray.setContextMenu(contextMenu);
    appTray.on('click', () => showAndFocusMainWindow());
    appTray.on('double-click', () => showAndFocusMainWindow());
    log('系统托盘图标已创建');
  } catch (e) {
    log('创建系统托盘失败:', e?.message ?? String(e));
  }
}

ipcMain.handle('lizui:tray-get-close-to-tray', () => ({ enabled: closeToTrayEnabled }));
ipcMain.handle('lizui:tray-set-close-to-tray', (_event, enabled) => {
  saveCloseToTrayPref(Boolean(enabled));
  return { enabled: closeToTrayEnabled };
});

/** 冒烟模式下的共享状态（菜单事件没法从外部观测，只能在这里留档） */
const smokeState = { dir: __dirname, lastContextMenu: null, shortcuts: [] };

/** 把「要在应用内新标签打开」交给渲染层（渲染层 store 建标签并导航） */
function requestInAppTab(url) {
  const target = mainWindow && !mainWindow.isDestroyed() ? mainWindow : null;
  if (!target) {
    log('新标签请求丢弃：主窗口不在', url);
    return false;
  }
  target.webContents.send(OPEN_IN_NEW_TAB_CHANNEL, url);
  return true;
}

/**
 * 内置浏览器扩展（第一批）：管理逻辑在 extensions.mjs，这里只做 Electron 接线——
 * 分区 session、本地文件选择、options 页开同分区窗口（chrome-extension://
 * 进不了应用内标签：webview 只放行 http/https，设置页在设置界面点时也没有
 * 浏览器标签承接，走新标签通道必然打不开）、popup 弹窗小窗、
 * 列表变化广播。扩展装进 persist:lizui-browser 分区，与登录态同处一室
 * （装前权限明示在前端，见方案报告）。
 * 注意：与 configureWebviewChromeIdentity 的 webRequest 改身份标识互不干扰——
 * 那是 session.webRequest 监听，扩展走 Chromium 扩展系统，两条路并存；
 * 个别扩展的 webRequest 拦截与身份标识改写谁先谁后，真机验（沙箱验不了）。
 */
const EXTENSIONS_CHANGED_CHANNEL = 'lizui:extensions-changed';
let extensionManager = null;
let extensionInitPromise = null;
const extensionPopupWindows = new Set();
/** url → 已打开的扩展页面窗口：同个扩展重复点只聚焦，不叠一堆窗 */
const extensionPageWindows = new Map();

async function pickLocalExtensionPath() {
  // Windows 上 openFile 与 openDirectory 不能同框，先问一句选哪种再弹对应框
  const parent = mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined;
  const choice = await dialog.showMessageBox(parent, {
    type: 'question',
    title: '安装本地扩展',
    message: '选择要安装的本地扩展',
    detail: '本地扩展来源不明，风险自担。安装前会先显示它要的权限，确认后才装。',
    buttons: ['选择 .crx / .zip 文件', '选择扩展文件夹', '取消'],
    defaultId: 0,
    cancelId: 2,
  });
  if (choice.response === 2) return null;
  const opts = choice.response === 1
    ? { title: '选择扩展文件夹（里面要有 manifest.json）', properties: ['openDirectory'] }
    : {
      title: '选择扩展包',
      properties: ['openFile'],
      filters: [{ name: '浏览器扩展包', extensions: ['crx', 'zip'] }],
    };
  const res = await dialog.showOpenDialog(parent, opts);
  if (res.canceled || !res.filePaths?.[0]) return null;
  return res.filePaths[0];
}

function createExtensionPageWindow({ url, title, iconDataUrl }, { width, height, minWidth, minHeight }) {
  const existing = extensionPageWindows.get(url);
  if (existing && !existing.isDestroyed()) {
    if (existing.isMinimized()) existing.restore();
    existing.show();
    existing.focus();
    return existing;
  }
  let icon;
  try {
    if (iconDataUrl) icon = nativeImage.createFromDataURL(iconDataUrl);
  } catch { /* 图标坏了就不用，不挡弹窗 */ }
  // 贴主窗口右上打开（像浏览器工具栏弹窗的位置），主窗口不在就居中默认位
  let position = {};
  try {
    if (mainWindow && !mainWindow.isDestroyed()) {
      const bounds = mainWindow.getBounds();
      position = {
        x: Math.max(bounds.x, bounds.x + bounds.width - width - 16),
        y: bounds.y + 72,
      };
    }
  } catch { /* 拿不到主窗口位置就用默认位置 */ }
  const popup = new BrowserWindow({
    width,
    height,
    minWidth,
    minHeight,
    ...position,
    title: title || '扩展',
    autoHideMenuBar: true,
    ...(icon && !icon.isEmpty() ? { icon } : {}),
    webPreferences: {
      // 与内置浏览器同一分区，扩展页才认得自己的 chrome-extension:// 地址
      partition: WEBVIEW_PARTITION,
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
    },
  });
  extensionPopupWindows.add(popup);
  extensionPageWindows.set(url, popup);
  popup.on('closed', () => {
    extensionPopupWindows.delete(popup);
    if (extensionPageWindows.get(url) === popup) extensionPageWindows.delete(url);
  });
  popup.loadURL(url).catch((e) => log('[extensions] 扩展页面加载失败:', url, e?.message ?? e));
  return popup;
}

function createExtensionPopupWindow(opts) {
  return createExtensionPageWindow(opts, { width: 400, height: 600, minWidth: 280, minHeight: 200 });
}

function createExtensionOptionsWindow(opts) {
  return createExtensionPageWindow(opts, { width: 900, height: 700, minWidth: 480, minHeight: 360 });
}

/** 懒初始化：session 必须 app ready 后才拿；IPC 与 whenReady 共用同一份初始化 */
function ensureExtensionManager() {
  if (!extensionManager) {
    extensionManager = createExtensionManager({
      // 正式版 userData = data/desktop-profile，扩展落在 data/desktop-profile/extensions
      // 冒烟模式用独立目录，绝不碰用户真扩展
      baseDir: path.join(app.getPath('userData'), SMOKE ? 'extensions-smoke' : 'extensions'),
      session: session.fromPartition(WEBVIEW_PARTITION),
      pickLocalPath: pickLocalExtensionPath,
      // options 页开同分区窗口（理由见上）；不再走应用内新标签通道
      openOptionsWindow: createExtensionOptionsWindow,
      createPopupWindow: createExtensionPopupWindow,
      // 商店按本机 Chromium 版本发兼容的包，不写死旧版本号
      prodVersion: process.versions.chrome,
      notify: (records) => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send(EXTENSIONS_CHANGED_CHANNEL, records);
        }
      },
      log,
    });
    extensionInitPromise = extensionManager.init()
      .then((summary) => {
        log('[extensions] 初始化完成: 清单', summary.total, '个, 已加载', summary.loaded,
          '个, 失败', summary.failed.length, '个');
        if (summary.failed.length) log('[extensions] 加载失败明细:', summary.failed);
      })
      .catch((e) => log('[extensions] 初始化异常:', e?.stack ?? String(e)));
  }
  return extensionInitPromise.then(() => extensionManager);
}

const extensionIpc = (handler) => async (_event, payload) => {
  try {
    const manager = await ensureExtensionManager();
    return await handler(manager, payload);
  } catch (e) {
    log('[extensions] IPC 异常:', e?.stack ?? String(e));
    return { ok: false, error: `扩展操作失败：${e?.message ?? e}` };
  }
};

ipcMain.handle('lizui:extensions-list', extensionIpc((m) => m.list()));
ipcMain.handle('lizui:extensions-preview-store', extensionIpc((m, p) => m.previewStore(p || {})));
ipcMain.handle('lizui:extensions-preview-link', extensionIpc((m, p) => m.previewLink(p?.url ?? p)));
ipcMain.handle('lizui:extensions-preview-local', extensionIpc((m) => m.previewLocal()));
ipcMain.handle('lizui:extensions-confirm-install', extensionIpc((m, p) => m.confirmInstall(p?.token ?? p)));
ipcMain.handle('lizui:extensions-cancel-preview', extensionIpc((m, p) => m.cancelPreview(p?.token ?? p)));
ipcMain.handle('lizui:extensions-set-enabled', extensionIpc((m, p) => m.setEnabled(p?.id, Boolean(p?.enabled))));
ipcMain.handle('lizui:extensions-remove', extensionIpc((m, p) => m.remove(p?.id ?? p)));
ipcMain.handle('lizui:extensions-open-options', extensionIpc((m, p) => m.openOptions(p?.id ?? p)));
ipcMain.handle('lizui:extensions-open-popup', extensionIpc((m, p) => m.openPopup(p?.id ?? p)));

/** Electron 45 把 goBack/goForward 挪到了 navigationHistory：两边都认，免得某天静默失效 */
function navCapability(contents) {
  const history = contents.navigationHistory;
  return {
    canGoBack: Boolean(history?.canGoBack?.() ?? contents.canGoBack?.()),
    canGoForward: Boolean(history?.canGoForward?.() ?? contents.canGoForward?.()),
    goBack: () => (history?.goBack ? history.goBack() : contents.goBack?.()),
    goForward: () => (history?.goForward ? history.goForward() : contents.goForward?.()),
  };
}

/** 模板（纯数据）→ Electron 菜单项：id 决定点击行为，role 交给 Electron 自己实现编辑动作 */
function toMenuItem(item, contents, params, nav) {
  if (item.type === 'separator') return { type: 'separator' };
  const base = { label: item.label, enabled: item.enabled !== false };
  if (item.role) return { ...base, role: item.role };
  switch (item.id) {
    case 'back':
      return { ...base, click: () => nav.goBack() };
    case 'forward':
      return { ...base, click: () => nav.goForward() };
    case 'reload':
      return { ...base, click: () => contents.reload() };
    case 'open-link-in-new-tab':
      return { ...base, click: () => requestInAppTab(params.linkURL) };
    case 'copy-link-address':
      return { ...base, click: () => void clipboard.writeText(params.linkURL || '') };
    case 'copy-page-address':
      return { ...base, click: () => void clipboard.writeText(contents.getURL()) };
    default:
      return base;
  }
}

/** 所有 webContents（含每个 webview 的 guest）共用的策略：新窗口 + 右键菜单 */
function applyContentsPolicy(contents) {
  contents.setWindowOpenHandler((details) => {
    const decision = decideWindowOpen(details?.url, details?.disposition);
    if (decision.url) {
      log('window.open → 应用内新标签', decision.url, `(${decision.reason})`);
      requestInAppTab(decision.url);
    } else {
      log('window.open 已拦下', JSON.stringify({ url: details?.url ?? '', reason: decision.reason }));
    }
    return { action: decision.action === 'allow' ? 'allow' : 'deny' };
  });

  contents.on('context-menu', (_event, params) => {
    const p = params || {};
    const isWebview = typeof contents.getType === 'function' && contents.getType() === 'webview';

    // 主应用窗口（非内置浏览器 <webview>）的右键由前端 React 全局菜单接管：
    // 绝不弹出带「后退/前进/重新加载」的原生浏览器菜单造成双层重叠。
    // 仅当焦点位于原生可编辑输入区且前端未接管（如普通 input / 无选区正文编辑器）时，
    // 提供纯净中文编辑菜单（撤销/重做/剪切/复制/粘贴/全选）。
    if (!isWebview) {
      if (!p.isEditable) return;
      const editTemplate = [
        { label: '撤销', role: 'undo', enabled: Boolean(p.editFlags?.canUndo) },
        { label: '重做', role: 'redo', enabled: Boolean(p.editFlags?.canRedo) },
        { type: 'separator' },
        { label: '剪切', role: 'cut', enabled: Boolean(p.editFlags?.canCut) },
        { label: '复制', role: 'copy', enabled: Boolean(p.editFlags?.canCopy) },
        { label: '粘贴', role: 'paste', enabled: Boolean(p.editFlags?.canPaste) },
        { type: 'separator' },
        { label: '全选', role: 'selectAll', enabled: Boolean(p.editFlags?.canSelectAll ?? true) },
      ];
      if (SMOKE) {
        smokeState.lastContextMenu = { params: p, template: editTemplate };
        return;
      }
      Menu.buildFromTemplate(editTemplate).popup({ window: mainWindow ?? undefined });
      return;
    }

    const nav = navCapability(contents);
    const template = buildContextMenuTemplate(p, nav);
    if (SMOKE) {
      // 无人值守时弹菜单会把流程卡住：只留档，交给 smoke.mjs 断言模板内容
      smokeState.lastContextMenu = { params: p, template };
      return;
    }
    Menu.buildFromTemplate(
      template.map((item) => toMenuItem(item, contents, p, nav)),
    ).popup({ window: mainWindow ?? undefined });
  });
}

/**
 * 下载：默认落在软件根目录下的 exports 文件夹（可在「设置 → 下载与导出」配置）；
 * 若开启「导出时弹出另存为对话框」，则通过原生另存为对话框让用户自选目录（默认打开该目录）。
 * webview 用的是 persist 分区，事件挂在分区 session 上，两者共用同一处理函数。
 */
function wireDownloads(targetSession, label) {
  if (!targetSession) return;
  targetSession.on('will-download', (_event, item) => {
    if (!item.getSavePath()) {
      const prefs = readExportPrefs();
      const exportDir = ensureExportDir(prefs.export_dir);
      const defaultFile = path.join(exportDir, item.getFilename());
      if (prefs.export_ask_save_path && !SMOKE) {
        item.setSaveDialogOptions({
          title: '另存为',
          defaultPath: defaultFile,
        });
      } else {
        item.setSavePath(defaultFile);
      }
    }
    log(`[${label}] 开始下载`, item.getFilename(), '→', item.getSavePath() || '(另存为对话框)');
    // 下载中心登记：开始/进度（节流）/结束都写后端任务表，失败静默不拦下载
    const refId = `${Date.now()}-${item.getFilename()}`;
    let lastRecordAt = 0;
    const record = (status, message) => {
      try {
        const total = item.getTotalBytes() || 0;
        const received = item.getReceivedBytes() || 0;
        const body = JSON.stringify({
          kind: 'browser', ref_id: refId, title: item.getFilename(), status,
          percent: total > 0 ? Math.round((received / total) * 100) : (status === 'completed' ? 100 : 0),
          current: received, total, message: message || '',
          dest_path: item.getSavePath() || '', file_size: received,
        });
        const req = http.request(`${BACKEND_BASE}/api/v1/downloader/tasks/record`, {
          method: 'POST', timeout: 3000,
          headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) },
        }, (res) => { res.resume(); });
        req.on('error', () => {});
        req.end(body);
      } catch { /* 登记失败不影响下载本身 */ }
    };
    record('downloading', '内置浏览器下载中');
    item.on('updated', (_e, state) => {
      const now = Date.now();
      if (state === 'progressing' && now - lastRecordAt > 2000) {
        lastRecordAt = now;
        record(item.isPaused() ? 'paused' : 'downloading', item.isPaused() ? '已暂停' : '内置浏览器下载中');
      }
    });
    item.once('done', (_e, state) => {
      log(`[${label}] 下载结束`, state, item.getSavePath());
      record(state === 'completed' ? 'completed' : state === 'cancelled' ? 'cancelled' : 'failed',
        state === 'completed' ? '下载完成' : state === 'cancelled' ? '已取消' : '下载失败或中断');
    });
  });
}

/**
 * PDF 取字节协议：页面侧（应用自己的 PDF 查看器）fetch('lizui-pdf://fetch/<encoded>')，
 * 这里转给**同一个分区**的 ses.fetch —— 带 cookie、不吃 CORS。
 * 真浏览器能直接打开任意站点的 PDF，就是因为浏览器自己不受 CORS 约束；壳里补的正是这一段。
 */
function registerPdfProxy(targetSession, label) {
  if (!targetSession) return;
  try {
    targetSession.protocol.handle(PDF_PROXY_SCHEME, async (request) => {
      const target = parsePdfProxyUrl(request.url);
      if (!target) {
        log('[pdf-proxy] 请求地址不合法', request.url);
        return new Response('bad pdf url', { status: 400, headers: buildPdfProxyErrorHeaders() });
      }
      try {
        const upstream = await targetSession.fetch(target, {
          method: 'GET',
          headers: pickPdfProxyRequestHeaders(request.headers),
          bypassCustomProtocolHandlers: true,
        });
        log('[pdf-proxy]', upstream.status, target);
        return new Response(upstream.body, {
          status: upstream.status,
          headers: buildPdfProxyResponseHeaders(upstream.headers),
        });
      } catch (e) {
        log('[pdf-proxy] 取 PDF 失败', target, e?.message ?? String(e));
        return new Response('pdf fetch failed', { status: 502, headers: buildPdfProxyErrorHeaders() });
      }
    });
    log('[pdf-proxy] 已注册', label);
  } catch (e) {
    log('[pdf-proxy] 注册失败', label, e?.message ?? String(e));
  }
}

/**
 * 开发者工具：Electron 默认菜单本来提供 Ctrl+Shift+I / F12 的加速键，菜单一旦移除就没了。
 * 这两条只做「打开/关闭 devtools」，不拦任何编辑类按键，所以对所有 webContents 都挂上。
 */
function wireDevToolsShortcut(contents) {
  contents.on('before-input-event', (event, input) => {
    const key = typeof input.key === 'string' ? input.key : '';
    const isMac = process.platform === 'darwin';
    const primary = isMac ? Boolean(input.meta) : Boolean(input.control);
    const hit =
      (key === 'F12' && !primary) ||
      (key.toLowerCase() === 'i' && primary && Boolean(input.shift)) ||
      (isMac && key.toLowerCase() === 'i' && Boolean(input.meta) && Boolean(input.alt));
    if (!hit || input.type !== 'keyDown') return;
    event.preventDefault();
    if (contents.isDevToolsOpened()) contents.closeDevTools();
    else contents.openDevTools({ mode: 'detach' });
  });
}

/** 导航类快捷键由主进程直接在 guest 上执行（不绕渲染层，少一跳） */
function runNavigationAction(contents, action) {
  const nav = navCapability(contents);
  if (action === 'back') {
    if (nav.canGoBack) nav.goBack();
    return;
  }
  if (action === 'forward') {
    if (nav.canGoForward) nav.goForward();
    return;
  }
  if (action === 'reload-hard') {
    if (typeof contents.reloadIgnoringCache === 'function') contents.reloadIgnoringCache();
    else contents.reload();
    return;
  }
  contents.reload();
}

/**
 * 快捷键接管：**只挂在 webview 的 guest 上**。
 * 应用自己的界面（编辑区 / 设置页 / AI 面板）根本不会进到这个函数，
 * 所以 Ctrl+L、Ctrl+F、Ctrl+W 在应用里的原语义一点没动 —— 这是「不抢应用快捷键」的第一道门。
 * 第二道门是 resolveBrowserShortcut 的 focus 判定（纯函数，单测钉住）。
 */
function wireBrowserShortcuts(contents) {
  if (contents.getType() !== 'webview') return;
  contents.on('before-input-event', (event, input) => {
    const hit = resolveBrowserShortcut(input, { focus: 'webview' });
    if (!hit) return;
    event.preventDefault();
    smokeState.shortcuts.push({ action: hit.action, keys: hit.keys, guestId: contents.id });
    log('[shortcut]', hit.keys, '→', hit.action);
    if (isNavigationAction(hit.action)) {
      runNavigationAction(contents, hit.action);
      return;
    }
    const target = mainWindow && !mainWindow.isDestroyed() ? mainWindow : null;
    if (!target) return;
    // 焦点先还给应用窗口：Ctrl+L 要能真的把光标放进地址栏，Ctrl+F 要能真的弹查找栏
    target.webContents.focus();
    target.webContents.send(BROWSER_SHORTCUT_CHANNEL, {
      action: hit.action,
      keys: hit.keys,
      guestId: contents.id,
    });
  });
}

async function loadWithRetry(win, url, attempts = 120, onFirstFailure = null) {
  for (let i = 1; i <= attempts; i += 1) {
    try {
      await win.loadURL(url);
      log('[T365] stage=dev_url_loaded', url);
      log('已加载', url);
      return true;
    } catch (e) {
      if (i === 1 && typeof onFirstFailure === 'function') {
        try {
          await onFirstFailure(e);
        } catch (restoreError) {
          log('启动页退场回滚失败', restoreError?.message ?? String(restoreError));
        }
      }
      if (i === 1 || i % 10 === 0) {
        log(`等待前端 dev server（${url}）第 ${i} 次：`, e?.message ?? String(e));
      }
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
  }
  log('放弃：前端 dev server 一直没起来', url);
  return false;
}

function createMainWindow() {
  const iconPath = path.join(__dirname, 'assets', 'icon.ico');
  const win = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 640,
    show: false,
    backgroundColor: '#171a21',
    title: app.isPackaged ? '梨白 · 笔最好使' : '梨白 · 笔最好使（开发版）',
    ...(fs.existsSync(iconPath) ? { icon: iconPath } : {}),
    // 一体化无边框顶栏：去掉外层 Windows 原生白条，保留系统原生缩放、阴影与贴边分屏
    titleBarStyle: 'hidden',
    titleBarOverlay: {
      color: '#00000000',
      symbolColor: '#52525b',
      height: 35,
    },
    webPreferences: {
      preload: path.join(__dirname, 'preload.mjs'),
      // ESM preload 要求 sandbox 关闭（Electron 对 .mjs preload 的硬约束）；
      // 页面侧仍然是 contextIsolation + nodeIntegration:false，桥只有 preload 那一个对象。
      sandbox: false,
      contextIsolation: true,
      nodeIntegration: false,
      webviewTag: true,
      spellcheck: false,
      devTools: !app.isPackaged,
    },
  });

  // 正式打包版防护：彻底禁用 DevTools 与常见调试快捷键
  if (app.isPackaged) {
    win.webContents.on('devtools-opened', () => {
      try { win.webContents.closeDevTools(); } catch (e) { log('关闭 DevTools 异常:', e?.message ?? String(e)); }
    });
    win.webContents.on('before-input-event', (event, input) => {
      const key = String(input.key || '').toLowerCase();
      if (key === 'f12' || ((input.control || input.meta) && input.shift && (key === 'i' || key === 'j' || key === 'c'))) {
        event.preventDefault();
      }
    });
  }

  mainWindow = win;
  // applyContentsPolicy 已由 app.on('web-contents-created') 统一挂载，避免主窗口重复注册 context-menu 监听

  win.on('ready-to-show', () => {
    log('[T365] stage=window_first_paint');
    log('窗口 ready-to-show', JSON.stringify(win.getBounds()));
    win.show();
    try { win.focus(); } catch {}
  });
  win.on('show', () => {
    log('[T365] stage=window_shown');
    log('窗口已显示');
  });
  win.on('close', (event) => {
    if (!isQuitting && closeToTrayEnabled && !SMOKE) {
      event.preventDefault();
      win.hide();
      log('主窗口已最小化到系统托盘后台运行');
    }
  });
  win.on('closed', () => {
    log('窗口已关闭');
    mainWindow = null;
  });
  win.webContents.on('did-finish-load', () => {
    log('渲染层加载完成（did-finish-load）');
    if (_pendingUpdateFailureMessage) {
      const msg = _pendingUpdateFailureMessage;
      _pendingUpdateFailureMessage = '';
      setTimeout(() => {
        emitUpdaterStatus({ stage: 'error', persistent: true, message: msg });
      }, 1500);
    }
  });
  win.webContents.on('did-fail-load', (_e, code, desc, url) =>
    log('渲染层加载失败', code, desc, url),
  );
  win.webContents.on('console-message', (event, ...args) => {
    let level = 0;
    let message = '';
    let line = 0;
    let src = '';
    if (event && typeof event === 'object' && 'message' in event) {
      level = event.level ?? 0;
      message = event.message ?? '';
      line = event.lineNumber ?? 0;
      src = event.sourceId ?? '';
    } else {
      [level, message, line, src] = args;
    }
    log('[renderer L' + level + '] ' + message + ' (' + src + ':' + line + ')');
  });
  win.webContents.on('render-process-gone', (_e, details) =>
    log('渲染进程退出', JSON.stringify(details)),
  );

  // webview 的安全校验：把渲染层能碰的 webPreferences 收窄到确定值
  win.webContents.on('will-attach-webview', (event, webPreferences, params) => {
    const decision = sanitizeWebviewPreferences(webPreferences, params);
    if ('preload' in webPreferences) delete webPreferences.preload;
    Object.assign(webPreferences, decision.webPreferences);
    if (!decision.allowed) {
      event.preventDefault();
      log('webview 已拦下', params?.src ?? '', decision.reason);
      return;
    }
    log('webview 已接入', params?.src ?? '', '| partition', decision.webPreferences.partition);
  });

  return win;
}

app.on('web-contents-created', (_event, contents) => {
  // webview 的 guest 也走这里：每个内嵌页面自己的 window.open / 右键一样要按浏览器语义处理
  applyContentsPolicy(contents);
  // 浏览器快捷键同理：只有 webview 的 guest 会被挂上 before-input-event
  wireBrowserShortcuts(contents);
  // 默认菜单移除后，devtools 的加速键要自己补回来（逐 webContents 挂，不抢编辑类按键）
  wireDevToolsShortcut(contents);
});

app.on('certificate-error', (event, _webContents, url, error, _certificate, callback) => {
  // 仅对本机回环与局域网私有地址放行自签证书，公网域名保持严格校验防 MITM
  const isLocalOrLan = /^https?:\/\/(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?(\/|$)/i.test(String(url || ''));
  if (isLocalOrLan) {
    log('内网证书错误（仅告警，放行）', url, error);
    event.preventDefault();
    callback(true);
  } else {
    log('公网证书错误（已拦截）', url, error);
    callback(false);
  }
});

ipcMain.handle('lizui:pick-directory', async (_event, defaultPath) => {
  try {
    const opts = { properties: ['openDirectory', 'createDirectory'] };
    if (typeof defaultPath === 'string' && defaultPath.trim()) {
      opts.defaultPath = defaultPath.trim();
    } else {
      opts.defaultPath = ensureExportDir(readExportPrefs().export_dir);
    }
    const res = await dialog.showOpenDialog(mainWindow || undefined, opts);
    if (res.canceled || !Array.isArray(res.filePaths) || !res.filePaths[0]) {
      return null;
    }
    return res.filePaths[0];
  } catch (e) {
    log('选择目录对话框异常', e?.message ?? String(e));
    return null;
  }
});

ipcMain.handle('lizui:save-text-file', async (_event, payload) => {
  try {
    const filename = path.basename(String(payload?.filename || 'export.md').trim()) || 'export.md';
    const content = typeof payload?.content === 'string' ? payload.content : '';
    const prefs = readExportPrefs();
    const exportDir = ensureExportDir(prefs.export_dir);
    const defaultPath = path.join(exportDir, filename);

    let targetPath = defaultPath;
    if (prefs.export_ask_save_path && !SMOKE) {
      const filters = Array.isArray(payload?.filters) && payload.filters.length > 0
        ? payload.filters
        : [
            { name: 'Markdown 文档', extensions: ['md'] },
            { name: '所有文件', extensions: ['*'] },
          ];
      const res = await dialog.showSaveDialog(mainWindow || undefined, {
        title: '另存为',
        defaultPath,
        filters,
      });
      if (res.canceled || !res.filePath) {
        return { ok: false, canceled: true };
      }
      targetPath = res.filePath;
    }

    fs.mkdirSync(path.dirname(targetPath), { recursive: true });
    fs.writeFileSync(targetPath, content, 'utf8');
    log('导出文本文件成功 →', targetPath);
    return { ok: true, canceled: false, filePath: targetPath };
  } catch (e) {
    log('导出文本文件异常', e?.message ?? String(e));
    return { ok: false, canceled: false, error: e?.message ?? String(e) };
  }
});

ipcMain.handle('lizui:clear-browser-data', async () => {
  try {
    const webviewSession = session.fromPartition(WEBVIEW_PARTITION);
    await webviewSession.clearStorageData();
    await webviewSession.clearCache();
    log('已清除桌面 webview 分区浏览数据:', WEBVIEW_PARTITION);
    return { ok: true };
  } catch (e) {
    log('清除桌面 webview 分区浏览数据失败:', e?.message ?? String(e));
    return { ok: false, error: e?.message ?? String(e) };
  }
});

/* ========== 内置浏览器：系统级加密密码库（safeStorage）与站点登录状态 ========== */
const AUTH_COOKIE_RE = /(sess|token|auth|sid|uid|user|login|passport|jwt|credential|cookie_id|bduss|sessdata|phpsessid|jsessionid|z_c0)/i;

function getVaultFilePath() {
  return path.join(app.getPath('userData'), 'browser-vault.enc.json');
}

function encryptSecret(plain) {
  const text = String(plain ?? '');
  if (!safeStorage.isEncryptionAvailable()) {
    throw new Error('当前系统加密服务不可用，为保护账号安全已拒绝明文保存密码');
  }
  return { enc: 'dpapi', value: safeStorage.encryptString(text).toString('base64') };
}

function decryptSecret(record) {
  if (!record || typeof record.value !== 'string') return '';
  try {
    if (record.enc === 'dpapi' && safeStorage.isEncryptionAvailable()) {
      return safeStorage.decryptString(Buffer.from(record.value, 'base64'));
    }
    return Buffer.from(record.value, 'base64').toString('utf8');
  } catch (e) {
    log('safeStorage 解密失败:', e?.message ?? String(e));
    return '';
  }
}

function readRawVault() {
  try {
    const p = getVaultFilePath();
    if (!fs.existsSync(p)) return [];
    const parsed = JSON.parse(fs.readFileSync(p, 'utf8'));
    return Array.isArray(parsed) ? parsed : [];
  } catch (e) {
    log('读取浏览器密码库失败:', e?.message ?? String(e));
    return [];
  }
}

function writeRawVault(items) {
  const p = getVaultFilePath();
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, JSON.stringify(items, null, 2), 'utf8');
}

function normalizeOrigin(rawUrl) {
  try {
    const u = new URL(String(rawUrl || '').trim());
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
    return u.origin;
  } catch {
    return '';
  }
}

ipcMain.handle('lizui:vault-list', async (_event, filterOrigin) => {
  const targetOrigin = filterOrigin ? normalizeOrigin(filterOrigin) : '';
  const raw = readRawVault();
  const out = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    if (targetOrigin && item.origin !== targetOrigin) continue;
    out.push({
      id: String(item.id || ''),
      origin: String(item.origin || ''),
      siteName: String(item.siteName || ''),
      username: String(item.username || ''),
      password: decryptSecret(item.secret),
      updatedAt: Number(item.updatedAt || 0),
    });
  }
  return out.sort((a, b) => b.updatedAt - a.updatedAt);
});

ipcMain.handle('lizui:vault-save', async (_event, payload) => {
  try {
    const origin = normalizeOrigin(payload?.origin || payload?.url);
    const username = String(payload?.username || '').trim();
    const password = String(payload?.password || '');
    const siteName = String(payload?.siteName || '').trim() || (origin ? new URL(origin).hostname : '');
    if (!origin || !username || !password) {
      return { ok: false, error: '缺少网址、账号或密码' };
    }
    const items = readRawVault();
    const now = Date.now();
    const idx = items.findIndex((x) => x.origin === origin && x.username === username);
    const record = {
      id: idx >= 0 ? items[idx].id : `${now}-${Math.random().toString(36).slice(2, 8)}`,
      origin,
      siteName,
      username,
      secret: encryptSecret(password),
      updatedAt: now,
    };
    if (idx >= 0) items[idx] = record;
    else items.unshift(record);
    writeRawVault(items);
    return { ok: true, id: record.id };
  } catch (e) {
    log('保存浏览器密码失败:', e?.message ?? String(e));
    return { ok: false, error: '保存失败，请稍后重试' };
  }
});

ipcMain.handle('lizui:vault-delete', async (_event, id) => {
  try {
    const targetId = String(id || '').trim();
    const items = readRawVault().filter((x) => x.id !== targetId);
    writeRawVault(items);
    return { ok: true };
  } catch (e) {
    log('删除浏览器密码失败:', e?.message ?? String(e));
    return { ok: false, error: '删除失败' };
  }
});

ipcMain.handle('lizui:browser-login-status', async (_event, currentUrl) => {
  try {
    const webviewSession = session.fromPartition(WEBVIEW_PARTITION);
    const allCookies = await webviewSession.cookies.get({});
    const domainMap = new Map();
    for (const c of allCookies) {
      const dom = String(c.domain || '').replace(/^\./, '').toLowerCase();
      if (!dom) continue;
      const entry = domainMap.get(dom) || { domain: dom, cookieCount: 0, authCookieCount: 0 };
      entry.cookieCount += 1;
      if (AUTH_COOKIE_RE.test(String(c.name || ''))) {
        entry.authCookieCount += 1;
      }
      domainMap.set(dom, entry);
    }

    let current = { domain: '', loggedIn: false, cookieCount: 0, authCookieCount: 0 };
    const origin = normalizeOrigin(currentUrl);
    if (origin) {
      const host = new URL(origin).hostname.toLowerCase();
      const siteCookies = await webviewSession.cookies.get({ url: origin });
      const authCount = siteCookies.filter((c) => AUTH_COOKIE_RE.test(String(c.name || ''))).length;
      current = {
        domain: host,
        loggedIn: authCount > 0 || siteCookies.length >= 3,
        cookieCount: siteCookies.length,
        authCookieCount: authCount,
      };
    }

    const activeSites = Array.from(domainMap.values())
      .filter((d) => d.authCookieCount > 0 || d.cookieCount >= 3)
      .sort((a, b) => b.authCookieCount - a.authCookieCount || b.cookieCount - a.cookieCount)
      .slice(0, 60);

    return { ok: true, current, activeSites };
  } catch (e) {
    log('读取内置浏览器登录状态失败:', e?.message ?? String(e));
    return { ok: false, current: { domain: '', loggedIn: false, cookieCount: 0, authCookieCount: 0 }, activeSites: [] };
  }
});

ipcMain.handle('lizui:browser-clear-site-cookies', async (_event, domainOrUrl) => {
  try {
    const webviewSession = session.fromPartition(WEBVIEW_PARTITION);
    const raw = String(domainOrUrl || '').trim().toLowerCase();
    const targetHost = raw.startsWith('http') ? new URL(raw).hostname.toLowerCase() : raw.replace(/^\./, '');
    if (!targetHost) return { ok: false };
    const cookies = await webviewSession.cookies.get({});
    let removed = 0;
    for (const c of cookies) {
      const dom = String(c.domain || '').replace(/^\./, '').toLowerCase();
      if (dom === targetHost || targetHost.endsWith(`.${dom}`) || dom.endsWith(`.${targetHost}`)) {
        const scheme = c.secure ? 'https' : 'http';
        const url = `${scheme}://${dom}${c.path || '/'}`;
        try {
          await webviewSession.cookies.remove(url, c.name);
          removed += 1;
        } catch (err) {
          log('移除单条 Cookie 失败:', dom, c.name, err?.message ?? String(err));
        }
      }
    }
    return { ok: true, removed };
  } catch (e) {
    log('清除站点登录态失败:', e?.message ?? String(e));
    return { ok: false };
  }
});

/**
 * 站点登录态导出（扫码登录用）。
 *
 * 内置浏览器里用户扫码登录后，页面需要把该站点的 Cookie 交给后端校验并保存 ——
 * 原来靠用户 F12 复制粘贴，这里改为壳直接读分区里的登录态。
 * 安全边界：**只允许白名单站点**，绝不把任意网站（网银/邮箱）的 Cookie 值交给页面。
 */
const SITE_COOKIE_ALLOWLIST = [
  'shortdramas.com',
  // 需要登录/会员才能读正文的平台：只允许读取这些站点自己的登录态，
  // 用于本机身份检测与已购内容读取；不做跨站导出。
  'fanqienovel.com',
  'zhihu.com',
  'jjwxc.net',
  'jjwxc.com',
  'qidian.com',
  'qimao.com',
  'faloo.com',
];

ipcMain.handle('lizui:browser-site-cookie', async (_event, targetUrl) => {
  try {
    const origin = normalizeOrigin(targetUrl);
    if (!origin) return { ok: false, cookie: '', count: 0, error: '网址无效' };
    const host = new URL(origin).hostname.toLowerCase();
    const allowed = SITE_COOKIE_ALLOWLIST.some((d) => host === d || host.endsWith(`.${d}`));
    if (!allowed) {
      return { ok: false, cookie: '', count: 0, error: '该站点不在允许读取登录态的名单内' };
    }
    const webviewSession = session.fromPartition(WEBVIEW_PARTITION);
    const cookies = await webviewSession.cookies.get({ url: origin });
    const cookie = cookies
      .filter((c) => c && c.name)
      .map((c) => `${c.name}=${c.value ?? ''}`)
      .join('; ');
    return { ok: true, cookie, count: cookies.length };
  } catch (e) {
    log('读取站点登录态失败:', e?.message ?? String(e));
    return { ok: false, cookie: '', count: 0, error: '读取登录态失败' };
  }
});

ipcMain.handle('lizui:open-external', async (_event, rawUrl) => {
  try {
    const url = String(rawUrl || '').trim();
    // http 网页也要能去系统浏览器打开（老站/内网页），只放行 http/https/mailto
    if (!url || (!url.startsWith('https://') && !url.startsWith('http://') && !url.startsWith('mailto:'))) {
      return false;
    }
    await shell.openExternal(url);
    return true;
  } catch (e) {
    log('打开外部链接失败:', e?.message ?? String(e));
    return false;
  }
});

ipcMain.handle('lizui:set-titlebar-theme', async (_event, isDark) => {
  try {
    if (mainWindow && !mainWindow.isDestroyed() && typeof mainWindow.setTitleBarOverlay === 'function') {
      mainWindow.setTitleBarOverlay({
        color: '#00000000',
        symbolColor: isDark ? '#e4e4e7' : '#3f3f46',
        height: 35,
      });
    }
    return true;
  } catch (e) {
    log('更新标题栏按钮配色失败:', e?.message ?? String(e));
    return false;
  }
});

ipcMain.handle('lizui:get-app-info', async () => ({
  name: '梨白 · 笔最好使',
  version: app.getVersion(),
  isPackaged: app.isPackaged,
  platform: process.platform,
}));

let _updaterInstance = null;
const GITHUB_LATEST_BASE = 'https://github.com/PEA173/libai/releases/latest/download';
const UPDATE_FEED_CANDIDATES = [
  `https://hk.gh-proxy.com/${GITHUB_LATEST_BASE}`,
  `https://gh-proxy.com/${GITHUB_LATEST_BASE}`,
  `https://ghfile.geekertao.top/${GITHUB_LATEST_BASE}`,
  GITHUB_LATEST_BASE,
  'https://libai-feedback.915376513.workers.dev/updates',
];
let _activeFeedUrl = '';
let _feedResolvedAt = 0;
let _updaterCheckInFlight = null;
const _failedFeedUrls = new Set();

function compareSemver(a, b) {
  const pa = String(a || '').replace(/^v/i, '').split('.').map((n) => parseInt(n, 10) || 0);
  const pb = String(b || '').replace(/^v/i, '').split('.').map((n) => parseInt(n, 10) || 0);
  const len = Math.max(pa.length, pb.length, 3);
  for (let i = 0; i < len; i += 1) {
    const diff = (pa[i] || 0) - (pb[i] || 0);
    if (diff !== 0) return diff;
  }
  return 0;
}

async function probeUpdateFeed(baseUrl, timeoutMs = 7000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const t0 = Date.now();
  try {
    // 附带时间戳参数 + no-cache，规避镜像站/CDN 返回旧版缓存 latest.yml；
    // 优先用 Electron net.fetch（走 Chromium 网络栈，认 Windows 系统代理/PAC），未就绪时回退 Node fetch
    const sep = baseUrl.includes('?') ? '&' : '?';
    const fetchImpl = (app.isReady() && typeof electronNet?.fetch === 'function')
      ? electronNet.fetch.bind(electronNet)
      : fetch;
    const resp = await fetchImpl(`${baseUrl}/latest.yml${sep}_t=${t0}`, {
      method: 'GET',
      signal: controller.signal,
      headers: {
        'User-Agent': 'libai-desktop-updater',
        'Cache-Control': 'no-cache, no-store',
        Pragma: 'no-cache',
      },
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const text = await resp.text();
    const verMatch = text.match(/^version:\s*(\S+)/m);
    if (!verMatch || !text.includes('sha512:')) {
      throw new Error('invalid latest.yml payload');
    }
    return {
      url: baseUrl,
      version: verMatch[1].trim(),
      elapsedMs: Date.now() - t0,
    };
  } finally {
    clearTimeout(timer);
  }
}

async function resolveFastestUpdateFeed() {
  // 10 分钟内复用已选节点：此前每次检查都并发探 5 节点（最慢等 7 秒），慢且重复请求
  if (_activeFeedUrl && !_failedFeedUrls.has(_activeFeedUrl) && Date.now() - _feedResolvedAt < 10 * 60 * 1000) {
    return _activeFeedUrl;
  }
  let pool = UPDATE_FEED_CANDIDATES.filter((u) => !_failedFeedUrls.has(u));
  if (pool.length === 0) {
    _failedFeedUrls.clear();
    pool = [...UPDATE_FEED_CANDIDATES];
  }
  // 并发探测全部候选节点：优先选版本号最高者，同版本号再选延迟最低者，杜绝旧缓存节点胜出
  const settled = await Promise.allSettled(pool.map((u) => probeUpdateFeed(u, 4000)));
  const healthy = settled
    .filter((r) => r.status === 'fulfilled' && r.value)
    .map((r) => r.value);

  if (healthy.length > 0) {
    healthy.sort((a, b) => {
      const vDiff = compareSemver(b.version, a.version);
      if (vDiff !== 0) return vDiff;
      return a.elapsedMs - b.elapsedMs;
    });
    const winner = healthy[0];
    _activeFeedUrl = winner.url;
    _feedResolvedAt = Date.now();
    log(`自动更新通道已选定最高版本最快节点: v${winner.version} (${winner.elapsedMs}ms) -> ${winner.url}`);
    return winner.url;
  }

  const fallback = pool[0] || UPDATE_FEED_CANDIDATES[0];
  _activeFeedUrl = fallback;
  log('更新通道探测全部超时，回退默认节点:', fallback);
  return fallback;
}

function emitUpdaterStatus(payload) {
  try {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('lizui:updater-status', payload);
    }
  } catch (e) {
    log('推送更新状态失败:', e?.message ?? String(e));
  }
}

async function getAutoUpdater() {
  if (_updaterInstance) return _updaterInstance;
  const mod = await import('electron-updater');
  const updater = mod.autoUpdater || mod.default?.autoUpdater;
  if (!updater) throw new Error('autoUpdater unavailable');
  // 界面有「立即下载」按钮：关掉自动下载，否则检查完就自顾自下载、按钮成了摆设
  updater.autoDownload = false;
  // 退出时静默安装只装不重开（无 --force-run），且关窗口进托盘不算退出、不会触发；
  // 这条口径前端「稍后」文案必须明示，想装完自动重开走「立即重启更新」quitAndInstall。
  updater.autoInstallOnAppQuit = true;
  updater.requestHeaders = {
    'Cache-Control': 'no-cache, no-store',
    Pragma: 'no-cache',
  };
  updater.on('checking-for-update', () => emitUpdaterStatus({ stage: 'checking' }));
  updater.on('update-available', (info) =>
    emitUpdaterStatus({
      stage: 'available',
      version: info?.version || '',
      releaseNotes: typeof info?.releaseNotes === 'string' ? info.releaseNotes : '',
    }),
  );
  updater.on('update-not-available', (info) =>
    emitUpdaterStatus({ stage: 'up-to-date', version: info?.version || app.getVersion() }),
  );
  updater.on('download-progress', (prog) =>
    emitUpdaterStatus({
      stage: 'downloading',
      percent: Math.round(Number(prog?.percent || 0)),
      transferred: Number(prog?.transferred || 0),
      total: Number(prog?.total || 0),
    }),
  );
  updater.on('update-downloaded', (info) => {
    _downloadedUpdateVersion = info?.version || '';
    emitUpdaterStatus({
      stage: 'downloaded',
      version: _downloadedUpdateVersion,
      releaseDate: info?.releaseDate || '',
      releaseNotes: typeof info?.releaseNotes === 'string' ? info.releaseNotes : '',
    });
  });
  const humanizeUpdaterError = (err) => {
    const raw = String(err?.message || err || '').trim();
    const lower = raw.toLowerCase();
    if (!raw) return '更新下载失败，请稍后点击重试';
    if (lower.includes('err_connection_closed') || lower.includes('err_connection_reset') || lower.includes('econnreset') || lower.includes('socket hang up') || lower.includes('aborted')) {
      return '更新下载中途网络断开，请检查网络或代理后点击重试';
    }
    if (lower.includes('timed_out') || lower.includes('etimedout') || lower.includes('timeout')) {
      return '连接更新服务器超时，请稍后点击重试';
    }
    if (lower.includes('err_internet_disconnected') || lower.includes('err_name_not_resolved') || lower.includes('enotfound') || lower.includes('err_network_changed')) {
      return '当前网络不可用，请检查网络连接后点击重试';
    }
    if (lower.includes('err_proxy_') || lower.includes('err_tunnel_')) {
      return '网络代理连接失败，请检查代理设置后点击重试';
    }
    if (lower.includes('err_cert_') || lower.includes('cert_') || lower.includes('ssl')) {
      return '安全连接校验失败，请检查系统时间或网络代理后重试';
    }
    if (lower.includes('enospc') || lower.includes('no space')) {
      return '磁盘空间不足，请清理空间后点击重试';
    }
    if (lower.includes('eacces') || lower.includes('eperm') || lower.includes('ebusy')) {
      return '更新文件写入受限，请关闭杀毒拦截或稍后重试';
    }
    if (/\b(404|500|502|503|504)\b/.test(lower) || lower.includes('http error')) {
      return '更新服务器暂时不可用，请稍后点击重试';
    }
    if (/[\u4e00-\u9fff]/.test(raw) && !/net::err_/i.test(raw)) {
      return raw;
    }
    return '更新下载失败，请检查网络后点击重试';
  };
  updater.on('error', (err) => {
    log('自动更新异常:', err?.message ?? String(err));
    if (_activeFeedUrl) {
      _failedFeedUrls.add(_activeFeedUrl);
    }
    emitUpdaterStatus({ stage: 'error', message: humanizeUpdaterError(err) });
  });
  _updaterInstance = updater;
  return updater;
}

ipcMain.handle('lizui:updater-check', async () => {
  if (!app.isPackaged) {
    return { ok: false, reason: 'dev', version: app.getVersion() };
  }
  if (_updaterCheckInFlight) return _updaterCheckInFlight;
  _updaterCheckInFlight = (async () => {
  try {
    const updater = await getAutoUpdater();
    const feedUrl = await resolveFastestUpdateFeed();
    updater.setFeedURL({ provider: 'generic', url: feedUrl });
    const res = await updater.checkForUpdates();
    return { ok: true, version: res?.updateInfo?.version || app.getVersion() };
  } catch (e) {
    log('检查更新失败:', e?.message ?? String(e));
    if (_activeFeedUrl) _failedFeedUrls.add(_activeFeedUrl);
    return { ok: false, error: '检查更新失败，请稍后重试' };
  } finally {
    _updaterCheckInFlight = null;
  }
  })();
  return _updaterCheckInFlight;
});

ipcMain.handle('lizui:updater-download', async () => {
  if (!app.isPackaged) return { ok: false, reason: 'dev' };
  try {
    const updater = await getAutoUpdater();
    if (!_activeFeedUrl || _failedFeedUrls.has(_activeFeedUrl)) {
      const feedUrl = await resolveFastestUpdateFeed();
      updater.setFeedURL({ provider: 'generic', url: feedUrl });
    }
    await updater.downloadUpdate();
    return { ok: true };
  } catch (e) {
    log('下载更新失败:', e?.message ?? String(e));
    if (_activeFeedUrl) _failedFeedUrls.add(_activeFeedUrl);
    return { ok: false, error: '下载更新失败，请稍后重试' };
  }
});

async function flushWebviewPersistence() {
  try {
    const webviewSession = session.fromPartition(WEBVIEW_PARTITION);
    await Promise.race([
      Promise.allSettled([
        webviewSession.cookies.flushStore(),
        Promise.resolve(webviewSession.flushStorageData()),
      ]),
      new Promise((resolve) => setTimeout(resolve, 1200)),
    ]);
  } catch (e) {
    log('刷新内置浏览器 Cookie/存储落盘失败:', e?.message ?? String(e));
  }
}

let _downloadedUpdateVersion = '';
let _pendingUpdateFailureMessage = '';
let _updateInstallRequested = false;

function getPendingUpdateMarkerPath() {
  return path.join(app.getPath('userData'), 'pending-update.json');
}

function writePendingUpdateMarker(targetVersion) {
  if (!targetVersion) return;
  try {
    fs.writeFileSync(
      getPendingUpdateMarkerPath(),
      JSON.stringify({
        targetVersion,
        fromVersion: app.getVersion(),
        requestedAt: Date.now(),
      }),
      'utf8',
    );
  } catch (e) {
    log('写入待验证更新标记失败:', e?.message ?? String(e));
  }
}

function verifyPendingUpdateOnLaunch() {
  if (!app.isPackaged) return;
  const markerPath = getPendingUpdateMarkerPath();
  if (!fs.existsSync(markerPath)) return;
  try {
    const raw = fs.readFileSync(markerPath, 'utf8');
    fs.unlinkSync(markerPath);
    const data = JSON.parse(raw);
    const target = String(data?.targetVersion || '').trim();
    const current = app.getVersion();
    const ageMs = Date.now() - Number(data?.requestedAt || 0);
    if (!target || ageMs > 24 * 60 * 60 * 1000) return;
    if (current === target) {
      log(`静默更新验证通过: v${data?.fromVersion || '?'} -> v${current}`);
    } else {
      log(`静默更新未生效（期望 v${target}，当前 v${current}），将在窗口就绪后通知前端重试`);
      _pendingUpdateFailureMessage = `上次自动更新到 v${target} 未能完成，请点击重试重新安装`;
    }
  } catch (e) {
    log('校验更新标记失败:', e?.message ?? String(e));
    try { fs.unlinkSync(markerPath); } catch {}
  }
}

/**
 * 真重启整个软件（桌面壳 + 内置后端），供热补丁「立即重启」与托盘「重启梨白」共用。
 * 不是只刷新页面：后端进程树先停干净释放端口/文件锁，新实例走正常启动拉起新后端，
 * 热补丁 overlay 与新前端 dist 在新进程里才生效。
 * 先 releaseSingleInstanceLock 再 relaunch，避免新实例抢锁失败自己退出、
 * 旧实例又 exit(0)，两边一起没了（用户看到的「重启后软件不见了」）。
 */
async function restartApp(reason) {
  log(`立即重启软件 (${reason})`);
  await flushWebviewPersistence();
  isQuitting = true;
  if (appTray && !appTray.isDestroyed()) {
    try { appTray.destroy(); } catch {}
    appTray = null;
  }
  stopPackagedBackend();
  try { app.releaseSingleInstanceLock(); } catch {}
  app.relaunch();
  app.exit(0);
}

ipcMain.handle('lizui:app-restart', async () => {
  await restartApp('hot-patch');
  return { ok: true };
});

ipcMain.handle('lizui:updater-install', async () => {
  if (!app.isPackaged) return { ok: false, reason: 'dev' };
  if (!_downloadedUpdateVersion) {
    // 没下载完就调 quitAndInstall 只会静默无事发生，前端还卡在「正在重启」
    return { ok: false, error: '更新尚未下载完成，请等下载完成后再点立即重启更新' };
  }
  try {
    const updater = await getAutoUpdater();
    // 2026-12-09：装之前复核「待装包是不是最新」。
    // 待装包可能是较早下载的，期间又发了新版本；直接装旧包会让用户感觉
    // 「不会一次更到最新，而是一个版本一个版本往前挪」。
    if (_downloadedUpdateVersion) {
      try {
        const feedUrl = await resolveFastestUpdateFeed();
        const probe = await probeUpdateFeed(feedUrl);
        if (probe && compareSemver(probe.version, _downloadedUpdateVersion) > 0) {
          log(
            `安装前发现更新的版本 v${probe.version}（待装包 v${_downloadedUpdateVersion}），先重新下载`,
          );
          emitUpdaterStatus({ stage: 'available', version: probe.version });
          updater.setFeedURL({ provider: 'generic', url: feedUrl });
          void updater.checkForUpdates().catch((err) => {
            log('复核后触发下载失败:', err?.message ?? String(err));
          });
          return {
            ok: false,
            error: `发现更新的版本 v${probe.version}，正在后台下载，请稍候再点更新`,
          };
        }
      } catch (probeErr) {
        // 复核失败不阻断安装：装待装包仍比不更新好
        log('安装前复核最新版本失败（继续安装待装包）:', probeErr?.message ?? String(probeErr));
      }
    }
    // 方案 A 极速静默更新：先终止内置后端释放文件锁，写入下次启动校验标记，
    // 再以完全静默模式（isSilent=true, isForceRunAfter=true）触发 NSIS，
    // 消除第二个安装进度窗；配合 installer.nsh 同盘原子切换 resources 极速重启新版。
    await flushWebviewPersistence();
    stopPackagedBackend();
    _updateInstallRequested = true;
    writePendingUpdateMarker(_downloadedUpdateVersion);
    try {
      // 同步调用：成功则安装器已拉起、app 随即退出（--force-run 装完自动重开新版）；
      // 失败必须当场知道并恢复，不能只记日志让前端卡在「正在重启」、后端还已被预停。
      updater.quitAndInstall(true, true);
    } catch (err) {
      log('quitAndInstall 执行失败:', err?.message ?? String(err));
      _updateInstallRequested = false;
      packagedBackendStopping = false;
      startPackagedBackendWatchdog();
      scheduleSilentBackendRestart('updater_install_failed');
      emitUpdaterStatus({ stage: 'downloaded', version: _downloadedUpdateVersion });
      return { ok: false, error: '启动安装失败，软件未重启，请稍后重试' };
    }
    return { ok: true };
  } catch (e) {
    log('安装更新失败:', e?.message ?? String(e));
    return { ok: false, error: '安装更新失败，请稍后重试' };
  }
});

app.on('before-quit', () => {
  isQuitting = true;
  if (_downloadedUpdateVersion && !_updateInstallRequested) {
    writePendingUpdateMarker(_downloadedUpdateVersion);
  }
  if (appTray && !appTray.isDestroyed()) {
    try { appTray.destroy(); } catch {}
    appTray = null;
  }
  try {
    const webviewSession = session.fromPartition(WEBVIEW_PARTITION);
    void webviewSession.cookies.flushStore().catch(() => {});
    webviewSession.flushStorageData();
  } catch (e) {
    log('退出前刷盘内置浏览器存储失败:', e?.message ?? String(e));
  }
  try { extensionManager?.shutdown(); } catch { /* 清预览临时区失败不挡退出 */ }
  stopPackagedBackend();
});

app.on('window-all-closed', () => {
  if (!isQuitting && closeToTrayEnabled && appTray) return;
  stopPackagedBackend();
  if (process.platform !== 'darwin') app.quit();
});

app.whenReady().then(async () => {
  loadCloseToTrayPref();
  // 扩展按清单加载进内置浏览器分区：不 await，不挡窗口秒开；
  // 前端真正打开网页在启动页之后，扩展这时已加载完。IPC 侧也会等这份初始化。
  void ensureExtensionManager();
  createSystemTray();
  verifyPendingUpdateOnLaunch();
  await startPackagedBackendIfNeeded();
  log('electron', process.versions.electron, '| chrome', process.versions.chrome);
  /**
   * 彻底移除应用菜单（用户要求：「彻底去掉菜单」）。
   *
   * 为什么必须在 ready 之后：ready 之前 setApplicationMenu 会被 Electron 的默认菜单
   * 覆盖回去；这条顺序是「菜单真的没了」的前提，冒烟里有 Menu.getApplicationMenu() === null 断言。
   *
   * 连带影响（都在报告里单列）：
   *   - 默认菜单提供的加速键（Ctrl+R 刷新 / Ctrl+Shift+I 或 F12 开发者工具 / F11 全屏 /
   *     Ctrl+W 关窗 / 编辑类 Ctrl+C·V·X·A·Z）不再由菜单提供；
   *   - 刷新与页内快捷键改由 before-input-event 接管（desktop/shortcutPolicy.mjs）；
   *   - 开发者工具由 wireDevToolsShortcut 补回（F12 / Ctrl+Shift+I）；
   *   - 复制粘贴等编辑命令本来就由 Chromium 渲染进程自己处理，不依赖菜单 ——
   *     冒烟里用 data: 页 + webview 输入框实测 Ctrl+C/Ctrl+V。
   * 右键菜单不受影响：它是 context-menu 事件的 buildContextMenuTemplate，与应用菜单无关。
   */
  Menu.setApplicationMenu(null);
  log('应用菜单已移除（Menu.getApplicationMenu() === null）');
  wireDownloads(session.defaultSession, 'default');
  registerPdfProxy(session.defaultSession, 'default');

  /**
   * 语音输入的麦克风授权。
   *
   * 为什么必须显式放行：Electron 默认拒绝 permission request，`getUserMedia` 会直接抛
   * NotAllowedError —— 前端只能看到「没有麦克风权限」。这里只放行**本机前端页面**的
   * 音频采集，其余权限（摄像头录像、通知、地理位置…）维持默认拒绝，不给任意页面开口子。
   */
  try {
    const isLocalPage = (webContents, details) => {
      try {
        const raw = details?.requestingUrl || webContents?.getURL?.() || '';
        const parsed = new URL(raw);
        return parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost';
      } catch {
        return false;
      }
    };
    session.defaultSession.setPermissionRequestHandler((webContents, permission, callback, details) => {
      if (permission === 'media' && isLocalPage(webContents, details)) {
        const types = Array.isArray(details?.mediaTypes) ? details.mediaTypes : [];
        // 只放音频（语音输入）；请求里带 video 的一律拒绝
        callback(types.length === 0 || types.includes('audio'));
        return;
      }
      callback(false);
    });
    session.defaultSession.setPermissionCheckHandler((webContents, permission, requestingOrigin, details) => {
      if (permission !== 'media') return false;
      try {
        const host = new URL(requestingOrigin || details?.securityOrigin || '').hostname;
        return host === '127.0.0.1' || host === 'localhost';
      } catch {
        return false;
      }
    });
  } catch (e) {
    log('[权限] 麦克风授权注册失败（语音输入将不可用）:', e?.message ?? String(e));
  }

  /**
   * 远程同屏的屏幕捕获。Electron 没有默认选源器：不注册 handler 时
   * getDisplayMedia 直接失败或拿到空白源，前端采帧就是纯色空白页。
   * 只放行本机页面，优先选梨白自己的窗口，其次整屏。
   */
  try {
    session.defaultSession.setDisplayMediaRequestHandler(async (request, callback) => {
      try {
        const host = new URL(request?.frame?.url || '').hostname;
        if (host !== '127.0.0.1' && host !== 'localhost') return callback({});
        const sources = await desktopCapturer.getSources({ types: ['window', 'screen'] });
        const own = sources.find((s) => /梨白|libai/i.test(s.name || ''));
        const screen = sources.find((s) => String(s.id).startsWith('screen:'));
        const picked = own || screen || sources[0];
        callback(picked ? { video: picked } : {});
      } catch (e) {
        log('[同屏] 屏幕捕获选源失败:', e?.message ?? String(e));
        callback({});
      }
    });
  } catch (e) {
    log('[同屏] 屏幕捕获 handler 注册失败:', e?.message ?? String(e));
  }

function configureWebviewChromeIdentity(webviewSession) {
  const chromeVer = process.versions.chrome || '136.0.0.0';
  const chromeMajor = String(chromeVer).split('.')[0] || '136';
  const cleanUa = `Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${chromeVer} Safari/537.36`;
  try {
    webviewSession.setUserAgent(cleanUa);
    webviewSession.webRequest.onBeforeSendHeaders((details, callback) => {
      const headers = { ...(details.requestHeaders || {}) };
      headers['User-Agent'] = cleanUa;
      headers['Sec-CH-UA'] = `"Google Chrome";v="${chromeMajor}", "Chromium";v="${chromeMajor}", "Not_A Brand";v="24"`;
      headers['Sec-CH-UA-Mobile'] = '?0';
      headers['Sec-CH-UA-Platform'] = '"Windows"';
      headers['Sec-CH-UA-Bitness'] = '"64"';
      callback({ requestHeaders: headers });
    });
    log('[webview] 已伪装为标准 64 位 Chrome UA:', chromeVer);
  } catch (e) {
    log('[webview] 配置 Chrome UA 异常:', e?.message ?? String(e));
  }
}

  if (SMOKE) {
    const smokeWebviewSession = session.fromPartition(WEBVIEW_PARTITION);
    configureWebviewChromeIdentity(smokeWebviewSession);
    wireDownloads(smokeWebviewSession, 'webview');
    registerPdfProxy(smokeWebviewSession, 'webview');
  }

  log('[T365] stage=app_ready');
  await clearHttpCacheOnVersionChange();
  const win = createMainWindow();

  if (!SMOKE) {
    // webview 分区及其下载/PDF代理在窗口创建后异步初始化，不阻塞主窗口秒开
    setTimeout(() => {
      try {
        const webviewSession = session.fromPartition(WEBVIEW_PARTITION);
        configureWebviewChromeIdentity(webviewSession);
        wireDownloads(webviewSession, 'webview');
        registerPdfProxy(webviewSession, 'webview');
        log('[T365] stage=webview_partition_ready');
      } catch (e) {
        log('webview 分区初始化异常', e?.message ?? String(e));
      }
    }, 50);
  }

  if (SMOKE) {
    const ok = await loadWithRetry(win, SMOKE_URL, 3);
    if (!ok) {
      app.exit(2);
      return;
    }
    const { runSmoke } = await import('./smoke.mjs');
    try {
      const summary = await runSmoke(win, smokeState);
      log(summary.failed === 0 ? 'smoke: 全部通过' : `smoke: ${summary.failed} 项失败`);
      app.exit(summary.failed === 0 ? 0 : 1);
    } catch (e) {
      log('smoke 抛错', e?.stack ?? String(e));
      app.exit(2);
    }
    return;
  }

  /**
   * T-365：正常启动先上启动页（静态本地文件，零网络依赖），再等一对就绪信号。
   *
   * 以前的做法是直接 loadURL(5200) —— 前端还在冷编译时这一跳会失败、重试 500ms 一轮，
   * 窗口里就是一片纯白（用户截图反馈）。现在窗口第一次出现的内容一定是启动页，
   * 页面自己会显示阶段文案与「重试」，不会白屏也不会弹系统对话框。
   */
  const evidence = EVIDENCE ? { startedAt: Date.now(), target: DEV_URL, backend: BACKEND_BASE, events: [], stages: [] } : null;
  const record = (kind, detail) => {
    if (!evidence) return;
    evidence.events.push({ t: Date.now() - evidence.startedAt, kind, detail: detail ?? null });
  };
  const writeEvidence = () => {
    if (!evidence || !EVIDENCE) return;
    try {
      fs.writeFileSync(EVIDENCE, JSON.stringify(evidence, null, 2), 'utf8');
      log('启动证据已写入', EVIDENCE);
    } catch (e) {
      log('启动证据写入失败', e?.message ?? String(e));
    }
  };

  const applyStage = (stage) => {
    if (!app.isPackaged) {
      const script = `window.lizuiSplash && window.lizuiSplash.setStage(${JSON.stringify(stage)}, ${JSON.stringify(SPLASH_TEXT[stage] || '')})`;
      win.webContents.executeJavaScript(script).catch((e) => log('启动页阶段更新失败', stage, e?.message ?? String(e)));
    }
    record('stage', stage);
    evidence?.stages.push({ t: Date.now() - evidence.startedAt, stage });
    log('[T365] stage=splash_' + stage);
  };

  log('[T365] stage=dev_load_begin');
  // 正式版不显示启动页（splash.html）：后台静默等待内置后端就绪后直接呈现主应用窗口
  if (!app.isPackaged) {
    if (!win.isVisible()) {
      win.show();
      try { win.focus(); } catch {}
    }
    win.loadFile(path.join(__dirname, SPLASH_FILE))
      .then(() => {
        record('loadFile', SPLASH_FILE);
        log('[T365] stage=splash_shown');
      })
      .catch((splashErr) => {
        log('加载启动页异常，直接切入应用探测', splashErr?.message ?? String(splashErr));
      });
  }
  if (SPLASH_SHOTS) {
    // 证据模式：把三阶段与超时态各截一张图，跑完直接退出（不影响正常启动路径）
    for (const stage of [SPLASH_STAGE.SERVICES, SPLASH_STAGE.UI, SPLASH_STAGE.READY, SPLASH_STAGE.TIMEOUT]) {
      applyStage(stage);
      await new Promise((r) => setTimeout(r, 450));
      const shot = await win.capturePage();
      const file = path.join(__dirname, `_t365-splash-${stage}.png`);
      fs.writeFileSync(file, shot.toPNG());
      log('启动页截图', stage, shot.getSize());
    }
    app.exit(0);
    return;
  }

  const probe = async (url, timeoutMs = 1200) => {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(timeoutMs), cache: 'no-store' });
      return res.status < 500;
    } catch {
      return false;
    }
  };

  /** 探测前端 HTML 页面（必须返回 2xx/3xx 且 Content-Type 为 text/html，严防把后端 :8000/ 的 JSON 根路由误判为前端页面） */
  const probeHtml = async (url, timeoutMs = 1200) => {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(timeoutMs), cache: 'no-store' });
      if (res.status >= 400) return false;
      const ct = (res.headers.get('content-type') || '').toLowerCase();
      return ct.includes('text/html');
    } catch {
      return false;
    }
  };

  let activeAppUrl = DEV_URL;
  let gate = null;
  const navigateToApp = async () => {
    try {
      await Promise.race([
        win.webContents.executeJavaScript('window.lizuiSplash?.beginExit?.() === true'),
        new Promise((resolve) => setTimeout(resolve, 50)),
      ]);
    } catch {}
    log('[T365] stage=app_navigating', activeAppUrl);
    record('loadURL', activeAppUrl);
    const ok = await loadWithRetry(win, activeAppUrl, 120, async () => {
      await win.webContents.executeJavaScript('window.lizuiSplash?.cancelExit?.()').catch(() => {});
    });
    if (!ok) {
      await win.webContents.executeJavaScript('window.lizuiSplash?.cancelExit?.()').catch(() => {});
      log('[T365] stage=app_load_failed', activeAppUrl);
    } else if (win && !win.isDestroyed()) {
      packagedAppReady = true;
      startPackagedBackendWatchdog();
      if (!win.isVisible()) win.show();
      try {
        win.setAlwaysOnTop(true);
        win.focus();
        win.setAlwaysOnTop(false);
      } catch {}
    }
    log(ok ? '[T365] stage=app_loaded' : '放弃：前端服务一直未就绪', activeAppUrl);
    record('loadURL_done', ok);
    writeEvidence();
    if (evidence && EVIDENCE && process.argv.includes('--splash-exit')) app.exit(ok ? 0 : 2);
  };

  gate = createStartupGate({
    timeoutMs: STARTUP_TIMEOUT,
    intervalMs: 200,
    probe: async () => {
      const [backendUp, feBase] = await Promise.all([
        probe(`${BACKEND_BASE}/api/health`, 1200),
        probeHtml(DEV_URL, 1200),
      ]);
      let feAvailable = feBase;
      if (feBase) {
        activeAppUrl = DEV_URL;
      } else if (backendUp && process.env.LIZUI_ALLOW_BACKEND_STATIC === '1') {
        // 仅在显式开启生产静态托管且 8000 根路径确实返回 text/html 时才回退到 BACKEND_BASE
        const prodFe = await probeHtml(BACKEND_BASE, 1200);
        if (prodFe) {
          feAvailable = true;
          activeAppUrl = BACKEND_BASE;
        }
      }
      return { frontendUp: feAvailable, backendUp };
    },
    navigate: navigateToApp,
    onStage: (stage) => applyStage(stage),
    onTimeout: async (elapsed) => {
      log('[T365] stage=splash_timeout', elapsed);
      if (evidence) {
        writeEvidence();
        if (process.argv.includes('--splash-exit')) app.exit(3);
      }
      if (app.isPackaged && !packagedAppReady) {
        reportPackagedStartupFailure('软件核心服务启动超时，暂时无法打开主界面。');
      }
    },
  });

  win.webContents.on('did-navigate-in-page', (_e, url) => {
    if (!isRetrySignal(url)) return;
    log('启动页请求重试');
    record('retry', url);
    gate.retry();
  });

  gate.start();
});

// 复用 DSH 自带的 Windows ACL sandbox 作为真实受限进程世界。
// 输入：JSON payload（command/args/cwd/mode/env）
// 输出：JSON {stdout, stderr, returncode}
// 参数/模式错误也以 JSON 返回（returncode=126），由 Python 侧统一映射，
// 不把失败伪装成成功，也不在失败时静默起一个不受限的进程。
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

// runner 加载 ACL 模块的固定相对路径（与 capability_seams.py 的 ACL_MODULE_TAIL 一致）。
const ACL_MODULE_TAIL = [
  'node_modules',
  '@deepseek-ai',
  'dsh-sandbox-windows-acl',
  'lib',
  'index.js',
];
const ACL_UNAVAILABLE_TEXT = 'ACL sandbox 模块未安装/未解包，受限执行世界不可用';

function resolveDshRoot(payload) {
  const fromPayload = typeof payload.dsh_root === 'string' ? payload.dsh_root.trim() : '';
  if (fromPayload) return { root: fromPayload, source: 'payload.dsh_root' };
  const fromEnv = (process.env.DSH_ROOT || '').trim();
  if (fromEnv) return { root: fromEnv, source: 'env.DSH_ROOT' };
  return { root: '', source: '' };
}

function emitError(message) {
  process.stdout.write(JSON.stringify({ stdout: '', stderr: message, returncode: 126 }));
}

async function main() {
  const raw = process.argv[2] || fs.readFileSync(0, 'utf8');
  const payload = JSON.parse(raw || '{}');

  const mode = payload.mode === undefined ? 'read-only' : payload.mode;
  if (mode !== 'read-only' && mode !== 'workspace-write') {
    emitError(`unsupported sandbox mode: ${String(mode)}（只支持 read-only / workspace-write）`);
    return;
  }
  if (!payload.command || typeof payload.command !== 'string') {
    emitError('payload.command 必须是非空字符串');
    return;
  }

  // ACL runner 的 spawn 不接收显式 env 块（lpEnvironment 为 NULL），子进程继承
  // 本 wrapper 的进程环境；因此显式 env 只能在 spawn 前叠加到 wrapper 自身环境。
  if (payload.env && typeof payload.env === 'object') {
    for (const [key, value] of Object.entries(payload.env)) {
      if (value === undefined || value === null) continue;
      try {
        process.env[String(key)] = String(value);
      } catch (err) {
        process.stderr.write(`dsh-acl-sandbox: env ${String(key)} 设置失败: ${String(err)}\n`);
      }
    }
  }

  // 解析顺序：payload.dsh_root（Python 侧解析结果，唯一权威）→ 环境变量 DSH_ROOT → 明确报错。
  // 不猜固定路径：猜错的路径会让“路径拼得出来”伪装成“模块可用”。
  const resolved = resolveDshRoot(payload);
  if (!resolved.root) {
    emitError(
      `${ACL_UNAVAILABLE_TEXT}：DSH 安装根未知（payload.dsh_root 与 DSH_ROOT 都没有）。` +
        'DSH 桌面版把该包打进 resources/app.asar，plain node 无法从 asar 导入；' +
        '需要受限执行世界时，把 DSH_ROOT 指向已解包的 DSH 安装目录',
    );
    return;
  }

  const modPath = path.join(resolved.root, ...ACL_MODULE_TAIL);
  if (!fs.existsSync(modPath)) {
    emitError(
      `${ACL_UNAVAILABLE_TEXT}：${modPath} 不存在` +
        `（DSH 安装根来自 ${resolved.source}）`,
    );
    return;
  }

  let mod;
  try {
    mod = await import(pathToFileURL(modPath).href);
  } catch (err) {
    emitError(
      `${ACL_UNAVAILABLE_TEXT}：加载 ${modPath} 失败` +
        `（${String((err && err.code) || 'ERR_UNKNOWN')}）。底层因素：` +
        String((err && err.message) || err),
    );
    return;
  }

  const cwd = payload.cwd || process.cwd();
  const options = {
    mode,
    writableDirs: [cwd],
    tempDir: mode === 'read-only' ? null : undefined,
  };
  if (mode === 'workspace-write') {
    options.writeSid = mod.workspaceWriteSid(cwd);
    options.tempDir = null;
    options.tempWriteSid = undefined;
  }

  const sandbox = new mod.AclSandbox(options);
  try {
    await sandbox.init();
    const child = sandbox.spawn({
      command: payload.command,
      args: payload.args || [],
      cwd,
    });
    const result = await child.wait();
    process.stdout.write(JSON.stringify({
      stdout: result.stdout.toString('utf8'),
      stderr: result.stderr.toString('utf8'),
      returncode: result.exitCode,
    }));
  } finally {
    try {
      sandbox.dispose();
    } catch (err) {
      process.stderr.write(String(err && err.stack || err));
    }
  }
}

main().catch((err) => {
  emitError(`ACL sandbox 启动失败: ${err && err.stack ? err.stack : String(err)}`);
});

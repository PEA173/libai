/**
 * updateRestart.test.mjs — 更新后重启链路的静态钉子（2026-12-22 用户实测：
 * 「软件安装更新版后不会重启软件」）。
 *
 * 根因两条：热补丁胶囊点击只弹提示、根本没有重启通道；
 * 整包 quitAndInstall 失败只记日志，前端卡「正在重启」、后端已被预停。
 * 这里钉住修法不回潮，真机重启效果仍须安装版实测（UNVERIFIED）。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DESKTOP = path.resolve(__dirname, '..');
const main = fs.readFileSync(path.join(DESKTOP, 'main.mjs'), 'utf8');
const preload = fs.readFileSync(path.join(DESKTOP, 'preload.mjs'), 'utf8');
const guard = fs.readFileSync(
  path.resolve(DESKTOP, '..', 'ui-frontend', 'src', 'components', 'layout', 'MandatoryUpdateGuard.tsx'),
  'utf8',
);

test('热补丁立即重启有真通道：preload appRestart -> 主进程 relaunch+exit', () => {
  assert.match(preload, /appRestart\(\)\s*\{\s*return ipcRenderer\.invoke\('lizui:app-restart'\)/);
  assert.match(main, /ipcMain\.handle\('lizui:app-restart'/);
  assert.match(main, /app\.relaunch\(\);\s*\n\s*app\.exit\(0\);/);
  // 先放单实例锁再 relaunch，防新旧实例一起没了
  assert.match(main, /releaseSingleInstanceLock/);
  // 重启前停后端进程树释放端口
  const restartFn = main.slice(main.indexOf('async function restartApp'), main.indexOf("ipcMain.handle('lizui:app-restart'"));
  assert.match(restartFn, /stopPackagedBackend\(\)/);
});

test('前端补丁胶囊是立即重启按钮，不再只弹提示；旧壳明示手动重启', () => {
  assert.match(guard, /补丁已应用 · 立即重启/);
  assert.match(guard, /onClick=\{handleRestartApp\}/);
  assert.match(guard, /当前版本还不支持一键重启，请手动重启/);
  assert.doesNotMatch(guard, /点击只提示、不强制重启/);
});

test('整包立即重启安装与稍后口径明示：稍后退出静默装不重开、关窗进托盘不装', () => {
  assert.match(guard, /立即重启安装/);
  assert.match(guard, /托盘真正退出时静默安装、不会自动重开（关窗口进托盘不会安装）/);
  assert.match(main, /updater\.quitAndInstall\(true, true\)/);
});

test('quitAndInstall 失败恢复：拉回后端 + 回报前端，不卡正在重启', () => {
  assert.match(main, /scheduleSilentBackendRestart\('updater_install_failed'\)/);
  assert.match(main, /启动安装失败，软件未重启，请稍后重试/);
  // 没下载完不许调安装（静默无事发生）
  assert.match(main, /更新尚未下载完成，请等下载完成后再点立即重启更新/);
  // 前端 20 秒兜底复位
  assert.match(guard, /重启安装未启动，软件未重启，请重试/);
});

/**
 * Electron Fuses 防逆向加固钩子（electron-builder afterPack）。
 *
 * 在打包产物落盘后烧断高危调试/注入熔断位：
 * - 禁用 --inspect / --remote-debugging-port 等 CLI 调试参数
 * - 禁用 NODE_OPTIONS 环境变量注入
 * - 禁用 RunAsNode（防止借 Electron 可执行文件执行任意 JS）
 * - 开启 ASAR 完整性校验 + 仅允许从 ASAR 加载应用代码
 */
import path from 'node:path';
import { flipFuses, FuseVersion, FuseV1Options } from '@electron/fuses';

export default async function afterPack(context) {
  const { appOutDir, electronPlatformName, packager } = context;
  const productFilename = packager.appInfo.productFilename;
  const exePath =
    electronPlatformName === 'win32'
      ? path.join(appOutDir, `${productFilename}.exe`)
      : electronPlatformName === 'darwin'
        ? path.join(appOutDir, `${productFilename}.app`)
        : path.join(appOutDir, productFilename);

  await flipFuses(exePath, {
    version: FuseVersion.V1,
    [FuseV1Options.RunAsNode]: false,
    [FuseV1Options.EnableCookieEncryption]: true,
    [FuseV1Options.EnableNodeOptionsEnvironmentVariable]: false,
    [FuseV1Options.EnableNodeCliInspectArguments]: false,
    [FuseV1Options.EnableEmbeddedAsarIntegrityValidation]: true,
    [FuseV1Options.OnlyLoadAppFromAsar]: true,
  });
}

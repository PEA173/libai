/**
 * extensionBridge.ts — 内置浏览器扩展的桌面桥（前端侧唯一入口）
 *
 * 桌面壳（另一路并行开发）往页面注入：
 *   window.lizuiDesktop.extensions = { list, previewStore, previewLink, previewLocal,
 *     confirmInstall, cancelPreview, setEnabled, remove, openOptions, openPopup, onChanged }
 *
 * 网页版（系统浏览器打开）没有这个对象：读不到就返回 null，界面照常显示入口，
 * 点开明说「扩展只在桌面版可用」，不静默消失（铁律：能力缺失不静默消失）。
 *
 * 兼容兜底：现有壳桥是 window.__LIZUI_SHELL__（见 ../shellBridge.ts），
 * 若桌面路把 extensions 挂在它下面也能读到；两处都没有才算网页版。
 */

export type ExtensionSource = 'chrome' | 'edge' | 'local';
export type ExtensionStore = 'chrome' | 'edge';
export type CompatibilityLevel = 'ok' | 'partial' | 'unsupported';

export interface ExtensionPermission {
  /** 原始权限名，如 tabs / <all_urls> */
  raw: string;
  /** 翻译成人话的说明，界面逐条列这个 */
  text: string;
}

export interface ExtensionRecord {
  id: string;
  name: string;
  version: string;
  description: string;
  source: ExtensionSource;
  enabled: boolean;
  iconDataUrl?: string | null;
  permissions: ExtensionPermission[];
  hasPopup: boolean;
  hasOptions: boolean;
  compatibility: { level: CompatibilityLevel; reasons: string[] };
  /** 最近一次真加载失败原因（桌面壳附加字段）；有值 = 装了但没跑起来，不许装正常 */
  loadError?: string | null;
}

export type BridgeResult<T extends object = object> =
  | ({ ok: true } & T)
  | { ok: false; error: string };

export interface ExtensionsBridge {
  list(): Promise<BridgeResult<{ extensions: ExtensionRecord[] }>>;
  previewStore(input: { store: ExtensionStore; id: string }): Promise<
    BridgeResult<{ token: string; preview: ExtensionRecord }>
  >;
  previewLink(url: string): Promise<BridgeResult<{ token: string; preview: ExtensionRecord }>>;
  previewLocal(): Promise<BridgeResult<{ token: string; preview: ExtensionRecord }>>;
  confirmInstall(token: string): Promise<BridgeResult>;
  cancelPreview(token: string): Promise<BridgeResult>;
  setEnabled(id: string, enabled: boolean): Promise<BridgeResult>;
  remove(id: string): Promise<BridgeResult>;
  openOptions(id: string): Promise<BridgeResult>;
  openPopup(id: string): Promise<BridgeResult>;
  /** 列表变化通知；返回取消订阅函数（也可能不返回） */
  onChanged(cb: () => void): (() => void) | void;
}

function asBridge(candidate: unknown): ExtensionsBridge | null {
  if (!candidate || typeof candidate !== 'object') return null;
  const bridge = candidate as Partial<ExtensionsBridge>;
  // 至少 list 在才算真桥；形状不对一律当没有，不认来路不明的对象
  if (typeof bridge.list !== 'function') return null;
  return bridge as ExtensionsBridge;
}

/** 读桌面壳注入的扩展桥；网页版返回 null */
export function readExtensionsBridge(
  holder: unknown = typeof window === 'undefined' ? undefined : window,
): ExtensionsBridge | null {
  const target = holder as Record<string, unknown> | undefined;
  if (!target) return null;
  const desktop = target.lizuiDesktop as Record<string, unknown> | undefined;
  const fromDesktop = asBridge(desktop?.extensions);
  if (fromDesktop) return fromDesktop;
  const shell = target.__LIZUI_SHELL__ as Record<string, unknown> | undefined;
  return asBridge(shell?.extensions);
}

export function isExtensionsAvailable(): boolean {
  return readExtensionsBridge() !== null;
}

/** 来源的人话 */
export function extensionSourceLabel(source: ExtensionSource): string {
  if (source === 'chrome') return 'Chrome 商店';
  if (source === 'edge') return 'Edge 商店';
  return '本地文件';
}

/** 兼容性的人话；ok 不需要提醒，返回空串 */
export function compatibilityLabel(level: CompatibilityLevel): string {
  if (level === 'partial') return '部分功能可能不能用';
  if (level === 'unsupported') return '在梨白里大概率跑不了';
  return '';
}

/** 工具栏只排「已启用、有点开弹窗、且真加载起来了」的扩展（加载失败的在设置页明示原因，不摆假图标） */
export function toolbarExtensions(list: ExtensionRecord[]): ExtensionRecord[] {
  return list.filter((ext) => ext.enabled && ext.hasPopup && !ext.loadError);
}

/**
 * 权限的人话（前端兜底翻译）：桌面壳没收录的权限只会给「权限：xxx（暂无中文说明）」，
 * tabCapture / userScripts 这类吓人又关键的权限装前必须说清，不能甩英文原名。
 */
const PERMISSION_TEXT_OVERRIDES: Record<string, string> = {
  tabCapture: '能捕获当前标签页的音视频流（tabCapture，视频倍速、录制类功能会用到）',
  userScripts: '能往网页里注入并运行脚本、修改页面内容（userScripts）',
};

export function permissionDisplayText(perm: ExtensionPermission): string {
  return PERMISSION_TEXT_OVERRIDES[perm.raw] ?? perm.text;
}

/**
 * 是不是 Chrome / Edge 商店的扩展详情页链接（口径与桌面壳 parseStoreLink 一致）。
 * 粘贴链接时靠它判断要不要自动识别安装，认不出的不自动动手、留给用户点按钮看报错。
 */
export function isStoreExtensionLink(rawUrl: string): boolean {
  let url: URL;
  try {
    url = new URL(rawUrl.trim());
  } catch {
    return false;
  }
  if (url.protocol !== 'https:') return false;
  const host = url.hostname.toLowerCase();
  const segments = url.pathname.split('/').filter(Boolean);
  const last = segments[segments.length - 1] || '';
  if (!/^[a-p]{32}$/.test(last)) return false;
  if (host === 'chromewebstore.google.com' && segments[0] === 'detail') return true;
  if (host === 'chrome.google.com' && segments[0] === 'webstore' && segments[1] === 'detail') return true;
  if (host === 'microsoftedge.microsoft.com' && segments[0] === 'addons' && segments[1] === 'detail') return true;
  return false;
}

/**
 * 把桥的失败结果 / 抛出的异常变成一句能直接给用户看的话。
 * 桥给了 error 就原样用（桌面路负责说人话），没给才兜底，绝不假装成功。
 */
export function bridgeErrorText(result: unknown, fallback = '操作失败，请稍后再试'): string {
  let text = '';
  if (result && typeof result === 'object') {
    const error = (result as { error?: unknown }).error;
    if (typeof error === 'string' && error.trim()) text = error.trim();
    else {
      const message = (result as { message?: unknown }).message;
      if (typeof message === 'string' && message.trim()) text = message.trim();
    }
  } else if (typeof result === 'string' && result.trim()) {
    text = result.trim();
  }
  if (!text) return fallback;
  // 旧桌面壳进程还没加载新版扩展功能时，Electron 只会甩英文原始错误；
  // 翻成人话：不是扩展坏了，是梨白桌面版需要重启一次。
  if (/No handler registered for 'lizui:extensions-/i.test(text) || /is not a function/i.test(text)) {
    return '梨白桌面版还是旧的，扩展功能还没加载。把梨白完全退出再重新打开，就能用了';
  }
  // Electron IPC 会给错误套一层英文壳：Error invoking remote method 'lizui:extensions-x': Error: 真原因
  // 剥掉壳，只留真原因（真原因是中文就直接能看）。
  text = text.replace(/^Error invoking remote method '[^']+':\s*(Error:\s*)?/i, '').trim() || text;
  // 常见的英文原始错误翻成人话，别让用户对着 ERR_xxx 猜
  if (/timed?\s?out|ETIMEDOUT|超时/i.test(text) && !/[一-鿿]/.test(text)) {
    return '等太久没响应，可能是网络慢。检查网络后再重试';
  }
  if (/failed to fetch|fetch failed|ERR_INTERNET|ERR_NAME_NOT_RESOLVED|ERR_NETWORK|ENOTFOUND|ECONNRESET|ECONNREFUSED|network/i.test(text) && !/[一-鿿]/.test(text)) {
    return '网络连不上或商店没响应。检查网络后再重试';
  }
  if (/EPERM|EACCES|permission denied/i.test(text) && !/[一-鿿]/.test(text)) {
    return '没有权限写扩展文件。把梨白完全退出再重新打开，还不行就检查安装目录能不能写';
  }
  if (/ENOENT|no such file/i.test(text) && !/[一-鿿]/.test(text)) {
    return '要用的文件不见了。重新安装一次试试';
  }
  return text;
}

/** 用户自己取消选文件不算失败，界面用普通提示而不是报错（只认明确的取消说法，不误吞真失败） */
export function isUserCancelled(text: string): boolean {
  return /用户取消|已取消选择|^已取消$|cancelled|canceled/i.test(text.trim());
}

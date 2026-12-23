/**
 * preload.mjs — 渲染层能看到的**全部**壳能力
 *
 * 只暴露一个自己命名的全局对象，不把 ipcRenderer 交出去（那就是「任意通道」）：
 * 前端能做的事情只有两件 —— 读壳标记、订阅「应用内新窗口」这一条固定事件。
 * 事件名写死在本文件里，页面无法拼出别的通道名。
 */
import { contextBridge, ipcRenderer } from 'electron';

const OPEN_IN_NEW_TAB_CHANNEL = 'lizui:open-in-new-tab';
const BROWSER_SHORTCUT_CHANNEL = 'lizui:browser-shortcut';

const shell = {
  kind: 'electron',
  version: process.versions.electron,
  isDev: Boolean(process.defaultApp),
  /**
   * 主进程拦下 target=_blank / window.open 后，把 url 交给渲染层开应用内新标签。
   * 返回取消订阅函数（React effect 的 cleanup 直接用）。
   */
  onOpenInNewTab(handler) {
    if (typeof handler !== 'function') return () => {};
    const listener = (_event, url) => {
      if (typeof url === 'string' && url) handler(url);
    };
    ipcRenderer.on(OPEN_IN_NEW_TAB_CHANNEL, listener);
    return () => ipcRenderer.removeListener(OPEN_IN_NEW_TAB_CHANNEL, listener);
  },
  /**
   * 主进程在内嵌页面里截到浏览器快捷键（Ctrl+L / F5 / Ctrl+F / Ctrl+T / Ctrl+W / Alt+←→），
   * 把「动作」交给渲染层执行。只传 action，不传任何可执行内容。
   * 返回取消订阅函数（React effect 的 cleanup 直接用）。
   */
  onBrowserShortcut(handler) {
    if (typeof handler !== 'function') return () => {};
    const listener = (_event, payload) => {
      if (!payload || typeof payload.action !== 'string') return;
      handler({ action: payload.action, keys: typeof payload.keys === 'string' ? payload.keys : '' });
    };
    ipcRenderer.on(BROWSER_SHORTCUT_CHANNEL, listener);
    return () => ipcRenderer.removeListener(BROWSER_SHORTCUT_CHANNEL, listener);
  },
  /** 打开系统原生目录选择框，返回绝对路径或 null */
  pickDirectory(defaultPath) {
    return ipcRenderer.invoke('lizui:pick-directory', defaultPath);
  },
  /** 保存纯文本/Markdown 导出文件：按设置弹出“另存为”或直存到默认导出目录 */
  saveTextFile(payload) {
    return ipcRenderer.invoke('lizui:save-text-file', payload);
  },
  /** 清除桌面端 <webview> 独立分区的浏览数据与登录态 */
  clearWebviewData() {
    return ipcRenderer.invoke('lizui:clear-browser-data');
  },
  /** 内置浏览器密码库：读取已保存账号（按系统级 DPAPI 解密） */
  vaultList(filterOrigin) {
    return ipcRenderer.invoke('lizui:vault-list', filterOrigin);
  },
  /** 内置浏览器密码库：保存或更新网站账号密码 */
  vaultSave(payload) {
    return ipcRenderer.invoke('lizui:vault-save', payload);
  },
  /** 内置浏览器密码库：删除单条已保存账号 */
  vaultDelete(id) {
    return ipcRenderer.invoke('lizui:vault-delete', id);
  },
  /** 查询当前页面及全部站点的真实登录态（Cookie 会话统计） */
  getBrowserLoginStatus(currentUrl) {
    return ipcRenderer.invoke('lizui:browser-login-status', currentUrl);
  },
  /** 仅退出指定站点的登录态（清除该域名 Cookie，不影响其他网站） */
  clearSiteCookies(domainOrUrl) {
    return ipcRenderer.invoke('lizui:browser-clear-site-cookies', domainOrUrl);
  },
  /** 读取指定站点的登录 Cookie（壳内白名单站点，供扫码登录自动保存，不暴露其他站点） */
  getSiteCookie(url) {
    return ipcRenderer.invoke('lizui:browser-site-cookie', url);
  },
  /** 用系统默认浏览器打开外部链接（仅允许 http://、https:// 与 mailto:） */
  openExternal(url) {
    return ipcRenderer.invoke('lizui:open-external', url);
  },
  /** 同步一体化无边框顶栏的窗口控制按钮配色 */
  setTitleBarTheme(isDark) {
    return ipcRenderer.invoke('lizui:set-titlebar-theme', Boolean(isDark));
  },
  /** 获取桌面端应用名称、版本号与打包状态 */
  getAppInfo() {
    return ipcRenderer.invoke('lizui:get-app-info');
  },
  /** 检查 GitHub Releases 新版本 */
  updaterCheck() {
    return ipcRenderer.invoke('lizui:updater-check');
  },
  /** 下载已发现的新版本 */
  updaterDownload() {
    return ipcRenderer.invoke('lizui:updater-download');
  },
  /** 退出并安装已下载的新版本（装完自动重开新版） */
  updaterInstall() {
    return ipcRenderer.invoke('lizui:updater-install');
  },
  /** 真重启整个软件（桌面壳+内置后端），热补丁应用后立即重启生效用 */
  appRestart() {
    return ipcRenderer.invoke('lizui:app-restart');
  },
  /** 订阅自动更新状态推送 */
  onUpdaterStatus(handler) {
    if (typeof handler !== 'function') return () => {};
    const listener = (_event, payload) => {
      if (payload && typeof payload === 'object') handler(payload);
    };
    ipcRenderer.on('lizui:updater-status', listener);
    return () => ipcRenderer.removeListener('lizui:updater-status', listener);
  },
  getCloseToTray() {
    return ipcRenderer.invoke('lizui:tray-get-close-to-tray');
  },
  setCloseToTray(enabled) {
    return ipcRenderer.invoke('lizui:tray-set-close-to-tray', Boolean(enabled));
  },
};

contextBridge.exposeInMainWorld('__LIZUI_SHELL__', shell);

/**
 * 内置浏览器扩展桥：window.lizuiDesktop.extensions
 * 通道名写死在这里，页面拼不出别的通道。所有方法返回
 * {ok:true,...} | {ok:false,error}，不抛异常给前端。
 * Record = {id,name,version,description,source:'chrome'|'edge'|'local',enabled,
 *   iconDataUrl,permissions:[{raw,text}],hasPopup,hasOptions,
 *   compatibility:{level:'ok'|'partial'|'unsupported',reasons:string[]},loadError}
 */
const EXTENSIONS_CHANGED_CHANNEL = 'lizui:extensions-changed';
const extensions = {
  /** 已装扩展列表 */
  list() {
    return ipcRenderer.invoke('lizui:extensions-list');
  },
  /** 按商店+编号下载到临时区预览（看权限/兼容性），不正式装 */
  previewStore({ store, id } = {}) {
    return ipcRenderer.invoke('lizui:extensions-preview-store', { store, id });
  },
  /** 粘贴 Chrome/Edge 商店详情页链接预览 */
  previewLink(url) {
    return ipcRenderer.invoke('lizui:extensions-preview-link', { url });
  },
  /** 弹文件选择框选本地 .crx/.zip/文件夹预览；取消时 {ok:false,cancelled:true} */
  previewLocal() {
    return ipcRenderer.invoke('lizui:extensions-preview-local');
  },
  /** 用户看过权限确认后正式安装 */
  confirmInstall(token) {
    return ipcRenderer.invoke('lizui:extensions-confirm-install', { token });
  },
  /** 取消预览，清临时区 */
  cancelPreview(token) {
    return ipcRenderer.invoke('lizui:extensions-cancel-preview', { token });
  },
  /** 启用（重新加载）/ 停用（真卸载立刻停） */
  setEnabled(id, enabled) {
    return ipcRenderer.invoke('lizui:extensions-set-enabled', { id, enabled: Boolean(enabled) });
  },
  /** 删除：卸载 + 删文件 + 清单移除 */
  remove(id) {
    return ipcRenderer.invoke('lizui:extensions-remove', { id });
  },
  /** 打开扩展自己的设置页（桌面壳开同分区窗口） */
  openOptions(id) {
    return ipcRenderer.invoke('lizui:extensions-open-options', { id });
  },
  /** 弹窗小窗打开扩展 popup 页 */
  openPopup(id) {
    return ipcRenderer.invoke('lizui:extensions-open-popup', { id });
  },
  /** 订阅列表变化（装/卸/启停后推送最新 Record[]）；返回取消订阅函数 */
  onChanged(handler) {
    if (typeof handler !== 'function') return () => {};
    const listener = (_event, records) => {
      if (Array.isArray(records)) handler(records);
    };
    ipcRenderer.on(EXTENSIONS_CHANGED_CHANNEL, listener);
    return () => ipcRenderer.removeListener(EXTENSIONS_CHANGED_CHANNEL, listener);
  },
};

contextBridge.exposeInMainWorld('lizuiDesktop', { extensions });

// @vitest-environment jsdom
/**
 * 扩展桥判据钉子：
 *  1. 网页版（无 window.lizuiDesktop.extensions）→ null，界面据此明示桌面版可用
 *  2. 桌面桥形状对 → 读得到；形状不对 → 当没有，不认来路不明对象
 *  3. 兜底 __LIZUI_SHELL__.extensions 也能读（桌面路挂哪边都行）
 *  4. 工具栏只排已启用且 hasPopup；错误文案优先用桥给的 error
 */
import { afterEach, describe, expect, it } from 'vitest';
import {
  bridgeErrorText,
  compatibilityLabel,
  extensionSourceLabel,
  isUserCancelled,
  readExtensionsBridge,
  toolbarExtensions,
  type ExtensionRecord,
} from '../extensionBridge';
import { CURATED_EXTENSIONS } from '../curatedExtensions';

function record(partial: Partial<ExtensionRecord>): ExtensionRecord {
  return {
    id: 'x',
    name: 'X',
    version: '1.0',
    description: '',
    source: 'chrome',
    enabled: true,
    iconDataUrl: null,
    permissions: [],
    hasPopup: false,
    hasOptions: false,
    compatibility: { level: 'ok', reasons: [] },
    ...partial,
  };
}

afterEach(() => {
  delete (window as unknown as Record<string, unknown>).lizuiDesktop;
  delete (window as unknown as Record<string, unknown>).__LIZUI_SHELL__;
});

describe('扩展桥读取', () => {
  it('网页版：没有桥返回 null', () => {
    expect(readExtensionsBridge()).toBeNull();
    expect(readExtensionsBridge({})).toBeNull();
    expect(readExtensionsBridge(undefined)).toBeNull();
  });

  it('桌面版：window.lizuiDesktop.extensions 形状对就读得到', () => {
    const bridge = { list: async () => ({ ok: true, extensions: [] }) };
    (window as unknown as Record<string, unknown>).lizuiDesktop = { extensions: bridge };
    expect(readExtensionsBridge()).toBe(bridge);
  });

  it('形状不对（没有 list）当没有；__LIZUI_SHELL__.extensions 兜底可读', () => {
    (window as unknown as Record<string, unknown>).lizuiDesktop = { extensions: { foo: 1 } };
    expect(readExtensionsBridge()).toBeNull();
    const bridge = { list: async () => ({ ok: true, extensions: [] }) };
    (window as unknown as Record<string, unknown>).__LIZUI_SHELL__ = { kind: 'electron', extensions: bridge };
    expect(readExtensionsBridge()).toBe(bridge);
  });
});

describe('展示口径', () => {
  it('来源/兼容性人话', () => {
    expect(extensionSourceLabel('chrome')).toBe('Chrome 商店');
    expect(extensionSourceLabel('edge')).toBe('Edge 商店');
    expect(extensionSourceLabel('local')).toBe('本地文件');
    expect(compatibilityLabel('ok')).toBe('');
    expect(compatibilityLabel('partial')).toContain('部分功能');
    expect(compatibilityLabel('unsupported')).toContain('跑不了');
  });

  it('工具栏只排已启用且 hasPopup', () => {
    const list = [
      record({ id: 'a', enabled: true, hasPopup: true }),
      record({ id: 'b', enabled: false, hasPopup: true }),
      record({ id: 'c', enabled: true, hasPopup: false }),
    ];
    expect(toolbarExtensions(list).map((e) => e.id)).toEqual(['a']);
  });

  it('错误文案优先桥的 error，取消识别', () => {
    expect(bridgeErrorText({ ok: false, error: '商店连不上' })).toBe('商店连不上');
    expect(bridgeErrorText(new Error('boom'))).toBe('boom');
    expect(bridgeErrorText(null)).toContain('失败');
    expect(isUserCancelled('用户取消了选择')).toBe(true);
    expect(isUserCancelled('cancelled')).toBe(true);
    expect(isUserCancelled('下载失败')).toBe(false);
  });
});

describe('精选清单结构', () => {
  it('每条有名字/介绍/商店/能不能用说明；待核条目不带假编号', () => {
    expect(CURATED_EXTENSIONS.length).toBeGreaterThanOrEqual(4);
    for (const item of CURATED_EXTENSIONS) {
      expect(item.name.trim()).not.toBe('');
      expect(item.description.trim()).not.toBe('');
      expect(['chrome', 'edge']).toContain(item.store);
      expect(item.note.trim()).not.toBe('');
      if (item.idTodo) expect(item.id).toBe('');
      else expect(item.id).toMatch(/^[a-z]{32}$/);
    }
    // 翻译/阅读/剪藏三类都在
    const categories = CURATED_EXTENSIONS.map((i) => i.category).join(',');
    expect(categories).toContain('翻译');
    expect(categories).toContain('阅读');
    expect(categories).toContain('剪藏');
  });
});

describe('报错人话与链接识别（追加）', () => {
  it('Electron IPC 英文壳剥掉，只留真原因；网络/权限错误翻成人话', async () => {
    const { isStoreExtensionLink, permissionDisplayText } = await import('../extensionBridge');
    expect(
      bridgeErrorText(
        new Error("Error invoking remote method 'lizui:extensions-list': Error: 清单文件损坏"),
      ),
    ).toBe('清单文件损坏');
    expect(bridgeErrorText(new Error('Failed to fetch'))).toContain('网络连不上');
    expect(bridgeErrorText(new Error('bridge.previewStore is not a function'))).toContain('完全退出再重新打开');
    expect(isStoreExtensionLink('https://microsoftedge.microsoft.com/addons/detail/x/mjhlabbcmjflkpjknnicihkfnmbdfced')).toBe(true);
    expect(isStoreExtensionLink('https://chromewebstore.google.com/detail/x/bpoadfkcbjbfhfodiogcnhhhpibjhbnh')).toBe(true);
    expect(isStoreExtensionLink('https://example.com/detail/x/bpoadfkcbjbfhfodiogcnhhhpibjhbnh')).toBe(false);
    expect(isStoreExtensionLink('随便一段文字')).toBe(false);
    expect(permissionDisplayText({ raw: 'tabCapture', text: '权限：tabCapture（暂无中文说明）' })).toContain('音视频流');
    expect(permissionDisplayText({ raw: 'userScripts', text: 'x' })).toContain('注入并运行脚本');
    // 精选共 9 个，Global Speed 编号逐字核对（nici 不是 nicl）
    expect(CURATED_EXTENSIONS).toHaveLength(9);
    const gs = CURATED_EXTENSIONS.find((i) => i.name.includes('Global Speed'));
    expect(gs?.store).toBe('edge');
    expect(gs?.id).toBe('mjhlabbcmjflkpjknnicihkfnmbdfced');
    expect(gs?.note).toContain('右键菜单');
    expect(gs?.note).toContain('键盘快捷键');
  });
});

// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { MICRO_PLUGIN_SLOTS, normalizeSlots } from '../microPluginSlots';
import {
  buildOfflineMicroPluginHtml,
  countPreviewStorageKeys,
  migratePreviewStorage,
} from '../MicroPluginHost';
import { formatPluginTime } from '@/views/plugins/PluginWorkbench';

describe('四槽位口径', () => {
  it('槽位恰好四个且含 command', () => {
    expect(MICRO_PLUGIN_SLOTS.map((s) => s.value)).toEqual([
      'nav_page',
      'editor_panel',
      'incubation_widget',
      'command',
    ]);
  });
  it('normalizeSlots 过滤非法值、空回退导航页', () => {
    expect(normalizeSlots(['command', 'sidebar', 'command'])).toEqual(['command']);
    expect(normalizeSlots([])).toEqual(['nav_page']);
    expect(normalizeSlots(undefined)).toEqual(['nav_page']);
  });
});

describe('离线导出垫片', () => {
  const html = '<!DOCTYPE html><html><head><title>t</title></head><body><script>window.libai.storage.set("k",1)</script></body></html>';
  it('注入 window.libai 且 storage 走 localStorage 前缀', () => {
    const out = buildOfflineMicroPluginHtml(html, {}, 'demo-app');
    expect(out).toContain('libai_plugin_offline:demo-app:');
    expect(out).toContain('storage');
    expect(out.indexOf('libai_plugin_offline')).toBeLessThan(out.indexOf('storage.set'));
  });
  it('宿主专属能力明确拒绝而不是假装可用', () => {
    const out = buildOfflineMicroPluginHtml(html, {}, 'demo-app');
    expect(out).toContain('在离线导出文件里不可用');
  });
});

describe('预览数据迁移', () => {
  it('迁移不覆盖已有键', () => {
    localStorage.clear();
    localStorage.setItem('libai_plugin_preview:demo:a', '1');
    localStorage.setItem('libai_plugin_preview:demo:b', '2');
    localStorage.setItem('libai_plugin_data:demo:b', '"keep"');
    expect(countPreviewStorageKeys('demo')).toBe(2);
    expect(migratePreviewStorage('demo')).toBe(1);
    expect(localStorage.getItem('libai_plugin_data:demo:a')).toBe('1');
    expect(localStorage.getItem('libai_plugin_data:demo:b')).toBe('"keep"');
  });
});

describe('时间格式化', () => {
  it('ISO 转本地可读，非法值原样', () => {
    expect(formatPluginTime('2026-12-18T16:37:16')).toMatch(/^2026-12-18 16:37$/);
    expect(formatPluginTime('')).toBe('');
    expect(formatPluginTime('not-a-date')).toBe('not-a-date');
  });
});

import { buildPluginEntries, filterDisplayableEntries } from '@/api/plugins';

describe('已装微插件可见性', () => {
  it('micro_app 能力判为自带界面，不被过滤', () => {
    const entries = buildPluginEntries([
      {
        id: 'slot-probe', name: 'slot-probe', displayName: '探针', version: '1.0.1',
        description: '', kind: 'package', sourceType: 'local', sourceRef: '',
        installPath: '', manifest: { id: 'slot-probe', name: 'slot-probe', kind: 'package', microWorkbenchSlug: 'slot-probe', slots: ['command'] },
        enabled: true, experimental: false, status: 'active', lastError: '',
        capabilities: ['micro_app:slot-probe'], createdAt: 0, updatedAt: 0,
      } as any,
    ]);
    expect(entries[0].usability.scope).toBe('ui');
    expect(filterDisplayableEntries(entries)).toHaveLength(1);
  });
});

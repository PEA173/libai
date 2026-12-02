// @vitest-environment jsdom
/* ========================================
 * T-476 · 审计 D1-8：设置导出 / 导入 / 撤销
 *
 * 钉住任务书那几条（a–f）：
 * a. 带密钥的假设置导出后 JSON 里 0 命中（参数化 + 正向对照，证明断言有牙）；
 * b. 导出内容完整性：主题三档 / 快捷键改键 / 联网模式 / 面板与编辑器偏好都在；
 * c. 坏 JSON / 缺 version / 未知版本 / 字段类型错 ⇒ 中性错误且设置**没被改**；
 * d. 预览显示「将变更 N 项」，确认前一个字节都没写；
 * e. 应用后主题与改键真的生效，并按新组合**真按一次键**；
 * f. 撤销回到导入前的状态（深相等）；
 * + 漂移守卫：联网模式存储键与共享件同值。
 * ======================================== */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { SettingsTransferSection } from '../SettingsTransferSection';
import { useSettingsStore, SETTINGS_STORAGE_KEY } from '@/stores/useSettingsStore';
import { WEB_SEARCH_STORAGE_KEY } from '@/components/ai/ComposerWebSearchToggle';
import { useKeyboardShortcuts, __resetShortcutListenerForTest } from '@/hooks/useKeyboardShortcuts';
import {
  SETTINGS_BACKUP_KEY,
  SETTINGS_PORTABLE_VERSION,
  WEB_SEARCH_MODE_KEY,
  asStringMap,
  buildPortableDoc,
  diffPortable,
  exportPortableJson,
  parsePortableDoc,
  projectPortableSettings,
  readSettingsBackup,
  readWebSearchMode,
  scanSensitiveLeaks,
  type PortableStateInput,
} from '@/utils/settingsPortable';
import {
  SETTINGS_PORTABLE_IMPORT_FAILED,
  SETTINGS_PORTABLE_IMPORT_SHAPE,
  SETTINGS_PORTABLE_IMPORT_VERSION,
  SETTINGS_PORTABLE_UNDO,
} from '@/design-system/copy/plainCopy';

/* ── 测试夹具 ─────────────────────────────────────────── */

/** 一份「用户真实机器上会长成什么样」的状态：带着密钥、账号错误信息、用户名路径 */
function stateWithSecrets(): PortableStateInput & Record<string, unknown> {
  return {
    themeMode: 'dark',
    theme: 'dark',
    language: 'zh-CN',
    sidebarCollapsed: true,
    editorFontFamily: 'C:\\Users\\alice\\AppData\\Local\\Fonts\\Smiley.otf',
    autoSave: false,
    autoSaveInterval: 8000,
    autoAnalyzeUpTo: 30,
    autoAnalyzeCloud: false,
    featureModelMapping: { main_creation: 'model-1' },
    shortcutOverrides: { 'settings.open': 'Mod+K' },
    // 以下都属于「绝不能进文件」的那一类
    models: [
      {
        id: 'model-1',
        name: 'GPT',
        provider: 'openai',
        apiKey: 'sk-live-AAA',
        apiKeys: [{ keyId: 'k1', key: 'sk-live-BBB', maskedKey: 'sk-***', label: '主密钥' }],
        baseUrl: 'https://api.example.com/v1',
        model: 'gpt-4',
        maxTokens: 8192,
        temperature: 1,
      },
    ],
    currentModelId: 'model-1',
    modelConnectionErrors: { 'model-1': 'invalid token sk-live-CCC' },
    manuallyDisconnected: { 'model-1': true },
    marketAnalysisPrompt: '这是我私人的提示词 MARKER_PROMPT',
    customSlashCommands: [{ key: 'x', label: 'x', desc: 'x', prompt: 'MARKER_SLASH' }],
  };
}

function portableSnapshot() {
  const state = useSettingsStore.getState();
  return {
    settings: projectPortableSettings(state, readWebSearchMode()),
    overrides: asStringMap(state.shortcutOverrides),
  };
}

/** 一份合法导出文件（按版本 1 的 schema 手写，模拟「另一台机器导出的」） */
function portableFile(overrides: Partial<Record<string, unknown>> = {}): string {
  return JSON.stringify({
    version: SETTINGS_PORTABLE_VERSION,
    exportedAt: '2026-11-06T00:00:00.000Z',
    app: { version: '9.3.0' },
    settings: {
      themeMode: 'light',
      theme: 'light',
      language: 'zh-CN',
      sidebarCollapsed: false,
      editorFontFamily: '思源宋体',
      autoSave: true,
      autoSaveInterval: 3000,
      autoAnalyzeUpTo: 80,
      autoAnalyzeCloud: false,
      featureModelMapping: { cover_design: 'model-9' },
      webSearchMode: 'off',
    },
    shortcuts: { overrides: { 'settings.open': 'Mod+J' } },
    ...overrides,
  });
}

function pickFile(text: string, name = 'settings.json') {
  const input = screen.getByTestId('settings-portable-import-input') as HTMLInputElement;
  const file = new File([text], name, { type: 'application/json' });
  fireEvent.change(input, { target: { files: [file] } });
}

beforeEach(() => {
  window.localStorage.clear();
  __resetShortcutListenerForTest();
  useSettingsStore.setState({
    themeMode: 'system',
    theme: 'light',
    language: 'zh-CN',
    sidebarCollapsed: false,
    editorFontFamily: '',
    autoSave: true,
    autoSaveInterval: 5000,
    autoAnalyzeUpTo: 50,
    autoAnalyzeCloud: true,
    featureModelMapping: {},
    shortcutOverrides: {},
  });
});

afterEach(() => {
  __resetShortcutListenerForTest();
  vi.restoreAllMocks();
});

/* ── 漂移守卫 ─────────────────────────────────────────── */

describe('T-476 ⑧ 联网模式存储键：纯函数与共享件必须同值', () => {
  it('WEB_SEARCH_MODE_KEY === 共享件导出的 WEB_SEARCH_STORAGE_KEY', () => {
    expect(WEB_SEARCH_MODE_KEY).toBe(WEB_SEARCH_STORAGE_KEY);
  });

  it('读不到 / 读到脏值时退回「自判」而不是抛错', () => {
    expect(readWebSearchMode()).toBe('auto');
    window.localStorage.setItem(WEB_SEARCH_STORAGE_KEY, 'garbage');
    expect(readWebSearchMode()).toBe('auto');
    window.localStorage.setItem(WEB_SEARCH_STORAGE_KEY, 'off');
    expect(readWebSearchMode()).toBe('off');
  });
});

/* ── a. 导出不含密钥 ─────────────────────────────────── */

describe('T-476 ⓐ 导出：任何密钥 / 账号 / 私有文本 0 命中', () => {
  const SECRETS = [
    'sk-live-AAA',
    'sk-live-BBB',
    'sk-live-CCC',
    'sk-***',
    'MARKER_PROMPT',
    'MARKER_SLASH',
    'alice',
    'api.example.com',
  ];

  const CASES: Array<[string, Record<string, unknown>]> = [
    ['带明文 apiKey 的完整机器状态', stateWithSecrets()],
    [
      '只有密钥、没有别的偏好',
      { models: [{ id: 'm', apiKey: 'sk-live-AAA', apiKeys: [{ keyId: 'k', key: 'sk-live-BBB' }] }] },
    ],
    [
      '密钥写在顶层（名字像密钥）',
      { shortcutOverrides: { 'settings.open': 'Mod+K' }, featureModelMapping: {}, token: 'sk-live-AAA' },
    ],
  ];

  it.each(CASES)('%s：导出的 JSON 里一个都不出现', (_label, state) => {
    const doc = buildPortableDoc(state as PortableStateInput, 'off', '1.2.3', '2026-11-06T00:00:00.000Z');
    const json = exportPortableJson(doc);
    for (const secret of SECRETS) {
      expect(json).not.toContain(secret);
    }
    // 敏感键名一个都不许留下来（apiKey/apiKeys/token/cookie/...）
    expect(json).not.toMatch(/api[-_]?keys?|token|cookie|secret|passw|credential/i);
    expect(json).not.toContain('models');
    expect(json).not.toContain('prompt');
    expect(scanSensitiveLeaks(doc)).toEqual([]);
  });

  it('正向对照：同样的机器状态如果直接落盘，扫描器抓得到（证明上面的断言不是空转）', () => {
    const leaks = scanSensitiveLeaks(stateWithSecrets());
    expect(leaks).toContain('models[0].apiKey');
    expect(leaks).toContain('models[0].apiKeys');
    expect(leaks).toContain('editorFontFamily');
    expect(leaks.length).toBeGreaterThanOrEqual(3);
  });

  it('用户名脱敏后仍保留后面的相对路径（排障信息不一起吃掉）', () => {
    const doc = buildPortableDoc(stateWithSecrets() as PortableStateInput, 'auto', 'x');
    expect(doc.settings.editorFontFamily).toBe('<用户目录>\\AppData\\Local\\Fonts\\Smiley.otf');
  });
});

/* ── b. 导出内容完整性 ───────────────────────────────── */

describe('T-476 ⓑ 导出：主题 / 快捷键 / 联网模式 / 面板与编辑器偏好都在', () => {
  it('顶层结构 = { version, exportedAt, app.version, settings, shortcuts }', () => {
    const doc = buildPortableDoc(stateWithSecrets() as PortableStateInput, 'on', '9.3.0', '2026-11-06T01:02:03.000Z');
    expect(doc.version).toBe(SETTINGS_PORTABLE_VERSION);
    expect(doc.exportedAt).toBe('2026-11-06T01:02:03.000Z');
    expect(doc.app.version).toBe('9.3.0');
    expect(typeof doc.settings).toBe('object');
    expect(doc.shortcuts).toEqual({ overrides: { 'settings.open': 'Mod+K' } });
  });

  it('三档主题、改键、联网模式、面板与编辑器偏好逐项在（值也对）', () => {
    const doc = buildPortableDoc(stateWithSecrets() as PortableStateInput, 'off', '9.3.0');
    expect(doc.settings.themeMode).toBe('dark');
    expect(doc.settings.theme).toBe('dark');
    expect(doc.shortcuts?.overrides?.['settings.open']).toBe('Mod+K');
    expect(doc.settings.webSearchMode).toBe('off');
    expect(doc.settings.editorFontFamily).toContain('Smiley.otf');
    expect(doc.settings.autoSave).toBe(false);
    expect(doc.settings.autoSaveInterval).toBe(8000);
    expect(doc.settings.sidebarCollapsed).toBe(true);
    expect(doc.settings.autoAnalyzeUpTo).toBe(30);
    expect(doc.settings.autoAnalyzeCloud).toBe(false);
  });

  it('system 档也留得住（不是被压成两档）', () => {
    const doc = buildPortableDoc({ themeMode: 'system', theme: 'dark' }, 'auto', 'x');
    expect(doc.settings.themeMode).toBe('system');
    expect(doc.settings.theme).toBe('dark');
  });

  it('点「导出设置」真的产出文件（文件名 + 内容可回读），说明里写明「不会包含密钥」', () => {
    render(<SettingsTransferSection />);
    expect(screen.getByTestId('settings-portable-hint').textContent).toContain('不会包含密钥');

    let captured: { name: string; href: string } | null = null;
    const realCreate = document.createElement.bind(document);
    vi.spyOn(document, 'createElement').mockImplementation(((tag: string) => {
      const el = realCreate(tag) as HTMLAnchorElement;
      if (tag === 'a') {
        el.click = () => {
          captured = { name: el.download, href: el.getAttribute('href') ?? '' };
        };
      }
      return el;
    }) as typeof document.createElement);

    fireEvent.click(screen.getByTestId('settings-portable-export'));
    expect(captured).not.toBeNull();
    expect(captured!.name).toMatch(/^lzh-settings-\d{8}-\d{4}\.json$/);
    const json = decodeURIComponent(captured!.href.replace(/^data:application\/json;charset=utf-8,/, ''));
    const parsed = parsePortableDoc(json);
    expect(parsed.ok).toBe(true);
    if (parsed.ok) expect(parsed.doc.version).toBe(SETTINGS_PORTABLE_VERSION);
  });
});

/* ── c. 导入校验 ─────────────────────────────────────── */

describe('T-476 ⓒ 导入校验：坏文件给中性错误，设置一个字节都不动', () => {
  const BAD: Array<[string, string, string]> = [
    ['坏 JSON', '{ "version": 1, ', SETTINGS_PORTABLE_IMPORT_FAILED],
    ['根本不是对象', '[1,2,3]', SETTINGS_PORTABLE_IMPORT_FAILED],
    ['缺 version', JSON.stringify({ settings: { themeMode: 'light' } }), SETTINGS_PORTABLE_IMPORT_FAILED],
    ['未知版本', portableFile({ version: 99 }), SETTINGS_PORTABLE_IMPORT_VERSION],
    ['字段类型错', portableFile({ settings: { themeMode: 'neon' } }), SETTINGS_PORTABLE_IMPORT_SHAPE],
    [
      '改键值不是字符串',
      portableFile({ shortcuts: { overrides: { 'settings.open': 1 } } }),
      SETTINGS_PORTABLE_IMPORT_SHAPE,
    ],
  ];

  it.each(BAD)('%s ⇒ 中性错误且设置未被修改', async (_label, text, expected) => {
    render(<SettingsTransferSection />);
    const before = portableSnapshot();
    const persistedBefore = window.localStorage.getItem(SETTINGS_STORAGE_KEY);

    pickFile(text);

    await waitFor(() => expect(screen.getByTestId('settings-portable-error').textContent).toBe(expected));
    expect(portableSnapshot()).toEqual(before);
    expect(window.localStorage.getItem(SETTINGS_STORAGE_KEY)).toBe(persistedBefore);
    expect(screen.queryByTestId('settings-portable-preview')).toBeNull();
    expect(readSettingsBackup()).toBeNull(); // 连备份都不该产生
  });

  it('解析器本身是纯函数：坏输入只回原因，不抛栈', () => {
    expect(parsePortableDoc('')).toEqual({ ok: false, reason: 'bad-json' });
    expect(parsePortableDoc('null')).toEqual({ ok: false, reason: 'not-object' });
    expect(parsePortableDoc('{"version":"1"}')).toEqual({ ok: false, reason: 'missing-version' });
    expect(parsePortableDoc('{"version":2}')).toEqual({ ok: false, reason: 'unsupported-version' });
    expect(parsePortableDoc('{"version":1,"settings":[]}')).toEqual({ ok: false, reason: 'bad-settings' });
  });

  it('中性错误里不出现字段名 / 版本号 / 解析器原因', async () => {
    render(<SettingsTransferSection />);
    pickFile(portableFile({ version: 99 }));
    await waitFor(() => expect(screen.getByTestId('settings-portable-error')).toBeInTheDocument());
    const text = screen.getByTestId('settings-portable-error').textContent ?? '';
    for (const leak of ['99', 'version', 'schema', 'themeMode', 'unsupported']) {
      expect(text).not.toContain(leak);
    }
  });
});

/* ── d. 预览 ─────────────────────────────────────────── */

describe('T-476 ⓓ 预览：列出将变更项数，确认前不写入', () => {
  it('显示「将变更 N 项」并逐项列出，确认前保持原状', async () => {
    render(<SettingsTransferSection />);
    const before = portableSnapshot();
    const parsed = parsePortableDoc(portableFile());
    expect(parsed.ok).toBe(true);
    const expected = diffPortable(before, (parsed as { ok: true; doc: ReturnType<typeof buildPortableDoc> }).doc)
      .length;

    pickFile(portableFile());

    const count = await screen.findByTestId('settings-portable-change-count');
    expect(count.textContent).toBe('将变更 ' + expected + ' 项');
    expect(screen.getByTestId('settings-portable-change-themeMode').textContent).toContain('界面主题');
    expect(screen.getByTestId('settings-portable-change-themeMode').textContent).toContain('跟随系统 → 浅色');
    expect(screen.getByTestId('settings-portable-change-shortcuts:settings.open').textContent).toContain('Mod+, → Mod+J');
    // 确认之前一个字节都没写
    expect(portableSnapshot()).toEqual(before);
    expect(readSettingsBackup()).toBeNull();
  });

  it('与当前设置一致时说「没有需要变更的项」，确认键不可用', async () => {
    const doc = buildPortableDoc(useSettingsStore.getState(), readWebSearchMode(), 'x');
    render(<SettingsTransferSection />);
    pickFile(exportPortableJson(doc));
    const count = await screen.findByTestId('settings-portable-change-count');
    expect(count.textContent).toBe('与当前设置一致，没有需要变更的项');
    expect((screen.getByTestId('settings-portable-confirm') as HTMLButtonElement).disabled).toBe(true);
  });

  it('取消预览不会写入任何东西', async () => {
    render(<SettingsTransferSection />);
    const before = portableSnapshot();
    pickFile(portableFile());
    await screen.findByTestId('settings-portable-preview');
    fireEvent.click(screen.getByTestId('settings-portable-cancel'));
    expect(screen.queryByTestId('settings-portable-preview')).toBeNull();
    expect(portableSnapshot()).toEqual(before);
  });
});

/* ── e. 应用后真的生效 ───────────────────────────────── */

function ShortcutProbe({ onFire }: { onFire: () => void }) {
  useKeyboardShortcuts({ 'settings.open': () => onFire() }, '/settings');
  return null;
}

describe('T-476 ⓔ 应用后主题与改键真的生效（并按新组合真按一次）', () => {
  it('确认导入 ⇒ store / localStorage 都变，新组合触发一次、旧组合不再触发', async () => {
    let fired = 0;
    render(
      <>
        <SettingsTransferSection />
        <ShortcutProbe onFire={() => { fired += 1; }} />
      </>,
    );
    pickFile(portableFile());
    await screen.findByTestId('settings-portable-preview');
    fireEvent.click(screen.getByTestId('settings-portable-confirm'));

    await waitFor(() => expect(useSettingsStore.getState().themeMode).toBe('light'));
    const state = useSettingsStore.getState();
    expect(state.theme).toBe('light');
    expect(state.shortcutOverrides).toEqual({ 'settings.open': 'Mod+J' });
    expect(state.autoSaveInterval).toBe(3000);
    expect(state.autoAnalyzeUpTo).toBe(80);
    expect(state.featureModelMapping).toEqual({ cover_design: 'model-9' });
    expect(window.localStorage.getItem(WEB_SEARCH_STORAGE_KEY)).toBe('off');
    // 落盘：刷新后还在
    const persisted = JSON.parse(window.localStorage.getItem(SETTINGS_STORAGE_KEY) ?? '{}');
    expect(persisted?.state?.themeMode).toBe('light');
    expect(persisted?.state?.shortcutOverrides).toEqual({ 'settings.open': 'Mod+J' });

    // 真按一次键：Ctrl+J 命中；Ctrl+,（旧组合）不再命中
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', ctrlKey: true, bubbles: true }));
    });
    expect(fired).toBe(1);
    act(() => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: ',', ctrlKey: true, bubbles: true }));
    });
    expect(fired).toBe(1);
  });

  it('导入后提示「立即生效，无需重启」并说明密钥要重填', async () => {
    render(<SettingsTransferSection />);
    pickFile(portableFile());
    await screen.findByTestId('settings-portable-preview');
    fireEvent.click(screen.getByTestId('settings-portable-confirm'));
    await waitFor(() => expect(document.body.textContent).toContain('立即生效，无需重启'));
    expect(document.body.textContent).toContain('密钥需要重新填写');
  });
});

/* ── f. 撤销 ─────────────────────────────────────────── */

describe('T-476 ⓕ 撤销：导入后回得到导入前的状态（深相等）', () => {
  it('导入 ⇒ 撤销 ⇒ 与导入前深相等，备份被清掉', async () => {
    useSettingsStore.setState({
      themeMode: 'dark',
      theme: 'dark',
      shortcutOverrides: { 'palette.open': 'Mod+P' },
      editorFontFamily: '霞鹜文楷',
      autoSave: false,
      autoSaveInterval: 9000,
    });
    window.localStorage.setItem(WEB_SEARCH_STORAGE_KEY, 'on');
    const before = portableSnapshot();

    render(<SettingsTransferSection />);
    expect(screen.queryByTestId('settings-portable-undo')).toBeNull(); // 还没有备份

    pickFile(portableFile());
    await screen.findByTestId('settings-portable-preview');
    fireEvent.click(screen.getByTestId('settings-portable-confirm'));
    await waitFor(() => expect(useSettingsStore.getState().themeMode).toBe('light'));
    expect(readSettingsBackup()).not.toBeNull();
    await waitFor(() => expect(screen.getByTestId('settings-portable-undo').textContent).toContain(SETTINGS_PORTABLE_UNDO));
    // 备份是**写入之前**取的
    expect(readSettingsBackup()!.doc.settings.themeMode).toBe('dark');
    expect(readSettingsBackup()!.doc.shortcuts?.overrides).toEqual({ 'palette.open': 'Mod+P' });

    fireEvent.click(screen.getByTestId('settings-portable-undo'));
    await waitFor(() => expect(useSettingsStore.getState().themeMode).toBe('dark'));
    expect(portableSnapshot()).toEqual(before);
    expect(window.localStorage.getItem(WEB_SEARCH_STORAGE_KEY)).toBe('on');
    expect(readSettingsBackup()).toBeNull();
    expect(window.localStorage.getItem(SETTINGS_BACKUP_KEY)).toBeNull();
    await waitFor(() => expect(screen.queryByTestId('settings-portable-undo')).toBeNull());
  });

  it('备份跨会话留着：卸载再挂载（= 刷新页面）撤销入口仍在', async () => {
    const first = render(<SettingsTransferSection />);
    expect(screen.queryByTestId('settings-portable-undo')).toBeNull();

    pickFile(portableFile());
    await screen.findByTestId('settings-portable-preview');
    fireEvent.click(screen.getByTestId('settings-portable-confirm'));
    await waitFor(() => expect(readSettingsBackup()).not.toBeNull());

    first.unmount();
    render(<SettingsTransferSection />);
    await waitFor(() => expect(screen.getByTestId('settings-portable-undo')).toBeInTheDocument());
  });
});

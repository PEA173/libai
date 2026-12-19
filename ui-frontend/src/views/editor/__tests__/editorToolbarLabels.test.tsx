// @vitest-environment jsdom
/**
 * 工具栏标签可发现性分档（2026-12-19）：
 * 核心项 ≥600 带字、次要项 ≥1240 带字、外观 ≥980 显「外观」；
 * 「返回书架」箭头已删（回书架走顶部主页标签）；窄宽折叠项进工具菜单。
 * 宽度经 ResizeObserver 桩注入（工具栏实际宽度，非视口宽度）。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import EditorToolbar from '../EditorToolbar';

let mockWidth = 1330;
class ResizeObserverMock {
  cb: any;
  constructor(cb: any) { this.cb = cb; }
  observe() { this.cb([{ contentRect: { width: mockWidth } }]); }
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;

vi.mock('@/api/client', () => ({
  default: { get: vi.fn(async () => ({ data: [] })), post: vi.fn(async () => ({ code: 0 })) },
}));
vi.mock('@/api/creative', () => ({ runPersonaReview: vi.fn(async () => ({ report: '' })) }));
vi.mock('../PlatformPresetDropdown', () => ({
  PlatformPresetDropdown: () => <button aria-label="平台预设：未设置">平台未设</button>,
}));
vi.mock('../M2ControlDrawer', () => ({ default: () => null }));
vi.mock('../ExportModal', () => ({ default: () => null }));
vi.mock('../GuardPanel', () => ({ default: () => null }));
vi.mock('../components/EditorBottomDock', () => ({ default: () => null }));
vi.mock('../components/ContextLinkBar', () => ({ default: () => null }));
vi.mock('../components/ChapterPublishControls', () => ({
  default: ({ entryLabel }: any) => (
    <button aria-label="标记定稿">{entryLabel || '标记定稿'}</button>
  ),
}));
vi.mock('../components/EditorAppearancePopover', () => ({
  default: ({ showLabel }: any) => (
    <button aria-label="外观设置">{showLabel ? 'Aa 外观' : 'Aa'}</button>
  ),
}));
vi.mock('../../reader/ReadingArticle', () => ({ ReadingArticle: () => null }));

const theme = {
  border: '#ddd', toolbarBg: '#fff', textPrimary: '#111',
  textSecondary: '#555', textTertiary: '#999', accent: '#06c',
} as any;

function renderToolbar(width: number) {
  mockWidth = width;
  const chain = { focus: () => chain, undo: () => chain, redo: () => chain, toggleBold: () => chain, toggleItalic: () => chain, run: () => true };
  return render(
    <MemoryRouter>
      <EditorToolbar
        editor={{ chain: () => chain, getText: () => '', getHTML: () => '' }}
        theme={theme}
        isDark={false}
        novels={[{ id: 'n1', title: '测试书' }]}
        currentNovel={{ id: 'n1', title: '测试书' }}
        novelId="n1"
        chapterTitle="第一章"
        setChapterTitle={() => {}}
        currentChapterIndex={0}
        saveStatus="saved"
        handleSave={async () => {}}
        setPolicyPanelOpen={() => {}}
        setCurrentNovel={() => {}}
        addNovel={async () => null}
        loadChapters={async () => null}
        setSelectedChapter={() => {}}
        setLocalChapterId={() => {}}
        setSaveStatus={() => {}}
        onFormatOneClick={() => {}}
        onExtractEntities={() => {}}
        onOpenWorkbench={() => {}}
        onOpenWriteStream={() => {}}
        onOpenOutline={() => {}}
        onOpenInspiration={() => {}}
        onOpenSnapshots={() => {}}
        onOpenFindReplace={() => {}}
        onOpenThreeWays={() => {}}
        onOpenLedgerSettle={() => {}}
        contextEnabled
        setContextEnabled={() => {}}
        contextCharCount={2000}
        setContextCharCount={() => {}}
        contextChapterCount={null}
        setContextChapterCount={() => {}}
        chapterId="c1"
        onToggleZenMode={() => {}}
        isZenMode={false}
      />
    </MemoryRouter>,
  );
}

const btnText = (aria: string) => screen.getByLabelText(aria).textContent;

describe('EditorToolbar 标签分档', () => {
  beforeEach(() => { mockWidth = 1330; });

  it('宽档 1330（1600 视口）：常用动作全带字，无返回书架箭头', () => {
    renderToolbar(1330);
    expect(screen.queryByLabelText('返回书架')).toBeNull();
    expect(btnText('AI 续写')).toContain('AI续写');
    expect(btnText('大纲管理')).toContain('大纲');
    expect(btnText('上下文关联设置')).toContain('上下文');
    expect(btnText('抽取新设定')).toContain('抽取设定');
    expect(btnText('查找替换')).toContain('查找');
    expect(btnText('智能排版')).toContain('排版');
    expect(btnText('外观设置')).toContain('外观');
    expect(btnText('专注模式')).toContain('专注');
    expect(btnText('审稿')).toContain('审稿');
    expect(btnText('导出')).toContain('导出');
    expect(btnText('工具')).toContain('工具');
    expect(btnText('标记定稿')).toContain('标记定稿');
    // 通用图标保留纯图标 + aria
    expect(screen.getByLabelText('撤销')).toBeTruthy();
    expect(screen.getByLabelText('重做')).toBeTruthy();
    // 加粗/斜体 <1400 折进工具菜单
    expect(screen.queryByLabelText('加粗')).toBeNull();
  });

  it('中档 1010（1280 视口）：核心带字，次要纯图标但 aria 齐全', () => {
    renderToolbar(1010);
    expect(btnText('AI 续写')).toContain('AI续写');
    expect(btnText('大纲管理')).toContain('大纲');
    expect(btnText('审稿')).toContain('审稿');
    expect(btnText('导出')).toContain('导出');
    expect(btnText('工具')).toContain('工具');
    expect(btnText('外观设置')).toContain('外观');
    expect(btnText('标记定稿')).toBe('定稿');
    expect(btnText('上下文关联设置')).toBe('');
    expect(btnText('查找替换')).toBe('');
    expect(btnText('智能排版')).toBe('');
    expect(btnText('专注模式')).toBe('');
    expect(screen.queryByLabelText('返回书架')).toBeNull();
  });

  it('窄档 630（900 视口）：核心仍带字，折叠项不在工具栏直显', () => {
    renderToolbar(630);
    expect(btnText('AI 续写')).toContain('AI续写');
    expect(btnText('审稿')).toContain('审稿');
    expect(btnText('导出')).toContain('导出');
    expect(btnText('工具')).toContain('工具');
    expect(btnText('标记定稿')).toBe('定稿');
    expect(btnText('外观设置')).toBe('Aa');
    expect(screen.queryByLabelText('大纲管理')).toBeNull();
    expect(screen.queryByLabelText('查找替换')).toBeNull();
    expect(screen.queryByLabelText('撤销')).toBeNull();
    expect(screen.queryByLabelText('返回书架')).toBeNull();
  });

  it('下拉按钮悬停出 tooltip（审稿/导出/工具）', async () => {
    renderToolbar(1330);
    fireEvent.mouseOver(screen.getByLabelText('导出'));
    expect(await screen.findByText(/导出：全书打包/)).toBeTruthy();
    fireEvent.mouseOver(screen.getByLabelText('审稿'));
    expect(await screen.findByText(/审稿：全方位审稿/)).toBeTruthy();
  });

  it('超宽 1500：加粗/斜体回工具栏（纯图标 + aria）', () => {
    renderToolbar(1500);
    expect(screen.getByLabelText('加粗')).toBeTruthy();
    expect(screen.getByLabelText('斜体')).toBeTruthy();
  });
});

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
  unwrapData: (resp: any) => resp?.data?.data ?? resp?.data,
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
        onOpenInspiration={() => {}}
        onOpenSnapshots={() => {}}
        onOpenFindReplace={() => {}}
        onOpenMicroAesthetic={() => {}}
        onOpenPluginExtensions={() => {}}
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
    expect(screen.queryByLabelText('大纲管理')).toBeNull(); // 大纲入口只留左栏资料树一行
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
    // 加粗/斜体已下线（菜单合并线A，Ctrl+B/I 仍可用）
    expect(screen.queryByLabelText('加粗')).toBeNull();
    expect(screen.queryByLabelText('斜体')).toBeNull();
  });

  it('中档 1010（1280 视口）：核心带字，次要纯图标但 aria 齐全', () => {
    renderToolbar(1010);
    expect(btnText('AI 续写')).toContain('AI续写');
    expect(screen.queryByLabelText('大纲管理')).toBeNull(); // 大纲入口只留左栏资料树一行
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

  it('下拉按钮不叠 tooltip 黑框，说明在菜单项里（审稿/导出/工具）', async () => {
    // D线口径：下拉钮叠 Tooltip 会盖住菜单，已去掉；旧用例守的悬停文案过期。
    // 现在守：悬停不出黑框文案，点开菜单项自带说明。
    renderToolbar(1330);
    fireEvent.mouseOver(screen.getByLabelText('导出'));
    expect(screen.queryByText(/导出：全书打包/)).toBeNull();
    fireEvent.click(screen.getByLabelText('导出'));
    expect(await screen.findByText(/导出与投稿打包/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText('审稿'));
    expect(await screen.findByText(/AI 精读：剧情\/文笔\/人物/)).toBeTruthy();
  });

  it('超宽 1500：加粗/斜体仍不回工具栏（已下线）', () => {
    renderToolbar(1500);
    expect(screen.queryByLabelText('加粗')).toBeNull();
    expect(screen.queryByLabelText('斜体')).toBeNull();
  });

  it('工具菜单瘦身：下线项不在，保留项在，扩展工具入口常驻', async () => {
    renderToolbar(1330);
    fireEvent.click(screen.getByLabelText('工具'));
    expect(await screen.findByText('AI成文工作台')).toBeTruthy();
    expect(screen.getAllByText('素材箱').length).toBeGreaterThan(0);
    // 单一入口：细纲/状态账/时间线只留左栏资料树，工具菜单不再重复开门
    for (const moved of ['章节细纲拆解', '写完结算人物状态账', '人物伤势与物品状态', '时间线与世界观地图']) {
      expect(screen.queryByText(moved)).toBeNull();
    }
    expect(screen.getAllByText('章节快照').length).toBeGreaterThan(0);
    for (const gone of ['梗建议', '手机备忘同步', '推演后续剧情', '模拟角色互动', '划段给出 3 种改法', '检查剧情漏洞', '句段节奏调优']) {
      expect(screen.queryByText(gone)).toBeNull();
    }
    // 扩展工具入口常驻：没装插件也显示，点开明示去工坊制作
    expect(screen.getAllByText('扩展工具（微插件）').length).toBeGreaterThan(0);
    expect(screen.queryByText(/目录自动更新/)).toBeNull();
    expect(screen.queryByText(/格式（对齐/)).toBeNull();
  });

  it('审稿菜单并入检查剧情漏洞与句段节奏调优', async () => {
    renderToolbar(1330);
    fireEvent.click(screen.getByLabelText('审稿'));
    expect(await screen.findByText('全方位审稿')).toBeTruthy();
    expect(screen.getAllByText('去AI味与毒点质检').length).toBeGreaterThan(0);
    expect(screen.getAllByText('章节质量体检').length).toBeGreaterThan(0);
    expect(screen.getAllByText('检查剧情漏洞').length).toBeGreaterThan(0);
    expect(screen.getAllByText('句段节奏调优').length).toBeGreaterThan(0);
  });

  it('抽取设定悬停提示精简一两行（2026-12-21 截图：长提示压标题）', async () => {
    renderToolbar(1330);
    fireEvent.mouseOver(screen.getByLabelText('抽取新设定'));
    const tip = await screen.findByText('扫描本章，抽取新人物与世界观，确认后写入，可撤销', {}, { timeout: 3000 });
    expect(tip).toBeTruthy();
    expect(screen.queryByText(/设定库外的新人物/)).toBeNull();
  });
});

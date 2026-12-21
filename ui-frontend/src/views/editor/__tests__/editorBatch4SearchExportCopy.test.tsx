// @vitest-environment jsdom
/**
 * 第4批：搜索与小假成功（前端部分）
 * 2 快速导出不先保存 / 3 复制不等结果报已复制 / 4 平台列表失败菜单变空
 * 5 撤销没历史不置灰 / 6 书名下拉冷启动像没选书 / 7 章节≤5搜索框不显示
 * （1 搜索短词在后端 tests/test_novel_search_short_keyword.py）
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { App } from 'antd';
import { useState } from 'react';
import EditorToolbar from '../EditorToolbar';
import ExportModal from '../ExportModal';
import { PlatformPresetDropdown } from '../PlatformPresetDropdown';
import SidebarDirectory from '../SidebarDirectory';

let mockWidth = 1330;
class ResizeObserverMock {
  cb: any;
  constructor(cb: any) { this.cb = cb; }
  observe() { this.cb([{ contentRect: { width: mockWidth } }]); }
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
if (!window.matchMedia) {
  (window as any).matchMedia = () => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  });
}
Element.prototype.scrollIntoView = vi.fn();

const clientGet = vi.fn();
const preset = {
  presetId: 'fanqie_burst', name: '番茄爆款流', badge: '番茄', targetPlatform: 'fanqie',
  corePhilosophy: '快节奏', openingGoldenRule: '前三章立冲突', chapterPacingQuota: '每章一爽点',
  structureBlueprint: ['第1章冲突'], microRules: [], systemPromptFragment: '',
};
vi.mock('@/api/client', () => ({
  default: { get: (...a: any[]) => clientGet(...a), post: vi.fn(async () => ({ code: 0 })) },
  client: { get: (...a: any[]) => clientGet(...a), post: vi.fn(async () => ({ code: 0 })) },
  unwrapData: (resp: any) => resp?.data?.data ?? resp?.data,
}));
vi.mock('@/api/creative', () => ({
  runPersonaReview: vi.fn(async () => ({
    report: '审稿报告正文', overallScore: null, scoreStatus: 'none', scoreNote: '',
    truncated: false, reasoningStripped: false, fallback: false,
  })),
}));
vi.mock('../M2ControlDrawer', () => ({ default: () => null }));
vi.mock('../GuardPanel', () => ({ default: () => null }));
vi.mock('../components/EditorBottomDock', () => ({ default: () => null }));
vi.mock('../components/ContextLinkBar', () => ({ default: () => null }));
vi.mock('../components/ChapterPublishControls', () => ({
  default: () => <button aria-label="标记定稿">标记定稿</button>,
}));
vi.mock('../components/EditorAppearancePopover', () => ({
  default: () => <button aria-label="外观设置">Aa 外观</button>,
}));
vi.mock('../../reader/ReadingArticle', () => ({ ReadingArticle: () => null }));
vi.mock('../../../reader/api/client', () => ({
  fetchChapters: vi.fn(async () => []),
  fetchEntities: vi.fn(async () => []),
  fetchGraphData: vi.fn(async () => ({})),
  fetchNovel: vi.fn(async () => ({})),
}));
vi.mock('@/api/novel', () => ({
  novelApi: {
    listRecycleChapters: vi.fn(async () => []),
    restoreRecycleChapter: vi.fn(async () => {}),
    deleteRecycleChapter: vi.fn(async () => {}),
    emptyRecycleChapters: vi.fn(async () => 0),
  },
}));

const theme = {
  border: '#ddd', toolbarBg: '#fff', textPrimary: '#111',
  textSecondary: '#555', textTertiary: '#999', accent: '#06c',
} as any;

function makeEditor(canUndo: boolean, canRedo = false) {
  const chain: any = { focus: () => chain, undo: () => chain, redo: () => chain, run: () => true };
  return {
    chain: () => chain,
    can: () => ({ undo: () => canUndo, redo: () => canRedo }),
    on: vi.fn(), off: vi.fn(),
    getText: () => '正文', getHTML: () => '<p>正文</p>',
  };
}

function ToolbarHarness({ editor, initialSave = 'saved', handleSaveImpl, novels, currentNovel, novelTitle }: any) {
  const [saveStatus, setSaveStatus] = useState(initialSave);
  const handleSave = async () => {
    if (handleSaveImpl) return handleSaveImpl(setSaveStatus);
    setSaveStatus('saved');
  };
  return (
    <MemoryRouter>
      <EditorToolbar
        editor={editor} theme={theme} isDark={false}
        novels={novels ?? [{ id: 'n1', title: '测试书' }]}
        currentNovel={currentNovel === undefined ? { id: 'n1', title: '测试书' } : currentNovel}
        novelId="n1" novelTitle={novelTitle}
        chapterTitle="第一章" setChapterTitle={() => {}} currentChapterIndex={0}
        saveStatus={saveStatus} handleSave={handleSave}
        setPolicyPanelOpen={() => {}} setCurrentNovel={() => {}}
        addNovel={async () => null} loadChapters={async () => null}
        setSelectedChapter={() => {}} setLocalChapterId={() => {}} setSaveStatus={setSaveStatus}
        onFormatOneClick={() => {}} onOpenWorkbench={() => {}} onOpenWriteStream={() => {}}
        onOpenInspiration={() => {}} onOpenSnapshots={() => {}} onOpenFindReplace={() => {}} onOpenMicroAesthetic={() => {}} onOpenPluginExtensions={() => {}}
        chapterId="c1" onToggleZenMode={() => {}} isZenMode={false}
      />
    </MemoryRouter>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockWidth = 1330;
  clientGet.mockImplementation(async (url: string) => {
    if (url.includes('/platform-presets/active')) return { code: 0, data: null };
    if (url.includes('/platform-presets')) return { code: 0, data: { presets: [preset] } };
    if (url.includes('/plugins/')) return { code: 0, data: [] };
    if (url === '/novel/n1/chapters') {
      return { data: { chapters: [{ id: 'c1', title: '第一章', chapter_number: 1, content: '<p>最新正文</p>' }] } };
    }
    return { code: 0, data: [] };
  });
});

describe('5 撤销/重做没历史置灰', () => {
  it('没历史：撤销重做都 disabled', () => {
    render(<ToolbarHarness editor={makeEditor(false, false)} />);
    expect((screen.getByLabelText('撤销') as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByLabelText('重做') as HTMLButtonElement).disabled).toBe(true);
  });
  it('有历史：撤销可用', () => {
    render(<ToolbarHarness editor={makeEditor(true, false)} />);
    expect((screen.getByLabelText('撤销') as HTMLButtonElement).disabled).toBe(false);
  });
});

describe('6 书名下拉冷启动', () => {
  it('列表没回来但已知书名：显示书名，不像没选书', () => {
    render(<ToolbarHarness editor={makeEditor(false)} novels={[]} currentNovel={{ id: 'n1', title: '已知书名' }} />);
    expect(screen.getByText('已知书名')).toBeTruthy();
    expect(screen.queryByText('选择作品')).toBeNull();
  });
  it('书名也还不知道：明示加载中', () => {
    render(<ToolbarHarness editor={makeEditor(false)} novels={[]} currentNovel={null} />);
    expect(screen.getByText(/加载作品中/)).toBeTruthy();
    expect(screen.queryByText('选择作品')).toBeNull();
  });
});

describe('2 快速导出先保存', () => {
  it('保存失败：取消导出明示，不拉章节不下载', async () => {
    render(
      <ToolbarHarness
        editor={makeEditor(false)} initialSave="unsaved"
        handleSaveImpl={async () => { throw new Error('保存失败'); }}
      />,
    );
    fireEvent.click(screen.getByLabelText('导出'));
    fireEvent.click(await screen.findByText(/快速导出全书 TXT/));
    expect(await screen.findByText(/保存失败，已取消导出/)).toBeTruthy();
    expect(clientGet.mock.calls.some((c: any[]) => c[0] === '/novel/n1/chapters')).toBe(false);
  });
  it('保存成功后才导出', async () => {
    (URL as any).createObjectURL = vi.fn(() => 'blob:x');
    (URL as any).revokeObjectURL = vi.fn();
    const saveOrder: string[] = [];
    render(
      <ToolbarHarness
        editor={makeEditor(false)} initialSave="unsaved"
        handleSaveImpl={async (setSaveStatus: any) => { saveOrder.push('save'); setSaveStatus('saved'); }}
      />,
    );
    fireEvent.click(screen.getByLabelText('导出'));
    fireEvent.click(await screen.findByText(/快速导出全书 TXT/));
    expect(await screen.findByText(/全书 TXT 导出成功/)).toBeTruthy();
    expect(saveOrder).toEqual(['save']);
    expect(clientGet.mock.calls.some((c: any[]) => c[0] === '/novel/n1/chapters')).toBe(true);
  });
  it('导出弹窗：保存失败取消导出', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true, status: 200, json: async () => ({ code: 0, data: {} }),
    }));
    vi.stubGlobal('fetch', fetchMock);
    render(
      <App>
        <ExportModal
          open onClose={() => {}} novelId="n1" readerNovelId="bridge-n1"
          novelTitle="测试书" isDark={false} theme={theme}
          onBeforeExport={async () => { throw new Error('保存失败，已取消导出——直接导会导出旧版'); }}
        />
      </App>,
    );
    fireEvent.click(await screen.findByText('导出到本地目录'));
    expect(await screen.findByText(/保存失败，已取消导出/)).toBeTruthy();
    // 真导出都是 POST（打开弹窗时的 GET export-root/records 不算）
    const exportCalls = fetchMock.mock.calls.filter((c: any[]) => c[1]?.method === 'POST');
    expect(exportCalls.length).toBe(0);
    vi.unstubAllGlobals();
  });
});

describe('3 复制等真结果', () => {
  it('复制失败报失败，成功才报已复制', async () => {
    const writeText = vi.fn(async (): Promise<void> => { throw new Error('denied'); });
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    render(<ToolbarHarness editor={makeEditor(false)} />);
    fireEvent.click(screen.getByLabelText('审稿'));
    fireEvent.click(await screen.findByText('全方位审稿'));
    const copyBtn = await screen.findByText('复制报告');
    fireEvent.click(copyBtn);
    expect(await screen.findByText(/复制失败，请手动选中报告文本复制/)).toBeTruthy();
    expect(screen.queryByText('已复制完整审稿报告')).toBeNull();

    writeText.mockResolvedValue(undefined);
    fireEvent.click(copyBtn);
    expect(await screen.findByText('已复制完整审稿报告')).toBeTruthy();
  });
});

describe('4 平台列表加载失败', () => {
  it('菜单明示失败+重试，重试成功恢复', async () => {
    clientGet.mockImplementation(async () => { throw new Error('后端没起来'); });
    render(<PlatformPresetDropdown novelId="n1" />);
    const btn = await screen.findByText(/平台加载失败/);
    fireEvent.click(btn);
    const retry = await screen.findByText(/平台列表加载失败，点这里重试/);
    clientGet.mockImplementation(async (url: string) => {
      if (url.includes('/active')) return { code: 0, data: null };
      return { code: 0, data: { presets: [preset] } };
    });
    fireEvent.click(retry);
    expect(await screen.findByText(/平台未设 · 点选/)).toBeTruthy();
  });
});

describe('7 章节搜索框统一显示', () => {
  const dirTheme = {
    border: '#eee', activeBg: '#eef', accent: '#06c', textSecondary: '#666',
    textTertiary: '#999', hoverBg: '#f5f5f5', textPrimary: '#111',
  };
  it('只有3章也显示搜索框，搜不到明示', async () => {
    render(
      <App>
        <SidebarDirectory
          treeData={[
            { key: 'c1', title: '第1章 开头', rawTitle: '开头', wordCount: 100 },
            { key: 'c2', title: '第2章 中间', rawTitle: '中间', wordCount: 100 },
            { key: 'c3', title: '第3章 结尾', rawTitle: '结尾', wordCount: 100 },
          ]}
          chapterList={[]} selectedChapter="c1"
          onSelectChapter={() => {}} onAddChapter={() => {}}
          onDeleteChapter={() => {}} onRenameChapter={() => {}}
          theme={dirTheme}
        />
      </App>,
    );
    const input = screen.getByLabelText('搜索章节');
    expect(input).toBeTruthy();
    fireEvent.change(input, { target: { value: '不存在' } });
    expect(await screen.findByText(/没有匹配「不存在」的章节/)).toBeTruthy();
    await waitFor(() => expect(screen.queryByText('第1章 开头')).toBeNull());
  });
});

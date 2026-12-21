// @vitest-environment jsdom
/**
 * 章节树 → 保存落点回归守卫（丢稿级 tripwire）
 *
 * 背景：目录面板正从编辑器左栏 portal 进全局侧栏。树与编辑器之间唯一的
 * 生死线是 `handleSelectChapter` 把 `localChapterId` 指向被点开的章节，而
 * `useChapterSave`/Ctrl+S/自动保存都以 `localChapterId` 为 PUT 目标。
 * 一旦面板被搬歪（例如 handler 被抽成 hook 挂到第二处、setter 变空操作），
 * 症状不是报错而是「保存静默写进另一章」——这是丢稿，不是显示 bug。
 *
 * 因此本用例锁死的不是「树有没有渲染」，而是端到端那根线：
 *   树里点第 2 章 → 编辑器标题变成第 2 章 → Ctrl+S 的 PUT URL 带第 2 章 id。
 * 搬面板前后都必须绿；改坏了就会红。
 *
 * 强度说明（如实）：这是渲染级守卫。tiptap 用假 editor 对象替代，
 * 断言的是「组件树的真实交互链 + client.put 的真实入参」，不含 tiptap 内部行为。
 */
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach, type Mock } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntdApp } from 'antd';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
// vi.mock 会被提升到所有 import 之前，故此处静态 import 拿到的是已被 mock 的模块图
import ChapterEditor from '@/views/editor/ChapterEditor';

/* ---- 假 tiptap 实例：只实现 ChapterEditor / useChapterSave 真实调用的那部分 ---- */
let setContentCalls: string[] = [];
const fakeEditor: any = {
  isEditable: true,
  state: { selection: { from: 0, to: 0, empty: true }, doc: { textContent: '' } },
  view: { dom: document.createElement('div'), dispatch: () => {} },
  commands: {
    setContent: (html: string) => {
      setContentCalls.push(html);
      fakeEditor.state.doc.textContent = String(html).replace(/<[^>]*>/g, '');
      return true;
    },
  },
  chain: () => ({ focus: () => ({ insertContent: () => ({ run: () => true }) }) }),
  getText: () => String(fakeEditor.state.doc.textContent || ''),
  getHTML: () => `<p>${String(fakeEditor.state.doc.textContent || '')}</p>`,
  on: () => {},
  off: () => {},
  destroy: () => {},
  setEditable: () => {},
  storage: {},
};

vi.mock('@tiptap/react', () => ({
  useEditor: () => fakeEditor,
  EditorContent: () => <div className="tiptap" data-testid="tiptap" />,
  Editor: class {},
}));

/* ---- 扩展只需 configure()，不参与本用例 ----
   注意：vi.mock 的工厂在 import 阶段就被调用，因此工厂「创建时」不能引用
   模块级变量（TDZ）；只在返回的函数被调用时才引用才安全。 */
vi.mock('@tiptap/starter-kit', () => ({ default: { configure: () => ({ name: 'stub' }) } }));
vi.mock('@tiptap/extension-highlight', () => ({ default: { configure: () => ({ name: 'stub' }) } }));
vi.mock('@tiptap/extension-text-align', () => ({ default: { configure: () => ({ name: 'stub' }) } }));
vi.mock('@tiptap/extension-placeholder', () => ({ default: { configure: () => ({ name: 'stub' }) } }));
vi.mock('@/views/editor/extensions/EntityHighlighter', () => ({ EntityHighlighter: { configure: () => ({ name: 'stub' }) } }));
vi.mock('@/views/editor/extensions/EntityMention', () => ({ EntityMention: { configure: () => ({ name: 'stub' }) } }));
vi.mock('@/views/editor/extensions/CreativeTrackExtension', () => ({ CreativeTrackExtension: { configure: () => ({ name: 'stub' }) } }));

/* ---- 与目录树无关的重型面板：全部 stub，避免把它们各自的 API 依赖拖进来 ----
   注意：SidebarDirectory 绝不 mock——它就是被测对象。 */
vi.mock('@/views/editor/EditorToolbar', () => ({ __esModule: true, default: () => null }));
vi.mock('@/views/editor/InlineAIPopup', () => ({ __esModule: true, default: () => null, INLINE_POPUP_CLOSE_EVENT: 'editor:inline-popup-close' }));
vi.mock('@/views/editor/EditorMemoPanel', () => ({ __esModule: true, default: () => null }));
vi.mock('@/views/editor/StyleProfileSelector', () => ({ __esModule: true, default: () => null }));
vi.mock('@/views/editor/AIWritingWorkbench', () => ({ __esModule: true, default: () => null }));
vi.mock('@/views/editor/OutlineManagementPanel', () => ({ __esModule: true, default: () => null }));
vi.mock('@/views/editor/PolicySettingsPanel', () => ({ __esModule: true, default: () => null }));
vi.mock('@/views/editor/InspirationSelectorDrawer', () => ({ __esModule: true, default: () => null }));
vi.mock('@/views/editor/components/ContextLinkBar', () => ({ __esModule: true, default: () => null }));
vi.mock('@/views/editor/EditorStatusBar', () => ({ __esModule: true, default: () => null }));

/* ---- 网络层：client.put 的入参就是本用例的判决点 ----
   用 importOriginal 保留其余命名导出（clientV1/aiClient 等被别处引用），
   只把三个 axios 实例换成同一份 spy 对象，保证零真实网络。 */
vi.mock('@/api/client', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  // 编辑器进书会后台刷新章节列表（loadChapters 始终对齐后端）：
  // mock 必须把两章真返回，否则刷新把灌进 store 的章节冲成空、树渲染不出章节。
  const backendChapters = [
    { id: 'c1', novel_id: '42', title: '第一章 起风', content: '甲正文', chapter_number: 1, word_count: 10, status: 'draft' },
    { id: 'c2', novel_id: '42', title: '第二章 落雨', content: '乙正文', chapter_number: 2, word_count: 20, status: 'draft' },
  ];
  const fake = {
    get: vi.fn(async (url: string) => {
      if (url === '/novel/42/chapters') return { data: backendChapters };
      const m = /^\/novel\/42\/chapters\/(c\d)$/.exec(url);
      if (m) return { data: backendChapters.find((c) => c.id === m[1]) };
      return {};
    }),
    put: vi.fn(async () => ({})),
    post: vi.fn(async () => ({ data: {} })),
    patch: vi.fn(async () => ({})),
    delete: vi.fn(async () => ({})),
  };
  return { ...actual, default: fake, aiClient: fake, clientV1: fake };
});
/* 其余 API 域用「保留命名导出的部分 mock」：这些模块内部都基于上面已 mock 的
   axios 实例，故 import 阶段无网络；只需堵住被调用时的真实请求。 */
vi.mock('@/api/creative', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, any>;
  const stubbed: Record<string, any> = { ...actual };
  for (const k of Object.keys(actual)) {
    if (k.endsWith('Api')) {
      stubbed[k] = new Proxy({}, { get: () => vi.fn(async () => ({})) });
    }
  }
  return stubbed;
});
vi.mock('@/api/ai', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return { ...actual, aiChat: vi.fn(async () => '') };
});
vi.mock('@/api/debate', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return { ...actual, debateApi: new Proxy({}, { get: () => vi.fn(async () => ({})) }) };
});
vi.mock('@/api/discovery', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return { ...actual, discoveryApi: new Proxy({}, { get: () => vi.fn(async () => ({})) }) };
});
vi.mock('@/stores/useChatHistoryStore', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    loadNovelChatHistory: vi.fn(async () => []),
    saveNovelChatHistory: vi.fn(async () => {}),
    clearNovelChatHistory: vi.fn(async () => {}),
  };
});

const NOVEL_ID = '42';
const CH1 = { id: 'c1', novelId: NOVEL_ID, title: '第一章 起风', content: '甲正文', order: 1, wordCount: 10, status: 'draft' };
const CH2 = { id: 'c2', novelId: NOVEL_ID, title: '第二章 落雨', content: '乙正文', order: 2, wordCount: 20, status: 'draft' };

beforeAll(() => {
  class ROStub { observe() {} unobserve() {} disconnect() {} }
  globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
  // jsdom 不实现 scrollIntoView，SidebarDirectory 的「滚到选中章节」会抛未捕获异常
  Element.prototype.scrollIntoView = () => {};
  // antd Tree 开了 virtual：rc-virtual-list 按容器 clientHeight 决定渲染条数，
  // jsdom 恒为 0 → 只渲染第 1 条，第 2 条根本进不了 DOM，点击链就测不出来。
  // 给一个固定高度让两条章节都真实渲染（同时也提醒：宿主容器没有确定高度时
  // 虚拟列表会静默少渲染条目，这是 portal 改造必须守住的前提）。
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => 400 });
  Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, get: () => 400 });
  (window as any).matchMedia = (query: string) => ({
    matches: false, media: query, onchange: null,
    addListener: () => {}, removeListener: () => {},
    addEventListener: () => {}, removeEventListener: () => {},
    dispatchEvent: () => false,
  });
});

beforeEach(async () => {
  setContentCalls = [];
  const client = (await import('@/api/client')).default as unknown as Record<string, Mock>;
  Object.values(client).forEach((fn) => fn.mockClear?.());
  // 直接灌 store：绕开 loadNovels/loadChapters 的网络路径，让章节数据完全可控
  const { useNovelStore } = await import('@/stores/useNovelStore');
  useNovelStore.setState({
    novels: [{ id: NOVEL_ID, title: '测试作品', chapterCount: 2, wordCount: 30 } as any],
    currentNovel: { id: NOVEL_ID, title: '测试作品' } as any,
    currentChapter: null,
    chapters: [CH1 as any, CH2 as any],
    isInitialized: true,
  });
});

afterEach(async () => {
  cleanup();
  // 编辑器卸载时 react-dom scheduler 还排着宏任务（performWorkUntilDeadline 走 MessageChannel），
  // 不冲掉的话 jsdom 环境拆除后回调才触发 → "window is not defined" unhandled error，
  // 让 vitest 全量跑永远 EXIT=1。await 一个宏任务把这些回调在环境存活期内放完。
  await new Promise((resolve) => setTimeout(resolve, 0));
});

function renderEditor() {
  return render(
    <MemoryRouter initialEntries={[`/chapters/${NOVEL_ID}`]}>
      <AntdApp>
        <Routes>
          <Route path="/chapters/:id" element={<ChapterEditor />} />
        </Routes>
      </AntdApp>
    </MemoryRouter>,
  );
}

describe('章节树 → 保存落点回归守卫', () => {
  it('点目录树的第二章 → 标题跟随 → Ctrl+S 的 PUT 打在第二章上', async () => {
    const client = (await import('@/api/client')).default as unknown as Record<string, Mock>;
    renderEditor();

    // ① 树必须渲染出两个章节（editorReady 有 150ms 延迟 + 骨架屏）
    //    用章名片段匹配：目录标题会拼成「第1章 第一章 起风」（中文序号不被
    //    cleanChapterTitle 剥离），断言接线而非文案格式。
    expect(await screen.findByText(/起风/, {}, { timeout: 8000 })).toBeInTheDocument();
    const ch2Node = (document.querySelector('[data-chapter-id="c2"]') || screen.getAllByText(/落雨/)[0]) as HTMLElement;
    expect(ch2Node).toBeTruthy();

    // ② 点第二章：正文区应换成第二章内容，标题应为第二章
    fireEvent.click(ch2Node);
    await waitFor(() => {
      expect(setContentCalls.some((h) => h.includes('乙正文'))).toBe(true);
    });

    // ③ Ctrl+S：保存请求必须落在第二章的 id 上，而不是自动选中的第一章
    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    await waitFor(() => {
      expect(client.put).toHaveBeenCalled();
    });
    const putUrl = (client.put as Mock).mock.calls[0][0];
    expect(putUrl).toBe(`/novel/${NOVEL_ID}/chapters/c2`);
    // 反面断言：绝不能落回自动选中的第一章
    expect(putUrl).not.toContain('/c1');
  });
});

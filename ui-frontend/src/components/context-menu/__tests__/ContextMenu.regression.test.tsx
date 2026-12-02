// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, createEvent, fireEvent, render, renderHook, screen, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import { useContextMenuActions } from '../actions';
import { detectContextMenuTarget } from '../ContextDetector';
import { GlobalContextMenu, __setContextMenuActions } from '../GlobalContextMenu';
import { createDefaultMenuRegistry, MENU_ACTION_MAP } from '../MenuRegistry';
import type { ContextMenuActions } from '../MenuRegistry';

const actionNames = [
  'onCopy', 'onDeAI', 'onPolish', 'onContinue', 'onTranslate', 'onAskAI', 'onAskAIPrompt',
  'onCreateCharacter', 'onCreateForeshadow', 'onSaveImage', 'onAnalyzeImage',
  'onSetCover', 'onOpenLink', 'onCopyLink',
  'onOpenItem', 'onEditItem', 'onRenameItem', 'onDeleteItem', 'onDuplicateItem',
  'onRefresh', 'onBackToTop', 'onPageSettings', 'onActivateControl', 'onCopyControlLabel',
] as const;

function makeActions() {
  return Object.fromEntries(actionNames.map((name) => [name, vi.fn()])) as unknown as ContextMenuActions;
}

function detect(selector: string) {
  const target = document.querySelector(selector);
  if (!(target instanceof Element)) throw new Error(`Missing fixture: ${selector}`);
  const event = new MouseEvent('contextmenu', { bubbles: true, cancelable: true });
  target.dispatchEvent(event);
  return detectContextMenuTarget(event);
}

describe('右键菜单回归', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.spyOn(window, 'getSelection').mockReturnValue({ toString: () => '' } as Selection);
  });

  afterEach(() => {
    cleanup();
    __setContextMenuActions(null);
    vi.restoreAllMocks();
  });

  it('识别书架主区的作品卡片并携带作品 ID', () => {
    document.body.innerHTML = '<div data-novel-id="novel-1"><span>作品标题</span></div>';
    expect(detect('[data-novel-id] span')).toMatchObject({
      target: 'novel-card',
      itemId: 'novel-1',
      itemType: 'novel',
    });
  });

  it('识别当前资源管理器里的作品行，而不是误判为空白区域', () => {
    document.body.innerHTML =
      '<section class="ds-explorer-novels"><div class="ds-side-row-wrap" data-id="novel-42"><span>作品标题</span></div></section>';
    expect(detect('.ds-side-row-wrap span')).toMatchObject({
      target: 'novel-card',
      itemId: 'novel-42',
      itemType: 'novel',
    });
  });

  it('识别章节树标题上的章节 ID，输入框仍优先使用输入框菜单类别', () => {
    document.body.innerHTML =
      '<div class="vram-tree-title" data-chapter-id="chapter-7"><span>第一章</span><input aria-label="章节名" /></div>';
    expect(detect('.vram-tree-title span')).toMatchObject({
      target: 'chapter-card',
      itemId: 'chapter-7',
      itemType: 'chapter',
    });
    expect(detect('input')).toMatchObject({ target: 'input' });
  });

  it('其他区域右键时忽略浏览器保留的旧选区，不抢成文本菜单', () => {
    document.body.innerHTML =
      '<div data-novel-id="novel-1"><span>作品标题</span></div><p id="old-selection">先前选中的编辑器文字</p>';
    const oldSelectionNode = document.querySelector('#old-selection')!;
    vi.mocked(window.getSelection).mockReturnValue({
      toString: () => '先前选中的编辑器文字',
      rangeCount: 1,
      getRangeAt: () => ({
        intersectsNode: (node: Node) => node === oldSelectionNode || oldSelectionNode.contains(node),
      }),
    } as unknown as Selection);
    expect(detect('[data-novel-id] span')).toMatchObject({
      target: 'novel-card',
      itemId: 'novel-1',
      itemType: 'novel',
    });
  });

  it('右键实际选区仍显示文本菜单', () => {
    document.body.innerHTML = '<p id="selected-text">需要润色的文本</p>';
    const selectedNode = document.querySelector('#selected-text')!;
    vi.mocked(window.getSelection).mockReturnValue({
      toString: () => '需要润色的文本',
      rangeCount: 1,
      getRangeAt: () => ({
        intersectsNode: (node: Node) => node === selectedNode || selectedNode.contains(node),
      }),
    } as unknown as Selection);
    expect(detect('#selected-text')).toMatchObject({
      target: 'text-selection',
      selectedText: '需要润色的文本',
    });
  });

  it('富文本编辑器中选中的正文可以使用自定义创作菜单', () => {
    document.body.innerHTML =
      '<div contenteditable="true"><p id="editor-selection">编辑器选中的正文</p></div>';
    const selectedNode = document.querySelector('#editor-selection')!;
    vi.mocked(window.getSelection).mockReturnValue({
      toString: () => '编辑器选中的正文',
      rangeCount: 1,
      getRangeAt: () => ({
        intersectsNode: (node: Node) => node === selectedNode || selectedNode.contains(node),
      }),
    } as unknown as Selection);
    expect(detect('#editor-selection')).toMatchObject({
      target: 'text-selection',
      selectedText: '编辑器选中的正文',
    });
  });

  it('富文本编辑器没有选区时保留原生浏览器编辑菜单', () => {
    document.body.innerHTML = '<div contenteditable="true"><p id="editor-empty-selection">未选中正文</p></div>';
    expect(detect('#editor-empty-selection')).toMatchObject({ target: 'input' });
  });

  it('孵化列表等通用侧栏行可进入内容菜单，但绝不误识别为作品卡片', () => {
    document.body.innerHTML = '<div class="ds-side-row-wrap" data-id="project-1"><span>孵化项目</span></div>';
    const detected = detect('.ds-side-row-wrap span');
    expect(detected.target).toBe('content-block');
    expect(detected).not.toHaveProperty('itemType', 'novel');
  });

  it('右键真实作品行显示作品菜单，打开动作拿到正确 ID', async () => {
    const actions = makeActions();
    __setContextMenuActions(actions);
    render(
      <MemoryRouter>
        <div className="ds-explorer-novels">
          <div className="ds-side-row-wrap" data-id="novel-42"><span>作品标题</span></div>
        </div>
        <GlobalContextMenu actions={actions} />
      </MemoryRouter>,
    );

    fireEvent.contextMenu(screen.getByText('作品标题'), { button: 2, clientX: 40, clientY: 50 });
    const openItem = await screen.findByRole('menuitem', { name: '打开作品' });
    expect(screen.getByRole('menuitem', { name: '重命名作品' })).toBeTruthy();
    fireEvent.click(openItem);
    expect(actions.onOpenItem).toHaveBeenCalledWith('novel-42', 'novel');
  });

  it('输入框右键保留浏览器原生菜单，不展示无效的自定义粘贴菜单', () => {
    const actions = makeActions();
    __setContextMenuActions(actions);
    render(
      <MemoryRouter>
        <>
          <input aria-label="输入内容" />
          <GlobalContextMenu actions={actions} />
        </>
      </MemoryRouter>,
    );

    const input = screen.getByRole('textbox', { name: '输入内容' });
    const event = createEvent.contextMenu(input, { bubbles: true, cancelable: true, button: 2 });
    fireEvent(input, event);
    expect(event.defaultPrevented).toBe(false);
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('AI 对话 textarea 右键不冒泡到全局自定义菜单且不禁用浏览器原生菜单', () => {
    const actions = makeActions();
    __setContextMenuActions(actions);
    render(
      <MemoryRouter>
        <>
          <textarea
            aria-label="AI 对话输入框"
            onContextMenu={(event) => event.stopPropagation()}
          />
          <GlobalContextMenu actions={actions} />
        </>
      </MemoryRouter>,
    );

    const textarea = screen.getByRole('textbox', { name: 'AI 对话输入框' });
    const event = createEvent.contextMenu(textarea, { bubbles: true, cancelable: true, button: 2 });
    fireEvent(textarea, event);
    expect(event.defaultPrevented).toBe(false);
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('创作类右键动作走现有全局助手预填事件，不再发给无订阅者的自定义事件', () => {
    const received: string[] = [];
    const onPrefill = (event: Event) => {
      received.push(String((event as CustomEvent<{ text?: string }>).detail?.text ?? ''));
    };
    window.addEventListener('ai-assistant-prefill', onPrefill);
    const wrapper = ({ children }: { children: ReactNode }) => <MemoryRouter>{children}</MemoryRouter>;
    const { result, unmount } = renderHook(() => useContextMenuActions(), { wrapper });
    try {
      act(() => result.current.onPolish('需要润色的正文'));
      expect(received).toHaveLength(1);
      expect(received[0]).toContain('需要润色的正文');
    } finally {
      unmount();
      window.removeEventListener('ai-assistant-prefill', onPrefill);
    }
  });

  it('普通按钮不再误判为页面空白，且保留控件标签/禁用状态', () => {
    document.body.innerHTML = '<button aria-label="刷新 MCP 服务器" disabled><span>刷新</span></button>';
    expect(detect('button span')).toMatchObject({
      target: 'interactive-control',
      controlLabel: '刷新 MCP 服务器',
      controlDisabled: true,
    });
  });

  it('控制台这种非 button 的 cursor:pointer 元素也能识别为可执行控件', () => {
    document.body.innerHTML = '<span title="切换工作台底层控制台" style="cursor:pointer"><span>控制台</span></span>';
    expect(detect('span span')).toMatchObject({
      target: 'interactive-control',
      controlLabel: '切换工作台底层控制台',
    });
  });

  it('ARIA 复合控件（switch/combobox/treeitem）进入交互控件菜单', () => {
    document.body.innerHTML = '<div role="switch" aria-label="允许终端" tabindex="0">启用终端</div>';
    expect(detect('[role="switch"]')).toMatchObject({
      target: 'interactive-control',
      controlLabel: '允许终端',
    });
  });

  it('可点击的作品卡片根节点仍优先使用作品领域菜单', () => {
    document.body.innerHTML = '<div data-novel-id="novel-cursor" style="cursor:pointer"><span>作品标题</span><button aria-label="更多作品操作">更多</button></div>';
    expect(detect('[data-novel-id] span')).toMatchObject({
      target: 'novel-card',
      itemId: 'novel-cursor',
    });
    expect(detect('[aria-label="更多作品操作"]')).toMatchObject({
      target: 'interactive-control',
      controlLabel: '更多作品操作',
    });
  });

  it('静态内容块携带可复制和交给 AI 的内容快照', () => {
    document.body.innerHTML = '<article><p id="mcp-status">服务器当前未连接</p></article>';
    expect(detect('#mcp-status')).toMatchObject({
      target: 'content-block',
      contextText: '服务器当前未连接',
    });
  });

  it('本地组件已 preventDefault 时全局菜单不再叠加第二层', () => {
    const actions = makeActions();
    __setContextMenuActions(actions);
    render(
      <MemoryRouter>
        <>
          <button onContextMenu={(event) => event.preventDefault()}>已有专属菜单的按钮</button>
          <GlobalContextMenu actions={actions} />
        </>
      </MemoryRouter>,
    );
    fireEvent.contextMenu(screen.getByText('已有专属菜单的按钮'), {
      bubbles: true,
      cancelable: true,
      button: 2,
    });
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('菜单注册表中每个动作 ID 都有唯一执行映射；输入控件不提供空操作菜单', () => {
    const registry = createDefaultMenuRegistry();
    for (const items of Object.values(registry)) {
      for (const item of items) {
        expect(MENU_ACTION_MAP, '缺少动作映射: ' + item.id).toHaveProperty(item.id);
      }
    }
    expect(registry.input).toEqual([]);
  });

  it('完整 AI 提示词经既有预填事件原样传递，不会再次包装成选中文本', () => {
    const received: string[] = [];
    const onPrefill = (event: Event) => {
      received.push(String((event as CustomEvent<{ text?: string }>).detail?.text ?? ''));
    };
    window.addEventListener('ai-assistant-prefill', onPrefill);
    const wrapper = ({ children }: { children: ReactNode }) => <MemoryRouter>{children}</MemoryRouter>;
    const { result, unmount } = renderHook(() => useContextMenuActions(), { wrapper });
    const prompt = '请总结当前控件的用途。' + String.fromCharCode(10, 10) + '服务器状态：未连接';
    try {
      act(() => result.current.onAskAIPrompt(prompt));
      expect(received).toEqual([prompt]);
    } finally {
      unmount();
      window.removeEventListener('ai-assistant-prefill', onPrefill);
    }
  });
});

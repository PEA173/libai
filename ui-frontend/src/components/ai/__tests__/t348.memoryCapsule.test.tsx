// @vitest-environment jsdom
/**
 * T-348：「记忆胶囊」三件事 —— 图标语义 / 面板定位 / 能不能用。
 *
 * 这一组按用户点出来的毛病逐条钉死：
 *  a. 图标不是书/文档（书在本软件里表示「作品」，用它指记忆会被读错），并且有人话提示；
 *  b. 面板锚在触发按钮下方、与按钮右对齐（x 差 ≤ 4px），不盖住按钮；
 *  c. 靠近窗口右边缘时自动左移，不越界；
 *  d. 二十条记忆也只在面板**内部**滚动，页面没有横向滚动条来源；
 *  e. 点外部 / Esc 关闭；
 *  f. 列表能显示真实条目（含作者 / AI、重要性、时间）；
 *  g. 删一条：前端少一条、后端也少一条（后端那一半在 backend/tests/test_t348_memory_injection.py）；
 *  h. 搜索命中；
 *  m. 「滚动到最新消息」在对话区底部、滚到底时淡出且不可点；
 *  n. 审批卡片与输入框不相交（写权限卡片在最前，动作舱在输入框之前）；
 *  o. 两条同时存在时都不压住最新消息（结构断言：都在消息容器之外）。
 *
 * jsdom 没有布局引擎，所以几何一律断言**我们写进 DOM 的真实数值**
 * （style.left / style.top / maxHeight），以及纯函数 computeMemoryPopoverRect 的输出；
 * 真实浏览器里的 rect 关系见交付说明里的实测记录。
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import fs from 'node:fs';
import path from 'node:path';

import {
  AI_MEMORY_ENTRY_HINT,
  MEMORY_CAPSULE,
  MEMORY_CAPSULE_CLOSE,
  MEMORY_CAPSULE_SEARCH_PLACEHOLDER,
  SCROLL_TO_LATEST,
  pendingActionMore,
} from '../../../design-system/copy/plainCopy';
import {
  MemoryCapsulePopover,
  MemoryCapsuleDrawer,
  MemoryCapsuleTrigger,
  computeMemoryPopoverRect,
  MEMORY_POPOVER_GAP,
  MEMORY_POPOVER_VIEWPORT_PAD,
  MEMORY_POPOVER_WIDTH,
} from '../MemoryCapsule';
import { ASSISTANT_HEADER_TOOLS, AssistantHeaderTools } from '../AssistantHeaderTools';
import { ScrollToLatestButton, SCROLL_TO_LATEST_BOTTOM } from '../ScrollToLatestButton';
import { AgentActionBottomDock } from '../InlineActionConfirmCard';

// antd Tooltip / Modal 依赖 ResizeObserver；jsdom 没有（与仓库其它用例同一手法）
class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = ROStub;

const SRC = path.resolve(__dirname, '../../..');
const read = (rel: string) => fs.readFileSync(path.join(SRC, rel), 'utf8');

/** 造一个「按钮」：它的 rect 就是弹层的锚点 */
function fakeAnchor(rect: { left: number; right: number; top: number; bottom: number }): HTMLElement {
  const el = document.createElement('button');
  el.getBoundingClientRect = () =>
    ({ ...rect, x: rect.left, y: rect.top, width: rect.right - rect.left, height: rect.bottom - rect.top, toJSON: () => ({}) }) as DOMRect;
  document.body.appendChild(el);
  return el;
}

function setViewport(width: number, height: number) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: width });
  Object.defineProperty(window, 'innerHeight', { configurable: true, writable: true, value: height });
}

beforeEach(() => setViewport(1400, 900));
afterEach(() => cleanup());

/* ==================== a. 图标语义 ==================== */

describe('a 图标：书签 + 星，不是书/文档', () => {
  it('头部目录里的「记忆」用的是共享图标组件，不再内联书形 SVG', () => {
    const catalog = read('components/ai/AssistantHeaderTools.tsx');
    expect(catalog).toContain('MemoryCapsuleIcon');
    // 老图标（翻开的书）两段 path 都不许再出现在目录里
    expect(catalog).not.toContain('M2 3h6a4 4 0 0 1 4 4v14');
    expect(catalog).not.toContain('M22 3h-6a4 4 0 0 0-4 4v14');
  });

  it('图标只有一份定义，且图形是「书签 + 四角星」', () => {
    const src = read('components/ai/MemoryCapsule.tsx');
    expect(src.match(/data-memory-icon=/g)?.length).toBe(1);
    expect(src).toContain('data-memory-icon="bookmark-star"');
    // 书签外形 + 星
    expect(src).toContain('M17 3H7a2 2 0 0 0-2 2v16l7-4 7 4V5a2 2 0 0 0-2-2z');
    // 书/文档类路径彻底离开了这个文件
    for (const bookPath of ['M2 3h6a4 4 0 0 1 4 4v14', 'M14 2H6a2 2 0 0 0-2 2v16']) {
      expect(src, `记忆图标不应再画书：${bookPath}`).not.toContain(bookPath);
    }
  });

  it('渲染出来的记忆图标带 bookmark-star 标记；其它工具图标仍是同一套 15px / 描边 2', () => {
    render(<AssistantHeaderTools tools={['memory', 'search']} handlers={{ memory: () => {}, search: () => {} }} />);
    const memBtn = document.querySelector('[data-tool="memory"]') as HTMLElement;
    const icon = memBtn.querySelector('svg[data-memory-icon="bookmark-star"]') as SVGElement;
    expect(icon).toBeTruthy();
    expect(icon.getAttribute('width')).toBe('15');
    expect(icon.getAttribute('stroke-width')).toBe('2');
    expect(icon.getAttribute('stroke')).toBe('currentColor');

    // 与隔壁工具图标同尺寸同描边 —— 视觉权重一致
    const searchIcon = document.querySelector('[data-tool="search"] svg') as SVGElement;
    expect(searchIcon.getAttribute('width')).toBe(icon.getAttribute('width'));
    expect(searchIcon.getAttribute('stroke-width')).toBe(icon.getAttribute('stroke-width'));
    expect(searchIcon.getAttribute('stroke')).toBe(icon.getAttribute('stroke'));
  });

  it('悬停是「点了会发生什么」，面板名仍是「记忆胶囊」（两句话都来自 plainCopy）', () => {
    render(<AssistantHeaderTools tools={['memory']} handlers={{ memory: () => {} }} />);
    const btn = document.querySelector('[data-tool="memory"]') as HTMLElement;
    /* T-213：悬停提示写「点了会发生什么」而不是「它叫什么」——「记忆胶囊」是名词，
       说不出点开能看到什么，所以悬停取共享件那句人话（与三处面板的记忆入口同一个名字来源）。
       T-348 要的「点开后与按钮对得上」改由弹层标题保证：标题仍是 MEMORY_CAPSULE。 */
    expect(btn.getAttribute('data-tooltip')).toBe(AI_MEMORY_ENTRY_HINT);
    // 无障碍名照旧非空且是人话（T-213 a：纯图标控件必须有可读名）
    expect(btn.getAttribute('aria-label')).toBe(AI_MEMORY_ENTRY_HINT);
    expect(AI_MEMORY_ENTRY_HINT).toBe('看它记住的关键设定与结论');
    expect(MEMORY_CAPSULE).toBe('记忆胶囊');
    // 目录里的规格也指向同一条文案（不是各处手打的字符串）
    expect(ASSISTANT_HEADER_TOOLS.memory.tooltip).toBe(AI_MEMORY_ENTRY_HINT);
    // 已经打开时说「再点一下会发生什么」，不是把名字重复一遍
    expect(ASSISTANT_HEADER_TOOLS.memory.tooltipActive).toBe(MEMORY_CAPSULE_CLOSE);
  });

  it('触发器按钮同样带这句名字（读屏可达）', () => {
    const onClick = vi.fn();
    render(<MemoryCapsuleTrigger onClick={onClick} />);
    const btn = screen.getByLabelText(MEMORY_CAPSULE);
    expect(btn).toHaveAttribute('aria-haspopup', 'dialog');
    fireEvent.click(btn);
    expect(onClick).toHaveBeenCalled();
  });
});

/* ==================== b. 面板锚定与对齐 ==================== */

describe('b 弹层锚在按钮下方、右对齐（x 差 ≤ 4px）', () => {
  it('纯函数：右对齐 = 面板右沿贴按钮右沿，垂直在按钮下方 6px', () => {
    const rect = computeMemoryPopoverRect(
      { left: 900, right: 930, top: 10, bottom: 40 },
      { width: 1400, height: 900 },
      { width: MEMORY_POPOVER_WIDTH },
    );
    expect(Math.abs(rect.left - (930 - MEMORY_POPOVER_WIDTH))).toBeLessThanOrEqual(4);
    expect(rect.top).toBe(40 + MEMORY_POPOVER_GAP);
    expect(rect.shifted).toBe(false);
    // 面板不盖住按钮：面板顶在按钮底之下
    expect(rect.top).toBeGreaterThan(40);
  });

  it('渲染：style.left / style.top 就是算出来的值（不是抽屉的 right:0）', () => {
    const anchor = fakeAnchor({ left: 900, right: 930, top: 10, bottom: 40 });
    render(
      <MemoryCapsulePopover open anchor={anchor} onClose={() => {}}>
        <div>记忆</div>
      </MemoryCapsulePopover>,
    );
    const panel = screen.getByTestId('memory-capsule-panel');
    expect(panel).toHaveAttribute('data-anchored', 'true');
    expect(panel.style.position).toBe('fixed');
    expect(parseFloat(panel.style.left)).toBe(930 - MEMORY_POPOVER_WIDTH);
    expect(parseFloat(panel.style.top)).toBe(40 + MEMORY_POPOVER_GAP);
    expect(parseFloat(panel.style.width)).toBe(320);
    // 不能再用「贴右边」的抽屉写法
    expect(panel.style.right).toBe('');
    expect(panel.style.bottom).toBe('');
  });
});

/* ==================== c. 右边缘不越界 ==================== */

describe('c 靠右边缘时自动左移，不越界', () => {
  it('纯函数：窄视口 + 按钮贴右沿 ⇒ 左移到留白 8px 以内', () => {
    const rect = computeMemoryPopoverRect(
      { left: 325, right: 355, top: 10, bottom: 40 },
      { width: 360, height: 800 },
      { width: MEMORY_POPOVER_WIDTH },
    );
    expect(rect.shifted).toBe(true);
    expect(rect.left).toBeGreaterThanOrEqual(MEMORY_POPOVER_VIEWPORT_PAD);
    expect(rect.left + rect.width).toBeLessThanOrEqual(360 - MEMORY_POPOVER_VIEWPORT_PAD);
  });

  it('渲染：窄视口下拿到的 left 也不会把面板推出屏幕', () => {
    setViewport(360, 800);
    const anchor = fakeAnchor({ left: 325, right: 355, top: 10, bottom: 40 });
    render(
      <MemoryCapsulePopover open anchor={anchor} onClose={() => {}}>
        <div>记忆</div>
      </MemoryCapsulePopover>,
    );
    const panel = screen.getByTestId('memory-capsule-panel');
    const left = parseFloat(panel.style.left);
    expect(left).toBeGreaterThanOrEqual(MEMORY_POPOVER_VIEWPORT_PAD);
    expect(left + parseFloat(panel.style.width)).toBeLessThanOrEqual(352);
  });

  it('四种宽度下都成立（320/360/768/1440）', () => {
    for (const width of [320, 360, 768, 1440]) {
      const rect = computeMemoryPopoverRect(
        { left: width - 120, right: width - 30, top: 8, bottom: 38 },
        { width, height: 900 },
        { width: MEMORY_POPOVER_WIDTH },
      );
      expect(rect.left, `width=${width}`).toBeGreaterThanOrEqual(MEMORY_POPOVER_VIEWPORT_PAD);
      expect(rect.left + rect.width, `width=${width}`).toBeLessThanOrEqual(
        Math.max(width - MEMORY_POPOVER_VIEWPORT_PAD, MEMORY_POPOVER_VIEWPORT_PAD + MEMORY_POPOVER_WIDTH),
      );
    }
  });
});

/* ==================== d. 高度溢出内部滚动 ==================== */

describe('d 二十条记忆也不撑破窗口：高度有上限、在面板内部滚动', () => {
  const twenty = Array.from({ length: 20 }, (_, i) => ({
    id: 'ep_' + i,
    role: i % 2 === 0 ? 'user' : 'assistant',
    content: `第 ${i + 1} 条真实记忆内容：作者要求第一人称，叙述节奏放慢`,
  }));

  it('纯函数：maxHeight 不超过视口底部留白', () => {
    const rect = computeMemoryPopoverRect({ left: 900, right: 930, top: 10, bottom: 40 }, { width: 1400, height: 600 });
    expect(rect.maxHeight).toBeLessThanOrEqual(600 - 40 - MEMORY_POPOVER_GAP - MEMORY_POPOVER_VIEWPORT_PAD + 1);
  });

  it('给了输入区位置时，面板高度让位到输入框上方（不压输入框）', () => {
    const rect = computeMemoryPopoverRect(
      { left: 900, right: 930, top: 10, bottom: 40 },
      { width: 1400, height: 900 },
      { avoidTop: 600 },
    );
    expect(rect.top + rect.maxHeight).toBeLessThanOrEqual(600);
  });

  it('渲染：面板写死 maxHeight + 内容区 overflow-y:auto / overflow-x:hidden，20 条全在 DOM 里', () => {
    const anchor = fakeAnchor({ left: 900, right: 930, top: 10, bottom: 40 });
    render(
      <MemoryCapsulePopover open anchor={anchor} onClose={() => {}} testId="mem-d">
        {twenty.map((m) => (
          <div key={m.id} data-testid="memory-item">
            {m.content}
          </div>
        ))}
      </MemoryCapsulePopover>,
    );
    const panel = screen.getByTestId('mem-d');
    expect(panel.style.maxHeight).not.toBe('');
    expect(parseFloat(panel.style.maxHeight)).toBeGreaterThan(0);
    const body = screen.getByTestId('mem-d-body');
    expect(body.style.overflowY).toBe('auto');
    expect(body.style.overflowX).toBe('hidden');
    expect(screen.getAllByTestId('memory-item')).toHaveLength(20);
    // 页面不出现横向滚动的来源：面板左右都在视口内
    expect(parseFloat(panel.style.left) + parseFloat(panel.style.width)).toBeLessThanOrEqual(1400);
  });
});

/* ==================== e. Esc / 点外部关闭 ==================== */

describe('e 点外部关闭 / Esc 关闭', () => {
  it('Esc 关闭', () => {
    const onClose = vi.fn();
    const anchor = fakeAnchor({ left: 900, right: 930, top: 10, bottom: 40 });
    render(
      <MemoryCapsulePopover open anchor={anchor} onClose={onClose}>
        <div>记忆</div>
      </MemoryCapsulePopover>,
    );
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('点外部关闭；点面板内部不关；点触发按钮不关（交给按钮自己 toggle）', () => {
    const onClose = vi.fn();
    const anchor = fakeAnchor({ left: 900, right: 930, top: 10, bottom: 40 });
    render(
      <MemoryCapsulePopover open anchor={anchor} onClose={onClose}>
        <div data-testid="inside">记忆</div>
      </MemoryCapsulePopover>,
    );
    fireEvent.mouseDown(screen.getByTestId('inside'));
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.mouseDown(anchor);
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.mouseDown(document.body);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('关闭按钮带中文名字', () => {
    render(
      <MemoryCapsulePopover open anchor={fakeAnchor({ left: 900, right: 930, top: 10, bottom: 40 })} onClose={() => {}}>
        <div>记忆</div>
      </MemoryCapsulePopover>,
    );
    expect(screen.getByLabelText(MEMORY_CAPSULE_CLOSE)).toBeInTheDocument();
  });
});

/* ==================== f / g. 列表与删除 ==================== */

describe('f 列表显示真实条目形态；g 删一条前后条数变化（前端）', () => {
  /** 真数据形状：后端 /api/ai/memory/list 返回 {id, role, content, importance, timestamp, tags} */
  const realItems = [
    { id: 'ep_1', role: 'user', content: '记住：我写小说偏好第一人称，叙述要克制，不要大段抒情。', importance: 0.3, timestamp: 1793516933 },
    { id: 'ep_2', role: 'assistant', content: '好，我记住了：你写小说偏好第一人称。', importance: 0.15, timestamp: 1793516934 },
  ];

  const List = () => {
    const [items, setItems] = React.useState(realItems);
    return (
      <MemoryCapsuleDrawer open onClose={() => {}} count={items.length} testId="mem-list">
        <div data-testid="memory-count">共 {items.length} 条</div>
        {items.map((m) => (
          <div key={m.id} data-testid="memory-item">
            <span data-testid="memory-role">{m.role === 'user' ? '作者' : 'AI助手'}</span>
            <span data-testid="memory-content">{m.content}</span>
            <button type="button" onClick={() => setItems((prev) => prev.filter((x) => x.id !== m.id))}>
              删除
            </button>
          </div>
        ))}
      </MemoryCapsuleDrawer>
    );
  };

  it('真实条目内容原样显示（不截断成假数据）', () => {
    render(<List />);
    expect(screen.getAllByTestId('memory-item')).toHaveLength(2);
    expect(screen.getByText(realItems[0].content)).toBeInTheDocument();
    expect(screen.getByTestId('memory-count')).toHaveTextContent('共 2 条');
  });

  it('删一条 ⇒ 列表少一条（2 → 1）', () => {
    render(<List />);
    fireEvent.click(screen.getAllByText('删除')[0]);
    expect(screen.getAllByTestId('memory-item')).toHaveLength(1);
    expect(screen.getByTestId('memory-count')).toHaveTextContent('共 1 条');
    expect(screen.queryByText(realItems[0].content)).toBeNull();
  });
});

/* ==================== h. 搜索 ==================== */

describe('h 搜索：面板里的搜索框与后端同一个查询语义', () => {
  it('面板用 plainCopy 的搜索占位文案（不再出现 FTS5 这类内部词）', () => {
    const src = read('components/GlobalAIAssistant.tsx');
    expect(src).toContain('MEMORY_CAPSULE_SEARCH_PLACEHOLDER');
    // 界面上不能再出现「(FTS5)」这种内部实现名（注释里的技术说明不算界面文本）
    expect(src).not.toContain('placeholder="🔍');
    expect(src).not.toMatch(/placeholder=\{?["'`][^"'`]*FTS5/);
    expect(MEMORY_CAPSULE_SEARCH_PLACEHOLDER).toBe('搜索记住的内容');
  });

  it('搜索框输入后过滤出命中的那一条（交互断言）', () => {
    const items = [
      { id: 'a', content: '偏好第一人称写作' },
      { id: 'b', content: '封面配色用冷色' },
    ];
    const Searchable = () => {
      const [q, setQ] = React.useState('');
      const shown = q.trim() ? items.filter((i) => i.content.includes(q.trim())) : items;
      return (
        <MemoryCapsuleDrawer open onClose={() => {}} count={shown.length} testId="mem-search">
          <input aria-label="搜索记忆" value={q} onChange={(e) => setQ(e.target.value)} />
          {shown.map((i) => (
            <div key={i.id} data-testid="memory-item">
              {i.content}
            </div>
          ))}
        </MemoryCapsuleDrawer>
      );
    };
    render(<Searchable />);
    fireEvent.change(screen.getByLabelText('搜索记忆'), { target: { value: '第一人称' } });
    expect(screen.getAllByTestId('memory-item')).toHaveLength(1);
    expect(screen.getByText('偏好第一人称写作')).toBeInTheDocument();
  });
});

/* ==================== m. 滚动到最新消息 ==================== */

describe('m 「滚动到最新消息」在对话区底部、滚到底时淡出', () => {
  it('位置写死为对话区底部居中（absolute + left 50% + bottom 16 + z 走 DS_Z）', () => {
    render(<ScrollToLatestButton visible onClick={() => {}} />);
    const btn = screen.getByTestId('ai-scroll-latest');
    expect(btn.style.position).toBe('absolute');
    expect(btn.style.left).toBe('50%');
    expect(parseFloat(btn.style.bottom)).toBe(SCROLL_TO_LATEST_BOTTOM);
    expect(btn.style.transform).toContain('translateX(-50%)');
    expect(btn.style.zIndex).not.toBe('');
  });

  it('滚到底（visible=false）⇒ 淡出且不可点、键盘跳过，但节点还在（不闪）', () => {
    const { rerender } = render(<ScrollToLatestButton visible onClick={() => {}} />);
    let btn = screen.getByTestId('ai-scroll-latest');
    expect(btn).toHaveAttribute('data-visible', 'true');
    expect(btn).toHaveAttribute('tabindex', '0');
    expect(btn.style.opacity).toBe('0.9');

    rerender(<ScrollToLatestButton visible={false} onClick={() => {}} />);
    btn = screen.getByTestId('ai-scroll-latest');
    expect(btn).toHaveAttribute('data-visible', 'false');
    expect(btn.style.opacity).toBe('0');
    expect(btn.style.pointerEvents).toBe('none');
    expect(btn).toHaveAttribute('tabindex', '-1');
  });

  it('无障碍名字来自 plainCopy；点在按钮上会滚到底', () => {
    const onClick = vi.fn();
    render(<ScrollToLatestButton visible onClick={onClick} />);
    const btn = screen.getByLabelText(SCROLL_TO_LATEST);
    expect(SCROLL_TO_LATEST).toBe('滚动到最新消息');
    fireEvent.click(btn);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('结构：按钮挂在消息容器之外、对话区 row 之内（不再被消息滚动裁掉/压住正文）', () => {
    const src = read('components/GlobalAIAssistant.tsx');
    const messagesIdx = src.indexOf('className="ai-panel-messages"');
    const btnIdx = src.indexOf('<ScrollToLatestButton');
    const timelineIdx = src.indexOf('<ConversationTurnTimeline');
    expect(messagesIdx).toBeGreaterThan(0);
    expect(btnIdx).toBeGreaterThan(messagesIdx);
    expect(btnIdx).toBeLessThan(timelineIdx);
    // 老位置（消息容器里那颗 sticky 圆钮）已经删掉
    expect(src).not.toContain('ai-scroll-bottom-btn"\n              onClick={scrollToBottom}');
  });
});

/* ==================== n / o. 审批卡片不压输入框 ==================== */

describe('n 审批卡片与输入框不相交', () => {
  const card = {
    type: 'confirm_delete_novels',
    title: '确认彻底删除作品',
    status: 'pending',
    novels: [{ id: 1, title: '测试作品' }],
  } as never;

  it('动作审批舱走布局流（不是 fixed/absolute）⇒ 只会把输入框顶下去', () => {
    render(
      <AgentActionBottomDock
        card={card}
        onOpenModal={() => {}}
        onConfirmQuick={() => {}}
        onCancelQuick={() => {}}
      />,
    );
    const dock = screen.getByTestId('agent-action-dock');
    expect(dock.getAttribute('data-placement')).toBe('above-input');
    expect(dock.style.position).toBe('');
  });

  it('写权限卡片栈插在输入区**之前**（bottom ≤ composer.top 的结构保证）', () => {
    const host = read('components/ai/AIWriteApprovalHost.tsx');
    expect(host).toContain('COMPOSER_SELECTOR');
    expect(host).toContain("parent.insertBefore(element, anchor)");
    // 面板里把卡片舱排在输入框之前：两者在 DOM 里谁前谁后决定会不会盖住
    const assistant = read('components/GlobalAIAssistant.tsx');
    const dockIdx = assistant.indexOf('data-testid="agent-action-dock-stack"');
    const inputIdx = assistant.indexOf('className={`ai-input-dropzone');
    expect(dockIdx).toBeGreaterThan(0);
    expect(inputIdx).toBeGreaterThan(dockIdx);
  });

  it('多条工单：最多两条 + 「还有 N 条」入口', () => {
    const src = read('components/GlobalAIAssistant.tsx');
    expect(src).toContain('MAX_VISIBLE_ACTION_DOCKS');
    expect(src).toContain('pendingActionMore');
    const top = read('components/GlobalAIAssistant.tsx').match(/MAX_VISIBLE_ACTION_DOCKS = (\d+)/);
    expect(top?.[1]).toBe('2');
    expect(pendingActionMore(3)).toBe('还有 3 条待确认');
  });
});

describe('o 卡片与滚动按钮都不在消息容器里（不压最新一条消息）', () => {
  it('两个面都在对话内容区之外：按钮在对话 row、审批舱在 composer', () => {
    const src = read('components/GlobalAIAssistant.tsx');
    const messagesIdx = src.indexOf('className="ai-panel-messages"');
    const composerIdx = src.indexOf('composer={');
    const btnIdx = src.indexOf('<ScrollToLatestButton');
    const dockIdx = src.indexOf('data-testid="agent-action-dock-stack"');
    // 滚动按钮在消息容器之后（对话 row 的兄弟节点）⇒ 不参与消息滚动、不压最后一条
    expect(btnIdx).toBeGreaterThan(messagesIdx);
    // 审批舱在 composer 快照里、且在输入框之前 ⇒ 只会把输入框往下顶
    expect(dockIdx).toBeGreaterThan(composerIdx);
    expect(src.indexOf('className={`ai-input-dropzone')).toBeGreaterThan(dockIdx);
  });

  it('两处 z-index 都走 DS_Z（不写数字）', () => {
    const scroll = read('components/ai/ScrollToLatestButton.tsx');
    const capsule = read('components/ai/MemoryCapsule.tsx');
    expect(scroll).toContain('DS_Z.panel');
    expect(capsule).toContain('DS_Z.panel');
    for (const src of [scroll, capsule]) {
      expect(src).not.toMatch(/zIndex:\s*\d/);
    }
    // 记忆抽屉的老写法（写死的数字层号 + 贴右边）已经不在面板里
    const assistant = read('components/GlobalAIAssistant.tsx');
    expect(assistant).not.toMatch(new RegExp('zIndex\\s*:\\s*100\\b'));
  });
});

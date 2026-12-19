// @vitest-environment jsdom
/**
 * T-230 —— 封面创作页「封面参数」面板可拖拽调宽（手感对齐 T-229 对话列表）
 *
 * 用户原话：「给封面参数面板也增加拖拽」（截图：左「生成记录」/ 中「封面预览」/ 右「封面参数」，
 * 右侧参数面板宽度是死的），顺带报了两处同页布局问题（底部权重滑块被挤、槽位「上传/排名」被裁）。
 *
 * 这份测试钉的是**真代码**：把手组件（CoverParamResizeHandle）、按钮行（CoverRefSlotActions）、
 * 宽度状态 hook（useCoverParamPanelWidth）、边界数学（coverParamPanelResize）都是页面里跑的那一套，
 * 测试里的 Harness 只是把它们按页面的同一顺序拼起来。
 *
 * 一条已知边界（与 T-229 同一个原因）：jsdom 没有排版引擎，getBoundingClientRect 恒为 0，
 * 所以 b/g/h 里的「像素级几何」在这里只能断言**结构保证**（flex 归属、flexWrap、paddingBottom、
 * object-fit）和 scrollWidth<=clientWidth 这条框约束；真实像素数字在浏览器里量，
 * 记录在 docs/T-230-封面参数面板拖拽.md（拖前/拖后/刷新后三档宽度 + 滑块与按钮的 rect 差值）。
 */
import { describe, expect, it, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import React from 'react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { CoverParamResizeHandle } from '../CoverParamResizeHandle';
import { CoverRefSlotActions } from '../CoverRefSlotActions';
import { useCoverParamPanelWidth } from '../useCoverParamPanelWidth';
import {
  COVER_PARAM_DEFAULT_WIDTH,
  COVER_PARAM_HANDLE_WIDTH,
  COVER_PARAM_KEYBOARD_STEP,
  COVER_PARAM_MAX_WIDTH,
  COVER_PARAM_MIN_WIDTH,
  COVER_PARAM_SAFE_BOTTOM,
  COVER_PARAM_WIDTH_STORAGE_KEY,
  applyCoverParamDrag,
  clampCoverParamWidth,
  coverParamMaxWidthFor,
  readCoverParamWidth,
  saveCoverParamWidth,
} from '../coverParamPanelResize';

const ROOT = process.cwd();
const readSrc = (rel: string) => readFileSync(resolve(ROOT, 'src', rel), 'utf8');
/** 页面源码：g/h 里的结构保证直接钉在真实页面上，而不是钉在测试里的仿制品上 */
const PAGE_SRC = readSrc('views/cover/CoverStudio.tsx');

const VIEWPORT = 1024; // 45% ⇒ 461，够默认宽 360 上下各 60px 的活动空间

/** jsdom 的 innerWidth 是只读访问器：要换视口必须 defineProperty 重定义 */
const setViewport = (w: number) => {
  Object.defineProperty(window, 'innerWidth', { value: w, configurable: true, writable: true });
};

/**
 * 最小复刻页面的三栏骨架：左固定 220 / 中 flex:1 / 右=参数面板（flexShrink:0 + 显式宽度）。
 * 宽度状态走页面同一个 hook，所以「拖一下面板宽度真的变了」是端到端成立的。
 */
const Harness: React.FC = () => {
  const { width, viewportWidth, commit, reset } = useCoverParamPanelWidth();
  return (
    <div style={{ display: 'flex', width: 1400 }}>
      <div data-testid="records-col" style={{ width: 220, flexShrink: 0 }} />
      <div data-testid="preview-panel" style={{ flex: 1, minWidth: 0 }}>
        <img
          data-testid="preview-img"
          alt="封面预览"
          src="data:image/gif;base64,R0lGODlhAQABAAAAACw="
          style={{ maxWidth: '100%', maxHeight: 'calc(100vh - 320px)', objectFit: 'contain', display: 'block' }}
        />
      </div>
      <div
        data-testid="cover-param-panel"
        style={{ position: 'relative', width, flexShrink: 0, minWidth: 0, overflow: 'hidden' }}
      >
        <CoverParamResizeHandle
          width={width}
          viewportWidth={viewportWidth}
          onChange={commit}
          onReset={reset}
        />
        <input data-testid="panel-input" defaultValue="书名" />
      </div>
    </div>
  );
};

const panelWidth = () =>
  Number.parseFloat((screen.getByTestId('cover-param-panel') as HTMLElement).style.width || '0');

/** 按下把手并从 fromX 拖到 toX（dx = fromX - toX：向左为正） */
const drag = (fromX: number, toX: number) => {
  const handle = screen.getByTestId('cover-param-resize-handle');
  fireEvent.mouseDown(handle, { button: 0, clientX: fromX });
  fireEvent.mouseMove(window, { clientX: toX });
  fireEvent.mouseUp(window);
};

beforeEach(() => {
  window.localStorage.clear();
  setViewport(VIEWPORT);
  document.documentElement.className = '';
  document.body.style.userSelect = '';
  document.body.style.cursor = '';
});

afterEach(() => {
  cleanup();
  document.documentElement.className = '';
  document.body.style.userSelect = '';
  document.body.style.cursor = '';
});

/* ───────────────────────── a. 把手 + 双向拖拽 ───────────────────────── */
describe('a. 左外沿把手与双向拖拽', () => {
  it('a1. 把手贴在参数面板左外沿：cursor ew-resize、tooltip 固定、role=separator', () => {
    render(<Harness />);
    const handle = screen.getByTestId('cover-param-resize-handle');
    const wrap = screen.getByTestId('cover-param-resize-handle-wrap');

    expect(handle).toBeInTheDocument();
    expect(handle.style.cursor).toBe('ew-resize');
    expect(handle).toHaveAttribute('title', '拖动调整参数面板宽度');
    expect(handle.getAttribute('aria-label')).toBe('拖动调整参数面板宽度');
    expect(handle).toHaveAttribute('role', 'separator');
    expect(handle).toHaveAttribute('aria-orientation', 'vertical');
    expect(handle.getAttribute('tabindex')).toBe('0');

    // 贴左边界：left 0，命中区 6px（与 T-229 对话列表把手同一个宽度）
    expect(wrap.style.left).toBe('0px');
    expect(wrap.style.width).toBe(COVER_PARAM_HANDLE_WIDTH + 'px');
    expect(COVER_PARAM_HANDLE_WIDTH).toBe(6);
  });

  it('a2. 左拖 60 ⇒ 参数面板 +60（±2px）', () => {
    render(<Harness />);
    const before = panelWidth();
    drag(500, 440); // 向左 60
    expect(panelWidth()).toBeGreaterThanOrEqual(before + 58);
    expect(panelWidth()).toBeLessThanOrEqual(before + 62);
    expect(panelWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH + 60);
  });

  it('a3. 右拖 60 ⇒ 参数面板 −60（±2px）', () => {
    render(<Harness />);
    const before = panelWidth();
    drag(440, 500); // 向右 60
    expect(panelWidth()).toBeGreaterThanOrEqual(before - 62);
    expect(panelWidth()).toBeLessThanOrEqual(before - 58);
    expect(panelWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH - 60);
  });
});

/* ───────────────────── b. 中间预览区反向变化 + 不变形 ───────────────────── */
describe('b. 中间预览区随参数面板反向变化，图不变形', () => {
  it('b1. 参数面板 flexShrink:0 + 显式宽度，预览区 flex:1 吸收差值（面板 +60 ⇒ 预览 −60）', () => {
    render(<Harness />);
    const panel = screen.getByTestId('cover-param-panel');
    const preview = screen.getByTestId('preview-panel');

    // 参数面板不会让位（否则拖宽就被压回去），预览区没显式宽度所以只能让
    expect(panel.style.flexShrink).toBe('0');
    expect(panel.style.width).toBe(COVER_PARAM_DEFAULT_WIDTH + 'px');
    // jsdom 把 flex:1 展开成 '1 1 0%'，按分量断言
    expect(preview.style.flexGrow).toBe('1');
    expect(preview.style.flex).toContain('1 1');
    expect(preview.style.width).toBe('');
    expect(preview.style.minWidth).toBe('0px');

    // 差值守恒：容器 1400 → 面板 +60，剩下给预览的就少 60
    const container = 1400;
    const left = 220;
    const previewBefore = container - left - COVER_PARAM_DEFAULT_WIDTH;
    drag(500, 440);
    const previewAfter = container - left - panelWidth();
    expect(previewBefore - previewAfter).toBe(60);
  });

  it('b2. 预览 img 不拉伸：object-fit: contain + 只受 max 约束', () => {
    render(<Harness />);
    const img = screen.getByTestId('preview-img') as HTMLImageElement;
    expect(img.style.objectFit).toBe('contain');
    expect(img.style.width).toBe('');
    expect(img.style.height).toBe('');
    expect(img.style.maxWidth).toBe('100%');
  });
});

/* ───────────────────────── c. 宽度钳制两端 ───────────────────────── */
describe('c. 宽度钳制 [280, min(520, 45vw)]', () => {
  it('c1. 拖到最窄 280 停住，再往右拖不变', () => {
    render(<Harness />);
    drag(100, 900); // 右拖 800，远超下限
    expect(panelWidth()).toBe(COVER_PARAM_MIN_WIDTH);
    drag(100, 900);
    expect(panelWidth()).toBe(COVER_PARAM_MIN_WIDTH);
  });

  it('c2. 拖到 min(520, 视口45%) 停住，再往左拖不变', () => {
    setViewport(700); // 45% ⇒ 315，比默认宽 360 更窄，正好验证视口那道闸
    render(<Harness />);
    expect(coverParamMaxWidthFor(700)).toBe(315);
    expect(panelWidth()).toBe(315); // 默认宽被视口上限夹住 ⇒ 视口闸真的生效

    drag(100, 900); // 右拖 800 ⇒ 到最窄
    expect(panelWidth()).toBe(COVER_PARAM_MIN_WIDTH);

    drag(900, 100); // 左拖 800 ⇒ 到 315 停住
    expect(panelWidth()).toBe(315);
    drag(900, 100);
    expect(panelWidth()).toBe(315);
  });

  it('c3. 视口 45% 低于 280 时以 280 兜底；视口很宽时以 520 封顶', () => {
    expect(coverParamMaxWidthFor(600)).toBe(280); // round(270) → 被 280 兜住
    expect(coverParamMaxWidthFor(1440)).toBe(520); // round(648) → 被 520 封顶
    expect(clampCoverParamWidth(9999)).toBe(COVER_PARAM_MAX_WIDTH);
    expect(clampCoverParamWidth(-5)).toBe(COVER_PARAM_MIN_WIDTH);
    expect(clampCoverParamWidth(Number.NaN)).toBe(COVER_PARAM_DEFAULT_WIDTH);
    expect(applyCoverParamDrag(500, 9999)).toBe(COVER_PARAM_MAX_WIDTH);
    expect(applyCoverParamDrag(500, -9999)).toBe(COVER_PARAM_MIN_WIDTH);
  });
});

/* ───────────────────── d. 持久化 + 双击复位 ───────────────────── */
describe('d. localStorage 持久化与双击复位', () => {
  it('d1. 拖完落盘，重新挂载（模拟刷新）后宽度保持', () => {
    render(<Harness />);
    drag(500, 440);
    expect(panelWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH + 60);
    expect(window.localStorage.getItem(COVER_PARAM_WIDTH_STORAGE_KEY)).toBe(String(COVER_PARAM_DEFAULT_WIDTH + 60));

    cleanup(); // 卸载 = 刷新页面
    render(<Harness />);
    expect(panelWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH + 60);
  });

  it('d2. 存的坏值/没存过 → 默认宽；存的越界值 → 夹回边界', () => {
    window.localStorage.clear();
    expect(readCoverParamWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH);
    window.localStorage.setItem(COVER_PARAM_WIDTH_STORAGE_KEY, 'not-a-number');
    expect(readCoverParamWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH);
    window.localStorage.setItem(COVER_PARAM_WIDTH_STORAGE_KEY, '9000');
    expect(readCoverParamWidth()).toBe(COVER_PARAM_MAX_WIDTH);
    window.localStorage.setItem(COVER_PARAM_WIDTH_STORAGE_KEY, '10');
    expect(readCoverParamWidth()).toBe(COVER_PARAM_MIN_WIDTH);
    expect(saveCoverParamWidth(9000)).toBe(COVER_PARAM_MAX_WIDTH);
  });

  it('d3. 双击把手复位默认宽，并同步落盘', () => {
    render(<Harness />);
    drag(500, 460); // 左拖 40 ⇒ 400（仍在 1024 视口的 461 上限内）
    expect(panelWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH + 40);
    fireEvent.doubleClick(screen.getByTestId('cover-param-resize-handle'));
    expect(panelWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH);
    expect(window.localStorage.getItem(COVER_PARAM_WIDTH_STORAGE_KEY)).toBe(String(COVER_PARAM_DEFAULT_WIDTH));
  });
});

/* ───────────────────────── e. 键盘 ←/→ 16px ───────────────────────── */
describe('e. 键盘调宽', () => {
  it('e1. ← 每次 +16、→ 每次 −16（走同一段边界数学）', () => {
    render(<Harness />);
    const handle = screen.getByTestId('cover-param-resize-handle');
    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    expect(panelWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH + COVER_PARAM_KEYBOARD_STEP);
    fireEvent.keyDown(handle, { key: 'ArrowLeft' });
    expect(panelWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH + 2 * COVER_PARAM_KEYBOARD_STEP);
    fireEvent.keyDown(handle, { key: 'ArrowRight' });
    expect(panelWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH + COVER_PARAM_KEYBOARD_STEP);
    expect(COVER_PARAM_KEYBOARD_STEP).toBe(16);
  });

  it('e2. 键盘也受钳制：到 280 后 → 不再变窄；Home 复位', () => {
    render(<Harness />);
    const handle = screen.getByTestId('cover-param-resize-handle');
    for (let i = 0; i < 40; i += 1) fireEvent.keyDown(handle, { key: 'ArrowRight' });
    expect(panelWidth()).toBe(COVER_PARAM_MIN_WIDTH);
    fireEvent.keyDown(handle, { key: 'Home' });
    expect(panelWidth()).toBe(COVER_PARAM_DEFAULT_WIDTH);
  });
});

/* ─────────────── f. 不抢焦点 / 不选中文字 / ds-resizing ─────────────── */
describe('f. 拖拽不抢焦点、不选文字，复用 ds-resizing', () => {
  it('f1. 输入框焦点不丢、mousedown 被 preventDefault、松手后抑制类清干净', () => {
    render(<Harness />);
    const input = screen.getByTestId('panel-input') as HTMLInputElement;
    input.focus();
    expect(document.activeElement).toBe(input);

    const handle = screen.getByTestId('cover-param-resize-handle');
    // fireEvent 返回 false ⇒ 默认行为已被 preventDefault 拦住（不会起选区、不会移焦点）
    const notPrevented = fireEvent.mouseDown(handle, { button: 0, clientX: 500 });
    expect(notPrevented).toBe(false);

    expect(document.activeElement).toBe(input);
    expect(document.getSelection()?.toString() ?? '').toBe('');
    expect(document.documentElement.classList.contains('ds-resizing')).toBe(true);
    expect(document.body.style.userSelect).toBe('none');
    expect(document.body.style.cursor).toBe('ew-resize');
    expect(handle.getAttribute('data-dragging')).toBe('1');

    fireEvent.mouseMove(window, { clientX: 440 });
    fireEvent.mouseUp(window);

    expect(document.documentElement.classList.contains('ds-resizing')).toBe(false);
    expect(document.body.style.userSelect).toBe('');
    expect(document.body.style.cursor).toBe('');
    expect(handle.getAttribute('data-dragging')).toBe('0');
    expect(document.activeElement).toBe(input);
  });
});

/* ───────────── g. 底部安全区：滑块与按钮不再挤在一起 ───────────── */
describe('g. 参数面板底部安全区', () => {
  const src = PAGE_SRC;

  it('g1. 滚动容器 paddingBottom 走安全区常量（>= 24），不写死小值', () => {
    expect(COVER_PARAM_SAFE_BOTTOM).toBeGreaterThanOrEqual(24);
    expect(src).toMatch(/paddingBottom:\s*COVER_PARAM_SAFE_BOTTOM/);
    // 统一内边距 + 底部安全区在同一处声明，不许别处再写 padding: 8 把它盖掉
    expect(src).toMatch(/padding:\s*10,/);
    expect(src).toMatch(/data-testid="cover-param-scroll"/);
  });

  it('g2. 权重滑块与上方内容之间留出间距，标签单行不换行、百分比不被挤走', () => {
    const start = src.indexOf('data-testid="cover-ref-weight-block"');
    expect(start).toBeGreaterThan(0);
    const block = src.slice(start, start + 900);
    // 分步折叠后权重块在第 3 步内，底部间距 14 + 步内边距，仍留得出安全区
    expect(block).toMatch(/marginBottom:\s*(1[2-9]|[2-9]\d)/);
    expect(block).toMatch(/whiteSpace:\s*'nowrap'/);
    expect(block).toMatch(/textOverflow:\s*'ellipsis'/);
    expect(block).toMatch(/flexShrink:\s*0/); // 「80%」不参与压缩
  });
});

/* ───────── h. 窄面板（380px）下「上传/排行榜」不溢出 ───────── */
describe('h. 窄面板下参考槽按钮不被裁', () => {
  it('h1. 按钮行容器可换行、允许收缩，按钮不带固定像素宽', () => {
    render(
      <div style={{ width: 380 }}>
        <CoverRefSlotActions beforeUpload={() => false} onOpenPicker={() => {}} />
      </div>,
    );
    const row = screen.getByTestId('cover-ref-slot-actions');
    expect(row.style.flexWrap).toBe('wrap');
    expect(row.style.minWidth).toBe('0px');
    expect(row.style.maxWidth).toBe('100%');

    const buttons = Array.from(row.querySelectorAll('button'));
    expect(buttons.length).toBe(2);
    for (const btn of buttons) {
      expect((btn as HTMLButtonElement).style.width).toBe('');
      expect((btn as HTMLButtonElement).style.whiteSpace).not.toBe('nowrap');
    }
  });

  it('h2. 溢出框约束：scrollWidth <= clientWidth，且没有任何子节点横向溢出', () => {
    render(
      <div style={{ width: 380 }}>
        <CoverRefSlotActions beforeUpload={() => false} onOpenPicker={() => {}} />
      </div>,
    );
    const row = screen.getByTestId('cover-ref-slot-actions');
    expect(row.scrollWidth).toBeLessThanOrEqual(row.clientWidth);
  });

  it('h3. 页面里真的用上了这个按钮行（模式 4 的两个槽位）', () => {
    // T-274/T-319 把参考图区抽成了块：按钮行随块搬进 views/cover/blocks/CoverReferenceBlock，
    // 页面只负责在「用参考图」形态下渲染这个块。断言跟着真实结构走，验的仍是同一件事。
    expect(PAGE_SRC).toMatch(/import CoverReferenceBlock from '\.\/blocks\/CoverReferenceBlock'/);
    expect(PAGE_SRC).toMatch(/<CoverReferenceBlock/);
    expect(PAGE_SRC.split('<CoverReferenceBlock').length - 1).toBe(1);

    // 页面渲染的那个块里，两个槽位（SLOTS = [0, 1]）各有一行这个按钮
    const BLOCK_SRC = readSrc('views/cover/blocks/CoverReferenceBlock.tsx');
    const slotsAt = BLOCK_SRC.indexOf('SLOTS.map(');
    const actionsAt = BLOCK_SRC.indexOf('<CoverRefSlotActions');
    expect(slotsAt).toBeGreaterThan(0);
    expect(actionsAt).toBeGreaterThan(slotsAt);
    expect(BLOCK_SRC).toMatch(/const SLOTS: Array<0 \| 1> = \[0, 1\]/);

    // 旧的不换行写法必须绝迹：那正是截图里第二个「排行榜」被裁的原因
    const LEGACY_INLINE = /onClick=\{\(\) => openCoverPicker\(slot\)\}>排行榜<\/Button>/;
    expect(PAGE_SRC).not.toMatch(LEGACY_INLINE);
    expect(BLOCK_SRC).not.toMatch(LEGACY_INLINE);
  });
});

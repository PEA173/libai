// @vitest-environment jsdom
/**
 * T-220 a/b/c：孵化页步骤条横向滑动
 *
 * 用户原话：「当打开孵化 AI 页面时，步骤条被遮挡，我想的是给步骤条增加左右滑动」
 *   a 容器单行横向滚动（overflowX=auto + flex-wrap:nowrap），窄屏仍能到第 8 步
 *   b 首帧当前步就在可视区（不是"先显示第 1 步再滚过去"）
 *   c 键盘 ←/→ 移动焦点并自动滚到可见
 * 反向验证（见报告）：把容器改回换行/不可滚 ⇒ a 红。
 */
import { describe, it, expect, vi, beforeAll } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import IncubationProgress, {
  STAGE_BAR_HEIGHT,
  computeStageScrollLeft,
} from '@/components/incubation/IncubationProgress';
import { INCUBATION_STAGES } from '@/constants/incubationStages';
import { STAGE_CHECK_RULE } from '@/design-system/copy/plainCopy';
import type { IncubationProject } from '@/types/incubation';

const ORDER = INCUBATION_STAGES.map((s) => String(s.key));
/** 假设的窄屏几何：可视宽 300，每个步骤 100 宽、间隔 20，首步起点 40 */
const NARROW = 300;
const STEP_W = 100;
const STEP_GAP = 20;
const START_X = 40;

beforeAll(() => {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = ResizeObserverMock as unknown as typeof ResizeObserver;
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: (q: string) => ({
      matches: false,
      media: q,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }),
  });
});

function rect(left: number, width: number): DOMRect {
  return {
    left,
    x: left,
    top: 0,
    y: 0,
    width,
    height: 0,
    right: left + width,
    bottom: 0,
    toJSON: () => ({}),
  } as DOMRect;
}

function stepRange(key: string) {
  const i = ORDER.indexOf(key);
  const left = START_X + i * (STEP_W + STEP_GAP);
  return { left, right: left + STEP_W };
}

/**
 * jsdom 没有布局：按固定几何伪造 rect，让组件里的"滚到可见"算术真的跑一遍。
 * 关键：真实浏览器里 rect 是**随滚动位移**的（视口坐标），所以这里也按当前 scrollLeft
 * 平移 —— 否则同一份算术会被测成"每次都从 0 重算"，滚两次就多加一遍。
 */
function installNarrowLayout(containerWidth = NARROW) {
  const currentScroll = () => {
    const el = document.querySelector('[data-testid="stage-flow-scroller"]') as HTMLElement | null;
    const v = Number(el?.dataset?.scrollLeft ?? 0);
    return Number.isFinite(v) ? v : 0;
  };
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const el = this as HTMLElement;
    if (el?.dataset?.testid === 'stage-flow-scroller') return rect(0, containerWidth);
    const key = el?.dataset?.stageKey;
    if (key) {
      const r = stepRange(key);
      return rect(r.left - currentScroll(), STEP_W);
    }
    return rect(0, 0);
  });
}

function makeProject(over: Partial<IncubationProject> = {}): IncubationProject {
  return {
    project_id: 'ip_t220',
    project_name: '测试孵化项目',
    status: 'in_progress',
    current_step: 'workspace',
    current_stage: 'outline',
    source_selection_status: 'confirmed',
    selected_sources: [],
    source_processing_status: {},
    stage_progress: {},
    stage_contents: {},
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    blueprint: { title: '', intro: '', genre: '', channel: '', category: '' },
    linked_novel_id: null,
    archived: false,
    created_at: '2026-10-01T00:00:00.000Z',
    updated_at: '2026-10-01T00:00:00.000Z',
    last_saved_at: null,
    ...over,
  } as unknown as IncubationProject;
}

function renderBar(over: Partial<IncubationProject> = {}) {
  const project = makeProject(over);
  const utils = render(
    <IncubationProgress project={project} isDark={false} currentStage={project.current_stage} onSelect={vi.fn()} />,
  );
  return { ...utils, project, scroller: screen.getByTestId('stage-flow-scroller') as HTMLDivElement };
}

function stepBtn(key: string): HTMLButtonElement {
  return document.querySelector(`[data-flow="stage"][data-stage-key="${key}"]`) as HTMLButtonElement;
}

/** 目标步骤整块落在 [scrollLeft, scrollLeft + 可视宽] 之内 */
function expectVisible(scroller: HTMLElement, key: string, containerWidth = NARROW) {
  const target = Number(scroller.dataset.scrollLeft ?? 'NaN');
  const { left, right } = stepRange(key);
  expect(Number.isFinite(target)).toBe(true);
  expect(left).toBeGreaterThanOrEqual(target);
  expect(right).toBeLessThanOrEqual(target + containerWidth);
}

describe('a 单行横向滚动 + 窄屏可达最后一步', () => {
  it('overflow-x 为 auto、flex-wrap 为 nowrap，8 步全在 DOM 里且宽度不被压成 0', () => {
    installNarrowLayout();
    const { scroller } = renderBar();
    expect(scroller.style.overflowX).toBe('auto');
    expect(scroller.style.flexWrap).toBe('nowrap');
    expect(scroller.style.whiteSpace).toBe('nowrap');
    const steps = [...document.querySelectorAll('[data-flow="stage"]')] as HTMLElement[];
    expect(steps.length).toBe(INCUBATION_STAGES.length);
    // 不压缩：每步都是 flex:0 0 auto（换行/挤压布局会写成 flex:1 或允许换行）
    steps.forEach((s) => expect(s.style.flex).toContain('0 0 auto'));
  });

  it('窄屏下键盘 End 能到第 8 步，且第 8 步真的落进可视区', () => {
    installNarrowLayout();
    const { scroller } = renderBar({ current_stage: 'outline' });
    stepBtn('outline').focus();
    fireEvent.keyDown(scroller, { key: 'End' });
    expect(document.activeElement?.getAttribute('data-stage-key')).toBe('complete');
    expectVisible(scroller, 'complete');
  });

  it('行高固定 30px（不再靠换行把内容顶下去）', () => {
    installNarrowLayout();
    renderBar();
    const bar = screen.getByTestId('stage-flow').firstElementChild as HTMLElement;
    expect(STAGE_BAR_HEIGHT).toBe(30);
    expect(bar.style.height).toBe('30px');
  });
});

describe('b 首帧当前步就在可视区', () => {
  it('render 返回时（未等任何异步）当前步已经整块可见，且 scrollLeft > 0', () => {
    installNarrowLayout();
    const { scroller } = renderBar({ current_stage: 'outline' });
    // 同步读取：useLayoutEffect 在绘制前跑完，没有"先显示第 1 步"的中间帧
    expectVisible(scroller, 'outline');
    const target = Number(scroller.dataset.scrollLeft);
    expect(target).toBeGreaterThan(0);
    // 第 1 步此时整块在左边看不见了 —— 证明不是"停在 0 等以后滚"
    const first = stepRange(ORDER[0]);
    expect(first.right).toBeLessThanOrEqual(target);
  });

  it('算术本身：越界才滚，已在视区内不动', () => {
    expect(computeStageScrollLeft({ itemLeft: 760, itemRight: 860, scrollLeft: 0, containerWidth: 300 })).toBe(568);
    expect(computeStageScrollLeft({ itemLeft: 40, itemRight: 140, scrollLeft: 0, containerWidth: 300 })).toBe(0);
    // 往回滚：目标在左侧之外
    expect(computeStageScrollLeft({ itemLeft: 40, itemRight: 140, scrollLeft: 400, containerWidth: 300 })).toBe(32);
  });
});

describe('c 键盘 ←/→ 移动焦点并自动滚到可见', () => {
  it('→ 连按三次走到第 4 步，每一步都自动滚进可视区', () => {
    installNarrowLayout();
    const { scroller } = renderBar({ current_stage: 'source' });
    stepBtn('source').focus();
    for (const expected of ['category', 'title', 'world']) {
      fireEvent.keyDown(scroller, { key: 'ArrowRight' });
      expect(document.activeElement?.getAttribute('data-stage-key')).toBe(expected);
      expectVisible(scroller, expected);
    }
    // 第 4 步离开第 1 步很远，必须真的滚过
    expect(Number(scroller.dataset.scrollLeft)).toBeGreaterThan(0);
  });

  it('← 把焦点移回来并滚回左侧', () => {
    installNarrowLayout();
    const { scroller } = renderBar({ current_stage: 'source' });
    stepBtn('source').focus();
    fireEvent.keyDown(scroller, { key: 'ArrowRight' });
    fireEvent.keyDown(scroller, { key: 'ArrowRight' });
    fireEvent.keyDown(scroller, { key: 'ArrowLeft' });
    expect(document.activeElement?.getAttribute('data-stage-key')).toBe('category');
    expectVisible(scroller, 'category');
  });
});

describe('f 步骤条下方的口径说明是人话', () => {
  it('常驻显示「打勾 = 已录入内容，不代表质量通过」且不含内部术语', () => {
    installNarrowLayout();
    renderBar();
    const rule = screen.getByTestId('stage-check-rule');
    expect(rule.textContent).toBe(STAGE_CHECK_RULE);
    expect(rule.textContent).toContain('打勾 = 已录入内容');
    expect(rule.textContent).toContain('不代表质量通过');
    expect(rule.textContent).toContain('质量检查');
    // 内部术语一个都不许出现在界面上
    expect(rule.textContent).not.toMatch(/stage_progress|stageHasContent|checkStatus|字段|JSON/);
  });
});

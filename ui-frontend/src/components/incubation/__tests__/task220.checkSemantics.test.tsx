// @vitest-environment jsdom
/**
 * T-220 d：勾的两种状态必须在 DOM 上可区分（不许两个语义混用一个绿勾）
 *   d 左侧步骤条：data-stage-check / data-check-icon / 颜色 / 读屏文案四路都可区分，各一条断言
 *   附：stageFlow 是唯一真源（state 旧语义不变，差异只在 checkStatus）
 * 反向验证（见报告）：把「有内容」与「已确认」合并成一个状态 ⇒ d 红。
 */
import { describe, it, expect, vi, beforeAll } from 'vitest';
import { render } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import IncubationProgress from '@/components/incubation/IncubationProgress';
import { assertStageFlowParity, projectStageFlow, stageCheckStatus } from '@/utils/stageFlow';
import {
  STAGE_CHECK_CONFIRMED_LABEL,
  STAGE_CHECK_CONTENT_LABEL,
} from '@/design-system/copy/plainCopy';
import type { IncubationProject } from '@/types/incubation';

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

function makeProject(over: Partial<IncubationProject> = {}): IncubationProject {
  return {
    project_id: 'ip_t220d',
    project_name: '测试孵化项目',
    status: 'in_progress',
    current_step: 'workspace',
    current_stage: 'title',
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

/** 两件事同时存在：创作来源 = 用户手动确认完成；分类与标签 = 有内容但没确认 */
const mixed = () =>
  makeProject({
    current_stage: 'title',
    stage_progress: { source: 'completed', world: 'in_progress' },
    blueprint: { title: '黑暗西游', intro: '', genre: '', channel: 'male', category: '东方玄幻' },
  } as Partial<IncubationProject>);

describe('d 两种勾在 DOM 上可区分', () => {
  it('属性不同：data-stage-check = confirmed / content_only', () => {
    render(<IncubationProgress project={mixed()} isDark={false} currentStage="title" onSelect={vi.fn()} />);
    const confirmed = document.querySelector('[data-flow="stage"][data-stage-key="source"]') as HTMLElement;
    const contentOnly = document.querySelector('[data-flow="stage"][data-stage-key="category"]') as HTMLElement;
    expect(confirmed.getAttribute('data-stage-check')).toBe('confirmed');
    expect(contentOnly.getAttribute('data-stage-check')).toBe('content_only');
    expect(confirmed.getAttribute('data-stage-check')).not.toBe(contentOnly.getAttribute('data-stage-check'));
  });

  it('图标不同：实心勾 vs 空心环（两种 data-check-icon）', () => {
    render(<IncubationProgress project={mixed()} isDark={false} currentStage="title" onSelect={vi.fn()} />);
    const iconA = document.querySelector('[data-stage-key="source"] [data-check-icon]') as HTMLElement;
    const iconB = document.querySelector('[data-stage-key="category"] [data-check-icon]') as HTMLElement;
    expect(iconA.getAttribute('data-check-icon')).toBe('confirmed');
    expect(iconB.getAttribute('data-check-icon')).toBe('content_only');
    // 形状必须真的不同：一个是实心绿底，一个是蓝色描边空环
    expect(iconA.style.background).not.toBe(iconB.style.background);
    expect(iconA.style.border).not.toBe(iconB.style.border);
  });

  it('读屏文案不同：说得出「你已确认完成」还是「已录入内容（自动判断）」', () => {
    render(<IncubationProgress project={mixed()} isDark={false} currentStage="title" onSelect={vi.fn()} />);
    const confirmed = document.querySelector('[data-stage-key="source"]') as HTMLElement;
    const contentOnly = document.querySelector('[data-stage-key="category"]') as HTMLElement;
    expect(confirmed.getAttribute('aria-description')).toBe(STAGE_CHECK_CONFIRMED_LABEL);
    expect(contentOnly.getAttribute('aria-description')).toBe(STAGE_CHECK_CONTENT_LABEL);
    // 可访问名仍守既有约定「阶段 X」（别的用例按这个正则查按钮），状态单独说
    expect(confirmed.getAttribute('aria-label')).toBe('阶段 创作来源');
    expect(contentOnly.getAttribute('aria-label')).toBe('阶段 分类与标签');
  });

  it('没内容的阶段两种勾都不是（不许无脑打勾）', () => {
    render(<IncubationProgress project={mixed()} isDark={false} currentStage="title" onSelect={vi.fn()} />);
    const outline = document.querySelector('[data-flow="stage"][data-stage-key="outline"]') as HTMLElement;
    expect(outline.getAttribute('data-stage-check')).toBe('not_started');
    expect(document.querySelector('[data-stage-key="outline"] [data-check-icon]')?.getAttribute('data-check-icon')).toBe('stage');
  });
});

describe('stageFlow 唯一真源：state 旧语义不变，差异只在 checkStatus', () => {
  it('stageCheckStatus 三态判定与注释一致', () => {
    const p = mixed();
    expect(stageCheckStatus(p, 'source')).toBe('confirmed');
    expect(stageCheckStatus(p, 'category')).toBe('content_only');
    expect(stageCheckStatus(p, 'world')).toBe('in_progress');
    expect(stageCheckStatus(p, 'outline')).toBe('not_started');
    // 「有内容」仍然是 state=completed（历史行为不翻转），只是 checkStatus 记成 content_only
    const items = projectStageFlow(p);
    const category = items.find((i) => i.key === 'category')!;
    expect(category.state).toBe('completed');
    expect(category.hasContent).toBe(true);
    expect(category.confirmed).toBe(false);
    const source = items.find((i) => i.key === 'source')!;
    expect(source.state).toBe('completed');
    expect(source.confirmed).toBe(true);
  });

  it('assertStageFlowParity 连勾的种类一起比：混用就抛', () => {
    const left = [
      { key: 'source', state: 'completed', checkStatus: 'confirmed' },
      { key: 'category', state: 'completed', checkStatus: 'content_only' },
    ];
    const sameRight = [
      { key: 'source', state: 'completed', checkStatus: 'confirmed' },
      { key: 'category', state: 'completed', checkStatus: 'content_only' },
    ];
    expect(() => assertStageFlowParity(left, sameRight)).not.toThrow();
    const wrongRight = [
      { key: 'source', state: 'completed', checkStatus: 'confirmed' },
      { key: 'category', state: 'completed', checkStatus: 'confirmed' },
    ];
    expect(() => assertStageFlowParity(left, wrongRight)).toThrow(/不一致/);
  });

  it('渲染层与真源逐项一致（8 步，顺序不乱）', () => {
    render(<IncubationProgress project={mixed()} isDark={false} currentStage="title" onSelect={vi.fn()} />);
    const dom = [...document.querySelectorAll('[data-flow="stage"]')].map((el) => ({
      key: el.getAttribute('data-stage-key') || '',
      state: el.getAttribute('data-stage-state') || '',
      checkStatus: el.getAttribute('data-stage-check') || '',
    }));
    const truth = projectStageFlow(mixed()).map((i) => ({ key: i.key, state: i.state, checkStatus: i.checkStatus }));
    assertStageFlowParity(truth, dom);
    expect(dom.length).toBe(8);
  });
});
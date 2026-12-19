// @vitest-environment jsdom
/**
 * T-220 e/h/j（批3B 改钉活路径）：创建正式作品只有门禁入口一处。
 * 无门禁「一键转正式书架」已随死面板（IncubationBlueprintDock）删除；
 * 活入口在 CurrentStageWorkspace：gateDecision 硬阻断 + 后果说明常驻 +
 * 已关联时复用同一作品（不建第二本）。
 */
import { describe, it, expect, vi, beforeAll } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { MemoryRouter } from 'react-router-dom';
import IncubationProgress from '@/components/incubation/IncubationProgress';
import { CONVERT_TO_NOVEL_CONSEQUENCE } from '@/design-system/copy/plainCopy';
import type { IncubationProject } from '@/types/incubation';

const SRC = resolve(__dirname, '../../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');
const stripComments = (src: string) =>
  src.replace(/\{\/\*[\s\S]*?\*\/\}/g, '').replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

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
    project_id: 'ip_t220e',
    project_name: '测试孵化项目',
    status: 'in_progress',
    current_stage: 'title',
    selected_sources: [],
    stage_progress: { source: 'completed' },
    stage_contents: { world: { draft: '灵气复苏，宗门林立' } },
    ai_content: {},
    blueprint: { title: '黑暗西游', channel: 'male', category: '东方玄幻' },
    linked_novel_id: null,
    ...over,
  } as unknown as IncubationProject;
}

describe('e 步骤条状态真值（含「有内容但未确认」）', () => {
  it('world=content_only、source=confirmed', () => {
    const project = makeProject();
    render(
      <MemoryRouter>
        <IncubationProgress project={project} isDark={false} currentStage={project.current_stage} onSelect={vi.fn()} />
      </MemoryRouter>,
    );
    const all = [...document.querySelectorAll('[data-flow="stage"]')] as HTMLElement[];
    expect(all.length).toBeGreaterThan(0);
    const byKey = new Map(all.map((el) => [el.getAttribute('data-stage-key'), el.getAttribute('data-stage-check')]));
    expect(byKey.get('world')).toBe('content_only');
    expect(byKey.get('source')).toBe('confirmed');
    cleanup();
  });
});

describe('h/j 创建正式作品：门禁入口 + 后果说明 + 已关联复用', () => {
  const src = stripComments(read('components/incubation/CurrentStageWorkspace.tsx'));

  it('建书前过 gateDecision 硬阻断，没有无门禁一键转', () => {
    expect(src).toContain('gateDecision(project');
    expect(src).toContain('不能创建正式作品');
    expect(src).not.toContain('一键转正式书架');
  });

  it('后果说明常驻卡片：不公开、转完还能改、另存新项目', () => {
    expect(src).toContain('convert-consequence');
    expect(src).toContain('CONVERT_TO_NOVEL_CONSEQUENCE');
    expect(CONVERT_TO_NOVEL_CONSEQUENCE).toContain('不公开');
    expect(CONVERT_TO_NOVEL_CONSEQUENCE).toContain('不上传任何平台');
    expect(CONVERT_TO_NOVEL_CONSEQUENCE).toContain('之后可以随时在作品里改');
    expect(CONVERT_TO_NOVEL_CONSEQUENCE).toContain('另存一份新项目');
    expect(src).not.toContain('不能一键撤回');
  });

  it('已关联作品时直达创作中心且复用同一本，不建第二本', () => {
    expect(src).toContain('已关联正式作品');
    expect(src).toContain('进入创作中心');
    expect(src).toContain('不会生成第二本');
    expect(src).toContain('linked_novel_id: novelId');
    expect(src).toContain("status: 'completed_linked'");
  });
});

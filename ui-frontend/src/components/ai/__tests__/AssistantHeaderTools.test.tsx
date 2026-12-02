// @vitest-environment jsdom
/**
 * T-209 · 头部工具集只有一份真源。
 *
 * 这一组是**静态断言**：读源码文本，确认三处面板（此处已接线两处）用的是同一个组件，
 * 面板里不再各自维护图标数组。再加一组渲染断言：每颗图标都有人话 tooltip。
 *
 * 为什么静态读源码：这类"每处各写一份"的毛病只有看源码才能钉死 —— 渲染出来的 DOM
 * 三份长得一模一样，测试根本发现不了哪天又有人复制了一份。
 */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { render, screen, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import {
  ASSISTANT_HEADER_TOOLS,
  ASSISTANT_HEADER_TOOL_ORDER,
  assistantHeaderToolList,
  AssistantHeaderTools,
} from '../AssistantHeaderTools';

// antd 的 Tooltip 依赖 ResizeObserver；jsdom 没有，打个空桩（与仓库其它用例同一手法）
class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = ROStub;

const SRC = path.resolve(__dirname, '../../..');

function read(rel: string): string {
  return fs.readFileSync(path.join(SRC, rel), 'utf8');
}

const PANELS = {
  孵化面板: 'components/incubation/AICopilotPanel.tsx',
  创作面板: 'views/editor/ChapterEditor.tsx',
} as const;

describe('a 共享头部组件被多处复用（面板里没有第二份图标数组）', () => {
  it('两处面板都 import 了同一个 AssistantHeaderTools 并渲染它', () => {
    for (const rel of Object.values(PANELS)) {
      const src = read(rel);
      expect(src, `${rel} 应当复用共享头部组件`).toContain("from '@/components/ai/AssistantHeaderTools'");
      expect(src, `${rel} 应当真的渲染 <AssistantHeaderTools`).toMatch(/<AssistantHeaderTools[\s>]/);
    }
  });

  it('面板不再各自实现「记忆 / 搜索 / 导出」三颗图标', () => {
    // 这三颗原来每个面板各写一份（还各配一个 Trigger 组件）。接了共享目录之后，
    // 面板文件里不该再出现这些组件名，否则就是又长出了一套。
    for (const rel of Object.values(PANELS)) {
      const src = read(rel);
      for (const legacy of ['MemoryCapsuleTrigger', 'MessageSearchTrigger', 'ExportConversationButton']) {
        expect(src, `${rel} 不应再自行拼装 ${legacy}`).not.toContain(legacy);
      }
    }
  });

  it('面板头部不再自带图标字面量（icon={<XxxOutlined />} 在头部区块里绝迹）', () => {
    const copilot = read(PANELS.孵化面板);
    const headerBlock = copilot.slice(copilot.indexOf('headerActions={'), copilot.indexOf('tabs={['));
    expect(headerBlock).not.toMatch(/icon=\{</);
    const editor = read(PANELS.创作面板);
    const editorHeader = editor.slice(editor.indexOf('headerActions={'), editor.indexOf('footerMeta='));
    expect(editorHeader).not.toMatch(/icon=\{</);
    // 创作面板那颗 emoji 图标也一并消失
    expect(editorHeader).not.toContain('🏛️');
  });

  it('目录本身是唯一真源：每个 id 都有图标与人话提示', () => {
    expect(ASSISTANT_HEADER_TOOL_ORDER.length).toBe(Object.keys(ASSISTANT_HEADER_TOOLS).length);
    for (const spec of assistantHeaderToolList()) {
      expect(spec.icon, `${spec.id} 缺图标`).toBeTruthy();
      expect(spec.tooltip.trim().length, `${spec.id} 缺 tooltip`).toBeGreaterThan(3);
    }
  });

  it('三处面板全部接线（T-329 起 3/3，不再是 2/3）', () => {
    // T-329 把全局面板也接了进来：它原来自己手写四颗图标，其中两颗（新对话 / 清空对话）
    // 点下去是同一个动作、图标还不一样。现在三处都只报 id。
    const globalSrc = read('components/GlobalAIAssistant.tsx');
    expect(globalSrc).not.toMatch(/headerActions=\{\s*<div className="ai-panel-actions"/);
    expect(globalSrc).toContain('<AssistantHeaderTools');
    for (const rel of Object.values(PANELS)) {
      expect(read(rel)).toContain('<AssistantHeaderTools');
    }
    // 接线完成 ⇒ 共享组件里的「还没接线」标记必须删掉，否则下一个人还会以为差一处
    expect(read('components/ai/AssistantHeaderTools.tsx')).not.toContain('TODO(T-209-G)');
  });
});

describe('b 每颗图标都有 tooltip，且是人话（无内部术语）', () => {
  const INTERNAL = [/T-\d{3}/, /§/, /PLUGIN/, /[A-Za-z]{2,}/, /已下线/, /兼容层/, /迁移/];

  it('目录里每条提示都是非空的纯中文人话', () => {
    for (const spec of assistantHeaderToolList()) {
      for (const tip of [spec.tooltip, spec.tooltipActive].filter(Boolean) as string[]) {
        expect(tip.trim()).not.toBe('');
        for (const re of INTERNAL) {
          expect(tip, `"${tip}" 命中内部术语 ${re}`).not.toMatch(re);
        }
      }
    }
  });

  it('渲染出来的每颗按钮都带 tooltip 与无障碍名，文案和目录一致', () => {
    render(
      <AssistantHeaderTools
        tools={ASSISTANT_HEADER_TOOL_ORDER}
        handlers={{}}
      />,
    );
    const buttons = screen.getByTestId('assistant-header-tools').querySelectorAll('button');
    expect(buttons.length).toBe(ASSISTANT_HEADER_TOOL_ORDER.length);
    buttons.forEach((b) => {
      const tip = b.getAttribute('data-tooltip') ?? '';
      expect(tip.trim().length).toBeGreaterThan(3);
      expect(b.getAttribute('aria-label')).toBe(tip);
      for (const re of INTERNAL) expect(tip).not.toMatch(re);
    });
    cleanup();
  });

  it('提示走的是真 tooltip 组件，而且只有一套（没有同时挂原生 title 双弹层）', () => {
    // jsdom 里悬停不弹浮层，这里断言"接线方式"，真浮动提示由 e2e 在真浏览器里验。
    const src = fs.readFileSync(path.join(SRC, 'components/ai/AssistantHeaderTools.tsx'), 'utf8');
    expect(src).toMatch(/<Tooltip[^>]*title=\{tip\}/);
    render(<AssistantHeaderTools tools={['clear']} handlers={{}} />);
    const btn = screen.getByTestId('assistant-header-tools').querySelector('button')!;
    expect(btn.getAttribute('title')).toBeNull();
    cleanup();
  });

  it('开关型工具在开启后说的是「再点一下会怎样」', () => {
    render(<AssistantHeaderTools tools={['memory']} state={{ memory: { active: true } }} handlers={{}} />);
    const btn = screen.getByTestId('assistant-header-tools').querySelector('button')!;
    expect(btn.getAttribute('data-tooltip')).toBe(ASSISTANT_HEADER_TOOLS.memory.tooltipActive);
    cleanup();
  });
});

// @vitest-environment jsdom
/**
 * T-211：小白看不懂的内部术语，在界面上必须 0 命中。
 *
 * 用户原话：「站在用户的角度去找，尤其是小白用户」⇒ 以第一次用、不懂 AI 术语的人为标准。
 * 本文件是「源码正则」这一半闸门（另一半是渲染后文本：
 * views/editor/__tests__/SwarmRoundtablePanel.plainCopy.test.tsx）。
 *
 * 锁四件事：
 *  a. 被点名的术语在**界面可见文本**里 0 命中（注释不算 —— 内部叫法只能留在注释里）；
 *  b. 换上去的新说法是 design-system/copy/plainCopy.ts 里的具体字符串，且真被组件引用；
 *  c. 上下文计量读作「已用 X / 上限 Y」（不再是 (2k/1M) 这种机器写法）；
 *  d. 状态栏不再把显存体积当「模型大小」摊在状态栏上。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

/* 三处 AI 面板共用的 client：ContextBudgetBar 要 /context/budget，AIModelControl 要 /ai/models */
vi.mock('@/api/client', () => ({
  default: {
    get: vi.fn(async (url: string) => {
      if (String(url).includes('/context/budget')) {
        return {
          data: {
            context_limit: 1_000_000,
            reserved: 8000,
            used: 0,
            remaining: 992_000,
            usage_pct: 0,
            compression_status: 'normal',
            auto_clear: true,
            details: {},
            limit_source: 'default',
          },
        };
      }
      if (String(url).includes('/ai/models')) {
        return {
          data: {
            configuredModels: [
              { id: 'm-custom', config_id: 'm-custom', model_id: 'm-custom', provider: 'custom', reasoning_efforts: [] },
            ],
          },
        };
      }
      return { data: {} };
    }),
  },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

import ContextBudgetBar from '@/components/ContextBudgetBar';
import { AIModelControl } from '@/components/ai/AIModelControl';
import { useSettingsStore } from '@/stores/useSettingsStore';
import * as PLAIN from '@/design-system/copy/plainCopy';

const SRC = resolve(__dirname, '../..');
const readSrc = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');

/** 被点名的内部术语（用户截图里逐词点出来的那串） */
const FORBIDDEN = /内阁|守卫|神谕|降谕|大厅|轮次|方法论|不附和|不指定/;

/** T-211 碰到的所有界面（只锁这些：其它模块的同名词属于别的功能，见交付说明「只列不改」） */
const SURFACES = [
  'components/incubation/IncubationFooter.tsx',
  'components/incubation/AICopilotPanel.tsx',
  'components/ai/AIModelControl.tsx',
  'components/ai/AgentPermissionPicker.tsx',
  'components/ai/ModelSelectDropdown.tsx',
  'components/ai/ModelHoverCard.tsx',
  'components/ai/chat-renderer.tsx',
  'components/ContextBudgetBar.tsx',
  'components/OllamaStatusPopover.tsx',
  'layouts/MainLayout.tsx',
  'lib/reasoning.ts',
  'design-system/copy/plainCopy.ts',
  'views/editor/SwarmRoundtablePanel.tsx',
  'views/editor/EditorToolbar.tsx',
  'views/editor/AIChatPanel.tsx',
  'views/editor/ChapterEditor.tsx',
  'views/editor/InspirationSelectorDrawer.tsx',
  'views/incubation/IncubationWorkspace.tsx',
  'components/incubation/MethodologyPanel.tsx',
];

/**
 * 唯一允许保留旧措辞的地方，且都不是界面文案：
 * AIChatPanel 用后端事件消息的正文做归类（能不能点开面板），这两个字从不渲染给用户；
 * 真要改这句判定得先改后端文案，而本任务的边界禁止碰 backend/**。
 */
const NON_UI_ALLOWED = ["msg.content.includes('神谕')"];

/** 去掉注释再扫：内部叫法允许留在注释里，不允许出现在界面文本里 */
function stripComments(src: string): string {
  return src
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .split('\n')
    .map((line) => {
      const hit = line.search(/(^|\s)\/\//);
      return hit === -1 ? line : line.slice(0, hit);
    })
    .join('\n');
}

function visibleCode(rel: string): string {
  let code = stripComments(readSrc(rel));
  for (const allowed of NON_UI_ALLOWED) code = code.split(allowed).join('');
  return code;
}

describe('T-211 a) 界面可见文本里内部术语 0 命中', () => {
  for (const rel of SURFACES) {
    it(`${rel} 不再出现 内阁/守卫/神谕/降谕/大厅/轮次/方法论/不附和/不指定`, () => {
      const code = visibleCode(rel);
      const lines = code.split('\n');
      const hits = lines
        .map((line, i) => ({ line: line.trim(), no: i + 1 }))
        .filter((x) => FORBIDDEN.test(x.line));
      expect(hits, `${rel} 仍残留内部术语：\n` + hits.map((h) => `  ${h.no}: ${h.line}`).join('\n')).toEqual([]);
    });
  }

  it('豁免清单本身必须真实存在（不能拿豁免当挡箭牌）', () => {
    const src = readSrc('views/editor/AIChatPanel.tsx');
    for (const allowed of NON_UI_ALLOWED) expect(src).toContain(allowed);
  });
});

describe('T-211 b) 换上去的说法是白名单里的具体字符串，且真被组件用上', () => {
  it('文案常量逐字对得上', () => {
    expect(PLAIN.REVIEW_TEAM).toBe('评审团');
    expect(PLAIN.REVIEW_TEAM_PANEL_TITLE).toBe('创作评审团（推演 + 辩论）');
    expect(PLAIN.JUDGE).toBe('评委');
    expect(PLAIN.JUDGES_SPOKEN).toBe('已发言评委');
    expect(PLAIN.MY_OPINION).toBe('你的意见');
    expect(PLAIN.SUBMIT_OPINION).toBe('提交意见');
    expect(PLAIN.METHOD_BUTTON).toBe('写作方法分析');
    expect(PLAIN.QUALITY_CHECK).toBe('质量检查');
    expect(PLAIN.QUALITY_CHECK_TITLE).toBe('作品孵化质量检查');
    expect(PLAIN.QUALITY_CHECK_HINT).toContain('点它会检查');
    expect(PLAIN.THINKING_STRENGTH).toBe('思考强度');
    expect(PLAIN.THINKING_DEFAULT_LABEL).toBe('默认');
    expect(PLAIN.EXTENSION_PERMISSION_HINT).toBe(
      '需要操作电脑、浏览器或启动应用时，AI 会在对话中先询问你，允许后自动开启',
    );
    expect(PLAIN.CONTEXT_READ_HINT).toBe('会直接指出问题');
    expect(PLAIN.LOCAL_MODEL_READY).toBe('本地模型（已就绪）');
    expect(PLAIN.CONTEXT_USAGE_HINT).toContain('一次能记住多少');
  });

  it('每个文案都真的被对应界面引用（常量必须出现在引用文件里）', () => {
    const wiring: Array<[string, string[]]> = [
      ['views/editor/SwarmRoundtablePanel.tsx', ['REVIEW_TEAM_PANEL_TITLE', 'JUDGE', 'JUDGES_SPOKEN', 'MY_OPINION', 'SUBMIT_OPINION']],
      ['views/incubation/IncubationWorkspace.tsx', ['METHOD_BUTTON']],
      ['components/incubation/IncubationFooter.tsx', ['QUALITY_CHECK', 'QUALITY_CHECK_TITLE', 'QUALITY_CHECK_HINT']],
      ['components/ai/AIModelControl.tsx', ['THINKING_STRENGTH']],
      ['components/ai/AgentPermissionPicker.tsx', ['EXTENSION_PERMISSION_HINT']],
      ['components/incubation/AICopilotPanel.tsx', ['CONTEXT_READ_HINT']],
      ['layouts/MainLayout.tsx', ['LOCAL_MODEL_READY', 'LOCAL_MODEL_STARTING', 'LOCAL_MODEL_OFFLINE']],
      ['components/ContextBudgetBar.tsx', ['CONTEXT_USAGE_HINT', 'formatContextUsage']],
    ];
    for (const [rel, names] of wiring) {
      const src = readSrc(rel);
      for (const name of names) expect(src, `${rel} 未引用 ${name}`).toContain(name);
    }
  });

  it('「推理: 默认（不指定）」已改成「思考强度」（T-343 起并进模型下拉的第二段）', async () => {
    useSettingsStore.setState({
      models: [{ id: 'm-custom', name: 'custom', provider: 'custom', model: 'custom-model', maxTokens: 4096, temperature: 0.7, capabilities: ['chat'], apiKey: 'sk-test' }] as never,
      currentModelId: 'm-custom',
      reasoningEffort: '',
      modelConnectionStatus: {},
      modelConnectionErrors: {},
      modelLatency: {},
      manuallyDisconnected: {},
    });
    render(<AIModelControl />);
    // T-343：强度并进模型控件后，触发器合成一行「模型 · 自动」，
    // 「思考强度」这四个字只出现在面板第二段的段名上。
    const trigger = await screen.findByTestId('model-select-trigger');
    await waitFor(() => expect(trigger.textContent).toContain(PLAIN.THINKING_AUTO));
    expect(trigger.textContent).not.toMatch(/推理|不指定/);
    expect(screen.queryByTestId('reasoning-effort-generic')).toBeNull();
    expect(screen.getByTestId('ai-model-control').textContent).toContain(PLAIN.THINKING_AUTO);
  });
});

describe('T-211 c) 上下文计量读作人话（T-214 改口径后：未知就明说未知，不编上限）', () => {
  it('格式化函数本身', () => {
    expect(PLAIN.formatContextUsage(2000, 1_000_000)).toBe('已用 2 千 / 上限 100 万');
    expect(PLAIN.formatContextUsage(128_000, 200_000)).toBe('已用 12.8 万 / 上限 20 万');
    expect(PLAIN.formatAmountCn(0)).toBe('0');
    expect(PLAIN.formatAmountCn(900)).toBe('900');
    expect(PLAIN.formatContextUsage(3, 200_000_000)).toBe('已用 3 / 上限 2 亿');
  });

  it('渲染后：旧写法 (2k/1M) 必须消失；窗口未识别时明说「未知」而不是编一个上限', async () => {
    render(<ContextBudgetBar activeTokenCount={2000} />);
    // 等真数据到位（加载态也含「上下文」二字，不能拿它当就绪信号）
    // 加载态文案也含「上下文用量」二字，拿它当就绪信号会在全量跑时偶发读到「读取中…」
    // （T-216 定位：BUDGET_TIMEOUT_MS=8000，而 waitFor 默认 1s）。这里直接等**终态**。
    await waitFor(
      () => expect(document.body.textContent).toMatch(/未识别到模型窗口|未选择模型|读取失败/),
      { timeout: 12_000 },
    );
    const text = document.body.textContent || '';
    // 终态可能是「未知窗口」/「未选择模型」/「读取失败」之一（T-214 + T-219 的三种终态），
    // 断言只钉两件事：①必须给明确终态 ②绝不许出现编造的具体上限
    expect(text).toMatch(/未识别到模型窗口|未选择模型|读取失败/);
    expect(text).not.toContain('上限 100 万');
    expect(text).not.toMatch(/\(2k\/1M\)/);
    expect(text).not.toContain('上下文预算');
  });
});

describe('T-211 d) 状态栏不再出现「本地推理引擎」紧跟裸体积数字', () => {
  it('MainLayout 的状态栏只报能不能用，体积交给气泡详情', () => {
    const src = readSrc('layouts/MainLayout.tsx');
    // 状态栏那一行（data-status-id="status.connection.local" 附近）必须只剩常量文案
    const idx = src.indexOf("data-status-id=\"status.connection.local\"");
    expect(idx).toBeGreaterThan(-1);
    // 状态栏「本地」这一格的完整代码块（去掉注释后再断言，注释里提到旧文案不算界面文本）
    const block = stripComments(src.slice(idx, idx + 900));
    expect(block).toContain("{localStatus === 'online' ? LOCAL_MODEL_READY : localStatus === 'loading' ? LOCAL_MODEL_STARTING : LOCAL_MODEL_OFFLINE}");
    expect(block).not.toContain('本地推理引擎');
    expect(block).not.toContain('localVram');
    expect(block).not.toMatch(/\d+\s*GB/);
    // 体积 / 显存在点击后的气泡里，并且写明含义（不是模型文件大小）
    const popover = readSrc('components/OllamaStatusPopover.tsx');
    expect(popover).toContain('显存已用');
    expect(popover).not.toContain('本地推理引擎');
  });
});

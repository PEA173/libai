// @vitest-environment jsdom
/**
 * T-442 · 收敛三件事的守卫（① 失败卡默认收起 / ③ 界面无预计剩余 /
 * ⑤ 工具行无耗时 / 联网只有一个变量）
 *
 * 每条都同时验「源码」和「DOM」：源码验口径不会被人改回去，DOM 验用户真的看不到。
 *
 * 联网那条是用户明确要求（三次强调）：「三面板读写同一个设置；切一处三处同步；刷新后一致；
 * 全仓只允许一处联网开关真源」。所以这里既做**源码扫描**（全仓只有一个存储键字面量），
 * 又**真跑**一次共享件（一个消费者切换 → 另外两个立刻同值 → 冷启动读回同值）。
 */
import { describe, it, expect, afterEach, beforeEach } from 'vitest';
import { render, screen, cleanup, fireEvent, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { MessageTimelineBlock } from '../chat-renderer';
import {
  WEB_SEARCH_STORAGE_KEY,
  __resetWebSearchModeForTest,
  nextWebSearchMode,
  readWebSearchMode,
  useWebSearchMode,
  webSearchPayload,
  type WebSearchMode,
} from '../ComposerWebSearchToggle';
import type { MessageTimelineItem } from '../../../api/ai';

const SRC_ROOT = resolve(__dirname, '../../..');
const read = (rel: string) => readFileSync(resolve(SRC_ROOT, rel), 'utf-8');
/** 只看真正会执行的代码：注释里允许对比旧实现、写内部叫法 */
const stripComments = (src: string) =>
  src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

/** 递归列出 src 下所有 .ts/.tsx（跳过测试目录） */
function sourceFiles(dir = SRC_ROOT, acc: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    if (entry === 'node_modules' || entry === '__tests__' || entry === 'dist') continue;
    const full = join(dir, entry);
    const info = statSync(full);
    if (info.isDirectory()) {
      sourceFiles(full, acc);
    } else if (/\.(ts|tsx)$/.test(entry) && !/\.test\.(ts|tsx)$/.test(entry)) {
      acc.push(full);
    }
  }
  return acc;
}

afterEach(() => {
  cleanup();
});

describe('T-442 ① 失败卡默认收起：没有「失败就替我展开」的 effect', () => {
  it('源码：步骤卡（TimelineToolRow）里没有强制展开的 effect，展开态只有点击一个入口', () => {
    const src = stripComments(read('components/ai/chat-renderer.tsx'));
    const start = src.indexOf('function TimelineToolRow(');
    const end = src.indexOf('function StreamTextSegment(');
    expect(start).toBeGreaterThan(-1);
    expect(end).toBeGreaterThan(start);
    const toolRow = src.slice(start, end);
    // 初值 false + 没有任何 useEffect / setExpanded(true)（失败也不替用户展开）
    expect(toolRow).toContain('useState(false)');
    expect(toolRow).not.toContain('useEffect');
    expect(toolRow).not.toContain('setExpanded(true)');
    expect(toolRow).toContain('onClick={() => setExpanded((v) => !v)}');
  });

  it('DOM：失败卡初值收起，点两次（开→收）后仍是收起 —— 手动动作不被推翻', () => {
    const item: MessageTimelineItem = {
      kind: 'tool',
      call: {
        id: 'call-err',
        name: 'win_bash',
        status: 'error',
        kind: 'code',
        arguments: { command: 'pytest -q' },
        error: 'Command failed: exit code 2',
        result: '2 failed',
      } as never,
    };
    render(<MessageTimelineBlock timeline={[item]} isDark={false} contentClassName="ai-message-content" />);
    const head = screen.getByTestId('assistant-step-code');
    expect(screen.queryByTestId('assistant-step-details')).toBeNull();
    // 收了也看得见失败：摘要里是错误首行，退出码另起一颗胶囊（都在折叠状态可见）
    expect(screen.getByTestId('assistant-step-summary').textContent).toContain('exit code 2');
    expect(screen.getByTestId('assistant-step-exit-code').textContent).toBe('退出码 2');
    fireEvent.click(head);
    expect(screen.getByTestId('assistant-step-details')).toBeInTheDocument();
    fireEvent.click(head);
    expect(screen.queryByTestId('assistant-step-details')).toBeNull();
  });
});

describe('T-442 ③ 界面无「预计还要 N 秒」', () => {
  const FILES = [
    'design-system/copy/plainCopy.ts',
    'components/ai/chat-renderer.tsx',
    'components/ai/streamPresentation.ts',
    'components/ai/AssistantTrajectory.tsx',
    'components/ai/SessionLedgerView.tsx',
    'components/ai/bootEstimate.ts',
  ];

  it('源码：运行那一行的文案层里没有任何「预计 / 还需 / 还要」', () => {
    FILES.forEach((rel) => {
      const src = stripComments(read(rel));
      expect(src, rel).not.toMatch(/预计/);
      expect(src, rel).not.toMatch(/还需/);
      expect(src, rel).not.toMatch(/还要/);
    });
  });

  it('DOM：运行中只有已用时，页面上找不到「预计」二字', () => {
    render(
      <MessageTimelineBlock
        timeline={[{ kind: 'thinking', text: '' }]}
        isDark={false}
        isStreaming
        contentClassName="ai-message-content"
      />,
    );
    const live = screen.getByTestId('assistant-live-status');
    expect(live.textContent).toContain('已用时');
    expect(live.textContent).not.toMatch(/预计|还剩|还需/);
    expect(document.body.textContent || '').not.toMatch(/预计/);
  });
});

describe('T-442 ⑤ 工具行去掉耗时（账本里保留）', () => {
  it('DOM：工具行不渲染 duration —— 没有秒数、没有「秒」字、没有 duration 元素', () => {
    const item: MessageTimelineItem = {
      kind: 'tool',
      call: {
        id: 'call-ok',
        name: 'lzh_read_chapter',
        status: 'success',
        summary: '读取第 3 章',
        result: '正文…',
        duration_ms: 1500,
      } as never,
    };
    render(<MessageTimelineBlock timeline={[item]} isDark={false} contentClassName="ai-message-content" />);
    const row = screen.getByTestId('assistant-step-tool');
    expect(row.textContent || '').not.toContain('1.5');
    expect(row.textContent || '').not.toContain('1500');
    expect(row.textContent || '').not.toContain('秒');
    expect(document.querySelector('[data-testid*="duration"]')).toBeNull();
    // 但这条调用本身还在（不是把整行删了）
    expect(screen.getByTestId('assistant-step-tool-name').textContent).toBe('lzh_read_chapter');
  });
});

describe('T-442 联网只有一个变量', () => {
  beforeEach(() => {
    try { window.localStorage.clear(); } catch { /* 没有存储就只测会话内 */ }
    __resetWebSearchModeForTest();
  });

  it('源码：全仓只有一个联网开关真源（存储键字面量只出现在共享件里）', () => {
    const hits = sourceFiles().filter((file) => readFileSync(file, 'utf-8').includes("'ai_panel_web_search'"));
    // 允许的第二处（T-476 设置导出/导入）：utils/settingsPortable.ts 声明 WEB_SEARCH_MODE_KEY。
    // 为什么允许：那是纯函数模块，不该为了读一个键把 React+antd 的 UI 栈拉进 utils；
    // 它的漂移由 settingsPortable.test.tsx「WEB_SEARCH_MODE_KEY === 共享件导出的
    // WEB_SEARCH_STORAGE_KEY」逐字钉死（改任何一边都会红）—— 守卫没被删掉，只是从
    // 「只许出现一次」挪到「两处必须同值」。这里放行，不是漏网。
    expect(hits.map((p) => p.replace(/\\/g, '/').split('/src/').pop())).toEqual([
      'components/ai/ComposerWebSearchToggle.tsx',
      'utils/settingsPortable.ts',
    ]);
    // 第二个真源一旦出现就会被上面这条打回去：任何自造的键都不许带 websearch 语义
    const ownKeys = sourceFiles()
      .filter((file) => !file.endsWith('ComposerWebSearchToggle.tsx'))
      .filter((file) => /localStorage\.(get|set)Item\([^)]*web.?search/i.test(readFileSync(file, 'utf-8')));
    expect(ownKeys).toEqual([]);
  });

  it('源码：三处面板 + 创作面板的宿主都从共享件取同一个开关，请求都走 web_search 字段', () => {
    const files = {
      global: stripComments(read('components/GlobalAIAssistant.tsx')),
      incubation: stripComments(read('components/incubation/AICopilotPanel.tsx')),
      editor: stripComments(read('views/editor/ChapterEditor.tsx')),
    };
    Object.entries(files).forEach(([name, src]) => {
      expect(src, name).toContain('useWebSearchMode');
      expect(src, name).toContain('webSearch: webSearchPayload(webSearchMode)');
    });
    // 创作面板本身只收 prop（同一份真值往下传），不自己再存一份
    const panel = stripComments(read('views/editor/AIChatPanel.tsx'));
    expect(panel).toContain('webSearchMode: WebSearchMode');
    expect(panel).not.toContain('useWebSearchMode');
  });

  it('真跑共享件：切一处 → 另外两处立刻同值，且本地只落一个键', () => {
    function Consumer({ id }: { id: string }) {
      const [mode, setMode] = useWebSearchMode();
      return (
        <button
          type="button"
          data-testid={id}
          data-mode={mode}
          onClick={() => setMode(nextWebSearchMode(mode))}
        >
          {mode}
        </button>
      );
    }
    render(
      <>
        <Consumer id="panel-global" />
        <Consumer id="panel-incubation" />
        <Consumer id="panel-editor" />
      </>,
    );
    const modeOf = (id: string) => screen.getByTestId(id).getAttribute('data-mode');
    expect([modeOf('panel-global'), modeOf('panel-incubation'), modeOf('panel-editor')]).toEqual(['auto', 'auto', 'auto']);

    // 全局面板切到「强制」⇒ 另外两处立刻同值（不是各存一份再对不上）
    act(() => { fireEvent.click(screen.getByTestId('panel-global')); });
    expect([modeOf('panel-global'), modeOf('panel-incubation'), modeOf('panel-editor')]).toEqual(['on', 'on', 'on']);
    expect(window.localStorage.getItem(WEB_SEARCH_STORAGE_KEY)).toBe('on');
    // 整个 localStorage 里只有这一个键（没有第二个联网开关）
    expect(Object.keys(window.localStorage)).toEqual([WEB_SEARCH_STORAGE_KEY]);

    // 孵化面板再切到「关」⇒ 三处同步跟过去
    act(() => { fireEvent.click(screen.getByTestId('panel-incubation')); });
    expect([modeOf('panel-global'), modeOf('panel-incubation'), modeOf('panel-editor')]).toEqual(['off', 'off', 'off']);

    // 三个面板提交的请求体走同一个映射（auto 不表态 / on 强制 / off 关闭）
    expect(webSearchPayload('auto' as WebSearchMode)).toBeUndefined();
    expect(webSearchPayload('on' as WebSearchMode)).toBe(true);
    expect(webSearchPayload('off' as WebSearchMode)).toBe(false);
  });

  it('刷新后一致：单例冷启动后仍从同一个键读回同一个值', () => {
    window.localStorage.setItem(WEB_SEARCH_STORAGE_KEY, 'on');
    __resetWebSearchModeForTest(); // 等价于刷新页面后的冷启动
    expect(readWebSearchMode()).toBe('on');
    __resetWebSearchModeForTest();
    expect(readWebSearchMode()).toBe('on');
  });
});

// @vitest-environment jsdom
/**
 * T-329 —— 三个 AI 面板（全局 / 封面停靠 / 孵化）外观与信息结构的统一闸门。
 *
 * 用户实测原话：「三个ai面板中都出现布局不合理，功能按钮图标与实际功能不匹配，
 * 功能按钮无明显注释，按钮布局不合理，面板信息混乱，风格不统一」。
 *
 * 本文件锁四件事（对应交付里的 a/b/c/d/e）：
 *   a. 分区顺序：header → tools → conversation → composer，三处同序（DOM 断言 + 源码断言）；
 *   b. 没有裸图标：每颗只有图标的按钮都得有 aria-label / tooltip（源码 + 运行时两遍）；
 *   c. 同一功能同一名字同一图标：文案只从 plainCopy / 共享目录取，面板里不许再写字面量；
 *   d. 危险操作（新对话 / 清空）必须二次确认。
 * 另有 f：320px 窄面板的降级规则（jsdom 不排版，只能断言规则本身，像素由真浏览器验）。
 *
 * 「封面停靠」与「全局」是同一个组件（MainLayout 在 /cover 上渲染的就是它），
 * 因此这里作为两个入口断言同一份源码：位置不同、实现不许再分叉。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import { AssistantShell } from '@/components/ai/AssistantShell';
import {
  AI_PANEL_REGION_ORDER,
  AiPanelTitle,
  AiPanelModelBar,
  AiPanelToolGroup,
  AiPanelComposerRow,
  AiPanelSendButton,
  readAiPanelRegionOrder,
} from '@/components/ai/AiPanelAnatomy';
import { ASSISTANT_HEADER_TOOLS, destructiveHeaderTools } from '@/components/ai/AssistantHeaderTools';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import AICopilotPanel from '@/components/incubation/AICopilotPanel';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

vi.mock('@/api/incubate', () => ({
  runAssistantChat: vi.fn(async () => 'AI 回复'),
  runAssistant: vi.fn(),
}));

const SRC = resolve(__dirname, '../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');
/** 去掉注释：只扫真正会渲染的代码，注释里允许写内部叫法 */
const stripComments = (src: string) =>
  src
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, '')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '');

const PANELS = {
  全局: 'components/GlobalAIAssistant.tsx',
  封面停靠: 'components/GlobalAIAssistant.tsx',
  孵化: 'components/incubation/AICopilotPanel.tsx',
} as const;

/** 某处串在源码里出现几次 */
const occurrences = (src: string, needle: string) => src.split(needle).length - 1;

/** 抽出源码里每个 <svg …>…</svg> 块（本仓库没有嵌套 svg） */
const svgBlocks = (src: string) => src.match(/<svg\b[\s\S]*?<\/svg>/g) ?? [];

/** 递归列出某目录下的生产源码（跳过 __tests__ 与 *.test.* / *.spec.*） */
function prodSources(relDir: string): string[] {
  const out: string[] = [];
  const walk = (abs: string, rel: string) => {
    for (const entry of readdirSync(abs, { withFileTypes: true })) {
      if (entry.name === '__tests__' || entry.name === 'node_modules') continue;
      const childAbs = resolve(abs, entry.name);
      const childRel = rel + '/' + entry.name;
      if (entry.isDirectory()) walk(childAbs, childRel);
      else if (/\.(tsx?|jsx?)$/.test(entry.name) && !/\.(test|spec)\./.test(entry.name)) {
        out.push(childRel);
      }
    }
  };
  walk(resolve(SRC, relDir), relDir);
  return out.sort();
}

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

function minimalProject(): IncubationProject {
  return {
    project_id: 'ip_t329',
    current_stage: 'world',
    blueprint: { channel: 'male', category: '都市高武' },
    stage_contents: { world: { fields: { cognition: '单一变量推演' } } },
    ai_content: {},
    ai_versions: {},
    user_versions: {},
    stage_progress: {},
    source_processing_status: {},
    selected_sources: [],
    created_at: '2026-09-30T00:00:00.000Z',
    updated_at: '2026-09-30T00:00:00.000Z',
  } as unknown as IncubationProject;
}
const autoSave = () =>
  ({ schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() }) as unknown as
    ReturnType<typeof useAutoSaveIncubation>;

/** 按真实面板的接法装一台「壳」：三个分区槽都填上，仅用于测分区顺序与窄面板规则 */
function renderShellHarness(width: number) {
  return render(
    <AssistantShell
      width={width}
      onClose={() => {}}
      title={<AiPanelTitle context="封面创作" />}
      statusSlot={<AiPanelModelBar isDark={false} modelId="m-1" showStatus={false} />}
      toolsSlot={
        <AiPanelToolGroup
          testId="harness-tools"
          ariaLabel="AI 助手工具"
          primary={[
            { key: 'a', label: '引用上下文', hint: '把当前章节带进这次提问', onClick: () => {} },
            { key: 'b', label: '联网搜索', hint: '让它自己决定要不要查资料', onClick: () => {} },
          ]}
          more={[{ key: 'c', label: '操作权限', hint: '看它能动什么', onClick: () => {} }]}
        />
      }
      composer={
        <AiPanelComposerRow
          left={<span>附件</span>}
          right={
            <AiPanelSendButton
              sendLabel="发送"
              stopLabel="停止生成"
              sendHint="把这条发出去"
              stopHint="停在这里"
              onClick={() => {}}
            />
          }
        />
      }
    >
      <div />
    </AssistantShell>,
  );
}

afterEach(async () => {
  cleanup();
  await new Promise((r) => setTimeout(r, 0));
});

describe('a 分区顺序：三处同一套（DOM 顺序断言，参数化三例）', () => {
  it('全局面板：源码按壳的四个槽接，且不自己画分区', () => {
    const src = stripComments(read(PANELS.全局));
    // T-343：模型控件搬进输入区后，statusSlot 这个槽不再被使用（顶栏没有模型控件了）
    for (const slot of ['title=', 'toolsSlot=', 'composer=']) {
      expect(src, '全局面板缺 ' + slot).toContain(slot);
    }
    expect(src, '顶栏又长出了状态/模型槽').not.toContain('statusSlot=');
    // 分区标记由壳统一打；面板自己再打一遍就会出现两套顺序
    expect(src).not.toContain('data-ai-region');
  });

  it('封面停靠：用的就是同一份全局组件（不许另起一份停靠布局）', () => {
    const src = stripComments(read(PANELS.封面停靠));
    expect(src).toContain("from './ai/AssistantShell'");
    expect(src).toContain("from './ai/AiPanelAnatomy'");
    expect(src).toContain('<AiPanelToolGroup');
  });

  it('孵化面板：DOM 里的分区顺序 === AI_PANEL_REGION_ORDER', () => {
    useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
    render(
      <MemoryRouter>
        <App>
          <AICopilotPanel project={minimalProject()} isDark autoSave={autoSave()} />
        </App>
      </MemoryRouter>,
    );
    const shell = document.querySelector('[data-ai-assistant-shell]') as HTMLElement;
    expect(shell).toBeTruthy();
    expect(readAiPanelRegionOrder(shell)).toEqual([...AI_PANEL_REGION_ORDER]);
  });
});

describe('b 无裸图标：只有图标的按钮必须有可读名字', () => {
  /** 抓出源码里每一处 <button …> 开标签（含跨行属性） */
  function buttonTags(src: string): string[] {
    const out: string[] = [];
    const re = /<button\b/g;
    let m: RegExpExecArray | null;
    while ((m = re.exec(src))) {
      // 花括号配平扫描到该开标签的真正 '>'（属性里有箭头函数）
      let depth = 0;
      let i = m.index + '<button'.length;
      for (; i < src.length; i += 1) {
        const ch = src[i];
        if (ch === '{') depth += 1;
        else if (ch === '}') depth -= 1;
        else if (ch === '>' && depth === 0) break;
      }
      out.push(src.slice(m.index, i + 1));
    }
    return out;
  }

  it('三个面板（含共享零件）里没有「既无文字、也无 aria-label/tooltip」的按钮', () => {
    const files = [
      'components/GlobalAIAssistant.tsx',
      'components/incubation/AICopilotPanel.tsx',
      'components/ai/AiPanelAnatomy.tsx',
      'components/ai/AssistantHeaderTools.tsx',
      'components/ai/AssistantShell.tsx',
    ];
    const offenders: string[] = [];
    for (const rel of files) {
      const src = stripComments(read(rel));
      for (const tag of buttonTags(src)) {
        const named =
          /aria-label=/.test(tag) || /\btitle=/.test(tag) || /data-tooltip=/.test(tag);
        // 有可见文案的按钮（children 在下一个尖括号里）不算裸图标：本函数只判开标签，
        // 因此这里只对「开标签里出现 icon= 的」严格要求可读名字。
        const hasIcon = /icon=\{/.test(tag);
        if (hasIcon && !named) offenders.push(rel + ' → ' + tag.replace(/\s+/g, ' ').slice(0, 120));
      }
    }
    expect(offenders).toEqual([]);
  });

  it('运行时：孵化面板每颗按钮都能被读屏念出来', () => {
    useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
    render(
      <MemoryRouter>
        <App>
          <AICopilotPanel project={minimalProject()} isDark autoSave={autoSave()} />
        </App>
      </MemoryRouter>,
    );
    const shell = document.querySelector('[data-ai-assistant-shell]') as HTMLElement;
    const nameless = [...shell.querySelectorAll('button')].filter((b) => {
      const text = (b.textContent || '').trim();
      return (
        text.length === 0 &&
        !b.getAttribute('aria-label') &&
        !b.getAttribute('title') &&
        !b.getAttribute('data-tooltip')
      );
    });
    expect(nameless.map((b) => b.outerHTML.slice(0, 120))).toEqual([]);
  });
});

describe('c 同一功能三处同一个名字、同一个图标', () => {
  it('发送 / 停止 / 附件 的文案只在 plainCopy 里定义，面板只引用常量', () => {
    /* T-375 之后这三个按钮不再由面板各画一个：整块输入卡换成了共享件 ComposerBar。
       断言跟着搬到新落点，强度不降——两段都要成立：
         · 共享件只从 plainCopy 取这三个词（唯一真源还在）；
         · 面板必须真的用这份共享件，且自己一个「发送」字面量都不许写。 */
    const composer = stripComments(read('components/ai/ComposerBar.tsx'));
    for (const constName of ['AI_PANEL_SEND', 'AI_PANEL_STOP', 'AI_PANEL_ATTACH']) {
      expect(composer, '共享输入卡没有引用 ' + constName).toContain(constName);
    }
    for (const rel of [PANELS.全局, PANELS.孵化]) {
      const src = stripComments(read(rel));
      expect(src, rel + ' 没有用共享输入卡 ComposerBar').toContain('<ComposerBar');
      // 面板里不许再写一份「发送」字面量当按钮文案
      expect(src, rel + ' 又写了一份发送文案').not.toMatch(/sendLabel=["']发送["']/);
    }
  });

  it('发送按钮的图标只在共享零件里出现一次（面板不许各画一个纸飞机）', () => {
    /* T-413：本用例锁的是「发送图标只定义一次、面板不许自绘」，**不是某一版几何**。
       T-402 把图标换成 16 网格本体几何（空闲 = 上箭头，生成中 = 圆角方块）之后，
       旧断言（在源码里找 polyline points="6 11 12 5 18 11"）随几何一起过期。
       下面四层判据都与具体路径数据无关，几何再改也照样成立：
         ① 共享件里发送控件只有一份（一颗按钮 + 两态图标各一次，两态仍由忙碌分支切换）；
         ② 全仓生产代码只有共享件拥有这两种图标（别处再来一份 = 分叉）；
         ③ 面板不自绘：既不写图标标记，也不碰输入区图标网格（16 网格归共享件）；
         ④ 运行时：整屏发送图标恰好一颗，且是共享件那颗、图形都带 data-icon。 */
    const anatomy = stripComments(read('components/ai/AiPanelAnatomy.tsx'));

    // ①
    expect(occurrences(anatomy, 'data-icon-button="send"'), '发送按钮在共享件里定义了多次').toBe(1);
    expect(occurrences(anatomy, 'data-icon="send"'), '空闲态（发送）图标定义了多次').toBe(1);
    expect(occurrences(anatomy, 'data-icon="stop"'), '生成中（停止）图标定义了多次').toBe(1);
    // 两态由同一颗按钮的忙碌分支切换：这条契约与几何无关
    expect(anatomy, '发送/停止不再由同一个忙碌分支切换').toContain(
      "data-action={streaming ? 'stop' : 'send'}",
    );
    expect(anatomy, '图标按钮丢了无障碍名').toMatch(/aria-label=\{label\}/);

    // ②
    const owners = prodSources('components').filter((rel) => {
      const src = stripComments(read(rel));
      return (
        src.includes('data-icon="send"') ||
        src.includes('data-icon="stop"') ||
        src.includes('data-icon-button="send"')
      );
    });
    expect(owners, '发送图标在共享件之外又被定义了一份').toEqual([
      'components/ai/AiPanelAnatomy.tsx',
    ]);

    // ③
    for (const rel of [PANELS.全局, PANELS.孵化]) {
      const src = stripComments(read(rel));
      for (const marker of [
        'data-icon="send"',
        'data-icon="stop"',
        'data-icon-button="send"',
        'data-ai-capability="send"',
      ]) {
        expect(src, rel + ' 自己拼了一颗发送按钮').not.toContain(marker);
      }
      /* 面板自绘的图形一律是 24 网格的装饰图标（白名单，不是黑名单）：
         发送/停止画在共享件的 16 网格上，面板里出现任何非 24 网格的 svg ——
         包括整段照抄过来的发送几何 —— 都说明它自己画了一颗输入区图标。 */
      const offGrid = svgBlocks(src)
        .filter((b) => !/viewBox="0 0 24 24"/.test(b))
        .map((b) => b.replace(/\s+/g, ' ').slice(0, 120));
      expect(offGrid, rel + ' 自己画了发送图标').toEqual([]);
    }

    // ④
    useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
    render(
      <MemoryRouter>
        <App>
          <AICopilotPanel project={minimalProject()} isDark autoSave={autoSave()} />
        </App>
      </MemoryRouter>,
    );
    const row = document.querySelector('[data-ai-capability="composer-row"]') as HTMLElement;
    expect(row, '输入区不在，判据无从生效').toBeTruthy();
    // 输入区里的每个图形都带 data-icon ⇒ 都来自共享件，没有手画的
    const unmarked = [...row.querySelectorAll('svg')].filter((s) => !s.getAttribute('data-icon'));
    expect(unmarked.map((s) => s.outerHTML.slice(0, 120)), '输入区里有手画的图形').toEqual([]);
    const sendButtons = document.body.querySelectorAll('[data-ai-capability="send"]');
    expect(sendButtons.length, '同一屏上出现了多颗发送按钮').toBe(1);
    // 发送/生成中图标整屏各只有一份（空闲态渲染的是 send，没有 stop）
    expect(document.body.querySelectorAll('[data-icon="send"]').length, '发送图标出现了多份').toBe(1);
    expect(document.body.querySelectorAll('[data-icon="stop"]').length, '不该同时画出停止图标').toBe(0);
    expect(
      document.body.querySelector('[data-icon="send"]')!.closest('[data-ai-capability="send"]'),
      '发送图标长在了共享发送按钮之外',
    ).toBeTruthy();
  });

  it('头部工具（新对话 / 清空）三处同源：面板只报 id，不写图标与提示', () => {
    for (const rel of [PANELS.全局, PANELS.孵化]) {
      const src = stripComments(read(rel));
      // 全局面板走相对路径、孵化面板走别名，同一份目录
      const hasSharedImport =
        src.includes("from './ai/AssistantHeaderTools'") ||
        src.includes("from '@/components/ai/AssistantHeaderTools'");
      expect(hasSharedImport, rel + ' 没有引用共享头部工具目录').toBe(true);
      const m = src.match(/tools=\{\[([^\]]*)\]\}/);
      expect(m, rel + ' 没有用 tools={[...]} 报工具清单').toBeTruthy();
      const ids = (m![1].match(/'[a-zA-Z]+'/g) ?? []).map((s) => s.replace(/'/g, ''));
      expect(ids.length).toBeGreaterThan(0);
      for (const id of ids) expect(Object.keys(ASSISTANT_HEADER_TOOLS)).toContain(id);
    }
    // 全局面板那颗「叉」图标（原本画的是垃圾桶却干着新对话的事）已经没了
    const global = stripComments(read(PANELS.全局));
    expect(global).not.toContain('title="清空对话"');
    expect(global).not.toContain('title="新对话"');
  });
});

describe('d 危险操作必须先确认', () => {
  it('目录里「新对话 / 清空」都带完整确认文案，三处面板共用这一份', () => {
    const destructive = destructiveHeaderTools().map((s) => s.id).sort();
    expect(destructive).toEqual(['clear', 'newChat']);
    for (const spec of destructiveHeaderTools()) {
      expect(spec.destructive?.title.length).toBeGreaterThan(4);
      expect(spec.destructive?.okText.length).toBeGreaterThan(1);
    }
  });

  it('全局面板接的 newChat 就是目录里那条会丢草稿的（没有第二颗裸的「清空」）', () => {
    const src = stripComments(read(PANELS.全局));
    // T-458：头部补齐了「复制全部 / 统计 / 刷新」，这条守卫的意图是
    // 「newChat 必须来自共享目录、且目录里那条会丢草稿的」，不是钉死整张清单
    expect(src).toMatch(/tools=\{\[[^\]]*'newChat'[^\]]*\]\}/);
    // 手写那一排（.ai-panel-actions + 内联 svg）已经整块消失
    expect(src).not.toContain('className="ai-panel-actions"');
    expect(src).not.toContain('ai-panel-btn');
  });

  it('孵化面板的「清空」仍走 Popconfirm（确认框文案来自目录/面板，不是一次点击生效）', () => {
    const src = stripComments(read(PANELS.孵化));
    expect(src).toMatch(/<Popconfirm[\s\S]{0,200}清空/);
  });
});

describe('f 窄面板 320px：降级规则齐全（像素级由真浏览器验，jsdom 不排版）', () => {
  it('320px → density=narrow：面板名只看得到「AI 助手」，模型胶囊有上限，工具区自动折行', () => {
    renderShellHarness(320);
    const shell = document.querySelector('[data-ai-assistant-shell]') as HTMLElement;
    expect(shell.style.width).toBe('320px');
    // 上下文（· 封面创作）在窄面板下不渲染：它会把头部挤出行外
    expect(screen.queryByTestId('ai-panel-title-context')).toBeNull();
    // 模型胶囊有宽度上限（否则长模型名会把头部推到溢出）
    const modelBar = screen.getByTestId('ai-panel-model-bar');
    expect(modelBar.style.maxWidth).toBe('150px');
    // 工具区折行而不是横向滚
    const toolbar = screen.getByTestId('harness-tools');
    expect(toolbar.style.flexWrap).toBe('wrap');
  });

  it('孵化面板：宽度只由壳决定，落到窄区间时同样走降级规则', () => {
    // store 对宽度有上下限（被夹到下限是正常的：拖不出更窄的面板）
    useGlobalAIAssistantStore.getState().setPanelWidth(320);
    useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);
    render(
      <MemoryRouter>
        <App>
          <AICopilotPanel project={minimalProject()} isDark autoSave={autoSave()} />
        </App>
      </MemoryRouter>,
    );
    const shell = document.querySelector('[data-ai-assistant-shell]') as HTMLElement;
    // 宽度只有一个来源：壳的 width === 壳的 minWidth，面板自己没有第二套宽度
    expect(shell.style.width).toBe(shell.style.minWidth);
    expect(Number(shell.style.width.replace('px', ''))).toBeLessThanOrEqual(700);
    expect(screen.queryByTestId('ai-panel-title-context')).toBeNull();
    const toolbar = screen.getByTestId('incubation-quick-commands');
    expect(toolbar.style.flexWrap).toBe('wrap');
  });

  it('输入区在窄面板下也不许横溢：附件/发送都是 flexShrink:0，中间那截才让位', () => {
    renderShellHarness(320);
    const row = document.querySelector('[data-composer-row="1"]') as HTMLElement;
    expect(row).toBeTruthy();
    expect(row.style.minWidth).toBe('0px');
  });
});

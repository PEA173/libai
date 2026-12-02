// @vitest-environment jsdom
/**
 * T-213 · 图标 / 功能对不上 —— 闸门。
 *
 * 用户原话：「一眼看不出用途的控件直接删，你这不是一刀切么？」「多少按钮没有明显注释，
 * 图标和功能完全没关联」。所以这里锁的不是「删了几颗」，而是四件事：
 *   a. 纯图标控件必须有可读名（aria-label / tooltip），缺一即红；
 *   b. 提示必须写「点了会发生什么」，不许是一个名词、也不许夹内部术语；
 *   c. 同一功能在不同面板里名字只有一个来源（面板不许各写一份）；
 *   d. 会丢东西的动作必须先弹确认框；
 *   f. 一排近义 chip 的提示必须两两不同，且写清适用场景；
 *   g. 一排 chip 不许靠横向滚动把最后一项切在可视区外。
 *
 * 反向验证：摘掉任一纯图标控件的 aria-label / data-tooltip ⇒ a 变红（见交付说明）。
 *
 * 变更记录（T-268）：d 里原先断言源码含「不能一键撤回」——那是 **T-220 之前**的文案。
 * T-220 已把口径改成「转完还能改 / 想重做可另存一份新项目」，那句只剩在注释里，
 * 被本文件的 stripComments 剥掉 ⇒ 旧断言恒假（不是产品坏了）。现改为守同一条语义的
 * 现在时态：点「一键转正式书架」只开预览框（不直接建书），框里写明不公开 + 转完还能改。
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import fs from 'node:fs';
import path from 'node:path';
import {
  ASSISTANT_HEADER_TOOLS,
  ASSISTANT_HEADER_TOOL_ORDER,
  assistantHeaderToolList,
  destructiveHeaderTools,
  headerToolConfirmProps,
  AssistantHeaderTools,
} from '../ai/AssistantHeaderTools';
import {
  CREATIVE_BODY_COMMANDS,
  QuickCommandRow,
  quickCommandTooltip,
} from '../ai/QuickCommandRow';
import { CONVERT_TO_NOVEL_CONSEQUENCE } from '@/design-system/copy/plainCopy';

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = ROStub;
(globalThis as unknown as { matchMedia: unknown }).matchMedia = (query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener() {},
  removeListener() {},
  addEventListener() {},
  removeEventListener() {},
  dispatchEvent() {
    return false;
  },
});

const SRC = path.resolve(__dirname, '../..');
const read = (rel: string) => fs.readFileSync(path.resolve(SRC, rel), 'utf8');

/** 去掉注释：内部叫法允许留在注释里，不许出现在界面文本里 */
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

/**
 * 从 `<Button` 开始扫到它的开标签结束：只有「自闭合」才是纯图标按钮（没有 children）。
 * 不能用正则一把梭：`icon={<X />}` 里也有 `/>`，非贪婪匹配会在图标处提前截断。
 */
function iconOnlyButtons(rel: string): string[] {
  const src = stripComments(read(rel));
  const out: string[] = [];
  let i = src.indexOf('<Button');
  while (i !== -1) {
    let depth = 0;
    let quote: string | null = null;
    let j = i + '<Button'.length;
    for (; j < src.length; j += 1) {
      const ch = src[j];
      if (quote) {
        if (ch === quote) quote = null;
        continue;
      }
      if (ch === "'" || ch === '"' ) { quote = ch; continue; }
      if (ch === '{') depth += 1;
      else if (ch === '}') depth -= 1;
      else if (ch === '>' && depth === 0) break;
    }
    const tag = src.slice(i, j + 1);
    if (tag.trimEnd().endsWith('/>') && !tag.includes('aria-label') && !tag.includes('title=')) {
      out.push(rel + ': ' + tag.split('\n')[0].trim());
    }
    i = src.indexOf('<Button', j);
  }
  return out;
}

const AUDITED_ICON_FILES = [
  'components/incubation/ProjectActionMenu.tsx',
  'components/incubation/SourcePanel.tsx',
  'components/incubation/IncubationFooter.tsx',
  'views/incubation/IncubationWorkspace.tsx',
];

const INTERNAL_TERMS = [
  /T-\d{3}/,
  /§/,
  /PLUGIN/,
  /扩展能力/,
  /不附和/,
  /Plan Mode/,
  /Artifact Canvas/,
  /[A-Za-z]{2,}/,
  /已下线/,
  /兼容层/,
  /迁移/,
];

/** 「写的是动作而不是名词」：至少含一个动词，且整体够长 */
const VERBS = [
  '开', '看', '查', '搜', '清', '让', '切', '存', '找', '给', '做', '收', '换',
  '体', '关', '发', '写', '诊', '检', '展', '删', '转', '打', '按', '加', '导',
  '列', '动', '退', '返', '改',
];
const hasVerb = (s: string) => VERBS.some((v) => s.includes(v));

afterEach(() => {
  cleanup();
});

describe('a · 纯图标控件必须有可读名（aria-label + tooltip）', () => {
  it('头部工具目录渲染出来的每颗按钮都有 aria-label 与 tooltip 文案', () => {
    render(<AssistantHeaderTools tools={ASSISTANT_HEADER_TOOL_ORDER} handlers={{}} />);
    const buttons = Array.from(
      screen.getByTestId('assistant-header-tools').querySelectorAll('button'),
    );
    expect(buttons.length).toBe(ASSISTANT_HEADER_TOOL_ORDER.length);
    const missing: string[] = [];
    for (const b of buttons) {
      const label = (b.getAttribute('aria-label') ?? '').trim();
      const tip = (b.getAttribute('data-tooltip') ?? '').trim();
      if (label.length < 4 || tip.length < 4) missing.push(b.getAttribute('data-tool') ?? '?');
    }
    expect(missing, '这些工具缺可读名：' + missing.join(', ')).toEqual([]);
  });

  it('每颗按钮的悬停提示都真的挂在 tooltip 上（不是只有 aria-label）', () => {
    render(<AssistantHeaderTools tools={ASSISTANT_HEADER_TOOL_ORDER} handlers={{}} />);
    for (const b of Array.from(
      screen.getByTestId('assistant-header-tools').querySelectorAll('button'),
    )) {
      const id = b.getAttribute('data-tool') as keyof typeof ASSISTANT_HEADER_TOOLS;
      expect(b.getAttribute('data-tooltip')).toBe(ASSISTANT_HEADER_TOOLS[id].tooltip);
    }
  });

  it('动作 chip 每颗都有 aria-label 与 title', () => {
    render(<QuickCommandRow commands={CREATIVE_BODY_COMMANDS} onPick={() => {}} />);
    for (const cmd of CREATIVE_BODY_COMMANDS) {
      const chip = screen.getByTestId('quick-command-' + cmd.key);
      expect((chip.getAttribute('aria-label') ?? '').length).toBeGreaterThan(8);
      expect(chip.getAttribute('title')).toBe(quickCommandTooltip(cmd));
    }
  });

  it('审计过的界面里，没有「只有图标、既无 aria-label 又无 title」的按钮', () => {
    const bad = AUDITED_ICON_FILES.flatMap(iconOnlyButtons);
    expect(bad, '这些纯图标按钮没有可读名：\n' + bad.join('\n')).toEqual([]);
  });
});

describe('b · 提示写「会发生什么」，不许是名词、不许夹内部术语', () => {
  const allTips = assistantHeaderToolList().flatMap((s) =>
    [s.tooltip, s.tooltipActive].filter(Boolean) as string[],
  );

  it('每条提示都够长、含动词', () => {
    for (const tip of allTips) {
      // 判据就是用户原话：「长度 < 6 且没有动词」才算单词名词
      expect(tip.trim().length, '提示过短：' + tip).toBeGreaterThanOrEqual(4);
      expect(
        tip.trim().length >= 6 || hasVerb(tip),
        '提示既短又不像动作（疑似单词名词）：' + tip,
      ).toBe(true);
    }
  });

  it('提示与确认框里 0 内部术语', () => {
    const texts = [
      ...allTips,
      ...assistantHeaderToolList().flatMap((s) =>
        s.destructive
          ? [s.destructive.title, s.destructive.identity, s.destructive.consequence, s.destructive.warning, s.destructive.okText]
          : [],
      ),
    ];
    for (const text of texts) {
      for (const re of INTERNAL_TERMS) {
        expect(text, '"' + text + '" 命中内部术语 ' + re).not.toMatch(re);
      }
    }
  });

  it('chip 提示同样是人话，且都写了「适合」场景', () => {
    for (const cmd of CREATIVE_BODY_COMMANDS) {
      const tip = quickCommandTooltip(cmd);
      expect(tip).toContain('适合：');
      expect(hasVerb(tip)).toBe(true);
      for (const re of INTERNAL_TERMS) expect(tip).not.toMatch(re);
    }
  });
});

describe('c · 同一功能跨面板只有一个名字来源', () => {
  it('三个面板的头部工具 id 全部来自目录（面板里没有自造 id）', () => {
    const panels = [
      'components/incubation/AICopilotPanel.tsx',
      'views/editor/ChapterEditor.tsx',
    ];
    for (const rel of panels) {
      const src = stripComments(read(rel));
      const m = src.match(/tools=\{\[([^\]]*)\]\}/);
      expect(m, rel + ' 没有用 tools={[...]} 报工具清单').toBeTruthy();
      const ids = (m![1].match(/'[a-zA-Z]+'/g) ?? []).map((s) => s.replace(/'/g, ''));
      expect(ids.length).toBeGreaterThan(0);
      for (const id of ids) expect(ASSISTANT_HEADER_TOOL_ORDER as readonly string[]).toContain(id);
    }
  });

  it('已接线的两处面板不许自己写提示文案（提示只能来自目录）', () => {
    const wiredTips = assistantHeaderToolList().flatMap((s) =>
      [s.tooltip, s.tooltipActive].filter(Boolean) as string[],
    );
    for (const rel of ['components/incubation/AICopilotPanel.tsx', 'views/editor/ChapterEditor.tsx']) {
      const src = stripComments(read(rel));
      for (const tip of wiredTips) {
        expect(src, rel + ' 里出现了目录里的提示原文「' + tip + '」——说明面板又自己写了一份').not.toContain(tip);
      }
    }
  });

  it('「新对话」这一块文字标签只在目录里定义一次', () => {
    expect(ASSISTANT_HEADER_TOOLS.newChat.label).toBe('新对话');
    for (const rel of ['components/incubation/AICopilotPanel.tsx', 'views/editor/ChapterEditor.tsx']) {
      expect(stripComments(read(rel))).not.toContain("label: '新对话'");
    }
  });
});

describe('d · 会丢东西的动作必须先弹确认框', () => {
  it('目录里会丢东西的两个工具都带完整确认文案', () => {
    const destructive = destructiveHeaderTools().map((s) => s.id).sort();
    expect(destructive).toEqual(['clear', 'newChat']);
    for (const spec of destructiveHeaderTools()) {
      const props = headerToolConfirmProps(spec, () => {});
      expect(props, spec.id + ' 没有确认框').toBeTruthy();
      expect(String(props!.title).length).toBeGreaterThan(4);
      expect(String(props!.okText).length).toBeGreaterThan(1);
      expect(props!.autoFocusButton).toBe('cancel');
    }
  });

  it('点「新对话」先出确认框，正文里说清会丢什么', async () => {
    const onNewChat = vi.fn();
    render(<AssistantHeaderTools tools={['newChat']} handlers={{ newChat: onNewChat }} />);
    fireEvent.click(screen.getByTestId('assistant-header-tools').querySelector('button')!);
    await waitFor(() => {
      expect(document.body.textContent).toContain(ASSISTANT_HEADER_TOOLS.newChat.destructive!.title);
    });
    expect(document.body.textContent).toContain(
      ASSISTANT_HEADER_TOOLS.newChat.destructive!.consequence,
    );
    expect(onNewChat, '确认之前不许真的执行').not.toHaveBeenCalled();
  });

  it('点「清空」先出确认框', async () => {
    const onClear = vi.fn();
    render(<AssistantHeaderTools tools={['clear']} handlers={{ clear: onClear }} />);
    fireEvent.click(screen.getByTestId('assistant-header-tools').querySelector('button')!);
    await waitFor(() => {
      expect(document.body.textContent).toContain(ASSISTANT_HEADER_TOOLS.clear.destructive!.title);
    });
    expect(onClear).not.toHaveBeenCalled();
  });

  it('删除项目走同一份不可逆确认（身份 + 代价 + 焦点在取消）', () => {
    const src = stripComments(read('components/incubation/ProjectActionMenu.tsx'));
    expect(src).toContain('confirmDestructive(');
    expect(src).toContain('projectDeleteSpec(');
  });

  it('「一键转正式书架」先弹预览框，框里写明不会公开、转完还能改', () => {
    const src = stripComments(read('components/incubation/IncubationBlueprintDock.tsx'));
    expect(src).toContain('一键转正式书架');
    // 点一下只开预览框：不许绕过确认直接建书
    expect(src).toContain('onClick={() => setPreviewOpen(true)}');
    expect(src).toMatch(/<Modal[\s\S]*?onOk=\{handleConvertToNovel\}/);
    expect(src).toContain('确认立即建书并导入设定');
    // 框里的后果说明挂在 Alert 上（点确认之前就看得到），文案取自唯一真源
    expect(src).toMatch(/<Alert[\s\S]*?description=\{CONVERT_TO_NOVEL_CONSEQUENCE\}/);
    expect(CONVERT_TO_NOVEL_CONSEQUENCE).toContain('不公开');
    expect(CONVERT_TO_NOVEL_CONSEQUENCE).toContain('不上传任何平台');
    expect(CONVERT_TO_NOVEL_CONSEQUENCE).toContain('之后可以随时在作品里改');
    // 反向锁：T-220 之后这句只许活在注释里，不许再回到界面文案
    expect(src, '「不能一键撤回」是 T-220 之前的旧文案，不许再出现在界面文案里').not.toContain(
      '不能一键撤回',
    );
  });

  it('「召开并推进首轮」需要二次确认（评审团面板）', () => {
    const src = stripComments(read('views/editor/SwarmRoundtablePanel.tsx'));
    expect(src).toContain('confirmRestart');
    expect(src).toContain('召开并推进首轮');
  });
});

describe('e · 清空对话在头部只剩一个入口', () => {
  it('目录里「清空消息」的语义只有一颗（另一颗是真重复才合并）', () => {
    const clearish = assistantHeaderToolList().filter(
      (s) => s.id === 'clear' || s.id === 'newChat',
    );
    expect(clearish).toHaveLength(2);
    expect(ASSISTANT_HEADER_TOOLS.clear.label).toBeUndefined();
    expect(ASSISTANT_HEADER_TOOLS.newChat.label).toBe('新对话');
  });

  /* T-329 改写（不是删除）：这段原来断言「冻结文件里还留着两条 clearMessages 入口，
     等 T-208 去合并」。T-329 直接把合并做了 —— 头部改走共享目录，只留「新对话」一个入口，
     铅笔/垃圾桶两颗点下去是同一个动作的问题随之消失。
     断言因此换成「合并已完成」，它守的东西不变：头部不许再有两个入口。 */
  it('全局面板：两条 clearMessages 入口已合并成一条', () => {
    const src = read('components/GlobalAIAssistant.tsx');
    // 只看头部那一块（headerActions → footerMeta），别把 clearMessages 的定义也算进去
    const headerStart = src.indexOf('headerActions={');
    const headerEnd = src.indexOf('footerMeta=', headerStart);
    const headerBlock = src.slice(headerStart, headerEnd === -1 ? undefined : headerEnd);
    const merges = (headerBlock.match(/clearMessages/g) ?? []).length;
    expect(merges, '头部应只剩一个清空 / 新对话入口').toBe(1);
    // 两颗各自手写 title 的裸图标都不在了（文案与确认改由共享目录给）
    expect(src).not.toContain('title="清空对话"');
    expect(src).not.toContain('title="新对话"');
  });
});

describe('f · 一排近义 chip 的提示两两不同，且说清适用场景', () => {
  it('提示两两不同', () => {
    const tips = CREATIVE_BODY_COMMANDS.map(quickCommandTooltip);
    expect(new Set(tips).size).toBe(tips.length);
  });

  it('适用场景两两不同', () => {
    const whens = CREATIVE_BODY_COMMANDS.map((c) => c.when);
    expect(new Set(whens).size).toBe(whens.length);
    for (const w of whens) expect(w.trim().length).toBeGreaterThan(6);
  });
});

describe('g · chip 行不许把最后一项切在可视区外', () => {
  it('换行而不是横向滚动', () => {
    render(<QuickCommandRow commands={CREATIVE_BODY_COMMANDS} onPick={() => {}} />);
    const row = screen.getByTestId('quick-command-row');
    expect(row.style.flexWrap).toBe('wrap');
    expect(row.style.overflow).toBe('visible');
    expect(row.style.overflowX).toBe('');
  });

  it('最后一项确实渲染在行内（不是被裁掉的）', () => {
    render(<QuickCommandRow commands={CREATIVE_BODY_COMMANDS} onPick={() => {}} />);
    const row = screen.getByTestId('quick-command-row');
    const chips = row.querySelectorAll('button');
    expect(chips.length).toBe(CREATIVE_BODY_COMMANDS.length);
    expect(chips[chips.length - 1]).toHaveTextContent(
      CREATIVE_BODY_COMMANDS[CREATIVE_BODY_COMMANDS.length - 1].short,
    );
  });
});

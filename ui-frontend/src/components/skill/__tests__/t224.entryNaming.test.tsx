// @vitest-environment jsdom
/**
 * T-224：把 T-223 排查表里剩下的 5 项同类问题收掉（名字 / 入口 / 机制各只有一份）。
 *
 * 依据 docs/t223-skill-entry-audit.md 第 4 节「全仓排查表」中 5 行「未做」：
 *   1) 孵化 AI 扫榜面板：第 7 个名字「配置扫榜与拆书提示词」+ 入口经 PromptEditModal
 *   2) 编辑器工具栏：「AI 增强策略设置」下拉项与工具按钮两处、同一个 setPolicyPanelOpen
 *   3) 跨页 · 模型配置中心：ModelSwitcherPanel「打开模型配置中心」 vs
 *      OllamaStatusPopover「打开模型库配置中心」——同一个 /ai/models
 *   4) 推荐频率：MemeSuggestCard tooltip「频率设置」 vs 弹层标题「推荐频率设置」；
 *      MemePanel tooltip 又是「推荐频率设置」
 *   5) SkillManagerPro 图例还在用退役叫法「内置/提示词技能」
 *
 * 反向验证见交付报告：把任一旧名字加回去 → f 红；编辑器加回第二处入口 → b 红。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, act, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

import {
  SKILL_SETTINGS,
  SKILL_SETTINGS_RETIRED_NAMES,
  MODEL_CONFIG_CENTER,
  MODEL_CONFIG_CENTER_RETIRED_NAMES,
  MEME_FREQUENCY_SETTINGS,
} from '@/design-system/copy/plainCopy';
import SkillSettingButton from '../SkillSettingButton';
import EditorToolbar from '@/views/editor/EditorToolbar';
import { getThemedColors } from '@/views/editor/editorTypes';

/* ── 环境桩：antd 在 jsdom 里需要这两样 ─────────────────────────── */
class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
if (!window.matchMedia) {
  (window as any).matchMedia = () => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  });
}

/* ── SkillSettingButton 的数据源（与后端 SKILL_USAGE_MAP 的 incubate 一致）── */
const USAGE = [
  { key: 'incubate', page: '孵化工作台', path: '/incubate', skills: [
    { id: 'incubate_ranking_scan', display_name: '孵化扫榜' },
    { id: 'incubate_stage_outline', display_name: '阶段大纲' },
  ] },
];

vi.mock('@/api/skill', () => ({
  skillApi: {
    usage: vi.fn(async () => ({ code: 0, data: { usage: USAGE } })),
    getActive: vi.fn(async () => ({ code: 0, data: { active_skill_ids: ['incubate_ranking_scan'], is_configured: true } })),
  },
}));

const SRC = resolve(process.cwd(), 'src');
const read = (rel: string) => readFileSync(join(SRC, rel), 'utf8');

/** 去掉注释后再看"界面上到底写了什么"：注释里留旧名字是允许的（要留证据） */
function stripComments(code: string): string {
  return code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
}

/** src/** 下所有 .ts/.tsx（跳过 __tests__：测试里必须能写出旧名字） */
function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) { if (name !== '__tests__') walk(p, out); continue; }
    if (p.endsWith('.ts') || p.endsWith('.tsx')) out.push(p);
  }
  return out;
}
const ALL_SRC = walk(SRC);
const relOf = (p: string) => p.replace(SRC, 'src').replace(/\\/g, '/');

async function flush() {
  await act(async () => { await Promise.resolve(); });
  await act(async () => { await Promise.resolve(); });
}

beforeEach(() => { document.body.innerHTML = ''; });

/* ══ 1（要求 a）：孵化 AI 扫榜面板 ═════════════════════════════════ */
describe('T-224 · 孵化 AI 扫榜面板的入口', () => {
  const FILE = 'views/incubation/RankingSourceLink.tsx';

  it('a-1. 源码：零 PromptEditModal / 零自绘齿轮 / 零第 7 个名字，只挂全站唯一入口组件', () => {
    const code = stripComments(read(FILE));
    expect(code, '又挂回了独立提示词弹窗').not.toMatch(/PromptEditModal/);
    expect(code, '又写了一处 promptEditOpen 状态').not.toMatch(/promptEditOpen|setPromptEditOpen/);
    expect(code, '页面自己又发了一套技能面板事件').not.toMatch(/openSkillPanel\s*\(/);
    expect(code, '第 7 个名字又出现了').not.toMatch(/配置扫榜与拆书提示词/);
    expect(code, '入口没走全站唯一组件').toMatch(/<SkillSettingButton\s+featureKey="incubate"/);
  });

  it('a-2. 渲染：入口名字 === plainCopy.SKILL_SETTINGS 常量', async () => {
    const { unmount } = render(
      <MemoryRouter><App><SkillSettingButton featureKey="incubate" /></App></MemoryRouter>,
    );
    await flush();
    const entry = document.querySelector('[data-skill-entry]');
    expect(entry).toBeTruthy();
    const label = entry!.getAttribute('aria-label') || '';
    expect(label.startsWith(SKILL_SETTINGS)).toBe(true);
    expect(label).not.toMatch(/拆书|扫榜/);
    unmount();
  });
});

/* ══ 2（要求 b）：编辑器工具栏只留一处「AI 增强策略设置」 ═══════════ */
const POLICY_LABEL = 'AI 增强策略设置';

/** 入口 = 工具按钮（aria-label=策略设置）+ 任何下拉里同名的那一项 */
function policyEntries(): Element[] {
  const nodes: Element[] = [];
  document.querySelectorAll('[aria-label="策略设置"]').forEach((el) => nodes.push(el));
  document.querySelectorAll('[role="menuitem"], .ant-dropdown-menu-item').forEach((el) => {
    if ((el.textContent || '').trim() === POLICY_LABEL) nodes.push(el);
  });
  return nodes;
}

const noop = () => {};

describe('T-224 · 编辑器工具栏的策略设置入口', () => {
  it('b. 「AI 增强策略设置」入口计数 === 1（DOM 计数，下拉展开后仍为 1）', async () => {
    const { unmount } = render(
      <MemoryRouter>
        <App>
          <EditorToolbar
            editor={{}}
            theme={getThemedColors(false)}
            isDark={false}
            novels={[]}
            currentNovel={null}
            novelId={undefined}
            setChapterTitle={noop}
            currentChapterIndex={0}
            saveStatus="saved"
            handleSave={async () => {}}
            setPolicyPanelOpen={noop}
            setCurrentNovel={noop}
            addNovel={async () => ({})}
            loadChapters={async () => ({})}
            setSelectedChapter={noop}
            setLocalChapterId={noop}
            setSaveStatus={noop}
          />
        </App>
      </MemoryRouter>,
    );
    await flush();

    // 把工具栏上所有「更多」下拉都点开：如果又有人把入口塞进下拉，这里就会数到 2
    for (const more of Array.from(document.querySelectorAll('[aria-label="更多"]'))) {
      await act(async () => { fireEvent.click(more); });
    }
    await flush();

    expect(policyEntries().length).toBe(1);

    // 同一个 handler 在源码里也只许写一次（DOM 计数可能被"未展开的下拉"躲过）
    const code = stripComments(read('views/editor/EditorToolbar.tsx'));
    expect(code.match(/setPolicyPanelOpen\(true\)/g)?.length ?? 0).toBe(1);
    expect(code.match(/AI 增强策略设置/g)?.length ?? 0).toBe(1);
    unmount();
  });
});

/* ══ 3（要求 c）：模型配置中心两处入口文案相同 ═══════════════════ */
describe('T-224 · 模型配置中心只有一种叫法', () => {
  const FILES = ['components/ModelSwitcherPanel.tsx', 'components/OllamaStatusPopover.tsx'];

  it('c. 两处齿轮的 tooltip 文案相同，且都取 MODEL_CONFIG_CENTER 常量', () => {
    expect(MODEL_CONFIG_CENTER).toBe('模型配置中心');
    for (const f of FILES) {
      const code = stripComments(read(f));
      const titles = code.match(/title=\{MODEL_CONFIG_CENTER\}/g) || [];
      expect(titles.length, `${f} 的模型配置中心入口应当正好 1 处，且用常量`).toBe(1);
      for (const retired of MODEL_CONFIG_CENTER_RETIRED_NAMES) {
        expect(code.includes(retired), `${f} 还在用旧叫法「${retired}」`).toBe(false);
      }
      expect(code, `${f} 又写了一份中文字面量`).not.toMatch(/title="[^"]*模型(库)?配置中心[^"]*"/);
    }
  });

  it('c-2. 全仓：退役的两个模型中心叫法 0 命中（去注释）', () => {
    const offenders: string[] = [];
    for (const p of ALL_SRC) {
      const rel = relOf(p);
      if (rel === 'src/design-system/copy/plainCopy.ts') continue; // 定义处
      const code = stripComments(readFileSync(p, 'utf8'));
      for (const retired of MODEL_CONFIG_CENTER_RETIRED_NAMES) {
        if (code.includes(retired)) offenders.push(`${rel} 含旧叫法「${retired}」`);
      }
    }
    expect(offenders).toEqual([]);
  });
});

/* ══ 4（要求 d）：推荐频率只有一个名字 ═══════════════════════════ */
describe('T-224 · 推荐频率只有一个名字', () => {
  const CARD = 'views/editor/MemeSuggestCard.tsx';
  const PANEL = 'views/editor/MemePanel.tsx';

  it('d. 推荐卡片与热点面板的 tooltip / 弹层标题 === MEME_FREQUENCY_SETTINGS', () => {
    expect(MEME_FREQUENCY_SETTINGS).toBe('推荐频率设置');
    for (const f of [CARD, PANEL]) {
      const code = stripComments(read(f));
      const tips = code.match(/<Tooltip title=\{MEME_FREQUENCY_SETTINGS\}>/g) || [];
      expect(tips.length, `${f} 的频率入口 tooltip 应当正好 1 处且用常量`).toBe(1);
      const titles = code.match(/^\s*\{MEME_FREQUENCY_SETTINGS\}$/gm) || [];
      expect(titles.length, `${f} 的弹层标题应当取同一个常量`).toBe(1);
      expect(code, `${f} 又写了 tooltip 字面量「频率设置」`).not.toMatch(/title="频率设置"/);
      expect(code, `${f} 又写了 tooltip 字面量「推荐频率设置」`).not.toMatch(/title="推荐频率设置"/);
      expect(code, `${f} 又写了标题字面量`).not.toMatch(/>\s*推荐?频率设置\s*</);
    }
  });
});

/* ══ 5（要求 e）：技能管理页图例不再用退役叫法 ═══════════════════ */
describe('T-224 · 技能管理页图例', () => {
  it('e. SkillManagerPro 图例写「内置技能」，不含「提示词技能」', () => {
    const code = stripComments(read('views/ai-tools/SkillManagerPro.tsx'));
    expect(code).not.toMatch(/提示词技能/);
    expect(code).toMatch(/内置技能/);
  });
});

/* ══ 6（要求 f）：全仓守卫 —— 退役名单 0 命中 ══════════════════════ */
describe('T-224 · 退役名单全仓守卫', () => {
  it('f. 退役名字在 src/**（去注释、除定义处）0 命中', () => {
    const retiredAll = [...SKILL_SETTINGS_RETIRED_NAMES, ...MODEL_CONFIG_CENTER_RETIRED_NAMES];
    expect(retiredAll.length).toBeGreaterThan(0);
    const offenders: string[] = [];
    for (const p of ALL_SRC) {
      const rel = relOf(p);
      if (rel === 'src/design-system/copy/plainCopy.ts') continue; // 唯一允许写旧名字的定义处
      const code = stripComments(readFileSync(p, 'utf8'));
      for (const retired of retiredAll) {
        if (code.includes(retired)) offenders.push(`${rel} 含旧叫法「${retired}」`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it('f-2. 守卫本身可达：旧名字确实会被扫出来（不是空转）', () => {
    const probe = stripComments('const x = "配置扫榜与拆书提示词"; // 旧名字');
    const retiredAll = [...SKILL_SETTINGS_RETIRED_NAMES, ...MODEL_CONFIG_CENTER_RETIRED_NAMES];
    expect(retiredAll.some((n) => probe.includes(n))).toBe(false); // 注释被剥掉
    expect(retiredAll.some((n) => 'tooltip="打开模型库配置中心"'.includes(n))).toBe(true);
  });
});

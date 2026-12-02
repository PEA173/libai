// @vitest-environment jsdom
/**
 * T-223：同一功能不许有两个入口、两个名字、两套机制。
 *
 * 用户原话：「一个页面中出现多个 skill 设置，为什么不集中？检查软件中其他页面这类的问题」
 *
 * 收敛前的三套事实（本文件逐条钉住）：
 *   1) 扫榜页头部齿轮 tooltip「AI 提示词配置」→ setPromptEditOpen → PromptEditModal（独立编辑器）
 *   2) 同一页 CreationTrendPanel「Skill 设置」→ openSkillPanel（全局面板）
 *   3) 全局面包屑 SkillEntryGlobal → 又一个入口（名字「本页技能」）
 * 现在：入口只有一个（SkillEntryGlobal 渲染的 SkillSettingButton），
 *       机制只有一个（openSkillPanel → SkillSettingPanelHost），
 *       名字只有一个（plainCopy.SKILL_SETTINGS）。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

import { SKILL_SETTINGS, SKILL_SETTINGS_RETIRED_NAMES } from '@/design-system/copy/plainCopy';
import SkillEntryGlobal from '../SkillEntryGlobal';
import SkillSettingPanelHost from '../SkillSettingPanelHost';

/* ── 环境桩：antd 在 jsdom 里需要这两样 ─────────────────────────── */
class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
if (!window.matchMedia) {
  (window as any).matchMedia = () => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  });
}

/* ── 唯一数据源：/skills/usage 的两个 key（与后端 SKILL_USAGE_MAP 一致）── */
const USAGE = [
  { key: 'ranking', page: 'AI 排行榜', path: '/ranking', skills: [
    { id: 'ranking_scan_prompt', display_name: '扫榜趋势分析' },
    { id: 'trend_analysis', display_name: '今日风向标分析' },
  ] },
  { key: 'market', page: '市场雷达', path: '/market', skills: [
    { id: 'trend_wind_vane', display_name: '风向标' },
    { id: 'cover_prompt_json', display_name: '封面提示词' },
  ] },
];

const ALL_SKILLS = [
  { id: 'ranking_scan_prompt', name: 'ranking_scan_prompt', display_name: '扫榜趋势分析', type: 'builtin', enabled: true, description: '扫榜' },
  { id: 'trend_analysis', name: 'trend_analysis', display_name: '今日风向标分析', type: 'builtin', enabled: true, description: '风向标' },
];

vi.mock('@/api/skill', () => ({
  skillApi: {
    usage: vi.fn(async () => ({ code: 0, data: { usage: USAGE } })),
    getActive: vi.fn(async () => ({ code: 0, data: { active_skill_ids: ['ranking_scan_prompt'], is_configured: true } })),
    list: vi.fn(async () => ({ code: 0, data: { skills: ALL_SKILLS } })),
    builtinDetail: vi.fn(async (id: string) => ({ code: 0, data: {
      id, content: '内置正文', path: `skills/${id}/SKILL.md`, editable: true, edits: 0, has_default: true, meta: {},
    } })),
    builtinHistory: vi.fn(async () => ({ code: 0, data: { items: [] } })),
    versions: vi.fn(async () => ({ code: 0, data: { items: [] } })),
    saveBuiltin: vi.fn(async () => ({ code: 0 })),
    restoreBuiltin: vi.fn(async () => ({ code: 0 })),
    setBuiltinDefault: vi.fn(async () => ({ code: 0, data: { first_time: false } })),
  },
}));

const SRC = resolve(process.cwd(), 'src');
const read = (rel: string) => readFileSync(join(SRC, rel), 'utf8');

/** 全部 .tsx 源码（去掉测试目录）：c/d 两个守卫用例共用 */
const TSX: string[] = [];
(function walk(dir: string) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) { if (name !== '__tests__') walk(p); continue; }
    if (p.endsWith('.tsx')) TSX.push(p);
  }
})(SRC);

/** 去掉注释后再看"界面上到底写了什么"：注释里保留旧名字是允许的（要留证据） */
function stripComments(code: string): string {
  return code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
}

function wrap(ui: React.ReactNode, route = '/ranking') {
  return render(
    <MemoryRouter initialEntries={[route]}><App>{ui}</App></MemoryRouter>,
  );
}

/** 等 /skills/usage 的 useEffect 落地后再数入口 */
async function flush() {
  await act(async () => { await Promise.resolve(); });
  await act(async () => { await Promise.resolve(); });
}

beforeEach(() => { document.body.innerHTML = ''; });

/* ══ a + b：一个页面只许有一个入口 ══════════════════════════════ */
describe('T-223 · 同一页面的技能入口计数', () => {
  it('a. 扫榜页：入口计数 === 1，且名字取自统一常量', async () => {
    const { unmount } = wrap(<SkillEntryGlobal />, '/ranking');
    await flush();
    const entries = document.querySelectorAll('[data-skill-entry]');
    expect(entries.length).toBe(1);
    expect(entries[0].getAttribute('aria-label')?.startsWith(SKILL_SETTINGS)).toBe(true);
    unmount();
  });

  it('b. 市场雷达页：入口计数 === 1，且名字取自统一常量', async () => {
    const { unmount } = wrap(<SkillEntryGlobal />, '/market');
    await flush();
    const entries = document.querySelectorAll('[data-skill-entry]');
    expect(entries.length).toBe(1);
    expect(entries[0].getAttribute('aria-label')?.startsWith(SKILL_SETTINGS)).toBe(true);
    unmount();
  });

  it('a2/b2. 页面自己不再插第二个入口（源码棘轮：两页零 openSkillPanel / 零 PromptEditModal）', () => {
    for (const f of ['views/ranking/Ranking.tsx', 'views/market/MarketRadar.tsx',
      'components/ranking/CreationTrendPanel.tsx', 'components/ranking/BookCoverPrompt.tsx']) {
      const code = stripComments(read(f));
      expect(code, `${f} 又插了自己的一套技能入口`).not.toMatch(/openSkillPanel\s*\(/);
      expect(code, `${f} 又挂回了独立提示词弹窗`).not.toMatch(/PromptEditModal/);
      expect(code, `${f} 又写了一处齿轮入口`).not.toMatch(/setPromptEditOpen/);
    }
  });

  it('a/b 计数逻辑可达：同一份标记挂两次必须数到 2（证明计数不是假绿）', () => {
    const { unmount } = wrap(<>
      <span data-skill-entry="1" /><span data-skill-entry="1" />
    </>, '/ranking');
    expect(document.querySelectorAll('[data-skill-entry]').length).toBe(2);
    unmount();
  });
});

/* ══ c：界面可见文本里不出现英文 Skill ══════════════════════════ */
describe('T-223 · 界面不出现英文 Skill', () => {
  it('c-1. 源码正则：JSX 可见文本 / tooltip / aria-label 里没有 Skill 这个词', () => {
    const offenders: string[] = [];
    for (const p of TSX) {
      const code = stripComments(readFileSync(p, 'utf8'));
      const lines = code.split(/\r?\n/);
      lines.forEach((line, i) => {
        // 只看"会显示给人看"的三处：JSX 文本、Tooltip title、aria-label
        const visible = />[^<>{}]*\bSkill\b[^<>{}]*</;
        const title = /title="[^"]*\bSkill\b[^"]*"/;
        const aria = /aria-label="[^"]*\bSkill\b[^"]*"/;
        if ((visible.test(line) || title.test(line) || aria.test(line)) && !/SKILL\.md|skills\//.test(line)) {
          offenders.push(`${p.replace(SRC, 'src')}:${i + 1}: ${line.trim().slice(0, 100)}`);
        }
      });
    }
    expect(offenders).toEqual([]);
  });

  it('c-2. 渲染断言：入口暴露给用户的名字里没有 Skill', async () => {
    const { unmount } = wrap(<SkillEntryGlobal />, '/ranking');
    await flush();
    const el = document.querySelector('[data-skill-entry]');
    expect(el).toBeTruthy();
    expect(el!.getAttribute('aria-label')).not.toMatch(/Skill/);
    unmount();
  });
});

/* ══ d：功能 → 名称映射表唯一 ══════════════════════════════════ */
describe('T-223 · 同一功能只有一个名字', () => {
  it('d. 旧叫法在整个前端源码里一处不剩（只允许留在 plainCopy 的退役清单里）', () => {
    /**
     * T-224 起不再有越界例外：views/ai-tools/SkillManagerPro.tsx 的图例已改成「内置技能」，
     * 「内置/提示词技能」已进 SKILL_SETTINGS_RETIRED_NAMES，守卫覆盖整棵 src/**。
     */
    const offenders: string[] = [];
    for (const p of TSX) {
      const rel = p.replace(SRC, 'src').replace(/\\/g, '/');
      const code = stripComments(readFileSync(p, 'utf8'));
      for (const retired of SKILL_SETTINGS_RETIRED_NAMES) {
        if (code.includes(retired)) offenders.push(`${rel} 含旧叫法「${retired}」`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it('d-2. 映射表：技能设置 → 唯一名称，且该名称只有一份定义', () => {
    const map: Record<string, string[]> = { '技能与提示词设置（入口/面板）': [SKILL_SETTINGS] };
    for (const names of Object.values(map)) expect(names.length).toBe(1);
    // 名字只在 plainCopy 定义一次，谁都不许再写字面量
    const literalUsers: string[] = [];
    for (const p of TSX) {
      const rel = p.replace(SRC, 'src').replace(/\\/g, '/');
      if (rel === 'src/design-system/copy/plainCopy.ts') continue; // 定义处，允许且只允许这一处
      const code = stripComments(readFileSync(p, 'utf8'));
      if (code.includes(`'${SKILL_SETTINGS}'`)) literalUsers.push(rel);
    }
    expect(literalUsers).toEqual([]);
  });
});

/* ══ e：两套机制收敛成一套 ═══════════════════════════════════ */
describe('T-223 · 机制收敛', () => {
  it('e-1. PromptEditModal 只剩薄封装：不再自带编辑器、不再跳页', () => {
    const code = stripComments(read('components/PromptEditModal.tsx'));
    expect(code).toMatch(/openSkillPanel\(/);
    expect(code).not.toMatch(/from 'antd'/);
    expect(code).not.toMatch(/TextArea/);
    expect(code).not.toMatch(/setBuiltinDefault/);
    expect(code).not.toMatch(/from 'antd'/);
    expect(read('components/PromptEditModal.tsx').split(/\r?\n/).length).toBeLessThan(40);
  });

  it('e-2. 唯一入口组件只走 openSkillPanel，不再用 navigate 另开一套', () => {
    const code = stripComments(read('components/skill/SkillSettingButton.tsx'));
    expect(code).toMatch(/openSkillPanel\(/);
    expect(code).not.toMatch(/useNavigate|navigate\(/);
  });
});

/* ══ f：合并后的入口真的能打开面板 ═══════════════════════════ */
describe('T-223 · 点开唯一入口落到唯一面板', () => {
  it('f. 点击入口 → 出现技能面板且列出本页技能', async () => {
    const { unmount } = wrap(<>
      <SkillEntryGlobal />
      <SkillSettingPanelHost />
    </>, '/ranking');

    await flush();
    expect(document.querySelector('[data-skill-panel="host"]')).toBeNull();

    const btn = document.querySelector('[data-skill-entry]') as HTMLElement;
    // 多技能时入口是"下拉选择"，这一步点的就是用户真正点的那两下
    await act(async () => { fireEvent.click(btn); });
    await flush();
    const menuItem = document.querySelector('.ant-dropdown-menu-item') as HTMLElement;
    expect(menuItem).toBeTruthy();
    await act(async () => { fireEvent.click(menuItem); });
    await flush();

    const panel = document.querySelector('[data-skill-panel="host"]');
    expect(panel).toBeTruthy();
    expect(panel!.querySelector('[role="dialog"]')!.getAttribute('aria-label')).toBe(SKILL_SETTINGS);
    expect(screen.getAllByText('扫榜趋势分析').length).toBeGreaterThan(0);
    unmount();
  });
});

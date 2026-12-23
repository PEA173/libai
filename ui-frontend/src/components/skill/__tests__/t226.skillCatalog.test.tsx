// @vitest-environment jsdom
/**
 * T-226：技能列表从"一堵墙"改成看得懂的卡片，并且不再挡住 AI 助手。
 *
 * 用户原话：「你看看乱不乱？你站在新手小白用户角度了吗？」
 *          「这类面板弹出后，ai 助手就无法点击」
 *
 * 本文件钉住两件事：
 *   列表（a–i）：分组 / 人话名 / 一句话作用 / 什么时候用 / 搜索 / 查看全部 /
 *                技术词替换 / 加载与失败态 / 入口仍只有一套；
 *   遮挡（j–m）：面板只占 AI 助手左侧那一列、容器 pointer-events:none 且不铺遮罩、
 *                点 AI 助手不算"点外面"、Esc 与点空白都能关。
 *
 * jsdom 没有命中测试（点不到东西），所以 j/l 断的是**成因**：几何不重叠 +
 * pointer-events 分层 + 没有整屏遮罩。把这些改回整屏遮罩，j/l 必然红。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { render, screen, fireEvent, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

import SkillSettingPanelHost from '../SkillSettingPanelHost';
import SkillEntryGlobal from '../SkillEntryGlobal';
import { openSkillPanel } from '../skillPanelEvents';
import { buildSkillCards, normalizeTechTerms, INTERNAL_TERM_RE } from '../skillCatalog';
import { SKILL_SETTINGS, skillPanelShowAll } from '@/design-system/copy/plainCopy';
import { useGlobalAIAssistantStore, computeEffectivePanelWidth } from '@/stores/useGlobalAIAssistantStore';

/* ── 环境桩：antd 在 jsdom 里需要这两样 ─────────────────────────── */
class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
if (!window.matchMedia) {
  (window as any).matchMedia = () => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  });
}

/* ── 被测数据：就是截图里那一屏（market 的 15 项 + 孵化 + 审读）───── */
const SKILLS = [
  { id: 'trend_wind_vane', display_name: '今日创作风向标（结构化分析 + 灵感推荐）', description: '读榜单快照，输出结构化市场判断。' },
  { id: 'ranking_scan_prompt', display_name: '扫榜提示词（趋势分析）', description: 'AI 扫榜：读榜单快照做五阶段市场分析。' },
  { id: 'trend_analysis', display_name: '榜单趋势分析提示词', description: '# 角色与定位' },
  { id: 'ranking_analysis_prompt', display_name: '排行榜分析方法论', description: '榜单语义分析：提炼题材趋势。' },
  { id: 'default_ranking_analysis', display_name: '榜单分析默认稿', description: '# 角色与定位' },
  { id: 'default_market_analysis', display_name: '市场风向监控默认稿', description: '# 角色与定位' },
  { id: 'cover_prompt_json', display_name: 'AI 封面词（JSON 正/负向）', description: '输出英文封面 prompt 与 negative_prompt。' },
  { id: 'cover_prompt_designer', display_name: '封面生图提示词设计师', description: '生成英文 AI 生图提示词。' },
  { id: 'cover_concept_art_director', display_name: '封面概念艺术总监', description: '生成 4 个视觉上截然不同的封面概念提案。' },
  { id: 'deconstruct_prompt', display_name: '拆书解构提示词', description: '拆书：五层商业工程学解构。' },
  { id: 'l1_system', display_name: '拆书 L1 商业逆向工程师', description: '你是一位专业的网文商业逆向工程师。' },
  { id: 'l2_system', display_name: '拆书 L2 深度拆解工程师', description: '你是一位专业的网文商业逆向工程师。' },
  { id: 'outline_system', display_name: '章纲拆解编辑', description: '你是资深网文编辑，正在做章纲拆解。' },
  { id: 'opening_system', display_name: '爆款开篇拆解编辑', description: '专精拆解爆款开篇。' },
  { id: 'merge_report_system', display_name: '全书拆解报告汇总编辑', description: '把逐段章纲汇总为全书商业拆解报告。' },
  { id: 'incubate_assistant_chat', display_name: '孵化对话助手', description: '在孵化台跟作者对话，问清楚想法。' },
  { id: 'incubate_stage_title', display_name: '孵化·起书名', description: '这一步决定 AI 给出什么样的书名。' },
  { id: 'incubate_stage_intro', display_name: '孵化·写简介', description: '这一步决定 AI 怎么写简介。' },
  { id: 'review_prose', display_name: '正文审读', description: '从读者视角挑出文笔上的毛病，标出该改的句子。' },
].map((s) => ({ ...s, name: s.id, type: 'builtin', enabled: true, source: 'builtin', active: true }));

const PAGE_IDS = ['cover_prompt_json', 'cover_concept_art_director', 'l1_system'];
const TOTAL_CARDS = buildSkillCards(SKILLS as any).length;

/* ── 可换实现的接口桩（加载/失败用例要控制它）─────────────────── */
const h = vi.hoisted(() => ({
  listImpl: async (): Promise<any> => ({ code: 0, data: { skills: [] as any[] } }),
  usage: [] as any[],
}));

vi.mock('@/api/skill', () => ({
  skillApi: {
    list: () => h.listImpl(),
    usage: async () => ({ code: 0, data: { usage: h.usage } }),
    getActive: async () => ({ code: 0, data: { active_skill_ids: [], is_configured: true } }),
    builtinDetail: async (id: string) => ({
      code: 0,
      data: { id, content: '内置正文', path: 'skills/' + id + '/SKILL.md', editable: true, edits: 0, has_default: false, meta: {} },
    }),
    builtinHistory: async () => ({ code: 0, data: { items: [] } }),
    versions: async () => ({ code: 0, data: { items: [] } }),
    saveBuiltin: async () => ({ code: 0 }),
    restoreBuiltin: async () => ({ code: 0 }),
    setBuiltinDefault: async () => ({ code: 0, data: { first_time: false } }),
  },
}));

const SRC = resolve(process.cwd(), 'src');

async function flush() {
  await act(async () => { await Promise.resolve(); });
  await act(async () => { await Promise.resolve(); });
}

async function openPanel(ids?: string[], focusId?: string) {
  await act(async () => { openSkillPanel(ids, focusId, SKILL_SETTINGS); });
  await flush();
  await flush();
}

function renderHost() {
  return render(
    <MemoryRouter><App><SkillSettingPanelHost /></App></MemoryRouter>,
  );
}

function renderHostWithAssistant() {
  return render(
    <MemoryRouter>
      <App>
        <aside data-ai-assistant-shell="1" aria-label="AI 写作助手">
          <input aria-label="给 AI 助手发消息" />
        </aside>
        <SkillSettingPanelHost />
      </App>
    </MemoryRouter>,
  );
}

const items = () => Array.from(document.querySelectorAll('[data-skill-item]'));

/**
 * jsdom 没有命中测试，所以"AI 助手可点"只能断成因：
 * 面板容器不吃点击（pointer-events:none），且它的盒子不覆盖 AI 助手那一列。
 * 把整屏遮罩加回去（宽 = 整个视口、pointer-events 默认 auto），这条立刻红。
 */
function expectAssistantColumnNotCovered(viewport: number, storedWidth: number) {
  const aiWidth = computeEffectivePanelWidth(storedWidth, 0, viewport);
  const host = document.querySelector('[data-skill-panel="host"]') as HTMLElement;
  expect(host).toBeTruthy();
  expect(host.style.pointerEvents).toBe('none');
  expect((host.style.background === 'transparent' || host.style.background === '')).toBe(true);
  expect(host.style.backdropFilter || '').toBe('');
  const hostWidth = parseFloat(host.style.width);
  expect(hostWidth).toBeLessThanOrEqual(viewport - aiWidth + 0.5);
  return aiWidth;
}

beforeEach(() => {
  document.body.innerHTML = '';
  window.innerWidth = 1024;
  useGlobalAIAssistantStore.setState({ isOpen: false, panelWidth: 800 });
  h.listImpl = async () => ({ code: 0, data: { skills: SKILLS } });
  h.usage = [];
});

afterEach(() => {
  useGlobalAIAssistantStore.setState({ isOpen: false, panelWidth: 800 });
});

/* ══ a / b / c：默认只摊几条、分组、每项三层信息 ═══════════════════ */
describe('T-226 · 列表：默认收敛 + 分组 + 每项三层信息', () => {
  it('a. 默认只显示本页相关的那几条，点「查看全部」才全摊开（计数断言）', async () => {
    const { unmount } = renderHost();
    await openPanel(PAGE_IDS, 'cover_prompt_json');

    expect(items().length).toBe(3);
    expect(items().length).toBeLessThan(TOTAL_CARDS);
    expect(items().map((el) => el.getAttribute('data-skill-card')))
      .toEqual(['cover-json', 'cover-concept', 'deconstruct-book']);

    const showAll = document.querySelector('[data-skill-show-all]') as HTMLElement;
    expect(showAll).toBeTruthy();
    expect(showAll.textContent).toContain(skillPanelShowAll(TOTAL_CARDS));

    await act(async () => { fireEvent.click(showAll); });
    expect(items().length).toBe(TOTAL_CARDS);

    // 再点「只看本页相关的」收回去：熟手能走到底，小白不会被一屏压住
    const pageOnly = document.querySelector('[data-skill-show-page]') as HTMLElement;
    expect(pageOnly).toBeTruthy();
    await act(async () => { fireEvent.click(pageOnly); });
    expect(items().length).toBe(3);
    unmount();
  });

  it('b. 分组标题存在且按用途分组（扫榜 / 封面 / 拆书 / 孵化 / 其它）', async () => {
    const { unmount } = renderHost();
    await openPanel();
    await act(async () => { fireEvent.click(document.querySelector('[data-skill-show-all]') as HTMLElement); });

    const groups = Array.from(document.querySelectorAll('[data-skill-group]'));
    expect(groups.map((g) => g.getAttribute('data-skill-group')))
      .toEqual(['ranking', 'cover', 'deconstruct', 'incubate', 'other']);
    const titles = ['扫榜', '封面', '拆书', '孵化', '其它'];
    for (let i = 0; i < titles.length; i += 1) {
      const text = groups[i].textContent || '';
      expect(text).toContain(titles[i]);
      // 每组都有一句人话说明
      expect(text.length).toBeGreaterThan(titles[i].length + 6);
      // 组里的项与组 key 一致（没串组）
      for (const item of Array.from(groups[i].querySelectorAll('[data-skill-item]'))) {
        expect(item.getAttribute('data-group')).toBe(groups[i].getAttribute('data-skill-group'));
      }
    }
    unmount();
  });

  it('c. 每项都有一句话作用与什么时候用，且主行不出现内部术语（技术名只在次行）', async () => {
    const { unmount } = renderHost();
    await openPanel();
    await act(async () => { fireEvent.click(document.querySelector('[data-skill-show-all]') as HTMLElement); });

    expect(items().length).toBeGreaterThan(0);
    for (const el of items()) {
      const name = el.querySelector('[data-skill-name]')!.textContent || '';
      const purpose = el.querySelector('[data-skill-purpose]')!.textContent || '';
      const trigger = el.querySelector('[data-skill-trigger]')!.textContent || '';
      expect(name.trim().length).toBeGreaterThan(0);
      expect(purpose.trim().length).toBeGreaterThan(0);
      expect(trigger.trim().length).toBeGreaterThan(0);
      expect(trigger).toContain('什么时候用');
      expect(INTERNAL_TERM_RE.test(name + purpose + trigger)).toBe(false);
      // 技术名必须还有，但只在次行小字里
      const tech = el.querySelectorAll('[data-skill-tech]');
      expect(tech.length).toBeGreaterThan(0);
      expect(tech[0].textContent).toContain('原名');
    }
    unmount();
  });
});

/* ══ 拆书：三份文件只出一张卡，两个阶段 ═══════════════════════════ */
describe('T-226 · 拆书合并成一条（两个阶段 + 为什么不合）', () => {
  it('c-2. 拆书在列表里只出现一次，下面分两段（+ 一条总规则），并说明为什么不合成一份', async () => {
    const { unmount } = renderHost();
    await openPanel(['l1_system'], 'l1_system');
    await act(async () => { fireEvent.click(document.querySelector('[data-skill-show-all]') as HTMLElement); });

    const cards = items().filter((el) => el.getAttribute('data-skill-card') === 'deconstruct-book');
    expect(cards.length).toBe(1);

    const card = cards[0];
    expect(card.querySelector('[data-skill-name]')!.textContent).toBe('拆书');

    const stages = Array.from(card.querySelectorAll('[data-skill-stage]')).map((s) => s.getAttribute('data-skill-stage'));
    expect(stages).toEqual(['l1_system', 'l2_system', 'deconstruct_prompt']);

    const stageText = Array.from(card.querySelectorAll('[data-skill-stage]')).map((s) => s.textContent || '');
    expect(stageText[0]).toContain('判断商业结构');
    expect(stageText[0]).toContain('几百字');
    expect(stageText[1]).toContain('拆到章节');
    expect(stageText[1]).toContain('几万字');

    const note = card.querySelector('[data-skill-note]')!.textContent || '';
    expect(note).toContain('两次独立的模型调用');
    expect(note).toContain('截断');

    // 三个技术文件都没有各自再冒出一张卡
    for (const id of ['l1_system', 'l2_system', 'deconstruct_prompt']) {
      const own = items().filter((el) => el.getAttribute('data-skill-card') === 'auto-' + id);
      expect(own.length).toBe(0);
    }
    unmount();
  });
});

/* ══ d / e：搜索 + 技术词人话化 ═══════════════════════════════════ */
describe('T-226 · 搜索与技术词', () => {
  it('d. 按名称命中 / 按作用命中 / 搜不到给空态', async () => {
    const { unmount } = renderHost();
    await openPanel(PAGE_IDS, 'cover_prompt_json');
    const search = document.querySelector('[data-skill-search]') as HTMLInputElement;

    // 按名称
    await act(async () => { fireEvent.change(search, { target: { value: '封面关键词' } }); });
    expect(items().length).toBe(1);
    expect(items()[0].getAttribute('data-skill-card')).toBe('cover-json');

    // 按作用
    await act(async () => { fireEvent.change(search, { target: { value: '生图' } }); });
    expect(items().length).toBeGreaterThan(1);
    expect(items().map((el) => el.getAttribute('data-skill-card'))).toContain('cover-designer');

    // 按分组
    await act(async () => { fireEvent.change(search, { target: { value: '拆书' } }); });
    expect(items().length).toBeGreaterThan(0);
    expect(items().every((el) => el.getAttribute('data-group') === 'deconstruct')).toBe(true);

    // 搜不到
    await act(async () => { fireEvent.change(search, { target: { value: 'zzz没有这个东西zzz' } }); });
    expect(items().length).toBe(0);
    const empty = document.querySelector('[data-skill-empty="search"]') as HTMLElement;
    expect(empty).toBeTruthy();
    expect(empty.textContent).toContain('没搜到');
    unmount();
  });

  it('e. 技术词替换映射生效：L1→第一层、JSON 正/负向→正面/负面，主行不再出现内部术语', async () => {
    // 映射本身
    expect(normalizeTechTerms('拆书 L1 商业逆向工程师')).toBe('拆书 第一层 商业逆向工程师');
    expect(normalizeTechTerms('拆书 L2 深度拆解工程师')).toBe('拆书 第二层 深度拆解工程师');
    expect(normalizeTechTerms('AI 封面词（JSON 正/负向）')).toBe('AI 封面词（正面 / 负面）');

    const { unmount } = renderHost();
    await openPanel(['l1_system'], 'l1_system');
    await act(async () => { fireEvent.click(document.querySelector('[data-skill-show-all]') as HTMLElement); });

    const card = items().find((el) => el.getAttribute('data-skill-card') === 'deconstruct-book')!;
    const stageName = card.querySelectorAll('[data-skill-stage-name]');
    expect(stageName[0].textContent).toContain('第一步');
    // 主行（人话名 / 作用 / 什么时候用）一个内部术语都没有
    expect(INTERNAL_TERM_RE.test(card.querySelector('[data-skill-name]')!.textContent || '')).toBe(false);
    // 但次行还留着原名，熟手认得出
    const tech = Array.from(card.querySelectorAll('[data-skill-tech]')).map((t) => t.textContent || '').join(' ');
    expect(tech).toContain('L1');
    expect(tech).toContain('L2');
    unmount();
  });
});

/* ══ f：加载态 / 失败态 ══════════════════════════════════════════ */
describe('T-226 · 加载中与读取失败', () => {
  it('f-1. 加载中只说"正在读取"，不许下"没有技能"这种结论', async () => {
    let resolveList: (v: any) => void = () => {};
    h.listImpl = () => new Promise((res) => { resolveList = res; });

    const { unmount } = renderHost();
    await openPanel(PAGE_IDS, 'cover_prompt_json');

    expect(document.querySelector('[data-skill-loading]')).toBeTruthy();
    const text = document.querySelector('[data-skill-catalog]')!.textContent || '';
    expect(text).toContain('正在读取技能列表');
    expect(text).not.toContain('没有技能');
    expect(text).not.toContain('还没有可改的项');
    expect(document.querySelector('[data-skill-empty]')).toBeNull();

    await act(async () => { resolveList({ code: 0, data: { skills: SKILLS } }); });
    await flush();
    expect(document.querySelector('[data-skill-loading]')).toBeNull();
    expect(items().length).toBeGreaterThan(0);
    unmount();
  });

  it('f-2. 读取失败给中性提示 + 重试按钮，点重试真的重新读', async () => {
    let attempt = 0;
    h.listImpl = async () => {
      attempt += 1;
      if (attempt === 1) throw new Error('ECONNREFUSED 127.0.0.1:8000 /api/skills/list');
      return { code: 0, data: { skills: SKILLS } };
    };

    const { unmount } = renderHost();
    await openPanel(PAGE_IDS, 'cover_prompt_json');

    const err = document.querySelector('[data-skill-error]') as HTMLElement;
    expect(err).toBeTruthy();
    const errText = err.textContent || '';
    expect(errText).toContain('列表没读出来，请稍后再试');
    expect(errText).not.toContain('ECONNREFUSED');
    expect(errText).not.toContain('/api/');

    const retry = document.querySelector('[data-skill-retry]') as HTMLElement;
    expect(retry).toBeTruthy();
    await act(async () => { fireEvent.click(retry); });
    await flush();
    expect(document.querySelector('[data-skill-error]')).toBeNull();
    expect(items().length).toBeGreaterThan(0);
    expect(attempt).toBeGreaterThan(1);
    unmount();
  });
});

/* ══ g：全站仍是 1 个入口 / 1 个名字 / 1 套机制 ═══════════════════ */
describe('T-226 · 不新增第二个入口', () => {
  const walkTs = (): string[] => {
    const out: string[] = [];
    (function walk(dir: string) {
      for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) { if (name !== '__tests__') walk(p); continue; }
        if (p.endsWith('.tsx') || p.endsWith('.ts')) out.push(p);
      }
    })(SRC);
    return out;
  };

  it('g-1. 入口标记只出现在唯一按钮里；发事件的只有 skillPanelEvents', () => {
    const entryOwners: string[] = [];
    const dispatchers: string[] = [];
    for (const p of walkTs()) {
      const rel = p.replace(SRC, 'src').replace(/\\/g, '/');
      if (rel.includes('/__tests__/')) continue;
      const code = readFileSync(p, 'utf8');
      if (code.includes('data-skill-entry')) entryOwners.push(rel);
      if (code.includes('SKILL_PANEL_OPEN_EVENT') && code.includes('dispatchEvent')) dispatchers.push(rel);
    }
    expect(entryOwners).toEqual(['src/components/skill/SkillSettingButton.tsx']);
    expect(dispatchers).toEqual(['src/components/skill/skillPanelEvents.ts']);
  }, 90000);

  it('g-2. 渲染后全页仍然只有 1 个入口，点开落到同一张面板', async () => {
    h.usage = [{ key: 'ranking', page: 'AI 排行榜', path: '/ranking', skills: [{ id: 'ranking_scan_prompt', display_name: '扫榜趋势分析' }] }];
    const { unmount } = render(
      <MemoryRouter initialEntries={['/ranking']}>
        <App><SkillEntryGlobal /><SkillSettingPanelHost /></App>
      </MemoryRouter>,
    );
    await flush();
    await flush();
    expect(document.querySelectorAll('[data-skill-entry]').length).toBe(1);
    expect(document.querySelector('[data-skill-panel="host"]')).toBeNull();

    await act(async () => { fireEvent.click(document.querySelector('[data-skill-entry]') as HTMLElement); });
    await flush();
    const panel = document.querySelector('[data-skill-panel="host"]');
    expect(panel).toBeTruthy();
    expect(panel!.querySelector('[role="dialog"]')!.getAttribute('aria-label')).toBe(SKILL_SETTINGS);
    unmount();
  });
});

/* ══ j / k / l / m：面板不再挡住 AI 助手 ═══════════════════════════ */
describe('T-226 · 面板与 AI 助手可以同时用', () => {
  it('j. 面板开着时，AI 助手输入框能聚焦、能输入（值真的变了）', async () => {
    window.innerWidth = 1280;
    useGlobalAIAssistantStore.setState({ isOpen: true, panelWidth: 400 });
    const { unmount } = renderHostWithAssistant();
    await openPanel(PAGE_IDS, 'cover_prompt_json');
    expect(document.querySelector('[data-skill-panel="host"]')).toBeTruthy();

    // 先证明"没被挡住"这件事成立（整屏遮罩一回来这条就红）
    expectAssistantColumnNotCovered(1280, 400);

    const input = screen.getByLabelText('给 AI 助手发消息') as HTMLInputElement;
    input.focus();
    expect(document.activeElement).toBe(input);
    fireEvent.change(input, { target: { value: '帮我看看第一章' } });
    expect(input.value).toBe('帮我看看第一章');
    // 输入过程中面板没被误关
    expect(document.querySelector('[data-skill-panel="host"]')).toBeTruthy();
    unmount();
  });

  it('k. 点 AI 助手不算"点外面"：面板不关', async () => {
    const { unmount } = renderHostWithAssistant();
    await openPanel(PAGE_IDS, 'cover_prompt_json');

    const input = screen.getByLabelText('给 AI 助手发消息') as HTMLInputElement;
    await act(async () => { fireEvent.mouseDown(input); });
    await act(async () => { fireEvent.click(input); });
    expect(document.querySelector('[data-skill-panel="host"]')).toBeTruthy();
    unmount();
  });

  it('l. 几何 + 分层：面板不覆盖 AI 助手那一列，且不铺整屏遮罩', async () => {
    window.innerWidth = 1280;
    useGlobalAIAssistantStore.setState({ isOpen: true, panelWidth: 400 });
    const aiWidth = computeEffectivePanelWidth(400, 0, 1280);
    expect(aiWidth).toBeGreaterThan(0);

    const { unmount } = renderHostWithAssistant();
    await openPanel(PAGE_IDS, 'cover_prompt_json');

    const host = document.querySelector('[data-skill-panel="host"]') as HTMLElement;
    const dialog = document.querySelector('[data-skill-panel-dialog="1"]') as HTMLElement;
    expect(host).toBeTruthy();
    expect(dialog).toBeTruthy();

    // 容器不吃点击：面板外面照常能点（AI 助手在自己的 fixed 列里）
    expect(host.style.pointerEvents).toBe('none');
    expect(dialog.style.pointerEvents).toBe('auto');
    // 没有整屏遮罩、没有模糊层
    expect(host.style.background === 'transparent' || host.style.background === '').toBe(true);
    expect(host.style.backdropFilter || '').toBe('');

    // 容器只占 AI 助手左侧那一列，面板本体右缘更靠左
    const hostWidth = parseFloat(host.style.width);
    const dialogLeft = parseFloat(dialog.style.left);
    const dialogWidth = parseFloat(dialog.style.width);
    const assistantLeft = 1280 - aiWidth;
    expect(hostWidth).toBeLessThanOrEqual(assistantLeft + 0.5);
    expect(dialogLeft + dialogWidth).toBeLessThanOrEqual(assistantLeft + 0.5);
    unmount();
  });

  it('m. Esc 关闭；点面板外的空白也关闭', async () => {
    const { unmount } = renderHostWithAssistant();
    await openPanel(PAGE_IDS, 'cover_prompt_json');

    await act(async () => { fireEvent.keyDown(window, { key: 'Escape' }); });
    expect(document.querySelector('[data-skill-panel="host"]')).toBeNull();

    await openPanel(PAGE_IDS, 'cover_prompt_json');
    expect(document.querySelector('[data-skill-panel="host"]')).toBeTruthy();
    await act(async () => { fireEvent.mouseDown(document.body); });
    expect(document.querySelector('[data-skill-panel="host"]')).toBeNull();
    unmount();
  });

  it('m-2. 点面板内部不算"点外面"（面板不会被自己关掉）', async () => {
    const { unmount } = renderHostWithAssistant();
    await openPanel(PAGE_IDS, 'cover_prompt_json');
    const dialog = document.querySelector('[data-skill-panel-dialog="1"]') as HTMLElement;
    await act(async () => { fireEvent.mouseDown(dialog); });
    expect(document.querySelector('[data-skill-panel="host"]')).toBeTruthy();
    unmount();
  });
});

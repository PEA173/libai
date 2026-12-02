// @vitest-environment jsdom
/**
 * T-221 作品孵化质量检查浮层：「只报 6 条红」改成「能点、能补、能重查」。
 *
 * 改造前的四条硬伤（用户截图）：
 * 1. 每条点不动——看到「书名未填写」却去不了；
 * 2. 只说"未完成"不说怎样算完成（世界观核心层缺 3 项却只说"未完成"）；
 * 3. 术语「机械检查」+ 末尾病句「完整报告即『前往修复』入口见『孵化完成』阶段。」；
 * 4. 没有统计、没有分组、补齐后不重查。
 *
 * 这里逐条锁住，并且全部按"真能点 / 真调了补齐 / 统计真的是数出来的"来断言。
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import QualityCheckPanel, {
  STAGE_REQUIREMENTS,
  applyFieldHighlight,
  isFilled,
  progressText,
  stageProgress,
} from '@/components/incubation/QualityCheckPanel';
import { STAGE_CHECK_RULE } from '@/design-system/copy/plainCopy';
import { checkIncubationCompleteness } from '@/utils/incubationCheck';
import { generateStageModule } from '@/api/incubate';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';

const okModule = (keys: string[]) => ({
  fields: Object.fromEntries(keys.map((k) => [k, `补齐结果：${k}`])),
  shapes: {},
  unfilled: [] as string[],
  unresolved: [] as string[],
  rounds: 1,
  max_rounds: 5,
  revised: false,
  directive: '',
});

vi.mock('@/api/incubate', () => ({
  generateStageModule: vi.fn(async (_s: string, targets: Array<{ key: string }>) =>
    okModule((targets ?? []).map((t) => t.key))),
  generateStageField: vi.fn(),
  checkStageShapes: vi.fn(async () => ({})),
}));

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = globalThis.ResizeObserver ?? (ROStub as unknown as typeof ResizeObserver);

const baseProject = (patch: Record<string, unknown> = {}): IncubationProject =>
  ({
    project_id: 'ip_t221',
    current_stage: 'complete',
    blueprint: { channel: 'male', category: '都市高武', title: '', intro: '' },
    stage_contents: { world: {}, gold_finger: {}, characters: {}, outline: {} },
    ai_content: {},
    ...patch,
  }) as unknown as IncubationProject;

/** 与用户截图同一份缺项数据：6 条阻断（书名 / 简介 / 世界观 / 金手指 / 人设 / 大纲） */
const screenshotProject = () =>
  baseProject({
    stage_contents: {
      world: { fields: { cognition: '这个世界以情绪为燃料' } },
      gold_finger: { fields: { external_form: '签到系统' } },
      characters: { fields: {} },
      outline: { fields: {} },
    },
  });

/** 书名/简介已填（世界观的 AI 补齐前置），框架四阶段仍缺 */
const titledProject = () =>
  baseProject({
    blueprint: { channel: 'male', category: '都市高武', title: '测试书名', intro: '测试简介' },
    stage_contents: {
      world: { fields: { cognition: '这个世界以情绪为燃料' } },
      gold_finger: { fields: { external_form: '签到系统' } },
      characters: { fields: {} },
      outline: { fields: {} },
    },
  });

/** 必填项全齐，只剩一条提醒（铁则只有 2 条） */
const passingWithTip = () =>
  baseProject({
    blueprint: { channel: 'male', category: '都市高武', title: '测试书名', intro: '测试简介' },
    stage_contents: {
      world: { fields: { cognition: 'a', core_variable: 'b', iron_rules: '铁则一\n铁则二', three_layers: 'c' } },
      gold_finger: { fields: { external_form: 'a', mechanism: 'b' } },
      characters: { fields: { protagonist: 'a', growth_path: 'b' } },
      outline: { fields: { starting_point: 'a', core_conflict: 'b', main_goal: 'c', development_stages: 'd', final_direction: 'e' } },
    },
  });

const rows = (c: HTMLElement) => Array.from(c.querySelectorAll<HTMLElement>('[data-qc-row]'));
const groupOf = (c: HTMLElement, stage: string) => c.querySelector(`[data-qc-group="${stage}"]`) as HTMLElement | null;
const onNavigate = () => vi.fn<(s: IncubationStageKey) => void>();

/** 测试里的"阶段面板"：一个带标签的 textarea，用来验证"跳过去真的聚焦到那一格" */
const fakeStageDom = (label: string) => {
  const host = document.createElement('div');
  host.innerHTML = `<div class="cell"><div class="label">${label}</div><textarea></textarea></div>`;
  document.body.appendChild(host);
  return host.querySelector('textarea') as HTMLTextAreaElement;
};

beforeEach(() => {
  document.body.innerHTML = '';
  vi.mocked(generateStageModule).mockClear();
});

describe('T-221 质量检查浮层', () => {
  it('a. 每条都能点：点了跳到对应阶段，并把那一格滚进视野 + 聚焦', async () => {
    const nav = onNavigate();
    // 世界观第一条缺的是「核心差异变量」：点世界观的这一条，要落到那一格上
    const ta = fakeStageDom('核心差异变量（单一变量推演）');
    const { container } = render(
      <QualityCheckPanel project={screenshotProject()} isDark={false} onNavigate={nav} />,
    );
    // 六条全是可点的按钮（不是 <div> 装饰）
    expect(rows(container)).toHaveLength(6);
    expect(rows(container).every((r) => r.tagName === 'BUTTON')).toBe(true);

    const worldRow = groupOf(container, 'world')!.querySelector('[data-qc-row]') as HTMLElement;
    expect(worldRow.dataset.field).toBe('core_variable');
    fireEvent.click(worldRow);

    expect(nav).toHaveBeenCalledWith('world');
    // 目标阶段渲染完后再高亮：等那一轮定时器
    await waitFor(() => expect(ta.getAttribute('data-qc-focus')).toBe('world:core_variable'));
    expect(document.activeElement).toBe(ta);

    // 书名那一条要跳 title 阶段，并落到"书名"那一格（不是简介）
    const titleRow = groupOf(container, 'title')!.querySelectorAll('[data-qc-row]')[0] as HTMLElement;
    expect(titleRow.dataset.field).toBe('title');
    fireEvent.click(titleRow);
    expect(nav).toHaveBeenCalledWith('title');
  });

  it('a2. 找不到那一格时不做假的"高亮过"（返回 null，不抛错）', () => {
    expect(applyFieldHighlight('world', 'cognition', '根本不存在的标签')).toBeNull();
  });

  it('b. 每条都说清"需要什么 / 已完成几项"，不是只说未完成', () => {
    const { container } = render(
      <QualityCheckPanel project={screenshotProject()} isDark={false} onNavigate={onNavigate()} />,
    );
    const worldRow = groupOf(container, 'world')!.querySelector('[data-qc-row]') as HTMLElement;
    // 世界观：4 项必填，只填了 1 项
    expect(worldRow.textContent).toContain('需要 4 项 · 已完成 1/4');
    // 金手指是"四选二"，必须把这句说出来，否则用户不知道 1/4 已经接近够格
    const gfRow = groupOf(container, 'gold_finger')!.querySelector('[data-qc-row]') as HTMLElement;
    expect(gfRow.textContent).toContain('需要 4 项里至少 2 项 · 已完成 1/4');
    // 说清点它会去哪
    expect(worldRow.textContent).toContain('点这里去「世界观」补');
    // 报告原文与人话进度同时在场（原文说缺哪几项，进度说几项里完成几项）
    expect(worldRow.textContent).toContain('世界观核心层未完成');
    expect(progressText(stageProgress(screenshotProject(), STAGE_REQUIREMENTS[2]))).toBe('需要 4 项 · 已完成 1/4');
  });

  it('c. 顶部统计是数出来的：阻断/提醒分别等于各自列表条数', () => {
    const { container } = render(
      <QualityCheckPanel project={screenshotProject()} isDark={false} onNavigate={onNavigate()} />,
    );
    const blockingRows = rows(container).filter((r) => r.dataset.severity === 'blocking');
    const tipRows = rows(container).filter((r) => r.dataset.severity === 'suggestion');
    expect(blockingRows).toHaveLength(6);
    expect(tipRows).toHaveLength(0);
    expect(container.querySelector('[data-qc-stat="blocking"]')!.textContent).toContain('阻断 6 项');
    expect(container.querySelector('[data-qc-stat="suggestions"]')!.textContent).toContain('提醒 0 项');
    // 检查时间必须真的显示（不是「未知」占位）
    expect(container.querySelector('[data-qc-stat="checked-at"]')!.textContent).toMatch(/检查于 \d{1,2}:\d{2}:\d{2}/);

    // 换一份数据（4 条阻断）统计必须跟着变——写死数字在这里当场红
    const second = render(
      <QualityCheckPanel project={titledProject()} isDark={false} onNavigate={onNavigate()} />,
    );
    expect(second.container.querySelector('[data-qc-stat="blocking"]')!.textContent).toContain('阻断 4 项');
    expect(rows(second.container).filter((r) => r.dataset.severity === 'blocking')).toHaveLength(4);
  });

  it('c2. 提醒单独计数：只剩一条提醒时阻断为 0、提醒为 1，行数与统计一致', () => {
    const { container } = render(
      <QualityCheckPanel project={passingWithTip()} isDark={false} onNavigate={onNavigate()} />,
    );
    const tipRows = rows(container).filter((r) => r.dataset.severity === 'suggestion');
    expect(tipRows).toHaveLength(1);
    expect(tipRows[0].textContent).toContain('铁则仅 2 条');
    expect(container.querySelector('[data-qc-stat="blocking"]')!.textContent).toContain('阻断 0 项');
    expect(container.querySelector('[data-qc-stat="suggestions"]')!.textContent).toContain('提醒 1 项');
    expect(container.querySelector('[data-qc-stat="passed"]')!.textContent).toContain('已通过 6 / 6 个阶段');
  });

  it('d. 按阶段分组：只在有问题的阶段出现分组，且顺序跟着阶段流程走', () => {
    const { container } = render(
      <QualityCheckPanel project={screenshotProject()} isDark={false} onNavigate={onNavigate()} />,
    );
    const stages = Array.from(container.querySelectorAll('[data-qc-group]')).map(
      (g) => (g as HTMLElement).dataset.qcGroup,
    );
    // 分类与标签已经填了 → 不出分组；其余五组按流程顺序
    expect(stages).toEqual(['title', 'world', 'gold_finger', 'characters', 'outline']);
    expect(groupOf(container, 'title')!.textContent).toContain('阻断 2');
    expect(within(groupOf(container, 'outline')!).getByText('主线大纲')).toBeTruthy();
  });

  it('e. 「让 AI 补齐这一阶段」调的是现有补齐通道，参数里带阶段名与缺的那几项', async () => {
    const nav = onNavigate();
    const onFilled = vi.fn();
    const project = titledProject();
    const { container } = render(
      <QualityCheckPanel project={project} isDark={false} onNavigate={nav} onFieldsFilled={onFilled} />,
    );
    const group = groupOf(container, 'world')!;
    fireEvent.click(within(group).getByRole('button', { name: /让 AI 补齐这一阶段/ }));

    await waitFor(() => expect(generateStageModule).toHaveBeenCalledTimes(1));
    const [stage, targets, ctx] = vi.mocked(generateStageModule).mock.calls[0];
    expect(stage).toBe('world');
    expect((targets as Array<{ key: string }>).map((t) => t.key)).toEqual([
      'core_variable',
      'iron_rules',
      'three_layers',
    ]);
    // 每格都带着该阶段面板自身的标签/提示（不另抄一份文案）
    expect((targets as Array<{ label: string; hint: string }>)[0].label).toContain('核心差异变量');
    expect((targets as Array<{ label: string; hint: string }>)[0].hint.length).toBeGreaterThan(0);
    expect(ctx).toBeTruthy();

    await waitFor(() => expect(onFilled).toHaveBeenCalledTimes(1));
    const [stage2, fields] = onFilled.mock.calls[0] as [string, Record<string, string>];
    expect(stage2).toBe('world');
    expect(Object.keys(fields).sort()).toEqual(['core_variable', 'iron_rules', 'three_layers']);
  });

  it('e2. 前置阶段没内容时一票不发，就地说明先做什么（不弹 3 秒 toast）', async () => {
    const { container } = render(
      <QualityCheckPanel project={screenshotProject()} isDark={false} onNavigate={onNavigate()} onFieldsFilled={vi.fn()} />,
    );
    fireEvent.click(within(groupOf(container, 'world')!).getByRole('button', { name: /让 AI 补齐这一阶段/ }));
    await waitFor(() =>
      expect(container.querySelector('[data-qc-fill-note="world"]')!.textContent).toContain('先完成「书名与简介」'),
    );
    expect(generateStageModule).not.toHaveBeenCalled();
  });

  it('f. 补齐成功后列表刷新、统计减少（按最新 project 重算，不是缓存）', async () => {
    const nav = onNavigate();
    /** 模拟真实页面：Footer 把补齐结果落库 → project 变了 → 浮层自动重算 */
    const Harness = () => {
      const [project, setProject] = React.useState(titledProject());
      return (
        <QualityCheckPanel
          project={project}
          isDark={false}
          onNavigate={nav}
          onFieldsFilled={(stage, fields) =>
            setProject((prev) => {
              const cur = prev.stage_contents[stage] ?? {};
              return {
                ...prev,
                stage_contents: { ...prev.stage_contents, [stage]: { ...cur, fields: { ...(cur.fields ?? {}), ...fields } } },
              } as IncubationProject;
            })
          }
        />
      );
    };
    const { container } = render(<Harness />);
    expect(container.querySelector('[data-qc-stat="blocking"]')!.textContent).toContain('阻断 4 项');
    expect(rows(container)).toHaveLength(4);

    fireEvent.click(within(groupOf(container, 'world')!).getByRole('button', { name: /让 AI 补齐这一阶段/ }));

    await waitFor(() => expect(container.querySelector('[data-qc-stat="blocking"]')!.textContent).toContain('阻断 3 项'));
    // 世界观不再有阻断；补出来的铁则只有 1 条，于是转成一条提醒（剩下的问题照样看得见）
    const worldGroup = groupOf(container, 'world')!;
    expect(worldGroup.querySelectorAll('[data-qc-row]').length).toBe(1);
    expect(worldGroup.querySelector('[data-qc-row]')!.getAttribute('data-severity')).toBe('suggestion');
    expect(rows(container).filter((r) => r.dataset.severity === 'blocking')).toHaveLength(3);
    expect(container.querySelector('[data-qc-stat="suggestions"]')!.textContent).toContain('提醒 1 项');
    expect(container.querySelector('[data-qc-stat="passed"]')!.textContent).toContain('已通过 3 / 6 个阶段');
  });

  it('g. 浮层里不出现内部术语「机械检查」与病句「完整报告即…」（源码 + 渲染两处都查）', () => {
    const { container } = render(
      <QualityCheckPanel project={screenshotProject()} isDark={false} onNavigate={onNavigate()} />,
    );
    const text = container.textContent ?? '';
    expect(text).not.toContain('机械检查');
    expect(text).not.toContain('完整报告即');
    expect(text).toContain('必填项检查');

    for (const file of ['QualityCheckPanel.tsx', 'IncubationFooter.tsx']) {
      const src = readFileSync(join(process.cwd(), 'src/components/incubation', file), 'utf8');
      // 注释里也不许留这种口径：将来有人照着注释抄回界面
      expect(src).not.toContain('机械检查');
      expect(src).not.toContain('完整报告即');
    }
  });

  it('h. 与步骤条同一句口径：同一常量 STAGE_CHECK_RULE 两处引用', () => {
    const { container } = render(
      <QualityCheckPanel project={screenshotProject()} isDark={false} onNavigate={onNavigate()} />,
    );
    expect(container.querySelector('[data-qc-note]')!.textContent).toBe(STAGE_CHECK_RULE);
    // 同一常量两处引用：浮层（本文件）与步骤条（T-220 的 IncubationProgress）都读 plainCopy 这一份，
    // 各写一遍就会出现两套口径——用户还是不知道该信哪个
    const panelSrc = readFileSync(join(process.cwd(), 'src/components/incubation/QualityCheckPanel.tsx'), 'utf8');
    const progressSrc = readFileSync(join(process.cwd(), 'src/components/incubation/IncubationProgress.tsx'), 'utf8');
    expect(panelSrc).toContain('STAGE_CHECK_RULE');
    expect(progressSrc).toContain('STAGE_CHECK_RULE');
  });

  it('j. 进度口径与质量检查同源：占位词「暂无」两边都算没填', () => {
    const p = baseProject({
      stage_contents: {
        world: { fields: { cognition: 'a', core_variable: 'b', iron_rules: '暂无', three_layers: 'c' } },
      },
    });
    expect(isFilled('暂无')).toBe(false);
    const report = checkIncubationCompleteness(p);
    expect(report.blocking.some((b) => b.stage === 'world')).toBe(true);
    const req = STAGE_REQUIREMENTS.find((r) => r.stage === 'world')!;
    expect(stageProgress(p, req).done).toBe(3);
    expect(stageProgress(p, req).missing.map((m) => m.key)).toEqual(['iron_rules']);
  });
});

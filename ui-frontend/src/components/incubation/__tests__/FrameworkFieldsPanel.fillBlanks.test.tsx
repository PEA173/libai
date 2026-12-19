// @vitest-environment jsdom
/**
 * 「AI 补齐空格」= 整模块一次生成，再把整篇切回各格。
 *
 * 为什么不再逐格（2026-09-26 两轮重写实测）：44 格问的本来就是同一批世界事实，逐格生成
 * 时每一格都会自己重述一遍。把邻居原文从 160 字压到 24 字想防抄，最大跨格逐字重复反而
 * 从 26-39 字涨到 118-125 字，7 格重写只过 1 格——模型必须在同一篇里看见"这句前面说过"。
 *
 * 锁五件事：
 * 1. 按钮上的数 = 真正要补的格子数（空格子），已有字的不算；
 * 2. 没有空格子时不提供入口（否则点了只发一次空请求）；
 * 3. 补齐前点名要补哪几格，并且文案说的是"整篇一次"——不许承诺做不到的事；
 * 4. 只发一次请求、只带空格子，返回里夹带的已有格子不许覆盖用户写的字；
 * 5. 切分漏了哪一节必须点名，那一格保持空；
 * 6. 「停止补齐」必须真的中断：在途请求被 abort，回来的内容不再落进格子。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import FrameworkFieldsPanel from '@/components/incubation/FrameworkFieldsPanel';
import { checkStageShapes, generateStageModule, type StageModuleResult } from '@/api/incubate';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

const PASS_SHAPE = { criteria: true, passed: true, missing: [], rounds: 1 };
const FAIL_SHAPE = { criteria: true, passed: false, missing: ['铁则需 3-5 条'], rounds: 1 };
const okModule = (keys: string[]) => ({
  fields: Object.fromEntries(keys.map((k) => [k, `整篇生成：${k}`])),
  shapes: Object.fromEntries(keys.map((k) => [k, PASS_SHAPE])),
  unfilled: [] as string[],
  unresolved: [] as string[],
  rounds: 1,
  max_rounds: 5,
  revised: false,
  directive: '',
});

vi.mock('@/api/incubate', () => ({
  generateStageField: vi.fn(async (_s: unknown, t?: { key: string }) => ({
    text: `已生成：${t?.key ?? '?'}`,
    shape: { criteria: true, passed: true, missing: [], rounds: 1 },
  })),
  buildIncubateContext: vi.fn(() => ({ blueprint: {}, stage_contents: {}, ai_content: {}, sources_text: '' })),
  // 组件挂载时用这个 0-token 接口把验收态算回来；桩返回空 = 没有历史验收可恢复
  checkStageShapes: vi.fn(async () => ({})),
  generateStageModule: vi.fn(async (_s: string, ts: Array<{ key: string }>) =>
    okModule((ts ?? []).map((x) => x.key))),
}));

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const SECTIONS = [
  { key: 'a', label: '甲格', hint: 'h', placeholder: '占位甲' },
  { key: 'b', label: '乙格', hint: 'h', placeholder: '占位乙' },
  { key: 'c', label: '丙格', hint: 'h', placeholder: '占位丙' },
];

const projectWith = (fields: Record<string, string>): IncubationProject =>
  ({
    project_id: 'ip_fill',
    current_stage: 'gold_finger',
    blueprint: { channel: 'male', category: '都市高武', title: 'T', intro: 'I' },
    // gold_finger 的前置是 world：补齐入口会先查前置（前置不齐一票不发，
    // 否则整批发出去全被后端在调模型之前 400 掉，看起来就像"按钮点了没反应"）
    stage_contents: { gold_finger: { fields }, world: { fields: { cognition: '这个世界以情绪为燃料' } } },
    ai_content: {},
  }) as unknown as IncubationProject;

const autoSave = () =>
  ({ schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() }) as unknown as
    ReturnType<typeof useAutoSaveIncubation>;

const renderPanel = (fields: Record<string, string>, onSave = autoSave()) => {
  render(
    <App>
      <FrameworkFieldsPanel
        project={projectWith(fields)}
        isDark={false}
        autoSave={onSave}
        stage="gold_finger"
        note="测试模块"
        sections={SECTIONS}
        aiGenerate
      />
    </App>,
  );
  return onSave;
};

const moduleApi = vi.mocked(generateStageModule);
// 挂载时把验收态算回来的 0-token 接口：批量重写入口依赖它
const shapesApi = vi.mocked(checkStageShapes);
const fillBtn = () => screen.getByRole('button', { name: /AI 补齐空格/ });
const reviseBtn = () => screen.getByRole('button', { name: /AI 重写未过的格子/ });
const valueOf = (placeholder: string) =>
  (screen.getByPlaceholderText(placeholder) as HTMLTextAreaElement).value;

beforeEach(() => {
  moduleApi.mockClear();
  shapesApi.mockReset();
  shapesApi.mockResolvedValue({});
  moduleApi.mockImplementation((async (_s: string, ts: Array<{ key: string }>) =>
    okModule(ts.map((x) => x.key))) as typeof generateStageModule);
});

describe('AI 重写未过的格子（有字但没过形状）', () => {
  it('只把"有判据、没通过、且有字"的格子算进名单', async () => {
    shapesApi.mockResolvedValueOnce({
      a: PASS_SHAPE,
      b: FAIL_SHAPE,
      c: { criteria: false, passed: null, missing: [], rounds: 1 },
    });
    renderPanel({ a: '甲已过', b: '乙与别的格子逐字重复 125 字', c: '丙没有判据' });
    await waitFor(() => expect(reviseBtn().textContent).toContain('1'));
    expect(screen.queryByRole('button', { name: /AI 补齐空格/ })).toBeNull();
  });

  it('点重写：带这一版正文并声明 revise 走修订模式，名单外的格子不许被顺手改掉', async () => {
    shapesApi.mockResolvedValueOnce({ a: PASS_SHAPE, b: FAIL_SHAPE, c: PASS_SHAPE });
    moduleApi.mockImplementation((async (_s: string, ts: Array<{ key: string }>) => ({
      ...okModule(ts.map((t) => t.key)),
      // 模型在同一次生成里把已过形状的甲格也重写了：不许盖掉
      fields: { b: '重写后的乙格：把抄来的那句换成它带来的新后果', a: 'AI 顺手重写的甲格' },
    })) as typeof generateStageModule);
    renderPanel({ a: '我自己写的甲格', b: '乙的旧稿与铁则逐字重复', c: '丙的旧稿' });
    await waitFor(() => expect(reviseBtn().textContent).toContain('1'));
    fireEvent.click(reviseBtn());
    await screen.findByText(/整篇重写这 1 个没过形状的格子/);
    fireEvent.click(screen.getByText('开始重写'));

    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(1));
    const targets = moduleApi.mock.calls[0][1];
    expect(targets.map((t) => t.key)).toEqual(['b']);
    expect(targets[0].current).toBe('乙的旧稿与铁则逐字重复');
    expect(targets[0].revise).toBe(true);
    fireEvent.click(await screen.findByText('采纳写入'));
    await waitFor(() => expect(valueOf('占位乙')).toBe('重写后的乙格：把抄来的那句换成它带来的新后果'));
    expect(valueOf('占位甲')).toBe('我自己写的甲格');
    expect(valueOf('占位丙')).toBe('丙的旧稿');
  });

  it('重写轮次同样受 max_rounds 约束，过了就停', async () => {
    shapesApi.mockResolvedValueOnce({ a: PASS_SHAPE, b: FAIL_SHAPE, c: PASS_SHAPE });
    let n = 0;
    moduleApi.mockImplementation((async (_s: string, ts: Array<{ key: string }>) => {
      n += 1;
      return {
        ...okModule(ts.map((t) => t.key)),
        shapes: { b: n >= 2 ? PASS_SHAPE : FAIL_SHAPE },
        max_rounds: 3,
      };
    }) as typeof generateStageModule);
    renderPanel({ a: '甲', b: '乙的旧稿', c: '丙' });
    await waitFor(() => expect(reviseBtn().textContent).toContain('1'));
    fireEvent.click(reviseBtn());
    fireEvent.click(screen.getByText('开始重写'));
    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(2));
    await new Promise((r) => setTimeout(r, 60));
    expect(moduleApi).toHaveBeenCalledTimes(2);   // 第 2 轮过了就不许再多花钱
  });
});

describe('AI 补齐空格（整模块一篇生成）', () => {
  it('按钮上的数就是真正要补的格数', () => {
    renderPanel({ b: '已有内容' });
    expect(fillBtn().textContent).toContain('2');
  });

  it('没有空格子时不提供这个按钮', () => {
    renderPanel({ a: 'x', b: 'y', c: 'z' });
    expect(screen.queryByRole('button', { name: /AI 补齐空格/ })).toBeNull();
  });

  it('补齐前点名要补哪几格，并说清这是整篇一次生成', async () => {
    renderPanel({ b: '我自己写的乙格' });
    fireEvent.click(fillBtn());
    const title = await screen.findByText('补齐这 2 个空格子？');
    const wrap = title.closest('.ant-modal-wrap') as HTMLElement;
    const body = within(wrap).getByText(/甲格/);
    expect(body.textContent).toContain('丙格');
    expect(body.textContent).not.toContain('乙格');
    // 旧文案承诺"逐格生成、每格一次调用"——实现早已换成整篇，文案再留着就是骗人
    expect(body.textContent).toContain('整篇');
    expect(body.textContent).not.toMatch(/每格一次|逐格生成/);
    expect(moduleApi).not.toHaveBeenCalled();
  });

  it('只发一次请求、只带空格子；返回里夹带的已有格子不许覆盖用户写的字', async () => {
    const onSave = renderPanel({ b: '我自己写的乙格' });
    moduleApi.mockImplementation((async () => ({
      ...okModule(['a', 'c']),
      // 模型在同一次生成里顺手把乙格也重写了：用户写的字不能被它盖掉
      fields: { a: '整篇生成：a', b: 'AI 重写乙格', c: '整篇生成：c' },
    })) as typeof generateStageModule);
    fireEvent.click(fillBtn());
    fireEvent.click(screen.getByText('开始补齐'));

    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(1));
    const targets = moduleApi.mock.calls[0][1];
    expect(targets.map((t) => t.key)).toEqual(['a', 'c']);
    // 预览采纳口径：生成先进预览，点采纳才写格子
    fireEvent.click(await screen.findByText('采纳写入'));
    await waitFor(() => expect(valueOf('占位甲')).toBe('整篇生成：a'));
    expect(valueOf('占位丙')).toBe('整篇生成：c');
    expect(valueOf('占位乙')).toBe('我自己写的乙格');
    const calls = (onSave.schedule as unknown as { mock: { calls: [any][] } }).mock.calls;
    const last = calls.map((c) => c[0]).filter((x) => x?.stage_contents).at(-1);
    expect(last.stage_contents.gold_finger.fields.b).toBe('我自己写的乙格');
  });

  it('切分漏了哪一节必须点名，那一格保持空', async () => {
    renderPanel({});
    moduleApi.mockImplementation((async (_s: string, _ts: Array<{ key: string }>) => ({
      fields: { a: '整篇生成：a', c: '整篇生成：c' },
      shapes: { a: PASS_SHAPE, c: PASS_SHAPE },
      unfilled: ['乙格'],
      unresolved: [],
      rounds: 1,
    }) as any) as typeof generateStageModule);
    fireEvent.click(fillBtn());
    fireEvent.click(screen.getByText('开始补齐'));

    // 预览里点名漏节，采纳后那格保持空
    const modalText = await screen.findByText(/仍漏 1 节：乙格/);
    expect(modalText).toBeTruthy();
    fireEvent.click(screen.getByText('采纳写入'));
    await waitFor(() => expect(valueOf('占位甲')).toBe('整篇生成：a'));
    expect(valueOf('占位乙')).toBe('');
  });

  it('一轮没过要再来一轮，且第二轮要把上一版正文回传成 current', async () => {
    renderPanel({});
    let n = 0;
    moduleApi.mockImplementation((async (_s: string, ts: Array<{ key: string; current: string }>) => {
      n += 1;
      if (n === 1) {
        return {
          fields: { a: '第一版的甲格', c: '第一版的丙格' },
          shapes: { a: FAIL_SHAPE, c: PASS_SHAPE },
          unfilled: [], unresolved: ['【甲格】铁则需 3-5 条'], rounds: 1, max_rounds: 5, revised: false,
          directive: '这一版没通过形状验收：【甲格】铁则需 3-5 条',
        };
      }
      return okModule(ts.map((t) => t.key));
    }) as typeof generateStageModule);
    fireEvent.click(fillBtn());
    fireEvent.click(screen.getByText('开始补齐'));

    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(2));
    // 第二轮是「修订」不是「重来」：上一版正文必须原样回传，后端据此只改没过的节
    const second = moduleApi.mock.calls[1][1];
    expect(second.find((t) => t.key === 'a')?.current).toBe('第一版的甲格');
    expect(second.find((t) => t.key === 'c')?.current).toBe('第一版的丙格');
  });

  it('第一轮就全过则不许再打第二轮（每轮都是一次付费调用）', async () => {
    renderPanel({});
    fireEvent.click(fillBtn());
    fireEvent.click(screen.getByText('开始补齐'));
    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(1));
    fireEvent.click(await screen.findByText('采纳写入'));
    await waitFor(() => expect(valueOf('占位甲')).toBe('整篇生成：a'));
    await new Promise((r) => setTimeout(r, 60));
    expect(moduleApi).toHaveBeenCalledTimes(1);
  });

  it('跑到轮次上限仍没过：如实报还剩几格，不许假绿', async () => {
    renderPanel({});
    moduleApi.mockImplementation((async (_s: string, ts: Array<{ key: string }>) => ({
      fields: Object.fromEntries(ts.map((t) => [t.key, `始终不合格的${t.key}`])),
      shapes: Object.fromEntries(ts.map((t) => [t.key, FAIL_SHAPE])),
      unfilled: [], unresolved: ['全都缺件'], rounds: 1, max_rounds: 2, revised: true,
      directive: '还是没过',
    })) as typeof generateStageModule);
    fireEvent.click(fillBtn());
    fireEvent.click(screen.getByText('开始补齐'));

    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(2));
    await new Promise((r) => setTimeout(r, 60));
    expect(moduleApi).toHaveBeenCalledTimes(2);   // 上限之外一票都不许多打
    expect(await screen.findByText(/仍有 3 格未过形状/)).toBeTruthy();
  });

  it('中途停止就不许再打下一轮', async () => {
    let release: (v: StageModuleResult) => void = () => {};
    moduleApi.mockImplementation((async () => new Promise<StageModuleResult>((resolve) => { release = resolve; })) as typeof generateStageModule);
    renderPanel({});
    fireEvent.click(fillBtn());
    fireEvent.click(screen.getByText('开始补齐'));
    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: /停止（第 1 轮/ }));
    release({
      fields: { a: '整篇生成：a', c: '整篇生成：c' },
      shapes: { a: FAIL_SHAPE, c: PASS_SHAPE },
      unfilled: [], unresolved: [], rounds: 1, max_rounds: 5, revised: false, directive: 'x',
    });
    await new Promise((r) => setTimeout(r, 120));
    expect(moduleApi).toHaveBeenCalledTimes(1);
  });

  it('批量整篇生成期间，不许有任何一格亮起假的"停止（第 0 轮）"', async () => {
    let release: (v: StageModuleResult) => void = () => {};
    moduleApi.mockImplementation((async () => new Promise<StageModuleResult>((r) => { release = r; })) as typeof generateStageModule);
    renderPanel({});
    fireEvent.click(fillBtn());
    fireEvent.click(screen.getByText('开始补齐'));
    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(1));
    // 批量有自己的停止按钮；单格按钮借用同一个 busy 标记时会亮出「停止（第 0 轮）」
    const perCell = [...document.querySelectorAll('button')].map((b) => (b.textContent || '').trim());
    expect(perCell.filter((t) => /^停止（第 0 轮）$/.test(t))).toEqual([]);
    expect(perCell.some((t) => t.startsWith('AI 写这格'))).toBe(true);
    release(okModule(['a', 'b', 'c']));
    await new Promise((r) => setTimeout(r, 60));
  });

  it('停止补齐要中断在途请求，回来的内容不再落进格子', async () => {
    let release: (v: ReturnType<typeof okModule>) => void = () => {};
    let signal: AbortSignal | undefined;
    moduleApi.mockImplementation((async (_s: string, _t: unknown, _c: unknown, sig?: AbortSignal) => {
      signal = sig;
      return await new Promise((resolve) => { release = resolve; });
    }) as typeof generateStageModule);
    const onSave = renderPanel({});
    fireEvent.click(fillBtn());
    fireEvent.click(screen.getByText('开始补齐'));
    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(1));
    expect(signal).toBeInstanceOf(AbortSignal);

    fireEvent.click(screen.getByRole('button', { name: /停止（第 1 轮/ }));
    expect(signal?.aborted).toBe(true);

    release(okModule(['a', 'b', 'c']));
    await new Promise((r) => setTimeout(r, 80));
    expect(valueOf('占位甲')).toBe('');
    expect(onSave.schedule).not.toHaveBeenCalled();
  });
});

/**
 * 工单 104：换线（书名/卖点改了）之后要把整模块推倒重写。
 * 关键不是"再点一次生成"，而是**旧稿不许再进模型**——同日实测：简介带着旧稿重生成，
 * 提示词写了"严禁照抄其中任何一句"，模型仍然逐字复读，两次输出完全相同。
 */
describe('推翻整模块重写（换线用）', () => {
  const pivotBtn = () => screen.getByRole('button', { name: /推翻整模块重写/ });

  it('入口点名有几格会被覆盖', async () => {
    renderPanel({ a: '甲旧内容（至高兵王签到系统）', b: '乙旧内容', c: '' });
    await screen.findByRole('button', { name: /推翻整模块重写（3）/ });
    expect(pivotBtn()).toBeTruthy();
  });

  it('确认文案必须说清"旧稿不送进模型"和会覆盖现有内容', async () => {
    renderPanel({ a: '甲旧内容', b: '乙旧内容', c: '' });
    fireEvent.click(await screen.findByRole('button', { name: /推翻整模块重写/ }));
    const text = [...document.querySelectorAll('.ant-modal-body')].map((n) => n.textContent).join('\n');
    expect(text).toMatch(/旧内容不送|不送进模型/);
    expect(text).toMatch(/覆盖/);
  });

  it('发出的每一格 current 必须是空串、revise=false（送旧稿=让它抄回去）', async () => {
    renderPanel({ a: '甲旧内容', b: '乙旧内容', c: '' });
    fireEvent.click(await screen.findByRole('button', { name: /推翻整模块重写/ }));
    fireEvent.click(screen.getByRole('button', { name: /开始重写/ }));
    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(1));
    const targets = moduleApi.mock.calls[0][1] as unknown as Array<Record<string, unknown>>;
    expect(targets.map((t) => t.key)).toEqual(['a', 'b', 'c']);
    for (const t of targets) {
      expect(t.current).toBe('');
      expect(t.revise).toBe(false);
    }
  });

  it('整模块重写不受"只补空格"限制：三格全部会被新稿覆盖', async () => {
    const onSave = renderPanel({ a: '甲旧内容', b: '乙旧内容', c: '丙旧内容' });
    fireEvent.click(await screen.findByRole('button', { name: /推翻整模块重写/ }));
    fireEvent.click(screen.getByRole('button', { name: /开始重写/ }));
    await waitFor(() => expect(moduleApi).toHaveBeenCalledTimes(1));
    fireEvent.click(await screen.findByText('采纳写入'));
    await waitFor(() => expect(valueOf('占位甲')).toBe('整篇生成：a'));
    expect(valueOf('占位乙')).toBe('整篇生成：b');
    expect(valueOf('占位丙')).toBe('整篇生成：c');
    expect(onSave.schedule).toHaveBeenCalled();
  });
});

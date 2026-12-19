// @vitest-environment jsdom
/**
 * 每个分格都要能单独叫 AI 补（世界观/金手指/核心人设/主线大纲共用这套表单）
 *
 * 实测（2026-09-25 小白走查）：四阶段 38 个格子只有 4 个「整批生成」按钮，
 * 提示词又只要求 4/2/5 个键 → AI 一次填 19 格，另 19 格只能手写；想补一格
 * 只能重跑整阶段（实测一次 3 分钟、一次 6.5 分钟，结果还是同样那几个键）。
 *
 * 锁住三件事：
 * 1. 空格子点一下就写入，并把「同模块已填维度」一起带上（否则单格会和整模块打架）；
 * 2. 格子里已有字时先问再覆盖（AI 永不静默覆盖用户内容）；
 * 3. 失败原因写在格子下面，不能只弹一条会消失的 toast。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import FrameworkFieldsPanel from '@/components/incubation/FrameworkFieldsPanel';
import { generateStageField } from '@/api/incubate';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

vi.mock('@/api/incubate', () => ({
  generateStageField: vi.fn(async () => ({
    text: '吞噬的每一份嫉妒都会在心脏上留一道疤，疤满七道，心魇就会反过来吞宿主。',
    shape: { criteria: true, passed: true, missing: [], rounds: 1 },
    directive: '',
    max_rounds: 5,
  })),
  buildIncubateContext: vi.fn(() => ({ blueprint: {}, stage_contents: {}, ai_content: {}, sources_text: '' })),
  // 组件挂载时用这个 0-token 接口把验收态算回来；桩返回空 = 没有历史验收可恢复
  checkStageShapes: vi.fn(async () => ({})),
  // 补齐已改成整模块一次生成，桩必须提供同名导出，否则组件拿到 undefined
  generateStageModule: vi.fn(async (_s: string, ts: Array<{ key: string }>) => ({
    fields: Object.fromEntries((ts ?? []).map((x) => [x.key, `整篇生成：${x.key}`])),
    shapes: Object.fromEntries((ts ?? []).map((x) => [x.key, { criteria: true, passed: true, missing: [], rounds: 1 }])),
    unfilled: [], unresolved: [], rounds: 1,
  })),
}));

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const SECTIONS = [
  { key: 'limits', label: '限制', hint: '哪些事情金手指做不到？越界会怎样？', placeholder: '边界与不可做的事情' },
  { key: 'growth', label: '成长方式', hint: '能力随剧情如何分阶段解锁？', placeholder: '分阶段解锁' },
];

const projectWith = (fields: Record<string, string>): IncubationProject =>
  ({
    project_id: 'ip_field',
    current_stage: 'gold_finger',
    blueprint: { channel: 'male', category: '都市高武', title: '都市高武：我靠吞噬嫉妒成神', intro: '简介' },
    stage_contents: { gold_finger: { fields } },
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

const mockApi = vi.mocked(generateStageField);
const writeBtn = (i: number) => screen.getAllByRole('button', { name: /AI 写这格/ })[i];

const passOnce = (text: string) => ({
  text, shape: { criteria: true, passed: true, missing: [], rounds: 1 }, directive: '', max_rounds: 5,
});
const failOnce = (text: string, missing: string[]) => ({
  text,
  shape: { criteria: true, passed: false, missing, rounds: 1 },
  directive: `上一版「限制」没通过形状检查，缺：${missing.join('、')}。`,
  max_rounds: 5,
});

beforeEach(() => mockApi.mockClear());

describe('分格 AI 按钮', () => {
  it('形状未过时：内容照写、但格子上点名缺哪几件（不假绿也不阻断）', async () => {
    mockApi.mockResolvedValueOnce({
      text: '这是一个系统，能让主角变强。',
      shape: { criteria: true, passed: false, missing: ['写清怎么触发', '写清收益是什么'], rounds: 1 },
      directive: '上一版「限制」没通过形状检查，缺：写清怎么触发、写清收益是什么。',
      max_rounds: 1,
    });
    renderPanel({});
    fireEvent.click(writeBtn(0));
    fireEvent.click(await screen.findByText('采纳写入'));
    // 第一轮就报「重写 N 遍后仍缺」是假话：轮数由客户端记，第一轮只能说"没过"
    const warn = await screen.findByText(/没过形状检查，缺 2 件/);
    expect(warn.textContent).toContain('写清怎么触发');
    expect(screen.getByText('只补缺项')).toBeTruthy();
    expect(screen.getByPlaceholderText('边界与不可做的事情')).toHaveValue('这是一个系统，能让主角变强。');
  });

  it('没有判据的格子不许显示"检查通过"', async () => {
    mockApi.mockResolvedValueOnce({
      text: '这一格 AI 写完了。',
      shape: { criteria: false, passed: null, missing: [], rounds: 1 },
      directive: '', max_rounds: 5,
    });
    renderPanel({});
    fireEvent.click(writeBtn(0));
    fireEvent.click(await screen.findByText('采纳写入'));
    expect((await screen.findAllByText(/这格还没有可机械检查的判据/)).length).toBeGreaterThan(0);
    expect(screen.queryByText(/形状检查通过/)).toBeNull();
  });

  it('每一格都有自己的 AI 按钮', () => {
    renderPanel({});
    expect(writeBtn(0)).toBeTruthy();
    expect(writeBtn(1)).toBeTruthy();
  });

  it('空格子：生成先进预览，采纳才写入，并把同模块已填维度一起送去', async () => {
    mockApi.mockResolvedValueOnce({
      text: '吞噬的每一份嫉妒都会在心脏上留一道疤，疤满七道就会被反噬。',
      shape: { criteria: true, passed: true, missing: [], rounds: 1 },
      directive: '', max_rounds: 5,
    });
    const onSave = renderPanel({ growth: '第一次扩展在学院大比之后。' });
    fireEvent.click(writeBtn(0));
    await waitFor(() => expect(mockApi).toHaveBeenCalledTimes(1));
    const [stage, target] = mockApi.mock.calls[0];
    expect(stage).toBe('gold_finger');
    expect(target.key).toBe('limits');
    expect(target.label).toBe('限制');
    expect(target.hint).toContain('哪些事情金手指做不到');
    expect(target.siblings).toContain('成长方式');
    expect(target.current).toBe('');
    fireEvent.click(await screen.findByText('采纳写入'));
    await waitFor(() =>
      expect(screen.getByPlaceholderText('边界与不可做的事情')).toHaveValue(
        '吞噬的每一份嫉妒都会在心脏上留一道疤，疤满七道就会被反噬。'
      )
    );
    const schedule = onSave.schedule as unknown as { mock: { calls: [any][] } };
    const payload = schedule.mock.calls.map((c) => c[0]).filter((x) => x?.stage_contents).at(-1);
    expect(payload.stage_contents.gold_finger.fields.limits).toContain('疤满七道');
    // 不能把同模块其它格子写空：本地已有内容必须一起提交
    expect(payload.stage_contents.gold_finger.fields.growth).toContain('学院大比');
  });

  it('格子里已有字：先问再覆盖，不确认就不调用模型', async () => {
    renderPanel({ limits: '我自己写的限制：每天只能用一次。' });
    fireEvent.click(screen.getByRole('button', { name: /AI 重写这格/ }));
    expect(mockApi).not.toHaveBeenCalled();
    await screen.findByText('覆盖这一格「限制」？');
    expect(await screen.findByText(/里面已经有 16 字你写的内容/)).toBeTruthy();
    fireEvent.click(screen.getByText('保留我写的'));
    expect(mockApi).not.toHaveBeenCalled();
    expect(screen.getByPlaceholderText('边界与不可做的事情')).toHaveValue('我自己写的限制：每天只能用一次。');
  });

  it('确认后才调用；失败时原因写在格子下面，原文不动', async () => {
    mockApi.mockRejectedValueOnce(new Error('AI 没有给出「限制」的内容——它交回的是思考过程。'));
    renderPanel({ limits: '我自己写的限制：每天只能用一次。' });
    fireEvent.click(screen.getByRole('button', { name: /AI 重写这格/ }));
    fireEvent.click(await screen.findByText('确认覆盖'));
    await waitFor(() => expect(mockApi).toHaveBeenCalledTimes(1));
    const why = await screen.findByText(/AI 没写成/);
    expect(why.textContent).toContain('思考过程');
    expect(screen.getByPlaceholderText('边界与不可做的事情')).toHaveValue('我自己写的限制：每天只能用一次。');
  });

  it('一轮没过要自动再来一轮，第二轮声明只补缺项并带上这一版正文', async () => {
    mockApi
      .mockResolvedValueOnce(failOnce('这一版还缺两件。', ['写清怎么触发']))
      .mockResolvedValueOnce(passOnce('触发：对方对主角产生嫉妒且视线相接；代价：每吞一份嫉妒心脏留一道疤。'));
    renderPanel({});
    fireEvent.click(writeBtn(0));
    await waitFor(() => expect(mockApi).toHaveBeenCalledTimes(2));
    const second = mockApi.mock.calls[1][1];
    expect(second.current).toBe('这一版还缺两件。');
    expect(second.revise).toBe(true);
    expect(await screen.findByText(/AI 重写 2 遍后仍缺 0 件|形状检查通过/)).toBeTruthy();
  });

  it('一次就过则不许多打一次模型', async () => {
    mockApi.mockResolvedValueOnce(passOnce('触发：视线相接；代价：每吞一份嫉妒心脏留一道疤。'));
    renderPanel({});
    fireEvent.click(writeBtn(0));
    await waitFor(() => expect(mockApi).toHaveBeenCalledTimes(1));
    expect(mockApi.mock.calls[0][1].revise).toBeFalsy();
    await new Promise((r) => setTimeout(r, 60));
    expect(mockApi).toHaveBeenCalledTimes(1);
  });

  it('轮次上限之外一票都不许多打，格子上写明重写了几轮、还缺什么', async () => {
    mockApi.mockImplementation((async () => ({
      ...failOnce('始终缺两件。', ['写清怎么触发', '写清收益是什么']),
      max_rounds: 2,
    })) as typeof generateStageField);
    renderPanel({});
    fireEvent.click(writeBtn(0));
    await waitFor(() => expect(mockApi).toHaveBeenCalledTimes(2));
    await new Promise((r) => setTimeout(r, 80));
    expect(mockApi).toHaveBeenCalledTimes(2);
    fireEvent.click(await screen.findByText('采纳写入'));
    const card = await screen.findByText(/AI 重写 2 遍后仍缺 2 件/);
    expect(card.textContent).toContain('写清怎么触发');
  });

  it('点停止要真的掐掉在途请求，并且不再打下一轮', async () => {
    let sig: AbortSignal | undefined;
    mockApi.mockImplementation((async (_s, _t, _c, signal) => {
      sig = signal;
      // 真实 axios 在 signal 触发后是 reject（ERR_CANCELED）。这里用"到点自己查一次"
      // 而不是留一个永不落定的 Promise：收尾钩子会因为挂着的异步任务卡到超时。
      await new Promise((r) => setTimeout(r, 400));
      if (signal?.aborted) throw Object.assign(new Error('canceled'), { code: 'ERR_CANCELED' });
      return passOnce('停止之后不该再写任何东西');
    }) as typeof generateStageField);
    renderPanel({});
    fireEvent.click(writeBtn(0));
    await waitFor(() => expect(mockApi).toHaveBeenCalledTimes(1));
    expect(sig).toBeInstanceOf(AbortSignal);
    fireEvent.click(screen.getByRole('button', { name: /停止（第 1 轮/ }));
    expect(sig?.aborted).toBe(true);
    // 等这一轮自己落定：停止之后既不许写入，也不许再打下一轮
    await new Promise((r) => setTimeout(r, 400));
    expect(mockApi).toHaveBeenCalledTimes(1);   // 停手之后一票都不许多打
    expect(screen.getByPlaceholderText('边界与不可做的事情')).toHaveValue('');
    // 停止不是失败：不该在格子下面留一条"AI 没写成"的红字
    expect(screen.queryByText(/AI 没写成/)).toBeNull();
  });
});

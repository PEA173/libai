// @vitest-environment jsdom
/**
 * 第三道门的 fix_hints 必须真的渲染出来
 *
 * 背景：13 条改写方向原本塞在生成提示词里，A/B 证明那样只会让模型不吐 JSON，
 * 于是从提示词撤下、改走「给人看」这条路。撤下来之后如果界面不显示，
 * 这批清单就等于凭空消失了——所以锁住渲染本身，而不只是接口字段。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { App } from 'antd';
import ProseQualityPanel from '@/components/incubation/ProseQualityPanel';
import type { IncubationProject } from '@/types/incubation';

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const proseCheck = vi.fn();
vi.mock('@/api/incubate', () => ({ proseCheck: (...a: unknown[]) => proseCheck(...a) }));

const project = {
  project_id: 'ip_hints',
  blueprint: { title: '退潮第七天', intro: '每天退潮四小时。' },
  stage_contents: {},
  ai_content: {},
} as unknown as IncubationProject;

const result = (fixHints: Record<string, string> | undefined) => ({
  score: 25,
  chars: 3242,
  worst_label: '核心人设',
  cards: [
    {
      key: 'cliche_sentence', name: '陈词滥调', status: 'fail', score: 0,
      headline: '设定腔套话 25 处 = 7.71/千字（真人正文 p99 为 0.44/千字）',
      evidence: ['林默只是淡淡一笑'], metrics: {},
    },
    {
      key: 'prompt_specificity', name: '具体度', status: 'warning', score: 40,
      headline: '抽象词 21.28/千字＝真人正文 p99 的 5.4 倍', evidence: [], metrics: {},
    },
  ],
  notes: [],
  ...(fixHints ? { fix_hints: fixHints } : {}),
});

const HINTS = {
  '掌控…命运': '写他此刻具体能做什么、做不到什么（差多少钱、缺几个人、少哪样东西）',
  跪求: '写跪下去之后对方有没有回应、他接下来做了什么',
};

describe('第三道门的改写方向', () => {
  beforeEach(() => proseCheck.mockReset());

  it('命中的每一类都渲染成「类名 → 改法」', async () => {
    proseCheck.mockResolvedValue(result(HINTS));
    render(<App><ProseQualityPanel project={project} isDark={false} autoRun title="质感" /></App>);
    await waitFor(() => expect(screen.getByText('25 / 100')).toBeTruthy());
    expect(screen.getByText(/扣分的这几类说法/)).toBeTruthy();
    expect(screen.getByText(/掌控…命运/)).toBeTruthy();
    expect(screen.getByText(/差多少钱、缺几个人、少哪样东西/)).toBeTruthy();
    expect(screen.getByText(/跪求/)).toBeTruthy();
    expect(screen.getByText(/对方有没有回应/)).toBeTruthy();
  });

  it('没命中套话时不硬造这一块（旧后端不返回该字段也不报错）', async () => {
    proseCheck.mockResolvedValue(result(undefined));
    render(<App><ProseQualityPanel project={project} isDark={false} autoRun title="质感" /></App>);
    await waitFor(() => expect(screen.getByText('25 / 100')).toBeTruthy());
    expect(screen.queryByText(/扣分的这几类说法/)).toBeNull();
    // 卡片本身照常显示——这一块的缺失不能影响判定展示
    expect(screen.getByText('设定腔套话 25 处 = 7.71/千字（真人正文 p99 为 0.44/千字）')).toBeTruthy();
  });
});

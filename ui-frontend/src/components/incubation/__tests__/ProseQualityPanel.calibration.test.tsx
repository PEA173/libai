// @vitest-environment jsdom
/** P0 线 C：prose-check 校准口径必须在界面明示，未检维度显示未评分。 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { App } from 'antd';
import ProseQualityPanel from '@/components/incubation/ProseQualityPanel';
import type { IncubationProject } from '@/types/incubation';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const proseCheck = vi.fn();
vi.mock('@/api/incubate', () => ({ proseCheck: (...a: unknown[]) => proseCheck(...a) }));

const project = {
  project_id: 'ip_cal', blueprint: { title: '测试' }, stage_contents: {}, ai_content: {},
} as unknown as IncubationProject;

describe('prose-check 评分校准明示', () => {
  beforeEach(() => proseCheck.mockReset());
  it('平庸样本红牌+未检未评分+口径封顶同屏可见', async () => {
    proseCheck.mockResolvedValue({
      score: 55, chars: 346, worst_label: '本次生成内容',
      cards: [
        { key: 'repetition', name: '复读', status: 'fail', score: 20, headline: '重复句占比 67%', evidence: [], metrics: {} },
        { key: 'narrative_substance', name: '叙事干货', status: 'fail', score: 5, headline: '平庸/流水账', evidence: [], metrics: {} },
        { key: 'source_overlap', name: '仿写查重', status: 'skipped', score: null, headline: '未检测不等于通过', evidence: [], metrics: {} },
      ],
      notes: ['仿写查重：未执行'],
      score_basis: '本地规则参考分，未经榜单或读者数据校准，不是上榜或过签预测；封顶 92，有未检项封顶 84',
      score_cap: 55,
    });
    render(<App><ProseQualityPanel project={project} isDark={false} autoRun title="质感" /></App>);
    await waitFor(() => expect(screen.getByText('55 / 100')).toBeTruthy());
    expect(screen.getByText('未评分')).toBeTruthy();
    expect(screen.getByText(/不是上榜预测/)).toBeTruthy();
    expect(screen.getByText(/本次封顶 55/)).toBeTruthy();
    expect(screen.getAllByText('不合格').length).toBe(2);
  });
});

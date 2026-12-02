// @vitest-environment jsdom
/**
 * 认知事件候选卡的折叠 / 展开（T5）。
 *
 * 为什么钉这个而不是只钉"样式好看"：面板上那句「请核对证据链后裁决」是**约束**，
 * 不是文案。P6-E 的设计是"分析结果必须人工确认才写入认知轨迹"（防污染已建立的轨迹），
 * 而折叠一旦把证据藏起来，"看一眼就确认"就变成"没看就确认"。所以这里钉三条：
 *   1. 收起态确实看不到行动/结果/转变证据（不是渲染了再藏）；
 *   2. 折叠态点「确认入轨迹」**只展开、不写入**（resolveCognitionEvent 一次都不许被调）；
 *   3. 「全部展开/全部收起」是全局默认，单卡「展开证据/收起」是每项覆写，两套都生效。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntdApp } from 'antd';

// jsdom 没有 ResizeObserver，antd Segmented 会用到（ShellWiring 也是这么 stub 的）
class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

// 记录组件调了哪些 api 方法（折叠态点确认必须**没有**调 resolve）
const { api, calls } = vi.hoisted(() => {
  const calls: string[] = [];
  const cands = [
    {
      id: 12, novel_id: '1', project_id: 'p', character_name: '陈默', chapter: 12,
      belief_before: '我只要按门规办事，宗门就会护着我——这句是刻意拉长的填充文字，用来检验折叠是否真把卡片高度压下来。',
      action: '行动内容AAA', consequence: '结果内容BBB', belief_change_evidence: '证据内容CCC',
      suggested_new_belief: '规矩护的是定规矩的人', confidence: 'high', status: 'pending',
    },
    {
      id: 13, novel_id: '1', project_id: 'p', character_name: '李师姐', chapter: 13,
      belief_before: '师弟不会害我。', action: '行动内容DDD', consequence: '结果内容EEE',
      belief_change_evidence: '证据内容FFF', suggested_new_belief: '他第一个把我推出去',
      confidence: 'mid', status: 'pending',
    },
  ];
  const api: any = new Proxy({}, {
    get: (_t, prop: string) => (..._args: unknown[]) => {
      calls.push(prop);
      if (prop === 'listCognitionEvents') return Promise.resolve({ items: cands, count: cands.length });
      if (prop === 'resolveCognitionEvent') return Promise.resolve({ node_id: 99 });
      return Promise.resolve({ items: [], nodes: [], links: [] });
    },
    has: () => true,
  });
  return { api, calls };
});

vi.mock('@/api/methodology', () => ({ methodologyApi: api }));
vi.mock('@/utils/incubationContext', () => ({ buildStageDiagnosisText: () => '' }));

import MethodologyPanel from '@/components/incubation/MethodologyPanel';

const project = {
  project_id: 'ip_t5', id: 'ip_t5', title: 'T5 夹具项目', current_stage: 'outline',
  linked_novel_id: '1787700728803', stage_contents: {},
} as never;

function openCognitionTab() {
  render(
    <AntdApp>
      <MethodologyPanel project={project} isDark={false} />
    </AntdApp>,
  );
  fireEvent.click(screen.getByText('认知轨迹'));
}

beforeEach(() => {
  calls.length = 0;
});

describe('认知事件候选卡的折叠与裁决门', () => {
  it('收起态不渲染证据链字段，且默认两条卡各带一个「展开证据」', async () => {
    openCognitionTab();
    await waitFor(() => expect(screen.getAllByText('展开证据')).toHaveLength(2));

    expect(screen.queryByText('行动内容AAA')).toBeNull();
    expect(screen.queryByText('结果内容BBB')).toBeNull();
    expect(screen.queryByText('证据内容CCC')).toBeNull();
    // 但身份信息必须在：折叠不能让人认不出是谁
    expect(screen.getAllByText('陈默').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/旧信条：/)).toHaveLength(2);
  });

  it('折叠态点「确认入轨迹」只展开，绝不写入轨迹', async () => {
    openCognitionTab();
    await waitFor(() => expect(screen.getAllByText('展开证据')).toHaveLength(2));

    fireEvent.click(screen.getAllByText('确认入轨迹')[0]);

    // 展开生效了
    await waitFor(() => expect(screen.getByText('行动内容AAA')).toBeInTheDocument());
    // 但一次 resolve 都不许发出去
    expect(calls.filter((c) => c === 'resolveCognitionEvent')).toHaveLength(0);
    // 展开后新信条输入框出现，且预填检测建议值
    expect(screen.getByDisplayValue('规矩护的是定规矩的人')).toBeInTheDocument();
  });

  it('单卡覆写与全局「全部展开/全部收起」各自生效，互不串台', async () => {
    openCognitionTab();
    await waitFor(() => expect(screen.getAllByText('展开证据')).toHaveLength(2));

    // 只展开第一条
    fireEvent.click(screen.getAllByText('展开证据')[0]);
    await waitFor(() => expect(screen.getByText('证据内容CCC')).toBeInTheDocument());
    expect(screen.queryByText('证据内容FFF')).toBeNull();
    expect(screen.getAllByText('收起')).toHaveLength(1);

    // 全局展开
    fireEvent.click(screen.getByText('全部展开'));
    await waitFor(() => expect(screen.getByText('证据内容FFF')).toBeInTheDocument());
    expect(screen.getAllByText('收起')).toHaveLength(2);

    // 全局收起回到默认折叠，两条都藏回去
    fireEvent.click(screen.getByText('全部收起'));
    await waitFor(() => expect(screen.queryByText('证据内容CCC')).toBeNull());
    expect(screen.queryByText('证据内容FFF')).toBeNull();
    expect(screen.getAllByText('展开证据')).toHaveLength(2);
  });
});

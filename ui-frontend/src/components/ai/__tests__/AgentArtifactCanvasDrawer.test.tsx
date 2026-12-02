// @vitest-environment jsdom
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { AgentArtifactCanvasDrawer, type ArtifactDeliverable } from '../AgentArtifactCanvasDrawer';

describe('AgentArtifactCanvasDrawer 成果物画布组件', () => {
  const mockArtifacts: ArtifactDeliverable[] = [
    {
      id: 'art-1',
      title: '第一章 破晓之剑',
      type: 'chapter_text',
      content: '天色微明，寒风料峭。少年拔出了长剑。',
      createdAt: '2026-10-01T10:00:00Z',
      versions: [
        { versionIndex: 1, content: '天色微明，少年拔剑。', createdAt: '2026-10-01T09:00:00Z', summary: '初始草稿' },
        { versionIndex: 2, content: '天色微明，寒风料峭。少年拔出了长剑。', createdAt: '2026-10-01T10:00:00Z', summary: '增加环境描写' },
      ],
    },
    {
      id: 'art-2',
      title: '林远 角色档案',
      type: 'character_card',
      content: '姓名：林远\n身份：青云门外门弟子\n金手指：天道因果盘',
      createdAt: '2026-10-01T11:00:00Z',
    },
  ];

  it('空成果物时展示空态中性文案', () => {
    render(
      <App>
        <AgentArtifactCanvasDrawer open={true} artifacts={[]} onClose={vi.fn()} />
      </App>
    );
    expect(screen.getByText(/暂无生成的成果物/)).toBeInTheDocument();
  });

  it('正确渲染当前成果物标题、类型标签、版本控制与字数', () => {
    render(
      <App>
        <AgentArtifactCanvasDrawer
          open={true}
          artifacts={mockArtifacts}
          activeArtifactId="art-1"
          onClose={vi.fn()}
        />
      </App>
    );

    expect(screen.getAllByText('第一章 破晓之剑').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('正文精修稿')).toBeInTheDocument();
    expect(screen.getByText('版本 2 / 2')).toBeInTheDocument();
    expect(screen.getByText(/字符/)).toBeInTheDocument();
  });

  it('支持在多成果物之间点击切换', () => {
    render(
      <App>
        <AgentArtifactCanvasDrawer
          open={true}
          artifacts={mockArtifacts}
          activeArtifactId="art-1"
          onClose={vi.fn()}
        />
      </App>
    );

    const characterTab = screen.getByText('林远 角色档案');
    fireEvent.click(characterTab);

    expect(screen.getAllByText('林远 角色档案').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/天道因果盘/)).toBeInTheDocument();
  });

  it('支持源码/预览/对比视图切换', () => {
    render(
      <App>
        <AgentArtifactCanvasDrawer
          open={true}
          artifacts={mockArtifacts}
          activeArtifactId="art-1"
          onClose={vi.fn()}
        />
      </App>
    );

    const rawBtn = screen.getByText('源码');
    fireEvent.click(rawBtn);
    expect(screen.getByText(/天色微明，寒风料峭。少年拔出了长剑。/)).toBeInTheDocument();

    const diffBtn = screen.getByText('对比');
    fireEvent.click(diffBtn);
    expect(screen.getByText(/正在对比：版本 1（基准） vs 版本 2（当前版本）/)).toBeInTheDocument();
  });

  it('一键推送到当前章节按钮触发 onApplyToChapter 回调', () => {
    const handleApplyChapter = vi.fn();
    render(
      <App>
        <AgentArtifactCanvasDrawer
          open={true}
          artifacts={mockArtifacts}
          activeArtifactId="art-1"
          onClose={vi.fn()}
          onApplyToChapter={handleApplyChapter}
        />
      </App>
    );

    const pushBtn = screen.getByText('一键推送到当前章节');
    fireEvent.click(pushBtn);

    expect(handleApplyChapter).toHaveBeenCalledWith('天色微明，寒风料峭。少年拔出了长剑。');
  });
});

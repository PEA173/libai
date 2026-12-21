// @vitest-environment jsdom
/** 线D 联动与视觉残留：熔炼页签↔聊天 / 孵化卡同名 / 悬浮球遮挡 / 成稿送编辑器 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { FusionChatProgress, fusionSessionMetaText } from '../FusionWorkspace';
import { useFusionStore } from '@/stores/useFusionStore';
import { identityLineText } from '@/components/incubation/IncubationCard';
import { shortDraftChapters } from '@/utils/incubationToNovel';
import EditorHealthStrip from '@/views/editor/EditorHealthStrip';
import { ballCoveredByOverlay } from '@/components/ai/FloatingAssistantBall';

const theme = {
  border: '#ddd', toolbarBg: '#fff', textPrimary: '#111',
  textSecondary: '#555', textTertiary: '#999', accent: '#06c',
};

describe('线D 熔炼页签与聊天联动', () => {
  it('聊天已挑定候选时页签进度条同步显示阶段与挑定，可跳回面板', () => {
    useFusionStore.setState({
      session: { id: 's1', decisions: [{ topic: 't' }] } as never,
      chatStage: {
        started: true, stage: 'expansion', direction_answers: '男频合成',
        picked_no: 3, picked_title: '残骸词条合成', coverage_missing: [],
      },
    });
    const onOpenChat = vi.fn();
    render(<FusionChatProgress onOpenChat={onOpenChat} />);
    const bar = screen.getByTestId('fusion-chat-progress');
    expect(bar.textContent).toContain('挑定扩写');
    expect(bar.textContent).toContain('已挑定候选 3《残骸词条合成》');
    expect(bar.textContent).toContain('页签已拍板 1 条');
    fireEvent.click(screen.getByTestId('fusion-chat-progress-open'));
    expect(onOpenChat).toHaveBeenCalledTimes(1);
  });

  it('聊天未开始明说未开始，不编造阶段', () => {
    useFusionStore.setState({
      session: { id: 's1', decisions: [] } as never,
      chatStage: {
        started: false, stage: '', direction_answers: '',
        picked_no: 0, picked_title: '', coverage_missing: [],
      },
    });
    render(<FusionChatProgress onOpenChat={vi.fn()} />);
    expect(screen.getByTestId('fusion-chat-progress').textContent).toContain('还没开始');
  });

  it('未通读清单逐本分开显示，不用分号拼接', () => {
    useFusionStore.setState({
      session: { id: 's1', decisions: [] } as never,
      chatStage: {
        started: true, stage: 'direction', direction_answers: '',
        picked_no: 0, picked_title: '',
        coverage_missing: ['《甲书》缺第 1-10 章（已读 0/10 章）', '《全球死考：刚下刑场你让我去考试》缺第 1-10 章（已读 0/10 章）'],
      },
    });
    render(<FusionChatProgress onOpenChat={vi.fn()} onReadSources={vi.fn()} />);
    const bar = screen.getByTestId('fusion-chat-progress');
    expect(bar.textContent).toContain('还有 2 本源书 AI 没通读完');
    expect(bar.textContent).toContain('《全球死考：刚下刑场你让我去考试》');
    expect(bar.textContent).not.toContain('；《');
  });

  it('会话行身份：源书+阶段+已挑定区分同名', () => {
    expect(fusionSessionMetaText({
      source_titles: ['甲书', '乙书'], chat_stage: 'candidates', picked_title: '',
    })).toBe('源书：《甲书》、《乙书》 · 候选待挑');
    expect(fusionSessionMetaText({})).toBe('');
  });
});

describe('线D 孵化卡同名区分', () => {
  it('身份行含长短篇/阶段/建于', () => {
    const project = {
      project_id: 'p1', project_name: '新建孵化项目', status: 'in_progress',
      current_stage: 'world', current_step: 'workspace',
      selected_sources: [], created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      blueprint: { title: '', intro: '', channel: '', category: '', genre: '', story_length: 'short' },
      stage_contents: {}, stage_progress: {},
    } as never;
    const line = identityLineText(project);
    expect(line).toContain('短篇');
    expect(line).toMatch(/\d+\/\d+ /);
    expect(line).toContain('建于');
  });
});

describe('线D 成稿送编辑器', () => {
  it('导语+分节转章节，空节跳过、按节序', () => {
    const project = {
      blueprint: { lead: '导语正文', intro: '' },
      ai_content: {
        short_draft: {
          title: 't', lead: '导语正文', sections: [
            { index: 2, content: '第二节' },
            { index: 1, content: '第一节' },
            { index: 3, content: '  ' },
          ],
        },
      },
    } as never;
    expect(shortDraftChapters(project)).toEqual([
      { title: '导语', content: '导语正文' },
      { title: '1', content: '第一节' },
      { title: '2', content: '第二节' },
    ]);
  });
});

describe('线D 悬浮球遮挡残留', () => {
  it('体检条预留球位时右内边距 84，展开详情不被压', () => {
    render(
      <EditorHealthStrip
        chapterText="他推开门。" totalWordCount={5} theme={theme} reserveRightForBall
      />,
    );
    const strip = screen.getByTestId('editor-health-strip');
    expect(strip.getAttribute('data-ball-reserve')).toBe('true');
    expect((strip as HTMLElement).style.paddingRight).toBe('84px');
    expect(screen.getByTestId('editor-health-toggle').textContent).toContain('展开详情');
  });

  it('自定义 aria-modal 弹窗在场时球让位', () => {
    const dlg = document.createElement('div');
    dlg.setAttribute('role', 'dialog');
    dlg.setAttribute('aria-modal', 'true');
    document.body.appendChild(dlg);
    try {
      expect(ballCoveredByOverlay()).toBe(true);
    } finally {
      dlg.remove();
    }
    expect(ballCoveredByOverlay()).toBe(false);
  });
});

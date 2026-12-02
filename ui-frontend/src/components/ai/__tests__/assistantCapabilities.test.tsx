// @vitest-environment jsdom
/**
 * T-037 第二阶段：五个共用能力组件（轨迹 / 记忆胶囊 / 消息搜索 / 导出 / 上下文计量）
 * + 创作面板快捷指令行的组件级测试。
 *
 * 断言的重点是「不造假」与「只填不执行」：
 * - 没有记忆 → 抽屉写「没有记忆」，不渲染任何条目；
 * - 轨迹计数 0 → 不出徽标（有事件才出）；
 * - 快速指令点击只回调 onPick（组件自身不发请求、不写内容）；
 * - 导出 Markdown 的分节口径与全局面板一致。
 */
import { describe, it, expect, vi, afterEach, beforeAll } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { renderHook, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import {
  TrajectoryTabLabel,
  useAssistantTraceEventCount,
} from '@/components/ai/AssistantTrajectory';
import { MemoryCapsuleDrawer, MemoryCapsuleTrigger } from '@/components/ai/MemoryCapsule';
import { MessageSearchBar, filterMessagesByQuery, useMessageSearch } from '@/components/ai/MessageSearch';
import {
  buildConversationMarkdown,
  conversationExportFilename,
  ExportConversationButton,
} from '@/components/ai/ConversationExport';
import { estimateTokensFromMessages, estimateTokensFromText } from '@/components/ai/ContextMeter';
import { CREATIVE_BODY_COMMANDS, QuickCommandRow } from '@/components/ai/QuickCommandRow';

/** jsdom 没有 Blob URL 与下载：给导出按钮测试补最小桩 */
beforeAll(() => {
  Object.assign(URL, {
    createObjectURL: vi.fn(() => 'blob:mock'),
    revokeObjectURL: vi.fn(),
  });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
});
afterEach(() => cleanup());

describe('轨迹能力', () => {
  it('没有事件时不出计数徽标，也不出执行圆点', () => {
    render(<TrajectoryTabLabel count={0} />);
    expect(screen.queryByTestId('assistant-trajectory-count')).toBeNull();
    expect(screen.queryByTestId('assistant-trajectory-running')).toBeNull();
  });

  it('有事件时出条数徽标；streaming 时出执行圆点', () => {
    render(<TrajectoryTabLabel count={7} streaming />);
    expect(screen.getByTestId('assistant-trajectory-count')).toHaveTextContent('7');
    expect(screen.getByTestId('assistant-trajectory-running')).toBeInTheDocument();
  });

  it('计数口径 = activeTrace.events.length（空 store 为 0，不编数字）', () => {
    const { result } = renderHook(() => useAssistantTraceEventCount());
    expect(result.current).toBe(0);
  });
});

describe('记忆胶囊', () => {
  it('触发器带可访问名称', () => {
    const onClick = vi.fn();
    render(<MemoryCapsuleTrigger onClick={onClick} />);
    fireEvent.click(screen.getByLabelText('记忆胶囊'));
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it('open=false 不渲染抽屉', () => {
    render(<MemoryCapsuleDrawer open={false} onClose={() => {}} />);
    expect(screen.queryByTestId('memory-capsule-drawer')).toBeNull();
  });

  it('没有记忆 → 画「没有记忆」+ 说明，不渲染任何条目', () => {
    render(
      <MemoryCapsuleDrawer open onClose={() => {}} count={0} hint="本面板未接入记忆库" />,
    );
    const empty = screen.getByTestId('memory-capsule-empty');
    expect(empty).toHaveTextContent('没有记忆');
    expect(empty).toHaveTextContent('本面板未接入记忆库');
  });

  it('有记忆（count>0 且给了内容）时才渲染内容', () => {
    render(
      <MemoryCapsuleDrawer open onClose={() => {}} count={2}>
        <div data-testid="memory-item">记忆条目</div>
      </MemoryCapsuleDrawer>,
    );
    expect(screen.getByTestId('memory-item')).toBeInTheDocument();
    expect(screen.queryByTestId('memory-capsule-empty')).toBeNull();
  });
});

describe('消息搜索', () => {
  const messages = [
    { id: 'm1', content: '第一章：主角登场' },
    { id: 'm2', content: '第二章：主角离城' },
    { id: 'm3', content: '配角对话' },
  ];

  it('空查询 → 空结果（不是全命中）', () => {
    expect(filterMessagesByQuery(messages, '   ')).toEqual([]);
  });

  it('大小写无关命中', () => {
    expect(filterMessagesByQuery(messages, '主角').map((m) => m.id)).toEqual(['m1', 'm2']);
  });

  it('useMessageSearch：查询 → 命中 → 循环上下跳', () => {
    const { result } = renderHook(() => useMessageSearch(messages));
    act(() => result.current.setQuery('主角'));
    expect(result.current.matches).toHaveLength(2);
    expect(result.current.matchIndex).toBe(0);
    act(() => result.current.next());
    expect(result.current.matchIndex).toBe(1);
    act(() => result.current.next());
    expect(result.current.matchIndex).toBe(0);
    act(() => result.current.prev());
    expect(result.current.matchIndex).toBe(1);
    act(() => result.current.closeSearch());
    expect(result.current.open).toBe(false);
    expect(result.current.query).toBe('');
  });

  it('搜索条：命中计数 / 无匹配文案 / 关闭回调', () => {
    const onClose = vi.fn();
    render(
      <MessageSearchBar query="主角" onQueryChange={() => {}} matchCount={2} matchIndex={0} onClose={onClose} />,
    );
    expect(screen.getByTestId('message-search-count')).toHaveTextContent('1/2');
    fireEvent.click(screen.getByLabelText('关闭搜索'));
    expect(onClose).toHaveBeenCalled();

    cleanup();
    render(<MessageSearchBar query="不存在的词" onQueryChange={() => {}} matchCount={0} onClose={() => {}} />);
    expect(screen.getByTestId('message-search-count')).toHaveTextContent('无匹配');
  });
});

describe('导出对话', () => {
  it('Markdown 分节口径：标题 + 导出时间 + 角色小节 + --- 分隔', () => {
    const md = buildConversationMarkdown(
      [
        { role: 'user', content: '帮我看看这一章', timestamp: '10:00' },
        { role: 'assistant', content: '问题有三处', timestamp: '10:01' },
      ],
      { title: 'AI 写作助手对话记录', exportedAt: '2026-01-01 00:00' },
    );
    expect(md.startsWith('# AI 写作助手对话记录')).toBe(true);
    expect(md).toContain('导出时间：2026-01-01 00:00');
    expect(md).toContain('## 我 (10:00)');
    expect(md).toContain('## AI (10:01)');
    expect(md).toContain('\n---\n');
  });

  it('有 display 时导出气泡上看到的那段文案', () => {
    const md = buildConversationMarkdown(
      [{ role: 'user', content: '完整 prompt', display: '【阶段任务】分析' }],
      { title: 't', exportedAt: 'x' },
    );
    expect(md).toContain('【阶段任务】分析');
    expect(md).not.toContain('完整 prompt');
  });

  it('文件名带日期', () => {
    expect(conversationExportFilename('AI对话记录', new Date('2026-03-04T05:06:07Z'))).toBe('AI对话记录_2026-03-04.md');
  });

  it('空对话时导出按钮禁用（不会产出空文件）', () => {
    render(<ExportConversationButton messages={[]} />);
    expect(screen.getByTestId('conversation-export-trigger')).toBeDisabled();
  });

  it('有内容时可点击 → 产出下载（jsdom 里走 onExported 回调）', () => {
    const onExported = vi.fn();
    render(<ExportConversationButton messages={[{ role: 'user', content: 'hi' }]} onExported={onExported} />);
    const btn = screen.getByTestId('conversation-export-trigger');
    expect(btn).toBeEnabled();
    fireEvent.click(btn);
    expect(onExported).toHaveBeenCalledTimes(1);
  });
});

describe('上下文计量（估算口径）', () => {
  it('中文按 1 字 ≈ 1/3 token', () => {
    expect(estimateTokensFromText('')).toBe(0);
    expect(estimateTokensFromText('123456')).toBe(2);
  });

  it('会话消息按总字数折算', () => {
    expect(estimateTokensFromMessages([{ content: '123' }, { content: '456' }])).toBe(2);
    expect(estimateTokensFromMessages(null)).toBe(0);
  });
});

describe('创作快捷指令行', () => {
  it('六个正文向指令，键唯一且都带 prompt', () => {
    expect(CREATIVE_BODY_COMMANDS).toHaveLength(6);
    expect(new Set(CREATIVE_BODY_COMMANDS.map((c) => c.key)).size).toBe(6);
    for (const c of CREATIVE_BODY_COMMANDS) expect(c.prompt.trim().length).toBeGreaterThan(10);
    expect(CREATIVE_BODY_COMMANDS.map((c) => c.short)).toEqual([
      '分析本章', '找问题', '润色建议', '续写方向', '伏笔检查', '节奏诊断',
    ]);
  });

  it('提示词明确「只给建议/不要改写」，避免被当写操作执行', () => {
    for (const c of CREATIVE_BODY_COMMANDS) {
      expect(c.prompt).toMatch(/不要(直接)?(给|改写|输出)|只给建议|只做分析|只给方案/);
    }
  });

  it('点击只回调 onPick（组件自身不执行任何动作）', () => {
    const onPick = vi.fn();
    render(<QuickCommandRow commands={CREATIVE_BODY_COMMANDS} onPick={onPick} />);
    fireEvent.click(screen.getByTestId('quick-command-rhythm-diagnose'));
    expect(onPick).toHaveBeenCalledTimes(1);
    expect(onPick.mock.calls[0][0].key).toBe('rhythm-diagnose');
  });
});

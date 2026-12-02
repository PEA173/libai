import React from 'react';
import { ComposerBar } from '@/components/ai/ComposerBar';
import { MessageQueuePanel, type MessageQueueApi } from '@/components/ai/MessageQueue';
import { ComposerWebSearchToggle, type WebSearchMode } from '@/components/ai/ComposerWebSearchToggle';
import { ComposerAuthorRulesToggle, type AuthorRulesMode } from '@/components/ai/ComposerAuthorRulesToggle';

export interface CopilotComposerAreaProps {
  queue: MessageQueueApi;
  onSendQueuedNow: (item: any) => void;
  chatDraft: string;
  onDraftChange: (val: string) => void;
  onSendText: (text: string, display?: string, opts?: { interrupt?: boolean }) => Promise<void> | void;
  setChatDraft: (val: string) => void;
  onStopCurrent: () => void;
  busy: boolean;
  isDark: boolean;
  webSearchMode: WebSearchMode;
  setWebSearchMode: (val: WebSearchMode) => void;
  authorRulesMode: AuthorRulesMode;
  setAuthorRulesMode: (val: AuthorRulesMode) => void;
  currentModelId: string | null;
  onModelChange: (id: string) => void;
  onKeyDownIntercept: (e: React.KeyboardEvent<HTMLTextAreaElement>) => boolean;
  onInputElement: (el: HTMLTextAreaElement | null) => void;
}

export const CopilotComposerArea: React.FC<CopilotComposerAreaProps> = ({
  queue,
  onSendQueuedNow,
  chatDraft,
  onDraftChange,
  onSendText,
  setChatDraft,
  onStopCurrent,
  busy,
  isDark,
  webSearchMode,
  setWebSearchMode,
  authorRulesMode,
  setAuthorRulesMode,
  currentModelId,
  onModelChange,
  onKeyDownIntercept,
  onInputElement,
}) => {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--ds-space-1)', flexShrink: 0 }}>
      {/* 排队区在输入卡正上方，走布局流（与全局面板同一层级顺序：输入 → 排队 → 审批） */}
      <MessageQueuePanel
        items={queue.items}
        paused={queue.paused}
        onEdit={queue.update}
        onSendNow={onSendQueuedNow}
        onDelete={queue.remove}
      />
      <ComposerBar
        testId="incubation-composer"
        inputTestId="incubation-input"
        sendTestId="incubation-send"
        value={chatDraft}
        onChange={onDraftChange}
        onSend={(text) => {
          queue.resume();
          void onSendText(text);
        }}
        onEnqueue={(text) => {
          if (queue.enqueue(text)) setChatDraft('');
        }}
        onInterrupt={(text) => {
          void onSendText(text, undefined, { interrupt: true });
        }}
        onStop={onStopCurrent}
        busy={busy}
        placeholder="向 AI 助手提问，/ 唤起阶段任务，@ 引用项目上下文…"
        isDark={isDark}
        afterAttach={
          <>
            <ComposerWebSearchToggle mode={webSearchMode} onChange={setWebSearchMode} disabled={busy} />
            <ComposerAuthorRulesToggle mode={authorRulesMode} onChange={setAuthorRulesMode} disabled={busy} />
          </>
        }
        modelId={currentModelId || undefined}
        onModelChange={onModelChange}
        onKeyDownIntercept={onKeyDownIntercept}
        onInputElement={onInputElement}
      />
    </div>
  );
};

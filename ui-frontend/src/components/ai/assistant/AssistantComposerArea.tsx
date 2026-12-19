import React from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import { AgentActionBottomDock } from '../InlineActionConfirmCard';
import { MessageQueuePanel } from '../../GlobalAIAssistant.queue';
import { pendingActionMore } from '@/design-system/copy/plainCopy';
import { AgentTaskStrip, AgentScheduleDrawer, type AgentTodoState } from '../AgentTaskPanels';
import { AgentRuntimePanel, type AgentRuntimeState } from '../AgentRuntimePanels';
import QuestionCard from '@/components/ai/QuestionCard';
import { ComposerBar } from '../ComposerBar';
import { ComposerWebSearchToggle, type WebSearchMode } from '../ComposerWebSearchToggle';
import { ComposerAuthorRulesToggle, type AuthorRulesMode } from '../ComposerAuthorRulesToggle';
import { InputContextMenu } from '../InputContextMenu';
import type { Message } from '../../GlobalAIAssistant.types';
import type { ChatGoalState, ChatScheduleItem } from '@/api/ai';
import { MAX_VISIBLE_ACTION_DOCKS } from './assistantUtils';

export interface AssistantComposerAreaProps {
  contextAnchors: Array<{ label: string; [key: string]: any }>;
  onRemoveContextAnchor: (index: number) => void;
  accent: string;
  attachments: Array<{ id: string; name: string; size: string; isImage?: boolean; content: string }>;
  showInlineText: Set<string>;
  onToggleInlineText: (id: string) => void;
  onRemoveAttachment: (id: string) => void;
  pendingActionMsgs: Message[];
  isDark: boolean;
  onOpenActionModal: () => void;
  onConfirmQuickAction: (msgId: string, card: any, selectedIds: (string | number)[]) => void;
  onCancelQuickAction: (msgId: string, card: any) => void;
  messageQueue: any[];
  messageQueuePaused: boolean;
  onUpdateQueuedMessage: (id: string, text: string) => void;
  onSendQueuedNow: (id: string) => void;
  onRemoveFromQueue: (id: string) => void;
  replyDraft: { author: string; snippet: string } | null;
  onCancelReply: () => void;
  textSecondary: string;
  isDragOver: boolean;
  onDragOver: (e: React.DragEvent) => void;
  onDragLeave: (e: React.DragEvent) => void;
  onDrop: (e: React.DragEvent) => void;
  fileInputRef: React.RefObject<HTMLInputElement | null>;
  onFileSelect: (e: React.ChangeEvent<HTMLInputElement>) => void;
  agentTodo: AgentTodoState | null;
  agentGoal: ChatGoalState | null;
  agentGoalPending: string;
  agentSchedule: ChatScheduleItem[];
  showScheduleDrawer: boolean;
  onOpenSchedule: () => void;
  onCloseSchedule: () => void;
  onGoalAction: (action: any) => void;
  agentRuntime: AgentRuntimeState;
  onRuntimeControl: (prompt: string) => void;
  onScheduleDelete: (id: string) => void;
  onScheduleCreate: (title: string, prompt: string, when: string) => void;
  onScheduleRefresh: () => void;
  liveQuestion: { questions: any[] } | null;
  onLiveAnswer: (answers: any) => void;
  inputText: string;
  onInputChange: (next: string) => void;
  onSend: (text: string) => void;
  onEnqueue: (text: string) => void;
  onInterrupt: (text: string) => void;
  onStop: () => void;
  isStreaming: boolean;
  modelId?: string | null;
  onModelChange: (modelId: string) => void;
  webSearchMode: WebSearchMode;
  setWebSearchMode: (mode: WebSearchMode) => void;
  authorRulesMode: AuthorRulesMode;
  setAuthorRulesMode: (mode: AuthorRulesMode) => void;
  novelId?: string | number;
  onKeyDownIntercept: (e: React.KeyboardEvent<HTMLTextAreaElement>) => boolean;
  onInputContextMenu: (e: React.MouseEvent<any>) => void;
  onInputElement: (el: HTMLTextAreaElement | null) => void;
  inputContextMenu: any;
  closeInputContextMenu: () => void;
  onInputContextMenuAction: (action: any) => void;
}

export const AssistantComposerArea: React.FC<AssistantComposerAreaProps> = ({
  contextAnchors,
  onRemoveContextAnchor,
  accent,
  attachments,
  showInlineText,
  onToggleInlineText,
  onRemoveAttachment,
  pendingActionMsgs,
  isDark,
  onOpenActionModal,
  onConfirmQuickAction,
  onCancelQuickAction,
  messageQueue,
  messageQueuePaused,
  onUpdateQueuedMessage,
  onSendQueuedNow,
  onRemoveFromQueue,
  replyDraft,
  onCancelReply,
  textSecondary,
  isDragOver,
  onDragOver,
  onDragLeave,
  onDrop,
  fileInputRef,
  onFileSelect,
  agentTodo,
  agentGoal,
  agentGoalPending,
  agentSchedule,
  showScheduleDrawer,
  onOpenSchedule,
  onCloseSchedule,
  onGoalAction,
  agentRuntime,
  onRuntimeControl,
  onScheduleDelete,
  onScheduleCreate,
  onScheduleRefresh,
  liveQuestion,
  onLiveAnswer,
  inputText,
  onInputChange,
  onSend,
  onEnqueue,
  onInterrupt,
  onStop,
  isStreaming,
  modelId,
  onModelChange,
  webSearchMode,
  setWebSearchMode,
  authorRulesMode,
  setAuthorRulesMode,
  novelId,
  onKeyDownIntercept,
  onInputContextMenu,
  onInputElement,
  inputContextMenu,
  closeInputContextMenu,
  onInputContextMenuAction,
}) => {
  return (
    <>
      {/* V10 上下文锚定标签区 */}
      {contextAnchors.length > 0 && (
        <div className="ai-context-anchors">
          {contextAnchors.map((anchor, idx) => (
            <span key={idx} className="ai-context-anchor-tag">
              <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke={accent} strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>
              <span className="ai-context-anchor-label">{anchor.label}</span>
              <button className="ai-context-anchor-close" onClick={() => onRemoveContextAnchor(idx)} title="移除引用">✕</button>
            </span>
          ))}
        </div>
      )}

      {/* V10/V16 附件标签网格 */}
      {attachments.length > 0 && (
        <div className="ai-attachments-grid">
          {attachments.map((file) => (
            <div key={file.id} className="ai-attachment-tag" title={`文件附件 (${file.size})，发送时将附加到消息中`}>
              <div className="ai-attachment-header">
                <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke={accent} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
                <span className="ai-attachment-name">{file.name}</span>
                <span className="ai-attachment-size">{file.size}</span>
                <button
                  className="ai-attachment-inline-btn"
                  onClick={() => onToggleInlineText(file.id)}
                  title={showInlineText.has(file.id) ? '折叠为附件' : '在文本字段中显示'}
                >
                  {showInlineText.has(file.id) ? '折叠' : '显示'}
                </button>
                <button className="ai-attachment-close" onClick={() => onRemoveAttachment(file.id)} title="移除附件">✕</button>
              </div>
              {showInlineText.has(file.id) && (
                <div className="ai-attachment-inline-text">
                  {file.isImage ? (
                    <img src={file.content} alt={file.name} style={{ maxWidth: '100%', maxHeight: '200px', borderRadius: '4px' }} />
                  ) : (
                    <pre>{file.content.slice(0, 10000)}{file.content.length > 10000 ? '...' : ''}</pre>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* T-348 审批卡片固定在输入区上方 */}
      {pendingActionMsgs.length > 0 && (
        <div
          data-testid="agent-action-dock-stack"
          data-placement="above-input"
          style={{ display: 'flex', flexDirection: 'column', gap: 6 }}
        >
          {pendingActionMsgs.slice(0, MAX_VISIBLE_ACTION_DOCKS).map((msg) => (
            <AgentActionBottomDock
              key={msg.id}
              card={msg.actionCard!}
              isDark={isDark}
              onOpenModal={onOpenActionModal}
              onConfirmQuick={(selectedIds) =>
                onConfirmQuickAction(msg.id, msg.actionCard!, selectedIds)
              }
              onCancelQuick={() =>
                onCancelQuickAction(msg.id, msg.actionCard!)
              }
            />
          ))}
          {pendingActionMsgs.length > MAX_VISIBLE_ACTION_DOCKS && (
            <button
              type="button"
              data-testid="agent-action-dock-more"
              onClick={onOpenActionModal}
              style={{
                alignSelf: 'flex-start',
                background: 'none',
                border: 'none',
                padding: '2px 4px',
                cursor: 'pointer',
                fontSize: 11.5,
                color: accent,
              }}
            >
              {pendingActionMore(pendingActionMsgs.length - MAX_VISIBLE_ACTION_DOCKS)}
            </button>
          )}
        </div>
      )}

      {/* T-354 排队区在输入框正上方 */}
      <MessageQueuePanel
        items={messageQueue}
        paused={messageQueuePaused}
        onEdit={onUpdateQueuedMessage}
        onSendNow={onSendQueuedNow}
        onDelete={onRemoveFromQueue}
      />

      {/* 引用预览条 */}
      {replyDraft && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            padding: '4px 10px',
            marginBottom: 4,
            background: 'var(--ds-surface-hover)',
            borderRadius: 6,
            borderLeft: `2px solid ${accent}`,
            fontSize: 11,
          }}
        >
          <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke={accent} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="9 17 4 12 9 7"/><path d="M20 18v-2a4 4 0 0 0-4-4H4"/></svg>
          <span style={{ color: textSecondary, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            引用 <strong style={{ color: accent }}>{replyDraft.author}</strong>：{replyDraft.snippet}
          </span>
          <button
            onClick={onCancelReply}
            style={{ background: 'none', border: 'none', cursor: 'pointer', color: textSecondary, fontSize: 14, padding: 0, lineHeight: 1 }}
            title="取消引用"
          >✕</button>
        </div>
      )}

      {/* P0-3 等待回答卡片：浮在输入区上方（不嵌进输入框外框） */}
      {liveQuestion && (
        <div
          data-testid="global-live-question"
          data-placement="above-input"
          style={{
            position: 'absolute',
            left: 'var(--ai-panel-gutter, 12px)',
            right: 'var(--ai-panel-gutter, 12px)',
            bottom: 'calc(100% + 8px)',
            zIndex: DS_Z.panel,
            maxHeight: 'min(68vh, 540px)',
            overflowY: 'auto',
            paddingTop: 2,
            borderRadius: 14,
            boxShadow: 'var(--ds-shadow-floating)',
          }}
        >
          <QuestionCard
            questions={liveQuestion.questions}
            onAnswer={() => {}}
            onSubmit={onLiveAnswer}
          />
        </div>
      )}

      {/* 拖拽上传落点 */}
      <div
        data-testid="global-composer-dropzone"
        className={`ai-input-dropzone${isDragOver ? ' ai-drag-over' : ''}`}
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
      >
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".txt,.md,.json,.csv,.js,.ts,.tsx,.jsx,.py,.java,.c,.cpp,.h,.css,.html,.xml,.yaml,.yml,.log"
          style={{ display: 'none' }}
          onChange={onFileSelect}
        />

        {/* P0-7 任务 / 目标 / 定时提醒 */}
        <AgentTaskStrip
          todo={agentTodo}
          goal={agentGoal}
          goalPending={agentGoalPending}
          scheduleCount={agentSchedule.length}
          onOpenSchedule={onOpenSchedule}
          onGoalAction={onGoalAction}
        />

        {/* P1-1 子代理 / 工作流 / 后台作业 */}
        <AgentRuntimePanel state={agentRuntime} onControl={onRuntimeControl} />

        <AgentScheduleDrawer
          open={showScheduleDrawer}
          items={agentSchedule}
          onClose={onCloseSchedule}
          onDelete={onScheduleDelete}
          onCreate={onScheduleCreate}
          onRefresh={onScheduleRefresh}
        />

        {/* P0-3 等待回答卡片（已浮到输入区上方） */}

        <ComposerBar
          testId="global-composer"
          inputTestId="global-input"
          sendTestId="global-send"
          attachTestId="global-attach"
          value={inputText}
          onChange={onInputChange}
          onSend={onSend}
          onEnqueue={onEnqueue}
          onInterrupt={onInterrupt}
          onStop={onStop}
          busy={isStreaming}
          placeholder="直接说出你的需求，输入 @ 引用上下文..."
          isDark={isDark}
          modelId={modelId || undefined}
          onModelChange={onModelChange}
          showCount
          enableVoice
          onAttach={() => fileInputRef.current?.click()}
          attachDisabled={isStreaming}
          afterAttach={
            <>
              <ComposerWebSearchToggle
                mode={webSearchMode}
                onChange={setWebSearchMode}
                disabled={isStreaming}
              />
              <ComposerAuthorRulesToggle
                mode={authorRulesMode}
                onChange={setAuthorRulesMode}
                disabled={isStreaming}
                novelId={novelId}
              />
            </>
          }
          onKeyDownIntercept={onKeyDownIntercept}
          onInputContextMenu={onInputContextMenu}
          onInputElement={onInputElement}
        />

        <InputContextMenu
          menu={inputContextMenu}
          isDark={isDark}
          onClose={closeInputContextMenu}
          onAction={onInputContextMenuAction}
        />
      </div>
    </>
  );
};

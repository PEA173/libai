import React from 'react';
import { message as antdMessage } from 'antd';
import { Icon } from '@/design-system/icons';
import type { Message } from '../../GlobalAIAssistant.types';
import type { MessageTimelineItem } from '../../../api/ai';
import type { ProactiveAction } from '../../../stores/useGlobalAIStore';
import {
  AI_MSG_EDIT,
  AI_MSG_EDIT_HINT,
  AI_MSG_EDIT_SAVE,
  AI_MSG_EDIT_CANCEL,
  AI_MSG_EDIT_KEYS_HINT,
} from '@/design-system/copy/plainCopy';
import { hasFailureHeadline, preservePartialAssistantText } from '../failureCopy';
import { AssistantFailureNotice } from '../AssistantFailureNotice';
import { writeClipboardText } from '../messageClipboard';
import { InlineActionConfirmCard } from '../InlineActionConfirmCard';
import { MessageSteps } from '../MessageSteps';
import { UnverifiedAnswerHint } from '../UnverifiedAnswerHint';
import { CitationHint } from '../CitationHint';
import { InlineDeliverableList, type InlineDeliverableItem } from '../InlineDeliverableCard';
import { InlinePlanProceedCard, extractPlanCardMeta } from '../InlinePlanProceedCard';

const PREVIEWABLE_FILE_RE = /\.(?:md|markdown|html|htm|png|jpe?g|webp|gif|svg|bmp|mp4|webm|mov|mp3|wav|ogg|txt|json|csv|py|tsx?|jsx?|css|ya?ml)$/i;

function extractMessageDeliverables(msg: Message): InlineDeliverableItem[] {
  const out: InlineDeliverableItem[] = [];
  const seen = new Set<string>();
  const push = (path: string, description?: string) => {
    const clean = String(path || '').trim();
    if (!clean) return;
    const key = clean.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ path: clean, description });
  };
  for (const d of msg.deliverables || []) {
    push(d.path, d.description);
  }
  for (const tc of msg.toolCalls || []) {
    if (tc.status && tc.status !== 'success') continue;
    const args = (tc.arguments || {}) as Record<string, any>;
    const cand = args.path || args.file_path || args.filePath || args.output_path || args.outputPath;
    if (typeof cand === 'string' && PREVIEWABLE_FILE_RE.test(cand.trim())) {
      const name = String(tc.name || '').toLowerCase();
      if (name.includes('write') || name.includes('save') || name.includes('export') || name.includes('cover') || name.includes('image') || name.includes('video') || name.includes('present')) {
        push(cand, tc.message);
      }
    }
  }
  return out;
}
import {
  resolveWebBadgeState,
  isWebBadgeActive,
  webBadgeTitle,
  webBadgeText,
} from '@/components/ai/groundingBadges';
import {
  WebSearchResultsBlock,
  renderMessageContent,
} from '../../GlobalAIAssistant.components';
import { buildNovelCitationChips, citationTarget } from '../sourceCitations';
import QuestionCard from '@/components/ai/QuestionCard';
import { formatMsgDuration } from './assistantUtils';
import type { FollowUpSuggestion } from './followUpSuggestions';

export interface AssistantMessageItemProps {
  msg: Message;
  isEditingThisMessage: boolean;
  editTextareaRef: React.RefObject<HTMLTextAreaElement | null>;
  editingMessage: { id: string; draft: string } | null;
  onEditDraftChange: (e: React.ChangeEvent<HTMLTextAreaElement>) => void;
  onEditKeyDown: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
  onCancelEditMessage: () => void;
  onSaveEditMessage: () => void;
  accent: string;
  textSecondary: string;
  isDark: boolean;
  onProactiveAction: (action: ProactiveAction, msgId: string) => void;
  onOpenActionModal: () => void;
  onConfirmActionCard: (msgId: string, card: any, selectedNovelIds?: (string | number)[]) => void;
  onCancelActionCard: (msgId: string, card: any) => void;
  navigate: (path: string) => void;
  onQuoteMessage: (msg: Message) => void;
  onForkFromMessage?: (msgId: string) => void;
  currentSessionId?: string | null;
  onCopyMessage: (msg: Message) => void;
  onSendToCanvas?: (msg: Message) => void;
  onDeleteMessage: (msgId: string) => void;
  onStartEditMessage: (msgId: string) => void;
  canEditMessage: boolean;
  canRetry: boolean;
  onRetryLastMessage: () => void;
  onRegenerate: (msgId: string) => void;
  onSwitchUserAlternative: (msgId: string, direction: 'prev' | 'next') => void;
  onSwitchAlternative: (msgId: string, direction: 'prev' | 'next') => void;
  onAnswerQuestion: (text: string) => void;
  isStreaming: boolean;
  /** 统一 AI 场景写回动作栏（渲染在消息正文与页脚下方，避免破坏外层横向 flex 布局） */
  contextMessageActions?: React.ReactNode;
  /** 最新已完成回复下方的 1~3 个上下文追问气泡 */
  followUpSuggestions?: FollowUpSuggestion[];
  onFollowUpClick?: (prompt: string) => void;
  /** 本轮实际注入的上下文/技能数：显示为 Trae 风格「参考内容」入口，不含正文内容 */
  contextItemCount?: number;
  onOpenContext?: () => void;
  /** 打开本轮实际调用的技能；参数为去重后的技能 ID（可能为空，由面板展示全部） */
  onOpenSkills?: (skillIds: string[]) => void;
  /** 是否为当前会话最新一条助手回复（用于内联方案卡绑定 Ctrl+Enter 快捷键） */
  isLatestAssistantMsg?: boolean;
  /** 浮动提问卡正在展示时，消息内不再重复渲染同一张卡 */
  hideUserQuestions?: boolean;
}

export const AssistantMessageItem: React.FC<AssistantMessageItemProps> = ({
  msg,
  isEditingThisMessage,
  editTextareaRef,
  editingMessage,
  onEditDraftChange,
  onEditKeyDown,
  onCancelEditMessage,
  onSaveEditMessage,
  accent,
  textSecondary,
  isDark,
  onProactiveAction,
  onOpenActionModal,
  onConfirmActionCard,
  onCancelActionCard,
  navigate,
  onQuoteMessage,
  onForkFromMessage,
  currentSessionId,
  onCopyMessage,
  onSendToCanvas,
  onDeleteMessage,
  onStartEditMessage,
  canEditMessage,
  canRetry,
  onRetryLastMessage,
  onRegenerate,
  onSwitchUserAlternative,
  onSwitchAlternative,
  onAnswerQuestion,
  isStreaming,
  contextMessageActions,
  followUpSuggestions,
  onFollowUpClick,
  contextItemCount = 0,
  onOpenContext,
  onOpenSkills,
  isLatestAssistantMsg = false,
  hideUserQuestions = false,
}) => {
  // 同一调用可能同时存在于 toolCalls 与 timeline；按 id 合并，避免入口计数翻倍。
  // 只统计真正加载/读取技能的动作，skill_list / skill_save / skill_update 不算「已调用」。
  const skillCallMap = new Map<string, { id?: string; name: string; arguments?: Record<string, unknown> }>();
  const timelineCalls = (msg.timeline || [])
    .filter((item): item is Extract<MessageTimelineItem, { kind: 'tool' }> => item.kind === 'tool')
    .map((item) => item.call);
  for (const tc of [...(msg.toolCalls || []), ...timelineCalls]) {
    const name = String(tc.name || '').toLowerCase().replace(/\./g, '_');
    if (!name.includes('skill') || !/(?:^|_)(?:load|read|get)(?:_|$)/.test(name)) continue;
    if (tc.status !== 'success' && tc.status !== 'running') continue;
    const key = String(tc.id || `${name}:${JSON.stringify(tc.arguments || {})}`);
    skillCallMap.set(key, tc);
  }
  const skillCalls = Array.from(skillCallMap.values());
  const skillCallCount = skillCalls.length;
  const skillIds = Array.from(new Set(skillCalls.map((tc) => {
    const args = tc.arguments && typeof tc.arguments === 'object' ? tc.arguments : {};
    return String(args.skill_id || args.skillId || args.name || '').trim();
  }).filter(Boolean)));
  const showReferenceRow = msg.role === 'assistant'
    && ((contextItemCount > 0 && !!onOpenContext) || (skillCallCount > 0 && !!onOpenSkills));
  return (
    <div className="ai-message-body">
      {/* T-357 就地编辑：这条用户消息直接在气泡里变输入框（不删消息、不动输入栏） */}
      {isEditingThisMessage ? (
        <div className="ai-msg-edit" data-testid="ai-msg-edit">
          <textarea
            ref={editTextareaRef}
            className="ai-msg-edit-input"
            data-testid="ai-msg-edit-input"
            value={editingMessage?.draft ?? ''}
            rows={Math.min(8, Math.max(2, (editingMessage?.draft ?? '').split('\n').length))}
            aria-label={AI_MSG_EDIT}
            onChange={onEditDraftChange}
            onKeyDown={onEditKeyDown}
          />
          <div className="ai-msg-edit-actions">
            <span className="ai-msg-edit-hint">{AI_MSG_EDIT_KEYS_HINT}</span>
            <button
              type="button"
              className="ai-msg-edit-btn"
              data-testid="ai-msg-edit-cancel"
              onClick={onCancelEditMessage}
            >
              {AI_MSG_EDIT_CANCEL}
            </button>
            <button
              type="button"
              className="ai-msg-edit-btn ai-msg-edit-btn-primary"
              data-testid="ai-msg-edit-save"
              onClick={onSaveEditMessage}
            >
              {AI_MSG_EDIT_SAVE}
            </button>
          </div>
        </div>
      ) : (
        <>
          {/* Trae 风格：参考内容 / 技能调用是轻量入口，不把上下文或技能正文摊在对话里 */}
          {showReferenceRow && (
            <div className="ai-reference-row" data-testid="ai-message-reference-row">
              {contextItemCount > 0 && onOpenContext && (
                <button
                  type="button"
                  className="ai-reference-chip"
                  onClick={onOpenContext}
                  title="查看本轮 AI 实际收到的上下文"
                >
                  <Icon name="link" size={12} />
                  <span>参考内容</span>
                  <span className="ai-reference-count">{contextItemCount}</span>
                  <Icon name="chevron-right" size={11} />
                </button>
              )}
              {skillCallCount > 0 && onOpenSkills && (
                <button
                  type="button"
                  className="ai-reference-chip"
                  data-testid="ai-skill-reference-chip"
                  onClick={() => onOpenSkills(skillIds)}
                  title={skillIds.length > 0 ? `查看本轮调用的技能：${skillIds.join('、')}` : '查看技能库'}
                >
                  <Icon name="sparkles" size={12} />
                  <span>已调用 {skillCallCount} 次技能</span>
                  <Icon name="chevron-right" size={11} />
                </button>
              )}
            </div>
          )}
          {/* 引用块（用户消息引用了其他消息时显示） */}
          {msg.replyToId && msg.replyToSnippet && (
            <div
              style={{
                background: 'var(--ds-surface-hover)',
                padding: '4px 10px',
                borderRadius: 6,
                marginBottom: 6,
                fontSize: 11,
                color: textSecondary,
                lineHeight: 1.4,
                borderLeft: `2px solid ${accent}`,
              }}
            >
              <span style={{ fontWeight: 600, color: accent }}>↩ {msg.replyToAuthor || '引用'}</span>
              ：{msg.replyToSnippet}
            </div>
          )}
          {/* V16.0: 主动对话标记 */}
          {msg.isProactive && msg.role === 'assistant' && (
            <div
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                padding: '2px 8px',
                marginBottom: 6,
                borderRadius: 10,
                fontSize: 10,
                fontWeight: 600,
                color: 'var(--ds-accent)',
                background: 'var(--ds-surface-selected)',
                border: '1px solid var(--ds-border)',
              }}
            >
              <span>💡</span>
              <span>{msg.title || '主动对话'}</span>
            </div>
          )}
          {/* V16: 主动对话操作按钮 */}
          {msg.isProactive &&
            msg.actions &&
            msg.actions.some((a: any) => a.action !== 'execute' || !!a.endpoint) && (
              <div
                style={{
                  display: 'flex',
                  gap: 8,
                  marginTop: 8,
                  marginBottom: 8,
                  flexWrap: 'wrap',
                }}
              >
                {msg.actions
                  .filter((a: any) => a.action !== 'execute' || !!a.endpoint)
                  .map((action: any, idx: number) => (
                    <button
                      key={idx}
                      className="ai-proactive-action-btn"
                      onClick={() => onProactiveAction(action, msg.id)}
                      style={{
                        padding: '4px 12px',
                        borderRadius: 6,
                        fontSize: 11,
                        fontWeight: 500,
                        border: 'none',
                        cursor: 'pointer',
                        background:
                          action.action === 'execute'
                            ? 'var(--ds-interactive-bg)'
                            : 'var(--ds-surface-hover)',
                        color: action.action === 'execute' ? 'var(--ds-text-inverse)' : textSecondary,
                        transition: 'all 0.15s',
                      }}
                    >
                      {action.label}
                    </button>
                  ))}
              </div>
            )}
          {/* 时间线穿插渲染（SSE 到达序）：思考块/紧凑工具行/正文段按真实顺序嵌排 */}
          {(() => {
            const msgHasTimeline = Array.isArray(msg.timeline) && msg.timeline.length > 0;
            const msgStreaming = msg.status === 'streaming' || msg.status === 'tool-running';
            // 旧失败消息的 content 是“这一轮失败了…”罐头文案，不能当模型正文重复渲染。
            const displayBody = msg.status === 'error'
              ? preservePartialAssistantText({ content: msg.content, timeline: msg.timeline })
              : String(msg.content || msg.partialContent || '');
            const errorIndicator =
              msg.status === 'error' ? (
                <AssistantFailureNotice
                  reason={msg.failureReason || (hasFailureHeadline(msg.content)
                    ? msg.content.replace(/^这一轮失败了[：:]\s*/, '').split(/\n\n下一步[：:]/)[0]
                    : msg.content) || '模型这一轮没有完成'}
                  kind={msg.failureReasonKind || msg.errorKind}
                  suggestion={msg.failureNextStep}
                  detail={msg.failureDetail}
                  raw={msg.failureRaw}
                  attempts={msg.failureAttempts}
                  isDark={isDark}
                  onCopyDiagnostics={(text) => {
                    void writeClipboardText(text).then((ok) => {
                      if (ok) antdMessage.success('诊断信息已复制');
                      else antdMessage.warning('复制失败，请展开详细错误后手动选择');
                    });
                  }}
                />
              ) : null;
            const actionCardNode = msg.actionCard ? (
              <InlineActionConfirmCard
                card={msg.actionCard}
                isDark={isDark}
                onOpenModal={onOpenActionModal}
                onConfirm={(selectedNovelIds) =>
                  onConfirmActionCard(msg.id, msg.actionCard!, selectedNovelIds)
                }
                onCancel={() => onCancelActionCard(msg.id, msg.actionCard!)}
              />
            ) : null;

            const planCardMeta =
              msg.role === 'assistant' &&
              !msgStreaming &&
              msg.status !== 'error' &&
              !msg.actionCard
                ? extractPlanCardMeta(displayBody)
                : null;
            const planProceedCardNode = planCardMeta ? (
              <InlinePlanProceedCard
                meta={planCardMeta}
                isActive={Boolean(isLatestAssistantMsg && !isStreaming)}
                disabled={isStreaming}
                onOpenCanvas={onSendToCanvas ? () => onSendToCanvas(msg) : undefined}
                onProceed={onAnswerQuestion}
              />
            ) : null;

            if (msgHasTimeline) {
              return (
                <MessageSteps
                  timeline={msg.timeline!}
                  content={displayBody}
                  isDark={isDark}
                  isStreaming={msgStreaming}
                  statusHint={
                    msg.status === 'tool-running'
                      ? '正在调用工具'
                      : msg.thinking
                        ? '正在深度思考'
                        : '正在思考'
                  }
                  elapsedSeconds={msg.turnElapsedSecs}
                  contentClassName="ai-message-content"
                  trailer={
                    <>
                      {errorIndicator}
                      {actionCardNode}
                      {planProceedCardNode}
                      <InlineDeliverableList items={extractMessageDeliverables(msg)} />
                    </>
                  }
                />
              );
            }
            return (
              <>
                <MessageSteps
                  thinking={msg.role === 'assistant' ? msg.thinking : undefined}
                  toolCalls={msg.toolCalls}
                  toolProgress={
                    msg.status === 'tool-running' || msg.status === 'streaming'
                      ? msg.toolProgress
                      : undefined
                  }
                  isDark={isDark}
                  isStreaming={msg.status === 'streaming' || msg.status === 'tool-running'}
                />
                <div className="ai-message-content">
                  {displayBody.trim() ? renderMessageContent(displayBody) : null}
                  {errorIndicator}
                  {!displayBody.trim() && !isStreaming &&
                    msg.status !== 'error' &&
                    msg.status !== 'tool-running' &&
                    !msg.thinking?.trim() &&
                    !(msg.toolCalls?.length) &&
                    !msg.toolProgress ? (
                    <div
                      className="ai-md-root ai-empty-fallback-text"
                      style={{ color: 'var(--ds-text-secondary)', fontSize: 13, lineHeight: 1.6 }}
                    >
                      未产生文本回复，请点击下方重试。
                    </div>
                  ) : null}
                  {(isStreaming || msg.status === 'tool-running') && !msg.content && (
                    <div className="ai-breath" role="status" aria-live="polite">
                      <span className="ai-breath-dot" />
                      <span className="ai-breath-text">
                        {msg.status === 'tool-running'
                          ? '正在调用工具'
                          : msg.thinking
                            ? '正在深度思考'
                            : '正在思考'}
                      </span>
                    </div>
                  )}
                  {(isStreaming || msg.status === 'tool-running') && msg.content && (
                    <span
                      className="ai-cursor"
                      style={msg.status === 'tool-running' ? { color: 'var(--ds-info)' } : undefined}
                    >
                      ▊
                    </span>
                  )}
                  {actionCardNode}
                  {planProceedCardNode}
                </div>
              </>
            );
          })()}
          {!(Array.isArray(msg.timeline) && msg.timeline.length > 0) && (
            <InlineDeliverableList items={extractMessageDeliverables(msg)} />
          )}
          <UnverifiedAnswerHint show={Boolean(msg.unverifiedClaims)} />
          <CitationHint report={msg.citations} />
          {(() => {
            const td = msg.toolDecision?.mode;
            const webSrcs = (msg.sources || []).filter((s: any) => s.type === 'web');
            const novelSrcs = (msg.sources || []).filter((s: any) => s.type === 'novel');
            const isStreamingMsg = msg.status === 'streaming';
            const hasWebCalls = (msg.toolCalls || []).some(
              (t: any) =>
                t.name === 'web_search' ||
                t.name?.startsWith('reach_') ||
                t.name?.startsWith('browser')
            );
            const webBadge = resolveWebBadgeState({
              webSourceCount: webSrcs.length,
              hasWebCalls,
              isStreaming: isStreamingMsg,
              toolDecision: td,
            });
            const isActualWeb = isWebBadgeActive(webBadge);
            const isProj = td === 'PROJECT_SEARCH' || novelSrcs.length > 0;
            const isAgentTool =
              (((td as any) === 'AGENT_TOOL' ||
                (td as any) === 'DETERMINISTIC_FAST_TRACK' ||
                (msg.toolCalls?.length ?? 0) > 0)) &&
              !isActualWeb;
            const hasContent = isActualWeb || isProj || isAgentTool;
            if (!hasContent) return null;
            const webHasLinks = webSrcs.length > 0;
            return (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 6 }}>
                {isActualWeb && (
                  <span
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      fontSize: 10,
                      lineHeight: '18px',
                      padding: '0 8px',
                      borderRadius: 10,
                      color: webHasLinks ? 'var(--ds-success)' : 'var(--ds-text-tertiary)',
                      background: 'var(--ds-surface-selected)',
                      border: '1px solid var(--ds-border)',
                      opacity: isStreamingMsg ? 0.85 : 1,
                      animation: isStreamingMsg ? 'aiPulse 1.5s ease-in-out infinite' : 'none',
                    }}
                    title={webBadgeTitle(webBadge, webSrcs.length)}
                  >
                    <Icon name="globe" size={11} />
                    {webBadgeText(webBadge, webSrcs.length)}
                  </span>
                )}
                {isProj && (
                  <span
                    style={{
                      fontSize: 10,
                      lineHeight: '18px',
                      padding: '0 8px',
                      borderRadius: 10,
                      color: 'var(--ds-info)',
                      background: 'var(--ds-surface-hover)',
                      border: '1px solid var(--ds-border)',
                      opacity: isStreamingMsg ? 0.85 : 1,
                      animation: isStreamingMsg ? 'aiPulse 1.5s ease-in-out infinite' : 'none',
                    }}
                  >
                    {isStreamingMsg ? '🔍 正在检索作品...' : '🔍 已检索创作数据'}
                  </span>
                )}
                {isAgentTool && (
                  <span
                    style={{
                      fontSize: 10,
                      lineHeight: '18px',
                      padding: '0 8px',
                      borderRadius: 10,
                      color: 'var(--ds-accent)',
                      background: 'var(--ds-surface-hover)',
                      border: '1px solid var(--ds-border)',
                    }}
                  >
                    ⚙️ 智能体工具执行
                  </span>
                )}
                {novelSrcs.flatMap((s: any, si: number) => {
                  const chips = buildNovelCitationChips(s);
                  return chips.map((chip: any) => (
                    <span
                      key={`n-${si}-${chip.key}`}
                      style={{
                        fontSize: 10,
                        lineHeight: '18px',
                        padding: '0 8px',
                        borderRadius: 10,
                        color: 'var(--ds-info)',
                        background: 'var(--ds-surface-hover)',
                        border: '1px solid var(--ds-border)',
                        cursor: 'pointer',
                        transition: 'all 0.15s ease',
                        maxWidth: 260,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                      onClick={() => {
                        const target = citationTarget(chip);
                        if (chip.snippet) {
                          window.dispatchEvent(
                            new CustomEvent('editor-jump-citation', {
                              detail: {
                                novelId: chip.novelId,
                                chapterId: chip.chapterId,
                                snippet: chip.snippet,
                              },
                            })
                          );
                        }
                        if (target) {
                          navigate(target);
                        } else {
                          antdMessage.info(`引用来源：${chip.label}`);
                        }
                      }}
                      title={chip.title}
                    >
                      📖 {chip.label}
                    </span>
                  ));
                })}
                {webSrcs.length > 0 && (
                  <div style={{ width: '100%', marginTop: 4 }}>
                    <WebSearchResultsBlock
                      results={webSrcs.map((s: any) => ({
                        title: s.title,
                        url: s.url,
                        snippet: s.snippet,
                      }))}
                      isDark={isDark}
                    />
                  </div>
                )}
              </div>
            );
          })()}
        </>
      )}
      {msg.status !== 'streaming' && msg.status !== 'tool-running' && (
      <div className="ai-message-footer">
        <span className="ai-message-time">
          {new Date(msg.timestamp).toLocaleTimeString('zh-CN', {
            hour: '2-digit',
            minute: '2-digit',
          })}
        </span>
        {!isStreaming &&
          msg.role === 'assistant' &&
          ((msg.usage?.totalTokens ?? 0) > 0 ||
            (String(msg.content || msg.partialContent || '').length > 0 &&
              msg.content !== '（无回复内容）' &&
              msg.content !== '（已完成思考）')) && (
            <span
              className={`ai-msg-meta${msg.usage && msg.usage.totalTokens > 0 ? ' ai-msg-meta-real' : ''}`}
              title={
                msg.usage && msg.usage.totalTokens > 0
                  ? `真实消耗（API usage）：输入 ${msg.usage.promptTokens}（缓存命中 ${msg.usage.cachedTokens}）+ 输出 ${msg.usage.completionTokens}，共 ${msg.usage.llmCalls ?? 1} 次 LLM 调用`
                  : '本地按字符数估算，不是 LLM 调用消耗；真实用量以 Token 用量面板为准'
              }
            >
              {msg.usage && msg.usage.totalTokens > 0
                ? `实耗 输入 ${msg.usage.promptTokens}${msg.usage.cachedTokens > 0 ? `（缓存命中 ${msg.usage.cachedTokens}）` : ''} + 输出 ${msg.usage.completionTokens} tokens`
                : `输出约 ${Math.ceil(String(msg.content || msg.partialContent || '').length / 3)} tokens（估算，输入未回传）`}
              {msg.durationMs !== undefined && formatMsgDuration(msg.durationMs)}
            </span>
          )}
        {!isStreaming &&
          msg.role === 'assistant' &&
          msg.qualityGate &&
          msg.qualityGate.mode === 'enforce' &&
          (msg.qualityGate.blocked || msg.qualityGate.repaired) && (
            <span
              className="ai-msg-meta"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                color: msg.qualityGate.blocked ? 'var(--ds-danger)' : 'var(--ds-warning)',
              }}
              title={
                msg.qualityGate.blocked
                  ? '回答未通过内容校验，已拦截提交，请调整问题或重试。'
                  : '回答已自动修正并通过复核。'
              }
            >
              <Icon name="info" size={10} />
              {msg.qualityGate.blocked ? '未通过校验' : '已自动修正'}
            </span>
          )}
        {!isStreaming && !hideUserQuestions && msg.role === 'assistant' && !!msg.userQuestions?.length && (
          <QuestionCard
            questions={msg.userQuestions}
            disabled={isStreaming}
            onAnswer={onAnswerQuestion}
          />
        )}
        {!isStreaming &&
          msg.role === 'assistant' &&
          msg.status !== 'error' &&
          !isEditingThisMessage &&
          !!followUpSuggestions?.length &&
          !!onFollowUpClick && (
            <div
              className="ai-followup-chips"
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: 6,
                marginTop: 10,
                marginBottom: 4,
              }}
            >
              {followUpSuggestions.map((item, idx) => (
                <button
                  key={`${item.label}-${idx}`}
                  type="button"
                  onClick={() => onFollowUpClick(item.prompt)}
                  title={item.prompt}
                  style={{
                    padding: '4px 12px',
                    borderRadius: 999,
                    border: '1px solid var(--ds-border)',
                    background: 'var(--ds-surface)',
                    color: 'var(--ds-text-primary)',
                    fontSize: 12,
                    lineHeight: 1.5,
                    cursor: 'pointer',
                    transition: 'border-color 0.15s, background 0.15s, color 0.15s',
                  }}
                  onMouseEnter={(e) => {
                    e.currentTarget.style.borderColor = 'var(--ds-accent)';
                    e.currentTarget.style.color = 'var(--ds-accent)';
                    e.currentTarget.style.background = 'var(--ds-surface-hover)';
                  }}
                  onMouseLeave={(e) => {
                    e.currentTarget.style.borderColor = 'var(--ds-border)';
                    e.currentTarget.style.color = 'var(--ds-text-primary)';
                    e.currentTarget.style.background = 'var(--ds-surface)';
                  }}
                >
                  {item.label}
                </button>
              ))}
            </div>
          )}
        {msg.role !== 'system' && !isStreaming && !isEditingThisMessage && (
          <>
            <div className="ai-message-actions">
              <button
                className="ai-msg-action-btn"
                title="引用此消息"
                onClick={() => onQuoteMessage(msg)}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="9 17 4 12 9 7"/><path d="M20 18v-2a4 4 0 0 0-4-4H4"/></svg>
              </button>
              {currentSessionId && msg.status !== 'error' && onForkFromMessage && (
                <button
                  className="ai-msg-action-btn"
                  title="从这里分叉：新会话只继承到这条消息为止的内容，原会话不受影响"
                  onClick={() => onForkFromMessage(msg.id)}
                >
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="6" cy="6" r="2"/><circle cx="6" cy="18" r="2"/><circle cx="18" cy="6" r="2"/><path d="M6 8v8"/><path d="M18 8v2a6 6 0 0 1-6 6"/></svg>
                </button>
              )}
              <button
                className="ai-msg-action-btn"
                title="复制"
                onClick={() => onCopyMessage(msg)}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
              </button>
              {msg.role === 'assistant' && onSendToCanvas && String(msg.content || msg.partialContent || '').trim().length > 0 && (
                <button
                  className="ai-msg-action-btn"
                  title="放入成果画布（分屏精修、版本对比、一键写入作品）"
                  onClick={() => onSendToCanvas(msg)}
                >
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="9" y1="3" x2="9" y2="21"/></svg>
                </button>
              )}
              <button
                className="ai-msg-action-btn ai-msg-action-danger"
                title="删除"
                onClick={() => onDeleteMessage(msg.id)}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
              </button>
              {canEditMessage && (
                <button
                  className="ai-msg-action-btn"
                  title={`${AI_MSG_EDIT}\n${AI_MSG_EDIT_HINT}`}
                  onClick={() => onStartEditMessage(msg.id)}
                >
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"/></svg>
                </button>
              )}
              {msg.role === 'assistant' && (
                <button
                  className="ai-msg-action-btn"
                  title="重新生成"
                  onClick={canRetry ? onRetryLastMessage : () => onRegenerate(msg.id)}
                >
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
                </button>
              )}
            </div>
            {msg.role === 'user' && (msg.alternatives?.length || 0) > 1 && (() => {
              const userPool = msg.alternatives || [];
              const userIdx = Math.min(Math.max(msg.alternativeIndex ?? 0, 0), userPool.length - 1);
              return (
                <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginTop: 4 }}>
                  <button
                    onClick={() => onSwitchUserAlternative(msg.id, 'prev')}
                    style={{
                      background: 'none',
                      border: 'none',
                      cursor: 'pointer',
                      color: accent,
                      fontSize: 11,
                      padding: '0 4px',
                    }}
                    title="上一版本提问"
                  >
                    ◀
                  </button>
                  <span style={{ fontSize: 10, color: textSecondary }}>
                    {userIdx + 1} / {userPool.length}
                  </span>
                  <button
                    onClick={() => onSwitchUserAlternative(msg.id, 'next')}
                    style={{
                      background: 'none',
                      border: 'none',
                      cursor: 'pointer',
                      color: accent,
                      fontSize: 11,
                      padding: '0 4px',
                    }}
                    title="下一版本提问"
                  >
                    ▶
                  </button>
                </div>
              );
            })()}
            {msg.role === 'assistant' && (msg.alternatives?.length || 0) > 0 && (() => {
              const altPool = msg.alternatives || [];
              const altIdx = Math.min(Math.max(msg.alternativeIndex ?? 0, 0), altPool.length - 1);
              return (
                <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginTop: 4 }}>
                  <button
                    onClick={() => onSwitchAlternative(msg.id, 'prev')}
                    style={{
                      background: 'none',
                      border: 'none',
                      cursor: 'pointer',
                      color: accent,
                      fontSize: 11,
                      padding: '0 4px',
                    }}
                    title="上一版本"
                  >
                    ◀
                  </button>
                  <span style={{ fontSize: 10, color: textSecondary }}>
                    {altIdx + 1} / {altPool.length}
                  </span>
                  <button
                    onClick={() => onSwitchAlternative(msg.id, 'next')}
                    style={{
                      background: 'none',
                      border: 'none',
                      cursor: 'pointer',
                      color: accent,
                      fontSize: 11,
                      padding: '0 4px',
                    }}
                    title="下一版本"
                  >
                    ▶
                  </button>
                </div>
              );
            })()}
          </>
        )}
      </div>
      )}
      {contextMessageActions}
    </div>
  );
};

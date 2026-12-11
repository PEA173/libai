import React from 'react';
import { Button } from 'antd';
import { CheckOutlined } from '@ant-design/icons';
import { ThinkingBlock, renderMessageContent } from '@/components/ai/chat-renderer';
import { MessageSteps } from '@/components/ai/MessageSteps';
import { AssistantFailureNotice } from '@/components/ai/AssistantFailureNotice';
import type { StageChatMessage } from '@/types/incubation';

export type AiAction = 'analyze' | 'problems' | 'suggest' | 'improve' | 'regenerate' | 'draft';
export type ChatMsg = Omit<StageChatMessage, 'action'> & { action?: AiAction };

export interface CopilotMessageListProps {
  chatScrollRef: React.RefObject<HTMLDivElement | null>;
  chatEndRef: React.RefObject<HTMLDivElement | null>;
  chatLocal: ChatMsg[];
  visibleChat: ChatMsg[];
  busy: boolean;
  sending: boolean;
  acting: AiAction | null;
  thinkSecs: number;
  isDark: boolean;
  stageMeta: { label: string };
  actions: Array<{ key: AiAction; label: string }>;
  onSendText: (q: string) => void | Promise<void>;
  onAcceptCandidate: (c: string) => void;
}

export const CopilotMessageList: React.FC<CopilotMessageListProps> = ({
  chatScrollRef,
  chatEndRef,
  chatLocal,
  visibleChat,
  busy,
  sending,
  acting,
  thinkSecs,
  isDark,
  stageMeta,
  actions,
  onSendText,
  onAcceptCandidate,
}) => {
  return (
    <div
      ref={chatScrollRef}
      data-chat-scroll
      style={{
        flex: 1,
        minHeight: 0,
        overflowY: 'auto',
        display: 'flex',
        flexDirection: 'column',
        gap: 8,
        padding: '4px 2px',
      }}
    >
      {chatLocal.length === 0 && (
        <div
          style={{
            border: '1px dashed var(--ds-border-light)',
            borderRadius: 10,
            padding: '12px 10px',
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
          }}
        >
          <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-secondary)' }}>
            试试这样问（点击直接发送）
          </span>
          {[
            '这个阶段的内容有什么漏洞？',
            '从读者角度看，这版最大的硬伤是什么？',
            '给我 3 个具体的改进方向',
          ].map((q) => (
            <button
              key={q}
              type="button"
              disabled={busy}
              onClick={() => void onSendText(q)}
              style={{
                textAlign: 'left',
                border: '1px solid var(--ds-border-light)',
                background: 'var(--ds-surface)',
                color: 'var(--ds-text-primary)',
                borderRadius: 8,
                padding: '6px 9px',
                fontSize: 12,
                lineHeight: 1.5,
                cursor: busy ? 'not-allowed' : 'pointer',
                opacity: busy ? 0.6 : 1,
              }}
            >
              {q}
            </button>
          ))}
          <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', lineHeight: 1.6 }}>
            也可以点上方工具条一键执行。AI 建议与你的内容分开保存，点「采纳」才写入草稿。
          </span>
        </div>
      )}

      {visibleChat.map((m, i) => {
        const isLastStreaming = sending && i === visibleChat.length - 1;
        return (
          <div
            key={i}
            style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: m.role === 'user' ? 'flex-end' : 'flex-start',
              gap: 4,
            }}
          >
            {/* 深度思考过程卡片（流式期间实时展开，结束后紧凑折叠） */}
            {m.role === 'assistant' && Boolean(m.thinking) && (
              <div style={{ maxWidth: '94%', width: '100%' }}>
                <ThinkingBlock
                  thinking={m.thinking!}
                  isDark={isDark}
                  isStreaming={isLastStreaming}
                />
              </div>
            )}
            <div
              style={{
                maxWidth: '94%',
                borderRadius: 10,
                padding: '8px 10px',
                fontSize: 13,
                lineHeight: 1.7,
                whiteSpace: 'pre-wrap',
                ...(m.role === 'user'
                  ? {
                      background: 'var(--ds-primary-bg)',
                      color: 'var(--ds-text-primary)',
                      border: '1px solid var(--ds-primary-border, var(--ds-border))',
                      ...(m.kind === 'stage_gen'
                        ? { borderLeft: '3px solid var(--ds-accent)', borderRadius: '4px 10px 10px 4px' }
                        : {}),
                    }
                  : {
                      background: 'var(--ds-surface)',
                      color: 'var(--ds-text-primary)',
                      border: '1px solid var(--ds-border-light)',
                      ...(m.kind === 'stage_gen'
                        ? { borderLeft: '3px solid var(--ds-accent)', borderRadius: '4px 10px 10px 4px' }
                        : {}),
                    }),
              }}
            >
              {m.role === 'user' ? (
                m.display ?? m.content
              ) : (
                <>
                  {String(m.display ?? m.content ?? m.partialContent ?? '').trim()
                    ? renderMessageContent(m.display ?? m.content ?? m.partialContent ?? '')
                    : null}
                  {m.kind === 'error' && (
                    <AssistantFailureNotice
                      reason={m.failureReason || '模型这一轮没有完成'}
                      kind={m.errorKind}
                      suggestion={m.failureNextStep}
                      detail={m.failureDetail}
                      raw={m.failureRaw}
                      isDark={isDark}
                    />
                  )}
                  {isLastStreaming && !m.content && !m.thinking && (
                    <span style={{ color: 'var(--ds-text-secondary)', fontSize: 12 }}>
                      正在准备构思…
                    </span>
                  )}
                  {isLastStreaming && Boolean(m.content) && (
                    <span className="ai-cursor" style={{ color: 'var(--ds-primary)' }}>
                      ▊
                    </span>
                  )}
                </>
              )}
            </div>

            {/* 快捷指令产出的候选：单条采纳，直接写入草稿 */}
            {m.kind === 'action' && (m.candidates?.length ?? 0) > 0 && (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
                {m.candidates!.map((c, ci) => (
                  <Button
                    key={ci}
                    size="small"
                    type="primary"
                    ghost
                    icon={<CheckOutlined />}
                    onClick={() => onAcceptCandidate(c)}
                    style={{ fontSize: 11 }}
                  >
                    采纳候选 {ci + 1}
                  </Button>
                ))}
              </div>
            )}
          </div>
        );
      })}

      {(acting ||
        (sending &&
          !visibleChat[visibleChat.length - 1]?.content &&
          !visibleChat[visibleChat.length - 1]?.thinking)) && (
        <div style={{ margin: '4px 0' }}>
          <MessageSteps
            isDark={isDark}
            isStreaming
            toolCalls={[
              {
                id: `incubate-${Date.now()}`,
                name: acting ? `incubate_${acting}` : 'incubate_editorial_thinking',
                arguments: { stage: stageMeta.label },
                message: acting
                  ? `正在执行「${actions.find((a) => a.key === acting)?.label}」${thinkSecs > 5 ? `（已耗时 ${thinkSecs}s）` : ''}`
                  : `主编 AI 正在结合你的「${stageMeta.label}」内容与项目全局推演构思…${thinkSecs > 5 ? `（已耗时 ${thinkSecs}s）` : ''}`,
                status: 'running',
                duration_ms: thinkSecs * 1000,
              },
            ]}
          />
        </div>
      )}

      <div ref={chatEndRef} />
    </div>
  );
};

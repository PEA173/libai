/**
 * MessageSteps —— 三处 AI 面板**共用的步骤卡**（T-363）。
 *
 * 「步骤卡」= 一条 AI 回复里那一摞执行过程：思考、工具调用、代码执行、结果。
 * 全局面板早就有（chat-renderer 的 ThinkingBlock / ExecutionProcessBlock /
 * MessageTimelineBlock），孵化面板只有一块「正在推演…」的假块，创作面板自己拼了一摞。
 * 三处渲染结构不同 ⇒ 同一个回复在三处看起来不是同一件事。
 *
 * 本文件不新写渲染：它只把 chat-renderer 那三块**收成一个入口 + 一个 testid**，
 * 所以「与对话同源」是结构保证的（改 chat-renderer 三处一起变，无法分叉）。
 *
 * 两种模式（互斥，数据形状决定用哪种）：
 *   - timeline 模式：新消息带 timeline（SSE 到达序）→ MessageTimelineBlock，正文也在里面；
 *   - steps  模式：旧消息没有 timeline → ThinkingBlock + ExecutionProcessBlock，
 *                 正文由调用方当 children 传进来（各面板气泡样式不同，不归本组件管）。
 */
import React from 'react';
import {
  ExecutionProcessBlock,
  MessageTimelineBlock,
  ThinkingBlock,
  type ChatToolCallEntry,
  type ExecutionProcessBlockProps,
  type MessageTimelineBlockProps,
} from './chat-renderer';

/** 三处同一个 testid：测试按它找步骤卡，也按它断言「三处结构一致」 */
export const MESSAGE_STEPS_TESTID = 'ai-message-steps';

export type MessageTimeline = MessageTimelineBlockProps['timeline'];

export interface MessageStepsProps {
  isDark: boolean;
  isStreaming?: boolean;
  /** timeline 模式（新消息）：SSE 到达序，正文在里面 */
  timeline?: MessageTimeline | null;
  /** 兜底正文（timeline 无独立 text 项时兜底使用） */
  content?: string;
  /** steps 模式：思考文本 */
  thinking?: string | null;
  /** steps 模式：工具调用列表 */
  toolCalls?: ChatToolCallEntry[];
  /** steps 模式：正在跑的那一个工具（没有也能渲染） */
  toolProgress?: ExecutionProcessBlockProps['toolProgress'];
  /** timeline 模式：无正文段时的等待提示（「正在思考」等） */
  statusHint?: string;
  /** timeline 模式：正文容器 class */
  contentClassName?: string;
  /** timeline 模式：正文容器内联样式 */
  contentStyle?: React.CSSProperties;
  /** timeline 模式：跟在最后一段之后的附件区（来源芯片 / 操作卡） */
  trailer?: React.ReactNode;
  /** T-395：本轮实测用时（秒）；停止/失败不传 ⇒ 不显示「用时」 */
  elapsedSeconds?: number;
  /** steps 模式：正文（气泡由调用方负责） */
  children?: React.ReactNode;
}

/**
 * 步骤卡本体。返回 null 的三种情况都**不留白框**：
 * 没有 timeline、没有思考、也没有工具 ⇒ 这条消息本来就没有步骤（纯文字回复）。
 */
export const MessageSteps: React.FC<MessageStepsProps> = ({
  isDark,
  isStreaming = false,
  timeline,
  content,
  thinking,
  toolCalls,
  toolProgress,
  statusHint,
  contentClassName,
  contentStyle,
  trailer,
  elapsedSeconds,
  children,
}) => {
  const hasTimeline = Array.isArray(timeline) && timeline.length > 0;
  if (hasTimeline) {
    return (
      <div
        data-testid={MESSAGE_STEPS_TESTID}
        data-ai-capability="steps"
        data-mode="timeline"
        data-step-count={timeline!.length}
        style={{ display: 'flex', flexDirection: 'column', gap: 'var(--ds-space-1)', minWidth: 0 }}
      >
        <MessageTimelineBlock
          timeline={timeline!}
          isDark={isDark}
          isStreaming={isStreaming}
          statusHint={statusHint}
          fallbackContent={content}
          contentClassName={contentClassName}
          contentStyle={contentStyle}
          trailer={trailer}
          elapsedSeconds={elapsedSeconds}
        />
      </div>
    );
  }

  const calls = Array.isArray(toolCalls) ? toolCalls : [];
  const hasThinking = typeof thinking === 'string' && thinking.trim().length > 0;
  const hasTools = calls.length > 0 || !!toolProgress;
  if (!hasThinking && !hasTools) {
    // 没有步骤就别画空盒子：纯文字回复只有正文
    return <>{children ?? null}</>;
  }

  return (
    <div
      data-testid={MESSAGE_STEPS_TESTID}
      data-ai-capability="steps"
      data-mode="steps"
      data-step-count={(hasThinking ? 1 : 0) + calls.length + (toolProgress ? 1 : 0)}
      style={{ display: 'flex', flexDirection: 'column', gap: 'var(--ds-space-1)', minWidth: 0 }}
    >
      {hasThinking && <ThinkingBlock thinking={thinking!} isDark={isDark} isStreaming={isStreaming} />}
      {hasTools && (
        <ExecutionProcessBlock
          toolCalls={calls}
          toolProgress={toolProgress}
          isDark={isDark}
          isStreaming={isStreaming}
        />
      )}
      {children}
    </div>
  );
};

export default MessageSteps;

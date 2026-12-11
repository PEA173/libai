/**
 * 语音输入按钮（本地流式识别），**嵌在输入框右下角**。
 *
 * 位置口径（用户 2026-12-11 截图要求）：语音按钮不进底行工具条，而是贴在输入框内部右下角，
 * 像输入框自带的麦克风；识别出来的字直接写进同一个输入框（边说边出字），
 * 所以这里**不再**在按钮旁边显示实时文本 —— 文本在输入框里，不在按钮上。
 *
 * 界面纪律（与项目一致）：
 *  - 后端不具备语音能力时**整块不渲染**，不显示灰按钮+「暂不可用」解释；
 *  - 交互元素在无 hover 状态下即可见（常驻图标，不靠 hover 才现身）；
 *  - 颜色一律走设计令牌，不写字面色值（`verify_style.py` 会拦）；
 *  - 尺寸只读 AI_COMPOSER_METRICS，不写第二份像素。
 */
import React from 'react';
import { AudioOutlined, LoadingOutlined } from '@ant-design/icons';
import { Tooltip } from 'antd';

import { useStreamingASR } from '@/hooks/useStreamingASR';
import { AI_COMPOSER_METRICS } from './AiPanelAnatomy';

export interface VoiceInputButtonProps {
  /** 最终文本回调：调用方负责写入输入框 */
  onText: (text: string) => void;
  /** 增量文本回调：说得过程中就把字写进输入框（边说边出） */
  onPartial?: (text: string) => void;
  /** 真正开始录音时回调一次：调用方记下「录音前的草稿」作为前缀 */
  onRecordingStart?: () => void;
  /** 识别过程出错时的人话提示 */
  onError?: (message: string) => void;
  /** 能力探测结果变化（调用方据此决定输入框要不要给按钮留位置） */
  onAvailabilityChange?: (available: boolean) => void;
  /** 生成中不允许录音 */
  disabled?: boolean;
  isDark?: boolean;
}

/** 录音中 = 红色实心方块（停止），与「停止生成」同一套符号语言 */
const stopIcon = (
  <svg
    data-icon="voice-stop"
    width={AI_COMPOSER_METRICS.iconSize}
    height={AI_COMPOSER_METRICS.iconSize}
    viewBox="0 0 16 16"
    fill="currentColor"
    aria-hidden="true"
  >
    <rect x="3" y="3" width="10" height="10" rx="2.5" />
  </svg>
);

export const VoiceInputButton: React.FC<VoiceInputButtonProps> = ({
  onText,
  onPartial,
  onRecordingStart,
  onError,
  onAvailabilityChange,
  disabled = false,
}) => {
  const { available, phase, toggle, isRecording } = useStreamingASR({
    onPartial,
    onFinal: onText,
    onError,
  });

  // 能力变化只回报一次（调用方据此给输入框留出按钮的位置，不可用时不留空）
  const availCbRef = React.useRef(onAvailabilityChange);
  availCbRef.current = onAvailabilityChange;
  React.useEffect(() => {
    availCbRef.current?.(available);
  }, [available]);

  // 能力缺失：不占位、不解释
  if (!available) return null;

  const busy = phase === 'starting' || phase === 'stopping';
  const blocked = disabled || busy;

  const label = isRecording ? '停止语音输入' : '语音输入';
  const hint = phase === 'starting'
    ? '正在打开麦克风'
    : phase === 'stopping'
      ? '正在结束识别'
      : isRecording
        ? '正在聆听，说出的字会直接进入输入框'
        : '语音输入';

  return (
    <Tooltip title={hint} placement="top">
      <button
        type="button"
        data-testid="voice-input-button"
        data-ai-capability="voice"
        data-recording={isRecording ? '1' : '0'}
        aria-label={label}
        aria-pressed={isRecording}
        disabled={blocked}
        onClick={() => {
          if (blocked) return;
          // 起录前先记账：调用方把当前草稿记成前缀，识别文本接在它后面
          if (!isRecording) onRecordingStart?.();
          toggle();
        }}
        style={{
          width: AI_COMPOSER_METRICS.controlSize,
          height: AI_COMPOSER_METRICS.controlSize,
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          padding: 0,
          borderRadius: AI_COMPOSER_METRICS.radius,
          cursor: blocked ? 'not-allowed' : 'pointer',
          border: 0,
          // 录音中：红底红字（停止）；空闲：透明底，跟输入框融为一体
          background: isRecording ? 'var(--ds-error-soft)' : 'transparent',
          color: isRecording ? 'var(--ds-error)' : 'var(--ds-text-secondary)',
          opacity: blocked ? 0.55 : 1,
          transition: 'background-color 0.15s, color 0.15s',
        }}
        onMouseEnter={(e) => {
          if (!blocked && !isRecording) e.currentTarget.style.backgroundColor = 'var(--ds-bg-canvas-secondary)';
        }}
        onMouseLeave={(e) => {
          if (!isRecording) e.currentTarget.style.backgroundColor = 'transparent';
        }}
      >
        {busy ? (
          <LoadingOutlined spin />
        ) : isRecording ? (
          stopIcon
        ) : (
          <AudioOutlined style={{ fontSize: AI_COMPOSER_METRICS.iconSize }} />
        )}
      </button>
    </Tooltip>
  );
};

export default VoiceInputButton;

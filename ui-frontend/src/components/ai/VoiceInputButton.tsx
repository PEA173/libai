/**
 * 语音输入按钮（本地流式识别），**嵌在输入框右下角**。
 *
 * 位置口径（用户 2026-12-11 截图要求）：语音按钮不进底行工具条，而是贴在输入框内部右下角，
 * 像输入框自带的麦克风；识别出来的字直接写进同一个输入框（边说边出字），
 * 所以这里**不再**在按钮旁边显示实时文本 —— 文本在输入框里，不在按钮上。
 *
 * 常驻口径（用户 2026-12-19 纠正）：能力缺失时**按钮不消失**——曾因打包漏带
 * decoder 模型、available=false 整块不渲染，用户以为功能被删。缺失时灰显 +
 * 警示点，点按弹层明示缺什么，并给一键补齐（只下载缺的模型文件，进度可见，
 * 补齐后自动恢复可用、无需重启）。依赖本身缺失时明示补齐救不了、需更新软件。
 *
 * 界面纪律（与项目一致）：
 *  - 交互元素在无 hover 状态下即可见（常驻图标，不靠 hover 才现身）；
 *  - 颜色一律走设计令牌，不写字面色值（`verify_style.py` 会拦）；
 *  - 尺寸只读 AI_COMPOSER_METRICS，不写第二份像素。
 */
import React from 'react';
import { AudioOutlined, CloudDownloadOutlined, LoadingOutlined } from '@ant-design/icons';
import { Button, Popover, Progress, Tooltip } from 'antd';

import { useStreamingASR } from '@/hooks/useStreamingASR';
import { fetchOptionalEngines, installOptionalEngine, isEngineBusy } from '@/api/optionalEngines';
import { AI_COMPOSER_METRICS } from './AiPanelAnatomy';

export interface VoiceInputButtonProps {
  onText: (text: string) => void;
  onPartial?: (text: string) => void;
  onRecordingStart?: () => void;
  onError?: (message: string) => void;
  /** 能力探测结果变化（兼容旧接线；按钮常驻后调用方不再据此留位） */
  onAvailabilityChange?: (available: boolean) => void;
  disabled?: boolean;
  isDark?: boolean;
}

type RepairState =
  | { kind: 'idle' }
  | { kind: 'working'; percent: number; message: string }
  | { kind: 'failed'; message: string }
  | { kind: 'done' };

export const VoiceInputButton: React.FC<VoiceInputButtonProps> = ({
  onText,
  onPartial,
  onRecordingStart,
  onError,
  onAvailabilityChange,
  disabled = false,
}) => {
  const { available, probed, detail, refresh, phase, text, level, toggle, isRecording } = useStreamingASR({
    onPartial,
    onFinal: onText,
    onError,
  });
  const [repair, setRepair] = React.useState<RepairState>({ kind: 'idle' });
  const [popoverOpen, setPopoverOpen] = React.useState(false);
  const pollRef = React.useRef<ReturnType<typeof setInterval> | null>(null);

  const availCbRef = React.useRef(onAvailabilityChange);
  availCbRef.current = onAvailabilityChange;
  React.useEffect(() => {
    availCbRef.current?.(available);
  }, [available]);

  React.useEffect(() => () => {
    if (pollRef.current) clearInterval(pollRef.current);
  }, []);

  const startRepair = React.useCallback(async () => {
    setRepair({ kind: 'working', percent: 0, message: '正在准备补齐…' });
    try {
      const status = await installOptionalEngine('asr');
      setRepair({ kind: 'working', percent: status.percent, message: status.message || '正在补齐…' });
      if (pollRef.current) clearInterval(pollRef.current);
      let polls = 0;
      pollRef.current = setInterval(() => {
        polls += 1;
        void (async () => {
          try {
            const engines = await fetchOptionalEngines();
            const asr = engines.find((e) => e.id === 'asr');
            if (!asr) {
              if (polls > 20) {
                if (pollRef.current) clearInterval(pollRef.current);
                setRepair({ kind: 'failed', message: '补齐状态查不到（后端没回语音引擎），请到设置-可选引擎查看' });
              }
              return;
            }
            if (polls > 400) { // 约 10 分钟还没完，不无限转圈
              if (pollRef.current) clearInterval(pollRef.current);
              setRepair({ kind: 'failed', message: '补齐超时还没完成，请到设置-可选引擎看进度或重试' });
              return;
            }
            if (isEngineBusy(asr)) {
              setRepair({ kind: 'working', percent: asr.percent, message: asr.message || '正在补齐…' });
              return;
            }
            if (pollRef.current) clearInterval(pollRef.current);
            if (asr.state === 'failed') {
              setRepair({ kind: 'failed', message: asr.error || '补齐失败，可重试' });
              return;
            }
            setRepair({ kind: 'done' });
            refresh();
          } catch {
            /* 轮询失败下一轮再问，不把补齐判死 */
          }
        })();
      }, 1500);
    } catch (err) {
      setRepair({
        kind: 'failed',
        message: err instanceof Error ? err.message : '补齐启动失败，可重试',
      });
    }
  }, [refresh]);

  const busy = phase === 'starting' || phase === 'stopping';
  const blocked = disabled || busy;
  const unavailable = probed && !available;

  const label = isRecording ? '停止语音输入' : unavailable ? '语音输入未就绪，点按查看原因' : '语音输入';
  const hint = !probed
    ? '正在确认语音输入是否可用'
    : unavailable
      ? '语音输入未就绪，点按查看原因并补齐'
      : phase === 'starting'
        ? '正在打开麦克风'
        : phase === 'stopping'
          ? '正在结束识别'
          : isRecording
            ? '正在聆听，说出的字会直接进入输入框'
            : detail.decoderInt8Fallback
              ? '语音输入（当前为降级模型，识别精度低，可在设置-可选引擎一键补齐）'
              : '语音输入';

  const button = (
    <button
      type="button"
      data-testid="voice-input-button"
      data-ai-capability="voice"
      data-voice-available={available ? '1' : '0'}
      data-recording={isRecording ? '1' : '0'}
      data-voice-level={isRecording ? level.toFixed(2) : undefined}
      data-voice-phase={phase}
      aria-label={label}
      aria-pressed={isRecording}
      disabled={blocked && !unavailable}
      onClick={() => {
        if (unavailable) return;
        if (blocked) return;
        if (!isRecording) onRecordingStart?.();
        toggle();
      }}
      style={{
        position: 'relative',
        width: AI_COMPOSER_METRICS.controlSize,
        height: AI_COMPOSER_METRICS.controlSize,
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 0,
        borderRadius: AI_COMPOSER_METRICS.radius,
        cursor: blocked && !unavailable ? 'not-allowed' : 'pointer',
        border: 0,
        background: isRecording ? 'var(--ds-error-soft)' : 'transparent',
        color: isRecording
          ? 'var(--ds-error)'
          : unavailable
            ? 'var(--ds-text-tertiary)'
            : 'var(--ds-text-secondary)',
        opacity: blocked && !unavailable ? 0.55 : unavailable ? 0.75 : 1,
        transition: 'background-color 0.15s, color 0.15s',
      }}
      onMouseEnter={(e) => {
        if (!blocked && !isRecording) e.currentTarget.style.backgroundColor = 'var(--ds-bg-canvas-secondary)';
      }}
      onMouseLeave={(e) => {
        if (!isRecording) e.currentTarget.style.backgroundColor = 'transparent';
      }}
    >
      {busy || !probed ? (
        <LoadingOutlined spin />
      ) : isRecording ? (
        // 说话反馈：三根音量柱随电平动，用户立刻知道麦克风在收音；
        // 静音时柱子回落到最低。点击仍是停止（aria-label 不变）。
        <span
          data-voice-level-bars="1"
          aria-hidden="true"
          style={{ display: 'inline-flex', alignItems: 'center', gap: 2, height: 16 }}
        >
          {[0.55, 1, 0.7].map((k, i) => (
            <span
              key={i}
              style={{
                width: 3,
                borderRadius: 2,
                background: 'currentColor',
                height: Math.max(3, Math.round(3 + level * k * 12)),
                transition: 'height 80ms linear',
              }}
            />
          ))}
        </span>
      ) : (
        <AudioOutlined style={{ fontSize: AI_COMPOSER_METRICS.iconSize }} />
      )}
      {(unavailable || (available && detail.decoderInt8Fallback)) && (
        <span
          aria-hidden="true"
          data-voice-unavailable-dot={unavailable ? '1' : undefined}
          data-voice-degraded-dot={!unavailable ? '1' : undefined}
          style={{
            position: 'absolute',
            top: 2,
            right: 2,
            width: 6,
            height: 6,
            borderRadius: '50%',
            background: 'var(--ds-warning)',
          }}
        />
      )}
    </button>
  );

  if (!unavailable) {
    // 状态胶囊：打开中/聆听中/已识别中间文字实时可见，不靠 tooltip 才知道状态。
    // 贴按钮上方右对齐、pointerEvents none，不压输入框文字、不挡点击。
    const statusText = phase === 'starting'
      ? '正在打开麦克风…'
      : phase === 'recording'
        ? (text ? `正在聆听：${text.slice(-24)}` : '正在聆听，请说话…')
        : phase === 'stopping'
          ? '正在结束识别…'
          : '';
    return (
      <span style={{ position: 'relative', display: 'inline-flex' }}>
        {statusText && (
          <span
            data-testid="voice-status-pill"
            aria-live="polite"
            style={{
              position: 'absolute',
              right: 0,
              bottom: 'calc(100% + 6px)',
              maxWidth: 240,
              whiteSpace: 'nowrap',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              pointerEvents: 'none',
              padding: '3px 8px',
              borderRadius: 999,
              fontSize: 12,
              lineHeight: 1.4,
              background: 'var(--ds-surface)',
              color: 'var(--ds-text-secondary)',
              border: '1px solid var(--ds-border)',
              boxShadow: 'var(--ds-shadow-xs)',
              zIndex: 5,
            }}
          >
            {statusText}
          </span>
        )}
        <Tooltip title={hint} placement="topRight">
          {button}
        </Tooltip>
      </span>
    );
  }

  const missingText = detail.missing.length > 0
    ? `缺模型文件：${detail.missing.join('、')}。`
    : '语音模型不完整。';
  const body = detail.reason === 'dependency_missing'
    ? `语音识别引擎组件缺失${detail.missing.length ? `，模型文件也缺：${detail.missing.join('、')}` : ''}。光下载模型救不了——请更新或重新安装梨白后再试。`
    : detail.reason === 'unknown'
      ? '语音状态没确认到（后端没回原因），先刷新或重启后端再试；入口保留在这里，不会消失。'
      : `${missingText}点「一键补齐」只下载缺的文件（本机已有的不重下），补齐后立即可用、无需重启。`;

  return (
    <Popover
      trigger="click"
      placement="topRight"
      open={popoverOpen}
      onOpenChange={setPopoverOpen}
      overlayStyle={{ maxWidth: 'calc(100vw - 24px)' }}
      content={(
        <div data-testid="voice-unavailable-popover" style={{ width: 280, maxWidth: '100%' }}>
          <div style={{ fontWeight: 600, marginBottom: 6, color: 'var(--ds-text-primary)' }}>
            语音输入未就绪
          </div>
          <div style={{ color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>{body}</div>
          {repair.kind === 'working' && (
            <div style={{ marginTop: 10 }}>
              <Progress percent={Math.round(repair.percent)} size="small" />
              <div style={{ color: 'var(--ds-text-tertiary)', marginTop: 4 }}>{repair.message}</div>
            </div>
          )}
          {repair.kind === 'failed' && (
            <div style={{ marginTop: 10, color: 'var(--ds-error)', lineHeight: 1.6 }}>
              {repair.message}
            </div>
          )}
          {repair.kind === 'done' && (
            <div style={{ marginTop: 10, color: 'var(--ds-text-secondary)' }}>
              文件已补齐，但语音还没确认可用（可能还缺引擎组件）。关掉这个提示再点一次麦克风看最新原因。
            </div>
          )}
          {detail.canRepair && repair.kind !== 'working' && (
            <Button
              type="primary"
              size="small"
              icon={<CloudDownloadOutlined />}
              data-testid="voice-repair-button"
              style={{ marginTop: 12 }}
              onClick={() => void startRepair()}
            >
              {repair.kind === 'failed' ? '重试补齐' : '一键补齐'}
            </Button>
          )}
        </div>
      )}
    >
      <Tooltip title={popoverOpen ? '' : hint} placement="topRight">
        {button}
      </Tooltip>
    </Popover>
  );
};

export default VoiceInputButton;

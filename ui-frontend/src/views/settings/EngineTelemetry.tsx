/**
 * 单套引擎的遥测块（T-026b）：GPU 层卸载 / Flash Attention 真实状态 / 实测 tok/s。
 *
 * 单独成组件而不是塞进 LocalEngine.tsx 的 renderEngineCard：
 * 页面的六态渲染保持不动，这块遥测可以被测试单独渲染（未运行必须 disabled 是硬要求）。
 *
 * 视觉：颜色只引用 design-system 令牌（--ds-*），本块不产生浮层，不涉及 z-index。
 */
import React from 'react';
import { Alert, Button, Space, Tooltip, Typography } from 'antd';
import type { EngineAccel, EngineInfo } from '../../api/localEngine';
import {
  benchmarkDisabledReason,
  benchmarkWaitingText,
  flashAttnText,
  gpuLayersText,
  type BenchmarkUiState,
} from './localEngineTelemetry';

const { Text } = Typography;

const C = {
  textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)',
  borderSubtle: 'var(--ds-border-subtle)',
  warning: 'var(--ds-status-warning-fg)',
  error: 'var(--ds-status-error-fg)',
  success: 'var(--ds-status-success-fg)',
} as const;

const ACCEL_KIND_LABEL: Record<EngineAccel['kind'], string> = {
  cuda: 'CUDA（NVIDIA 显卡）',
  vulkan: 'Vulkan（显卡通用后端）',
  cpu: 'CPU（纯处理器）',
};

export interface AccelText {
  /** 这次用的是哪套后端 */
  kindLabel: string;
  /** GPU 层数的人话（-1 = 层由引擎自己分派，读不到就不编） */
  layersText: string;
  /** 为什么这么选（后端原话，含显卡型号 / 显存 / 驱动 / 缺哪个库） */
  reason: string;
  /** 验证级别的人话 */
  verifiedText: string;
  /** true = 引擎真跑过一次推理，证据来自运行时；false = 只做了探测 */
  verifiedOk: boolean;
}

/**
 * accel 展示口径（只有这一份，页面与测试共用）：
 * - 三层信息必须同时可见：用什么在跑 / 层数 / 为什么这么选；
 * - 「只探测过」与「运行时确认过」必须能一眼分辨；
 * - 只描述事实，不给任何「更快多少」的说法 —— 本项目没有测过跨后端对比，就不许暗示。
 */
export function accelText(accel: EngineAccel | null): AccelText {
  if (!accel) {
    return {
      kindLabel: '未知（后端未提供此字段）',
      layersText: '层数未知',
      reason: '后端版本较旧，重启后端后再看这一项',
      verifiedText: '未验证',
      verifiedOk: false,
    };
  }
  const layersText =
    accel.kind === 'cpu'
      ? '显卡加速：无可用显卡，层数由引擎自行分派（CPU 运行）'
      : accel.gpuLayers < 0 || accel.gpuLayers >= 999
        ? '层数：由引擎自行分派'
        : accel.gpuLayers === 0
          ? '层数：0 层（没有层卸载到显存）'
          : '层数：' + accel.gpuLayers + ' 层已卸载到显存';
  return {
    kindLabel: ACCEL_KIND_LABEL[accel.kind] ?? accel.kind,
    layersText,
    reason: accel.reason || '后端这次没给出理由',
    verifiedText:
      accel.verifiedBy === 'runtime'
        ? '已验证：运行时实测确认（引擎真跑过一次推理）'
        : '未验证：只做了探测，还没有一次真实推理作证',
    verifiedOk: accel.verifiedBy === 'runtime',
  };
}

/** 卡片标题行用的短句（LocalEngine 复用，避免第二套文案） */
export function accelSummary(accel: EngineAccel | null): string {
  const text = accelText(accel);
  return '当前用它跑：' + text.kindLabel + ' · ' + text.layersText;
}

export interface EngineTelemetryProps {
  engine: EngineInfo;
  /** 本套引擎这一轮的测速 UI 状态 */
  bench: BenchmarkUiState;
  /** 后端快照里的最近一次结果（进页面就直接显示），没有为 null */
  lastText: string | null;
  onRun: () => void;
  onCancel: () => void;
}

export const EngineTelemetry: React.FC<EngineTelemetryProps> = ({
  engine,
  bench,
  lastText,
  onRun,
  onCancel,
}) => {
  const gpu = gpuLayersText(engine.gpuLayers);
  const accel = accelText(engine.accel);
  const flash = flashAttnText(engine.flashAttn);
  const disabledReason = benchmarkDisabledReason(engine);
  const running = bench.phase === 'running';
  const flashUnsupported = engine.flashAttn === 'unsupported';

  return (
    <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid ' + C.borderSubtle }}>
      {/* 这次到底用什么在跑 / 层数 / 为什么这么选 / 验证级别（T-188） */}
      <Space size={16} wrap style={{ marginBottom: 4 }}>
        <Text style={{ color: C.textSecondary }} data-testid={'accel-kind-' + engine.name}>
          当前用它跑：
          <Text strong style={{ color: C.textPrimary }}>
            {accel.kindLabel}
          </Text>
        </Text>
        <Text style={{ color: C.textSecondary }} data-testid={'accel-layers-' + engine.name}>
          {accel.layersText}
        </Text>
        <Text
          style={{ color: accel.verifiedOk ? C.success : C.textTertiary }}
          data-testid={'accel-verified-' + engine.name}
        >
          {accel.verifiedText}
        </Text>
      </Space>
      <details style={{ marginBottom: 6 }}>
        <summary style={{ fontSize: 12, cursor: 'pointer', color: C.textTertiary }}>诊断详情</summary>
        <Text
          style={{ display: 'block', marginTop: 4, color: C.textTertiary, fontSize: 12 }}
          data-testid={'accel-reason-' + engine.name}
        >
          为什么这么选：{accel.reason}
        </Text>
      </details>

      {engine.accel?.kind === 'cpu' ? null : (
      <Space size={16} wrap>
        <Text style={{ color: C.textSecondary }} data-testid={'gpu-layers-' + engine.name}>
          GPU 层卸载：
          <Text strong style={{ color: C.textPrimary }}>
            {gpu.main}
          </Text>
          {gpu.note ? (
            <Text style={{ color: C.textTertiary }}>（{gpu.note}）</Text>
          ) : null}
        </Text>
        <Text style={{ color: C.textSecondary }} data-testid={'flash-attn-' + engine.name}>
          Flash Attention：
          <Text strong style={{ color: flashUnsupported ? C.warning : C.textPrimary }}>
            {flash.label}
          </Text>
        </Text>
      </Space>
      )}

      {flash.note && engine.accel?.kind !== 'cpu' ? (
        <Text
          style={{ display: 'block', marginTop: 4, color: flashUnsupported ? C.warning : C.textTertiary }}
          data-testid={'flash-attn-note-' + engine.name}
        >
          {flash.note}
        </Text>
      ) : null}

      <Space size={10} wrap style={{ marginTop: 8 }}>
        {disabledReason ? (
          <Tooltip title={disabledReason}>
            <span>
              <Button size="small" disabled data-testid={'benchmark-button-' + engine.name}>
                实测 tok/s
              </Button>
            </span>
          </Tooltip>
        ) : running ? (
          <Button size="small" danger onClick={onCancel} data-testid={'benchmark-button-' + engine.name}>
            取消测速
          </Button>
        ) : (
          <Button size="small" loading={false} onClick={onRun} data-testid={'benchmark-button-' + engine.name}>
            实测 tok/s
          </Button>
        )}

        {disabledReason ? (
          <Text style={{ color: C.textTertiary, fontSize: 12 }} data-testid={'benchmark-disabled-' + engine.name}>
            {disabledReason}
          </Text>
        ) : null}

        {running ? (
          <Text style={{ color: C.textSecondary, fontSize: 12 }} data-testid={'benchmark-waiting-' + engine.name}>
            {benchmarkWaitingText(bench.elapsedSeconds)}
          </Text>
        ) : null}
      </Space>

      {bench.phase === 'success' ? (
        <Text
          style={{ display: 'block', marginTop: 6, color: C.success }}
          data-testid={'benchmark-result-' + engine.name}
        >
          {bench.successText}
        </Text>
      ) : null}

      {bench.phase === 'error' ? (
        <Alert
          style={{ marginTop: 8 }}
          type="warning"
          showIcon
          title="这次没测成"
          description={
            <Text data-testid={'benchmark-error-' + engine.name} style={{ color: C.error }}>
              {bench.errorText}
            </Text>
          }
        />
      ) : null}

      {bench.phase !== 'success' && lastText ? (
        <Text
          style={{ display: 'block', marginTop: 6, color: C.textTertiary, fontSize: 12 }}
          data-testid={'benchmark-last-' + engine.name}
        >
          {lastText}
        </Text>
      ) : null}
    </div>
  );
};

export default EngineTelemetry;

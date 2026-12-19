/**
 * CoverAnalysisStateBlock —— 参考图「分析状态区」四态常驻（T-274 追加）
 *
 * 用户原话：「参考图分析出来的内容用户看不见」。根因不是卡片丑，而是
 * 过去只在**分析成功之后**才渲染结果 —— 未分析 / 正在分析（本地视觉模型
 * 60–70 秒）/ 失败这三段里，那块区域是空白，用户自然认为功能没做。
 *
 * 所以这里四态全给可见状态（data-state = idle|running|done|failed）：
 *  - idle：一句话 + 「分析风格」按钮（能点的就摆出来，不让人猜）；
 *  - running：一句话 + **每秒递增的已用秒数** + 取消；
 *  - done：把结果卡当 children 交进来（卡片本体仍是 T-265 的资产）；
 *  - failed：一句中性人话 + 已用秒数 + 重试（绝不回显上游原文/状态码）。
 */
import React from 'react';
import { Button, Typography } from 'antd';
import {
  COVER_ANALYSIS_SOURCE_COLOR_STATS,
  COVER_ANALYSIS_SOURCE_VISION,
  COVER_ANALYSIS_STATE_CANCEL,
  COVER_ANALYSIS_STATE_ELAPSED,
  COVER_ANALYSIS_STATE_FAILED,
  COVER_ANALYSIS_STATE_IDLE,
  COVER_ANALYSIS_STATE_IDLE_ACTION,
  COVER_ANALYSIS_STATE_IDLE_NEED_REF,
  COVER_ANALYSIS_STATE_RETRY,
  COVER_ANALYSIS_STATE_RUNNING,
} from '../../../design-system/copy/plainCopy';
import type { CoverBlockTheme } from './blockTheme';

const { Text } = Typography;

export type CoverAnalysisState = 'idle' | 'running' | 'done' | 'failed';

export interface CoverAnalysisStateBlockProps {
  theme: CoverBlockTheme;
  state: CoverAnalysisState;
  /** 本次/上次分析已用秒数（running 时每秒递增，failed 时保留最后一次） */
  elapsedSeconds: number;
  /** 有没有参考图可分析（没有就只说明，不给假按钮） */
  hasImage: boolean;
  /** 上次尝试的来源，失败时也要如实标注 */
  source: '' | 'vision' | 'color_stats';
  /** 按后端 source+实际模型名渲染的来源文案（批1-4，不写死「本地」） */
  sourceLabel?: string;
  /** 失败的中性说法（T-425：来自 plainCopy，绝不回显上游原文） */
  failureMessage?: string;
  /** 失败后用户能做的那一件事（T-425：一句可执行下一步） */
  failureAction?: string;
  onAnalyze: () => void;
  onCancel: () => void;
  onRetry: () => void;
  children?: React.ReactNode;
}

const SOURCE_LABEL: Record<'vision' | 'color_stats', string> = {
  vision: COVER_ANALYSIS_SOURCE_VISION,
  color_stats: COVER_ANALYSIS_SOURCE_COLOR_STATS,
};

export const CoverAnalysisStateBlock: React.FC<CoverAnalysisStateBlockProps> = ({
  theme,
  state,
  elapsedSeconds,
  hasImage,
  source,
  sourceLabel,
  failureMessage,
  failureAction,
  onAnalyze,
  onCancel,
  onRetry,
  children,
}) => (
  <>
    <div
      data-testid="cover-analysis-state"
      data-state={state}
      style={{
        background: theme.softBg,
        border: '1px solid ' + theme.panelBorder,
        borderRadius: 8,
        padding: '10px 12px',
        marginBottom: 12,
        minWidth: 0,
        boxSizing: 'border-box',
      }}
    >
      {state === 'idle' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0 }}>
          <Text style={{ fontSize: 11, color: theme.textSecondary, flex: 1, minWidth: 0 }}>
            {hasImage ? COVER_ANALYSIS_STATE_IDLE : COVER_ANALYSIS_STATE_IDLE_NEED_REF}
          </Text>
          {hasImage && (
            <Button size="small" onClick={onAnalyze}>{COVER_ANALYSIS_STATE_IDLE_ACTION}</Button>
          )}
        </div>
      )}

      {state === 'running' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0 }}>
          <Text style={{ fontSize: 11, color: theme.textPrimary, flex: 1, minWidth: 0 }}>
            {COVER_ANALYSIS_STATE_RUNNING}
          </Text>
          <Text data-testid="cover-analysis-elapsed" style={{ fontSize: 11, color: theme.textSecondary, whiteSpace: 'nowrap' }}>
            {COVER_ANALYSIS_STATE_ELAPSED(elapsedSeconds)}
          </Text>
          <Button size="small" onClick={onCancel}>{COVER_ANALYSIS_STATE_CANCEL}</Button>
        </div>
      )}

      {state === 'failed' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0 }}>
          <Text style={{ fontSize: 11, color: theme.textSecondary, flex: 1, minWidth: 0 }}>
            {COVER_ANALYSIS_STATE_FAILED}
          </Text>
          <Text data-testid="cover-analysis-elapsed-failed" style={{ fontSize: 11, color: theme.textSecondary, whiteSpace: 'nowrap' }}>
            {COVER_ANALYSIS_STATE_ELAPSED(elapsedSeconds)}
          </Text>
          <Button size="small" onClick={onRetry}>{COVER_ANALYSIS_STATE_RETRY}</Button>
          {failureMessage && (
            <Text
              data-testid="cover-analysis-failure-reason"
              style={{ fontSize: 11, color: theme.textPrimary, width: '100%' }}
            >
              {failureMessage}
            </Text>
          )}
          {failureAction && (
            <Text
              data-testid="cover-analysis-failure-action"
              style={{ fontSize: 11, color: theme.textSecondary, width: '100%' }}
            >
              {failureAction}
            </Text>
          )}
          {source && (
            <Text data-testid="cover-analysis-failed-source" style={{ fontSize: 10, color: theme.textSecondary, width: '100%' }}>
              {sourceLabel || SOURCE_LABEL[source]}
            </Text>
          )}
        </div>
      )}

      {state === 'done' && (
        <Text style={{ fontSize: 11, color: theme.textSecondary }}>
          {source ? `分析完成 · ${sourceLabel || SOURCE_LABEL[source]}` : '分析完成'}
        </Text>
      )}
    </div>
    {state === 'done' ? children : null}
  </>
);

export default CoverAnalysisStateBlock;

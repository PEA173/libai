/**
 * BusinessDiagnosis - 商业诊断结果面板（方案八/十/十一）
 *
 * 书名诊断 / 简介诊断 / 书名—简介联动诊断共用：
 * - 评级徽章：不合格（红）/ 合格（黄）/ 优秀（绿）；
 * - 检查项列表：pass 通过 / warn 提示 / fail 不通过，附一句说明；
 * - 优化候选：点击「采用」写入对应蓝图字段（候选已由后端校验 ≤15 字 / ≤500 字）；
 * - 降级提示：LLM 不可用时后端自动降级规则模板，入口始终可用。
 */
import React from 'react';
import { Tag, Alert, Button, Spin, Empty, Divider } from 'antd';
import {
  CheckCircleOutlined,
  WarningOutlined,
  CloseCircleOutlined,
  ThunderboltOutlined,
  CopyOutlined,
} from '@ant-design/icons';
import type { DiagnoseResult } from '@/api/thesis';

const RATING_COLOR: Record<string, string> = {
  不合格: 'red',
  合格: 'gold',
  优秀: 'green',
};

const STATUS_ICON = {
  pass: <CheckCircleOutlined style={{ color: 'var(--ds-success)' }} />,
  warn: <WarningOutlined style={{ color: 'var(--ds-warning)' }} />,
  fail: <CloseCircleOutlined style={{ color: 'var(--ds-error)' }} />,
} as const;

interface BusinessDiagnosisProps {
  result: DiagnoseResult;
  isDark?: boolean;
  /** 点击「采用」候选时回调（父级负责写入蓝图并保存） */
  onAdopt: (candidate: string) => void;
  /** 诊断标题（如「书名商业化诊断」「简介商业化诊断」「书名—简介联动诊断」） */
  title?: string;
}

export const BusinessDiagnosis: React.FC<BusinessDiagnosisProps> = ({ result, isDark: _isDark, onAdopt, title }) => {
  const rating = result.rating || '合格';
  const border = 'var(--ds-border)';
  const bg = 'var(--ds-surface)';

  return (
    <div
      style={{
        borderRadius: 12,
        border: `1px solid ${border}`,
        background: bg,
        padding: '14px 16px',
        display: 'flex',
        flexDirection: 'column',
        gap: 10,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <ThunderboltOutlined style={{ color: 'var(--ds-accent)' }} />
        <span style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--ds-text-primary)' }}>
          {title ?? '商业诊断'}
        </span>
        <Tag color={RATING_COLOR[rating] ?? 'gold'} style={{ margin: 0, fontSize: 12 }}>
          {rating}
        </Tag>
        {result.degraded && (
          <Tag color="default" style={{ margin: 0, fontSize: 10.5 }}>
            基础评估
          </Tag>
        )}
      </div>

      {result.checks.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          {result.checks.map((c, i) => (
            // key 不能只用 c.name：后端给所有病句项用的是同一个名字，
            // 重名时 React 复用错行，改一处会串到另一处
            <div key={`${c.name}-${i}`} style={{ display: 'flex', gap: 8, alignItems: 'flex-start', fontSize: 12.5 }}>
              <span style={{ flexShrink: 0, marginTop: 1 }}>{STATUS_ICON[c.status]}</span>
              <span style={{ color: 'var(--ds-text-primary)', flexShrink: 0 }}>{c.name}</span>
              <span style={{ color: 'var(--ds-text-secondary)', flex: 1 }}>{c.detail}</span>
            </div>
          ))}
        </div>
      )}

      {result.advice && (
        <Alert
          type="info"
          showIcon
          description={result.advice}
          style={{ borderRadius: 8, fontSize: 12.5 }}
        />
      )}

      {result.candidates.length > 0 && (
        <>
          <Divider style={{ margin: '2px 0' }} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>优化候选（点击采用）：</span>
            {result.candidates.map((c, i) => (
              <div
                key={`${c}_${i}`}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 10,
                  borderRadius: 8,
                  border: `1px solid ${border}`,
                  padding: '7px 12px',
                  background: 'var(--ds-surface-elevated)',
                }}
              >
                <span style={{ fontSize: 13, color: 'var(--ds-text-primary)', flex: 1 }}>{c}</span>
                <Button
                  size="small"
                  type="primary"
                  ghost
                  icon={<CopyOutlined />}
                  onClick={() => onAdopt(c)}
                  style={{ borderRadius: 6, fontSize: 12 }}
                >
                  采用
                </Button>
              </div>
            ))}
          </div>
        </>
      )}

      {result.candidates.length === 0 && !result.advice && !result.checks.length && (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={<span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>暂无诊断结果</span>}
        />
      )}
    </div>
  );
};

/** 诊断加载态占位 */
export const DiagnosisLoading: React.FC<{ isDark?: boolean }> = ({ isDark: _isDark }) => (
  <div
    style={{
      borderRadius: 12,
      border: '1px solid var(--ds-border)',
      background: 'var(--ds-surface)',
      padding: '20px',
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      gap: 8,
    }}
  >
    <Spin />
    <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>AI 正在诊断…</span>
  </div>
);

export default BusinessDiagnosis;

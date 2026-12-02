/**
 * T-420：云端模型的诊断结果面板（只换内容与信息层级，不动位置/尺寸形态）。
 *
 * 从上到下三段：
 *   1. 结论：哪一步失败（中性一句话，不出现内部代号/栈）；
 *   2. 下一步：一句可执行的话 + 「复制诊断信息」（脱敏，不含密钥）；
 *   3. 真值字段：只有拿到才出现一行 —— 拿不到的整行不渲染，绝不显示 "-"。
 *
 * 原始返回 / 思考过程 / 错误详情仍由父组件原有的折叠块负责，这里不重复渲染。
 */

import { Alert, Button, Descriptions, Space, Tag, Typography } from 'antd';
import { CopyOutlined } from '@ant-design/icons';
import { DIAG_COPY_BUTTON, DIAG_PROVIDER_VOICE, DIAG_TEST_VS_PROBE } from '@/design-system/copy/plainCopy';
import {
  diagnosisAdvice,
  diagnosisRows,
  diagnosisStep,
  formatDiagnosisReport,
  isDiagnosisSuccess,
  type DiagnosisResult,
} from './diagnosisView';

const { Text } = Typography;

interface DiagnosisPanelProps {
  result: DiagnosisResult;
  /** 提供商的显示名；没有就退回代号 */
  providerLabel?: string;
  /** 复制回调：拿到的是已经脱敏的纯文本 */
  onCopy?: (text: string) => void;
}

const CODE_KEYS = ['requestedModel', 'actualModel', 'requestId'];

export function DiagnosisPanel({ result, providerLabel, onCopy }: DiagnosisPanelProps) {
  const ok = isDiagnosisSuccess(result);
  const step = diagnosisStep(result);
  const advice = diagnosisAdvice(result);
  const rows = diagnosisRows(result, { providerLabel });

  return (
    <div data-testid="diagnosis-panel">
      <Alert
        title={<span data-testid="diagnosis-step">{step}</span>}
        description={<span data-testid="diagnosis-advice">{advice}</span>}
        type={ok ? 'success' : 'error'}
        showIcon
        style={{ marginBottom: 8 }}
      />

      <div
        style={{
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
          gap: 12,
          marginBottom: 16,
        }}
      >
        <Text type="secondary" style={{ fontSize: 12, lineHeight: 1.6 }}>
          {DIAG_TEST_VS_PROBE}
        </Text>
        <Button
          size="small"
          icon={<CopyOutlined />}
          data-testid="diagnosis-copy"
          onClick={() => onCopy?.(formatDiagnosisReport(result, { providerLabel }))}
        >
          {DIAG_COPY_BUTTON}
        </Button>
      </div>

      {rows.length > 0 && (
        <Descriptions bordered column={2} size="small" style={{ marginBottom: 16 }}>
          {rows.map((row) => (
            <Descriptions.Item key={row.key} label={row.label}>
              {/* antd 的 Item 不透传 data-*，标记放在内容节点上；没有真值就没有这一项 */}
              <Space size={6} data-testid={`diagnosis-row-${row.key}`}>
                {CODE_KEYS.includes(row.key) ? (
                  <Text code style={{ fontSize: 11 }}>{row.value}</Text>
                ) : (
                  <Text>{row.value}</Text>
                )}
                {row.note && <Tag color="warning">{row.note}</Tag>}
              </Space>
            </Descriptions.Item>
          ))}
        </Descriptions>
      )}

      {result.providerMessage && (
        <div style={{ marginBottom: 16 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>{DIAG_PROVIDER_VOICE}</Text>
          <pre
            style={{
              background: 'var(--ds-bg-canvas-secondary)',
              padding: 12,
              borderRadius: 4,
              overflow: 'auto',
              fontSize: 11,
              margin: '6px 0 0',
              whiteSpace: 'pre-wrap',
            }}
          >
            {result.providerMessage}
          </pre>
        </div>
      )}
    </div>
  );
}

export default DiagnosisPanel;

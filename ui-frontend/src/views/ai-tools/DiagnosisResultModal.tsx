import { Modal, Button, Space, Spin, Descriptions, Tag, Typography, Collapse, Divider } from 'antd';
import { ThunderboltOutlined, BulbOutlined, CodeOutlined } from '@ant-design/icons';
import { panelWidth } from '@/design-system/layout/panelBounds';
import { DiagnosisPanel } from './DiagnosisPanel';
import { getLaymanVerdict, type DiagnosisResult } from './modelConfigHelpers';

const { Text } = Typography;
const { Panel } = Collapse;

export interface DiagnosisResultModalProps {
  open: boolean;
  onClose: () => void;
  diagnosingModel?: boolean | string | null;
  diagnosisResult: DiagnosisResult | null;
  isDark: boolean;
  providerOptions?: Array<{ value: string; label: string }>;
  onCopyDiagnosis?: (text: string) => void;
}

export function DiagnosisResultModal({
  open,
  onClose,
  diagnosingModel,
  diagnosisResult,
  isDark: _isDark,
  providerOptions = [],
  onCopyDiagnosis = () => {},
}: DiagnosisResultModalProps) {
  return (
    <Modal
      title={
        <Space>
          <ThunderboltOutlined style={{ color: 'var(--ds-warning-500)' }} />
          <span>AI 连接诊断</span>
        </Space>
      }
      open={open}
      onCancel={onClose}
      footer={[
        <Button key="close" onClick={onClose}>
          关闭
        </Button>,
      ]}
      width={panelWidth(720)}
    >
      {diagnosingModel ? (
        <div style={{ textAlign: 'center', padding: '40px 0' }}>
          <Spin size="large" />
          <div style={{ marginTop: 16, color: 'var(--ds-text-secondary)' }}>
            正在发送测试请求，获取详细元数据...
          </div>
        </div>
      ) : diagnosisResult ? (
        <div>
          {/* ====== 本地模型：硬件物理诊断 ====== */}
          {diagnosisResult.diagnostics ? (() => {
            const diag = diagnosisResult.diagnostics;
            const verdict = getLaymanVerdict(diag, diagnosisResult.status === 'connected');
            return (
              <div>
                <div
                  style={{
                    background: verdict.color,
                    border: `1px solid ${verdict.border}`,
                    borderRadius: 8,
                    padding: '12px 16px',
                    marginBottom: 16,
                  }}
                >
                  <div style={{ fontWeight: 600, fontSize: 14, color: verdict.titleColor, marginBottom: 4 }}>
                    {verdict.title}
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>
                    {verdict.desc}
                  </div>
                </div>
                <Descriptions bordered column={2} size="small" style={{ marginBottom: 16 }}>
                  <Descriptions.Item label="本地大脑引擎服务">
                    <Space>
                      <span
                        style={{
                          display: 'inline-block',
                          width: 8,
                          height: 8,
                          borderRadius: '50%',
                          backgroundColor: diag.engine_status === 'online' ? 'var(--ds-success)' : 'var(--ds-error)',
                        }}
                      />
                      <Text>{diag.engine_status === 'online' ? '已成功启动' : '已离线'}</Text>
                    </Space>
                  </Descriptions.Item>
                  <Descriptions.Item label="模型磁盘体积">
                    <Text>{diag.size_on_disk}</Text>
                  </Descriptions.Item>
                  <Descriptions.Item label="大模型安装状态">
                    <Tag color={diag.model_registered === 'registered' ? 'green' : 'red'}>
                      {diag.model_registered === 'registered' ? '已成功安装' : '未成功安装'}
                    </Tag>
                  </Descriptions.Item>
                  <Descriptions.Item label="大脑唤醒状态">
                    <Tag color={diagnosisResult.status === 'connected' && diag.vram_status.includes('热启动') ? 'blue' : 'orange'}>
                      {diagnosisResult.status === 'connected' && diag.vram_status.includes('热启动') ? '已唤醒 (随时秒回)' : '睡眠中 (首次需要等一下)'}
                    </Tag>
                  </Descriptions.Item>
                  <Descriptions.Item label="电脑硬件加速情况" span={2}>
                    <Text strong style={{ color: diag.processor.includes('GPU') ? 'var(--ds-success)' : 'var(--ds-warning-500)' }}>
                      {diag.processor}
                    </Text>
                  </Descriptions.Item>
                </Descriptions>
              </div>
            );
          })() : (
            /* ====== 云端模型：结论 / 下一步 / 真值字段 ====== */
            <DiagnosisPanel
              result={diagnosisResult}
              providerLabel={
                providerOptions.find(p => p.value === diagnosisResult.provider)?.label ||
                diagnosisResult.provider
              }
              onCopy={onCopyDiagnosis}
            />
          )}

          {/* DeepSeek v4 思考过程 */}
          {diagnosisResult.reasoningContent && (
            <Collapse style={{ marginBottom: 16 }} defaultActiveKey={['reasoning']}>
              <Panel
                header={
                  <Space>
                    <BulbOutlined style={{ color: 'var(--ds-warning-500)' }} />
                    <span>思考过程 (Reasoning Content)</span>
                    <Tag color="gold">DeepSeek v4 特有</Tag>
                  </Space>
                }
                key="reasoning"
              >
                <div style={{
                  background: 'var(--ds-bg-subtle)',
                  padding: 12,
                  borderRadius: 4,
                  whiteSpace: 'pre-wrap',
                  fontSize: 13,
                  maxHeight: 200,
                  overflow: 'auto',
                }}>
                  {diagnosisResult.reasoningContent}
                </div>
              </Panel>
            </Collapse>
          )}

          {/* 响应内容 */}
          {diagnosisResult.responseContent && (
            <div style={{ marginBottom: 16 }}>
              <Divider style={{ margin: '8px 0' }}>
                <Text type="secondary">AI 响应内容</Text>
              </Divider>
              <div style={{
                background: 'var(--ds-bg-subtle)',
                padding: 12,
                borderRadius: 4,
                fontSize: 13,
              }}>
                {diagnosisResult.responseContent}
              </div>
            </div>
          )}

          {/* 错误详情 */}
          {diagnosisResult.errorDetail && (
            <Collapse style={{ marginBottom: 16 }}>
              <Panel
                header={
                  <Space>
                    <CodeOutlined style={{ color: 'var(--ds-error)' }} />
                    <span>错误详情（原始响应）</span>
                  </Space>
                }
                key="error"
              >
                <pre style={{
                  background: 'var(--ds-error-bg)',
                  padding: 12,
                  borderRadius: 4,
                  overflow: 'auto',
                  fontSize: 11,
                  margin: 0,
                }}>
                  {diagnosisResult.errorDetail}
                </pre>
              </Panel>
            </Collapse>
          )}

          {/* 原始响应（调试用） */}
          {diagnosisResult.rawResponse && diagnosisResult.status === 'connected' && (
            <Collapse ghost>
              <Panel header={<Text type="secondary" style={{ fontSize: 12 }}>查看原始 JSON 响应</Text>} key="raw">
                <pre style={{
                  background: 'var(--ds-bg-subtle)',
                  padding: 12,
                  borderRadius: 4,
                  overflow: 'auto',
                  fontSize: 10,
                  maxHeight: 200,
                  margin: 0,
                }}>
                  {diagnosisResult.rawResponse}
                </pre>
              </Panel>
            </Collapse>
          )}
        </div>
      ) : null}
    </Modal>
  );
}

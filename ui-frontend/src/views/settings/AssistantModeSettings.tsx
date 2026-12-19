/**
 * 助手模式：只保留「智能自适应」一档（2026-12-19 用户拍板删手动锁定）。
 * 每轮对话按意图自动匹配可用能力；后端恒为 auto，旧手动存量值读时迁移，
 * 这里只做一行回显，不再有可选卡片与切换入口。
 */
import { Space, Tag, Typography } from 'antd';

const { Text } = Typography;

export function AssistantModeSettings() {
  return (
    <div
      data-testid="assistant-modes"
      style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}
    >
      <div style={{ minWidth: 0 }}>
        <Space size={8} wrap>
          <Text style={{ color: 'var(--ds-text-primary)', fontWeight: 600 }}>智能自适应</Text>
          <Tag color="blue">当前使用</Tag>
        </Space>
        <Text type="secondary" style={{ display: 'block', fontSize: 12, marginTop: 4 }}>
          按每句话的意图自动匹配可用能力，无需手动切换。
        </Text>
      </div>
    </div>
  );
}

export default AssistantModeSettings;

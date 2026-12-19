/**
 * 最近学会的 —— 学习自适应（2026-12-19 用户拍板取消点头确认门）。
 * 明确记住/纠正立即生效；重复选择证据够（3 个独立会话）自动生效；
 * 这里只做记录展示，学错了点「撤销」一键退回。敏感信息不自动学习。
 * 状态由 ArisSettingsSection 持有。
 */
import { Alert, Button, Card, Space, Tag, Typography } from 'antd';
import type { LearningCandidate } from '@/api/personaCenter';

const { Text, Paragraph } = Typography;

function scopeLabel(scopeKey: string): string {
  if (scopeKey === 'global') return '全局';
  if (scopeKey.startsWith('novel:')) return '作品';
  if (scopeKey.startsWith('project:')) return '孵化项目';
  if (scopeKey.startsWith('fusion:')) return '熔炼';
  return '记忆';
}

export default function PendingLearningSection({
  candidates,
  busyId,
  error,
  onDecide,
}: {
  candidates: LearningCandidate[];
  busyId: string;
  error: string;
  onDecide: (c: LearningCandidate, accept: boolean) => void;
}) {
  const learned = candidates.filter((c) => c.status === 'accepted');
  const observing = candidates.filter((c) => c.status === 'observing');

  if (error) {
    return <Alert type="warning" showIcon message={error} />;
  }
  if (learned.length === 0 && observing.length === 0) {
    return (
      <Text type="secondary">
        还没学到新偏好。你明确说「记住」、纠正它、或反复做同一种选择，它都会自动学会并记在这里。
      </Text>
    );
  }
  return (
    <Space direction="vertical" size={10} style={{ width: '100%' }}>
      {learned.map((c) => (
        <Card key={c.id} size="small">
          <Space wrap>
            <Tag color="green">已学会</Tag>
            {c.needs_review ? <Tag color="orange">久未验证，请扫一眼</Tag> : null}
            <Tag>{scopeLabel(c.scope_key)}</Tag>
            <Text type="secondary">出现 {c.occurrences} 次</Text>
          </Space>
          <Paragraph style={{ margin: '6px 0' }}>{c.statement}</Paragraph>
          {c.evidence.slice(-2).map((ev, i) => (
            <div key={i}>
              <Text type="secondary" style={{ fontSize: 12 }}>依据：{ev.excerpt}</Text>
            </div>
          ))}
          <Space style={{ marginTop: 8 }}>
            <Button
              size="small"
              loading={busyId === c.id}
              onClick={() => onDecide(c, false)}
            >
              撤销这条
            </Button>
          </Space>
        </Card>
      ))}
      {observing.map((c) => (
        <Card key={c.id} size="small">
          <Space wrap>
            <Tag>还在观察</Tag>
            <Tag>{scopeLabel(c.scope_key)}</Tag>
            <Text type="secondary">出现 {c.occurrences} 次，证据够了自动生效</Text>
          </Space>
          <Paragraph style={{ margin: '6px 0' }}>{c.statement}</Paragraph>
          <Button
            size="small"
            loading={busyId === c.id}
            onClick={() => onDecide(c, false)}
          >
            不要记
          </Button>
        </Card>
      ))}
    </Space>
  );
}

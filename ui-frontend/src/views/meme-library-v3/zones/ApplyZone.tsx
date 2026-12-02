/**
 * ApplyZone — 作品应用（应用层，双模式）
 *
 * 模式一 从作品找梗：作者手动描述当前创作需要 → 调 /needs 反查机制（作品→梗）。
 *   能力边界（规格注明）：不存在「AI 主动发现缺口」；缺口由作者自己描述。
 * 模式二 从梗找作品：选择正式梗 + 作品上下文 → 四维匹配 / 读者迁移 / 原创方案 / 落地（梗→作品）。
 */
import React, { useState } from 'react';
import { Button, Card, Empty, Input, Segmented, Space, Spin, Tag, Typography, Alert } from 'antd';
import { SearchOutlined, RocketOutlined } from '@ant-design/icons';
import { meme3Api } from '../../../api/meme3';
import { mechanismLabel } from '../mechanics/mappings';
import MemeApplyV3 from '../MemeApplyV3';
import { classifyFailure } from '../failure';

const { Title, Paragraph, Text } = Typography;

type Mode = 'work-to-meme' | 'meme-to-work';

function str(v: unknown): string {
  return v === null || v === undefined ? '' : String(v).trim();
}

/** 模式一：作者描述创作需要 → 反查机制 */
const NeedsPanel: React.FC = () => {
  const [need, setNeed] = useState('');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [failure, setFailure] = useState<ReturnType<typeof classifyFailure> | null>(null);

  const run = async () => {
    if (!need.trim()) return;
    setBusy(true);
    setFailure(null);
    setResult(null);
    try {
      setResult(await meme3Api.needs(need.trim()));
    } catch (e: any) {
      setFailure(classifyFailure(e));
    } finally {
      setBusy(false);
    }
  };

  const items = Array.isArray(result?.items) ? result.items : [];

  return (
    <Card bordered={false} style={{ background: 'transparent' }}>
      <Title level={5} style={{ margin: '0 0 4px' }}>从作品找梗（作品 → 机制）</Title>
      <Paragraph className="mv3-dim" style={{ margin: '0 0 12px' }}>
        描述你当前剧情需要达成的创作效果（例如「读者先以为角色 A 知道 X，结果他并不知道」），
        系统反查具备该机制的梗。注意：本功能由你手动描述缺口触发，不会主动扫描你的作品。
      </Paragraph>
      <Space.Compact style={{ width: '100%' }}>
        <Input
          value={need}
          onChange={(e) => setNeed(e.target.value)}
          placeholder="描述你需要的创作效果 / 剧情缺口…"
          onPressEnter={run}
        />
        <Button type="primary" icon={<SearchOutlined />} loading={busy} onClick={run}>
          反查机制
        </Button>
      </Space.Compact>

      {busy && <div style={{ textAlign: 'center', padding: 24 }}><Spin /></div>}

      {failure && (
        <Alert
          style={{ marginTop: 12 }}
          type="error"
          showIcon
          message={failure.title}
          description={`${failure.reason}${failure.advice ? ` ${failure.advice}` : ''}`}
        />
      )}

      {result && !busy && (
        items.length === 0 ? (
          <Empty style={{ marginTop: 16 }} description={`未找到合适的机制（已匹配 ${result.count ?? 0} 条）。`} />
        ) : (
          <div style={{ marginTop: 16, display: 'grid', gap: 10 }}>
            <div className="mv3-caption">为「{str(result.need)}」匹配到 {items.length} 条机制：</div>
            {items.map((it: any, i: number) => (
              <div key={i} className="ds-surface mv3-card ds-radius-card" style={{ padding: 12 }}>
                <Space wrap>
                  <Tag color="blue">{mechanismLabel(it?.mechanism_category)}</Tag>
                  {it?.meme_name || it?.name || it?.title ? (
                    <Text strong style={{ color: 'var(--ds-text-primary)' }}>{str(it?.meme_name || it?.name || it?.title)}</Text>
                  ) : null}
                </Space>
                {(it?.reason || it?.why || it?.summary) && (
                  <div className="mv3-dim" style={{ marginTop: 6, whiteSpace: 'pre-wrap' }}>
                    {str(it?.reason || it?.why || it?.summary)}
                  </div>
                )}
              </div>
            ))}
          </div>
        )
      )}
    </Card>
  );
};

const ApplyZone: React.FC = () => {
  const [mode, setMode] = useState<Mode>('work-to-meme');

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <Segmented
        value={mode}
        onChange={(v) => setMode(v as Mode)}
        options={[
          { value: 'work-to-meme', label: '从作品找梗：描述创作需要', icon: <SearchOutlined /> },
          { value: 'meme-to-work', label: '从梗找作品：四维匹配 + 落地', icon: <RocketOutlined /> },
        ]}
      />
      {mode === 'work-to-meme' ? <NeedsPanel /> : <MemeApplyV3 />}
    </div>
  );
};

export default ApplyZone;
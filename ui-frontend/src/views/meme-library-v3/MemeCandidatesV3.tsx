import React, { useEffect, useState } from 'react';
import { Card, List, Tag, Typography, Spin, Empty, Button, Space, Alert } from 'antd';
import { EyeOutlined, ReloadOutlined, ExperimentOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { meme3Api } from '../../api/meme3';
import { mechanismLabel } from './mechanics/mappings';
import { classifyFailure, type FailureInfo } from './failure';

const { Title, Text } = Typography;

const COLOR = { text: 'var(--ds-text-primary)', sub: 'var(--ds-text-secondary)', border: 'var(--ds-border)' };

/** 候选梗列表：查看识别结果，点击进入详情；可触发旧梗审计 */
const MemeCandidatesV3: React.FC = () => {
  const navigate = useNavigate();
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [auditing, setAuditing] = useState(false);
  const [failure, setFailure] = useState<FailureInfo | null>(null);

  const load = async () => {
    setLoading(true);
    setFailure(null);
    try {
      const res = await meme3Api.listCandidates({ limit: 100 });
      setItems(res?.items ?? []);
    } catch (e: any) {
      setItems([]);
      setFailure(classifyFailure(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);

  const pick = (row: any): any => {
    // 兼容 {candidate:{...}} 与平铺两种返回
    return row?.candidate && typeof row.candidate === 'object' ? row.candidate : row;
  };

  const doAudit = async () => {
    setAuditing(true);
    setFailure(null);
    try {
      await meme3Api.auditLegacy();
    } catch (e: any) {
      setFailure(classifyFailure(e));
    } finally {
      setAuditing(false);
    }
  };

  return (
    <Card bordered={false} style={{ background: 'transparent', border: `1px solid ${COLOR.border}`, borderRadius: 12 }}>
      <Space style={{ justifyContent: 'space-between', width: '100%' }}>
        <Title level={4} style={{ color: COLOR.text, margin: 0 }}>
          <ExperimentOutlined /> 候选梗（{items.length}）
        </Title>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>刷新</Button>
          <Button onClick={doAudit} loading={auditing}>检查历史数据</Button>
        </Space>
      </Space>

      {loading ? (
        <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>
      ) : failure ? (
        <Alert
          style={{ marginTop: 12 }}
          type="error"
          showIcon
          message={failure.title}
          description={`${failure.reason}${failure.advice ? ` ${failure.advice}` : ''}`}
        />
      ) : items.length === 0 ? (
        <Empty description="暂无候选梗，请先到「上传分析」页识别市场内容" style={{ padding: 30 }} />
      ) : (
        <List
          itemLayout="horizontal"
          dataSource={items}
          renderItem={(row, idx) => {
            const c = pick(row);
            const id = c?.id ?? c?.candidate?.id;
            const mech = c?.mechanism_category ?? row?.mechanism_category ?? '';
            const conf = c?.confidence ?? c?.analysis_confidence ?? 0;
            const status = c?.status ?? 'candidate';
            const name = c?.name || `候选梗 #${idx + 1}`;
            return (
              <List.Item
                style={{ borderBottom: `1px solid ${COLOR.border}` }}
                actions={[
                  <Button key="view" size="small" icon={<EyeOutlined />}
                    onClick={() => navigate(`/meme3/meme/${id}`)}>详情</Button>,
                ]}
              >
                <List.Item.Meta
                  title={<Text style={{ color: COLOR.text }}>{name}</Text>}
                  description={
                    <Space wrap>
                      <Tag color="blue">{mechanismLabel(mech)}</Tag>
                      <Tag color={conf >= 0.7 ? 'green' : 'gold'}>{(conf ?? 0).toFixed(2)}</Tag>
                      <Tag>{status === 'candidate' ? '候选' : status}</Tag>
                      {row?.cluster?.formation_type && <Text type="secondary" style={{ color: COLOR.sub }}>{row.cluster.formation_type}</Text>}
                    </Space>
                  }
                />
              </List.Item>
            );
          }}
        />
      )}
    </Card>
  );
};

export default MemeCandidatesV3;
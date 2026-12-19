import React, { useEffect, useState } from 'react';
import { Card, Tag, Typography, Spin, Button, Empty, Alert } from 'antd';
import { ArrowLeftOutlined, ExperimentOutlined } from '@ant-design/icons';
import { useNavigate, useParams } from 'react-router-dom';
import { meme3Api, type CandidateView } from '../../api/meme3';
import { mechanismLabel } from './mechanics/mappings';
import MechanismExplainer from './MechanismExplainer';

const { Title, Text, Paragraph } = Typography;

const COLOR = { text: 'var(--ds-text-primary)', sub: 'var(--ds-text-secondary)', border: 'var(--ds-border)' };

/** 梗详情(V3)：原始材料 → 形成集群 → 机制假设 → 证据 → 认知结构 */
const MemeDetailV3: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [detail, setDetail] = useState<CandidateView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let alive = true;
    (async () => {
      if (!id) return;
      try {
        const res = await meme3Api.getCandidate(id);
        if (alive) setDetail(res);
      } catch (e: any) {
        if (alive) setError(e?.message || '加载失败：该候选可能已不存在');
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => { alive = false; };
  }, [id]);

  if (loading) {
    return <div style={{ textAlign: 'center', padding: 60 }}><Spin size="large" /></div>;
  }

  if (error || !detail) {
    return (
      <Card bordered={false} style={{ background: 'transparent' }}>
        <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/meme3')} style={{ marginBottom: 12 }}>
          返回梗库
        </Button>
        <Empty description={error || '未找到该梗'} />
      </Card>
    );
  }

  const cand = detail.candidate;
  const mech = cand.mechanism_category ?? '';
  const nodes = detail.nodes ?? [];
  const hyps = detail.hypotheses ?? [];
  const evidence = detail.evidence ?? [];
  const validatedId = detail.validated_hypothesis_id;
  const ks = detail.knowledge_state ?? {};

  return (
    <div style={{ padding: 16 }}>
      <div style={{ display: 'flex', gap: 8, marginBottom: 12, flexWrap: 'wrap' }}>
        <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/meme3')}>
          返回梗库
        </Button>
        <Button type="primary" onClick={() => navigate(
          cand.meme_id ? `/meme3/apply?meme=${encodeURIComponent(cand.meme_id)}` : '/meme3/apply')}>
          去作品应用{cand.meme_id ? '' : '（先确认成正式梗才能选）'}
        </Button>
      </div>

      <Card bordered={false} style={{ background: 'transparent', border: `1px solid ${COLOR.border}`, borderRadius: 12 }}>
        <Title level={4} style={{ color: COLOR.text, marginTop: 0 }}>
          <ExperimentOutlined /> {cand.name || '(未命名候选梗)'}
        </Title>
        <SpaceRow>
          <Tag color="blue">{mechanismLabel(mech) || '待判定'}</Tag>
          <Tag color={cand.confidence >= 0.7 ? 'green' : 'gold'}>置信度 {(cand.confidence ?? 0).toFixed(2)}</Tag>
          <Tag>{cand.status}</Tag>
        </SpaceRow>
        <Paragraph style={{ color: COLOR.sub, marginBottom: 4 }}>表层载体：{cand.surface_carrier || '—'}</Paragraph>
      </Card>

      {/* 原始材料 */}
      <Card title="① 原始材料（证据链）" size="small" style={{ marginTop: 12, background: 'transparent', borderColor: COLOR.border }}>
        {nodes.length === 0 && <Text type="secondary">无节点数据</Text>}
        {nodes.map((n, i) => (
          <div key={i} style={{ padding: '6px 0', borderBottom: i < nodes.length - 1 ? `1px solid ${COLOR.border}` : 'none' }}>
            <Text style={{ color: COLOR.text }}>#{n.seq + 1} {n.user_anon_id || `发言者${n.seq + 1}`}</Text>
            <div style={{ color: COLOR.sub, whiteSpace: 'pre-wrap' }}>{n.content}</div>
            {n.parent_seq !== null && n.parent_seq !== undefined && (
              <Tag style={{ marginTop: 4 }}>回复 #{Number(n.parent_seq) + 1}</Tag>
            )}
          </div>
        ))}
      </Card>

      {/* 机制假设 */}
      <Card title={`② 机制假设（${hyps.length}）`} size="small" style={{ marginTop: 12, background: 'transparent', borderColor: COLOR.border }}>
        {hyps.length === 0 && <Text type="secondary">暂无假设</Text>}
        {hyps.map((h, i) => (
          <div key={i} style={{ padding: '6px 0' }}>
            <SpaceRow>
              <Tag color={h.id === validatedId ? 'success' : 'default'}>
                {h.id === validatedId ? '✔ 通过验证' : (mechanismLabel(h.category) || h.category)}
              </Tag>
              <Text type="secondary" style={{ color: COLOR.sub }}>置信 {h.confidence?.toFixed?.(2) ?? h.confidence}</Text>
            </SpaceRow>
            <Text style={{ color: COLOR.text }}>{(h.description || h.likely_mechanism || '').toString()}</Text>
          </div>
        ))}
      </Card>

      {/* 机制视觉（唯一入口 MechanismExplainer，按后端机制单向分发） */}
      <MechanismExplainer detail={detail} />

      {/* 证据 */}
      <Card title={`③ 证据验证（${evidence.length}）`} size="small" style={{ marginTop: 12, background: 'transparent', borderColor: COLOR.border }}>
        {evidence.length === 0 && <Text type="secondary">未绑定证据</Text>}
        {evidence.map((ev, i) => (
          <div key={i} style={{ padding: '6px 0', borderBottom: i < evidence.length - 1 ? `1px solid ${COLOR.border}` : 'none' }}>
            <Text style={{ color: COLOR.text, whiteSpace: 'pre-wrap' }}>
              {ev.summary || ev.description || JSON.stringify(ev).slice(0, 200)}
            </Text>
            {ev.node_seq !== undefined && <Tag style={{ marginLeft: 6 }}>节点#{Number(ev.node_seq) + 1}</Tag>}
          </div>
        ))}
      </Card>

      {/* 认知结构 */}
      <Card title="④ 认知结构（谁知道什么 / 谁不知道 / 读者知道什么）" size="small" style={{ marginTop: 12, background: 'transparent', borderColor: COLOR.border }}>
        {ks.summary ? <Alert type="info" message={ks.summary} showIcon style={{ marginBottom: 8 }} /> : null}
        {Array.isArray(ks.public_shared) && ks.public_shared.length > 0 && (
          <div style={{ marginBottom: 6 }}>
            <Text type="secondary" style={{ color: COLOR.sub }}>公共认知对象：</Text>
            {ks.public_shared.map((p: any, i: number) => <Tag key={i} style={{ marginLeft: 4 }}>{p.object}</Tag>)}
          </div>
        )}
        {Array.isArray(ks.not_known) && ks.not_known.length > 0 && (
          <div style={{ marginBottom: 6 }}>
            <Text type="secondary" style={{ color: COLOR.sub }}>明确缺失该知识的角色：</Text>
            {ks.not_known.map((n: any, i: number) => <Tag key={i} color="orange">{n.actor}</Tag>)}
          </div>
        )}
        {Array.isArray(ks.asymmetries) && ks.asymmetries.length > 0 && (
          <Text type="secondary" style={{ color: COLOR.sub }}>知识不对称 {ks.asymmetries.length} 组</Text>
        )}
        {ks.dependencies?.length > 0 && (
          <Text type="secondary" style={{ color: COLOR.sub }}>认知依赖 {ks.dependencies.length} 条</Text>
        )}
      </Card>
    </div>
  );
};

const SpaceRow: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', marginBottom: 6 }}>{children}</div>
);

export default MemeDetailV3;
/**
 * IncubationZone — 孵化记录（追踪层）
 *
 * 说明（能力边界）：当前后端未提供「全局枚举全部应用方案/使用痕迹」的接口，
 * 落地正文回溯需按 plan_id 精准读取（作品应用页生成方案后会得到该 id）。
 * 本页据此提供：按方案 id 回看已落地正文片段（可跳回编辑器）、
 * 已确认梗资产入口，以及旧版本遗留待确认条目。
 */
import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Button, Card, Input, Space, Spin, Tag, Typography, Alert } from 'antd';
import { SearchOutlined, ArrowRightOutlined, ExperimentOutlined } from '@ant-design/icons';
import { meme3Api, type UsageTraceView } from '../../../api/meme3';
import { mechanismLabel } from '../mechanics/mappings';
import { classifyFailure } from '../failure';

const { Title, Paragraph, Text } = Typography;

const LandingLookup: React.FC = () => {
  const navigate = useNavigate();
  const [planId, setPlanId] = useState('');
  const [workId, setWorkId] = useState('');
  const [busy, setBusy] = useState(false);
  const [landings, setLandings] = useState<UsageTraceView[]>([]);
  const [error, setError] = useState('');
  const [failure, setFailure] = useState<ReturnType<typeof classifyFailure> | null>(null);

  const run = async () => {
    if (!planId.trim()) return;
    setBusy(true);
    setError('');
    setFailure(null);
    setLandings([]);
    try {
      const res = await meme3Api.planLandings(planId.trim(), workId.trim() || undefined);
      setLandings(Array.isArray(res?.landings) ? res.landings : []);
      if (!res?.landings?.length) setError('该方案尚未落地任何正文片段。');
    } catch (e: any) {
      setFailure(classifyFailure(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card bordered={false} style={{ background: 'transparent' }}>
      <Title level={5} style={{ margin: '0 0 4px' }}>落地正文回看</Title>
      <Paragraph className="mv3-dim" style={{ margin: '0 0 12px' }}>
        输入你在「作品应用」页生成方案后得到的 plan_id，回看该梗实际落进正文的片段，
        并可跳回对应章节编辑器。plan_id 由后端方案生成时返回。
      </Paragraph>
      <Space.Compact style={{ width: '100%' }}>
        <Input value={planId} onChange={(e) => setPlanId(e.target.value)} placeholder="plan_id…" onPressEnter={run} />
        <Input value={workId} onChange={(e) => setWorkId(e.target.value)} placeholder="作品 id（可选）" style={{ maxWidth: 180 }} />
        <Button type="primary" icon={<SearchOutlined />} loading={busy} onClick={run}>
          读取落地
        </Button>
      </Space.Compact>

      {busy && <div style={{ textAlign: 'center', padding: 24 }}><Spin /></div>}
      {failure && !busy && (
        <Alert
          style={{ marginTop: 12 }}
          type="error"
          showIcon
          message={failure.title}
          description={`${failure.reason}${failure.advice ? ` ${failure.advice}` : ''}`}
        />
      )}
      {error && !busy && <div className="mv3-hint-flag" style={{ marginTop: 12 }}>{error}</div>}

      {landings.length > 0 && (
        <div style={{ marginTop: 16, display: 'grid', gap: 10 }}>
          {landings.map((t) => (
            <div key={t.id} className="ds-surface mv3-card ds-radius-card" style={{ padding: 12 }}>
              <Space wrap style={{ marginBottom: 6 }}>
                <Tag>trace {t.id}</Tag>
                {t.chapter_id && <Tag color="cyan">{t.chapter_id}</Tag>}
                {t.plot_node_id && <Tag>大纲 {t.plot_node_id}</Tag>}
                {t.scene_id && <Tag>场景 {t.scene_id}</Tag>}
              </Space>
              <div className="mv3-dim" style={{ whiteSpace: 'pre-wrap', fontSize: 13 }}>{t.text_segment}</div>
              {t.chapter_id ? (
                <Button
                  size="small"
                  style={{ marginTop: 8 }}
                  icon={<ArrowRightOutlined />}
                  onClick={() => navigate(`/chapters/${t.chapter_id}`)}
                >
                  在编辑器中查看
                </Button>
              ) : null}
            </div>
          ))}
        </div>
      )}
    </Card>
  );
};

const LegacyPanel: React.FC = () => {
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const load = useCallback(async () => {
    try {
      const res = await meme3Api.legacyPending(100).catch(() => ({ items: [] as any[] }));
      setItems(Array.isArray(res?.items) ? res.items : []);
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  if (loading) return <div className="ds-panel" style={{ textAlign: 'center', padding: 24 }}><Spin /></div>;
  if (!items.length) return <div className="mv3-caption">无遗留待确认条目。</div>;
  return (
    <div style={{ display: 'grid', gap: 10 }}>
      {items.map((it: any, i: number) => (
        <div key={i} className="ds-surface mv3-card ds-radius-card" style={{ padding: 12 }}>
          <Text strong style={{ color: 'var(--ds-text-primary)' }}>{it?.name || it?.title || '遗留条目'}</Text>
          {it?.mechanism_category ? (
            <span className="mv3-dim" style={{ marginLeft: 8 }}>{mechanismLabel(it.mechanism_category)}</span>
          ) : null}
        </div>
      ))}
    </div>
  );
};

const IncubationZone: React.FC = () => {
  const navigate = useNavigate();
  const [assets, setAssets] = useState<any[]>([]);
  useEffect(() => {
    meme3Api.listMemes({ limit: 100 }).then((res) => setAssets(Array.isArray(res?.items) ? res.items : [])).catch(() => setAssets([]));
  }, []);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <LandingLookup />

      {assets.length > 0 && (
        <Card bordered={false} style={{ background: 'transparent' }} title={<span className="mv3-section-title">已确认梗资产（可作为新的应用入口）</span>}>
          <div className="mv3-chips">
            {assets.map((m: any) => (
              <button key={m.id} type="button" className="mv3-chip" onClick={() => navigate('/meme3/apply')}>
                {m.name || '未命名'} · {mechanismLabel(m?.mechanism_category)}
              </button>
            ))}
          </div>
        </Card>
      )}

      <Card bordered={false} style={{ background: 'transparent' }} title={<span className="mv3-section-title"><ExperimentOutlined /> 遗留待确认</span>}>
        <LegacyPanel />
      </Card>
    </div>
  );
};

export default IncubationZone;
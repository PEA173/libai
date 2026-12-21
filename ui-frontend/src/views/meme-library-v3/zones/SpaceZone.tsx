/**
 * SpaceZone — 梗空间（复用/分析层）
 *
 * 「梗详情决不再暴露内部字段」：此处列表/卡片只呈现结论性信息
 * （是什么机制、生命周期、是否能进入作品应用），
 * 需要看完整叙事（是什→为什么成立→怎么形成→哪些条件不能丢→怎么进小说→我的作品哪里能用）
 * 则进入候选详情页（/meme3/meme/:id）由 MechanismExplainer 六段呈现。
 * 已确认梗当前后端仅返回元信息，故提供「应用于作品」动作而非伪造详情字段。
 */
import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Button, Space, Spin, Tag, Typography } from 'antd';
import { EmptyState } from '../../../design-system/feedback';
import { RocketOutlined, ExperimentOutlined } from '@ant-design/icons';
import { meme3Api } from '../../../api/meme3';
import { mechanismLabel } from '../mechanics/mappings';
import { classifyFailure, type FailureInfo } from '../failure';

const { Paragraph } = Typography;

/** 生命周期只读中文（消费后端 lifecycle_v3 / status，不做统计） */
const LIFECYCLE_CN: Record<string, string> = {
  candidate: '候选',
  forming: '形成中',
  confirmed: '已确认',
  trending: '流行中',
  cooling: '降温期',
  longtail: '长尾',
  historical: '历史沉淀',
};

function lifecycleLabel(v: unknown): string {
  if (typeof v !== 'string') return '';
  return LIFECYCLE_CN[v] || v;
}

interface Asset {
  id: string;
  name: string;
  mechanismCategory?: string;
  surfaceCarrier?: string;
  lifecycle?: string;
  status: 'confirmed' | 'candidate';
  typeLabel: string;
  to?: string;
}

const SpaceZone: React.FC = () => {
  const navigate = useNavigate();
  const [assets, setAssets] = useState<Asset[]>([]);
  const [loading, setLoading] = useState(true);
  const [, setFailures] = useState<FailureInfo[]>([]);

  const load = useCallback(async () => {
    setLoading(true);
    setFailures([]);
    const errs: FailureInfo[] = [];
    const guard = <T,>(p: Promise<T>): Promise<T | { items: [] }> =>
      p.catch((e) => {
        errs.push(classifyFailure(e));
        return { items: [] };
      });
    try {
      const [memes, cands] = await Promise.all([
        guard(meme3Api.listMemes({ limit: 200 })),
        guard(meme3Api.listCandidates({ limit: 200 })),
      ]);
      const confirmed: Asset[] = (Array.isArray(memes?.items) ? memes.items : [])
        .map((m: any) => ({
          id: m?.id ?? '',
          name: m?.name || '未命名梗',
          mechanismCategory: m?.mechanism_category,
          surfaceCarrier: m?.surface_carrier,
          lifecycle: m?.lifecycle_v3 ?? m?.status,
          status: 'confirmed' as const,
          typeLabel: '正式梗',
          to: '/meme3/apply',
        }))
        .filter((a) => a.id);

      const candidates: Asset[] = (Array.isArray(cands?.items) ? cands.items : [])
        .map((row: any) => {
          const c = row?.candidate && typeof row.candidate === 'object' ? row.candidate : row;
          const id = c?.id ?? '';
          return {
            id,
            name: c?.name || '未命名候选梗',
            mechanismCategory: c?.mechanism_category,
            surfaceCarrier: c?.surface_carrier,
            lifecycle: c?.status,
            status: 'candidate' as const,
            typeLabel: '候选待确认',
            to: `/meme3/meme/${id}`,
          };
        })
        .filter((a) => a.id);
      setAssets([...confirmed, ...candidates]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  if (loading) {
    return <div className="ds-panel" style={{ display: 'flex', justifyContent: 'center', padding: 40 }}><Spin /></div>;
  }
  if (!assets.length) {
    return <div className="ds-panel" style={{ padding: '16px 24px' }}><EmptyState icon="library" title="梗空间暂无资产" description="先到「梗分析台」识别并确认梗。" /></div>;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div className="mv3-grid">
        {assets.map((a) => (
          <div key={a.id} className="ds-surface mv3-card ds-radius-card" style={{ padding: 16 }}>
            <Space style={{ width: '100%', justifyContent: 'space-between' }}>
              <strong style={{ color: 'var(--ds-text-primary)' }}>{a.name}</strong>
              <Tag color={a.status === 'confirmed' ? 'success' : 'gold'}>{a.typeLabel}</Tag>
            </Space>
            <div className="mv3-caption" style={{ marginTop: 2 }}>{mechanismLabel(a.mechanismCategory)}</div>
            {a.surfaceCarrier ? <div className="mv3-dim" style={{ marginTop: 6 }}>表层载体：{a.surfaceCarrier}</div> : null}
            {a.lifecycle ? <div className="mv3-dim">生命周期：{lifecycleLabel(a.lifecycle)}</div> : null}
            <div style={{ marginTop: 12 }}>
              {a.status === 'confirmed' ? (
                <Button size="small" type="primary" icon={<RocketOutlined />} onClick={() => navigate('/meme3/apply')}>
                  应用于作品
                </Button>
              ) : (
                <Button size="small" icon={<ExperimentOutlined />} onClick={() => a.to && navigate(a.to!)}>
                  查看完整叙事
                </Button>
              )}
            </div>
          </div>
        ))}
      </div>
      <Paragraph className="mv3-caption" style={{ margin: 0 }}>
        提示：正式梗当前后端仅返回元信息；候选梗可进入详情页，由机制解析器按「是什么 / 为什么成立 / 怎么形成 / 哪些条件不能丢 / 怎么进小说 / 我的作品哪里能用」六段呈现。
      </Paragraph>
    </div>
  );
};

export default SpaceZone;
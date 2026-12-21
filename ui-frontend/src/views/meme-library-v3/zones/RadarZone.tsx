/**
 * RadarZone — 梗雷达（发现层）
 *
 * 回答「现在有什么值得关注？」「这些现象为什么成立？」
 * 硬约束（规格 C / F）：市场信号/热度只消费后端已形成的聚合事实
 * （MemeFormationCluster.formation_type、证据绑定、确认状态等），
 * UI 只做只读呈现，绝不自行设定 user_count / variant_count / visibility 阈值。
 */
import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Spin, Alert } from 'antd';
import { EmptyState } from '../../../design-system/feedback';
import { meme3Api } from '../../../api/meme3';
import { mechanismLabel } from '../mechanics/mappings';
import RadarFocusCard from '../RadarFocusCard';
import { classifyFailure, type FailureInfo } from '../failure';

interface SectionSpec {
  key: string;
  title: string;
  note: string;
  empty: string;
}

const SECTIONS: SectionSpec[] = [
  {
    key: 'forming',
    title: '正在形成 / 待核对',
    note: '识别后但尚未确认成梗的现象；展示其后端给出的形成方式与证据状态。',
    empty: '暂无正在形成中的候选梗。可到「梗分析台」上传市场内容开始识别。',
  },
  {
    key: 'confirmed',
    title: '已确认可复用',
    note: '已通过证据验证并确认的正式梗，可直接进入应用。',
    empty: '暂无已确认的正式梗。',
  },
  {
    key: 'legacy',
    title: '遗留待确认',
    note: '旧版本被迁移进来、含义暂无法可靠判断的条目，需要人工确认或归档。',
    empty: '无遗留待确认条目。',
  },
];

interface FocusItem {
  id: string;
  name: string;
  mechanismCategory?: string;
  status: string;
  confidence?: number;
  whyWorthy?: string;
  evidenceLevel?: string | null;
  to?: string;
}

/** 形成方式的只读中文说明（仅消费 backend 返回的 formation_type，不计算热度） */
const FORMATION_CN: Record<string, string> = {
  single_utterance: '单句形成',
  multi_comment_co_create: '多评论共创',
  reply_chain: '回复链形成',
  multi_variant_aggregate: '多条变体聚合',
  cross_post_repeat: '跨帖子重复',
  cross_platform_repeat: '跨平台重复',
};

function fmtFormation(v: unknown): string {
  if (typeof v !== 'string') return '';
  return FORMATION_CN[v] || v;
}

const RadarZone: React.FC = () => {
  const navigate = useNavigate();
  const [items, setItems] = useState<Record<string, FocusItem[]>>({ forming: [], confirmed: [], legacy: [] });
  const [loading, setLoading] = useState(true);
  const [failures, setFailures] = useState<FailureInfo[]>([]);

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
      const [candRes, memeRes, pendRes] = await Promise.all([
        guard(meme3Api.listCandidates({ status: 'candidate', limit: 100 })),
        guard(meme3Api.listMemes({ limit: 100 })),
        guard(meme3Api.legacyPending(100)),
      ]);

      const forming: FocusItem[] = (Array.isArray(candRes?.items) ? candRes.items : [])
        .map((row: any) => {
          const cand = row?.candidate && typeof row.candidate === 'object' ? row.candidate : row;
          const id = cand?.id ?? row?.id ?? '';
          const cluster = row?.cluster ?? {};
          const formation = fmtFormation(cluster?.formation_type);
          const whyParts: string[] = [];
          if (formation) whyParts.push(`形成方式：${formation}`);
          if (typeof cand.confidence === 'number') whyParts.push(`置信度 ${cand.confidence.toFixed(2)}`);
          if (!whyParts.length) whyParts.push('已进入候选 / 形成中，等待核对确认。');
          return {
            id,
            name: cand?.name || '未命名候选梗',
            mechanismCategory: cand?.mechanism_category,
            status: '形成中',
            confidence: cand?.confidence,
            evidenceLevel: null,
            whyWorthy: whyParts.join(' · '),
            to: `/meme3/meme/${id}`,
          };
        })
        .filter((it: FocusItem) => it.id);

      const confirmed: FocusItem[] = (Array.isArray(memeRes?.items) ? memeRes.items : [])
        .map((m: any) => ({
          id: m?.id ?? '',
          name: m?.name || '未命名梗',
          mechanismCategory: m?.mechanism_category,
          status: '正式梗',
          whyWorthy: '已确认正式梗：可通过「作品应用」匹配当前作品并生成原创迁移方案。',
          evidenceLevel: m?.lifecycle_v3 ?? null,
          to: '/meme3/apply',
        }))
        .filter((it: FocusItem) => it.id);

      const legacy: FocusItem[] = (Array.isArray(pendRes?.items) ? pendRes.items : [])
        .map((row: any) => {
          const id = row?.candidate_id ?? row?.id ?? row?.meme_id ?? '';
          const name = row?.name || row?.title || '遗留待确认条目';
          return {
            id,
            name,
            mechanismCategory: row?.mechanism_category,
            status: '待确认',
            whyWorthy: '来自旧版本迁移，含义尚待人工核对；确认前不视为可复用梗。',
            evidenceLevel: null,
            to: id ? `/meme3/meme/${id}` : undefined,
          };
        })
        .filter((it: FocusItem) => it);
      setItems({ forming, confirmed, legacy });
      setFailures(errs);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  if (loading) {
    return (
      <div className="ds-panel" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', padding: 40 }}>
        <Spin size="large" />
        <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
          正在汇总事实数据…
        </div>
      </div>
    );
  }

  const total = items.forming.length + items.confirmed.length + items.legacy.length;
  if (total === 0) {
    return (
      <div className="ds-panel" style={{ padding: '16px 24px' }}>
        <EmptyState icon="trending" title="暂无值得关注的现象" description="先到「梗分析台」上传市场内容，识别出真正有认知机制的现象才会出现在雷达。" />
      </div>
    );
  }

  return (
    <div className="mv3-radar-root" style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      {failures.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {failures.map((f, i) => (
            <Alert
              key={i}
              type="error"
              showIcon
              message={f.title}
              description={`${f.reason}${f.advice ? ` ${f.advice}` : ''}`}
            />
          ))}
        </div>
      )}
      {SECTIONS.map((sec) => {
        const list = items[sec.key as keyof typeof items] ?? [];
        if (!list.length) return null;
        return (
          <section key={sec.key}>
            <h3 className="mv3-section-title">
              {sec.title}
              <span className="mv3-section-badge">{list.length}</span>
            </h3>
            <p className="mv3-caption" style={{ margin: '0 0 10px' }}>{sec.note}</p>
            <div className="mv3-grid">
              {list.map((it) => (
                <RadarFocusCard
                  key={`${sec.key}-${it.id}`}
                  name={it.name}
                  mechanismLabel={mechanismLabel(it.mechanismCategory)}
                  status={it.status}
                  confidence={it.confidence}
                  whyWorthy={it.whyWorthy}
                  evidenceLevel={it.evidenceLevel}
                  onClick={it.to ? () => navigate(it.to!) : undefined}
                />
              ))}
            </div>
          </section>
        );
      })}
    </div>
  );
};

export default RadarZone;
/**
 * FitDashboard — 四维匹配仪表盘（适配 / 机会 / 融合 / 创作价值）
 * 四维独立展示（硬规则 4），禁止合成一个总分。
 */
export interface WorkMatchLike {
  work_fit_score?: number;
  opportunity_score?: number;
  fusion_score?: number;
  creative_value_score?: number;
  opportunity_nodes?: Array<{ type?: string; title?: string }>;
  [key: string]: unknown;
}

interface FitDimension {
  key: 'work_fit' | 'opportunity' | 'fusion' | 'creative';
  label: string;
  value: number;
}

interface FitDashboardProps {
  match?: WorkMatchLike | null;
  /** 若后端字段名不同，可显式传入读好的四维 */
  dimensions?: FitDimension[] | null;
}

function num(v: unknown): number {
  return typeof v === 'number' && Number.isFinite(v) ? v : 0;
}

export function FitDashboard({ match, dimensions }: FitDashboardProps) {
  const dims: FitDimension[] =
    dimensions && dimensions.length > 0
      ? dimensions
      : [
          { key: 'work_fit', label: '作品适配', value: num(match?.work_fit_score) },
          { key: 'opportunity', label: '当前机会', value: num(match?.opportunity_score) },
          { key: 'fusion', label: '融合自然', value: num(match?.fusion_score) },
          { key: 'creative', label: '创作价值', value: num(match?.creative_value_score) },
        ];

  const nodes = Array.isArray(match?.opportunity_nodes) ? match!.opportunity_nodes! : [];

  return (
    <div className="ds-panel" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      {dims.map((d) => {
        const pct = Math.min(100, Math.max(0, Math.round(d.value * 100)));
        return (
          <div key={d.key} className="mv3-fit-item">
            <span className="mv3-fit-label">{d.label}</span>
            <div className="mv3-fit-track">
              <div className="mv3-fit-fill" style={{ width: `${pct}%` }} />
            </div>
            <span className="mv3-caption">{d.value.toFixed(2)}</span>
          </div>
        );
      })}
      {nodes.length > 0 && (
        <div className="mv3-caption" style={{ marginTop: 6 }}>
          落点：{nodes.map((n) => `${n.type ?? ''}:${n.title ?? ''}`).filter(Boolean).join('；')}
        </div>
      )}
    </div>
  );
}

export default FitDashboard;
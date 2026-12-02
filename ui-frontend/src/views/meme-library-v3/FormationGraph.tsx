/**
 * FormationGraph — 形成集群关系图（回复/扩展/变形连线）
 * 消费：MemeFormationCluster（formation_type / summary）+ FormationEdge
 */
function str(v: unknown): string {
  return v === null || v === undefined ? '' : String(v);
}

interface FormationGraphProps {
  cluster?: Record<string, unknown> | null;
}

const FORMATION_LABELS: Record<string, string> = {
  single_post: '单条内容',
  multi_comment_co_creation: '多评论共创',
  reply_chain: '回复链',
  multi_variant_aggregate: '多变体聚合',
  cross_post_repeat: '跨帖重复',
  cross_platform_repeat: '跨平台重复',
};

export function FormationGraph({ cluster }: FormationGraphProps) {
  const type = cluster ? str(cluster.formation_type) : '';
  const summary = cluster ? str(cluster.summary) : '';
  const edges = Array.isArray(cluster?.edges) ? (cluster.edges as unknown[]) : [];

  return (
    <div className="ds-panel" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {type ? (
        <div role="table" className="mv3-chips">
          <button type="button" className="mv3-chip mv3-chip-active">
            形成方式：{FORMATION_LABELS[type] || type}
          </button>
        </div>
      ) : (
        <p className="mv3-caption">暂无形成集群类型（formation_type）。</p>
      )}

      {summary ? <p className="mv3-dim">{summary}</p> : null}

      {edges.length > 0 ? (
        <div className="mv3-caption">
          形成连线 {edges.length} 条：
          {edges.map((e, i) => {
            const rec = e as Record<string, unknown>;
            return <span key={i} style={{ display: 'inline-block', marginRight: 8 }}>{str(rec.from)} → {str(rec.to)}（{str(rec.kind || rec.type)}）</span>;
          })}
        </div>
      ) : (
        <p className="mv3-caption">无显式 formation edge 数据；仅呈现形成类型作为聚合痕迹。</p>
      )}
    </div>
  );
}

export default FormationGraph;
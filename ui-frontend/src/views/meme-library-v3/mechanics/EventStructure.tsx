/**
 * EventStructure — 事件/动作结构：行为/情境演进出荒诞、乌龙或失衡
 * 消费：context_absurdity / self_own_goal / power_imbalance
 */
import { MECHANISM_LABELS } from './mappings';
import type { MechanismCategory } from './mappings';

interface EventStructureProps {
  category?: MechanismCategory | string;
  description?: string;
  counterfactual?: string;
  /** 原始节点（用作事件序列呈现） */
  nodes?: unknown[];
}

function str(v: unknown): string {
  return v === null || v === undefined ? '' : String(v);
}

export function EventStructure({ category, description, counterfactual, nodes }: EventStructureProps) {
  const cat = category as MechanismCategory;
  const items = Array.isArray(nodes)
    ? nodes.map((n) => {
        const rec = n as Record<string, unknown>;
        return {
          seq: str(rec.seq),
          content: str(rec.content),
          user: str(rec.user_anon_id),
        };
      }).filter((it) => it.content)
    : [];

  return (
    <div className="ds-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <p className="mv3-dim">
        <strong>{MECHANISM_LABELS[cat]}</strong>
        {description ? `：${description}` : '：事件/行为如何演进出荒诞、乌龙或失衡。'}
      </p>

      {items.length > 0 ? (
        <div className="mv3-timeline">
          {items.map((it, i) => (
            <div key={i} className="mv3-timeline-item">
              <span className="mv3-caption">#{Number(it.seq) + 1}{it.user ? ` · ${it.user}` : ''}</span>
              <div className="mv3-dim" style={{ whiteSpace: 'pre-wrap' }}>{it.content}</div>
            </div>
          ))}
        </div>
      ) : (
        <p className="mv3-caption">暂无原始事件序列数据，仅呈现机制类别。</p>
      )}

      {counterfactual ? <span className="mv3-caption"><strong>反事实：</strong>{counterfactual}</span> : null}
    </div>
  );
}

export default EventStructure;
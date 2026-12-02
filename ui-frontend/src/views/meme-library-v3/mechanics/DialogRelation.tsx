/**
 * DialogRelation — 对话关系：谁说了什么 → 谁接错/切错 → 歧义点
 * 消费：parapraxis / chunking_error（不含 semantic_ambiguity）
 */
import { MECHANISM_LABELS } from './mappings';
import type { MechanismCategory } from './mappings';

interface DialogRelationProps {
  category?: MechanismCategory | string;
  description?: string;
  counterfactual?: string;
  nodes?: unknown[];
}

function str(v: unknown): string {
  return v === null || v === undefined ? '' : String(v);
}

export function DialogRelation({ category, description, counterfactual, nodes }: DialogRelationProps) {
  const cat = category as MechanismCategory;
  const lines = Array.isArray(nodes)
    ? nodes.map((n) => {
        const rec = n as Record<string, unknown>;
        return {
          seq: str(rec.seq),
          content: str(rec.content),
          user: str(rec.user_anon_id),
          parent: rec.parent_seq === null || rec.parent_seq === undefined ? null : str(rec.parent_seq),
        };
      }).filter((it) => it.content)
    : [];

  return (
    <div className="ds-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <p className="mv3-dim">
        <strong>{MECHANISM_LABELS[cat]}</strong>
        {description ? `：${description}` : '：语言切分/口误造成的接错。'}
      </p>

      {lines.length > 0 ? (
        <div className="mv3-steps" style={{ flexDirection: 'column' }}>
          {lines.map((l, i) => (
            <div key={i} className="mv3-step">
              <span className="mv3-caption">
                #{Number(l.seq) + 1}{l.user ? ` · ${l.user}` : ''}
                {l.parent !== null ? ` → 回复 #${Number(l.parent) + 1}` : ''}
              </span>
              <div className="mv3-dim" style={{ whiteSpace: 'pre-wrap' }}>{l.content}</div>
            </div>
          ))}
        </div>
      ) : (
        <p className="mv3-caption">暂无对话节点数据。</p>
      )}

      {counterfactual ? <span className="mv3-caption"><strong>反事实：</strong>{counterfactual}</span> : null}
    </div>
  );
}

export default DialogRelation;
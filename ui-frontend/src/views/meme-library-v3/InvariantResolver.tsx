/**
 * InvariantResolver — 效果不变量（硬约束高亮 / 可变槽位弱化）→「哪些条件不能丢」
 */
export interface InvariantLike {
  condition?: string;
  category?: string;
  why_essential?: string;
  counterfactual?: string;
  is_hard?: boolean;
  [key: string]: unknown;
}

interface InvariantResolverProps {
  /** 效果不变量列表（EffectInvariant[]） */
  invariants?: unknown[] | null;
  /** 可变槽位（ApplicationPattern/ApplyPlan.replacement_slots） */
  slots?: unknown[] | null;
  /** 硬约束（字符串列表） */
  hardConstraints?: unknown[] | null;
}

function str(v: unknown): string {
  return v === null || v === undefined ? '' : String(v);
}

export function InvariantResolver({ invariants = [], slots = [], hardConstraints = [] }: InvariantResolverProps) {
  const invList = Array.isArray(invariants)
    ? invariants.map((v) => (v as InvariantLike)).filter((it) => it && typeof it === 'object')
    : [];
  const slotList = (Array.isArray(slots) ? slots : []).map((s) => str(s)).filter(Boolean);
  const hardList = (Array.isArray(hardConstraints) ? hardConstraints : []).map((h) => str(h)).filter(Boolean);

  const hasInvariants = invList.length > 0;
  const hasAny = hasInvariants || hardList.length > 0;

  if (!hasAny) {
    return <p className="mv3-caption">暂无效果不变量数据（invariants 为空）。</p>;
  }

  return (
    <div className="ds-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {invList.length > 0 ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {invList.map((inv, i) => {
            const isHard = inv.is_hard ?? hardList.includes(str(inv.condition)) ?? true;
            return (
              <div key={i} className={isHard ? 'mv3-invariant-hard' : 'mv3-invariant-soft'}>
                <div className="mv3-dim">
                  <strong>{isHard ? '绝不能动（硬约束）' : '可替换（非硬）'}</strong>
                  {inv.category ? <span className="mv3-caption"> · {str(inv.category)}</span> : null}
                </div>
                <div className="mv3-dim">{str(inv.condition)}</div>
                {(inv.why_essential || inv.counterfactual) && (
                  <div className="mv3-caption">{str(inv.why_essential || inv.counterfactual)}</div>
                )}
              </div>
            );
          })}
        </div>
      ) : (
        <div className="mv3-caption">硬约束：{hardList.join('；') || '—'}</div>
      )}

      {slotList.length > 0 && (
        <div>
          <div className="mv3-section-title" style={{ fontSize: 13 }}>可替换槽位（可以怎么变）</div>
          <div className="mv3-chips">
            {slotList.map((s, i) => (
              <button key={i} type="button" className="mv3-chip">{s}</button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export default InvariantResolver;
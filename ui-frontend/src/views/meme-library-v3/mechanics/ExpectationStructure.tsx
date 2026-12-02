/**
 * ExpectationStructure — 预期/反转：预期建立 → 预期打破 两段式
 * 消费：expectation_violation / reversal
 */
import { MECHANISM_LABELS } from './mappings';
import type { MechanismCategory } from './mappings';

interface ExpectationStructureProps {
  category?: MechanismCategory | string;
  /** 摘要/正面机制描述 */
  description?: string;
  counterfactual?: string;
  /** 机制假设列表（含 description） */
  hypotheses?: unknown[];
}

function str(v: unknown): string {
  if (v === null || v === undefined) return '';
  if (typeof v === 'string') return v;
  return '';
}

export function ExpectationStructure({ category, description, counterfactual, hypotheses }: ExpectationStructureProps) {
  const cat = category as MechanismCategory;
  const note = (hypotheses?.[0] as Record<string, unknown> | undefined)?.description;

  return (
    <div className="ds-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div className="mv3-steps">
        <div className="mv3-step mv3-step-done">
          <strong>预期建立</strong>
          <div className="mv3-caption">读者/受众在此之前形成的合理预期</div>
        </div>
        <div className="mv3-step mv3-step-active">
          <strong>预期打破</strong>
          <div className="mv3-caption">后端判定 {MECHANISM_LABELS[cat]}({cat})，与预期发生偏离</div>
        </div>
      </div>

      {Boolean(description || note) && <p className="mv3-dim">{str(description || note)}</p>}
      {!description && !note && (
        <p className="mv3-caption">暂无该机制的正面描述，仅呈现「预期建立 → 预期打破」两段式结构。</p>
      )}

      {counterfactual ? (
        <span className="mv3-caption"><strong>反事实：</strong>{counterfactual}</span>
      ) : null}
    </div>
  );
}

export default ExpectationStructure;
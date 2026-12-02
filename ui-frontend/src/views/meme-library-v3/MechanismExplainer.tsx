/**
 * MechanismExplainer — 机制解析分发器（规格 I.4，单向约束）
 *
 * 仅按后端机制结果（MechanismCategory + 验证证据）决定视觉组件：
 *   knowledge → KnowledgeStateGraph
 *   expectation → ExpectationStructure
 *   event → EventStructure
 *   dialog → DialogRelation
 *   semantic_ambiguity → 非梗，不渲染梗图、不计入可复用
 *   other / 未验证 → 不强制选图
 *
 * 作者可切换「结构化图 / 文字读法」，但不改变机制判定。
 */
import { useState } from 'react';
import { MECHANISM_LABELS, MECHANISM_TO_VISUAL, normalizeCategory, isSemanticAmbiguity } from './mechanics/mappings';
import type { CandidateView } from '../../api/meme3';
import KnowledgeStateGraph from './mechanics/KnowledgeStateGraph';
import ExpectationStructure from './mechanics/ExpectationStructure';
import EventStructure from './mechanics/EventStructure';
import DialogRelation from './mechanics/DialogRelation';

interface MechanismExplainerProps {
  detail?: CandidateView | null;
  /** 显式传入机制分类（未传则从 detail 读取） */
  category?: string | null;
}

export function MechanismExplainer({ detail, category }: MechanismExplainerProps) {
  const [mode, setMode] = useState<'visual' | 'text'>('visual');

  const cand = detail?.candidate as Record<string, unknown> | undefined;
  const rawCategory = category ?? (cand?.mechanism_category as string | undefined) ?? '';
  const cat = normalizeCategory(rawCategory);
  const validatedId = detail?.validated_hypothesis_id;

  // 反事实 + 描述优先取「已通过验证」的假设
  const hyps = Array.isArray(detail?.hypotheses) ? detail.hypotheses : [];
  const primaryHyp = hyps.find((h: any) => (h as Record<string, unknown>)?.id === validatedId) ?? hyps[0];
  const hypRec = primaryHyp as Record<string, unknown> | undefined;
  const counterfactual =
    (hypRec?.counterfactual as string | undefined) ||
    (hypRec?.removal_consequence as string | undefined) ||
    '';
  const description = (hypRec?.description as string | undefined) || (hypRec?.likely_mechanism as string | undefined) || '';

  const visual = MECHANISM_TO_VISUAL[cat];

  // 语义歧义 / 非梗：不渲染梗图、明示"更接近普通歧义"
  if (isSemanticAmbiguity(cat) || visual === 'none') {
    return (
      <div className="ds-panel" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        <span className="mv3-hint-flag">普通语义歧义（非梗）</span>
        <p className="mv3-dim">
          后端将 {MECHANISM_LABELS[cat]}（{cat}）识别为「更接近普通歧义的语义现象」，未形成可迁移的认知机制。
          故不绘制梗结构图，也不计入可复用机制。
        </p>
        {description ? <p className="mv3-caption">{description}</p> : null}
      </div>
    );
  }

  const switchBtns = (
    <div className="mv3-chips" style={{ marginBottom: 6 }}>
      <button type="button" className={`mv3-chip${mode === 'visual' ? ' mv3-chip-active' : ''}`} onClick={() => setMode('visual')}>
        结构化图
      </button>
      <button type="button" className={`mv3-chip${mode === 'text' ? ' mv3-chip-active' : ''}`} onClick={() => setMode('text')}>
        文字读法
      </button>
      <span className="mv3-caption">切换读法不影响后端机制判定（{MECHANISM_LABELS[cat]}）</span>
    </div>
  );

  if (mode === 'text') {
    return (
      <div className="ds-panel" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {switchBtns}
        <p className="mv3-dim"><strong>{MECHANISM_LABELS[cat]}</strong>：{description || '后端未返回正面描述'}</p>
        {counterfactual ? <span className="mv3-caption"><strong>反事实：</strong>{counterfactual}</span> : null}
      </div>
    );
  }

  return (
    <div>
      {switchBtns}
      {visual === 'knowledge' && (
        <KnowledgeStateGraph
          category={cat}
          knowledgeState={detail?.knowledge_state ?? null}
          counterfactual={counterfactual}
        />
      )}
      {visual === 'expectation' && (
        <ExpectationStructure
          category={cat}
          description={description}
          counterfactual={counterfactual}
          hypotheses={hyps}
        />
      )}
      {visual === 'event' && (
        <EventStructure
          category={cat}
          description={description}
          counterfactual={counterfactual}
          nodes={detail?.nodes ?? []}
        />
      )}
      {visual === 'dialog' && (
        <DialogRelation
          category={cat}
          description={description}
          counterfactual={counterfactual}
          nodes={detail?.nodes ?? []}
        />
      )}
    </div>
  );
}

export default MechanismExplainer;
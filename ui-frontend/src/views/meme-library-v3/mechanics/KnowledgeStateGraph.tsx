/**
 * KnowledgeStateGraph — 认知差梗专属：谁知道 / 谁不知道 / 读者知道什么 + 反差弧
 * 消费：public_knowledge_gap / role_knowledge_asymmetry / reader_preview_asym / knowledge_state_contrast
 *
 * 规格 I.1：表达五件事——原始多用户内容、谁知道什么、谁不知道（红缺口）、大众/读者掌握什么、反差来源。
 */
import { MECHANISM_LABELS } from './mappings';
import type { MechanismCategory } from './mappings';

export interface KnowledgeStateLike {
  entries?: Array<{ actor?: string; knowledge?: string; object?: string }>;
  not_known?: Array<{ actor?: string; knowledge?: string; object?: string }>;
  public_shared?: Array<{ object?: string }>;
  reader_expected?: Array<{ object?: string }>;
  asymmetries?: Array<{ subject?: string; object?: string; detail?: string }>;
  dependencies?: Array<Record<string, unknown>>;
  summary?: string;
}

interface KnowledgeStateGraphProps {
  category?: MechanismCategory | string;
  knowledgeState?: KnowledgeStateLike | Record<string, unknown> | null;
  /** 反差来源一句话（面向 UI 文案） */
  counterfactual?: string;
}

export function KnowledgeStateGraph({ category, knowledgeState, counterfactual }: KnowledgeStateGraphProps) {
  const ks: KnowledgeStateLike = (knowledgeState ?? {}) as KnowledgeStateLike;
  const cat = category as MechanismCategory;

  // 谁拥有哪些对象（默认无数据时给出占位结构，不制造假判定）
  const pubObjects = (ks.public_shared ?? [])
    .map((p) => p.object)
    .filter(Boolean) as string[];
  const readerObjects = (ks.reader_expected ?? [])
    .map((r) => r.object)
    .filter(Boolean) as string[];
  const knownEntries = ks.entries ?? [];
  const missing = ks.not_known ?? [];
  const asymmetric = ks.asymmetries ?? [];

  const subjects = Array.from(
    new Set([
      ...knownEntries.map((e) => e.actor || ''),
      ...missing.map((m) => m.actor || ''),
    ]),
  ).filter((s) => s && s.trim());

  const objects = Array.from(
    new Set([
      ...knownEntries.map((e) => e.knowledge || e.object || ''),
      ...missing.map((m) => m.knowledge || m.object || ''),
      ...pubObjects,
      ...readerObjects,
    ]),
  ).filter(Boolean);

  const isKnownBy = (subject: string, obj: string): boolean =>
    knownEntries.some((e) => (e.actor || '') === subject && (e.knowledge || e.object) === obj);
  const isMissingBy = (subject: string, obj: string): boolean =>
    missing.some((m) => (m.actor || '') === subject && (m.knowledge || m.object) === obj);

  const oneLiner =
    counterfactual ||
    (cat === 'public_knowledge_gap'
      ? '人人都知道 A，但角色 B 还不知道 A → 读者同时看见「众人知」与「B 不知」，产生认知反差。'
      : `对比认知落差：有些主体掌握了某知识，另一些尚未掌握，形成认知反差。`);

  const hasData = subjects.length > 0 && objects.length > 0;

  return (
    <div className="ds-panel" style={{ gap: 12, display: 'flex', flexDirection: 'column' }}>
      {ks.summary ? <p className="mv3-dim">{ks.summary}</p> : null}
      <p className="mv3-dim">
        <strong className="mv3-section-title" style={{ margin: 0 }}>{oneLiner}</strong>
      </p>

      {hasData ? (
        <table className="mv3-matrix">
          <thead>
            <tr>
              <th>认知主体</th>
              {objects.map((o, i) => (
                <th key={i}>{o}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {subjects.map((s, ri) => (
              <tr key={ri}>
                <td><strong>{s}</strong></td>
                {objects.map((obj, ci) => {
                  const pub = pubObjects.includes(obj);
                  const known = isKnownBy(s, obj);
                  const miss = isMissingBy(s, obj);
                  let cls = 'mv3-cell-known';
                  let label = '✓';
                  if (miss) { cls = 'mv3-cell-unknown'; label = '✕ 缺口'; }
                  else if (known) { cls = 'mv3-cell-known'; label = '✓ 已知'; }
                  else if (pub) { cls = 'mv3-cell-public'; label = '◯ 公共'; }
                  else { cls = 'mv3-cells'; label = '—'; }
                  return <td key={ci} className={cls}>{label}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="mv3-caption">
          尚无结构化认知数据（knowledge_state 为空）。仅当后端输出该主体×对象矩阵时才绘制反差弧。
        </p>
      )}

      {asymmetric.length > 0 && (
        <div className="mv3-dim">
          知识不对称 {asymmetric.length} 组：{asymmetric.map((a) => a.detail || `${a.subject} 缺 ${a.object}`).join('；')}
        </div>
      )}

      <span className="mv3-caption">
        机制标签：{MECHANISM_LABELS[cat] || '未判定'} · 对照组（大众/读者）用绿色/公共态，缺失用红色缺口。
      </span>
    </div>
  );
}

export default KnowledgeStateGraph;
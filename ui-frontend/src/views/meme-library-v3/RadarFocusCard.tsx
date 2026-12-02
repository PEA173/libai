/**
 * RadarFocusCard — 雷达焦点卡片（四级发现层之一）
 * 重点 = "为什么值得看"，而非热度分。不绑定裸 SourceBundle。
 */
interface RadarFocusCardProps {
  id?: string;
  /** 二层对象名 */
  name: string;
  mechanismLabel: string;
  status: string;
  confidence?: number;
  /** 「为什么值得看」文案（来自后端已返回字段：formation_type / variant_count 等，UI 只读不判） */
  whyWorthy?: string;
  /** 证据等级（仅标注，不单独触发信号） */
  evidenceLevel?: string | null;
  onClick?: () => void;
}

function fmtConf(v?: number): string {
  return typeof v === 'number' && Number.isFinite(v) ? `置信 ${v.toFixed(2)}` : '';
}

export function RadarFocusCard({
  name,
  mechanismLabel,
  status,
  confidence,
  whyWorthy,
  evidenceLevel,
  onClick,
}: RadarFocusCardProps) {
  return (
    <div className="ds-surface mv3-card ds-radius-card" style={{ padding: 16 }} onClick={onClick} role="button" tabIndex={0}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
        <strong style={{ color: 'var(--ds-text-primary)' }}>{name}</strong>
        <span className="mv3-section-badge">{status}</span>
      </div>
      {mechanismLabel ? <div className="mv3-caption" style={{ marginTop: 2 }}>{mechanismLabel}</div> : null}

      <div className="mv3-caption" style={{ marginTop: 10 }}>
        为什么值得看：
      </div>
      <div className="mv3-dim" style={{ marginTop: 2 }}>{whyWorthy || '已进入候选/形成中，等待核对确认。'}</div>

      <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
        {confidence !== undefined ? <span className="mv3-caption">{fmtConf(confidence)}</span> : null}
        {evidenceLevel ? <span className="mv3-caption">证据等级：{evidenceLevel}</span> : null}
      </div>
    </div>
  );
}

export default RadarFocusCard;
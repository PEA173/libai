/**
 * EvidenceTimeline — 原始证据时间线（含图片/父链）
 * 消费：SourceNode（原文 + 匿名作者 + parent 回复链 + image_url）
 */
import type { SourceNodeView } from '../../api/meme3';

interface EvidenceTimelineProps {
  nodes?: SourceNodeView[];
}

export function EvidenceTimeline({ nodes }: EvidenceTimelineProps) {
  const list = Array.isArray(nodes) ? nodes : [];
  if (list.length === 0) {
    return <p className="mv3-caption">无原始证据节点。</p>;
  }
  return (
    <div className="mv3-timeline">
      {list.map((n, i) => (
        <div key={i} className="mv3-timeline-item">
          <div className="mv3-caption">
            #{n.seq + 1} · {n.user_anon_id || `发言者${n.seq + 1}`}
            {n.parent_seq !== null && n.parent_seq !== undefined ? ` → 回复 #${Number(n.parent_seq) + 1}` : ''}
          </div>
          <div className="mv3-dim" style={{ whiteSpace: 'pre-wrap' }}>{n.content}</div>
          {n.image_url ? (
            <img
              src={n.image_url}
              alt="证据图"
              style={{ maxWidth: 220, maxHeight: 160, borderRadius: 8, marginTop: 6 }}
              loading="lazy"
            />
          ) : null}
        </div>
      ))}
    </div>
  );
}

export default EvidenceTimeline;
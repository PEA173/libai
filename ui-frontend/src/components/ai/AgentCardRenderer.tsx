/**
 * P0-5 卡片协议前端渲染面：choice/question/confirm/progress/result 内嵌卡。
 * 卡片状态以服务端 agent_cards 表为准，挂载/切会话拉取恢复；
 * 动作走 POST /ai/cards/{id}/actions（幂等键去重，过期明确报错）。
 * 默认内嵌消息流、非弹窗；已解决折叠为一行摘要。
 * 旧审查弹窗/工单轮询暂保留作高危预览路径，卡片路径验通后再下线。
 */
import { useCallback, useEffect, useState } from 'react';
import client from '@/api/client';

export interface AgentCard {
  card_id: string;
  task_id: string;
  session_id: string;
  type: 'choice' | 'question' | 'confirm' | 'progress' | 'result';
  status: 'pending' | 'resolved' | 'expired' | 'cancelled';
  payload: Record<string, any>;
  result: Record<string, any> | null;
  expires_at: string;
  created_at: string;
  updated_at: string;
}

const TYPE_LABEL: Record<AgentCard['type'], string> = {
  choice: '请选择',
  question: '提问',
  confirm: '待确认',
  progress: '任务进度',
  result: '结果',
};

function cardSummary(card: AgentCard): string {
  const r = card.result || {};
  if (card.status === 'expired') return '已过期';
  if (card.status === 'resolved') {
    if (card.type === 'confirm') {
      return r.denied ? '已拒绝，未执行'
        : r.executed ? '已批准并执行' : r.approved ? '已批准，执行未成功' : '已处理';
    }
    return String(r.action_id || '已处理');
  }
  return TYPE_LABEL[card.type];
}

export default function AgentCardRenderer({ sessionId }: { sessionId: string }) {
  const [cards, setCards] = useState<AgentCard[]>([]);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    if (!sessionId) return;
    try {
      const resp = await client.get<any, any>('/ai/cards', { params: { session_id: sessionId } });
      const list = resp?.cards ?? resp?.data?.cards ?? resp?.data?.data?.cards ?? [];
      if (Array.isArray(list)) setCards(list.slice(-5));
    } catch {
      // 后端暂不可用：不展示卡片区，不打扰对话
    }
  }, [sessionId]);

  useEffect(() => { void load(); }, [load]);
  // confirm 卡实时刷新：流内建卡/弹窗批准回写后同轮可见（低频轮询 + 回到前台重拉）
  useEffect(() => {
    if (!sessionId) return;
    const t = window.setInterval(() => { void load(); }, 4000);
    const onVis = () => { if (!document.hidden) void load(); };
    document.addEventListener('visibilitychange', onVis);
    window.addEventListener('focus', onVis);
    return () => {
      window.clearInterval(t);
      document.removeEventListener('visibilitychange', onVis);
      window.removeEventListener('focus', onVis);
    };
  }, [sessionId, load]);

  const act = useCallback(async (card: AgentCard, actionId: string) => {
    setError('');
    try {
      const resp = await client.post<any, any>(`/ai/cards/${card.card_id}/actions`, {
        action_id: actionId,
        idempotency_key: `${card.card_id}:${actionId}`,
        result: { action_id: actionId },
      });
      const out = resp?.ok !== undefined ? resp : (resp?.data ?? {});
      if (!out.ok) {
        setError(String(out.error || '操作失败'));
      }
      await load();
    } catch {
      setError('操作失败，请重试');
    }
  }, [load]);

  if (cards.length === 0) return null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, margin: '8px 0' }}>
      {cards.map((card) => (
        <div
          key={card.card_id}
          style={{
            border: '1px solid var(--ds-border)', borderRadius: 8,
            padding: '8px 10px', fontSize: 13,
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
            <span>{TYPE_LABEL[card.type]}</span>
            <span style={{ opacity: 0.65 }}>{cardSummary(card)}</span>
          </div>
          {card.type === 'confirm' && (
            <div style={{ opacity: 0.8, marginTop: 4 }}>
              {String(card.payload?.message || card.payload?.tool || '')}
              {card.payload?.arguments
                && Object.keys(card.payload.arguments).length > 0 && (
                <details style={{ marginTop: 4 }}>
                  <summary style={{ cursor: 'pointer' }}>参数预览</summary>
                  <pre style={{
                    whiteSpace: 'pre-wrap', wordBreak: 'break-all',
                    fontSize: 12, margin: '4px 0 0', maxHeight: 220, overflow: 'auto',
                  }}>
                    {JSON.stringify(card.payload.arguments, null, 2)}
                  </pre>
                </details>
              )}
            </div>
          )}
          {card.status === 'pending' && card.type === 'choice' && (
            <div style={{ display: 'flex', gap: 6, marginTop: 6, flexWrap: 'wrap' }}>
              {(Array.isArray(card.payload?.options) ? card.payload.options : []).map(
                (option: string) => (
                  <button key={option} type="button" onClick={() => void act(card, option)}>
                    {option}
                  </button>
                ),
              )}
            </div>
          )}
          {card.status === 'pending' && card.type === 'confirm' && (
            <div style={{ display: 'flex', gap: 6, marginTop: 6, alignItems: 'center' }}>
              <button
                type="button"
                onClick={() => window.dispatchEvent(new CustomEvent('agent-confirm-action', {
                  detail: {
                    tool: String(card.payload?.tool || ''),
                    arguments: card.payload?.arguments || {},
                    cardId: card.card_id,
                  },
                }))}
              >
                审查并批准
              </button>
              <span style={{ opacity: 0.65 }}>批准/拒绝结果会回写到这张卡。</span>
            </div>
          )}
        </div>
      ))}
      {error && <div style={{ color: 'var(--ds-error)', fontSize: 12 }}>{error}</div>}
    </div>
  );
}

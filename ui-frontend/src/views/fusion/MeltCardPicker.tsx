/**
 * MeltCardPicker — 从熔书库真选卡弹层
 *
 * 以前「从熔书库选卡」只是跳到熔书库列表页（假交互，选完还得自己回来）。
 * 现在就地弹层：搜/勾选素材卡 → 确认后直接进百书熔炉：
 *  - 无会话：以所选卡为初始资产新建方案；
 *  - 有会话：把所选卡作为资产加入当前方案。
 * 资产映射与后端 melt card_to_fusion 同口径（source_ref=melt:<id>）。
 */
import { useCallback, useEffect, useState } from 'react';
import { Button, Checkbox, Input, Modal, Spin, Tag, message } from 'antd';
import { SearchOutlined } from '@ant-design/icons';
import { meltApi, type MeltCard } from '@/api/melt';
import { useFusionStore } from '@/stores/useFusionStore';
import type { FusionAssetPayload, FusionAssetType } from '@/api/fusion';
import { EmptyState } from '@/design-system/feedback';

const TYPE_MAP: Record<string, FusionAssetType> = {
  writing_rule: 'writing_mechanism',
  character: 'protagonist_model',
  plot: 'plot_structure',
  opening: 'opening_hook',
  setting: 'world_rule',
  prop: 'other',
  scene: 'other',
};

export function meltCardToAsset(card: MeltCard): FusionAssetPayload {
  return {
    source_type: 'analysis',
    source_work_id: `melt:${card.id}`,
    source_work_title: card.source_title || '熔书库',
    asset_type: TYPE_MAP[card.type] || 'other',
    title: (card.title || '素材卡').slice(0, 120),
    content: card.content || '',
    source_excerpt: (card.description || '').slice(0, 300),
    source_ref: `melt:${card.id}`,
    selected: true,
  };
}

interface MeltCardPickerProps {
  open: boolean;
  onClose: () => void;
  /** 新建方案后回调（加入当前方案时不回调） */
  onCreated?: (sessionId: string) => void;
}

export default function MeltCardPicker({ open, onClose, onCreated }: MeltCardPickerProps) {
  const [cards, setCards] = useState<MeltCard[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [query, setQuery] = useState('');
  const [picked, setPicked] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const session = useFusionStore((s) => s.session);

  const load = useCallback(async (q: string) => {
    setLoading(true);
    setLoadError('');
    try {
      const res = await meltApi.listCards({ q: q.trim() || undefined, limit: 100 });
      setCards(res.data?.items ?? []);
      setTotal(res.data?.total ?? 0);
    } catch {
      setCards([]);
      setLoadError('素材卡没加载出来，检查后端后再试。');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      setPicked([]);
      setQuery('');
      void load('');
    }
  }, [open, load]);

  const toggle = (id: string) =>
    setPicked((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const confirm = async () => {
    const chosen = cards.filter((c) => picked.includes(c.id));
    if (chosen.length === 0 || submitting) return;
    setSubmitting(true);
    try {
      if (session) {
        let added = 0;
        for (const card of chosen) {
          const { asset } = await useFusionStore.getState().addAsset(meltCardToAsset(card));
          if (asset) added += 1;
        }
        message.success(`已加入 ${added} 张素材卡到当前方案`);
        onClose();
      } else {
        const created = await useFusionStore.getState().createSession(
          `熔书库·${chosen[0].title.slice(0, 40)}${chosen.length > 1 ? ` 等 ${chosen.length} 张卡` : ''}`,
          chosen.map(meltCardToAsset),
        );
        if (created) {
          message.success(`已用 ${chosen.length} 张素材卡新建方案`);
          onClose();
          onCreated?.(created.id);
        }
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      title="从熔书库选卡"
      open={open}
      onCancel={onClose}
      width={640}
      footer={[
        <Button key="cancel" onClick={onClose}>取消</Button>,
        <Button
          key="go"
          type="primary"
          loading={submitting}
          disabled={picked.length === 0}
          onClick={() => void confirm()}
        >
          {session ? `加入当前方案（${picked.length} 张）` : `用所选卡开始（${picked.length} 张）`}
        </Button>,
      ]}
    >
      <Input
        allowClear
        prefix={<SearchOutlined />}
        placeholder="搜素材卡标题 / 内容"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onPressEnter={() => void load(query)}
        style={{ marginBottom: 10 }}
      />
      <Spin spinning={loading}>
        {loadError ? (
          <EmptyState
            size="compact"
            icon="library"
            title={loadError}
            action={<Button size="small" onClick={() => void load(query)}>重试</Button>}
          />
        ) : cards.length === 0 && !loading ? (
          <EmptyState
            size="compact"
            icon="library"
            title={query.trim() ? '没有匹配的素材卡' : '熔书库还没有素材卡'}
            description={query.trim() ? undefined : '先去熔书库拆一本书，拆出的卡就能在这里选。'}
          />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 420, overflowY: 'auto' }}>
            {cards.map((card) => {
              const checked = picked.includes(card.id);
              return (
                <label
                  key={card.id}
                  style={{
                    display: 'flex', gap: 8, alignItems: 'flex-start', cursor: 'pointer',
                    padding: '8px 10px', borderRadius: 8,
                    border: `1px solid ${checked ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                    background: checked ? 'var(--ds-accent-soft)' : 'transparent',
                  }}
                >
                  <Checkbox checked={checked} onChange={() => toggle(card.id)} style={{ marginTop: 2 }} />
                  <span style={{ minWidth: 0, flex: 1 }}>
                    <span style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                      <strong style={{ fontSize: 13 }}>{card.title}</strong>
                      {card.category && <Tag style={{ margin: 0, fontSize: 11 }}>{card.category}</Tag>}
                      {card.source_title && (
                        <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>来源：{card.source_title}</span>
                      )}
                    </span>
                    {(card.description || card.content) && (
                      <span style={{
                        display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical',
                        overflow: 'hidden', fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 2,
                      }}>
                        {card.description || card.content}
                      </span>
                    )}
                  </span>
                </label>
              );
            })}
          </div>
        )}
      </Spin>
      {total > cards.length && (
        <div style={{ marginTop: 8, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
          共 {total} 张，这里先列 {cards.length} 张，用搜索缩小范围。
        </div>
      )}
    </Modal>
  );
}

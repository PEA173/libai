/**
 * 方法卡面板 — 「学习来源（原文）→ 方法卡 → 技能」这一段的操作台。
 *
 * 三条界面约束（都是这个项目已经付过学费的）：
 * 1. **烧钱之前先看一眼**：「预演」不花 token，报出这次要调几块、进模型多少字、
 *    已经烧过几块（重跑不重复付费）、被砍掉多少字。被砍掉的必须点名，不许只说"已处理"。
 * 2. **AI 提炼出来的一律 pending**，确认之前不许进技能库；卡片收起时点「确认」只负责展开，
 *    没看过证据不许裁决（与认知事件候选同一道门）。
 * 3. **证据查不到就挂黄牌**：卡上那句"原文"必须在所给片段里逐字找得到，找不到是模型编的。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  App, Alert, Button, Card, Empty, Input, Segmented, Select, Space, Spin, Tag, Typography,
} from 'antd';
import {
  CheckOutlined, CloseOutlined, FileMarkdownOutlined, FundOutlined,
  ReloadOutlined, ThunderboltOutlined,
} from '@ant-design/icons';

import { learningSourcesApi, type LearningSourceItem } from '@/api/learning';
import {
  methodCardsApi,
  type CardStatus,
  type CardSummary,
  type DistillEstimate,
  type MethodCard,
} from '@/api/learningMethods';

const { Text, Paragraph } = Typography;

const STATUS_LABEL: Record<CardStatus, string> = {
  pending: '待确认',
  confirmed: '已确认',
  rejected: '已驳回',
};
const STATUS_COLOR: Record<CardStatus, string> = {
  pending: 'gold',
  confirmed: 'green',
  rejected: 'default',
};

const clampOne = {
  display: '-webkit-box',
  WebkitLineClamp: 1,
  WebkitBoxOrient: 'vertical',
  overflow: 'hidden',
} as const;

const wan = (n: number) => (n >= 10000 ? `${(n / 10000).toFixed(1)} 万` : n.toLocaleString());

export default function MethodCards({ initialSourceId = null }: { initialSourceId?: number | null }) {
  const { message, modal } = App.useApp();

  const [sources, setSources] = useState<LearningSourceItem[]>([]);
  const [sourceId, setSourceId] = useState<number | null>(initialSourceId);
  const [maxChunks, setMaxChunks] = useState(4);
  const [estimate, setEstimate] = useState<DistillEstimate | null>(null);
  const [cards, setCards] = useState<MethodCard[]>([]);
  const [summary, setSummary] = useState<CardSummary | null>(null);
  const [statusFilter, setStatusFilter] = useState<'' | CardStatus>('');
  const [busy, setBusy] = useState<'' | 'estimate' | 'distill' | 'load'>('');
  const [error, setError] = useState('');
  // 列表这一件事单独记：卡片取失败时必须说"没拿到"，不能退化成"这篇还没有方法卡"
  const [listFailed, setListFailed] = useState(false);
  const [expanded, setExpanded] = useState<number[]>([]);
  const [rejectingId, setRejectingId] = useState<number | null>(null);
  const [rejectReason, setRejectReason] = useState('');

  const apiReason = (e: any): string => {
    const d = e?.response?.data;
    return d?.msg || d?.detail || d?.message || e?.message || '未知原因';
  };

  // ---------- 载入 ----------
  const loadAll = useCallback(async () => {
    if (!sourceId) { setCards([]); setSummary(null); return; }
    setBusy('load');
    try {
      const [list, sum] = await Promise.all([
        methodCardsApi.list({ sourceId, status: statusFilter, limit: 200 }),
        methodCardsApi.summary(sourceId),
      ]);
      setCards(list.items);
      setSummary(sum);
      setError('');
      setListFailed(false);
    } catch (e: any) {
      setCards([]);
      setListFailed(true);
      setError(`方法卡没取到：${apiReason(e)}`);
      console.warn('[MethodCards] 列表加载失败', apiReason(e));
    } finally {
      setBusy('');
    }
  }, [sourceId, statusFilter]);

  useEffect(() => {
    (async () => {
      try {
        const r = await learningSourcesApi.list({ limit: 300 });
        setSources(r.items);
        setSourceId((cur) => cur ?? (r.items[0]?.id ?? null));
      } catch (e: any) {
        setSources([]);
        setError(`学习来源列表没取到：${apiReason(e)}`);
      }
    })();
  }, []);

  useEffect(() => { void loadAll(); }, [loadAll]);

  useEffect(() => {
    if (!sourceId) { setEstimate(null); return; }
    (async () => {
      setBusy('estimate');
      try {
        setEstimate(await methodCardsApi.estimate(sourceId, maxChunks));
        setError('');
      } catch (e: any) {
        setEstimate(null);
        setError(`提炼预演没取到：${apiReason(e)}`);
      } finally {
        setBusy('');
      }
    })();
  }, [sourceId, maxChunks]);

  const sourceOptions = useMemo(
    () => sources.map((s) => ({
      value: s.id,
      label: `${s.title}（${wan(s.char_count)} 字）`,
    })),
    [sources],
  );

  // ---------- 动作 ----------
  const runEstimate = async () => {
    if (!sourceId) return;
    setBusy('estimate');
    try {
      setEstimate(await methodCardsApi.estimate(sourceId, maxChunks));
      setError('');
      message.success('预演完成（未调用模型，不产生费用）');
    } catch (e: any) {
      setError(`预演失败：${apiReason(e)}`);
    } finally {
      setBusy('');
    }
  };

  const doDistill = async () => {
    if (!sourceId) return;
    setBusy('distill');
    try {
      const out = await methodCardsApi.distill(sourceId, { maxChunks });
      const s = out.stats;
      const parts = [
        `调用 ${s.chunks_used} 块`,
        `新增 ${s.cards_new} 张待确认`,
        s.chunks_skipped_cost > 0 ? `跳过已烧过 ${s.chunks_skipped_cost} 块` : '',
        s.cards_deduped > 0 ? `去掉重名 ${s.cards_deduped} 张` : '',
        s.cards_unverified > 0 ? `证据查不到 ${s.cards_unverified} 张` : '',
        s.chunks_dropped > 0 ? `本次未处理 ${s.chunks_dropped} 块（${wan(out.dropped_chars)} 字）` : '',
        out.chunks_total > s.chunks_used + s.chunks_skipped_cost ? '还有剩余，可再跑一轮' : '',
      ].filter(Boolean);
      // 坏块 / 空手而归的块都单独摊开说：只报"调用 3 块、新增 0 张"等于让人去猜是模型没吐还是我读不懂
      if (s.chunks_failed > 0 || s.chunks_empty > 0) {
        modal.warning({
          title: `${s.chunks_failed} 块调用失败、${s.chunks_empty} 块没出可用卡`,
          width: 'min(620px, 92vw)',
          content: (
            <Space direction="vertical" size={6} style={{ width: '100%' }}>
              {s.chunks_failed > 0 && (
                <>
                  <Text strong>失败块与原因：</Text>
                  {(out.failed_reasons || []).map((r, i) => (
                    <Paragraph key={i} style={{ marginBottom: 0 }}><Text code>{r}</Text></Paragraph>
                  ))}
                </>
              )}
              {s.chunks_empty > 0 && (
                <>
                  <Text strong>回了但没卡的块（返回形状）：</Text>
                  {(out.empty_shapes || []).map((r, i) => (
                    <Paragraph key={i} style={{ marginBottom: 0 }}><Text code>{r}</Text></Paragraph>
                  ))}
                </>
              )}
              <Text type="secondary">
                已成功的块不会因为别块失败而丢掉；重跑只补坏掉的那几块（成本幂等）。
              </Text>
            </Space>
          ),
          okText: '知道了',
        });
      }
      if (s.cards_new === 0 && (s.chunks_failed > 0 || s.chunks_empty > 0)) {
        message.warning(`《${out.source_title}》这次没提炼出可用卡：${parts.join('，')}`);
      } else if (s.cards_new > 0 && !out.persisted) {
        message.warning(`《${out.source_title}》提炼出 ${s.cards_new} 张卡但没落库，请重试`);
      } else {
        message.success(`《${out.source_title}》${parts.join('，')}`);
      }
      await Promise.all([loadAll(), runEstimate()]);
    } catch (e: any) {
      setError(`提炼失败：${apiReason(e)}`);
      console.warn('[MethodCards] 提炼失败', apiReason(e));
    } finally {
      setBusy('');
    }
  };

  /** 烧钱动作一律先确认，并把"这次真正会花掉多少"写在按钮前面 */
  const confirmDistill = () => {
    if (!sourceId) return;
    const est = estimate;
    modal.confirm({
      title: `开始提炼《${est?.source_title ?? ''}》？`,
      width: 520,
      content: (
        <Space direction="vertical" size={6} style={{ width: '100%' }}>
          {est ? (
            <>
              <Text>本次调用模型：<Text strong>{est.chunks_to_call}</Text> 次（每块一次）</Text>
              <Text>进模型的原文：<Text strong>{wan(est.fed_chars)}</Text> 字</Text>
              <Text>已烧过可跳过：<Text strong>{est.chunks_already_done}</Text> 块</Text>
              <Text>
                全篇 {est.chunks_total} 块，本次只处理前 {est.chunks_planned} 块，
                未处理 {est.chunks_dropped} 块 / {wan(est.dropped_chars)} 字
              </Text>
              <Text type="secondary">
                每块最多 {est.cards_per_chunk_cap} 张卡；结果一律先落「待确认」，
                要人工确认才会进技能库。（提示词版本 {est.prompt_version}）
              </Text>
              {est.author_rejections > 0 && (
                <Text type="warning">
                  这次会带上你驳回过的 {est.author_rejections} 条形状作为反例；
                  {est.reburn_due_to_feedback
                    ? '因为你驳回过，之前烧过的块会重新学一遍（这是反馈真正生效的代价）。'
                    : '反例已进提示词，已烧过的块不重复付费。'}
                </Text>
              )}
            </>
          ) : (
            <Text>预演还没取到，将按默认 {maxChunks} 块调用模型。</Text>
          )}
        </Space>
      ),
      okText: est && est.chunks_to_call === 0 ? '只重看结果（不调模型）' : '开始提炼',
      cancelText: '先不烧',
      onOk: () => doDistill(),
    });
  };

  const expand = (id: number) => setExpanded((prev) => (prev.includes(id) ? prev : [...prev, id]));

  const doResolve = async (card: MethodCard, decision: 'confirmed' | 'rejected', reason = '') => {
    // 未展开就先展开：没看过原文证据的确认不算确认
    if (!expanded.includes(card.id)) { expand(card.id); return; }
    try {
      const out = await methodCardsApi.resolve(card.id, decision, reason);
      if (!out?.id) throw new Error('后端没回裁决结果');
      message.success(decision === 'confirmed' ? `「${card.title}」已确认` : `「${card.title}」已驳回`);
      if (decision === 'rejected') { setRejectingId(null); setRejectReason(''); }
      await loadAll();
    } catch (e: any) {
      setError(`裁决没写进去：${apiReason(e)}`);
      console.warn('[MethodCards] 裁决失败', apiReason(e));
    }
  };

  const doPromote = async (card: MethodCard) => {
    try {
      const out = await methodCardsApi.promote(card.id);
      if (!out?.skill_name) throw new Error('后端没回技能名，登记未确认');
      message.success(`已登记为技能 ${out.skill_name}`);
      await loadAll();
    } catch (e: any) {
      setError(`登记为技能失败：${apiReason(e)}`);
      console.warn('[MethodCards] 技能登记失败', apiReason(e));
    }
  };

  const allExpanded = cards.length > 0 && expanded.length === cards.length;

  // ---------- 渲染 ----------
  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Alert
        type="info"
        showIcon
        title="方法卡：把原文里的方法拆成可以直接拿去检查作品的卡片"
        description="学的是方法而不是结论。卡片一律先落「待确认」，作者核过原文才登记成技能；每张卡都带逐字原文证据，查不到的会挂黄牌。"
      />

      {/* 选择来源 + 每轮块数 + 动作 */}
      <Card size="small">
        <Space direction="vertical" size={8} style={{ width: '100%' }}>
          <Space wrap>
            <Text>学习来源</Text>
            <Select
              style={{ minWidth: 260 }}
              value={sourceId ?? undefined}
              options={sourceOptions}
              placeholder={sources.length === 0 ? '还没有来源，先去「方法来源」导入' : '选择要提炼的来源'}
              onChange={(v) => { setSourceId(v); setExpanded([]); }}
              notFoundContent="先去「方法来源」导入原文"
            />
            <Text>每轮块数</Text>
            <Select
              style={{ width: 110 }}
              value={maxChunks}
              onChange={setMaxChunks}
              options={[2, 4, 6, 8, 12].map((n) => ({ value: n, label: `${n} 块` }))}
            />
            <Button icon={<FundOutlined />} loading={busy === 'estimate'} onClick={runEstimate}>
              预演（免费）
            </Button>
            <Button
              type="primary"
              icon={<ThunderboltOutlined />}
              loading={busy === 'distill'}
              disabled={!sourceId}
              onClick={confirmDistill}
            >
              开始提炼
            </Button>
            <Button icon={<ReloadOutlined />} loading={busy === 'load'} onClick={() => void loadAll()}>
              刷新
            </Button>
          </Space>

          {estimate && (
            <Space wrap size={4}>
              <Tag>全篇 {estimate.chunks_total} 块</Tag>
              <Tag color={estimate.chunks_to_call === 0 ? 'default' : 'volcano'}>
                本次真调用 {estimate.chunks_to_call} 次
              </Tag>
              <Tag>已烧过 {estimate.chunks_already_done} 块</Tag>
              <Tag>进模型 {wan(estimate.fed_chars)} 字</Tag>
              {estimate.chunks_dropped > 0 && (
                <Tag color="orange">未处理 {estimate.chunks_dropped} 块 / {wan(estimate.dropped_chars)} 字</Tag>
              )}
              {estimate.author_rejections > 0 && (
                <Tag color="purple">
                  你的 {estimate.author_rejections} 条驳回已进提示词
                  {estimate.reburn_due_to_feedback ? '，本轮会重学已烧过的块' : ''}
                </Tag>
              )}
            </Space>
          )}
        </Space>
      </Card>

      {error && (
        <Alert
          type="error"
          showIcon
          title="这一屏的数据不可信"
          description={error}
          action={<Button size="small" onClick={() => void loadAll()}>重试</Button>}
        />
      )}

      {/* 盘点：只报真正生效的量 */}
      {summary && (
        <Card size="small">
          <Space wrap>
            <Text strong>待确认 {summary.pending}</Text>
            <Text>已确认 {summary.confirmed}</Text>
            <Text type="secondary">已驳回 {summary.rejected}</Text>
            {summary.evidence_unverified > 0 && (
              <Tag color="warning">证据查不到 {summary.evidence_unverified}</Tag>
            )}
            <Tag color={summary.promoted_to_skill > 0 ? 'green' : 'default'}>
              已登记成技能 {summary.promoted_to_skill}
            </Tag>
            {/* 认了却从没进过模型 = 这条链白接了，必须单独摆出来 */}
            <Tag color={summary.never_used > 0 ? 'warning' : 'default'}>
              确认过但从未带上 {summary.never_used}
            </Tag>
            <Text type="secondary">累计带进对话 {summary.total_uses} 次</Text>
            {summary.author_rejections > 0 && (
              <Text type="secondary">你的驳回 {summary.author_rejections} 条正在影响下一轮提炼</Text>
            )}
          </Space>
        </Card>
      )}

      <Card
        size="small"
        title={
          <Space>
            <Segmented
              value={statusFilter || 'all'}
              onChange={(v) => setStatusFilter(v === 'all' ? '' : (v as CardStatus))}
              options={[
                { value: 'all', label: '全部' },
                { value: 'pending', label: `待确认${summary ? ` ${summary.pending}` : ''}` },
                { value: 'confirmed', label: `已确认${summary ? ` ${summary.confirmed}` : ''}` },
                { value: 'rejected', label: `已驳回${summary ? ` ${summary.rejected}` : ''}` },
              ]}
            />
            {cards.length > 1 && (
              <Button
                size="small"
                type="link"
                onClick={() => setExpanded(allExpanded ? [] : cards.map((c) => c.id))}
              >
                {allExpanded ? '全部收起' : '全部展开'}
              </Button>
            )}
          </Space>
        }
      >
        {busy === 'load' ? (
          <div style={{ textAlign: 'center', padding: 32 }}><Spin /></div>
        ) : cards.length === 0 ? (
          listFailed ? (
            // 拿不到 ≠ 没有：这句要是写成"这篇还没有方法卡"，就是把一次查询失败说成了空库
            <Text type="secondary">卡片列表这次没拿到，原因见上方红条；先重试，别按"没有"处理</Text>
          ) : (
            <Empty
              description={
                sourceId
                  ? '这篇还没有方法卡——点「预演」看要烧几块，再点「开始提炼」'
                  : '先选一篇学习来源（没有的话去「方法来源」导入原文）'
              }
            />
          )
        ) : (
          <Space direction="vertical" size="small" style={{ width: '100%' }}>
            {cards.map((c) => {
              const open = expanded.includes(c.id);
              return (
                <Card key={c.id} size="small" style={{ background: 'var(--ds-surface-secondary)' }}>
                  <Space direction="vertical" size={6} style={{ width: '100%' }}>
                    <Space wrap size={4} style={{ width: '100%' }}>
                      <Text strong>{c.title}</Text>
                      <Tag color={STATUS_COLOR[c.status] || 'default'}>{STATUS_LABEL[c.status] || c.status}</Tag>
                      {c.evidence_verified === 0 && <Tag color="warning">原文里找不到这句</Tag>}
                      {c.skill_name && <Tag color="green">已入技能 {c.skill_name}</Tag>}
                      {c.status === 'confirmed' && (
                        c.usage_count > 0
                          ? <Tag color="blue">带进对话 {c.usage_count} 次</Tag>
                          : <Tag>还没带上过</Tag>
                      )}
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        来自「{c.source_title}」第 {c.chunk_index} 块
                      </Text>
                    </Space>

                    {/* 收起态只给这一句；展开才看得到证据与可执行动作 */}
                    <div style={open ? undefined : clampOne}>
                      <Text type="secondary">{c.novel_translation || '（模型没给小说转译）'}</Text>
                    </div>

                    {open && (
                      <Space direction="vertical" size={4} style={{ width: '100%' }}>
                        <Field label="原始主题" value={c.origin_theme} />
                        <Field label="适用位置" value={c.apply_scope || '（未标注）'} />
                        <Field label="拿它检查什么" value={c.check_prompt} />
                        <Field label="训练题" value={c.training_question} quote />
                        <Field label="创作行动" value={c.creation_action} />
                        <Field label="原文证据" value={c.evidence_quote} quote />
                        {c.status === 'rejected' && c.reject_reason && (
                          <Field label="驳回理由" value={c.reject_reason} />
                        )}
                      </Space>
                    )}

                    <Space wrap>
                      {!open && <Text type="secondary" style={{ fontSize: 12 }}>展开后才能裁决</Text>}
                      {c.status !== 'confirmed' && (
                        <Button
                          size="small"
                          type={open ? 'primary' : 'default'}
                          icon={<CheckOutlined />}
                          onClick={() => void doResolve(c, 'confirmed')}
                        >
                          {open ? '确认这张' : '展开再确认'}
                        </Button>
                      )}
                      {c.status !== 'rejected' && (
                        <Button
                          size="small"
                          danger
                          icon={<CloseOutlined />}
                          onClick={() => {
                            if (!open) { expand(c.id); return; }
                            setRejectingId(c.id);
                            setRejectReason('');
                          }}
                        >
                          驳回
                        </Button>
                      )}
                      {c.status === 'confirmed' && !c.skill_name && (
                        <Button
                          size="small"
                          icon={<FileMarkdownOutlined />}
                          onClick={() => void doPromote(c)}
                        >
                          登记为技能
                        </Button>
                      )}
                    </Space>

                    {rejectingId === c.id && (
                      <Space.Compact style={{ width: '100%' }}>
                        <Input
                          placeholder="为什么不算方法（会写进卡片，防止过两周忘了当初为什么驳）"
                          value={rejectReason}
                          onChange={(e) => setRejectReason(e.target.value)}
                          maxLength={300}
                        />
                        <Button
                          danger
                          onClick={() => void doResolve(c, 'rejected', rejectReason.trim() || '作者未填理由')}
                        >
                          提交驳回
                        </Button>
                      </Space.Compact>
                    )}
                  </Space>
                </Card>
              );
            })}
          </Space>
        )}
      </Card>
    </Space>
  );
}

function Field({ label, value, quote = false }: { label: string; value: string; quote?: boolean }) {
  if (!value) return null;
  return (
    <div>
      <Text type="secondary" style={{ fontSize: 12 }}>{label}</Text>
      {quote ? (
        <Paragraph style={{ marginBottom: 0, paddingLeft: 8, borderLeft: '2px solid var(--ds-primary)' }}>
          {value}
        </Paragraph>
      ) : (
        <div><Text>{value}</Text></div>
      )}
    </div>
  );
}

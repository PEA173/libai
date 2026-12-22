/**
 * Aris P2 · 长篇故事状态账（设置页）
 *
 * 按作品（scope novel:<id>）查看实体库、章节时点状态、时间/知情/
 * 伏笔/资源四账与待确认变更。亮色对齐 MemoryCenterSection：antd
 * 默认亮色 + var(--ds-text-primary)。账本只存结构化事实与来源引用，
 * 不存正文；高风险变更在此确认/拒绝后才入账。
 */
import { pinyinFilterOption } from '@/utils/pinyinSearch';
import { useCallback, useEffect, useState } from 'react';
import {
  Alert, Button, Card, InputNumber, Segmented, Select,
  Space, Spin, Tag, Typography, message,
} from 'antd';
import {
  storyLedgerApi,
  type Foreshadow,
  type KnowledgeLedger,
  type PendingChange,
  type StoryEntity,
  type StoryEvent,
  type StoryOverview,
  type StoryResource,
  type StoryState,
} from '@/api/storyLedger';
import { useNovelStore } from '@/stores/useNovelStore';
import { EmptyState } from '@/design-system/feedback';

const { Text, Paragraph } = Typography;

const TYPE_LABEL: Record<string, string> = {
  character: '人物', faction: '势力', place: '地点', item: '物品',
  technique: '功法', rule: '规则', organization: '组织', race: '种族',
};
const ALIAS_LABEL: Record<string, string> = {
  alias: '别名', title: '称号', former_name: '旧名',
};
const RESOURCE_LABEL: Record<string, string> = {
  realm: '境界', lifespan: '寿命', money: '钱财', pills: '丹药',
  troops: '兵力', territory: '领地', cooldown: '冷却', cost: '代价', other: '其他',
};
const FORESHADOW_LABEL: Record<string, string> = {
  open: '已埋设', advanced: '推进中', paid: '已回收', abandoned: '已弃',
};

type Tab = 'entities' | 'timeline' | 'knowledge' | 'foreshadows' | 'resources' | 'pending';

function fmtValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'boolean') return value ? '是' : '否';
  return typeof value === 'object' ? JSON.stringify(value) : String(value);
}

export default function StoryLedgerSection() {
  const novels = useNovelStore((st) => st.novels);
  const currentNovel = useNovelStore((st) => st.currentNovel);
  const loadNovels = useNovelStore((st) => st.loadNovels);
  const [pickedNovelId, setPickedNovelId] = useState('');
  /* 批4A：默认跟随当前作品（切书自动跟），手动选了别的书才固定看那本；
     选回当前作品即恢复跟随。不再要求用户先选范围。 */
  const followingCurrent = !pickedNovelId || pickedNovelId === String(currentNovel?.id ?? '');
  const novelId = followingCurrent
    ? String(currentNovel?.id ?? (novels[0]?.id ?? ''))
    : pickedNovelId;
  const setNovelId = (v: string) => setPickedNovelId(v === String(currentNovel?.id ?? '') ? '' : v);
  useEffect(() => {
    if (novels.length === 0) void loadNovels();
  }, [novels.length, loadNovels]);
  const [chapter, setChapter] = useState(1);
  const [tab, setTab] = useState<Tab>('entities');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [overview, setOverview] = useState<StoryOverview | null>(null);
  const [entities, setEntities] = useState<StoryEntity[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [state, setState] = useState<StoryState | null>(null);
  const [events, setEvents] = useState<StoryEvent[]>([]);
  const [order, setOrder] = useState<'chapter' | 'story_time' | 'write'>('chapter');
  const [knowledge, setKnowledge] = useState<KnowledgeLedger | null>(null);
  const [foreshadows, setForeshadows] = useState<Foreshadow[]>([]);
  const [resources, setResources] = useState<StoryResource[]>([]);
  const [pending, setPending] = useState<PendingChange[]>([]);
  const [busy, setBusy] = useState('');

  const scopeKey = novelId.trim() ? `novel:${novelId.trim()}` : '';

  const load = useCallback(async () => {
    if (!scopeKey) return;
    setLoading(true);
    setError('');
    try {
      const [ov, ents, tl, know, fore, res, pend] = await Promise.all([
        storyLedgerApi.overview(scopeKey),
        storyLedgerApi.entities(scopeKey),
        storyLedgerApi.timeline(scopeKey, order),
        storyLedgerApi.knowledge(scopeKey, chapter),
        storyLedgerApi.foreshadows(scopeKey, chapter),
        storyLedgerApi.resources(scopeKey, chapter),
        storyLedgerApi.pendingChanges(scopeKey),
      ]);
      setOverview(ov);
      setEntities(ents.entities || []);
      setEvents(tl.events || []);
      setKnowledge(know);
      setForeshadows(fore.foreshadows || []);
      setResources(res.resources || []);
      setPending(pend.pending || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : '故事状态账加载失败');
    } finally {
      setLoading(false);
    }
  }, [scopeKey, chapter, order]);

  useEffect(() => {
    void load();
  }, [load]);

  const loadState = useCallback(async (entityId: string) => {
    if (!scopeKey || !entityId) return;
    try {
      setState(await storyLedgerApi.stateAt(entityId, scopeKey, chapter));
    } catch (e) {
      message.error(e instanceof Error ? e.message : '时点状态加载失败');
    }
  }, [scopeKey, chapter]);

  useEffect(() => {
    if (selectedId) void loadState(selectedId);
  }, [selectedId, loadState]);

  const decide = async (item: PendingChange, approve: boolean) => {
    setBusy(item.id);
    try {
      await storyLedgerApi.decidePending(item.id, approve);
      message.success(approve ? '变更已确认入账' : '变更已拒绝，账本不变');
      await load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '操作失败');
    } finally {
      setBusy('');
    }
  };

  const entityName = (id: string) =>
    entities.find((e) => e.id === id)?.name || id;

  return (
    <div>
      <Space wrap style={{ marginBottom: 12 }}>
        <Select
          placeholder="选择作品"
          value={novelId || undefined}
          onChange={(v) => setNovelId(v)}
          style={{ width: 240 }}
          showSearch
          filterOption={pinyinFilterOption}
          options={novels.map((n) => ({ value: String(n.id), label: n.title || '未命名作品' }))}
          aria-label="选择作品"
        />
        {followingCurrent && currentNovel ? (
          <Text type="secondary" style={{ fontSize: 12 }}>已跟随当前作品，切书自动跟</Text>
        ) : null}
        <span>时点章节</span>
        <InputNumber
          min={1}
          value={chapter}
          onChange={(v) => setChapter(Number(v) || 1)}
          style={{ width: 100 }}
        />
        {overview && (overview.entities || overview.facts || overview.events || overview.foreshadows_open || overview.pending_changes) ? (
          <Space wrap>
            {overview.entities ? <Tag>实体 {overview.entities}</Tag> : null}
            {overview.facts ? <Tag>事实 {overview.facts}</Tag> : null}
            {overview.events ? <Tag>事件 {overview.events}</Tag> : null}
            {overview.foreshadows_open ? (
              <Tag color="blue">未回收伏笔 {overview.foreshadows_open}</Tag>
            ) : null}
            {overview.pending_changes ? (
              <Tag color="orange">待确认 {overview.pending_changes}</Tag>
            ) : null}
            {overview.stale_facts ? (
              <Tag color="red">设定变更待复核 {overview.stale_facts}</Tag>
            ) : null}
          </Space>
        ) : null}
      </Space>
      {error ? <Alert type="warning" showIcon message={error} style={{ marginBottom: 12 }} /> : null}
      {!scopeKey ? (
        <EmptyState icon="book-marked" title="先选择一部作品" description="选择后查看该作品的故事状态账。" size="compact" />
      ) : loading ? (
        <div style={{ padding: 32, textAlign: 'center' }}>
          <Spin /> <Text type="secondary">正在读取状态账…</Text>
        </div>
      ) : (
        overview && !overview.entities && !overview.facts && !overview.events
          && !overview.foreshadows_open && !overview.pending_changes ? (
          <div style={{ marginTop: 8 }}>
            <Text type="secondary">
              这部作品还没有故事账记录。写章节并更新本章资料后，人物、伏笔与资源会自动入账。
            </Text>
          </div>
        ) : (
        <>
          <div style={{ marginBottom: 16 }}>
            <Segmented
              value={tab}
              onChange={(v) => setTab(v as Tab)}
              options={[
                { label: '实体与时点状态', value: 'entities' },
                { label: '时间账', value: 'timeline' },
                { label: '知情账', value: 'knowledge' },
                { label: '伏笔账', value: 'foreshadows' },
                { label: '资源账', value: 'resources' },
                { label: `待确认变更${pending.length ? ` (${pending.length})` : ''}`, value: 'pending' },
              ]}
            />
          </div>

          {tab === 'entities' ? (
            entities.length === 0 ? (
              <EmptyState icon="book-marked" title="该作品还没有实体入账" size="compact" />
            ) : (
              <Space direction="vertical" size={12} style={{ width: '100%' }}>
                <Space wrap>
                  <Select
                    placeholder="选择实体看时点状态"
                    value={selectedId || undefined}
                    onChange={(v) => setSelectedId(v || '')}
                    style={{ width: 240 }}
                    options={entities.map((e) => ({
                      value: e.id,
                      label: `${TYPE_LABEL[e.type] || e.type} · ${e.name}`,
                    }))}
                  />
                  <Text type="secondary">第 {chapter} 章时点（不带未来状态）</Text>
                </Space>
                <Space wrap>
                  {entities.map((e) => (
                    <Tag
                      key={e.id}
                      color={e.id === selectedId ? 'blue' : 'default'}
                      style={{ cursor: 'pointer' }}
                      onClick={() => setSelectedId(e.id)}
                    >
                      {TYPE_LABEL[e.type] || e.type} · {e.name}
                      {e.aliases.length
                        ? `（${e.aliases.map((a) => `${ALIAS_LABEL[a.kind] || a.kind}:${a.alias}`).join('、')}）`
                        : ''}
                    </Tag>
                  ))}
                </Space>
                {state?.entity ? (
                  <Card
                    size="small"
                    title={`${state.entity.name} · 第 ${state.chapter} 章状态`}
                  >
                    {Object.keys(state.attributes).length === 0 ? (
                      <EmptyState icon="book-marked" title="该章尚无生效事实" size="compact" />
                    ) : (
                      <Space direction="vertical" size={4}>
                        {state.facts.map((f) => (
                          <Space key={f.id} wrap>
                            <Tag>{f.attribute}</Tag>
                            <Text strong style={{ color: 'var(--ds-text-primary)' }}>
                              {fmtValue(f.value)}
                            </Text>
                            <Text type="secondary">
                              第{f.valid_from}章起
                              {f.valid_to ? `，至第${f.valid_to}章` : ''}
                              {f.source_ref ? ` · 来源 ${f.source_ref}` : ''}
                              {f.author_locked ? ' · 作者锁定' : ''}
                            </Text>
                          </Space>
                        ))}
                        {state.relations.length ? (
                          <Text type="secondary">
                            关系：{state.relations.map((r) =>
                              `${entityName(String(r.from_entity))} —${String(r.relation)}→ ${entityName(String(r.to_entity))}`,
                            ).join('；')}
                          </Text>
                        ) : null}
                      </Space>
                    )}
                  </Card>
                ) : null}
              </Space>
            )
          ) : null}

          {tab === 'timeline' ? (
            <Space direction="vertical" size={12} style={{ width: '100%' }}>
              <Segmented
                value={order}
                onChange={(v) => setOrder(v as typeof order)}
                options={[
                  { label: '章节序', value: 'chapter' },
                  { label: '故事时间序', value: 'story_time' },
                  { label: '写作序', value: 'write' },
                ]}
              />
              {events.length === 0 ? <EmptyState icon="book-marked" title="暂无事件入账" size="compact" /> : events.map((ev) => (
                <Card key={ev.id} size="small">
                  <Space wrap>
                    <Tag color="blue">第{ev.chapter}章</Tag>
                    {ev.scene ? <Tag>{ev.scene}</Tag> : null}
                    {ev.story_time ? <Tag>故事时间 {ev.story_time}</Tag> : null}
                    <Text type="secondary">写作序 #{ev.write_seq}</Text>
                    <Text strong>{ev.summary || ev.outcome || '（无摘要）'}</Text>
                  </Space>
                  {ev.cause ? (
                    <Paragraph type="secondary" style={{ margin: '6px 0 0' }}>
                      因果：{ev.cause}{ev.outcome ? ` → ${ev.outcome}` : ''}
                    </Paragraph>
                  ) : null}
                </Card>
              ))}
            </Space>
          ) : null}

          {tab === 'knowledge' ? (
            !knowledge ? <EmptyState icon="book-marked" title="暂无知情记录" size="compact" /> : (
              <Space direction="vertical" size={12} style={{ width: '100%' }}>
                {([
                  ['客观真相', knowledge.objective],
                  ['读者已知', knowledge.reader],
                  ['作者保密（角色与读者均不可见）', knowledge.author_secret],
                ] as const).map(([label, items]) => (
                  <Card key={label} size="small" title={label}>
                    {items.length === 0 ? <Text type="secondary">无</Text> : (
                      <Space direction="vertical" size={4}>
                        {items.map((k) => (
                          <Space key={k.id} wrap>
                            <Tag>{k.topic}</Tag>
                            <Text>{k.truth || '（只登记知情，不登记内容）'}</Text>
                            <Text type="secondary">第{k.learned_chapter}章起</Text>
                          </Space>
                        ))}
                      </Space>
                    )}
                  </Card>
                ))}
                <Card size="small" title="各角色知情">
                  {Object.keys(knowledge.by_entity).length === 0
                    ? <Text type="secondary">无</Text>
                    : Object.entries(knowledge.by_entity).map(([id, items]) => (
                      <Paragraph key={id} style={{ margin: '0 0 6px' }}>
                        <Text strong>{entityName(id)}</Text>
                        <Text type="secondary">
                          ：{items.map((k) => `${k.topic}（第${k.learned_chapter}章获知）`).join('、')}
                        </Text>
                      </Paragraph>
                    ))}
                </Card>
              </Space>
            )
          ) : null}

          {tab === 'foreshadows' ? (
            foreshadows.length === 0 ? <EmptyState icon="book-marked" title="暂无伏笔入账" size="compact" /> : (
              <Space direction="vertical" size={8} style={{ width: '100%' }}>
                {foreshadows.map((f) => (
                  <Card key={f.id} size="small">
                    <Space wrap>
                      <Tag color={f.overdue ? 'red' : f.due_soon ? 'orange'
                        : f.status === 'paid' ? 'green' : 'blue'}>
                        {f.overdue ? '已逾期' : f.due_soon ? '临近到期'
                          : FORESHADOW_LABEL[f.status] || f.status}
                      </Tag>
                      <Text strong>{f.title}</Text>
                      <Text type="secondary">
                        第{f.planted_chapter}章埋设
                        {f.payoff_to ? ` · 回收窗口至第${f.payoff_to}章` : ''}
                        {` · 最近触碰第${f.last_touched}章（${f.untouched_chapters} 章未动）`}
                      </Text>
                    </Space>
                    {f.clues.length ? (
                      <Paragraph type="secondary" style={{ margin: '6px 0 0' }}>
                        线索：{f.clues.map((c) => `第${c.chapter}章 ${c.note}`).join('；')}
                      </Paragraph>
                    ) : null}
                  </Card>
                ))}
              </Space>
            )
          ) : null}

          {tab === 'resources' ? (
            resources.length === 0 ? <EmptyState icon="book-marked" title={`第 ${chapter} 章暂无资源入账`} size="compact" /> : (
              <Space direction="vertical" size={8} style={{ width: '100%' }}>
                {resources.map((r) => (
                  <Card key={r.id} size="small">
                    <Space wrap>
                      <Tag color="blue">{RESOURCE_LABEL[r.kind] || r.kind}</Tag>
                      <Text strong>{entityName(r.entity_id)}</Text>
                      <Text>{r.label ? `${r.label} ` : ''}{r.amount ?? '—'}{r.unit}</Text>
                      <Text type="secondary">
                        第{r.valid_from}章起{r.valid_to ? `，至第${r.valid_to}章` : ''}
                        {r.source_ref ? ` · 来源 ${r.source_ref}` : ''}
                      </Text>
                    </Space>
                  </Card>
                ))}
              </Space>
            )
          ) : null}

          {tab === 'pending' ? (
            pending.length === 0 ? <EmptyState icon="book-marked" title="没有待确认的高风险变更" size="compact" /> : (
              <Space direction="vertical" size={8} style={{ width: '100%' }}>
                {pending.map((item) => (
                  <Card
                    key={item.id}
                    size="small"
                    extra={(
                      <Space>
                        <Button
                          size="small" type="primary" loading={busy === item.id}
                          onClick={() => void decide(item, true)}
                        >
                          确认入账
                        </Button>
                        <Button
                          size="small" loading={busy === item.id}
                          onClick={() => void decide(item, false)}
                        >
                          拒绝
                        </Button>
                      </Space>
                    )}
                  >
                    <Space wrap>
                      <Tag color="orange">高风险</Tag>
                      <Tag>第{item.chapter}章</Tag>
                      <Text strong>
                        {entityName(String(item.change.entity_id || ''))}
                        {' · '}{String(item.change.attribute || '')}
                        {' → '}{fmtValue(item.change.value)}
                      </Text>
                    </Space>
                    <Paragraph type="secondary" style={{ margin: '6px 0 0' }}>
                      {item.reason}
                      {item.conflict.current_from_chapter
                        ? `；冲突：第${String(item.conflict.current_from_chapter)}章`
                          + `「${fmtValue(item.conflict.current_value)}」`
                          + `（来源 ${String(item.conflict.current_source || '未标注')}）`
                        : ''}
                    </Paragraph>
                  </Card>
                ))}
              </Space>
            )
          ) : null}
        </>
        )
      )}
    </div>
  );
}

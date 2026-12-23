/**
 * 熔书库（Melt Library）—— 独立功能页（2026-10-22 用户要求）
 *
 * 与梗库同级、彻底隔离：本页只读写 /api/melt 与 data/melt.db，
 * 不碰作品拆书（deconstruct）、项目素材卡（source_cards）、灵感箱、梗库任何数据。
 *
 * 两条主线：
 * 1) 拆书任务：贴文本/传 txt → AI 按段拆书 → 产出素材卡（7 类型 + 稀有度 + appendTo 迭代）；
 * 2) 素材卡：筛选/收藏/编辑/删除 + 合并（多卡 + 提示词 → 一张同类新卡）。
 * 提示词走 skill 工程：backend/app/config/skills/melt_split_book、melt_fuse_cards。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  App,
  Button,
  Card,
  Checkbox,
  Form,
  Input,
  Modal,
  Popconfirm,
  Progress,
  Select,
  Space,
  Spin,
  Tabs,
  Tag,
  Tooltip,
  Typography,
  Upload,
} from 'antd';
import {
  CloudUploadOutlined,
  DeleteOutlined,
  EditOutlined,
  FireOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
  StarFilled,
  StarOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { meltApi, type MeltCard, type MeltMeta, type MeltTask } from '@/api/melt';
import { meltCardToAsset } from '@/views/fusion/MeltCardPicker';
import { useFusionStore } from '@/stores/useFusionStore';
import { EmptyState } from '@/design-system/feedback';
import { PageHeader } from '@/design-system';

const { Text, Paragraph } = Typography;

const RARITY_META: Record<string, { label: string; color: string }> = {
  legendary: { label: '传说', color: 'volcano' },
  epic: { label: '稀有', color: 'purple' },
  fine: { label: '精良', color: 'blue' },
  common: { label: '普通', color: 'default' },
};

const TYPE_META: Record<string, { label: string; color: string }> = {
  writing_rule: { label: '写作规则', color: 'gold' },
  character: { label: '人物', color: 'cyan' },
  plot: { label: '剧情', color: 'geekblue' },
  opening: { label: '开篇', color: 'magenta' },
  setting: { label: '设定', color: 'green' },
  prop: { label: '道具', color: 'orange' },
  scene: { label: '场景', color: 'lime' },
};

const STATUS_META: Record<string, { label: string; color: string }> = {
  pending: { label: '待开始', color: 'default' },
  running: { label: '拆解中', color: 'processing' },
  done: { label: '已完成', color: 'success' },
  failed: { label: '失败', color: 'error' },
  cancelled: { label: '已取消', color: 'warning' },
};

export default function MeltLibrary() {
  const { message, modal } = App.useApp();
  const navigate = useNavigate();
  const [sendingFusion, setSendingFusion] = useState(false);
  const [meta, setMeta] = useState<MeltMeta | null>(null);
  const [activeTab, setActiveTab] = useState('tasks');

  // ---- 任务 ----
  const [tasks, setTasks] = useState<MeltTask[]>([]);
  const [tasksLoading, setTasksLoading] = useState(false);
  const [taskFormOpen, setTaskFormOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [taskForm] = Form.useForm();
  const pollTimer = useRef<ReturnType<typeof setInterval> | null>(null);

  // ---- 卡片 ----
  const [cards, setCards] = useState<MeltCard[]>([]);
  const [cardsTotal, setCardsTotal] = useState(0);
  const [cardsLoading, setCardsLoading] = useState(false);
  const [filterTask, setFilterTask] = useState<string>('');
  const [filterType, setFilterType] = useState<string>('');
  const [filterRarity, setFilterRarity] = useState<string>('');
  const [filterFavorite, setFilterFavorite] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);

  // ---- 编辑 ----
  const [editing, setEditing] = useState<MeltCard | null>(null);
  const [editForm] = Form.useForm();

  // ---- 合并 ----
  const [fuseOpen, setFuseOpen] = useState(false);
  const [fusing, setFusing] = useState(false);
  const [fusePrompt, setFusePrompt] = useState('');

  const loadMeta = useCallback(async () => {
    try {
      const resp = await meltApi.meta();
      setMeta(resp?.data ?? null);
    } catch (e) {
      console.warn('[Melt] meta 加载失败', e);
    }
  }, []);

  const loadTasks = useCallback(async (silent = false) => {
    // 轮询走 silent：不翻 loading 状态，避免每 3 秒整页重渲染/转圈闪烁
    if (!silent) setTasksLoading(true);
    try {
      const resp = await meltApi.listTasks(100);
      const items = resp?.data?.items ?? [];
      setTasks((prev) => (JSON.stringify(prev) === JSON.stringify(items) ? prev : items));
    } catch (e) {
      console.warn('[Melt] 任务列表加载失败', e);
    } finally {
      if (!silent) setTasksLoading(false);
    }
  }, []);

  const loadCards = useCallback(async (append = false) => {
    setCardsLoading(true);
    try {
      const resp = await meltApi.listCards({
        task_id: filterTask || undefined,
        type: filterType || undefined,
        rarity: filterRarity || undefined,
        favorite: filterFavorite || undefined,
        q: keyword.trim() || undefined,
        limit: 200,
        offset: append ? cards.length : 0,
      });
      const items = resp?.data?.items ?? [];
      setCards((prev) => (append ? [...prev, ...items.filter((c) => !prev.some((p) => p.id === c.id))] : items));
      setCardsTotal(resp?.data?.total ?? 0);
    } catch (e) {
      console.warn('[Melt] 素材卡加载失败', e);
      message.error('素材卡加载失败，请重试');
    } finally {
      setCardsLoading(false);
    }
    // cards.length 只在 append 时读当前已加载数，不进依赖避免筛选变化时误触发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterTask, filterType, filterRarity, filterFavorite, keyword]);

  useEffect(() => {
    void loadMeta();
    void loadTasks();
    void loadCards();
  }, [loadMeta, loadTasks, loadCards]);

  // 有任务在跑 → 3s 轮询任务状态；全部结束 → 刷新一次卡片并停表
  const runningCount = useMemo(() => tasks.filter((t) => t.status === 'running').length, [tasks]);
  useEffect(() => {
    if (pollTimer.current) {
      clearInterval(pollTimer.current);
      pollTimer.current = null;
    }
    if (runningCount === 0) return;
    pollTimer.current = setInterval(() => {
      if (document.hidden) return;
      void loadTasks(true);
    }, 3000);
    return () => {
      if (pollTimer.current) clearInterval(pollTimer.current);
      pollTimer.current = null;
    };
  }, [runningCount, loadTasks]);

  const prevRunning = useRef(0);
  useEffect(() => {
    if (prevRunning.current > 0 && runningCount === 0) {
      void loadCards();
      void loadMeta();
    }
    prevRunning.current = runningCount;
  }, [runningCount, loadCards, loadMeta]);

  // ---- 任务操作 ----
  const handleCreateTask = async () => {
    const values = await taskForm.validateFields();
    if (!values.text?.trim()) {
      message.warning('请粘贴原文或上传 .txt');
      return;
    }
    setCreating(true);
    try {
      const resp = await meltApi.createTask({
        title: values.title?.trim(),
        source_name: values.source_name?.trim() || '',
        text: values.text,
      });
      const data = resp?.data;
      message.success(`任务已创建：将拆 ${data?.total_chunks ?? 0} 段${data?.truncated ? '（原文超长，已截断）' : ''}`);
      setTaskFormOpen(false);
      taskForm.resetFields();
      await loadTasks();
      if (data?.id) {
        await meltApi.runTask(data.id);
        await loadTasks();
      }
    } catch (e: any) {
      message.error(e?.message || '创建任务失败');
    } finally {
      setCreating(false);
    }
  };

  const handleRun = async (task: MeltTask) => {
    try {
      await meltApi.runTask(task.id);
      message.success('已开始拆书');
      await loadTasks();
    } catch (e: any) {
      message.error(e?.message || '启动失败');
    }
  };

  const handleCancel = async (task: MeltTask) => {
    try {
      await meltApi.cancelTask(task.id);
      message.info('已请求取消，当前段完成后停止');
      await loadTasks();
    } catch (e: any) {
      message.error(e?.message || '取消失败');
    }
  };

  const handleDeleteTask = async (task: MeltTask) => {
    try {
      await meltApi.deleteTask(task.id, true);
      message.success('任务与其素材卡已删除');
      await loadTasks();
      await loadCards();
    } catch (e: any) {
      message.error(e?.message || '删除失败');
    }
  };

  // ---- 卡片操作 ----
  const requestDeleteCard = (card: MeltCard) => {
    modal.confirm({
      title: '删除这张素材卡？',
      content: `「${card.title}」删除后不可恢复。`,
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        await meltApi.deleteCard(card.id);
        setSelectedIds((prev) => prev.filter((id) => id !== card.id));
        message.success('已删除');
        await loadCards();
        await loadMeta();
      },
    });
  };

  // ---- 送去百书熔炼 / 批量删除 ----
  const sendCardToFusion = async (card: MeltCard) => {
    if (sendingFusion) return;
    setSendingFusion(true);
    try {
      const resp = await meltApi.toFusion(card.id);
      const sessionId = resp?.data?.session_id;
      if (!sessionId) throw new Error('熔炼会话没建起来，请重试');
      navigate(`/fusion/${sessionId}`);
      message.success(`已带入百书熔炼：「${card.title}」已作为素材加入新方案`, 4);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '送去熔炼失败');
    } finally {
      setSendingFusion(false);
    }
  };

  const sendSelectedToFusion = async () => {
    const chosen = cards.filter((c) => selectedIds.includes(c.id));
    if (chosen.length === 0 || sendingFusion) return;
    if (chosen.length === 1) {
      await sendCardToFusion(chosen[0]);
      return;
    }
    setSendingFusion(true);
    try {
      const created = await useFusionStore.getState().createSession(
        `熔书库·${chosen[0].title.slice(0, 40)} 等 ${chosen.length} 张卡`,
        chosen.map(meltCardToAsset),
      );
      if (!created) throw new Error('熔炼会话没建起来，请重试');
      navigate(`/fusion/${created.id}`);
      message.success(`已带入百书熔炼：${chosen.length} 张素材卡已加入新方案`, 4);
    } catch (e: any) {
      message.error(e?.message || '送去熔炼失败');
    } finally {
      setSendingFusion(false);
    }
  };

  const requestBatchDelete = () => {
    const ids = [...selectedIds];
    if (ids.length === 0) return;
    modal.confirm({
      title: `批量删除 ${ids.length} 张素材卡？`,
      content: '删除后不可恢复。已经送去百书熔炼的卡，方案里带入的素材是独立副本，不受影响。',
      okText: `删除 ${ids.length} 张`,
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        const resp = await meltApi.batchDeleteCards(ids);
        const deleted = resp?.data?.deleted ?? 0;
        setSelectedIds([]);
        if (deleted < ids.length) {
          message.warning(`只删掉 ${deleted}/${ids.length} 张（其余可能已不存在或超过单次上限），列表已刷新`);
        } else {
          message.success(`已删除 ${deleted} 张素材卡`);
        }
        await loadCards();
        await loadMeta();
      },
    });
  };

  const allCurrentSelected = cards.length > 0 && cards.every((c) => selectedIds.includes(c.id));
  const someCurrentSelected = cards.some((c) => selectedIds.includes(c.id));
  const toggleSelectAllCurrent = (checked: boolean) => {
    setSelectedIds((prev) => {
      if (checked) return Array.from(new Set([...prev, ...cards.map((c) => c.id)]));
      const current = new Set(cards.map((c) => c.id));
      return prev.filter((id) => !current.has(id));
    });
  };

  const toggleFavorite = async (card: MeltCard) => {
    try {
      await meltApi.favorite(card.id, !card.favorite);
      setCards((prev) => prev.map((c) => (c.id === card.id ? { ...c, favorite: !c.favorite } : c)));
    } catch (e: any) {
      message.error(e?.message || '收藏失败');
    }
  };

  const openEdit = (card: MeltCard) => {
    setEditing(card);
    editForm.setFieldsValue({
      title: card.title,
      type: card.type,
      rarity: card.rarity,
      description: card.description,
      tags: card.tags,
      content: card.content,
    });
  };

  const handleSaveEdit = async () => {
    if (!editing) return;
    const values = await editForm.validateFields();
    try {
      await meltApi.updateCard(editing.id, values);
      message.success('已保存');
      setEditing(null);
      await loadCards();
    } catch (e: any) {
      message.error(e?.message || '保存失败');
    }
  };

  const handleFuse = async () => {
    if (!fusePrompt.trim()) {
      message.warning('请填写融合要求');
      return;
    }
    setFusing(true);
    try {
      await meltApi.fuse(selectedIds, fusePrompt.trim());
      message.success('合并完成，新卡已入素材卡');
      setFuseOpen(false);
      setFusePrompt('');
      setSelectedIds([]);
      await loadCards();
    } catch (e: any) {
      message.error(e?.message || '合并失败');
    } finally {
      setFusing(false);
    }
  };

  const typeOptions = (meta?.types ?? []).map((t) => ({ value: t.value, label: t.label }));
  const rarityOptions = (meta?.rarities ?? []).map((r) => ({ value: r.value, label: r.label }));

  const cardGrid = (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(330px, 1fr))', gap: 12 }}>
      {cards.map((card) => {
        const rarity = RARITY_META[card.rarity] ?? RARITY_META.common;
        const typeMeta = TYPE_META[card.type] ?? { label: card.type, color: 'default' };
        const checked = selectedIds.includes(card.id);
        return (
          <Card
            key={card.id}
            size="small"
            style={{ borderRadius: 10, borderColor: checked ? 'var(--ds-primary)' : undefined, contentVisibility: 'auto', containIntrinsicSize: 'auto 220px' }}
            styles={{ body: { padding: 12 } }}
            title={(
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                <Checkbox
                  checked={checked}
                  onChange={(e) => {
                    setSelectedIds((prev) => (e.target.checked ? [...prev, card.id] : prev.filter((id) => id !== card.id)));
                  }}
                />
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flex: 1 }} title={card.title}>
                  {card.title}
                </span>
                <Tag color={rarity.color} style={{ margin: 0, fontSize: 10 }}>{rarity.label}</Tag>
                <Tag color={typeMeta.color} style={{ margin: 0, fontSize: 10 }}>{typeMeta.label}</Tag>
              </div>
            )}
            extra={(
              <Space size={2}>
                <Tooltip title={card.favorite ? '取消收藏' : '收藏'}>
                  <Button
                    type="text"
                    size="small"
                    icon={card.favorite ? <StarFilled style={{ color: 'var(--ds-warning-500)' }} /> : <StarOutlined />}
                    onClick={() => void toggleFavorite(card)}
                  />
                </Tooltip>
                <Tooltip title="送去百书熔炼">
                  <Button
                    type="text"
                    size="small"
                    icon={<FireOutlined />}
                    loading={sendingFusion}
                    onClick={() => void sendCardToFusion(card)}
                  />
                </Tooltip>
                <Tooltip title="编辑">
                  <Button type="text" size="small" icon={<EditOutlined />} onClick={() => openEdit(card)} />
                </Tooltip>
                <Tooltip title="删除">
                  <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => requestDeleteCard(card)} />
                </Tooltip>
              </Space>
            )}
          >
            {card.description && (
              <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginBottom: 6 }}>{card.description}</div>
            )}
            <Paragraph
              style={{ fontSize: 12, marginBottom: 8, color: 'var(--ds-text-secondary)' }}
              ellipsis={{ rows: 4, expandable: true, symbol: '展开' }}
            >
              {card.content}
            </Paragraph>
            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
              <span>{card.source_title ? `来源：${card.source_title}` : '合并卡'}</span>
              <span>{card.tags.slice(0, 3).map((t) => `#${t}`).join(' ')}</span>
            </div>
          </Card>
        );
      })}
    </div>
  );

  const tasksPanel = (
    <div>
      {tasks.length === 0 ? (
        <EmptyState
          className="ds-empty-state-fill"
          icon="flame"
          title="还没有拆书任务"
          description="把一本书贴进来，AI 会拆成一张张可复用的素材卡，写新书时随时取用。"
          action={(
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setTaskFormOpen(true)}>
              新建拆书任务
            </Button>
          )}
        />
      ) : (
        <Space direction="vertical" size={8} style={{ width: '100%' }}>
          {tasks.map((task) => {
            const st = STATUS_META[task.status] ?? STATUS_META.pending;
            const percent = task.total_chunks > 0 ? Math.round((task.done_chunks / task.total_chunks) * 100) : 0;
            return (
              <Card key={task.id} size="small" style={{ borderRadius: 10, contentVisibility: 'auto', containIntrinsicSize: 'auto 72px' }} styles={{ body: { padding: '10px 14px' } }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                  <FireOutlined style={{ color: 'var(--ds-warning-600)' }} />
                  <Text strong style={{ fontSize: 13 }}>{task.title}</Text>
                  <Tag color={st.color} style={{ margin: 0, fontSize: 11 }}>{st.label}</Tag>
                  <Text type="secondary" style={{ fontSize: 11 }}>
                    {task.source_name ? `${task.source_name} · ` : ''}{task.source_chars.toLocaleString()} 字 · {task.done_chunks}/{task.total_chunks} 段 · 素材卡 {task.card_count} 张
                  </Text>
                  <div style={{ flex: 1 }} />
                  <Space size={4}>
                    {(task.status === 'pending' || task.status === 'failed' || task.status === 'cancelled') && (
                      <Button size="small" type="primary" ghost icon={<ThunderboltOutlined />} onClick={() => void handleRun(task)}>开始拆书</Button>
                    )}
                    {task.status === 'running' && (
                      <Button size="small" onClick={() => void handleCancel(task)}>取消</Button>
                    )}
                    <Button
                      size="small"
                      onClick={() => {
                        setFilterTask(task.id);
                        setActiveTab('cards');
                        setTimeout(() => void loadCards(), 0);
                      }}
                    >
                      查看素材卡
                    </Button>
                    <Popconfirm
                      title="删除任务"
                      description="任务与其产出的素材卡将一并删除"
                      okText="删除"
                      cancelText="取消"
                      okButtonProps={{ danger: true }}
                      onConfirm={() => void handleDeleteTask(task)}
                    >
                      <Button size="small" danger icon={<DeleteOutlined />} />
                    </Popconfirm>
                  </Space>
                </div>
                {task.status === 'running' && (
                  <Progress percent={percent} size="small" style={{ marginTop: 8 }} />
                )}
                {task.error && (
                  <div style={{ marginTop: 6, fontSize: 11, color: 'var(--ds-error-500)' }}>{task.error}</div>
                )}
              </Card>
            );
          })}
        </Space>
      )}
    </div>
  );

  const cardsPanel = (
    <div>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 12 }}>
        <Input
          prefix={<SearchOutlined />}
          placeholder="搜索标题 / 正文 / 标签"
          allowClear
          style={{ width: 220 }}
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          onPressEnter={() => void loadCards()}
        />
        <Select
          allowClear
          placeholder="类型"
          style={{ width: 130 }}
          options={typeOptions}
          value={filterType || undefined}
          onChange={(v) => setFilterType(v ?? '')}
        />
        <Select
          allowClear
          placeholder="稀有度"
          style={{ width: 110 }}
          options={rarityOptions}
          value={filterRarity || undefined}
          onChange={(v) => setFilterRarity(v ?? '')}
        />
        <Select
          allowClear
          placeholder="所属任务"
          style={{ width: 200 }}
          options={tasks.map((t) => ({ value: t.id, label: t.title }))}
          value={filterTask || undefined}
          onChange={(v) => setFilterTask(v ?? '')}
        />
        <Checkbox checked={filterFavorite} onChange={(e) => setFilterFavorite(e.target.checked)}>只看收藏</Checkbox>
        <div style={{ flex: 1 }} />
        <Text type="secondary" style={{ fontSize: 12 }}>{cardsTotal} 张</Text>
        <Checkbox
          checked={allCurrentSelected}
          indeterminate={someCurrentSelected && !allCurrentSelected}
          disabled={cards.length === 0}
          onChange={(e) => toggleSelectAllCurrent(e.target.checked)}
        >
          全选当前页
        </Checkbox>
        <Button
          icon={<FireOutlined />}
          disabled={selectedIds.length === 0}
          loading={sendingFusion}
          onClick={() => void sendSelectedToFusion()}
        >
          送选中去百书熔炼（{selectedIds.length}）
        </Button>
        <Button
          danger
          icon={<DeleteOutlined />}
          disabled={selectedIds.length === 0}
          onClick={requestBatchDelete}
        >
          批量删除（{selectedIds.length}）
        </Button>
        <Button
          icon={<FireOutlined />}
          disabled={selectedIds.length < 2}
          onClick={() => setFuseOpen(true)}
        >
          合并选中（{selectedIds.length}）
        </Button>
      </div>
      <Spin spinning={cardsLoading}>
        {cards.length === 0 ? (
          <EmptyState
            className="ds-empty-state-fill"
            icon="flame"
            title="暂无匹配的素材卡"
            action={(
              <Button type="primary" ghost icon={<PlusOutlined />} onClick={() => setTaskFormOpen(true)}>
                去新建拆书任务
              </Button>
            )}
          />
        ) : (
          <>
            {cardGrid}
            {cards.length < cardsTotal && (
              <div style={{ textAlign: 'center', marginTop: 16 }}>
                <Button loading={cardsLoading} onClick={() => void loadCards(true)}>
                  加载更多（已显示 {cards.length} / {cardsTotal} 张）
                </Button>
              </div>
            )}
          </>
        )}
      </Spin>
    </div>
  );

  return (
    <div style={{ padding: '20px 24px 48px' }}>
      <PageHeader
        eyebrow="素材与灵感"
        title="熔书库"
        description={
          meta?.stats && (meta.stats.tasks > 0 || meta.stats.cards > 0)
            ? `共 ${meta.stats.tasks} 个拆书任务 · ${meta.stats.cards} 张素材卡`
            : undefined
        }
        actions={
          tasks.length > 0 || cardsTotal > 0 ? (
            <Space>
              <Button
                icon={<ReloadOutlined />}
                onClick={() => { void loadTasks(); void loadCards(); }}
                loading={tasksLoading || cardsLoading}
              >
                刷新
              </Button>
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setTaskFormOpen(true)}>
                新建拆书任务
              </Button>
            </Space>
          ) : undefined
        }
      />

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          { key: 'tasks', label: `拆书任务${tasks.length > 0 ? ` (${tasks.length})` : ''}`, children: tasksPanel },
          { key: 'cards', label: `素材卡${cardsTotal > 0 ? ` (${cardsTotal})` : ''}`, children: cardsPanel },
        ]}
      />

      {/* 新建任务 */}
      <Modal
        title="新建拆书任务"
        open={taskFormOpen}
        onCancel={() => setTaskFormOpen(false)}
        onOk={() => void handleCreateTask()}
        okText="创建并开始拆书"
        confirmLoading={creating}
        width={640}
        destroyOnClose
      >
        <Form form={taskForm} layout="vertical">
          <Form.Item name="title" label="书名" rules={[{ required: true, message: '请输入书名' }]}>
            <Input placeholder="例如：我不是戏神" maxLength={120} />
          </Form.Item>
          <Form.Item name="source_name" label="来源备注（选填）">
            <Input placeholder="例如：番茄 / 作者名" maxLength={120} />
          </Form.Item>
          <Form.Item name="text" label="原文" rules={[{ required: true, message: '请粘贴原文或上传 txt' }]}>
            <Input.TextArea
              rows={10}
              placeholder="粘贴要拆解的小说文本（建议 3 万字以内；一次任务最多拆 60 段）"
            />
          </Form.Item>
          <Upload
            accept=".txt,.md"
            showUploadList={false}
            beforeUpload={(file) => {
              const reader = new FileReader();
              reader.onload = () => {
                const text = String(reader.result || '');
                taskForm.setFieldsValue({ text });
                if (!taskForm.getFieldValue('title')) {
                  taskForm.setFieldsValue({ title: file.name.replace(/\.(txt|md)$/i, '') });
                }
              };
              reader.readAsText(file, 'utf-8');
              return false;
            }}
          >
            <Button icon={<CloudUploadOutlined />}>上传 .txt 文件</Button>
          </Upload>
          <div style={{ marginTop: 8, fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
            提示：每段约 5000 字投喂 AI，单任务最多 60 段；超出部分会截断并如实提示。
          </div>
        </Form>
      </Modal>

      {/* 编辑素材卡 */}
      <Modal
        title="编辑素材卡"
        open={!!editing}
        onCancel={() => setEditing(null)}
        onOk={() => void handleSaveEdit()}
        okText="保存"
        width={640}
        destroyOnClose
      >
        <Form form={editForm} layout="vertical">
          <Form.Item name="title" label="标题" rules={[{ required: true, message: '请输入标题' }]}>
            <Input maxLength={120} />
          </Form.Item>
          <Space size={12} style={{ display: 'flex' }}>
            <Form.Item name="type" label="类型" style={{ flex: 1 }}>
              <Select options={typeOptions} />
            </Form.Item>
            <Form.Item name="rarity" label="稀有度" style={{ flex: 1 }}>
              <Select options={rarityOptions} />
            </Form.Item>
          </Space>
          <Form.Item name="description" label="动态引用描述（供 AI 判断是否选用）">
            <Input maxLength={200} placeholder="一句话说明这张卡的定位与适用场景" />
          </Form.Item>
          <Form.Item name="tags" label="标签（≤3）">
            <Select mode="tags" maxTagCount={3} placeholder="回车添加" />
          </Form.Item>
          <Form.Item name="content" label="正文" rules={[{ required: true, message: '请输入正文' }]}>
            <Input.TextArea rows={10} />
          </Form.Item>
        </Form>
      </Modal>

      {/* 合并 */}
      <Modal
        title={`合并 ${selectedIds.length} 张素材卡`}
        open={fuseOpen}
        onCancel={() => setFuseOpen(false)}
        onOk={() => void handleFuse()}
        okText="开始合并"
        confirmLoading={fusing}
        width={560}
      >
        <div style={{ marginBottom: 8, fontSize: 12, color: 'var(--ds-text-secondary)' }}>
          基于选中卡片与你的意图，AI 融合出一张同类、更完善的新卡（类型锁定继承；融合结果落回素材卡）。
        </div>
        <Input.TextArea
          rows={4}
          placeholder="例：融合这些元素，设计一个核心爽点的战斗桥段……"
          value={fusePrompt}
          onChange={(e) => setFusePrompt(e.target.value)}
          maxLength={2000}
        />
      </Modal>
    </div>
  );
}

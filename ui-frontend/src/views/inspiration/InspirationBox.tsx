/**
 * 灵感暂存箱（冻结工程链 MVP）
 * 零阻碍收藏 → 多证据 → AI 理解（独立层）→ 静默召回 → 魔改 → 转大纲 闭环
 * 数据层 4 表：对象 / 证据 / 变换 / 反馈；AI 理解独立 JSON，AI 挂掉收藏仍成功
 *
 * 2026-12-19 整批（批0-3）：过滤全下推后端+分页、页签计数、沉淀规则、
 * 去向多值回写、恢复推荐真恢复、加入大纲选真实作品+带最新魔改、
 * 卡片证据摘要/更多菜单、详情标题与按钮分组、编辑/重新理解、
 * 批量不再推荐/恢复/沉淀、主动搜索三态、簇一条只进一个且小量默认展开。
 */
import { pinyinFilterOption } from '@/utils/pinyinSearch';
import { useEffect, useMemo, useRef, useState, useCallback } from 'react';
import { EmptyState } from '@/design-system/feedback';
import { useSearchParams, useNavigate } from 'react-router-dom';
import { openWorkspaceTab } from '@/utils/openWorkspaceTab';
import { InlineSplitPanel } from '@/components/layout/InlineSplitPanel';
import {
  Card,
  Typography,
  Space,
  Button,
  Input,
  Tag,
  Modal,
  Form,
  message,
  Popconfirm,
  Row,
  Col,
  Spin,
  Divider,
  Select,
  Alert,
  Descriptions,
  Tabs,
  Checkbox,
  Dropdown,
} from 'antd';
import {
  PlusOutlined,
  ThunderboltOutlined,
  FileAddOutlined,
  StopOutlined,
  RedoOutlined,
  BulbOutlined,
  RocketOutlined,
  ExperimentOutlined,
  MergeCellsOutlined,
  CheckSquareOutlined,
  DeleteOutlined,
  MoreOutlined,
  EditOutlined,
  RollbackOutlined,
} from '@ant-design/icons';
import { useInspirationBoxStore } from '../../stores/useInspirationBoxStore';
import { useIncubationStore } from '../../stores/useIncubationStore';
import { useFusionStore } from '../../stores/useFusionStore';
import { useNovelStore } from '../../stores/useNovelStore';
import { assetCandidatesFromObject } from '../../utils/fusionAssetMapper';
import type { FusionSession } from '../../api/fusion';
import type { InspirationObject, InspirationStatus } from '../../api/inspirationBox';
import { PageHeader } from '../../design-system';
import {
  SOURCE_FILTERS,
  SOURCE_PARAM,
  STATUS_META,
  USAGE_FILTERS,
  USAGE_META,
  assignClusters,
  parseTransformContent,
  sourceLabel,
  transformToText,
  usagesOf,
} from './inspirationSources';
import PlotLibraryPanel from './PlotLibraryPanel';

const { Text, Paragraph } = Typography;

/** 市场参考样本来源（收藏的是别人的书 = 对标作品，不是作者本人灵感） */
const BENCHMARK_SOURCES = new Set(['ranking', 'book_analysis', 'ai_reader', 'analysis_result']);

/** 对标分析资产 15 字段的展示顺序与中文标签 */
const BENCHMARK_LABELS: Array<{ key: string; label: string; list?: boolean }> = [
  { key: 'business_positioning', label: '商业定位' },
  { key: 'trope_tags', label: '题材标签', list: true },
  { key: 'target_reader', label: '目标读者' },
  { key: 'ranking_performance', label: '榜单表现' },
  { key: 'core_selling_points', label: '核心卖点', list: true },
  { key: 'opening_hook', label: '开篇钩子' },
  { key: 'protagonist_model', label: '主角模型' },
  { key: 'worldview_mechanics', label: '世界观机制' },
  { key: 'satisfaction_mechanics', label: '爽点机制', list: true },
  { key: 'plot_structure', label: '剧情结构' },
  { key: 'rhythm_model', label: '节奏模型' },
  { key: 'payment_nodes', label: '付费节点', list: true },
  { key: 'long_term_drivers', label: '长线驱动力', list: true },
  { key: 'borrowable_mechanisms', label: '可借鉴机制', list: true },
  { key: 'high_risk_zones', label: '高风险雷区', list: true },
];

/** 反馈记录中文名（不再把英文 action 与 JSON 直接展示给作者） */
const FEEDBACK_LABELS: Record<string, string> = {
  view: '查看',
  retrieve: '被推荐',
  ignore: '先别推给我',
  not_relevant: '不相关',
  undo_not_relevant: '撤销不相关',
  suppress: '不再推荐',
  restore: '恢复可用',
  dormant: '先放一放',
  transform: '改成我的版本',
  use: '已使用',
  discard: '丢弃',
};

function excerpt(text: string, max = 120): string {
  const t = (text || '').replace(/\s+/g, ' ').trim();
  return t.length > max ? `${t.slice(0, max)}…` : t;
}

/** 反馈 context 可读摘要：只挑作者看得懂的字段 */
function feedbackContextText(raw: string): string {
  try {
    const obj = JSON.parse(raw || '{}') as Record<string, unknown>;
    const parts: string[] = [];
    if (typeof obj.usage === 'string' && USAGE_META[obj.usage]) {
      parts.push(USAGE_META[obj.usage].label);
    }
    if (typeof obj.context === 'string') parts.push(obj.context);
    if (typeof obj.reason === 'string') parts.push(obj.reason);
    return parts.join(' · ');
  } catch {
    return '';
  }
}

type ListTab = 'all' | 'recent' | 'used' | 'converted' | 'dormant' | 'suppressed';

/** 页签 → 后端过滤口径（全部=排除已抑制；已使用含用过后被抑制的） */
const TAB_FILTERS: Record<ListTab, { status: InspirationStatus | undefined; used: boolean; order: 'created' | 'updated' }> = {
  all: { status: undefined, used: false, order: 'updated' },
  recent: { status: undefined, used: false, order: 'created' },
  used: { status: undefined, used: true, order: 'updated' },
  converted: { status: 'converted', used: false, order: 'updated' },
  dormant: { status: 'dormant', used: false, order: 'updated' },
  suppressed: { status: 'suppressed', used: false, order: 'updated' },
};

export default function InspirationBox() {
  const store = useInspirationBoxStore();
  const {
    items, total, counts, loading, loadingMore, detail,
    creating, transforming, converting, analyzingIds,
    fetchList, loadMore, fetchDetail, createObject, appendEvidence, feedback,
    recordUsage, batchFeedback, updateObject, reinterpret,
    transform, convert, analyzeBenchmark,
    deleteObject, deleteObjectsBatch,
  } = store;

  const [createOpen, setCreateOpen] = useState(false);
  const [createForm] = Form.useForm();
  const [detailId, setDetailId] = useState<string | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [evOpen, setEvOpen] = useState(false);
  const [evForm] = Form.useForm();
  const [transformOpen, setTransformOpen] = useState(false);
  const [transformForm] = Form.useForm();
  const [convertOpen, setConvertOpen] = useState(false);
  const [convertForm] = Form.useForm();
  /** 批4C 自适应：打开「加入大纲」时只有一本作品就自动选好 */
  const openConvert = () => {
    if (novels.length === 1) convertForm.setFieldsValue({ target_work_id: novels[0].id });
    setConvertOpen(true);
  };
  const [editOpen, setEditOpen] = useState(false);
  const [editForm] = Form.useForm();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const incubationStore = useIncubationStore();
  const novels = useNovelStore((s) => s.novels);
  const [incubateOpen, setIncubateOpen] = useState(false);
  const [incubating, setIncubating] = useState(false);
  const [incubateName, setIncubateName] = useState('');
  const [highlightId, setHighlightId] = useState<string | null>(null);

  const [listTab, setListTab] = useState<ListTab>('all');
  /* 剧情库并入本页做页签（单一入口，不另开页面）；?tab=plot 可直达 */
  const pageTab = searchParams.get('tab') === 'plot' ? 'plot' : 'mine';
  const setPageTab = (tab: string) => {
    const next = new URLSearchParams(searchParams);
    if (tab === 'plot') next.set('tab', 'plot');
    else next.delete('tab');
    setSearchParams(next, { replace: true });
  };
  /* 来源筛选只认 URL 的 ?source=（T-368）：左栏分类导航与下拉是同一个筛选 */
  const sourceFilter = searchParams.get(SOURCE_PARAM) ?? '';
  const setSourceFilter = (value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value) next.set(SOURCE_PARAM, value);
    else next.delete(SOURCE_PARAM);
    setSearchParams(next, { replace: true });
  };
  const [usageFilter, setUsageFilter] = useState<string>('');
  const [keywordInput, setKeywordInput] = useState(() => store.filters.keyword);
  const keywordTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  /** 过滤真源在后端：页签/来源/用途任一变化即重新拉第一页 */
  useEffect(() => {
    const f = TAB_FILTERS[listTab];
    void fetchList({
      status: f.status,
      used: f.used,
      order: f.order,
      source: sourceFilter,
      usage: usageFilter,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [listTab, sourceFilter, usageFilter]);

  useEffect(() => {
    void store.migrateLegacyCart();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openParam = searchParams.get('open');
  useEffect(() => {
    if (openParam) {
      setDetailId(openParam);
      setDetailOpen(true);
    }
  }, [openParam]);

  useEffect(() => {
    if (detailId) {
      void fetchDetail(detailId);
    }
  }, [detailId, fetchDetail]);

  const closeDetail = useCallback(() => {
    setDetailOpen(false);
    setDetailId(null);
    if (searchParams.has('open')) {
      const next = new URLSearchParams(searchParams);
      next.delete('open');
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, setSearchParams]);

  const openDetail = (id: string) => {
    setDetailId(id);
    setDetailOpen(true);
  };

  /** 关键词防抖即时搜（不再必须回车） */
  const onKeywordChange = (value: string) => {
    setKeywordInput(value);
    if (keywordTimer.current) clearTimeout(keywordTimer.current);
    keywordTimer.current = setTimeout(() => {
      void fetchList({ keyword: value.trim() });
    }, 400);
  };

  const clearFilters = () => {
    setKeywordInput('');
    setUsageFilter('');
    setSourceFilter('');
    setListTab('all');
    void fetchList({
      keyword: '', source: '', usage: '',
      status: undefined, used: false, order: 'updated',
    });
  };

  const isBenchmarkAsset = (item: InspirationObject) => BENCHMARK_SOURCES.has(item.source_type);
  const workNameOf = (item: InspirationObject) =>
    item.source_work || item.title.replace(/^对标：《?/, '').replace(/》?$/, '').trim();

  const openFusionTab = (sessionId?: string) => {
    const path = sessionId ? `/fusion/${encodeURIComponent(sessionId)}` : '/fusion';
    openWorkspaceTab(navigate, path, '融合工作台', 'page:/fusion');
  };

  const [pickerItem, setPickerItem] = useState<InspirationObject | null>(null);
  /** 选择资产：未分析的对标书先提示分析（可跳过），不再把备注元数据冒充资产塞进去 */
  const toFusionWorkshop = (item: InspirationObject) => {
    if (isBenchmarkAsset(item) && !item.benchmark_analysis) {
      Modal.confirm({
        title: '这本对标书还没做对标分析',
        content: '分析后可拆出 15 项素材（商业定位/核心卖点/主角模型等）再选；直接选择只能带入书名与备注。',
        okText: '先对标分析',
        cancelText: '直接选素材',
        onOk: () => void analyzeBenchmark(item.id),
        onCancel: () => setPickerItem(item),
      });
      return;
    }
    setPickerItem(item);
  };

  /** 加入孵化：种子用结构化文本（不再种原始 JSON），成功回写去向+项目回链 */
  const handleIncubate = async () => {
    if (!detail) return;
    const name = incubateName.trim();
    if (!name) {
      message.warning('请填写孵化项目名');
      return;
    }
    setIncubating(true);
    try {
      const transforms = Array.isArray(detail.transformations) ? detail.transformations : [];
      const latestText = transformToText(transforms[transforms.length - 1]?.transformed_content);
      const project = await incubationStore.createProject();
      await incubationStore.updateProject(project.project_id, {
        project_name: name,
        selected_sources: ['inspiration'],
        source_selection_status: 'confirmed',
        source_processing_status: { inspiration: 'completed' },
        status: 'in_progress',
        current_step: 'workspace',
        current_stage: 'outline',
        stage_contents: {
          source: {
            draft: `灵感来源：《${detail.title}》\n作者备注：${detail.user_note || '（无）'}\n灵感ID：${detail.id}`,
          },
          outline: {
            draft: latestText || `（AI 理解）${detail.ai_interpretation?.development_pattern || ''}\n\n核心机制：${(detail.ai_interpretation?.mechanisms || []).join('、')}`,
          },
        },
      });
      await recordUsage(detail.id, 'incubate', { incubation_project_id: project.project_id });
      setIncubateOpen(false);
      message.success(`已创建孵化项目「${name}」，灵感内容已带入主线大纲草稿`);
      navigate(`/incubate/${project.project_id}/workspace`);
    } catch (e) {
      message.error(`创建孵化项目失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setIncubating(false);
    }
  };

  const cardIncubate = async (item: InspirationObject) => {
    if (item.incubation_project_id) {
      navigate(`/incubate/${item.incubation_project_id}/workspace`);
      return;
    }
    if (detail?.id !== item.id) {
      await store.fetchDetail(item.id);
    }
    setIncubateName(`灵感：${workNameOf(item).slice(0, 20)}`);
    setIncubateOpen(true);
  };

  // ===== 批量管理 =====
  const [batchMode, setBatchMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const exitBatch = () => {
    setBatchMode(false);
    setSelectedIds(new Set());
  };

  const handleDelete = async (id: string) => {
    const ok = await deleteObject(id);
    if (ok && detailId === id) closeDetail();
  };

  const handleBatchDelete = async () => {
    const ids = [...selectedIds];
    if (ids.length === 0) return;
    const deleted = await deleteObjectsBatch(ids);
    if (deleted > 0) {
      exitBatch();
      if (detailId && ids.includes(detailId)) closeDetail();
    }
  };

  const handleBatchFeedback = async (action: 'suppress' | 'restore' | 'dormant', label: string) => {
    const ids = [...selectedIds];
    if (ids.length === 0) return;
    const updated = await batchFeedback(ids, action);
    if (updated > 0) {
      message.success(`已${label} ${updated} 条灵感`);
      exitBatch();
    }
  };

  const selectedTitles = items.filter((i) => selectedIds.has(i.id)).map((i) => i.title);

  // ===== 相似机制簇（一条只进一个簇；条目少时默认展开，不藏新收藏） =====
  const clusters = useMemo(() => assignClusters(items), [items]);
  const [clusterOverride, setClusterOverride] = useState<Map<string, boolean>>(new Map());
  const clusterOpen = (key: string) => clusterOverride.get(key) ?? items.length <= 12;
  const toggleCluster = (key: string) => {
    setClusterOverride((prev) => {
      const next = new Map(prev);
      next.set(key, !clusterOpen(key));
      return next;
    });
  };

  // ===== 表单动作 =====
  const handleCreate = async () => {
    const values = await createForm.validateFields();
    const res = await createObject({
      title: values.title,
      user_note: values.user_note,
      evidence: values.raw_text
        ? [{ raw_text: values.raw_text, source_work_id: values.source_work_id }]
        : undefined,
    });
    if (res) {
      setCreateOpen(false);
      createForm.resetFields();
      if (res.exists) {
        message.info('这条灵感已在暂存箱中');
      } else {
        message.success('已收藏进灵感箱，AI 理解后台进行中');
        if (res.duplicate_title) message.warning('箱里已有一条同名灵感，注意区分');
        if (res.title_truncated) message.warning('标题超过 200 字，已截断保存');
        setHighlightId(res.id);
        setTimeout(() => setHighlightId(null), 4000);
      }
    }
  };

  const handleAppendEvidence = async () => {
    if (!detailId) return;
    const values = await evForm.validateFields();
    const ok = await appendEvidence(detailId, {
      raw_text: values.raw_text,
      source_work_id: values.source_work_id,
      chapter_id: values.chapter_id,
    });
    if (ok) {
      setEvOpen(false);
      evForm.resetFields();
      message.success('原文摘录已补上');
    }
  };

  const handleTransform = async () => {
    if (!detailId) return;
    const values = await transformForm.validateFields();
    const ok = await transform(detailId, {
      target_work_id: values.target_work_id,
      instruction: values.instruction,
    });
    if (ok) setTransformOpen(false);
  };

  const handleConvert = async () => {
    if (!detailId) return;
    const values = await convertForm.validateFields();
    const ok = await convert(
      detailId,
      values.target_work_id,
      undefined,
      values.use_transformation !== false,
    );
    if (ok) setConvertOpen(false);
  };

  const handleEdit = async () => {
    if (!detailId) return;
    const values = await editForm.validateFields();
    const ok = await updateObject(detailId, {
      title: values.title,
      user_note: values.user_note,
    });
    if (ok) setEditOpen(false);
  };

  const openEdit = (item: InspirationObject) => {
    if (detail?.id !== item.id) void store.fetchDetail(item.id);
    setDetailId(item.id);
    editForm.setFieldsValue({ title: item.title, user_note: item.user_note || '' });
    setEditOpen(true);
  };

  /** 反馈动作统一 toast（暂时不用/不相关/抑制/恢复/沉淀/唤醒） */
  const doFeedback = async (
    item: InspirationObject,
    action: 'ignore' | 'not_relevant' | 'suppress' | 'restore' | 'dormant',
  ) => {
    const ok = await feedback(item.id, action, {});
    if (!ok) return;
    if (action === 'ignore') message.success('好的，7 天内先不推给你（详情里可提前恢复可用）');
    if (action === 'suppress') message.success('已设为不再推荐（可在「不再推荐」页签恢复可用）');
    if (action === 'restore') {
      message.success('已恢复可用');
    }
    if (action === 'dormant') message.success('已先放一放，不再主动推荐（可在「先放一放」页签恢复可用）');
    if (action === 'not_relevant') {
      const key = `not-relevant-${item.id}`;
      message.open({
        key,
        type: 'success',
        content: (
          <Space>
            <span>已标记不相关，以后少推这类</span>
            <Button
              size="small"
              type="link"
              onClick={() => {
                message.destroy(key);
                void feedback(item.id, 'undo_not_relevant', {});
              }}
            >
              撤销
            </Button>
          </Space>
        ),
        duration: 5,
      });
    }
  };

  const hasActiveFilter = Boolean(keywordInput.trim() || sourceFilter || usageFilter || listTab !== 'all');
  const suppressedCount = counts?.suppressed ?? 0;
  const allCount = counts?.all ?? total;

  const tabLabel = (label: string, n?: number) =>
    n === undefined ? label : `${label} ${n}`;

  /* ================= 卡片（簇内/普通共用一份，不再两份 JSX） ================= */
  const renderCard = (item: InspirationObject) => {
    const usages = usagesOf(item).filter((u) => !(item.status === 'converted' && u === 'outline'));
    const analyzing = Boolean(analyzingIds[item.id]);
    const dateText = (listTab === 'recent' ? item.created_at : item.updated_at)?.slice(0, 10);
    const moreItems = [
      ...(item.status === 'dormant'
        ? [{ key: 'restore', label: '恢复可用' }]
        : item.status === 'suppressed'
          ? [{ key: 'restore', label: '恢复可用' }]
          : [{ key: 'dormant', label: '先放一放' }]),
      ...(item.status !== 'suppressed' ? [{ key: 'suppress', label: '不再推荐' }] : []),
      { key: 'transform', label: '改成我的版本' },
      { key: 'convert', label: '加入大纲' },
      { key: 'edit', label: '编辑标题/备注' },
    ];
    const onMore = async (key: string) => {
      if (key === 'restore' || key === 'dormant' || key === 'suppress') {
        await doFeedback(item, key);
      } else if (key === 'edit') {
        openEdit(item);
      } else {
        if (detail?.id !== item.id) await store.fetchDetail(item.id);
        setDetailId(item.id);
        if (key === 'transform') setTransformOpen(true);
        if (key === 'convert') openConvert();
      }
    };
    return (
      <Card
        hoverable
        size="small"
        onClick={(e) => {
          e.stopPropagation();
          if (batchMode) toggleSelect(item.id);
          else openDetail(item.id);
        }}
        title={
          <Space size={4}>
            {batchMode && (
              <Checkbox
                checked={selectedIds.has(item.id)}
                onClick={(e) => e.stopPropagation()}
                onChange={() => toggleSelect(item.id)}
              />
            )}
            <BulbOutlined />
            {item.title}
          </Space>
        }
        style={{
          // 帧率：屏外灵感卡跳过布局/绘制
          contentVisibility: 'auto',
          containIntrinsicSize: 'auto 180px',
          ...(batchMode && selectedIds.has(item.id)
            ? { borderColor: 'var(--ds-accent)', boxShadow: '0 0 0 1px var(--ds-accent)' }
            : highlightId === item.id
              ? { borderColor: 'var(--ds-success)', boxShadow: '0 0 0 2px var(--ds-success)' }
              : item.status === 'suppressed'
                ? { opacity: 0.65 }
                : undefined),
        }}
        extra={item.status !== 'active' ? <Tag color={STATUS_META[item.status]?.color}>{STATUS_META[item.status]?.label || item.status}</Tag> : undefined}
      >
        <Space orientation="vertical" size={4} style={{ width: '100%' }}>
          {item.evidence_excerpt ? (
            <Paragraph type="secondary" ellipsis={{ rows: 2 }} style={{ margin: 0 }}>
              {excerpt(item.evidence_excerpt, 140)}
            </Paragraph>
          ) : item.user_note ? (
            <Paragraph type="secondary" ellipsis={{ rows: 2 }} style={{ margin: 0 }}>
              {excerpt(item.user_note, 140)}
            </Paragraph>
          ) : (
            <Text type="secondary" style={{ fontSize: 12 }}>（无备注）</Text>
          )}
          <Space size={8} wrap>
            <Text type="secondary" style={{ fontSize: 12 }}>{sourceLabel(item.source_type)}</Text>
            {isBenchmarkAsset(item) && (
              <Tag color={item.benchmark_analysis ? 'success' : 'default'} style={{ fontSize: 11 }}>
                {item.benchmark_analysis ? '已分析' : '未分析'}
              </Tag>
            )}
            {usages.map((u) => (
              <Tag key={u} color={USAGE_META[u]?.color} style={{ fontSize: 11 }}>
                {USAGE_META[u]?.label || u}
              </Tag>
            ))}
            {item.snoozed_until && new Date(item.snoozed_until.replace(' ', 'T') + 'Z') > new Date() && (
              <Tag color="default" style={{ fontSize: 11 }}>
                先别推给我 · 至 {item.snoozed_until.slice(0, 10)}
              </Tag>
            )}
            {item.material_role && (
              <Tag color={item.material_role === 'core' ? 'red' : item.material_role === 'contrast' ? 'orange' : 'blue'} style={{ fontSize: 11 }}>
                {item.material_role === 'core' ? '核心素材' : item.material_role === 'contrast' ? '对比素材' : '参考素材'}
              </Tag>
            )}
            {(item.user_note?.startsWith('出处：') || item.source_work) && (
              <Text type="secondary" style={{ fontSize: 12 }} data-testid="inspiration-source">
                {item.user_note?.startsWith('出处：') ? item.user_note : `出处：《${item.source_work}》`}
              </Text>
            )}
            {item.ai_interpretation && <Tag color="purple" style={{ fontSize: 11 }}>AI已理解</Tag>}
            <Text type="secondary" style={{ fontSize: 12 }}>
              {listTab === 'recent' ? '收藏 ' : ''}{dateText}
            </Text>
          </Space>
          <Space size={4} wrap>
            {isBenchmarkAsset(item) && (
              <Button
                size="small"
                type="primary"
                ghost
                icon={<ExperimentOutlined />}
                loading={analyzing}
                disabled={analyzing}
                onClick={(e) => { e.stopPropagation(); void analyzeBenchmark(item.id); }}
              >
                {item.benchmark_analysis ? '重新分析' : '开始对标分析'}
              </Button>
            )}
            <Button size="small" icon={<MergeCellsOutlined />} onClick={(e) => { e.stopPropagation(); toFusionWorkshop(item); }}>
              选素材加入融合
            </Button>
            <Button size="small" icon={<RocketOutlined />} onClick={(e) => { e.stopPropagation(); void cardIncubate(item); }}>
              {item.incubation_project_id ? '打开孵化项目' : '加入孵化'}
            </Button>
            <Dropdown
              menu={{ items: moreItems, onClick: ({ key, domEvent }) => { domEvent.stopPropagation(); void onMore(key); } }}
              trigger={['click']}
            >
              <Button size="small" icon={<MoreOutlined />} onClick={(e) => e.stopPropagation()}>更多</Button>
            </Dropdown>
            <Popconfirm
              title="删除这条灵感？"
              description="将一并删除原文摘录/改写版本/使用记录，不可恢复。"
              okText="删除"
              okButtonProps={{ danger: true }}
              onConfirm={() => void handleDelete(item.id)}
            >
              <Button size="small" danger icon={<DeleteOutlined />} onClick={(e) => e.stopPropagation()}>删除</Button>
            </Popconfirm>
          </Space>
        </Space>
      </Card>
    );
  };

  /* ================= 详情 ================= */
  const renderDetail = () => {
    if (!detail) return <Spin />;
    const interp = detail.ai_interpretation;
    const bench = detail.benchmark_analysis;
    const ev = Array.isArray(detail.evidence) ? detail.evidence : [];
    const transforms = Array.isArray(detail.transformations) ? detail.transformations : [];
    const feedbacks = Array.isArray(detail.feedback) ? detail.feedback : [];
    const usages = usagesOf(detail).filter((u) => !(detail.status === 'converted' && u === 'outline'));
    const analyzing = Boolean(analyzingIds[detail.id]);
    const possibleValue = Array.isArray(interp?.possible_value)
      ? interp.possible_value.join('；')
      : interp?.possible_value;

    return (
      <Space orientation="vertical" style={{ width: '100%' }} size="middle">
        <div>
          <Text strong style={{ fontSize: 16 }}>{detail.title}</Text>
          <Space size={6} wrap style={{ marginTop: 6 }}>
            <Tag color={STATUS_META[detail.status]?.color}>
              {STATUS_META[detail.status]?.label || detail.status}
            </Tag>
            <Tag>{sourceLabel(detail.source_type)}</Tag>
            {usages.map((u) => (
              <Tag key={u} color={USAGE_META[u]?.color}>{USAGE_META[u]?.label || u}</Tag>
            ))}
          </Space>
        </div>

        {/* 去向类操作 */}
        <Card size="small" style={{ background: 'var(--ds-surface)' }}>
          <Space orientation="vertical" size={8} style={{ width: '100%' }}>
            <Space wrap>
              <Button size="small" type="primary" icon={<RocketOutlined />}
                onClick={() => void cardIncubate(detail)}>
                {detail.incubation_project_id ? '打开孵化项目' : '加入孵化'}
              </Button>
              <Button size="small" type="primary" icon={<MergeCellsOutlined />}
                onClick={() => toFusionWorkshop(detail)}>
                选素材加入融合
              </Button>
              <Button size="small" type="primary" ghost icon={<FileAddOutlined />}
                onClick={() => setTransformOpen(true)}>
                改成我的版本
              </Button>
              <Button size="small" icon={<ThunderboltOutlined />}
                onClick={openConvert}>
                加入大纲
              </Button>
              {isBenchmarkAsset(detail) && (
                <Button size="small" type="primary" ghost icon={<ExperimentOutlined />}
                  loading={analyzing} disabled={analyzing}
                  onClick={() => void analyzeBenchmark(detail.id)}>
                  {detail.benchmark_analysis ? '重新对标分析' : '开始对标分析'}
                </Button>
              )}
            </Space>
            {/* 管理类操作 */}
            <Space wrap>
              <Button size="small" icon={<EditOutlined />} onClick={() => openEdit(detail)}>
                编辑
              </Button>
              <Button size="small" icon={<RedoOutlined />} onClick={() => setEvOpen(true)}>
                补原文摘录
              </Button>
              {detail.snoozed_until && new Date(detail.snoozed_until.replace(' ', 'T') + 'Z') > new Date() ? (
                <Button size="small" type="primary" ghost onClick={() => void doFeedback(detail, 'restore')}>
                  现在就恢复可用（原定 {detail.snoozed_until.slice(0, 10)} 后再推）
                </Button>
              ) : (
                <Button size="small" onClick={() => void doFeedback(detail, 'ignore')}>
                  先别推给我（7 天）
                </Button>
              )}
              <Button size="small" danger onClick={() => void doFeedback(detail, 'not_relevant')}>
                不相关
              </Button>
              {detail.status === 'dormant' && (
                <Button size="small" icon={<RollbackOutlined />}
                  onClick={() => void doFeedback(detail, 'restore')}>
                  恢复可用
                </Button>
              )}
              {detail.status !== 'dormant' && detail.status !== 'suppressed' && (
                <Button size="small" onClick={() => void doFeedback(detail, 'dormant')}>
                  先放一放
                </Button>
              )}
              {detail.status !== 'suppressed' && (
                <Popconfirm
                  title="标记为不再推荐？"
                  description="之后不会再主动推荐这条灵感（可在「不再推荐」页签恢复可用）。"
                  onConfirm={() => void doFeedback(detail, 'suppress')}
                >
                  <Button size="small" danger icon={<StopOutlined />}>不再推荐</Button>
                </Popconfirm>
              )}
              {detail.status === 'suppressed' && (
                <Button size="small" type="primary" icon={<RollbackOutlined />}
                  onClick={() => void doFeedback(detail, 'restore')}>
                  恢复可用
                </Button>
              )}
              <Popconfirm
                title="删除这条灵感？"
                description="将一并删除原文摘录/改写版本/使用记录，不可恢复。"
                okText="删除"
                okButtonProps={{ danger: true }}
                onConfirm={() => void handleDelete(detail.id)}
              >
                <Button size="small" danger icon={<DeleteOutlined />}>删除</Button>
              </Popconfirm>
            </Space>
          </Space>
        </Card>

        <Descriptions
          size="small"
          column={2}
          bordered
          items={[
            { key: 'status', label: '状态', children: <Tag color={STATUS_META[detail.status]?.color}>{STATUS_META[detail.status]?.label || detail.status}</Tag> },
            { key: 'source', label: '来源', children: sourceLabel(detail.source_type) },
            { key: 'type', label: '类型', children: isBenchmarkAsset(detail) ? <Tag color="geekblue">对标作品</Tag> : <Tag>个人灵感</Tag> },
            { key: 'analyzed', label: '对标分析', children: isBenchmarkAsset(detail) ? (
              <Tag color={detail.benchmark_analysis ? 'success' : 'default'}>{detail.benchmark_analysis ? '已分析' : '未分析'}</Tag>
            ) : '-' },
            { key: 'weight', label: '推荐优先级', children: `${Math.round((detail.feedback_weight ?? 1) * 100)}%（标「不相关」会降低）` },
            { key: 'created', label: '收藏时间', children: detail.created_at || '-' },
            { key: 'updated', label: '更新时间', children: detail.updated_at || '-' },
          ]}
        />
        {detail.user_note && (
          <Alert type="info" showIcon title="作者备注" description={detail.user_note} />
        )}

        {/* AI 理解层（独立 JSON，失败为 null，可重新理解） */}
        <Card
          size="small"
          title="AI 理解"
          extra={interp ? (
            <Button size="small" type="link" onClick={() => void reinterpret(detail.id)}>
              重新理解
            </Button>
          ) : undefined}
        >
          {interp ? (
            <Space orientation="vertical" size="small" style={{ width: '100%' }}>
              <div>
                <Text strong>场景：</Text>
                <Text>{interp.scene || '-'}</Text>
              </div>
              {Array.isArray(interp.entities) && interp.entities.length > 0 && (
                <div><Text strong>相关实体：</Text>{interp.entities.map((e) => <Tag key={e} style={{ marginInlineEnd: 4 }}>{e}</Tag>)}</div>
              )}
              {Array.isArray(interp.mechanisms) && interp.mechanisms.length > 0 && (
                <div><Text strong>核心机制：</Text>{interp.mechanisms.map((m, i) => <Tag key={i} color="purple" style={{ marginInlineEnd: 4 }}>{m}</Tag>)}</div>
              )}
              {Array.isArray(interp.narrative_functions) && interp.narrative_functions.length > 0 && (
                <div><Text strong>叙事功能：</Text>{interp.narrative_functions.join('、')}</div>
              )}
              {interp.development_pattern && (
                <div><Text strong>发展模式：</Text><Text>{interp.development_pattern}</Text></div>
              )}
              {possibleValue && (
                <div><Text strong>潜在价值：</Text><Text>{possibleValue}</Text></div>
              )}
            </Space>
          ) : (
            <Space orientation="vertical" size="small">
              <Text type="secondary">暂无 AI 理解（模型不可用时收藏不受影响）</Text>
              <Button size="small" onClick={() => void reinterpret(detail.id)}>重新 AI 理解</Button>
            </Space>
          )}
        </Card>

        {isBenchmarkAsset(detail) && (
          <Card
            size="small"
            title="对标分析（市场参考样本）"
            extra={detail.benchmark_analysis ? (
              <Text type="secondary" style={{ fontSize: 12 }}>分析于 {detail.benchmark_analysis._analyzed_at || '-'}</Text>
            ) : undefined}
          >
            {bench ? (
              <Space orientation="vertical" size={10} style={{ width: '100%' }}>
                {BENCHMARK_LABELS.map((f) => {
                  const value = bench[f.key as keyof typeof bench];
                  if (value === undefined || value === null || value === '') return null;
                  return (
                    <div key={f.key}>
                      <Text strong style={{ fontSize: 12 }}>{f.label}：</Text>
                      {f.list && Array.isArray(value) ? (
                        <Space size={4} wrap style={{ display: 'inline-flex' }}>
                          {(value as unknown as string[]).map((v, i) => (
                            <Tag key={i} style={{ fontSize: 12, whiteSpace: 'normal', lineHeight: '20px', paddingInline: 8 }}>{v}</Tag>
                          ))}
                        </Space>
                      ) : (
                        <Text style={{ fontSize: 12 }}>{String(value)}</Text>
                      )}
                    </div>
                  );
                })}
                <Alert
                  type="warning"
                  showIcon
                  title="使用纪律"
                  description="对标作品仅作为市场/创作参考，用于提炼可借鉴机制，不复制原作内容。"
                />
              </Space>
            ) : (
              <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
                <Text type="secondary">该对标作品尚未分析。点击「开始对标分析」生成 15 项市场对标素材。</Text>
                <Button
                  size="small"
                  type="primary"
                  icon={<ExperimentOutlined />}
                  loading={analyzing}
                  disabled={analyzing}
                  onClick={() => void analyzeBenchmark(detail.id)}
                >
                  开始对标分析
                </Button>
              </Space>
            )}
          </Card>
        )}

        <Card
          size="small"
          title={`原文摘录（${ev.length}）`}
          extra={<Button size="small" type="link" onClick={() => setEvOpen(true)}>追加</Button>}
        >
          {ev.length === 0 ? (
            <EmptyState icon="library" title="暂无原文摘录" size="compact" />
          ) : (
            <Space orientation="vertical" size="small" style={{ width: '100%' }}>
              {ev.map((e, i) => (
                <Card key={e.id} size="small" style={{ background: 'var(--ds-canvas)' }}>
                  <Space orientation="vertical" size={2} style={{ width: '100%' }}>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      #{i + 1} 来源：{e.source_work_id || '手动'} {e.chapter_id ? `/ 第${e.chapter_id}章` : ''}
                    </Text>
                    <Paragraph style={{ margin: 0 }}>{e.raw_text}</Paragraph>
                    {e.context_before && <Text type="secondary" style={{ fontSize: 12 }}>上文：{excerpt(e.context_before, 60)}</Text>}
                    {e.context_after && <Text type="secondary" style={{ fontSize: 12 }}>下文：{excerpt(e.context_after, 60)}</Text>}
                  </Space>
                </Card>
              ))}
            </Space>
          )}
        </Card>

        {/* 魔改版本（结构化渲染，不再露原始 JSON） */}
        <Card size="small" title={`我的改写版本（${transforms.length}）`}>
          {transforms.length === 0 ? (
            <Text type="secondary">尚未生成改写版本。点击「改成我的版本」生成一个属于你的版本。</Text>
          ) : (
            <Space orientation="vertical" size="small" style={{ width: '100%' }}>
              {transforms.map((t) => {
                const parsed = parseTransformContent(t.transformed_content);
                return (
                  <Card key={t.id} size="small" style={{ background: 'var(--ds-accent-soft)' }}>
                    <Space orientation="vertical" size={4} style={{ width: '100%' }}>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        目标作品：{t.target_work_id || '-'} / 状态：{t.status} / {t.created_at}
                      </Text>
                      {parsed.mechanism && (
                        <div><Text strong>核心机制：</Text><Text>{parsed.mechanism}</Text></div>
                      )}
                      {parsed.plans.map((plan, i) => (
                        <div key={i}>
                          <Text strong>方案{i + 1}《{plan.title}》</Text>
                          <Paragraph style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{plan.content}</Paragraph>
                        </div>
                      ))}
                      {parsed.plain && (
                        <Paragraph style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{parsed.plain}</Paragraph>
                      )}
                    </Space>
                  </Card>
                );
              })}
            </Space>
          )}
        </Card>

        {feedbacks.length > 0 && (
          <Card size="small" title={`行为反馈（${feedbacks.length}）`}>
            <Space orientation="vertical" size={2} style={{ width: '100%' }}>
              {feedbacks.slice(0, 10).map((f, i) => {
                const ctx = feedbackContextText(f.context);
                return (
                  <Text key={i} style={{ fontSize: 12 }}>
                    <Tag>{FEEDBACK_LABELS[f.action] || f.action}</Tag>
                    {f.created_at}
                    {ctx ? ` · ${ctx}` : ''}
                  </Text>
                );
              })}
            </Space>
          </Card>
        )}
      </Space>
    );
  };

  /* ================= 空态三态 ================= */
  const renderEmpty = () => {
    /* 空态与熔书库/榜单同形态（EmptyState：图标+一句+主行动），不再套虚线大白卡 */
    if ((counts?.total_all ?? 0) === 0 && !hasActiveFilter) {
      return (
        <EmptyState
          icon="lightbulb"
          title="暂无灵感"
          description="可手动收藏金句/设定，或从 AI 扫榜、阅读器中一键收集"
          action={(
            <Space wrap>
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
                收藏第一条灵感
              </Button>
              <Button onClick={() => navigate('/market')}>去 AI 扫榜找素材</Button>
              <Button onClick={() => navigate('/')}>去书架打开作品收藏</Button>
            </Space>
          )}
        />
      );
    }
    if (listTab === 'all' && allCount === 0 && suppressedCount > 0 && !keywordInput.trim() && !sourceFilter && !usageFilter) {
      return (
        <EmptyState
          icon="lightbulb"
          title={`箱里只有 ${suppressedCount} 条「不再推荐」的灵感`}
          description="「全部」不含它们"
          action={<Button type="primary" onClick={() => setListTab('suppressed')}>查看不再推荐</Button>}
        />
      );
    }
    return (
      <EmptyState
        icon="lightbulb"
        title="当前页签/筛选下没有灵感"
        action={<Button onClick={clearFilters}>清除筛选</Button>}
      />
    );
  };

  return (
    <div style={{ padding: '20px 24px 48px' }}>
      <PageHeader
        eyebrow="素材与灵感"
        title="灵感暂存箱"
        description={`共 ${allCount} 条灵感，随手收藏的金句、桥段与设定${suppressedCount > 0 ? `（不含不再推荐的 ${suppressedCount} 条）` : ''}`}
        actions={
          <Space>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>收藏灵感</Button>
          </Space>
        }
      />

      <Tabs
        activeKey={pageTab}
        onChange={setPageTab}
        items={[
          { key: 'mine', label: '我的灵感' },
          { key: 'plot', label: '剧情库（卡文时找剧情）' },
        ]}
      />

      {pageTab === 'plot' ? (
        <PlotLibraryPanel />
      ) : (
        <>
      <Tabs
        activeKey={listTab}
        onChange={(k) => {
          setListTab(k as ListTab);
          closeDetail();
          exitBatch();
        }}
        items={[
          { key: 'all', label: tabLabel('全部', counts?.all) },
          { key: 'recent', label: '最近收藏' },
          { key: 'used', label: tabLabel('已使用', counts?.used) },
          { key: 'converted', label: tabLabel('已用上', counts?.converted) },
          { key: 'dormant', label: tabLabel('先放一放', counts?.dormant) },
          { key: 'suppressed', label: tabLabel('不再推荐', counts?.suppressed) },
        ]}
      />

      <Space style={{ marginBottom: 16 }} wrap>
        <Input.Search
          placeholder="搜标题/备注/原文，也能按意思找相近的"
          allowClear
          style={{ width: 300 }}
          value={keywordInput}
          onChange={(e) => onKeywordChange(e.target.value)}
          onSearch={(v) => void fetchList({ keyword: v.trim() })}
        />
        <Select
          style={{ width: 150 }}
          value={sourceFilter}
          onChange={setSourceFilter}
          options={SOURCE_FILTERS}
        />
        <Select
          style={{ width: 140 }}
          value={usageFilter}
          onChange={setUsageFilter}
          options={USAGE_FILTERS}
        />
        <Button icon={<MergeCellsOutlined />} onClick={() => openFusionTab()}>
          融合工作台
        </Button>
        <Button
          icon={batchMode ? <StopOutlined /> : <CheckSquareOutlined />}
          onClick={() => { if (batchMode) exitBatch(); else setBatchMode(true); }}
        >
          {batchMode ? '退出批量' : '批量管理'}
        </Button>
        {hasActiveFilter && (
          <Button type="link" onClick={clearFilters}>清除筛选</Button>
        )}
      </Space>

      {batchMode && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          title={
            <Space wrap>
              <span>已选 <Text strong>{selectedIds.size}</Text> 项</span>
              <Button size="small" type="link" onClick={() => setSelectedIds(new Set(items.map((i) => i.id)))}>
                全选当前可见（{items.length}）
              </Button>
              <Button size="small" disabled={selectedIds.size === 0}
                onClick={() => void handleBatchFeedback('dormant', '先放一放')}>
                批量先放一放
              </Button>
              <Button size="small" disabled={selectedIds.size === 0}
                onClick={() => void handleBatchFeedback('suppress', '不再推荐')}>
                批量不再推荐
              </Button>
              <Button size="small" disabled={selectedIds.size === 0}
                onClick={() => void handleBatchFeedback('restore', '恢复可用')}>
                批量恢复可用
              </Button>
              <Popconfirm
                title={`删除选中的 ${selectedIds.size} 条灵感？`}
                description={
                  <div style={{ maxWidth: 360 }}>
                    <div>将一并删除原文摘录/改写版本/使用记录，不可恢复。</div>
                    <div style={{ marginTop: 4 }}>
                      {selectedTitles.slice(0, 10).join('、')}
                      {selectedTitles.length > 10 ? ` 等 ${selectedTitles.length} 条` : ''}
                    </div>
                  </div>
                }
                okText="删除"
                okButtonProps={{ danger: true }}
                onConfirm={() => void handleBatchDelete()}
                disabled={selectedIds.size === 0}
              >
                <Button size="small" danger icon={<DeleteOutlined />} disabled={selectedIds.size === 0}>
                  删除选中
                </Button>
              </Popconfirm>
              <Button size="small" onClick={exitBatch}>取消</Button>
              <Text type="secondary" style={{ fontSize: 12 }}>删除与单删一致，需设备密钥确认</Text>
            </Space>
          }
        />
      )}

      <InlineSplitPanel
        testId="inspiration-box-split"
        detailOpen={detailOpen}
        detailTitle="灵感详情"
        onCloseDetail={closeDetail}
        detailWidth="min(540px, 46%)"
        detailContent={renderDetail()}
      >
        {loading ? (
          <div style={{ textAlign: 'center', padding: 48 }}><Spin size="large" /></div>
        ) : items.length === 0 ? (
          renderEmpty()
        ) : (
          <Space orientation="vertical" style={{ width: '100%' }} size="middle">
            {clusters.groups.map((group) => {
              const isOpen = clusterOpen(group.key);
              return (
                <Card
                  key={group.key}
                  size="small"
                  style={{ background: 'var(--ds-surface)', borderColor: 'var(--ds-border)' }}
                  title={
                    <Space size={6} wrap>
                      <BulbOutlined style={{ color: 'var(--ds-accent)' }} />
                      <Text strong>相似机制：「{group.label}」</Text>
                      <Tag color="purple">{group.items.length} 条变体</Tag>
                      <Button size="small" type="link" onClick={() => toggleCluster(group.key)}>
                        {isOpen ? '收起' : '展开'}
                      </Button>
                    </Space>
                  }
                >
                  {!isOpen ? (
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      已收起：{group.items.map((it) => it.title).slice(0, 4).join('、')}
                      {group.items.length > 4 ? ` 等 ${group.items.length} 条` : ''}
                    </Text>
                  ) : (
                    <Row gutter={[12, 12]}>
                      {group.items.map((item) => (
                        <Col key={item.id} xs={24} sm={12}>{renderCard(item)}</Col>
                      ))}
                    </Row>
                  )}
                </Card>
              );
            })}
            <Row gutter={[16, 16]}>
              {clusters.singles.map((item) => (
                <Col key={item.id} xs={24} sm={12} lg={8}>{renderCard(item)}</Col>
              ))}
            </Row>
            <div style={{ textAlign: 'center', padding: '8px 0' }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                已显示 {items.length} / 共 {total} 条
              </Text>
              {items.length < total && (
                <div style={{ marginTop: 8 }}>
                  <Button loading={loadingMore} onClick={() => void loadMore()}>
                    加载更多
                  </Button>
                </div>
              )}
            </div>
          </Space>
        )}
      </InlineSplitPanel>

        </>
      )}

      {/* 新建灵感 Modal */}
      <Modal
        title="收藏灵感"
        open={createOpen}
        onOk={() => void handleCreate()}
        onCancel={() => { setCreateOpen(false); createForm.resetFields(); }}
        confirmLoading={creating}
        okText="收藏"
        cancelText="取消"
      >
        <Form form={createForm} layout="vertical">
          <Form.Item name="title" label="灵感标题" rules={[{ required: true, message: '请输入标题' }]}>
            <Input placeholder="一句话概括这个灵感，如：神秘古剑的成长线" maxLength={200} showCount />
          </Form.Item>
          <Form.Item name="user_note" label="备注（可选）">
            <Input.TextArea rows={2} placeholder="为什么值得留下 / 想怎么用" />
          </Form.Item>
          <Divider style={{ margin: '8px 0' }} plain>附带原文摘录（可选，推荐）</Divider>
          <Form.Item name="raw_text" label="原文摘录">
            <Input.TextArea rows={3} placeholder="从书中选中的文字 / 复制的片段" />
          </Form.Item>
          <Form.Item name="source_work_id" label="来源作品">
            <Input placeholder="如《斗破苍穹》或自己的作品名，可留空" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 编辑 Modal */}
      <Modal
        title="编辑灵感"
        open={editOpen}
        onOk={() => void handleEdit()}
        onCancel={() => setEditOpen(false)}
        okText="保存"
        cancelText="取消"
      >
        <Form form={editForm} layout="vertical">
          <Form.Item name="title" label="灵感标题" rules={[{ required: true, message: '请输入标题' }]}>
            <Input maxLength={200} showCount />
          </Form.Item>
          <Form.Item name="user_note" label="备注">
            <Input.TextArea rows={3} placeholder="为什么值得留下 / 想怎么用" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 追加证据 Modal */}
      <Modal
        title="补原文摘录（跨章节收藏同一个东西）"
        open={evOpen}
        onOk={() => void handleAppendEvidence()}
        onCancel={() => { setEvOpen(false); evForm.resetFields(); }}
        okText="追加"
        cancelText="取消"
      >
        <Form form={evForm} layout="vertical">
          <Form.Item name="raw_text" label="原文摘录" rules={[{ required: true, message: '请输入原文' }]}>
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="source_work_id" label="来源作品">
            <Input />
          </Form.Item>
          <Form.Item name="chapter_id" label="章节">
            <Input />
          </Form.Item>
        </Form>
      </Modal>

      {/* 魔改 Modal */}
      <Modal
        title="改成我的版本（不覆盖原灵感）"
        open={transformOpen}
        onOk={() => void handleTransform()}
        onCancel={() => { setTransformOpen(false); transformForm.resetFields(); }}
        confirmLoading={transforming}
        okText="生成我的版本"
        cancelText="取消"
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          title="AI 会把核心机制改成适合你作品的版本；原灵感与原文摘录不会被改动。"
        />
        <Form form={transformForm} layout="vertical">
          <Form.Item name="target_work_id" label="目标作品（可选）">
            <Select
              allowClear
              showSearch
              placeholder="选择我的作品，留空为通用转译"
              filterOption={pinyinFilterOption}
              options={novels.map((n) => ({ value: n.id, label: n.title }))}
            />
          </Form.Item>
          <Form.Item name="instruction" label="附加要求（可选）">
            <Input.TextArea rows={2} placeholder="如：改成悬疑基调 / 换主角性别" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 转大纲 Modal：选真实作品 + 默认带最新魔改 */}
      <Modal
        title="加入大纲"
        open={convertOpen}
        onOk={() => void handleConvert()}
        onCancel={() => { setConvertOpen(false); convertForm.resetFields(); }}
        confirmLoading={converting}
        okText="加入大纲"
        cancelText="取消"
      >
        <Form form={convertForm} layout="vertical" initialValues={{ use_transformation: true, target_work_id: novels.length === 1 ? novels[0].id : undefined }}>
          <Form.Item
            name="target_work_id"
            label="目标作品"
            rules={[{ required: true, message: '请选择目标作品' }]}
          >
            <Select
              showSearch
              placeholder={novels.length > 0 ? '选择要加入大纲的作品' : '暂无作品，请先在书架创建作品'}
              filterOption={pinyinFilterOption}
              options={novels.map((n) => ({ value: n.id, label: n.title }))}
            />
          </Form.Item>
          {(detail?.transformations?.length ?? 0) > 0 ? (
            <Form.Item name="use_transformation" valuePropName="checked">
              <Checkbox>带入最新改写版本（共 {detail?.transformations?.length} 个版本，取最新）</Checkbox>
            </Form.Item>
          ) : (
            <Alert type="info" showIcon title="尚无改写版本，将把灵感备注/标题加入大纲" />
          )}
        </Form>
      </Modal>

      {/* 加入孵化中心 Modal */}
      <Modal
        title="加入孵化中心"
        open={incubateOpen}
        onOk={() => void handleIncubate()}
        onCancel={() => setIncubateOpen(false)}
        confirmLoading={incubating}
        okText={detail?.incubation_project_id ? '仍要新建孵化项目' : '创建孵化项目'}
        cancelText="取消"
      >
        {detail?.incubation_project_id && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            title="这条灵感已进过孵化"
            description="再次加入会新建一个孵化项目；也可以取消后点「打开孵化项目」回到已有项目。"
          />
        )}
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          title="将灵感（含最新改写版本）作为新孵化项目的故事来源，带入主线大纲草稿；原灵感不会被改动。"
        />
        <Form layout="vertical">
          <Form.Item label="孵化项目名" required>
            <Input
              value={incubateName}
              onChange={(e) => setIncubateName(e.target.value)}
              placeholder="如：新书《逆鳞剑尊》孵化"
            />
          </Form.Item>
        </Form>
      </Modal>

      <AssetPickerDrawer
        item={pickerItem}
        onClose={() => setPickerItem(null)}
        onOpenFusion={(sid) => openFusionTab(sid)}
      />
    </div>
  );
}

/* ================= 选择资产 Drawer（Asset Picker） =================
 * 把一个灵感对象展开为候选创作资产清单，作者勾选后加入融合工作台；
 * 加入成功回写去向 fusion（已使用口径）。
 */

const RECOMMENDED_BENCH_FIELDS = new Set([
  'business_positioning',
  'core_selling_points',
  'protagonist_model',
]);

function AssetPickerDrawer({ item, onClose, onOpenFusion }: {
  item: InspirationObject | null;
  onClose: () => void;
  onOpenFusion: (sessionId?: string) => void;
}) {
  const fusionStore = useFusionStore();
  const recordUsage = useInspirationBoxStore((s) => s.recordUsage);
  const { sessions, sessionsLoaded, loadSessions } = fusionStore;
  const [candidates, setCandidates] = useState<ReturnType<typeof assetCandidatesFromObject>>([]);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [targetSessionId, setTargetSessionId] = useState('');
  const [newName, setNewName] = useState('');
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!item) return;
    const cands = assetCandidatesFromObject(item);
    setCandidates(cands);
    const hasBenchField = cands.some((c) => !!c.asset.benchmark_field);
    if (hasBenchField) {
      const recommended = cands.filter((c) => c.asset.benchmark_field && RECOMMENDED_BENCH_FIELDS.has(c.asset.benchmark_field));
      setChecked(new Set((recommended.length > 0 ? recommended : cands).map((c) => c.key)));
    } else {
      setChecked(new Set(cands.map((c) => c.key)));
    }
    setTargetSessionId('');
    setNewName('');
    if (!sessionsLoaded) {
      void loadSessions();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [item]);

  const toggle = (key: string) => {
    setChecked((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key); else next.add(key);
      return next;
    });
  };

  const selectedAssets = candidates.filter((c) => checked.has(c.key));

  const handleSubmit = async () => {
    if (!item) return;
    if (selectedAssets.length === 0) {
      message.warning('请至少勾选一项素材');
      return;
    }
    const assets = selectedAssets.map((c) => c.asset);
    setSubmitting(true);
    try {
      let added = 0;
      let skipped = 0;
      let sid: string | null = null;
      if (targetSessionId) {
        await fusionStore.openSession(targetSessionId);
        for (const a of assets) {
          const { asset, duplicate } = await fusionStore.addAsset(a);
          if (asset) {
            if (duplicate) skipped += 1;
            else added += 1;
          }
        }
        sid = targetSessionId;
      } else {
        const name = newName.trim() || `融合：${(item.source_work || item.title).slice(0, 20)}`;
        const session = await fusionStore.createSession(name, assets);
        if (session) {
          added = selectedAssets.length;
          sid = session.id;
        }
      }
      if ((added > 0 || skipped > 0) && sid) {
        // 真进过融合才回写去向（此前 usage=fusion 只等于扫榜收藏过）
        await recordUsage(item.id, 'fusion', { fusion_session_id: sid });
        message.success(
          skipped > 0 && added > 0
            ? `已加入融合工作台 ${added} 项素材，${skipped} 项已在当前融合方案中`
            : skipped > 0
              ? '所选素材均已在当前融合方案中'
              : `已加入融合工作台 ${added} 项素材`,
        );
        onClose();
        onOpenFusion(sid);
      } else {
        message.error('加入融合工作台失败');
      }
    } catch (err) {
      console.error('[选择资产] 加入融合工作台失败:', err);
      message.error('加入融合工作台失败，请稍后重试');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      destroyOnHidden
      centered
      title="选素材 → 加入融合工作台"
      open={!!item}
      onCancel={onClose}
      width={560}
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button
            type="primary"
            icon={<CheckSquareOutlined />}
            loading={submitting}
            disabled={selectedAssets.length === 0}
            onClick={() => void handleSubmit()}
          >
            加入融合工作台（{selectedAssets.length}）
          </Button>
        </Space>
      }
    >
      {item && (
        <Space orientation="vertical" style={{ width: '100%' }} size="middle">
          <Alert
            type="info"
            showIcon
            description={`「${item.title}」可拆成以下素材。已按 AI 推荐默认勾选核心三项（商业定位/核心卖点/主角模型），其余按需勾选，勾选后才会加入融合工作台。`}
          />
          {candidates.length === 0 ? (
            <EmptyState icon="library" title="该灵感暂无可拆的素材（对标分析后即有 15 项可拆）" size="compact" />
          ) : (
            <Space orientation="vertical" style={{ width: '100%' }} size="small">
              {candidates.map((c) => {
                const isRecommended = !!c.asset.benchmark_field && RECOMMENDED_BENCH_FIELDS.has(c.asset.benchmark_field);
                return (
                  <Card
                    key={c.key}
                    size="small"
                    onClick={() => toggle(c.key)}
                    style={{
                      cursor: 'pointer',
                      background: checked.has(c.key) ? 'var(--ds-success-soft)' : 'var(--ds-surface)',
                      borderColor: isRecommended ? 'var(--ds-success)' : checked.has(c.key) ? 'var(--ds-success)' : undefined,
                    }}
                  >
                    <Space orientation="vertical" size={4} style={{ width: '100%' }}>
                      <Space wrap>
                        <Checkbox
                          checked={checked.has(c.key)}
                          onChange={(e) => { e.stopPropagation(); toggle(c.key); }}
                        />
                        <Text strong>{c.asset.title}</Text>
                        {isRecommended && <Tag color="green">AI 推荐</Tag>}
                        <Tag color="geekblue">{c.asset_type_label}</Tag>
                        {c.asset.benchmark_field && <Tag color="gold">对标字段</Tag>}
                      </Space>
                      <Text type="secondary" style={{ fontSize: 12, whiteSpace: 'pre-wrap', display: 'block' }}>
                        {excerpt(c.asset.content || '', 120)}
                      </Text>
                    </Space>
                  </Card>
                );
              })}
            </Space>
          )}

          <Divider style={{ margin: '8px 0' }} plain>目标融合工作台</Divider>
          <Space orientation="vertical" style={{ width: '100%' }}>
            {sessions.length > 0 && (
              <Select
                placeholder="选择已有工作台（默认新建）"
                style={{ width: '100%' }}
                allowClear
                value={targetSessionId || undefined}
                onChange={(v) => setTargetSessionId(v ?? '')}
                options={sessions.map((s: FusionSession) => ({ value: s.id, label: s.name }))}
              />
            )}
            <Input
              placeholder="新工作台名称（如：都市异能融合方案）"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              disabled={!!targetSessionId}
            />
          </Space>
        </Space>
      )}
    </Modal>
  );
}

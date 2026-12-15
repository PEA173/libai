/**
 * 灵感暂存箱（冻结工程链 MVP）
 * 零阻碍收藏 → 多证据 → AI 理解（独立层）→ 静默召回 → 魔改 → 转大纲 闭环
 * 数据层 4 表：对象 / 证据 / 变换 / 反馈；AI 理解独立 JSON，AI 挂掉收藏仍成功
 */
import { useEffect, useMemo, useState, useCallback } from 'react';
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
  Empty,
  Spin,
  Divider,
  Select,
  Alert,
  Descriptions,
  Tabs,
  Checkbox,
} from 'antd';
import {
  PlusOutlined,
  SearchOutlined,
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
} from '@ant-design/icons';
import { useInspirationBoxStore } from '../../stores/useInspirationBoxStore';
import { useIncubationStore } from '../../stores/useIncubationStore';
import { useFusionStore } from '../../stores/useFusionStore';
import { assetCandidatesFromObject } from '../../utils/fusionAssetMapper';
import type { FusionSession } from '../../api/fusion';
import type { InspirationObject } from '../../api/inspirationBox';
import { PageHeader } from '../../design-system';
import { SOURCE_FILTERS, SOURCE_PARAM } from './inspirationSources';

const { Text, Paragraph } = Typography;

const STATUS_META: Record<string, { label: string; color: string }> = {
  active: { label: '活跃', color: 'green' },
  dormant: { label: '休眠', color: 'orange' },
  converted: { label: '已转化', color: 'blue' },
  suppressed: { label: '不再推荐', color: 'default' },
};

const SOURCE_META: Record<string, string> = {
  manual: '我的灵感',
  imported_work: '来自作品',
  ai_generated: 'AI 生成',
  analysis_result: '分析结果',
  mixed: '混合来源',
  reading: '阅读收藏',
  ai_reader: 'AI-Reader 分析',
  ranking: 'AI扫榜对标',
  book_analysis: '拆书分析',
  fusion_result: '融合结果',
};

/** 创作资产用途徽标：''=待处理不显示 */
const USAGE_META: Record<string, { label: string; color: string }> = {
  incubate: { label: '已进孵化', color: 'blue' },
  fusion: { label: '进入融合', color: 'purple' },
  outline: { label: '已转大纲', color: 'cyan' },
};

/* 来源筛选选项搬到了 ../inspirationSources（T-368）：左栏的分类导航与这里这个下拉
   必须是**同一份清单**，否则会出现「左栏点得到、下拉里没有」的两套分类。 */

/** 用途筛选选项（创作资产去向） */
const USAGE_FILTERS: Array<{ value: string; label: string }> = [
  { value: '', label: '全部用途' },
  { value: 'pending', label: '待处理' },
  { value: 'incubate', label: '已进孵化' },
  { value: 'fusion', label: '进入融合' },
  { value: 'outline', label: '已转大纲' },
];

/** 市场参考样本来源（收藏的是别人的书 = 对标作品，不是作者本人灵感） */
const BENCHMARK_SOURCES = new Set(['ranking', 'book_analysis', 'ai_reader']);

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

/** 展示证据文本摘要 */
function excerpt(text: string, max = 120): string {
  const t = (text || '').replace(/\s+/g, ' ').trim();
  return t.length > max ? `${t.slice(0, max)}…` : t;
}

/** 解析反馈 context 字符串为对象 */
function parseContext(raw: string): Record<string, unknown> {
  try {
    const obj = JSON.parse(raw || '{}');
    return typeof obj === 'object' && obj !== null ? obj : {};
  } catch {
    return {};
  }
}

export default function InspirationBox() {
  const store = useInspirationBoxStore();
  const {
    items, total, loading, keyword, statusFilter, detail,
    creating, transforming, converting, analyzingBenchmark,
    fetchList, fetchDetail, createObject, appendEvidence, feedback, transform, convert, search, analyzeBenchmark,
    deleteObject, deleteObjectsBatch,
  } = store;

  // 新建 Modal
  const [createOpen, setCreateOpen] = useState(false);
  const [createForm] = Form.useForm();
  // 详情 Drawer
  const [detailId, setDetailId] = useState<string | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  // 追加证据 Modal
  const [evOpen, setEvOpen] = useState(false);
  const [evForm] = Form.useForm();
  // 魔改 Modal
  const [transformOpen, setTransformOpen] = useState(false);
  const [transformForm] = Form.useForm();
  // 转大纲 Modal
  const [convertOpen, setConvertOpen] = useState(false);
  const [convertForm] = Form.useForm();
  // 主动搜索面板
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<Array<{ id: string; title: string; reason: string; evidence_excerpt: string; source_work_id: string; chapter_id: string }>>([]);
  const [searching, setSearching] = useState(false);
  // 支持 /inspirations?open=ID 直达详情（编辑器召回区点击条目进入）
  const [searchParams, setSearchParams] = useSearchParams();
  // 加入孵化中心
  const navigate = useNavigate();
  const incubationStore = useIncubationStore();
  const [incubateOpen, setIncubateOpen] = useState(false);
  const [incubating, setIncubating] = useState(false);
  const [incubateName, setIncubateName] = useState('');

  /** 把灵感魔改结果种子化进孵化中心（复用 IndexedDB 孵化项目结构，不新造表） */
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
      const latestTransform = transforms[transforms.length - 1]?.transformed_content || '';
      const project = await incubationStore.createProject();
      // 种子化：来源说明 + 灵感内容（故事核心草稿），不覆盖作者后续编辑；
      // source_selection_status=confirmed 使「加入孵化」直达工作区（IncubationWorkspace 门禁要求）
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
            draft: latestTransform || `（AI 理解）${detail.ai_interpretation?.development_pattern || ''}\n\n核心机制：${(detail.ai_interpretation?.mechanisms || []).join('、')}`,
          },
        },
      });
      setIncubateOpen(false);
      message.success(`已创建孵化项目「${name}」，灵感内容已带入主线大纲草稿`);
      navigate(`/incubate/${project.project_id}/workspace`);
    } catch (e) {
      message.error(`创建孵化项目失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setIncubating(false);
    }
  };

  /** 对标作品判定：收藏的是市场参考样本（别人的书），不是作者本人灵感 */
  const isBenchmarkAsset = (item: InspirationObject) => BENCHMARK_SOURCES.has(item.source_type);

  /** 取作品名（优先 source_work，回落标题去「对标：」前缀） */
  const workNameOf = (item: InspirationObject) =>
    item.source_work || item.title.replace(/^对标：《?/, '').replace(/》?$/, '').trim();

  /** 卡片「加入孵化」：先确保 detail 是当前资产再弹确认（handleIncubate 依赖 store.detail） */
  const cardIncubate = async (item: InspirationObject) => {
    if (detail?.id !== item.id) {
      await store.fetchDetail(item.id);
    }
    setIncubateName(`灵感：${workNameOf(item).slice(0, 20)}`);
    setIncubateOpen(true);
  };

  /** 卡片「选择资产」：打开候选资产清单（Asset Picker），勾选后加入融合工作台（收藏≠融合，不整本书进） */
  const [pickerItem, setPickerItem] = useState<InspirationObject | null>(null);
  const toFusionWorkshop = (item: InspirationObject) => {
    setPickerItem(item);
  };

  /* 融合工作台抽屉：加入资产后不再 navigate 跳独立页，就地打开（作者留在灵感箱上下文）。
     /fusion 路由仍保留，作为编辑器 AI 面板与书签的 deep-link 兜底（2026-09-30）。 */
  const openFusionTab = (sessionId?: string) => {
    const path = sessionId ? `/fusion/${encodeURIComponent(sessionId)}` : '/fusion';
    openWorkspaceTab(navigate, path, '融合工作台', 'page:/fusion');
  };

  /** 卡片「开始对标分析」：15 字段市场对标分析（AI 推理，失败保持未分析） */
  const handleBenchmarkAnalyze = (item: InspirationObject) => {
    void analyzeBenchmark(item.id);
  };

  // ===== 删除 / 批量删除 =====
  const [batchMode, setBatchMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());

  const closeDetail = useCallback(() => {
    setDetailOpen(false);
    setDetailId(null);
    if (searchParams.has('open')) {
      const next = new URLSearchParams(searchParams);
      next.delete('open');
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, setSearchParams]);

  /** 单个删除（详情抽屉 / 卡片 Popconfirm 共用） */
  const handleDelete = async (id: string) => {
    const ok = await deleteObject(id);
    if (ok) {
      closeDetail();
    }
  };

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

  /** 批量删除：确认后执行并退出批量模式 */
  const handleBatchDelete = async () => {
    const ids = [...selectedIds];
    if (ids.length === 0) return;
    const deleted = await deleteObjectsBatch(ids);
    if (deleted > 0) {
      exitBatch();
      if (detailId && ids.includes(detailId)) {
        closeDetail();
      }
    }
  };

  // 状态筛选 tab（全部/最近收藏/待使用/已使用/沉淀/已抑制）
  const [listTab, setListTab] = useState<string>('all');
  /* 来源筛选只认 URL 的 ?source=（T-368）：左栏的分类导航和下面那个下拉是**同一个**筛选，
     各存一份 state 就会出现「左栏点了 A、主区还列着全部」的两套状态。 */
  const sourceFilter = searchParams.get(SOURCE_PARAM) ?? '';
  const setSourceFilter = (value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value) next.set(SOURCE_PARAM, value);
    else next.delete(SOURCE_PARAM);
    setSearchParams(next, { replace: true });
  };
  // 用途筛选（统一灵感资产层：资产去向）
  const [usageFilter, setUsageFilter] = useState<string>('');

  /** 按状态 tab + 来源 + 用途过滤后的列表 */
  const filteredItems = (() => {
    let list = items;
    if (sourceFilter) {
      list = list.filter((i) => i.source_type === sourceFilter);
    }
    if (usageFilter) {
      list = list.filter((i) => (usageFilter === 'pending' ? !i.usage : (i.usage || '') === usageFilter));
    }
    if (listTab === 'recent') {
      return [...list].sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || ''))).slice(0, 30);
    }
    if (listTab === 'used') {
      return list.filter((i) => (i.used_count ?? 0) > 0);
    }
    return list;
  })();

  /** 相似灵感聚类：按 AI 理解的「核心机制」词聚合（仅 UI 分组，不合并对象） */
  const clusters = useMemo(() => {
    const byMechanism = new Map<string, typeof items>();
    for (const item of filteredItems) {
      const mechs = Array.isArray(item.ai_interpretation?.mechanisms)
        ? item.ai_interpretation!.mechanisms.filter((m) => typeof m === 'string' && m.length >= 2)
        : [];
      for (const m of mechs) {
        const list = byMechanism.get(m) ?? [];
        list.push(item);
        byMechanism.set(m, list);
      }
    }
    // 只保留 ≥2 条的机制簇，并按簇大小排序
    const groups: { key: string; label: string; items: typeof items }[] = [];
    const members = new Set<string>();
    for (const [label, list] of byMechanism) {
      if (list.length >= 2) {
        groups.push({ key: `mech:${label}`, label, items: list });
        for (const it of list) members.add(it.id);
      }
    }
    groups.sort((a, b) => b.items.length - a.items.length);
    const singles = filteredItems.filter((it) => !members.has(it.id));
    return { groups, singles };
  }, [filteredItems]);

  // 折叠状态：展开的簇 key 集合
  const [expandedClusters, setExpandedClusters] = useState<Set<string>>(new Set());
  const toggleCluster = (key: string) => {
    setExpandedClusters((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key); else next.add(key);
      return next;
    });
  };

  useEffect(() => {
    void fetchList();
  }, [fetchList]);

  // 统一灵感资产层：旧「融合工作台」购物车（localStorage）一次性迁移到灵感箱（幂等标记防重复）
  useEffect(() => {
    void store.migrateLegacyCart();
  }, [store]);

  /* 只认 ?open= 这个值本身（T-368）：来源分类也走 query，依赖整个 searchParams
     会变成「点一次分类就把详情抽屉重新弹开」。 */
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

  const openDetail = (id: string) => {
    setDetailId(id);
    setDetailOpen(true);
  };

  const handleCreate = async () => {
    const values = await createForm.validateFields();
    const id = await createObject({
      title: values.title,
      user_note: values.user_note,
      evidence: values.raw_text
        ? [{ raw_text: values.raw_text, source_work_id: values.source_work_id }]
        : undefined,
    });
    if (id) {
      setCreateOpen(false);
      createForm.resetFields();
      message.success('已收藏进灵感箱，AI 理解后台进行中');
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
    const ok = await convert(detailId, values.target_work_id);
    if (ok) setConvertOpen(false);
  };

  const handleSearch = async () => {
    if (!searchQuery.trim()) return;
    setSearching(true);
    try {
      const results = await search(searchQuery.trim());
      setSearchResults(results);
    } finally {
      setSearching(false);
    }
  };

  const renderDetail = () => {
    if (!detail) return <Spin />;
    const interp = detail.ai_interpretation;
    const bench = detail.benchmark_analysis;
    const ev = Array.isArray(detail.evidence) ? detail.evidence : [];
    const transforms = Array.isArray(detail.transformations) ? detail.transformations : [];
    const feedbacks = Array.isArray(detail.feedback) ? detail.feedback : [];

    return (
      <Space direction="vertical" style={{ width: '100%' }} size="middle">
        {/* 顶部操作区 */}
        <Card size="small" style={{ background: 'var(--ds-surface)' }}>
          <Space wrap>
            <Button
              size="small"
              type="primary"
              ghost
              icon={<FileAddOutlined />}
              onClick={() => { setTransformOpen(true); }}
            >
              魔改成我的
            </Button>
            <Button
              size="small"
              icon={<ThunderboltOutlined />}
              onClick={() => { setConvertOpen(true); }}
            >
              加入大纲
            </Button>
            <Button
              size="small"
              type="primary"
              icon={<RocketOutlined />}
              onClick={() => { setIncubateName(`灵感：${detail.title.slice(0, 20)}`); setIncubateOpen(true); }}
            >
              加入孵化
            </Button>
            {isBenchmarkAsset(detail) && (
              <Button
                size="small"
                type="primary"
                ghost
                icon={<ExperimentOutlined />}
                loading={analyzingBenchmark}
                disabled={analyzingBenchmark}
                onClick={() => void analyzeBenchmark(detail.id)}
              >
                {detail.benchmark_analysis ? '重新对标分析' : '开始对标分析'}
              </Button>
            )}
            <Button
              size="small"
              type="primary"
              icon={<MergeCellsOutlined />}
              onClick={() => toFusionWorkshop(detail)}
            >
              选择资产
            </Button>
            <Button
              size="small"
              icon={<RedoOutlined />}
              onClick={() => { setEvOpen(true); }}
            >
              追加证据
            </Button>
            <Button
              size="small"
              onClick={() => void feedback(detail.id, 'ignore', { context: '作者暂时不用，保留召回权重' })}
            >
              暂时不用
            </Button>
            <Button
              size="small"
              danger
              onClick={() => void feedback(detail.id, 'not_relevant', { context: '作者标记为不相关，降低召回权重' })}
            >
              不相关
            </Button>
            {detail.status === 'active' && (
              <Popconfirm
                title="标记为不再推荐？"
                description="之后列表与召回都不会再出现这条灵感（可手动恢复）。"
                onConfirm={() => void feedback(detail.id, 'suppress', { reason: '作者标记不再推荐' })}
              >
                <Button size="small" danger icon={<StopOutlined />}>不再推荐</Button>
              </Popconfirm>
            )}
            {detail.status === 'suppressed' && (
              <Button
                size="small"
                onClick={() => void feedback(detail.id, 'view', {})}
              >
                恢复推荐
              </Button>
            )}
            <Popconfirm
              title="删除这条灵感？"
              description="将级联删除其证据/魔改版本/反馈，不可恢复。"
              okText="删除"
              okButtonProps={{ danger: true }}
              onConfirm={() => void handleDelete(detail.id)}
            >
              <Button size="small" danger icon={<DeleteOutlined />}>删除</Button>
            </Popconfirm>
          </Space>
        </Card>

        {/* 基本信息 */}
        <Descriptions
          size="small"
          column={2}
          bordered
          items={[
            { key: 'status', label: '状态', children: <Tag color={STATUS_META[detail.status]?.color}>{STATUS_META[detail.status]?.label || detail.status}</Tag> },
            { key: 'source', label: '来源', children: SOURCE_META[detail.source_type] || detail.source_type },
            { key: 'type', label: '类型', children: isBenchmarkAsset(detail) ? <Tag color="geekblue">对标作品</Tag> : <Tag>个人灵感</Tag> },
            { key: 'analyzed', label: '对标分析', children: isBenchmarkAsset(detail) ? (
              <Tag color={detail.benchmark_analysis ? 'success' : 'default'}>{detail.benchmark_analysis ? '已分析' : '未分析'}</Tag>
            ) : '-' },
            { key: 'weight', label: '召回权重', children: String(detail.feedback_weight ?? 1.0) },
            { key: 'updated', label: '更新时间', children: detail.updated_at || '-' },
          ]}
        />
        {detail.user_note && (
          <Alert type="info" showIcon message="作者备注" description={detail.user_note} />
        )}

        {/* AI 理解层（独立 JSON，失败为 null） */}
        <Card size="small" title="AI 理解">
          {interp ? (
            <Space direction="vertical" size="small" style={{ width: '100%' }}>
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
              {interp.possible_value && (
                <div><Text strong>潜在价值：</Text><Text>{interp.possible_value}</Text></div>
              )}
            </Space>
          ) : (
            <Text type="secondary">暂无 AI 理解（模型不可用时收藏不受影响，可稍后重试）</Text>
          )}
        </Card>

        {/* 对标分析（15 字段市场对标资产，仅对标作品） */}
        {isBenchmarkAsset(detail) && (
          <Card
            size="small"
            title="对标分析（市场参考样本）"
            extra={detail.benchmark_analysis ? (
              <Text type="secondary" style={{ fontSize: 12 }}>分析于 {detail.benchmark_analysis._analyzed_at || '-'}</Text>
            ) : undefined}
          >
            {bench ? (
              <Space direction="vertical" size={10} style={{ width: '100%' }}>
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
                  message="使用纪律"
                  description="对标作品仅作为市场/创作参考，用于提炼可借鉴机制，不复制原作内容。"
                />
              </Space>
            ) : (
              <Space direction="vertical" size="middle" style={{ width: '100%' }}>
                <Text type="secondary">该对标作品尚未分析。点击「开始对标分析」生成 15 字段市场对标资产（商业定位/题材标签/目标读者/榜单表现/核心卖点/开篇钩子/主角模型/世界观机制/爽点机制/剧情结构/节奏模型/付费节点/长线驱动力/可借鉴机制/高风险雷区）。</Text>
                <Button
                  size="small"
                  type="primary"
                  icon={<ExperimentOutlined />}
                  loading={analyzingBenchmark}
                  disabled={analyzingBenchmark}
                  onClick={() => void analyzeBenchmark(detail.id)}
                >
                  开始对标分析
                </Button>
              </Space>
            )}
          </Card>
        )}

        {/* 证据（AI 不可写） */}
        <Card
          size="small"
          title={`原始证据（${ev.length}）`}
          extra={<Button size="small" type="link" onClick={() => { setEvOpen(true); }}>追加</Button>}
        >
          {ev.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无证据" />
          ) : (
            <Space direction="vertical" size="small" style={{ width: '100%' }}>
              {ev.map((e, i) => (
                <Card key={e.id} size="small" style={{ background: 'var(--ds-canvas)' }}>
                  <Space direction="vertical" size={2} style={{ width: '100%' }}>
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

        {/* 魔改版本（永不覆盖原灵感） */}
        <Card size="small" title={`魔改版本（${transforms.length}）`}>
          {transforms.length === 0 ? (
            <Text type="secondary">尚未生成魔改版本。点击「魔改成我的」生成独立变体。</Text>
          ) : (
            <Space direction="vertical" size="small" style={{ width: '100%' }}>
              {transforms.map((t) => (
                <Card key={t.id} size="small" style={{ background: 'var(--ds-accent-soft)' }}>
                  <Space direction="vertical" size={2} style={{ width: '100%' }}>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      目标作品：{t.target_work_id || '-'} / 状态：{t.status} / {t.created_at}
                    </Text>
                    <Paragraph style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{t.transformed_content || '-'}</Paragraph>
                  </Space>
                </Card>
              ))}
            </Space>
          )}
        </Card>

        {/* 反馈记录 */}
        {feedbacks.length > 0 && (
          <Card size="small" title={`行为反馈（${feedbacks.length}）`}>
            <Space direction="vertical" size={2} style={{ width: '100%' }}>
              {feedbacks.slice(0, 10).map((f, i) => (
                <Text key={i} style={{ fontSize: 12 }}>
                  <Tag>{f.action}</Tag>{f.created_at}
                  {f.context ? ` · ${JSON.stringify(parseContext(f.context)).slice(0, 120)}` : ''}
                </Text>
              ))}
            </Space>
          </Card>
        )}
      </Space>
    );
  };

  return (
    <div style={{ padding: '20px 24px 48px', maxWidth: 1200, margin: '0 auto' }}>
      <PageHeader
        eyebrow="素材与灵感"
        title="灵感暂存箱"
        description={`共 ${total} 条灵感，随手收藏的金句、桥段与设定`}
        actions={
          <Space>
            <Button icon={<SearchOutlined />} onClick={() => { setSearchOpen(true); }}>主动搜索</Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => { setCreateOpen(true); }}>收藏灵感</Button>
          </Space>
        }
      />

      {/* 状态 tab（全部/最近收藏/待使用/已使用/沉淀/已抑制） */}
      <Tabs
        activeKey={listTab}
        onChange={(k) => {
          setListTab(k);
          if (k === 'used') store.setStatusFilter(undefined);
          else if (k === 'dormant') store.setStatusFilter('dormant');
          else if (k === 'suppressed') store.setStatusFilter('suppressed');
          else store.setStatusFilter(undefined);
        }}
        items={[
          { key: 'all', label: '全部' },
          { key: 'recent', label: '最近收藏' },
          { key: 'used', label: '已使用' },
          { key: 'dormant', label: '沉淀' },
          { key: 'suppressed', label: '已抑制' },
        ]}
      />

      {/* 过滤条 */}
      <Space style={{ marginBottom: 16 }} wrap>
        <Input.Search
          placeholder="搜索标题/备注/证据原文"
          allowClear
          style={{ width: 300 }}
          defaultValue={keyword}
          onSearch={(v) => { store.setKeyword(v); }}
        />
        <Select
          allowClear
          placeholder="全部状态"
          style={{ width: 140 }}
          value={statusFilter}
          onChange={(v) => { store.setStatusFilter(v as never); }}
          options={Object.entries(STATUS_META).map(([k, v]) => ({ value: k, label: v.label }))}
        />
        <Select
          style={{ width: 140 }}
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
        <Button
          icon={<MergeCellsOutlined />}
          onClick={() => openFusionTab()}
        >
          融合工作台
        </Button>
        <Button
          icon={batchMode ? <StopOutlined /> : <CheckSquareOutlined />}
          onClick={() => { setBatchMode((v) => !v); if (batchMode) setSelectedIds(new Set()); }}
        >
          {batchMode ? '退出批量' : '批量管理'}
        </Button>
      </Space>

      {/* 批量操作条（仅批量模式下出现） */}
      {batchMode && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message={
            <Space wrap>
              <span>已选 <Text strong>{selectedIds.size}</Text> 项</span>
              <Button size="small" type="link" onClick={() => setSelectedIds(new Set(Array.isArray(items) ? items.map((i) => i.id) : []))}>全选当前列表</Button>
              <Popconfirm
                title={`删除选中的 ${selectedIds.size} 条灵感？`}
                description="将级联删除其证据/魔改版本/反馈，不可恢复。"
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
            </Space>
          }
        />
      )}

      {/* 灵感列表 + 页内详情分栏 (Scheme D) */}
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
        <div
          style={{
            padding: '48px 24px',
            borderRadius: 12,
            border: '1px dashed var(--ds-border)',
            background: 'var(--ds-surface)',
            textAlign: 'center',
          }}
        >
          <Empty description="暂无灵感，可手动收藏金句/设定，或从 AI 扫榜、阅读器中一键收集">
            <Space>
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
                收藏第一条灵感
              </Button>
              <Button onClick={() => navigate('/market')}>去 AI 扫榜找素材</Button>
            </Space>
          </Empty>
        </div>
      ) : (
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          {/* 相似机制簇（折叠显示，展开后每个对象独立） */}
          {clusters.groups.map((group) => {
            const isOpen = expandedClusters.has(group.key);
            return (
              <Card
                key={group.key}
                size="small"
                style={{ background: 'var(--ds-surface)', borderColor: 'var(--ds-border)' }}
                onClick={() => toggleCluster(group.key)}
                title={
                  <Space size={6}>
                    <BulbOutlined style={{ color: 'var(--ds-accent)' }} />
                    <Text strong>相似机制：「{group.label}」</Text>
                    <Tag color="purple">{group.items.length} 条变体</Tag>
                    <Text type="secondary" style={{ fontSize: 12 }}>（退婚型/驱逐型/身份剥夺型等各自独立，点击展开）</Text>
                  </Space>
                }
              >
                {!isOpen ? (
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    收起状态：{group.items.map((it) => it.title).slice(0, 4).join('、')}{group.items.length > 4 ? ` 等 ${group.items.length} 条` : ''}
                  </Text>
                ) : (
                  <Row gutter={[12, 12]}>
                    {group.items.map((item) => (
                      <Col key={item.id} xs={24} sm={12}>
                        <Card
                          hoverable
                          size="small"
                          onClick={(e) => { e.stopPropagation(); if (batchMode) toggleSelect(item.id); else openDetail(item.id); }}
                          title={<Space size={4}>{batchMode && <Checkbox checked={selectedIds.has(item.id)} onClick={(e) => e.stopPropagation()} onChange={() => toggleSelect(item.id)} />}<BulbOutlined />{item.title}</Space>}
                          style={batchMode && selectedIds.has(item.id) ? { borderColor: 'var(--ds-accent)', boxShadow: '0 0 0 1px var(--ds-accent)' } : undefined}
                          extra={<Tag color={STATUS_META[item.status]?.color}>{STATUS_META[item.status]?.label || item.status}</Tag>}
                        >
                          <Space direction="vertical" size={4} style={{ width: '100%' }}>
                            {item.user_note ? (
                              <Paragraph type="secondary" ellipsis={{ rows: 2 }} style={{ margin: 0 }}>{item.user_note}</Paragraph>
                            ) : (
                              <Text type="secondary" style={{ fontSize: 12 }}>（无备注）</Text>
                            )}
                            <Space size={8} wrap>
                              <Text type="secondary" style={{ fontSize: 12 }}>{SOURCE_META[item.source_type] || item.source_type}</Text>
                              {isBenchmarkAsset(item) && (
                                <Tag color={item.benchmark_analysis ? 'success' : 'default'} style={{ fontSize: 11 }}>
                                  {item.benchmark_analysis ? '已分析' : '未分析'}
                                </Tag>
                              )}
                              {item.usage && <Tag color={USAGE_META[item.usage]?.color} style={{ fontSize: 11 }}>{USAGE_META[item.usage]?.label || item.usage}</Tag>}
                              {item.source_work && <Text type="secondary" style={{ fontSize: 12 }}>{item.source_work}</Text>}
                              {item.ai_interpretation && <Tag color="purple" style={{ fontSize: 11 }}>AI已理解</Tag>}
                              <Text type="secondary" style={{ fontSize: 12 }}>{item.updated_at?.slice(0, 10)}</Text>
                            </Space>
                            {/* 资产去向操作（收藏≠进融合工作台，去向由作者主动选择） */}
                            <Space size={4} wrap>
                              {isBenchmarkAsset(item) && (
                                <Button
                                  size="small"
                                  type="primary"
                                  ghost
                                  icon={<ExperimentOutlined />}
                                  loading={analyzingBenchmark}
                                  disabled={analyzingBenchmark}
                                  onClick={(e) => { e.stopPropagation(); handleBenchmarkAnalyze(item); }}
                                >
                                  {item.benchmark_analysis ? '重新分析' : '开始对标分析'}
                                </Button>
                              )}
                              <Button size="small" icon={<MergeCellsOutlined />} onClick={(e) => { e.stopPropagation(); toFusionWorkshop(item); }}>选择资产</Button>
                              <Button size="small" icon={<RocketOutlined />} onClick={(e) => { e.stopPropagation(); void cardIncubate(item); }}>加入孵化</Button>
                              <Popconfirm
                                title="删除这条灵感？"
                                description="将级联删除其证据/魔改版本/反馈，不可恢复。"
                                okText="删除"
                                okButtonProps={{ danger: true }}
                                onConfirm={() => void handleDelete(item.id)}
                              >
                                <Button size="small" danger icon={<DeleteOutlined />} onClick={(e) => e.stopPropagation()}>删除</Button>
                              </Popconfirm>
                            </Space>
                          </Space>
                        </Card>
                      </Col>
                    ))}
                  </Row>
                )}
              </Card>
            );
          })}

          {/* 未聚类条目 */}
          <Row gutter={[16, 16]}>
            {clusters.singles.map((item) => (
              <Col key={item.id} xs={24} sm={12} lg={8}>
                <Card
                  hoverable
                  size="small"
                  onClick={(e) => { e.stopPropagation(); if (batchMode) toggleSelect(item.id); else openDetail(item.id); }}
                  title={
                    <Space size={4}>
                      {batchMode && (
                        <Checkbox
                          checked={selectedIds.has(item.id)}
                          onClick={(e) => e.stopPropagation()}
                          onChange={() => toggleSelect(item.id)}
                        />
                      )}
                      <BulbOutlined />{item.title}
                    </Space>
                  }
                  style={batchMode && selectedIds.has(item.id) ? { borderColor: 'var(--ds-accent)', boxShadow: '0 0 0 1px var(--ds-accent)' } : undefined}
                  extra={<Tag color={STATUS_META[item.status]?.color}>{STATUS_META[item.status]?.label || item.status}</Tag>}
                >
                  <Space direction="vertical" size={4} style={{ width: '100%' }}>
                    {item.user_note ? (
                      <Paragraph type="secondary" ellipsis={{ rows: 2 }} style={{ margin: 0 }}>{item.user_note}</Paragraph>
                    ) : (
                      <Text type="secondary" style={{ fontSize: 12 }}>（无备注）</Text>
                    )}
                    <Space size={8}>
                      <Text type="secondary" style={{ fontSize: 12 }}>{SOURCE_META[item.source_type] || item.source_type}</Text>
                      {isBenchmarkAsset(item) && (
                        <Tag color={item.benchmark_analysis ? 'success' : 'default'} style={{ fontSize: 11 }}>
                          {item.benchmark_analysis ? '已分析' : '未分析'}
                        </Tag>
                      )}
                      {item.usage && <Tag color={USAGE_META[item.usage]?.color} style={{ fontSize: 11 }}>{USAGE_META[item.usage]?.label || item.usage}</Tag>}
                      {item.ai_interpretation && <Tag color="purple" style={{ fontSize: 11 }}>AI已理解</Tag>}
                      <Text type="secondary" style={{ fontSize: 12 }}>{item.updated_at?.slice(0, 10)}</Text>
                    </Space>
                    {/* 资产去向操作（收藏≠进融合工作台，去向由作者主动选择） */}
                    <Space size={4} wrap>
                      {isBenchmarkAsset(item) && (
                        <Button
                          size="small"
                          type="primary"
                          ghost
                          icon={<ExperimentOutlined />}
                          loading={analyzingBenchmark}
                          disabled={analyzingBenchmark}
                          onClick={(e) => { e.stopPropagation(); handleBenchmarkAnalyze(item); }}
                        >
                          {item.benchmark_analysis ? '重新分析' : '开始对标分析'}
                        </Button>
                      )}
                      <Button size="small" icon={<MergeCellsOutlined />} onClick={(e) => { e.stopPropagation(); toFusionWorkshop(item); }}>选择资产</Button>
                      <Button size="small" icon={<RocketOutlined />} onClick={(e) => { e.stopPropagation(); void cardIncubate(item); }}>加入孵化</Button>
                      <Popconfirm
                        title="删除这条灵感？"
                        description="将级联删除其证据/魔改版本/反馈，不可恢复。"
                        okText="删除"
                        okButtonProps={{ danger: true }}
                        onConfirm={() => void handleDelete(item.id)}
                      >
                        <Button size="small" danger icon={<DeleteOutlined />} onClick={(e) => e.stopPropagation()}>删除</Button>
                      </Popconfirm>
                    </Space>
                  </Space>
                </Card>
              </Col>
            ))}
          </Row>
        </Space>
      )}
      </InlineSplitPanel>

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
            <Input placeholder="一句话概括这个灵感，如：神秘古剑的成长线" />
          </Form.Item>
          <Form.Item name="user_note" label="备注（可选）">
            <Input.TextArea rows={2} placeholder="为什么值得留下 / 想怎么用" />
          </Form.Item>
          <Divider style={{ margin: '8px 0' }} plain>附带原文证据（可选，推荐）</Divider>
          <Form.Item name="raw_text" label="原文摘录">
            <Input.TextArea rows={3} placeholder="从书中选中的文字 / 复制的片段" />
          </Form.Item>
          <Form.Item name="source_work_id" label="来源作品">
            <Input placeholder="如《斗破苍穹》或自己的作品名，可留空" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 追加证据 Modal */}
      <Modal
        title="追加证据（跨章节收藏同一个东西）"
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
        title="魔改成我的（生成独立变体，不覆盖原灵感）"
        open={transformOpen}
        onOk={() => void handleTransform()}
        onCancel={() => { setTransformOpen(false); transformForm.resetFields(); }}
        confirmLoading={transforming}
        okText="生成魔改方案"
        cancelText="取消"
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="AI 会把核心机制转译成目标作品版本；原灵感与证据不会被改动。"
        />
        <Form form={transformForm} layout="vertical">
          <Form.Item name="target_work_id" label="目标作品（可选）">
            <Input placeholder="如：我的新书《XX》，留空为通用转译" />
          </Form.Item>
          <Form.Item name="instruction" label="附加要求（可选）">
            <Input.TextArea rows={2} placeholder="如：改成悬疑基调 / 换主角性别" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 转大纲 Modal */}
      <Modal
        title="加入大纲（T7 溯源）"
        open={convertOpen}
        onOk={() => void handleConvert()}
        onCancel={() => { setConvertOpen(false); convertForm.resetFields(); }}
        confirmLoading={converting}
        okText="加入大纲"
        cancelText="取消"
      >
        <Form form={convertForm} layout="vertical">
          <Form.Item name="target_work_id" label="目标作品" rules={[{ required: true, message: '请输入目标作品' }]}>
            <Input placeholder="要加入哪部作品的大纲" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 加入孵化中心 Modal（复用 IndexedDB 孵化项目，不新造表） */}
      <Modal
        title="加入孵化中心"
        open={incubateOpen}
        onOk={() => void handleIncubate()}
        onCancel={() => { setIncubateOpen(false); }}
        confirmLoading={incubating}
        okText="创建孵化项目"
        cancelText="取消"
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="将灵感（含最新魔改版本）作为新孵化项目的故事来源，带入主线大纲草稿；可在孵化中心继续完善世界观、人设与大纲。原灵感不会被改动。"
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

      {/* 主动搜索弹窗 */}
      <Modal
        destroyOnClose={true}
        title="主动搜索灵感"
        open={searchOpen}
        onCancel={() => { setSearchOpen(false); }}
        footer={null}
        centered
        width={520}
      >
        <Space.Compact style={{ width: '100%', marginBottom: 16 }}>
          <Input
            placeholder="输入要找回的灵感关键词"
            value={searchQuery}
            onChange={(e) => { setSearchQuery(e.target.value); }}
            onPressEnter={() => void handleSearch()}
          />
          <Button type="primary" icon={<SearchOutlined />} loading={searching} onClick={() => void handleSearch()}>搜索</Button>
        </Space.Compact>
        {searchResults.length === 0 && !searching && (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="输入关键词搜索，回车确认" />
        )}
        <Space direction="vertical" style={{ width: '100%', maxHeight: '60vh', overflowY: 'auto' }} size="middle">
          {searchResults.map((r) => (
            <Card key={r.id} size="small" hoverable onClick={() => { setSearchOpen(false); openDetail(r.id); }}>
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                <Text strong>{r.title}</Text>
                {r.reason && <Text type="secondary" style={{ fontSize: 12 }}>匹配原因：{r.reason}</Text>}
                {r.evidence_excerpt && <Text style={{ fontSize: 12 }}>{excerpt(r.evidence_excerpt, 100)}</Text>}
                <Space size={8}>
                  {r.source_work_id && <Tag style={{ fontSize: 11 }}>{r.source_work_id}</Tag>}
                  {r.chapter_id && <Tag style={{ fontSize: 11 }}>第{r.chapter_id}章</Tag>}
                </Space>
              </Space>
            </Card>
          ))}
        </Space>
      </Modal>

      {/* 选择资产 Drawer（Asset Picker：候选资产清单 → 勾选 → 加入融合工作台） */}
      <AssetPickerDrawer
        item={pickerItem}
        onClose={() => setPickerItem(null)}
        onOpenFusion={(sid) => openFusionTab(sid)}
      />
    </div>
  );
}

/* ================= 选择资产 Drawer（Asset Picker） =================
 * 把一个灵感对象展开为候选创作资产清单（对标 15 字段 → 商业资产；拆书基因 → 创作技巧；
 * 普通灵感 → 用户灵感），作者勾选要融合的字段后加入融合工作台。
 * 收藏 ≠ 融合：只有作者主动勾选确认的字段才进入 FusionSession，不塞整本书。
 */

/** AI 推荐的必选对标字段（Asset Picker 默认勾选，作者可改）：商业定位/核心卖点/主角模型 */
const RECOMMENDED_BENCH_FIELDS = new Set([
  'business_positioning',
  'core_selling_points',
  'protagonist_model',
]);

function AssetPickerDrawer({ item, onClose, onOpenFusion }: {
  item: InspirationObject | null;
  onClose: () => void;
  /** 加入融合工作台成功后回调：主组件就地打开融合抽屉（不再 navigate 跳独立页） */
  onOpenFusion: (sessionId?: string) => void;
}) {
  const fusionStore = useFusionStore();
  const { sessions, sessionsLoaded, loadSessions } = fusionStore;
  const [candidates, setCandidates] = useState<ReturnType<typeof assetCandidatesFromObject>>([]);
  // 勾选集合（key → true）
  const [checked, setChecked] = useState<Set<string>>(new Set());
  // 目标工作台：'' = 新建（输入名称）；否则为已有 session id
  const [targetSessionId, setTargetSessionId] = useState('');
  const [newName, setNewName] = useState('');
  const [submitting, setSubmitting] = useState(false);

  // 打开时：加载会话列表 + 计算候选资产（AI 推荐采用 → 默认只勾核心三项，其余作者按需决定）
  useEffect(() => {
    if (!item) return;
    const cands = assetCandidatesFromObject(item);
    setCandidates(cands);
    const hasBenchField = cands.some((c) => !!c.asset.benchmark_field);
    if (hasBenchField) {
      // 对标 15 字段：默认勾选 AI 推荐的 3 项核心资产（商业定位/核心卖点/主角模型）
      const recommended = cands.filter((c) => c.asset.benchmark_field && RECOMMENDED_BENCH_FIELDS.has(c.asset.benchmark_field));
      setChecked(new Set((recommended.length > 0 ? recommended : cands).map((c) => c.key)));
    } else {
      // 普通灵感/拆书基因：候选少且是作者主动选择，默认全选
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
      message.warning('请至少勾选一项资产');
      return;
    }
    const assets = selectedAssets.map((c) => c.asset);
    setSubmitting(true);
    try {
      let added = 0;
      let skipped = 0;
      let sid: string | null = null;
      if (targetSessionId) {
        // 加入已有工作台（逐项添加，后端幂等去重）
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
        // 新建工作台（名称 = 新名称或来源作品名）
        const name = newName.trim() || `融合：${(item.source_work || item.title).slice(0, 20)}`;
        const session = await fusionStore.createSession(name, assets);
        if (session) {
          added = selectedAssets.length;
          sid = session.id;
        }
      }
      if (added > 0 && sid) {
        message.success(
          skipped > 0
            ? `已加入融合工作台 ${added} 项资产，${skipped} 项已在当前融合方案中`
            : `已加入融合工作台 ${added} 项资产`
        );
        onClose();
        // 就地打开该会话的工作台（自动加载刚才选择的资产），不再跳独立页打断灵感箱上下文
        onOpenFusion(sid);
      } else if (skipped > 0 && added === 0 && sid) {
        message.info('所选资产均已在当前融合方案中');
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
      destroyOnClose={true}
      centered
      title="选择资产 → 加入融合工作台"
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
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          <Alert
            type="info"
            showIcon
            description={`「${item.title}」可拆解为以下创作资产。已按 AI 推荐默认勾选核心三项（商业定位/核心卖点/主角模型），其余按需勾选，勾选后才会加入融合工作台。`}
          />
          {candidates.length === 0 ? (
            <Empty description="该灵感暂无可拆解资产（对标分析后即有 15 字段可拆）" />
          ) : (
            <Space direction="vertical" style={{ width: '100%' }} size="small">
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
                    <Space direction="vertical" size={4} style={{ width: '100%' }}>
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
          <Space direction="vertical" style={{ width: '100%' }}>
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

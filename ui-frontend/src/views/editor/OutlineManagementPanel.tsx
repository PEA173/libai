/**
 * OutlineManagementPanel.tsx
 * 大纲管理面板（只住编辑器右栏工作台列，2026-12-20 菜单合并线B：
 * 悬浮/独立页/移侧住所下线；史诗时间线页签下线，时间线只留时间线抽屉）。
 * 五页签：大纲剧情 / 世界观百科 / 人物角色 / 地理空间 / 势力与冲突；
 * 批5 设定完整度入口在面板头常驻按钮（单一入口，逐项去修直达地图/时间线/图谱/对应页签）；
 * 视图：卡片总览 / 文档预览 / 关系图。
 */

import { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Tabs,
  List,
  Button,
  Input,
  Empty,
  Spin,
  Tag,
  Space,
  Popconfirm,
  message,
  Typography,
  Form,
  Modal,
  Tooltip,
  Segmented,
  Dropdown,
  InputNumber,
  Radio,
} from 'antd';
import {
  HistoryOutlined,
  UnorderedListOutlined,
  GlobalOutlined,
  TeamOutlined,
  PlusOutlined,
  EditOutlined,
  DeleteOutlined,
  SearchOutlined,
  FolderOutlined,
  ThunderboltOutlined,
  ThunderboltFilled,
  RobotOutlined,
  SyncOutlined,
  BranchesOutlined,
  FileTextOutlined,
  CompassOutlined,
  FireOutlined,
  CopyOutlined,
  AppstoreOutlined,
  HolderOutlined,
  MoreOutlined,
  CheckCircleOutlined,
} from '@ant-design/icons';
import {
  outlinesApi,
  worldApi,
  itemsApi,
  creativeApi,
  charactersApi,
  plotApi,
  characterGraph3DApi,
} from '@/api/creative';
import CharacterGraph3D from './CharacterGraph3D';
import SettingCompletenessPanel, {
  type CompletenessDomainAction,
} from './SettingCompletenessPanel';
import type { SettingCompletenessIssue } from '@/api/novel';
import { HierarchyRollbackCard } from './HierarchyRollbackCard';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import client from '@/api/client';
import { dsStatic } from '@/design-system/tokens/static';
import type { ThemeColors } from './editorTypes';
import { normalizePanelItem } from './workMaterials';
import { writeClipboardText } from '@/components/ai/messageClipboard';
import {
  WORLD_ASPECTS,
  groupWorldAspects,
  buildWorldAspectMarkdown,
  partitionWorldTabItems,
  type WorldAspect,
} from './worldAspects';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

export interface CreativeItem {
  id: string;
  novelId?: string;
  title: string;
  content: string;
  category?: string;
  tags?: string;
  chapter_range?: string;
  order?: number;
  createdAt?: string;
  updatedAt?: string;
  /** 来源表：世界观页混排 world/item，改/删按此分发，不按页签猜（防打错表） */
  panelKind?: 'outline' | 'world' | 'character' | 'item';
  owner_id?: string;
  location_id?: string;
  [key: string]: any;
}

interface OutlineManagementPanelProps {
  novelId: string;
  theme: ThemeColors;
  isDark: boolean;
  chapterId?: string | null;
  /** 以此大纲成文联动 */
  onWriteWithOutline?: (item: CreativeItem) => void;
  /** 受控 Tab：左栏资料树点不同节点要打开对应 Tab。 */
  activeTab?: string;
  onActiveTabChange?: (tab: string) => void;
  /** 受控视图（卡片/Markdown/人物图谱）；左栏「人物图谱」直达 canvas */
  viewMode?: 'card' | 'markdown' | 'canvas';
  onViewModeChange?: (mode: 'card' | 'markdown' | 'canvas') => void;
  /** 外部新建请求信号：>0 时打开当前 Tab 的新增弹窗，处理后回调父级清零 */
  createRequestSignal?: number;
  onCreateRequestHandled?: () => void;
  /** 批5 完整度去修（外部落点）：打开地图/时间线抽屉并定位到那一条；focus 不给只打开 */
  onOpenWorldTimelineFocus?: (
    tab: 'map' | 'timeline',
    focus?: { kind: 'location' | 'event'; id: number },
  ) => void;
  /** 批5 完整度空方面「从正文抽取设定」：走编辑器既有抽取 */
  onExtractSettings?: () => void;
  /** 批5 完整度未收伏笔去修：打开该伏笔速览卡 */
  onPeekForeshadow?: (issue: SettingCompletenessIssue) => void;
  /** 批5 完整度伏笔为空时新增：走沉淀弹窗预选伏笔 */
  onCreateForeshadow?: () => void;
}

/* ========== 通用卡片列表子面板（vvd-word 暗黑优雅质感） ========== */
function ItemListTab({
  items,
  loading,
  theme,
  isDark,
  searchPlaceholder,
  emptyText,
  onEdit,
  onDelete,
  onCreate,
  onRefine,
  onWriteWithOutline,
  onDiscussWithAssistant,
  onTrajectory,
  categoryFilter,
  extraAction,
  emptyAction,
  onReorder,
  loadError,
  onRetry,
  focusKeyword,
}: {
  items: CreativeItem[];
  loading: boolean;
  theme: ThemeColors;
  isDark: boolean;
  searchPlaceholder: string;
  emptyText: string;
  onEdit: (item: CreativeItem) => void;
  onDelete: (item: CreativeItem) => void;
  onCreate: () => void;
  onRefine?: (item: CreativeItem) => void;
  onWriteWithOutline?: (item: CreativeItem) => void;
  onDiscussWithAssistant?: (item: CreativeItem) => void;
  /** 物品轨迹（仅 panelKind=item 的卡显示入口） */
  onTrajectory?: (item: CreativeItem) => void;
  categoryFilter?: (item: CreativeItem) => boolean;
  extraAction?: React.ReactNode;
  /** 空态真按钮（文案与按钮对齐，不指不存在的右上角） */
  emptyAction?: React.ReactNode;
  onReorder?: (newItems: CreativeItem[]) => void;
  /** A11：加载失败错误态（与真空区分；错误态不引导新增） */
  loadError?: string | null;
  onRetry?: () => void;
  /** 批5 完整度去修定位：seq 递增时把搜索词设为目标名，列表只剩那一条 */
  focusKeyword?: { keyword: string; seq: number } | null;
}) {
  const [keyword, setKeyword] = useState('');
  useEffect(() => {
    if (focusKeyword && focusKeyword.seq > 0) setKeyword(focusKeyword.keyword);
  }, [focusKeyword]);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [draggedId, setDraggedId] = useState<string | null>(null);
  const [dragOverId, setDragOverId] = useState<string | null>(null);

  const handleDragStart = (e: React.DragEvent, id: string) => {
    setDraggedId(id);
    e.dataTransfer.setData('text/plain', String(id));
    e.dataTransfer.effectAllowed = 'move';
  };

  const handleDragOver = (e: React.DragEvent, id: string) => {
    if (!onReorder || keyword.trim()) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    if (dragOverId !== id) {
      setDragOverId(id);
    }
  };

  const handleDragLeave = () => {
    setDragOverId(null);
  };

  const handleDrop = (e: React.DragEvent, targetId: string) => {
    e.preventDefault();
    setDragOverId(null);
    if (!onReorder || !draggedId || String(draggedId) === String(targetId)) return;
    const oldIndex = items.findIndex(i => String(i.id) === String(draggedId));
    const newIndex = items.findIndex(i => String(i.id) === String(targetId));
    if (oldIndex < 0 || newIndex < 0) return;
    const reordered = [...items];
    const [moved] = reordered.splice(oldIndex, 1);
    reordered.splice(newIndex, 0, moved);
    onReorder(reordered);
    setDraggedId(null);
  };

  const filtered = useMemo(() => {
    let list = items;
    if (categoryFilter) {
      list = list.filter(categoryFilter);
    }
    if (!keyword.trim()) return list;
    const kw = keyword.toLowerCase();
    return list.filter(
      i =>
        i.title?.toLowerCase().includes(kw) ||
        i.content?.toLowerCase().includes(kw) ||
        i.category?.toLowerCase().includes(kw) ||
        i.tags?.toLowerCase().includes(kw)
    );
  }, [items, categoryFilter, keyword]);

  /* 真空（非搜索无果/非加载/非报错）：空数据不占大面——没东西可搜就
     不摆搜索框，空态图收小，只留一行说明 + 新增/空态动作。 */
  const trulyEmpty = !loading && !loadError && !keyword.trim() && filtered.length === 0;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', padding: '8px 12px' }}>
      <div
        style={{
          display: 'flex',
          justifyContent: trulyEmpty ? 'flex-end' : 'space-between',
          marginBottom: trulyEmpty ? 4 : 10,
          gap: 8,
        }}
      >
        {!trulyEmpty && (
        <Input
          placeholder={searchPlaceholder}
          prefix={<SearchOutlined style={{ color: theme.textTertiary }} />}
          value={keyword}
          onChange={e => setKeyword(e.target.value)}
          allowClear
          size="small"
          style={{
            flex: 1,
            background: isDark ? dsStatic['neutral-900'] : dsStatic['neutral-0'],
            borderColor: isDark ? dsStatic['neutral-700'] : dsStatic['neutral-200'],
          }}
        />
        )}
        {extraAction}
        <Button
          type="primary"
          icon={<PlusOutlined />}
          size="small"
          disabled={Boolean(loadError)}
          title={loadError ? '数据没读到，先重试读取，避免重复新增' : undefined}
          onClick={onCreate}
          style={{ background: dsStatic['brand-500'] }}
        >
          新增
        </Button>
      </div>

      <div style={{ flex: 1, overflow: 'auto', paddingRight: 4 }}>
        <Spin spinning={loading}>
          {loadError ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={loadError}
              style={{ padding: '24px 0 16px' }}
            >
              <Button size="small" icon={<SyncOutlined />} onClick={onRetry} data-testid="outline-load-retry">
                重新读取
              </Button>
            </Empty>
          ) : filtered.length === 0 ? (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              imageStyle={trulyEmpty ? { height: 36 } : undefined}
              description={emptyText}
              data-testid={trulyEmpty ? 'outline-empty-compact' : undefined}
              style={{ padding: trulyEmpty ? '10px 0 6px' : '24px 0 16px' }}
            >
              {emptyAction}
            </Empty>
          ) : (
            <List
              dataSource={filtered}
              pagination={filtered.length > 20 ? {
                pageSize: 20,
                size: 'small',
                showSizeChanger: false,
                hideOnSinglePage: true,
              } : false}
              renderItem={item => (
                <List.Item
                  draggable={Boolean(onReorder && !keyword.trim())}
                  onDragStart={e => handleDragStart(e, item.id)}
                  onDragOver={e => handleDragOver(e, item.id)}
                  onDragLeave={handleDragLeave}
                  onDrop={e => handleDrop(e, item.id)}
                  style={{
                    padding: '12px 14px',
                    borderRadius: 10,
                    marginBottom: 8,
                    background: isDark ? dsStatic['alpha-white-4'] : dsStatic['alpha-black-4'],
                    border: `1px solid ${dragOverId === item.id ? dsStatic['brand-500'] : (isDark ? dsStatic['neutral-700'] : dsStatic['neutral-200'])}`,
                    cursor: onReorder && !keyword.trim() ? 'grab' : 'pointer',
                    opacity: draggedId === item.id ? 0.45 : 1,
                    transition: 'all 0.2s cubic-bezier(0.4, 0, 0.2, 1)',
                  }}
                  onClick={() => setExpandedId(expandedId === item.id ? null : item.id)}
                  actions={[
                    onWriteWithOutline ? (
                      <Tooltip key="write" title="以此大纲成文">
                        <Button
                          type="text"
                          size="small"
                          icon={<ThunderboltFilled style={{ color: dsStatic['brand-300'] }} />}
                          onClick={e => {
                            e.stopPropagation();
                            onWriteWithOutline(item);
                          }}
                        />
                      </Tooltip>
                    ) : null,
                    onDiscussWithAssistant ? (
                      <Tooltip key="discuss" title="与 AI 助手讨论此设定">
                        <Button
                          type="text"
                          size="small"
                          icon={<RobotOutlined style={{ color: dsStatic['brand-300'] }} />}
                          onClick={e => {
                            e.stopPropagation();
                            onDiscussWithAssistant(item);
                          }}
                        />
                      </Tooltip>
                    ) : null,
                    onRefine ? (
                      <Tooltip key="refine" title="AI 细化为开场-推进-高潮-收尾 (0.85)">
                        <Button
                          type="text"
                          size="small"
                          icon={<ThunderboltOutlined style={{ color: dsStatic['brand-500'] }} />}
                          onClick={e => {
                            e.stopPropagation();
                            onRefine(item);
                          }}
                        />
                      </Tooltip>
                    ) : null,
                    onTrajectory && item.panelKind === 'item' ? (
                      <Tooltip key="trajectory" title="物品轨迹（主人/地点变动流水）">
                        <Button
                          type="text"
                          size="small"
                          icon={<HistoryOutlined />}
                          onClick={e => {
                            e.stopPropagation();
                            onTrajectory(item);
                          }}
                        />
                      </Tooltip>
                    ) : null,
                    <Button
                      key="edit"
                      type="text"
                      size="small"
                      icon={<EditOutlined />}
                      onClick={e => {
                        e.stopPropagation();
                        onEdit(item);
                      }}
                    />,
                    <Popconfirm
                      key="del"
                      title="确定删除此项设定？"
                      onConfirm={() => onDelete(item)}
                    >
                      <Button
                        type="text"
                        size="small"
                        danger
                        icon={<DeleteOutlined />}
                        onClick={e => e.stopPropagation()}
                      />
                    </Popconfirm>,
                  ].filter(Boolean) as any}
                >
                  <List.Item.Meta
                    avatar={
                      <Space size={6} align="center">
                        {onReorder && !keyword.trim() && (
                          <Tooltip title="按住拖拽可调整排序">
                            <HolderOutlined style={{ fontSize: 13, color: dsStatic['neutral-400'], cursor: 'grab' }} />
                          </Tooltip>
                        )}
                        <FolderOutlined
                          style={{ fontSize: 15, color: dsStatic['brand-300'], marginTop: 3 }}
                        />
                      </Space>
                    }
                    title={
                      <Space size={6} wrap>
                        <Text strong style={{ color: isDark ? dsStatic['neutral-0'] : dsStatic['neutral-900'], fontSize: 13 }}>
                          {item.title}
                        </Text>
                        {item.category && (
                          <Tag style={{ fontSize: 10, lineHeight: '16px', borderRadius: 4 }}>
                            {item.category}
                          </Tag>
                        )}
                        {item.chapter_range && (
                          <Tag color="cyan" style={{ fontSize: 10, lineHeight: '16px', borderRadius: 4 }}>
                            {item.chapter_range}
                          </Tag>
                        )}
                        {item.tags && (
                          <Tag color="blue" style={{ fontSize: 10, lineHeight: '16px', borderRadius: 4 }}>
                            {item.tags}
                          </Tag>
                        )}
                        {item.panelKind === 'item' && (item.owner_id || item.location_id) && (
                          <Tag color="gold" style={{ fontSize: 10, lineHeight: '16px', borderRadius: 4 }}>
                            {[item.owner_id && `主人：${item.owner_id}`, item.location_id && `地点：${item.location_id}`].filter(Boolean).join(' · ')}
                          </Tag>
                        )}
                      </Space>
                    }
                    description={
                      <Paragraph
                        ellipsis={{ rows: expandedId === item.id ? undefined : 2 }}
                        style={{
                          color: isDark ? dsStatic['neutral-300'] : dsStatic['neutral-600'],
                          marginBottom: 0,
                          fontSize: 12,
                          whiteSpace: 'pre-wrap',
                          lineHeight: 1.6,
                        }}
                      >
                        {item.content || '暂无详细描述'}
                      </Paragraph>
                    }
                  />
                </List.Item>
              )}
            />
          )}
        </Spin>
      </div>
    </div>
  );
}

/* ========== 主组件 ========== */
export default function OutlineManagementPanel({
  novelId,
  theme,
  isDark,
  onWriteWithOutline,
  activeTab: controlledActiveTab,
  onActiveTabChange,
  viewMode: controlledViewMode,
  onViewModeChange,
  createRequestSignal = 0,
  onCreateRequestHandled,
  onOpenWorldTimelineFocus,
  onExtractSettings,
  onPeekForeshadow,
  onCreateForeshadow,
}: OutlineManagementPanelProps) {
  const [innerActiveTab, setInnerActiveTab] = useState('outline');
  const activeTab = controlledActiveTab ?? innerActiveTab;
  const setActiveTab = useCallback(
    (tab: string) => {
      setInnerActiveTab(tab);
      onActiveTabChange?.(tab);
    },
    [onActiveTabChange],
  );
  const [innerViewMode, setInnerViewMode] = useState<'card' | 'markdown' | 'canvas'>('card');
  const viewMode = controlledViewMode ?? innerViewMode;
  const setViewMode = useCallback(
    (mode: 'card' | 'markdown' | 'canvas') => {
      setInnerViewMode(mode);
      onViewModeChange?.(mode);
    },
    [onViewModeChange],
  );
  const [syncingAnalysis, setSyncingAnalysis] = useState(false);
  /* 批5 完整度去修定位：列表页签按名过滤 / 人物图谱按名定位（seq 递增重触发） */
  const [tabFocus, setTabFocus] = useState<{ tab: string; keyword: string; seq: number } | null>(null);
  const [graphFocus, setGraphFocus] = useState<{ name: string; seq: number } | null>(null);
  /* 九方面全空时默认只留一行摘要（9 张空卡占大半栏）；点「展开」才看全格 */
  const [worldAspectExpanded, setWorldAspectExpanded] = useState(false);

  // 五页签数据集
  const [outlineItems, setOutlineItems] = useState<CreativeItem[]>([]);
  const [worldItems, setWorldItems] = useState<CreativeItem[]>([]);
  const [characterItems, setCharacterItems] = useState<CreativeItem[]>([]);
  const [itemItems, setItemItems] = useState<CreativeItem[]>([]);
  const [loading, setLoading] = useState(false);
  // A11：四类数据加载失败与真空分开记（key: outline/world/character/item）
  const [loadErrors, setLoadErrors] = useState<Record<string, string>>({});
  const markLoadError = useCallback((key: string, label: string) => {
    setLoadErrors((prev) => ({
      ...prev,
      [key]: `${label}读取失败，暂时无法确认有没有数据（不是已清空）。先重新读取，不要按空数据重复新增。`,
    }));
  }, []);
  const clearLoadError = useCallback((key: string) => {
    setLoadErrors((prev) => {
      if (!(key in prev)) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
  }, []);

  // 表单与弹窗状态
  const [modalOpen, setModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<CreativeItem | null>(null);
  const [form] = Form.useForm();
  // 世界观页新增时选条目类型：world=世界观设定（world_settings）/ item=物品道具（items）
  const [createKind, setCreateKind] = useState<'world' | 'item'>('world');
  // 物品轨迹弹窗
  const [trajItem, setTrajItem] = useState<CreativeItem | null>(null);
  const [trajRow, setTrajRow] = useState<any | null>(null);
  const [trajLoading, setTrajLoading] = useState(false);
  const [trajSaving, setTrajSaving] = useState(false);
  const [trajForm] = Form.useForm();

  // Phase 3.2: 无损续写后续分卷 & 规划完结收官弹窗状态
  const [continueVolOpen, setContinueVolOpen] = useState(false);
  const [continueVolCount, setContinueVolCount] = useState<number>(1);
  const [continueVolDirection, setContinueVolDirection] = useState('');
  const [continueVolLoading, setContinueVolLoading] = useState(false);

  const [finaleOpen, setFinaleOpen] = useState(false);
  const [finaleTargetChapters, setFinaleTargetChapters] = useState<number>(100);
  const [finaleTone, setFinaleTone] = useState('圆满收官');
  const [finaleLoading, setFinaleLoading] = useState(false);

  // 1. 获取大纲
  const fetchOutlines = useCallback(async () => {
    if (!novelId) return;
    try {
      const res = (await outlinesApi.list(novelId)) as any;
      if (res.code === 0 || res.data) {
        const list = res.data || [];
        const normalized = list.map((r: any) => normalizePanelItem('outline', r));
        setOutlineItems(normalized.sort((a: any, b: any) => (a.order ?? 0) - (b.order ?? 0)));
        clearLoadError('outline');
      }
    } catch (e: any) {
      markLoadError('outline', '大纲');
      console.warn('[OutlineManagementPanel] 大纲读取失败: ' + (e?.message || '请稍后再试'));
    }
  }, [novelId, clearLoadError, markLoadError]);

  // 2. 获取世界观
  const fetchWorld = useCallback(async () => {
    if (!novelId) return;
    try {
      const res = (await worldApi.list(novelId)) as any;
      if (res.code === 0 || res.data) {
        setWorldItems((res.data || []).map((r: any) => normalizePanelItem('world', r)));
        clearLoadError('world');
      }
    } catch (e: any) {
      markLoadError('world', '世界观');
      console.warn('[OutlineManagementPanel] 世界观读取失败: ' + (e?.message || '请稍后再试'));
    }
  }, [novelId, clearLoadError, markLoadError]);

  // 3. 获取角色人设
  const fetchCharacters = useCallback(async () => {
    if (!novelId) return;
    try {
      const res = (await charactersApi.list(novelId)) as any;
      if (res.code === 0 || res.data) {
        setCharacterItems((res.data || []).map((r: any) => normalizePanelItem('character', r)));
        clearLoadError('character');
      }
    } catch (e: any) {
      markLoadError('character', '人物档案');
      console.warn('[OutlineManagementPanel] 角色读取失败: ' + (e?.message || '请稍后再试'));
    }
  }, [novelId, clearLoadError, markLoadError]);

  // 4. 获取物品
  const fetchItems = useCallback(async () => {
    if (!novelId) return;
    try {
      const res = (await client.get('/creative/items/list', { params: { novel_id: novelId } })) as any;
      if (res?.code === 0 || res?.data) {
        const list = res?.data?.data ?? res?.data ?? [];
        setItemItems(Array.isArray(list) ? list.map((r: any) => normalizePanelItem('item', r)) : []);
        clearLoadError('item');
      }
    } catch (e: any) {
      markLoadError('item', '物品');
      console.warn('[OutlineManagementPanel] 物品读取失败: ' + (e?.message || '请稍后再试'));
    }
  }, [novelId, clearLoadError, markLoadError]);

  const fetchAll = useCallback(async () => {
    setLoading(true);
    await Promise.all([
      fetchOutlines(),
      fetchWorld(),
      fetchCharacters(),
      fetchItems(),
    ]);
    setLoading(false);
  }, [fetchOutlines, fetchWorld, fetchCharacters, fetchItems]);

  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  // 同步章节推演分析结果至大纲设定
  const handleSyncFromAnalysis = async () => {
    if (!novelId) return;
    setSyncingAnalysis(true);
    try {
      const res = (await characterGraph3DApi.syncAnalysisToOutline(novelId)) as any;
      const data = res?.data?.data || res?.data;
      if (data) {
        // 同步了几条就说几条：0 条不是成功，明说没有可同步的和为什么
        const total = typeof data.total_synced === 'number'
          ? data.total_synced
          : (data.characters_synced || 0) + (data.relationships_synced || 0)
            + (data.world_synced || 0) + (data.outlines_synced || 0);
        if (total > 0) {
          message.success(data.message || `推演成果已同步到大纲设定，共 ${total} 条。`);
          await fetchAll();
        } else {
          message.info(data.message || '没有可同步的推演成果，同步了 0 条。');
        }
      } else {
        message.info('没有可同步的推演成果，同步了 0 条。');
      }
    } catch (err: any) {
      console.error('[OutlineManagementPanel] 同步推演成果失败:', err);
      message.error(err?.response?.data?.detail || '同步推演成果失败');
    } finally {
      setSyncingAnalysis(false);
    }
  };

  const handleWriteWithCharacter = (characterName: string) => {
    if (onWriteWithOutline) {
      onWriteWithOutline({
        id: `char-${characterName}`,
        title: `${characterName} 专属主线`,
        content: `围绕核心角色【${characterName}】推进剧情，深化其社会关系、利益动机与关键冲突抉择。`,
      });
    }
  };

  // 三页签单一分类口径：一条 world 条目只进一个页签（见 worldAspects
  // partitionWorldTabItems），页签条数相加正好是全部，不重复计。
  // 物品只进世界观百科一处。
  const worldTabPartition = useMemo(() => partitionWorldTabItems(worldItems), [worldItems]);
  const geographyItems = worldTabPartition.geography;
  const factionItems = worldTabPartition.factions;
  const conceptWorldItems = useMemo(() => {
    const mappedItems = itemItems.map(it => ({
      ...it,
      category: it.category || '神兵至宝',
    }));
    return [...worldTabPartition.world, ...mappedItems];
  }, [worldTabPartition, itemItems]);

  // 九方面清单：全部 world + item 实体映射（地理/势力也在内，不只概念页子集）
  const worldAspectGroups = useMemo(
    () => groupWorldAspects([...worldItems, ...itemItems]),
    [worldItems, itemItems],
  );
  const worldAspectFilled = worldAspectGroups.buckets.filter((b) => b.items.length > 0).length;

  // 全景 Markdown 结构化文档汇编
  const compiledMarkdown = useMemo(() => {
    let md = `# 作品大纲与世界观设定全景\n\n`;

    md += `## 一、核心剧情大纲 (${outlineItems.length} 卷/章)\n\n`;
    if (outlineItems.length === 0) {
      md += `*暂无大纲数据，可通过导入书分析推演或手动新增。*\n\n`;
    } else {
      outlineItems.forEach((item, idx) => {
        md += `### ${idx + 1}. ${item.title}${item.chapter_range ? ` 【${item.chapter_range}】` : ''}\n\n`;
        md += `${item.content || '暂无内容'}\n\n`;
      });
    }

    md += `## 二、世界观与力量法则 (${conceptWorldItems.length} 条设定)\n\n`;
    if (conceptWorldItems.length === 0) {
      md += `*暂无基础法则设定。*\n\n`;
    } else {
      conceptWorldItems.forEach(item => {
        md += `### 【${item.category || '法则'}】${item.title}\n\n`;
        md += `${item.content || '暂无描述'}\n\n`;
      });
    }

    // 九方面汇编口径：同一批 world/item 实体按九方面归类，空缺明示
    md += buildWorldAspectMarkdown([...worldItems, ...itemItems]);

    // 文档全景与图谱/完整度同口径：重复提及合并、待命名占位不算人物
    const seenCharNames = new Set<string>();
    let placeholderChars = 0;
    const realCharacters = characterItems.filter((item) => {
      const raw = String(item.title || '').trim();
      if (/待命名|未命名(主角|对手|配角|反派|角色)?$|^（待/.test(raw)) { placeholderChars += 1; return false; }
      const canon = raw.replace(/[（(]\s*第?[一二三四五六七八九十\d]*次提及\s*[）)]\s*$/, '').trim();
      if (seenCharNames.has(canon)) return false;
      seenCharNames.add(canon);
      return true;
    });
    md += `## 三、核心人物角色与人设 (${realCharacters.length} 位人物${placeholderChars ? `，另有待命名占位 ${placeholderChars} 个不算人物` : ''})\n\n`;
    if (realCharacters.length === 0) {
      md += `*暂无人物档案。*\n\n`;
    } else {
      realCharacters.forEach(item => {
        md += `### 👤 ${item.title}${item.tags ? `（${item.tags}）` : ''}\n\n`;
        md += `${item.content || '暂无人物小传'}\n\n`;
      });
    }

    md += `## 四、地理空间与势力据点 (${geographyItems.length} 处地点)\n\n`;
    if (geographyItems.length === 0) {
      md += `*暂无地理分布记录。*\n\n`;
    } else {
      geographyItems.forEach(item => {
        md += `### 📍 ${item.title}\n\n${item.content || '暂无空间描述'}\n\n`;
      });
    }

    md += `## 五、阵营势力与矛盾冲突 (${factionItems.length} 个势力)\n\n`;
    if (factionItems.length === 0) {
      md += `*暂无阵营冲突记录。*\n\n`;
    } else {
      factionItems.forEach(item => {
        md += `### ⚔️ ${item.title}\n\n${item.content || '暂无势力描述'}\n\n`;
      });
    }

    return md;
  }, [
    outlineItems,
    conceptWorldItems,
    characterItems,
    geographyItems,
    factionItems,
    worldItems,
    itemItems,
  ]);

  const getApi = (tab: string) => {
    switch (tab) {
      case 'outline':
        return outlinesApi;
      case 'character':
        return charactersApi;
      default:
        return worldApi;
    }
  };

  // 改/删按条目来源分发：世界观页混排物品，物品必须走 itemsApi，
  // 按页签走 worldApi 会打错 world_settings 表（同 id 设定被误改/误删）。
  const getApiForItem = (item: CreativeItem | null) =>
    item?.panelKind === 'item' ? itemsApi : getApi(activeTab);

  const handleCreate = (tabOverride?: string) => {
    const tab = tabOverride || activeTab;
    // A11：当前类数据没读到时不引导新增（防重复建）
    const errKey = tab === 'geography' || tab === 'factions' ? 'world' : tab;
    if (loadErrors[errKey]) {
      message.warning('这类数据还没读到，先重新读取，确认真空再新增，避免重复。');
      return;
    }
    if (tabOverride) setActiveTab(tabOverride);
    setEditingItem(null);
    setCreateKind('world');
    form.resetFields();
    if (tab === 'geography') {
      form.setFieldsValue({ category: '地理据点' });
    } else if (tab === 'factions') {
      form.setFieldsValue({ category: '宗门势力' });
    }
    setModalOpen(true);
  };

  // 九方面一键新建：预填 category=方面名，仍走既有 worldApi；
  // 地理/势力建完落在对应页签可见，其余留在世界观百科。
  const handleCreateAspect = (aspect: WorldAspect) => {
    if (loadErrors.world) {
      message.warning('世界观数据还没读到，先重新读取，确认真空再新增，避免重复。');
      return;
    }
    const targetTab =
      aspect.key === 'geography' ? 'geography' : aspect.key === 'factions' ? 'factions' : 'world';
    setActiveTab(targetTab);
    setEditingItem(null);
    setCreateKind('world');
    form.resetFields();
    form.setFieldsValue({ category: aspect.categoryLabel });
    setModalOpen(true);
  };

  /* 批5 完整度逐项去修：内部落点（页签/图谱/九方面新建）在这里接，
     外部落点（地图/时间线抽屉、伏笔速览）交编辑器。不让用户自己找。 */
  const handleCompletenessFix = (issue: SettingCompletenessIssue) => {
    const fix = issue.fix;
    switch (fix.type) {
      case 'aspect_create': {
        const aspect = WORLD_ASPECTS.find((a) => a.key === fix.aspect_key);
        if (aspect) handleCreateAspect(aspect);
        break;
      }
      case 'outline_tab': {
        const tab = fix.tab || 'world';
        setViewMode('card');
        setActiveTab(tab);
        if (fix.keyword) {
          setTabFocus((prev) => ({ tab, keyword: fix.keyword as string, seq: (prev?.seq ?? 0) + 1 }));
        }
        break;
      }
      case 'graph':
        setViewMode('canvas');
        if (fix.keyword) {
          setGraphFocus((prev) => ({ name: fix.keyword as string, seq: (prev?.seq ?? 0) + 1 }));
        }
        break;
      case 'map':
        if (onOpenWorldTimelineFocus) {
          onOpenWorldTimelineFocus('map',
            fix.entity_id ? { kind: 'location', id: fix.entity_id } : undefined);
        } else {
          message.info('地图入口未接通，请从左栏作品资料打开世界观地图');
        }
        break;
      case 'timeline':
        if (onOpenWorldTimelineFocus) {
          onOpenWorldTimelineFocus('timeline',
            fix.event_id ? { kind: 'event', id: fix.event_id } : undefined);
        } else {
          message.info('时间线入口未接通，请从左栏作品资料打开时间线');
        }
        break;
      case 'foreshadow':
        if (onPeekForeshadow) onPeekForeshadow(issue);
        else message.info('伏笔在左栏作品资料「05 伏笔」里');
        break;
      default:
        break;
    }
  };

  /* 批5 完整度空方面一键产生：新建落到对应住所，抽取走编辑器既有抽取 */
  const handleCompletenessDomainAction = (domainKey: string, action: CompletenessDomainAction) => {
    if (action === 'extract') {
      if (onExtractSettings) onExtractSettings();
      else message.info('抽取入口未接通，请用编辑器工具菜单的「抽取设定」');
      return;
    }
    if (action === 'outline-ai') {
      handleGenerateOutline();
      return;
    }
    switch (domainKey) {
      case 'aspects':
        handleCreate('world');
        break;
      case 'characters':
        handleCreate('character');
        break;
      case 'outlines':
        handleCreate('outline');
        break;
      case 'locations':
        if (onOpenWorldTimelineFocus) onOpenWorldTimelineFocus('map');
        else message.info('地图入口未接通，请从左栏作品资料打开世界观地图');
        break;
      case 'events':
        if (onOpenWorldTimelineFocus) onOpenWorldTimelineFocus('timeline');
        else message.info('时间线入口未接通，请从左栏作品资料打开时间线');
        break;
      case 'foreshadowings':
        if (onCreateForeshadow) onCreateForeshadow();
        else message.info('伏笔在左栏作品资料「05 伏笔」里新增');
        break;
      default:
        break;
    }
  };

  const handleExportMarkdown = () => {
    const blob = new Blob([compiledMarkdown], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = '设定集汇编.md';
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
    message.success('已导出设定集汇编（含九方面口径）');
  };

  // 左栏资料树靠 novel-entities-changed 广播失效重拉；大纲增删/排序/续写后也要派发
  const dispatchMaterialsChanged = useCallback(() => {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('novel-entities-changed', { detail: { novelId } }));
    }
  }, [novelId]);

  // 外部新建请求（左栏「+」）：打开当前 Tab 新增弹窗后立即通知父级清零信号
  useEffect(() => {
    if (createRequestSignal > 0) {
      handleCreate();
      onCreateRequestHandled?.();
    }
    // handleCreate 依赖 activeTab：信号与受控 Tab 同批更新，effect 执行时已是目标 Tab
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [createRequestSignal]);

  const handleEdit = (item: CreativeItem) => {
    setEditingItem(item);
    form.setFieldsValue(item);
    setModalOpen(true);
  };

  const handleDelete = async (item: CreativeItem) => {
    try {
      const api = getApiForItem(item);
      await api.remove(item.id);
      message.success('删除成功');
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('novel-entities-changed', { detail: { novelId } }));
      }
      fetchAll();
    } catch (e) {
      console.error('[OutlineManagementPanel] 删除失败:', e);
      message.error('删除失败');
    }
  };

  const handleReorderOutlines = useCallback(async (newItems: CreativeItem[]) => {
    setOutlineItems(newItems);
    if (!novelId) return;
    try {
      await outlinesApi.reorder(novelId, newItems.map(i => i.id));
      message.success('大纲排序已更新');
      dispatchMaterialsChanged();
    } catch (e: any) {
      console.warn('[OutlineManagementPanel] 排序更新异常: ' + (e?.message || '请稍后再试'));
      message.error('大纲排序更新失败，请稍后再试');
      fetchOutlines();
    }
  }, [novelId, fetchOutlines, dispatchMaterialsChanged]);

  /* AI 生成大纲（2026-12-21 自左栏资料树挪入本页空态，行为不变）：
     把要求填进统一助手输入框，只预填不自动发送，作者确认再发。 */
  const handleGenerateOutline = () => {
    const prompt =
      '这部作品的大纲条目还是空的。请结合已有的人设、世界观与已写章节，先列一份条目大纲给我确认（分卷/阶段、每条的核心冲突与转折），我确认后再写入大纲条目，不要直接落库。';
    const aiStore = useGlobalAIAssistantStore.getState();
    aiStore.setPendingPrompt(prompt);
    aiStore.setOpen(true);
    message.info('已把生成大纲的要求填入对话输入框，确认后点发送');
  };

  const handleDiscussWithAssistant = (item: CreativeItem) => {
    const tabName = tabLabels[activeTab] || '设定';
    const prompt = `请围绕《${item.title}》的【${tabName}】与我进行深入讨论与推演，探讨情节展开、人物动机与核心冲突：\n\n【标题】${item.title}\n【内容】\n${item.content}`;
    useGlobalAIAssistantStore.getState().setPendingPrompt(prompt);
    useGlobalAIAssistantStore.getState().setOpen(true);
    message.success('已唤起 AI 助手并填入设定讨论提示词');
  };

  // AI 情节细化弹窗
  const [refineModalOpen, setRefineModalOpen] = useState(false);
  const [refineSource, setRefineSource] = useState<CreativeItem | null>(null);
  const [refineLoading, setRefineLoading] = useState(false);
  const [refinedPlot, setRefinedPlot] = useState('');
  const [extraInstr, setExtraInstr] = useState('');

  const openRefine = (item: CreativeItem) => {
    setRefineSource(item);
    setRefinedPlot('');
    setExtraInstr('');
    setRefineModalOpen(true);
  };

  const handleRefine = async () => {
    if (!refineSource || !novelId) return;
    const outlineText = (refineSource.content || refineSource.title || '').trim();
    if (!outlineText) {
      message.warning('该大纲内容为空，无法细化');
      return;
    }
    setRefineLoading(true);
    setRefinedPlot('');
    try {
      const res: any = await plotApi.refine({
        novel_id: String(novelId),
        chapter_outline: outlineText,
        extra_instructions: extraInstr.trim() || undefined,
      });
      const refined = res?.data?.refined_plot || res?.refined_plot || '';
      if (!refined) {
        message.warning('模型未返回内容，请重试');
        return;
      }
      setRefinedPlot(refined);
      message.success('情节细化已完成');
    } catch (e: any) {
      console.error('[OutlineManagementPanel] 细化失败:', e);
      message.error(e?.response?.data?.detail || e?.message || '细化失败');
    } finally {
      setRefineLoading(false);
    }
  };

  const handleSaveRefined = async () => {
    if (!refinedPlot.trim() || !refineSource) return;
    try {
      await outlinesApi.create({
        title: `${refineSource.title}（细化版）`,
        content: refinedPlot,
        chapter_range: (refineSource as any).chapter_range || '',
        novel_id: novelId,
      } as any);
      message.success('已保存为新细化大纲');
      setRefineModalOpen(false);
      dispatchMaterialsChanged();
      fetchOutlines();
    } catch (e) {
      console.error('[OutlineManagementPanel] 保存细化大纲失败:', e);
      message.error('保存失败');
    }
  };

  const handleSubmit = async () => {
    try {
      const values = await form.validateFields();
      const isItem = editingItem
        ? editingItem.panelKind === 'item'
        : activeTab === 'world' && createKind === 'item';
      const api = isItem ? itemsApi : getApi(activeTab);
      // 按后端真实字段名与 novel_id 类型组装（人物 novel_id=str，其余 int；
      // 世界观 name/description，此前统一 title/content 会 422）
      let payload: Record<string, any>;
      if (activeTab === 'character') {
        payload = {
          novel_id: String(novelId),
          name: values.title || values.name,
          alias: values.tags || values.alias || '',
          description: values.content || values.description || '',
        };
      } else if (activeTab === 'outline') {
        payload = {
          novel_id: novelId,
          title: values.title,
          content: values.content || '',
          chapter_range: values.chapter_range || '',
        };
      } else if (isItem) {
        // 物品道具走 items 表：name/effect + 主人/地点（变更后端自动记轨迹流水）
        payload = {
          novel_id: Number(novelId),
          name: values.title,
          category: values.category || '神兵至宝',
          effect: values.content || '',
          owner_id: values.owner_id || '',
          location_id: values.location_id || '',
        };
      } else {
        // world / geography / factions 同走 worldApi
        payload = {
          novel_id: Number(novelId),
          name: values.title,
          category: values.category || '其他',
          description: values.content || '',
        };
      }
      if (editingItem) {
        await api.update(editingItem.id, payload);
      } else {
        await api.create(payload);
      }
      message.success(editingItem ? '更新成功' : '创建成功');
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('novel-entities-changed', { detail: { novelId } }));
      }
      setModalOpen(false);
      fetchAll();
    } catch (e: any) {
      console.error('[OutlineManagementPanel] 表单提交异常:', e);
      if (e?.errorFields) return; // antd 基础校验不通过
      message.error(e?.response?.data?.msg || e?.message || '保存失败，请检查输入项');
    }
  };

  // ---- 物品轨迹：按 item_id 关联（改名不断链），旧行按名称兜底 ----
  const loadTrajectory = useCallback(async (item: CreativeItem) => {
    setTrajLoading(true);
    try {
      const res: any = await creativeApi.listItemTrajectories(String(novelId));
      const list: any[] = res?.data?.trajectories ?? res?.data?.data?.trajectories ?? [];
      const row =
        list.find((t: any) => t.item_id != null && String(t.item_id) === String(item.id)) ||
        list.find((t: any) => t.item_id == null && t.item_name === item.title) ||
        null;
      setTrajRow(row);
      trajForm.setFieldsValue({
        chapter: '',
        holder: row?.current_holder || item.owner_id || '',
        location: row?.current_location || item.location_id || '',
        event: '',
      });
    } catch (e: any) {
      message.error('轨迹读取失败，请重试');
      setTrajRow(null);
    } finally {
      setTrajLoading(false);
    }
  }, [novelId, trajForm]);

  const openTrajectory = (item: CreativeItem) => {
    setTrajItem(item);
    setTrajRow(null);
    void loadTrajectory(item);
  };

  const handleAppendTrajectory = async () => {
    if (!trajItem) return;
    const values = await trajForm.validateFields();
    setTrajSaving(true);
    try {
      let trajId = trajRow?.id;
      if (!trajId) {
        const created: any = await creativeApi.createItemTrajectory({
          novel_id: Number(novelId),
          item_id: Number(trajItem.id),
          item_name: trajItem.title,
          current_holder: trajItem.owner_id || '',
          current_location: trajItem.location_id || '',
        });
        trajId = created?.data?.id ?? created?.data?.data?.id;
      }
      if (!trajId) throw new Error('轨迹档案没建起来');
      await creativeApi.appendItemTrajectoryEvent(Number(trajId), {
        novel_id: novelId,
        chapter: values.chapter || '',
        holder: values.holder || '',
        location: values.location || '',
        event: values.event || '',
      });
      message.success('已记一条轨迹流水，主人/地点已同步到物品');
      await loadTrajectory(trajItem);
      dispatchMaterialsChanged();
      fetchItems();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '记轨迹失败');
    } finally {
      setTrajSaving(false);
    }
  };

  const tabLabels: Record<string, string> = {
    outline: '大纲剧情',
    world: '世界观百科',
    character: '人物角色',
    geography: '地理空间',
    factions: '势力与冲突',
    completeness: '设定完整度',
  };

  // 五页签定义（设定完整度走面板头按钮整面切换，不占页签栏）
  const tabItems = [
    {
      key: 'outline',
      label: (
        <span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
          <UnorderedListOutlined />
          大纲剧情
          <span style={{ opacity: 0.65, fontSize: 11 }}>({outlineItems.length})</span>
        </span>
      ),
      children: (
        <ItemListTab
          items={outlineItems}
          loading={loading}
          theme={theme}
          isDark={isDark}
          searchPlaceholder="搜索章节大纲与剧情线索..."
          emptyText="暂无大纲，可点「AI 生成大纲」让助手先列一份确认，或点「新增」手动添加；已有正文也可用面板头「同步推演」沉淀"
          loadError={loadErrors.outline || null}
          onRetry={() => void fetchOutlines()}
          emptyAction={
            <Button size="small" icon={<RobotOutlined />} onClick={handleGenerateOutline}>
              AI 生成大纲
            </Button>
          }
          onEdit={handleEdit}
          onDelete={handleDelete}
          onCreate={handleCreate}
          onRefine={openRefine}
          onWriteWithOutline={onWriteWithOutline}
          onDiscussWithAssistant={handleDiscussWithAssistant}
          onReorder={handleReorderOutlines}
          focusKeyword={tabFocus?.tab === 'outline' ? tabFocus : null}
        />
      ),
    },
    {
      key: 'world',
      label: (
        <span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
          <GlobalOutlined />
          世界观百科
          <span style={{ opacity: 0.65, fontSize: 11 }}>({conceptWorldItems.length})</span>
        </span>
      ),
      children: (
        <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
          <div
            data-testid="world-aspect-checklist"
            style={{ padding: '8px 12px 2px', borderBottom: `1px solid ${isDark ? dsStatic['neutral-800'] : dsStatic['neutral-200']}` }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6, flexWrap: 'wrap' }}>
              <Text strong style={{ fontSize: 12.5 }}>世界设定九方面</Text>
              <Text type="secondary" style={{ fontSize: 11.5 }}>
                已覆盖 {worldAspectFilled}/9 · 按现有分类映射
                {worldAspectGroups.unclassified.length > 0
                  ? ` · 未归类 ${worldAspectGroups.unclassified.length} 条`
                  : ''}
              </Text>
              {worldAspectFilled === 0 && (
                <Button
                  size="small"
                  type="link"
                  data-testid="world-aspect-toggle"
                  onClick={() => setWorldAspectExpanded((v) => !v)}
                  style={{ padding: 0, height: 20, fontSize: 11.5, marginLeft: 'auto' }}
                >
                  {worldAspectExpanded ? '收起九方面' : '展开九方面逐项新建'}
                </Button>
              )}
            </div>
            {(worldAspectFilled > 0 || worldAspectExpanded) && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 6, marginBottom: 8 }}>
              {worldAspectGroups.buckets.map(({ aspect, items: aspectItems }) => (
                <div
                  key={aspect.key}
                  data-testid={`world-aspect-${aspect.key}`}
                  data-empty={aspectItems.length === 0 ? 'true' : undefined}
                  style={{
                    border: `1px solid ${aspectItems.length === 0 ? dsStatic['brand-300'] : isDark ? dsStatic['neutral-700'] : dsStatic['neutral-200']}`,
                    borderStyle: aspectItems.length === 0 ? 'dashed' : 'solid',
                    borderRadius: 8,
                    padding: '6px 8px',
                    minWidth: 0,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4 }}>
                    <Text strong style={{ fontSize: 12 }}>{aspect.label}</Text>
                    <Tag style={{ margin: 0, fontSize: 10, lineHeight: '16px' }}>{aspectItems.length} 条</Tag>
                  </div>
                  {aspectItems.length === 0 ? (
                    <div style={{ marginTop: 4 }}>
                      <Text type="secondary" style={{ fontSize: 11, display: 'block' }}>
                        空缺 · {aspect.hint}
                      </Text>
                      <Button
                        size="small"
                        type="link"
                        data-testid={`world-aspect-create-${aspect.key}`}
                        onClick={() => handleCreateAspect(aspect)}
                        style={{ padding: 0, height: 20, fontSize: 11.5 }}
                      >
                        + 新建{aspect.label}设定
                      </Button>
                    </div>
                  ) : (
                    <Text
                      type="secondary"
                      style={{
                        fontSize: 11,
                        display: 'block',
                        marginTop: 3,
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                      title={aspectItems.map((i) => i.title).join('、')}
                    >
                      {aspectItems.slice(0, 3).map((i) => i.title).join('、')}
                      {aspectItems.length > 3 ? ` 等${aspectItems.length}条` : ''}
                    </Text>
                  )}
                </div>
              ))}
            </div>
            )}
          </div>
          <div style={{ flex: 1, minHeight: 0 }}>
        <ItemListTab
          items={conceptWorldItems}
          loading={loading}
          theme={theme}
          isDark={isDark}
          searchPlaceholder="搜索力量体系、法则、神兵物品..."
          emptyText="暂无世界观设定"
          loadError={loadErrors.world || loadErrors.item || null}
          onRetry={() => { void fetchWorld(); void fetchItems(); }}
          onEdit={handleEdit}
          onDelete={handleDelete}
          onCreate={handleCreate}
          onDiscussWithAssistant={handleDiscussWithAssistant}
          onTrajectory={openTrajectory}
          focusKeyword={tabFocus?.tab === 'world' ? tabFocus : null}
        />
          </div>
        </div>
      ),
    },
    {
      key: 'character',
      label: (
        <span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
          <TeamOutlined />
          人物角色
          <span style={{ opacity: 0.65, fontSize: 11 }}>({characterItems.length})</span>
        </span>
      ),
      children: (
        <ItemListTab
          items={characterItems}
          loading={loading}
          theme={theme}
          isDark={isDark}
          searchPlaceholder="搜索人物档案、身份、性格..."
          emptyText="暂无人物档案"
          loadError={loadErrors.character || null}
          onRetry={() => void fetchCharacters()}
          onEdit={handleEdit}
          onDelete={handleDelete}
          onCreate={handleCreate}
          onDiscussWithAssistant={handleDiscussWithAssistant}
          focusKeyword={tabFocus?.tab === 'character' ? tabFocus : null}
        />
      ),
    },
    {
      key: 'geography',
      label: (
        <span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
          <CompassOutlined />
          地理空间
          <span style={{ opacity: 0.65, fontSize: 11 }}>({geographyItems.length})</span>
        </span>
      ),
      children: (
        <>
        <ItemListTab
          items={geographyItems}
          loading={loading}
          theme={theme}
          isDark={isDark}
          searchPlaceholder="搜索城池、秘境、关卡据点..."
          emptyText="暂无地理据点数据"
          loadError={loadErrors.world || null}
          onRetry={() => void fetchWorld()}
          onEdit={handleEdit}
          onDelete={handleDelete}
          onCreate={handleCreate}
          onDiscussWithAssistant={handleDiscussWithAssistant}
        />
        <HierarchyRollbackCard novelId={String(novelId)} />
        </>
      ),
    },
    {
      key: 'factions',
      label: (
        <span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
          <FireOutlined />
          势力与冲突
          <span style={{ opacity: 0.65, fontSize: 11 }}>({factionItems.length})</span>
        </span>
      ),
      children: (
        <ItemListTab
          items={factionItems}
          loading={loading}
          theme={theme}
          isDark={isDark}
          searchPlaceholder="搜索阵营、宗门派系、矛盾核心..."
          emptyText="暂无势力与冲突记录"
          loadError={loadErrors.world || null}
          onRetry={() => void fetchWorld()}
          onEdit={handleEdit}
          onDelete={handleDelete}
          onCreate={handleCreate}
          onDiscussWithAssistant={handleDiscussWithAssistant}
        />
      ),
    },
  ];

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        width: '100%',
        background: isDark ? dsStatic['neutral-1000'] : dsStatic['neutral-50'],
        color: isDark ? dsStatic['neutral-0'] : dsStatic['neutral-900'],
      }}
    >
      {/* 面板头：外层「AI 成文工作台 / 大纲管理」页签就是标题，
          这里只留视图切换 + 同步推演 + 溢出动作（续写分卷/完结收官）。 */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          padding: '6px 10px',
          borderBottom: `1px solid ${isDark ? dsStatic['neutral-800'] : dsStatic['neutral-200']}`,
          background: isDark ? dsStatic['neutral-900'] : dsStatic['neutral-0'],
          gap: 6,
        }}
      >

        {/* 批5 设定完整度单一入口：面板头常驻按钮（页签栏窄、第六页签会被截断横滚，
            入口必须一眼可见）；再点一次回大纲剧情页签 */}
        <Tooltip title="设定完整度：六个方面完成度与逐项缺口，点去修直达定位">
          <Button
            size="small"
            type={activeTab === 'completeness' && viewMode === 'card' ? 'primary' : 'default'}
            icon={<CheckCircleOutlined />}
            data-testid="outline-completeness-btn"
            onClick={() => {
              if (activeTab === 'completeness' && viewMode === 'card') {
                setActiveTab('outline');
              } else {
                setViewMode('card');
                setActiveTab('completeness');
              }
            }}
            style={{ flexShrink: 0 }}
          >
            设定完整度
          </Button>
        </Tooltip>

        {/* 视图切换：卡片总览 | 文档预览 | 人物图谱（一组，不与内容页签混排） */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 4, minWidth: 0, marginLeft: 'auto' }}>
          <Segmented
            size="small"
            value={viewMode}
            onChange={val => setViewMode(val as 'card' | 'markdown' | 'canvas')}
            options={[
              { label: '卡片总览', value: 'card', icon: <AppstoreOutlined /> },
              { label: '文档预览', value: 'markdown', icon: <FileTextOutlined /> },
              { label: '人物图谱', value: 'canvas', icon: <BranchesOutlined /> },
            ]}
          />
          <Tooltip title="同步推演：从正文提取人物、世界观、时序冲突增量同步至大纲设定">
            <Button
              type="text"
              size="small"
              aria-label="同步推演"
              data-testid="outline-sync-btn"
              icon={<SyncOutlined spin={syncingAnalysis} />}
              loading={syncingAnalysis}
              onClick={handleSyncFromAnalysis}
              style={{ color: dsStatic['brand-300'], height: 26, width: 24, padding: 0, flexShrink: 0 }}
            />
          </Tooltip>
          <Dropdown
            trigger={['click']}
            menu={{
              items: [
                {
                  key: 'continue-volumes',
                  icon: <PlusOutlined />,
                  label: <span data-testid="outline-continue-volumes-btn">续写分卷</span>,
                  title: '承接当前主线、人物与伏笔，在末尾无损追加后续分卷大纲',
                  onClick: () => setContinueVolOpen(true),
                },
                {
                  key: 'plan-finale',
                  icon: <FireOutlined />,
                  label: <span data-testid="outline-plan-finale-btn">完结收官</span>,
                  title: '锁定目标完结总章数，清理超纲未写细纲并生成终局收官细纲',
                  onClick: () => setFinaleOpen(true),
                },
              ],
            }}
          >
            <Button
              type="text"
              size="small"
              aria-label="大纲更多动作"
              icon={<MoreOutlined />}
              style={{ color: theme.textSecondary, height: 26, width: 24, padding: 0, flexShrink: 0 }}
            />
          </Dropdown>
        </div>
      </div>

      {/* 主展示区 */}
      {viewMode === 'canvas' ? (
        <div style={{ flex: 1, minHeight: 0, padding: 6 }}>
          <CharacterGraph3D
            novelId={novelId}
            theme={theme}
            isDark={isDark}
            onWriteWithCharacter={handleWriteWithCharacter}
            focusCharacter={graphFocus}
          />
        </div>
      ) : viewMode === 'markdown' ? (
        <div
          style={{
            flex: 1,
            overflow: 'auto',
            padding: '16px 20px',
            background: isDark ? dsStatic['neutral-1000'] : dsStatic['neutral-50'],
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12, gap: 8, flexWrap: 'wrap' }}>
            <Button size="small" data-testid="outline-export-md" onClick={handleExportMarkdown}>
              导出设定集 .md
            </Button>
            <Button
              size="small"
              icon={<CopyOutlined />}
              onClick={async () => {
                if (await writeClipboardText(compiledMarkdown)) message.success('已复制整书大纲设定 Markdown 全景');
                else message.error('复制失败，请手动选中大纲文本复制');
              }}
            >
              复制 Markdown
            </Button>
            <Button
              type="primary"
              size="small"
              icon={<RobotOutlined />}
              onClick={async () => {
                const ok = await writeClipboardText(
                  `请仔细研读以下整部小说的设定大纲全景，准备开展剧情创作与推演：\n\n${compiledMarkdown}`
                );
                if (!ok) {
                  message.error('复制失败，未打开 AI 助手——请手动选中大纲文本复制');
                  return;
                }
                useGlobalAIAssistantStore.getState().setOpen(true);
                message.success('已复制全景设定并唤起 AI 助手');
              }}
              style={{ background: dsStatic['brand-500'] }}
            >
              与 AI 助手通盘推演
            </Button>
          </div>
          <div
            style={{
              padding: '16px 20px',
              borderRadius: 8,
              background: isDark ? dsStatic['neutral-900'] : dsStatic['neutral-0'],
              border: `1px solid ${isDark ? dsStatic['neutral-800'] : dsStatic['neutral-200']}`,
              whiteSpace: 'pre-wrap',
              fontFamily: 'monospace',
              fontSize: 12,
              lineHeight: 1.7,
              color: isDark ? dsStatic['neutral-200'] : dsStatic['neutral-800'],
            }}
          >
            {compiledMarkdown}
          </div>
        </div>
      ) : activeTab === 'completeness' ? (
        <div style={{ flex: 1, minHeight: 0 }}>
          <SettingCompletenessPanel
            novelId={String(novelId)}
            theme={theme}
            isDark={isDark}
            active={viewMode === 'card'}
            onFix={handleCompletenessFix}
            onDomainAction={handleCompletenessDomainAction}
          />
        </div>
      ) : (
        <Tabs
          activeKey={activeTab}
          onChange={setActiveTab}
          items={tabItems}
          size="small"
          style={{
            flex: 1,
            overflow: 'hidden',
            display: 'flex',
            flexDirection: 'column',
          }}
          tabBarStyle={{
            margin: 0,
            padding: '0 8px',
            borderBottom: `1px solid ${isDark ? dsStatic['neutral-800'] : dsStatic['neutral-200']}`,
            background: isDark ? dsStatic['neutral-900'] : dsStatic['neutral-0'],
          }}
        />
      )}

      {/* 新增/编辑设定弹窗 */}
      <Modal
        title={
          editingItem
            ? `编辑【${tabLabels[activeTab] || '设定'}】`
            : `新增【${tabLabels[activeTab] || '设定'}】`
        }
        open={modalOpen}
        onOk={handleSubmit}
        onCancel={() => setModalOpen(false)}
        okText="保存"
        cancelText="取消"
        destroyOnHidden
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          {activeTab === 'world' && !editingItem && (
            <Form.Item label="条目类型">
              <Radio.Group
                value={createKind}
                onChange={e => setCreateKind(e.target.value)}
                optionType="button"
                options={[
                  { label: '世界观设定', value: 'world' },
                  { label: '物品道具', value: 'item' },
                ]}
              />
            </Form.Item>
          )}
          {editingItem?.panelKind === 'item' && (
            <div style={{ marginBottom: 10, fontSize: 12, color: theme.textTertiary }}>
              物品道具（改主人/地点会自动记一条轨迹流水）
            </div>
          )}
          <Form.Item name="title" label="标题 / 名称" rules={[{ required: true, message: '请输入标题' }]}>
            <Input maxLength={100} placeholder="例如：第1卷·青云初试、大罗天宫、林玄" />
          </Form.Item>
          {activeTab === 'outline' && (
            <Form.Item name="chapter_range" label="章节范围">
              <Input placeholder="例如：第1-10章" />
            </Form.Item>
          )}
          {activeTab === 'character' && (
            <Form.Item name="tags" label="角色标签/身份">
              <Input placeholder="例如：主角、宗门圣女、反派宿敌" />
            </Form.Item>
          )}
          {(activeTab === 'world' || activeTab === 'geography' || activeTab === 'factions') && (
            <Form.Item name="category" label="分类标签">
              <Input placeholder="例如：法则体系、神兵至宝、城池据点、敌对阵营" />
            </Form.Item>
          )}
          <Form.Item name="content" label="设定描述 / 核心内容">
            <TextArea rows={6} maxLength={5000} showCount placeholder="输入详细设定、剧情大纲或人物小传..." />
          </Form.Item>
          {(editingItem?.panelKind === 'item' || (activeTab === 'world' && !editingItem && createKind === 'item')) && (
            <>
              <Form.Item name="owner_id" label="当前主人">
                <Input maxLength={60} placeholder="例如：林玄（换主人会自动记轨迹）" />
              </Form.Item>
              <Form.Item name="location_id" label="当前地点">
                <Input maxLength={60} placeholder="例如：青云宗藏剑阁（换地点会自动记轨迹）" />
              </Form.Item>
            </>
          )}
        </Form>
      </Modal>

      {/* 物品轨迹弹窗：主人/地点变动流水 + 记一条 */}
      <Modal
        title={trajItem ? `物品轨迹 · ${trajItem.title}` : '物品轨迹'}
        open={Boolean(trajItem)}
        onCancel={() => setTrajItem(null)}
        footer={null}
        width={560}
        destroyOnHidden
      >
        <Spin spinning={trajLoading}>
          <div style={{ fontSize: 12, color: theme.textTertiary, marginBottom: 10 }}>
            当前主人：{trajRow?.current_holder || trajItem?.owner_id || '（未记）'}
            {' · '}当前地点：{trajRow?.current_location || trajItem?.location_id || '（未记）'}
          </div>
          {(() => {
            let timeline: any[] = [];
            try {
              timeline = typeof trajRow?.timeline === 'string'
                ? JSON.parse(trajRow.timeline || '[]')
                : (trajRow?.timeline ?? []);
            } catch { timeline = []; }
            if (!Array.isArray(timeline) || timeline.length === 0) {
              return (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description="还没有轨迹流水。在下面记第一条，或在编辑物品时改主人/地点自动记。"
                  style={{ padding: '12px 0' }}
                />
              );
            }
            return (
              <div style={{ maxHeight: 260, overflow: 'auto', marginBottom: 12 }}>
                {[...timeline].reverse().map((ev: any, i: number) => (
                  <div
                    key={i}
                    style={{
                      padding: '8px 10px', marginBottom: 6, borderRadius: 8,
                      background: isDark ? dsStatic['alpha-white-4'] : dsStatic['alpha-black-4'],
                      fontSize: 12, lineHeight: 1.6,
                    }}
                  >
                    <div>
                      {ev.chapter ? <Tag color="cyan" style={{ fontSize: 10 }}>{ev.chapter}</Tag> : null}
                      {ev.holder ? <span>主人：{ev.holder} </span> : null}
                      {ev.location ? <span>地点：{ev.location}</span> : null}
                    </div>
                    {ev.event ? <div>{ev.event}</div> : null}
                    {ev.recorded_at ? (
                      <div style={{ color: theme.textTertiary, fontSize: 11 }}>
                        {String(ev.recorded_at).slice(0, 19).replace('T', ' ')}
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            );
          })()}
          <Form form={trajForm} layout="vertical">
            <Form.Item name="chapter" label="章节（选填）">
              <Input maxLength={40} placeholder="例如：第12章" />
            </Form.Item>
            <Form.Item name="holder" label="新主人">
              <Input maxLength={60} placeholder="物品现在在谁手里" />
            </Form.Item>
            <Form.Item name="location" label="新地点">
              <Input maxLength={60} placeholder="物品现在在哪" />
            </Form.Item>
            <Form.Item name="event" label="发生了什么（选填）">
              <Input maxLength={200} placeholder="例如：被夺走 / 赠予 / 遗落在秘境" />
            </Form.Item>
            <Button type="primary" block loading={trajSaving} onClick={() => void handleAppendTrajectory()}>
              记一条轨迹
            </Button>
          </Form>
        </Spin>
      </Modal>

      {/* AI 情节细化弹窗 */}
      <Modal
        title={`AI 资深策划细化：${refineSource?.title || ''}`}
        open={refineModalOpen}
        onCancel={() => setRefineModalOpen(false)}
        footer={null}
        width={640}
        destroyOnHidden
      >
        <div style={{ marginBottom: 12 }}>
          <Text style={{ fontSize: 12, color: dsStatic['brand-300'], display: 'block', marginBottom: 6 }}>
            资深网文策划 0.85 · 开场-推进-高潮-收尾 四段式 + 爽点/钩子规划
          </Text>
          <Text style={{ fontSize: 12, color: dsStatic['neutral-400'], display: 'block', marginBottom: 6 }}>
            原梗概：{(refineSource?.content || '').slice(0, 200) || '（空）'}
          </Text>
          <Input.TextArea
            placeholder="额外要求（可选，如：增强反转节奏、强化主角高光瞬间）"
            value={extraInstr}
            onChange={e => setExtraInstr(e.target.value)}
            maxLength={300}
            rows={2}
            style={{ marginBottom: 10 }}
          />
          <Button
            type="primary"
            icon={<ThunderboltOutlined />}
            loading={refineLoading}
            onClick={handleRefine}
            block
            style={{ background: dsStatic['brand-500'] }}
          >
            生成细化大纲
          </Button>
        </div>
        {refinedPlot && (
          <div
            style={{
              border: `1px solid ${isDark ? dsStatic['neutral-700'] : dsStatic['neutral-200']}`,
              borderRadius: 8,
              padding: 12,
              background: isDark ? dsStatic['neutral-900'] : dsStatic['neutral-0'],
              maxHeight: 380,
              overflow: 'auto',
            }}
          >
            <Text style={{ fontSize: 12, whiteSpace: 'pre-wrap', color: isDark ? dsStatic['neutral-100'] : dsStatic['neutral-900'] }}>
              {refinedPlot}
            </Text>
            <div style={{ display: 'flex', gap: 8, marginTop: 12, justifyContent: 'flex-end', flexWrap: 'wrap' }}>
              <Button
                icon={<RobotOutlined />}
                onClick={async () => {
                  const prompt = `请根据以下细化大纲与我进行推演：\n\n【标题】${refineSource?.title}\n【情节安排】\n${refinedPlot}`;
                  if (!(await writeClipboardText(prompt))) {
                    message.error('复制失败，未打开 AI 助手——请手动选中细化大纲复制');
                    return;
                  }
                  useGlobalAIAssistantStore.getState().setOpen(true);
                  message.success('已复制细化大纲并唤起 AI 助手');
                }}
              >
                与 AI 助手讨论
              </Button>
              {onWriteWithOutline && (
                <Button
                  type="dashed"
                  icon={<ThunderboltFilled style={{ color: dsStatic['brand-300'] }} />}
                  onClick={() => {
                    if (refineSource) {
                      onWriteWithOutline({
                        ...refineSource,
                        content: refinedPlot,
                      });
                      setRefineModalOpen(false);
                    }
                  }}
                >
                  以此细化大纲成文
                </Button>
              )}
              <Button
                onClick={async () => {
                  if (await writeClipboardText(refinedPlot)) message.success('已复制大纲内容');
                  else message.error('复制失败，请手动选中大纲内容复制');
                }}
              >
                复制
              </Button>
              <Button
                type="primary"
                onClick={handleSaveRefined}
                style={{ background: dsStatic['brand-500'] }}
              >
                保存为新大纲
              </Button>
            </div>
          </div>
        )}
      </Modal>
      {/* Phase 3.2: 无损续写后续分卷弹窗 */}
      <Modal
        open={continueVolOpen}
        title="无损续写后续分卷大纲"
        okText="追加分卷"
        cancelText="取消"
        confirmLoading={continueVolLoading}
        onCancel={() => setContinueVolOpen(false)}
        onOk={async () => {
          if (!novelId) return;
          setContinueVolLoading(true);
          try {
            const res: any = await client.post('/creative/outlines/continue-volumes', {
              novel_id: novelId,
              add_volumes: continueVolCount,
              direction: continueVolDirection,
            }, { timeout: 200000 });
            const added = res?.data?.added_count ?? continueVolCount;
            message.success(`已无损追加 ${added} 卷后续大纲，原大纲全部保留`);
            dispatchMaterialsChanged();
            setContinueVolOpen(false);
            setContinueVolDirection('');
            await fetchOutlines();
          } catch (err) {
            console.error('[OutlineManagementPanel] 续写分卷失败:', err);
            message.error('续写分卷失败，请稍后再试');
          } finally {
            setContinueVolLoading(false);
          }
        }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12, paddingTop: 6 }}>
          <div>
            <div style={{ fontSize: 12.5, marginBottom: 6 }}>追加卷数：</div>
            <Radio.Group
              value={continueVolCount}
              onChange={(e) => setContinueVolCount(Number(e.target.value))}
              optionType="button"
              buttonStyle="solid"
              options={[
                { label: '+1 卷', value: 1 },
                { label: '+2 卷', value: 2 },
                { label: '+3 卷', value: 3 },
                { label: '+5 卷', value: 5 },
              ]}
            />
          </div>
          <div>
            <div style={{ fontSize: 12.5, marginBottom: 6 }}>后续走向提示（可选）：</div>
            <TextArea
              rows={3}
              value={continueVolDirection}
              onChange={(e) => setContinueVolDirection(e.target.value)}
              placeholder="例如：主角飞升中州，揭开师门灭门真相并收束第一卷玉佩伏笔…"
              maxLength={400}
            />
          </div>
        </div>
      </Modal>

      {/* Phase 3.2: 规划完结收官弹窗 */}
      <Modal
        open={finaleOpen}
        title="规划完结收官"
        okText="生成终局细纲"
        cancelText="取消"
        confirmLoading={finaleLoading}
        onCancel={() => setFinaleOpen(false)}
        onOk={async () => {
          if (!novelId) return;
          setFinaleLoading(true);
          try {
            const res: any = await client.post('/creative/outlines/plan-finale', {
              novel_id: novelId,
              target_total_chapters: finaleTargetChapters,
              ending_tone: finaleTone,
            }, { timeout: 200000 });
            const pruned = res?.data?.pruned_count ?? 0;
            message.success(`终局收官细纲已生成${pruned > 0 ? `（并清理 ${pruned} 条超纲未写细纲）` : ''}`);
            dispatchMaterialsChanged();
            setFinaleOpen(false);
            await fetchOutlines();
          } catch (err) {
            console.error('[OutlineManagementPanel] 规划完结收官失败:', err);
            message.error('规划完结收官失败，请稍后再试');
          } finally {
            setFinaleLoading(false);
          }
        }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12, paddingTop: 6 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontSize: 12.5 }}>目标完结总章数：</span>
            <InputNumber
              min={5}
              max={2000}
              value={finaleTargetChapters}
              onChange={(v) => setFinaleTargetChapters(Number(v) || 100)}
              style={{ width: 110 }}
            />
            <span style={{ fontSize: 12, color: theme.textTertiary }}>章</span>
          </div>
          <div>
            <div style={{ fontSize: 12.5, marginBottom: 6 }}>结局基调：</div>
            <Radio.Group
              value={finaleTone}
              onChange={(e) => setFinaleTone(e.target.value)}
              optionType="button"
              options={[
                { label: '圆满收官', value: '圆满收官' },
                { label: '热血留白', value: '热血留白' },
                { label: '悲壮反转', value: '悲壮反转' },
              ]}
            />
          </div>
        </div>
      </Modal>
    </div>
  );
}

/**
 * OutlineManagementPanel.tsx
 * 大纲设定总览 · 六大核心视界融合面板
 *
 * 核心特性：
 * 1. 深度承接六大维度内容（大纲剧情、世界观百科、人物角色、地理空间、史诗时间线、势力与冲突）
 * 2. 多态视图切换：【卡片列表】、【结构化 Markdown 文档】与【3D星系拓扑/空间画布】自由切换
 * 3. 吸收 vvd-word 深空暗夜设计美学与低认知成本卡片交互
 * 4. 推演成果一键双向增量同步（与 AI-Reader 章节推演分析引擎互通）
 * 5. 剧情细化（资深网文策划 0.85 四段式）与以此大纲/人物触发 AI 创作闭环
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
  CloseOutlined,
  PushpinOutlined,
  SyncOutlined,
  BranchesOutlined,
  FileTextOutlined,
  CompassOutlined,
  HistoryOutlined,
  FireOutlined,
  CopyOutlined,
  AppstoreOutlined,
  HolderOutlined,
  MoreOutlined,
} from '@ant-design/icons';
import {
  outlinesApi,
  worldApi,
  charactersApi,
  plotApi,
  characterGraph3DApi,
  timelineApi,
} from '@/api/creative';
import CharacterGraph3D from './CharacterGraph3D';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import client from '@/api/client';
import { dsStatic } from '@/design-system/tokens/static';
import type { ThemeColors } from './editorTypes';
import { normalizePanelItem } from './workMaterials';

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
}

interface OutlineManagementPanelProps {
  novelId: string;
  theme: ThemeColors;
  isDark: boolean;
  onClose?: () => void;
  /** 固定到 AI 成文工作台位置（由父组件触发，打开 dock 状态） */
  onDock?: () => void;
  /** 是否已固定到 AI 成文工作台位置 */
  docked?: boolean;
  chapterId?: string | null;
  /** 以此大纲成文联动 */
  onWriteWithOutline?: (item: CreativeItem) => void;
  /** 默认选中的 Tab 维度（非受控时） */
  defaultActiveTab?: string;
  /** 受控 Tab：左栏资料树点不同节点要打开对应 Tab（plan-left §4 坑 4）。
   *  传了 activeTab 即受控，面板内切 Tab 经 onActiveTabChange 回写父级。 */
  activeTab?: string;
  onActiveTabChange?: (tab: string) => void;
  /** 受控视图（卡片/Markdown/3D 关系图）；左栏「人物关系图」直达 canvas */
  viewMode?: 'card' | 'markdown' | 'canvas';
  onViewModeChange?: (mode: 'card' | 'markdown' | 'canvas') => void;
  /** 外部新建请求信号：>0 时打开当前 Tab 的新增弹窗，处理后回调父级清零（防重挂载重弹） */
  createRequestSignal?: number;
  onCreateRequestHandled?: () => void;
  /** 是否作为独立页面容器呈现（如阅读器大纲设定总览页） */
  isStandalonePage?: boolean;
  /** 外层已有「大纲管理」页签作标题时隐藏本面板标题行（停靠右栏去套娃：
   *  一层标题只留外层页签，面板头只剩视图切换 + 动作） */
  hideTitle?: boolean;
  /** 打开多阵营势力地缘政治推演沙盘 */
  onOpenGeopolitics?: () => void;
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
  categoryFilter,
  extraAction,
  emptyAction,
  onReorder,
  loadError,
  onRetry,
}: {
  items: CreativeItem[];
  loading: boolean;
  theme: ThemeColors;
  isDark: boolean;
  searchPlaceholder: string;
  emptyText: string;
  onEdit: (item: CreativeItem) => void;
  onDelete: (id: string) => void;
  onCreate: () => void;
  onRefine?: (item: CreativeItem) => void;
  onWriteWithOutline?: (item: CreativeItem) => void;
  onDiscussWithAssistant?: (item: CreativeItem) => void;
  categoryFilter?: (item: CreativeItem) => boolean;
  extraAction?: React.ReactNode;
  /** 空态真按钮（文案与按钮对齐，不指不存在的右上角） */
  emptyAction?: React.ReactNode;
  onReorder?: (newItems: CreativeItem[]) => void;
  /** A11：加载失败错误态（与真空区分；错误态不引导新增） */
  loadError?: string | null;
  onRetry?: () => void;
}) {
  const [keyword, setKeyword] = useState('');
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

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', padding: '8px 12px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 10, gap: 8 }}>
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
              description={emptyText}
              style={{ padding: '24px 0 16px' }}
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
                      onConfirm={() => onDelete(item.id)}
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
  onClose,
  onDock,
  docked = false,
  onWriteWithOutline,
  defaultActiveTab = 'outline',
  activeTab: controlledActiveTab,
  onActiveTabChange,
  viewMode: controlledViewMode,
  onViewModeChange,
  createRequestSignal = 0,
  onCreateRequestHandled,
  isStandalonePage = false,
  hideTitle = false,
  onOpenGeopolitics,
}: OutlineManagementPanelProps) {
  const [innerActiveTab, setInnerActiveTab] = useState(defaultActiveTab);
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

  // 六大核心维度数据集
  const [outlineItems, setOutlineItems] = useState<CreativeItem[]>([]);
  const [worldItems, setWorldItems] = useState<CreativeItem[]>([]);
  const [characterItems, setCharacterItems] = useState<CreativeItem[]>([]);
  const [timelineItems, setTimelineItems] = useState<CreativeItem[]>([]);
  const [itemItems, setItemItems] = useState<CreativeItem[]>([]);
  const [loading, setLoading] = useState(false);
  // A11：五类数据加载失败与真空分开记（key: outline/world/character/timeline/item）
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

  // 4. 获取时间线事件
  const fetchTimeline = useCallback(async () => {
    if (!novelId) return;
    try {
      const res = (await timelineApi.list(novelId)) as any;
      if (res.code === 0 || res.data) {
        setTimelineItems((res.data || []).map((r: any) => normalizePanelItem('timeline', r)));
        clearLoadError('timeline');
      }
    } catch (e: any) {
      markLoadError('timeline', '时间线');
      console.warn('[OutlineManagementPanel] 时间线读取失败: ' + (e?.message || '请稍后再试'));
    }
  }, [novelId, clearLoadError, markLoadError]);

  // 5. 获取物品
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
      fetchTimeline(),
      fetchItems(),
    ]);
    setLoading(false);
  }, [fetchOutlines, fetchWorld, fetchCharacters, fetchTimeline, fetchItems]);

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
        message.success(data.message || '推演成果已成功沉淀同步到大纲设定！');
        await fetchAll();
      } else {
        message.info('未发现可同步的推演成果');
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

  // 分类过滤（地理据点、宗门势力）
  const geographyItems = useMemo(() => {
    return worldItems.filter(
      w =>
        w.category?.includes('地理') ||
        w.category?.includes('据点') ||
        w.category?.includes('城池') ||
        w.category?.includes('秘境') ||
        w.tags?.includes('地理')
    );
  }, [worldItems]);

  const factionItems = useMemo(() => {
    return worldItems.filter(
      w =>
        w.category?.includes('势力') ||
        w.category?.includes('宗门') ||
        w.category?.includes('门派') ||
        w.category?.includes('阵营') ||
        w.category?.includes('冲突') ||
        w.tags?.includes('势力')
    );
  }, [worldItems]);

  const conceptWorldItems = useMemo(() => {
    const nonGeoFaction = worldItems.filter(
      w =>
        !w.category?.includes('地理') &&
        !w.category?.includes('据点') &&
        !w.category?.includes('城池') &&
        !w.category?.includes('秘境') &&
        !w.category?.includes('势力') &&
        !w.category?.includes('宗门') &&
        !w.category?.includes('门派') &&
        !w.category?.includes('阵营')
    );
    const mappedItems = itemItems.map(it => ({
      ...it,
      category: it.category || '神兵至宝',
    }));
    return [...nonGeoFaction, ...mappedItems];
  }, [worldItems, itemItems]);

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

    md += `## 三、核心人物角色与人设 (${characterItems.length} 位人物)\n\n`;
    if (characterItems.length === 0) {
      md += `*暂无人物档案。*\n\n`;
    } else {
      characterItems.forEach(item => {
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

    md += `## 五、史诗时间线与核心大事件 (${timelineItems.length} 个纪元/事件)\n\n`;
    if (timelineItems.length === 0) {
      md += `*暂无时间线事件。*\n\n`;
    } else {
      timelineItems.forEach((item, idx) => {
        md += `### ⏳ ${idx + 1}. ${item.title}${item.chapter_range ? ` (${item.chapter_range})` : ''}\n\n`;
        md += `${item.content || '暂无事件记录'}\n\n`;
      });
    }

    md += `## 六、阵营势力与矛盾冲突 (${factionItems.length} 个势力)\n\n`;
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
    timelineItems,
    factionItems,
  ]);

  const getApi = (tab: string) => {
    switch (tab) {
      case 'outline':
        return outlinesApi;
      case 'character':
        return charactersApi;
      case 'timeline':
        return timelineApi;
      default:
        return worldApi;
    }
  };

  const handleCreate = () => {
    // A11：当前类数据没读到时不引导新增（防重复建）
    const errKey = activeTab === 'geography' || activeTab === 'factions' ? 'world' : activeTab;
    if (loadErrors[errKey]) {
      message.warning('这类数据还没读到，先重新读取，确认真空再新增，避免重复。');
      return;
    }
    setEditingItem(null);
    form.resetFields();
    if (activeTab === 'geography') {
      form.setFieldsValue({ category: '地理据点' });
    } else if (activeTab === 'factions') {
      form.setFieldsValue({ category: '宗门势力' });
    }
    setModalOpen(true);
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

  const handleDelete = async (id: string) => {
    try {
      const api = getApi(activeTab);
      await api.remove(id);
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

  const handleDiscussWithAssistant = (item: CreativeItem) => {
    const tabName = tabLabels[activeTab] || '设定';
    const prompt = `请围绕《${item.title}》的【${tabName}】与我进行深入讨论与推演，探讨情节展开、人物动机与核心冲突：\n\n【标题】${item.title}\n【内容】\n${item.content}`;
    useGlobalAIAssistantStore.getState().setPendingPrompt(prompt);
    useGlobalAIAssistantStore.getState().setOpen(true);
    if (typeof navigator !== 'undefined' && navigator.clipboard) {
      navigator.clipboard.writeText(prompt).catch(() => {});
    }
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
      const api = getApi(activeTab);
      // 按后端真实字段名与 novel_id 类型组装（人物 novel_id=str，其余 int；
      // 世界观 name/description、时间线 title/description，此前统一 title/content 会 422）
      let payload: Record<string, any>;
      if (activeTab === 'character') {
        payload = {
          novel_id: String(novelId),
          name: values.title || values.name,
          alias: values.tags || values.alias || '',
          description: values.content || values.description || '',
        };
      } else if (activeTab === 'timeline') {
        payload = {
          novel_id: Number(novelId),
          title: values.title,
          description: values.content || '',
        };
      } else if (activeTab === 'outline') {
        payload = {
          novel_id: novelId,
          title: values.title,
          content: values.content || '',
          chapter_range: values.chapter_range || '',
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

  const tabLabels: Record<string, string> = {
    outline: '大纲剧情',
    world: '世界观百科',
    character: '人物角色',
    geography: '地理空间',
    timeline: '史诗时间线',
    factions: '势力与冲突',
  };

  // 六大核心 Tab 定义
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
          emptyText="暂无大纲，可同步推演自动沉淀，或点「新增」手动添加"
          loadError={loadErrors.outline || null}
          onRetry={() => void fetchOutlines()}
          emptyAction={
            <Button
              size="small"
              icon={<SyncOutlined spin={syncingAnalysis} />}
              loading={syncingAnalysis}
              onClick={handleSyncFromAnalysis}
            >
              同步推演
            </Button>
          }
          onEdit={handleEdit}
          onDelete={handleDelete}
          onCreate={handleCreate}
          onRefine={openRefine}
          onWriteWithOutline={onWriteWithOutline}
          onDiscussWithAssistant={handleDiscussWithAssistant}
          onReorder={handleReorderOutlines}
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
        <ItemListTab
          items={conceptWorldItems}
          loading={loading}
          theme={theme}
          isDark={isDark}
          searchPlaceholder="搜索力量体系、法则、神兵物品..."
          emptyText="暂无世界观设定"
          loadError={loadErrors.world || null}
          onRetry={() => void fetchWorld()}
          onEdit={handleEdit}
          onDelete={handleDelete}
          onCreate={handleCreate}
          onDiscussWithAssistant={handleDiscussWithAssistant}
        />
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
      ),
    },
    {
      key: 'timeline',
      label: (
        <span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
          <HistoryOutlined />
          史诗时间线
          <span style={{ opacity: 0.65, fontSize: 11 }}>({timelineItems.length})</span>
        </span>
      ),
      children: (
        <ItemListTab
          items={timelineItems}
          loading={loading}
          theme={theme}
          isDark={isDark}
          searchPlaceholder="搜索纪元画卷与核心大事件..."
          emptyText="暂无时间线事件"
          loadError={loadErrors.timeline || null}
          onRetry={() => void fetchTimeline()}
          onEdit={handleEdit}
          onDelete={handleDelete}
          onCreate={handleCreate}
          onDiscussWithAssistant={handleDiscussWithAssistant}
        />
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
          extraAction={
            onOpenGeopolitics ? (
              <Button
                size="small"
                icon={<FireOutlined />}
                onClick={onOpenGeopolitics}
                style={{ color: 'var(--ds-accent)' }}
              >
                地缘推演沙盘
              </Button>
            ) : undefined
          }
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
      {/* 面板头（去套娃后只剩一层）：
          - 停靠右栏 hideTitle：外层「AI 成文工作台 / 大纲管理」页签就是标题，
            这里不再重复「大纲管理」标题与「工作台」徽标，只留视图切换 + 动作；
          - 悬浮 / 独立页：无外层页签，保留一层标题（无徽标）。
          低频动作（续写分卷 / 完结收官）收进溢出菜单——此前三颗文字按钮
          在 420px 右栏里整体溢出视口、根本点不到；同步推演留图标按钮，
          与空态「同步推演」真按钮同名同动作。 */}
      <div
        data-drag-handle={!isStandalonePage ? true : undefined}
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          padding: isStandalonePage ? '8px 16px' : '6px 10px',
          borderBottom: `1px solid ${isDark ? dsStatic['neutral-800'] : dsStatic['neutral-200']}`,
          background: isDark ? dsStatic['neutral-900'] : dsStatic['neutral-0'],
          cursor: isStandalonePage ? 'default' : 'grab',
          userSelect: 'none',
          gap: 6,
        }}
      >
        {!hideTitle && (
          <div
            style={{
              fontSize: 13,
              fontWeight: 600,
              color: isDark ? dsStatic['neutral-0'] : dsStatic['neutral-900'],
              whiteSpace: 'nowrap',
              flexShrink: 0,
            }}
          >
            {isStandalonePage ? '大纲设定总览' : '大纲管理'}
          </div>
        )}

        {/* 视图切换：卡片总览 | 文档预览 | 3D 关系图（一组，不与内容页签混排） */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 4, minWidth: 0, marginLeft: hideTitle ? 0 : 'auto' }}>
          <Segmented
            size="small"
            value={viewMode}
            onChange={val => setViewMode(val as 'card' | 'markdown' | 'canvas')}
            options={[
              { label: '卡片总览', value: 'card', icon: <AppstoreOutlined /> },
              { label: '文档预览', value: 'markdown', icon: <FileTextOutlined /> },
              { label: '3D 关系图', value: 'canvas', icon: <BranchesOutlined /> },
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
          {!isStandalonePage && !docked && onDock && (
            <Tooltip title="固定到工作台位置">
              <Button
                type="text"
                size="small"
                aria-label="固定到工作台位置"
                icon={<PushpinOutlined />}
                onClick={onDock}
                style={{ color: dsStatic['neutral-400'], height: 26, width: 24, padding: 0, flexShrink: 0 }}
              />
            </Tooltip>
          )}
          {!isStandalonePage && !hideTitle && onClose && (
            <Tooltip title="关闭面板">
              <Button
                type="text"
                size="small"
                aria-label="关闭面板"
                icon={<CloseOutlined />}
                onClick={onClose}
                style={{ color: dsStatic['neutral-400'], height: 26, width: 24, padding: 0, flexShrink: 0 }}
              />
            </Tooltip>
          )}
        </div>
      </div>

      {/* 主展示区 */}
      {viewMode === 'canvas' ? (
        <div style={{ flex: 1, minHeight: 0, padding: isStandalonePage ? 12 : 6 }}>
          <CharacterGraph3D
            novelId={novelId}
            theme={theme}
            isDark={isDark}
            onWriteWithCharacter={handleWriteWithCharacter}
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
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12, gap: 8 }}>
            <Button
              size="small"
              icon={<CopyOutlined />}
              onClick={() => {
                navigator.clipboard.writeText(compiledMarkdown);
                message.success('已复制整书大纲设定 Markdown 全景');
              }}
            >
              复制 Markdown
            </Button>
            <Button
              type="primary"
              size="small"
              icon={<RobotOutlined />}
              onClick={() => {
                navigator.clipboard.writeText(
                  `请仔细研读以下整部小说的设定大纲全景，准备开展剧情创作与推演：\n\n${compiledMarkdown}`
                );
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
        </Form>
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
                onClick={() => {
                  const prompt = `请根据以下细化大纲与我进行推演：\n\n【标题】${refineSource?.title}\n【情节安排】\n${refinedPlot}`;
                  navigator.clipboard.writeText(prompt);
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
                onClick={() => {
                  navigator.clipboard.writeText(refinedPlot);
                  message.success('已复制大纲内容');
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
            });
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
            });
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

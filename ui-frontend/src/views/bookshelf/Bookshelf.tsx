import { searchMatch } from '@/utils/pinyinSearch';
import React, { useState, useMemo, useCallback, useEffect, useRef, lazy, Suspense } from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import { HomeScreenActionWidget } from '../../components/HomeScreenActionWidget';
import {
  Card,
  Button,
  Input,
  Select,
  Modal,
  Tag,
  Row,
  Col,
  Typography,
  Switch,
  Progress,
  App as AntdApp,
  Spin,
  Popconfirm,
  Checkbox,
  Space,
  InputNumber,
  Dropdown,
} from 'antd';
import {
  PlusOutlined,
  ImportOutlined,
  SearchOutlined,
  DeleteOutlined,
  ExportOutlined,
  SettingOutlined,
  BookOutlined,
  FileTextOutlined,
  RocketOutlined,
  CheckSquareOutlined,
  CloseSquareOutlined,
  DatabaseOutlined,
  RobotOutlined,
  CloudDownloadOutlined,
  ArrowLeftOutlined,
  EllipsisOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { openWorkspaceTab } from '@/utils/openWorkspaceTab';
import { useNovelStore } from '../../stores/useNovelStore';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { usePageCapability } from '../../hooks/usePageCapability';
import { novelApi } from '../../api/novel';
import { discoveryApi } from '../../api/discovery';
import { exportNovelTxt, getDownloadProgress, deleteNovel as deleteLibraryNovel } from '../../api/downloader';
import client, { clientV1 } from '../../api/client';
import DownloadedNovelDrawer from './DownloadedNovelDrawer';
import { useIncubationStore } from '../../stores/useIncubationStore';
import IncubationCard from '../../components/incubation/IncubationCard';
import ProjectFilter, { type IncubationFilter } from '../../components/incubation/ProjectFilter';
import EmptyIncubationState from '../../components/incubation/EmptyIncubationState';
import { EmptyState, LoadingSkeleton } from '../../design-system/feedback';
import CreateProjectButton from '../../components/incubation/CreateProjectButton';
import { projectDisplayName } from '../../components/incubation/projectDelete';
import type { IncubationProject } from '../../types/incubation';
import { KeepAlive } from 'react-activation';

const AuthorPlatformPanel = lazy(() => import('./AuthorPlatformPanel'));

const { Title, Text } = Typography;
export * from './bookshelfHelpers';
import {
  SORT_OPTIONS,
  getThemedStyles,
  formatWordCount,
  getNovelChannel,
} from './bookshelfHelpers';
import { NovelCard } from './NovelCard';
import { useWindowedList } from '../../hooks/useWindowedList';
import { ImportNovelModal } from './ImportNovelModal';
import { BatchDeleteConfirmModal } from './BatchDeleteConfirmModal';


// ==================== 错误边界（类组件捕获渲染异常） ====================
class BookshelfErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { hasError: boolean; error: Error | null }
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error) {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: React.ErrorInfo) {
    console.error('[BookshelfErrorBoundary]', error, errorInfo);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{ padding: 40, textAlign: 'center', color: 'var(--ds-text-secondary)' }}>
          <div style={{ fontSize: 32, marginBottom: 12 }}>⚠️</div>
          <div style={{ fontSize: 16, fontWeight: 500, marginBottom: 8 }}>作品卡片加载异常</div>
          <div style={{ fontSize: 13 }}>{this.state.error?.message || '未知错误'}</div>
          <button
            type="button"
            onClick={() => this.setState({ hasError: false, error: null })}
            style={{
              marginTop: 16,
              padding: '8px 20px',
              borderRadius: 'var(--ds-radius-small)',
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-surface)',
              color: 'var(--ds-text-primary)',
              cursor: 'pointer',
            }}
          >
            重试
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

  // ==================== 主组件 ====================

/* 帧率第二轮（2026-12-23）：书架真虚拟化。78 卡全量渲染滚动 15.7fps，
   content-visibility 只到 ~40fps；只渲染可见行 ± 缓冲，屏外等高占位。
   帧率第三轮：抽成独立 memo 组件，滚动窗口状态收在网格内部——旧实现
   range 状态在 Bookshelf 本体，滚一行整页 JSX（页头/页签/弹窗）全重跑，
   沙箱滚动只有 ~35fps。行高可算：封面宽 = 列宽（封顶 260），封面 3:4，
   卡下信息无封面 33px / 有封面（含两行书名）76px，行距 26。
   批量选择走数据层，不依赖 DOM 全量存在。 */
const ShelfGrid = React.memo(function ShelfGrid({
  novels,
  isDark,
  onEdit,
  onViewNovel,
  onDelete,
  getMoreMenuItems,
  batchMode,
  selectedIds,
  onToggleSelect,
}: {
  novels: any[];
  isDark: boolean;
  onEdit: (id: string) => void;
  onViewNovel: (id: string) => void;
  onDelete: (id: string) => void;
  getMoreMenuItems: (id: string) => any[];
  batchMode: boolean;
  selectedIds: Set<string>;
  onToggleSelect: (id: string) => void;
}) {
  const [shelfWidth, setShelfWidth] = useState(1290);
  const shelfCols = Math.max(1, Math.floor((shelfWidth + 26) / (216 + 26)));
  const shelfRowHeights = useMemo(() => {
    const colW = Math.min(260, (shelfWidth - (shelfCols - 1) * 26) / shelfCols);
    const coverH = (colW * 4) / 3;
    const rows = Math.ceil(novels.length / shelfCols);
    return Array.from({ length: rows }, (_, r) => {
      const rowNovels = novels.slice(r * shelfCols, (r + 1) * shelfCols);
      const rowHasCover = rowNovels.some((n: any) => n.coverUrl || n.cover_url || n.cover);
      const rowH = coverH + (rowHasCover ? 76 : 33);
      return rowH + (r < rows - 1 ? 26 : 0);
    });
  }, [novels, shelfCols, shelfWidth]);
  const {
    containerRef: shelfGridRef,
    range: shelfRange,
    width: shelfMeasuredWidth,
  } = useWindowedList(shelfRowHeights, 450);
  useEffect(() => {
    if (shelfMeasuredWidth > 0 && Math.abs(shelfMeasuredWidth - shelfWidth) > 1) {
      setShelfWidth(shelfMeasuredWidth);
    }
  }, [shelfMeasuredWidth, shelfWidth]);
  const shelfVisibleNovels = novels.slice(
    shelfRange.start * shelfCols,
    shelfRange.end * shelfCols,
  );
  return (
    /* 窗口化网格：外层等高占位撑滚动条，内层只渲染可见行 ± 缓冲。
       列数按容器宽算（minmax(216px,1fr) 同口径，单本不撑巨卡）。 */
    <div
      ref={shelfGridRef}
      data-testid="bookshelf-virtual-grid"
      style={{ position: 'relative', height: shelfRange.total }}
    >
      <div
        style={{
          position: 'absolute',
          top: shelfRange.topSpacer,
          left: 0,
          right: 0,
          display: 'grid',
          // 帧率第三轮：窗口层提升合成层，滚动复用已光栅瓦片（A/B 54->58fps）
          willChange: 'transform',
          gridTemplateColumns: `repeat(${shelfCols}, minmax(216px, 1fr))`,
          gap: 26,
          alignItems: 'stretch',
        }}
      >
        {shelfVisibleNovels.map((novel, i) => {
          const row = shelfRange.start + Math.floor(i / shelfCols);
          const rowH = (shelfRowHeights[row] || 0) - (row < shelfRowHeights.length - 1 ? 26 : 0);
          // contain 隔离单卡布局，滚动现挂不牵连整行（帧率第三轮）。
          // 不用 paint containment：会裁掉 hover 上浮 4px 与卡片阴影。
          return (
            <div key={novel.id} style={{ minWidth: 0, width: '100%', maxWidth: 260, height: rowH, contain: 'layout style' }}>
              <NovelCard
                novel={novel}
                isDark={isDark}
                onEdit={onEdit}
                onViewNovel={onViewNovel}
                onDelete={onDelete}
                getMoreMenuItems={getMoreMenuItems}
                batchMode={batchMode}
                selected={selectedIds.has(novel.id)}
                onToggleSelect={onToggleSelect}
              />
            </div>
          );
        })}
      </div>
      {/* 批4B 类别4：原网格末尾虚线「新建作品」卡与页头主按钮同屏重复，删一处 */}
    </div>
  );
});

export default function Bookshelf() {
  const navigate = useNavigate();
  const { novels, addNovel, deleteNovel, loadChapters, currentNovel, setCurrentNovel, loadNovels, isLoading, isInitialized } = useNovelStore();
  const { theme: currentTheme } = useSettingsStore();
  const isDark = currentTheme === 'dark';
  const styles = useMemo(() => getThemedStyles(isDark), [isDark]);
  const { message: messageApi } = AntdApp.useApp();

  // RAG 检索分栏状态
  const openRagTab = () => openWorkspaceTab(navigate, '/bookshelf/rag', '跨书 AI 智能检索', 'page:/bookshelf/rag');
  const openDownloadedNovelTab = (dn: any) => {
    if (!dn?.id) return;
    const path = `/bookshelf/downloaded/${encodeURIComponent(String(dn.id))}`;
    openWorkspaceTab(navigate, path, `下载 · ${dn.title || '小说详情'}`, `page:/bookshelf/downloaded/${dn.id}`);
  };

  // 番茄作家平台切换状态
  const [showAuthorPlatform, setShowAuthorPlatform] = useState(false);

  // V15.0 Agent 页面能力注册
  usePageCapability(
    '/',
    'Bookshelf',
    'bookshelf',
    [
      { id: 'bookshelf.list_novels', description: '获取小说列表', type: 'query', permission: 'auto' },
      { id: 'bookshelf.create_novel', description: '创建新小说', type: 'mutation', permission: 'confirm' },
      { id: 'bookshelf.select_novel', description: '选中指定小说', type: 'mutation', permission: 'auto' },
      { id: 'bookshelf.search', description: '搜索小说', type: 'query', permission: 'auto' },
    ],
    () => [
      { name: 'novels', type: 'array', description: '小说列表', value: novels.map(n => ({ id: n.id, title: n.title })) },
      { name: 'currentNovel', type: 'object', description: '当前选中小说', value: currentNovel ? { id: currentNovel.id, title: currentNovel.title } : null },
      { name: 'novelCount', type: 'number', description: '小说总数', value: novels.length },
    ]
  );

  // 组件挂载时从后端API加载数据
  useEffect(() => {
    loadNovels();
  }, [loadNovels]);

  /* ==================== 作品孵化区（第一阶段·第一步） ==================== */
  const incubationProjects = useIncubationStore((s) => s.projects);
  const loadIncubationProjects = useIncubationStore((s) => s.loadProjects);
  const incubationLoaded = useIncubationStore((s) => s.isLoaded);
  const renameProject = useIncubationStore((s) => s.renameProject);
  const duplicateProject = useIncubationStore((s) => s.duplicateProject);
  const archiveProject = useIncubationStore((s) => s.archiveProject);
  const deleteProject = useIncubationStore((s) => s.deleteProject);

  useEffect(() => {
    loadIncubationProjects();
  }, [loadIncubationProjects]);

  const [incubationFilter, setIncubationFilter] = useState<IncubationFilter>('all');
  const [renameTarget, setRenameTarget] = useState<IncubationProject | null>(null);
  const [renameDraft, setRenameDraft] = useState('');

  /** 孵化项目筛选 + 计数 */
  const filteredIncubation = useMemo(() => {
    const visible = incubationProjects.filter((p) => !p.archived);
    const archived = incubationProjects.filter((p) => p.archived);
    const counts: Record<IncubationFilter, number> = {
      all: visible.length,
      not_started: 0,
      in_progress: 0,
      completed: 0,
      archived: archived.length,
    };
    for (const p of visible) {
      if (p.status === 'not_started') counts.not_started += 1;
      else if (p.status === 'in_progress') counts.in_progress += 1;
      else counts.completed += 1;
    }
    switch (incubationFilter) {
      case 'not_started':
        return visible.filter((p) => p.status === 'not_started');
      case 'in_progress':
        return visible.filter((p) => p.status === 'in_progress');
      case 'completed':
        return visible.filter((p) => p.status === 'completed_pending' || p.status === 'completed_linked');
      case 'archived':
        return archived;
      default:
        return visible;
    }
  }, [incubationProjects, incubationFilter]);

  /** 状态点击行为（spec 六）：已完成待创建→孵化中心；已完成已创建→创作页面；其余→该项目唯一的页面 */
  const handleOpenIncubation = useCallback(
    (project: IncubationProject) => {
      if (project.archived) return;
      if (project.status === 'completed_linked' && project.linked_novel_id) {
        navigate(`/chapters/${project.linked_novel_id}`);
        return;
      }
      // 这里原本对 current_step === 'source_processing' 特判跳 /incubate/:id/process，
      // 但路由表里从来没有这条（原 IncubationProcessingPage 也没挂在任何路由上），
      // 实测点进去就是 404 页；该页已于 2026-09-30 随创作流水线整体移除。
      // 来源处理是孵化工作区内部的一个阶段，不是独立页面。
      navigate(`/incubate/${project.project_id}/workspace`);
    },
    [navigate]
  );

  const handleOpenIncubationNovel = useCallback(
    (project: IncubationProject) => {
      if (project.linked_novel_id) navigate(`/chapters/${project.linked_novel_id}`);
    },
    [navigate]
  );

  const handleRenameIncubation = useCallback(async () => {
    if (renameTarget && renameDraft.trim()) {
      await renameProject(renameTarget.project_id, renameDraft.trim());
      messageApi.success('项目已重命名');
    }
    setRenameTarget(null);
    setRenameDraft('');
  }, [renameTarget, renameDraft, renameProject, messageApi]);

  const handleDuplicateIncubation = useCallback(
    async (project: IncubationProject) => {
      const copy = await duplicateProject(project.project_id);
      if (copy) messageApi.success(`已复制为「${projectDisplayName(copy)}」`);
    },
    [duplicateProject, messageApi]
  );

  const handleToggleArchive = useCallback(
    async (project: IncubationProject) => {
      await archiveProject(project.project_id, !project.archived);
      messageApi.success(project.archived ? '已取消归档' : '已归档');
    },
    [archiveProject, messageApi]
  );

  const handleDeleteIncubation = useCallback(
    async (project: IncubationProject) => {
      await deleteProject(project.project_id);
      messageApi.success(`已删除孵化项目「${projectDisplayName(project)}」`);
    },
    [deleteProject, messageApi]
  );

  const handleIncubationCreated = useCallback(
    (project: IncubationProject) => {
      navigate(`/incubate/${project.project_id}/workspace`);
    },
    [navigate]
  );

  // V11.3: 加载下载器数据库中的小说
  const [downloadedNovels, setDownloadedNovels] = useState<any[]>([]);
  const [showFailedRecords, setShowFailedRecords] = useState(false);
  const loadDownloadedNovels = useCallback(async () => {
    try {
      const res: any = await clientV1.get('/downloader/library/novels');
      const list = res?.data?.novels || res?.novels || [];
      setDownloadedNovels(list);
    } catch {
      // 下载器API不可用时静默
    }
  }, []);
  useEffect(() => {
    loadDownloadedNovels();
  }, [loadDownloadedNovels]);

  // novels 目录中的合并版 TXT（novels/<书名>/<书名>.txt）——书库卡片标注「书名 TXT」与目录同步
  const [exportedTxtNames, setExportedTxtNames] = useState<string[]>([]);
  useEffect(() => {
    clientV1
      .get('/downloader/download/exported-txt-list')
      .then((res: any) => {
        const files = res?.data?.files || res?.files || [];
        // 站点分包（书名(1-500章).txt）不算「有合并版」，只认 kind=merged
        setExportedTxtNames(
          files.filter((f: any) => f.kind !== 'segment').map((f: any) => f.name).filter(Boolean),
        );
      })
      .catch(() => {
        // 接口不可用时静默（旧后端无此端点）
      });
  }, []);

  // V11.4: 下载书库详情抽屉
  const [libraryDrawerNovel, setLibraryDrawerNovel] = useState<any | null>(null);

  // V11.5: 下载书库卡片快捷删除
  const [deletingLibraryId, setDeletingLibraryId] = useState<string | null>(null);

  // 顶部主导航 Tab：书架主页 / 作品孵化 / 下载书库。
  // **停在哪个 tab 只由地址栏 ?tab= 决定**：以前它是 useState（只在挂载时读一次 URL），
  // 切 tab 不写回地址 → 后退键回不去、刷新掉回书架、复制链接给别人是另一个界面，
  // 壳的面包屑/命令中心也永远看不见「下载书库」这个状态。
  const [searchParams, setSearchParams] = useSearchParams();
  const urlTab = searchParams.get('tab');
  const activeTab: 'bookshelf' | 'incubation' | 'download' =
    urlTab === 'incubation' || urlTab === 'download' ? urlTab : 'bookshelf';
  const setActiveTab = useCallback(
    (next: 'bookshelf' | 'incubation' | 'download') => {
      setSearchParams((prev) => {
        const p = new URLSearchParams(prev);
        // 书架主页是这条地址的本体，不挂 ?tab= 参数
        if (next === 'bookshelf') p.delete('tab');
        else p.set('tab', next);
        return p;
      });
      // 刻意不用 { replace: true }：既然把 tab 放进地址，后退键就该能逐个 tab 回退；
      // replace 会让「后退」直接跳出书架，等于只修了刷新和分享，没修后退。
    },
    [setSearchParams],
  );
  const handleDeleteLibraryNovel = useCallback(async (dn: any) => {
    setDeletingLibraryId(dn.id);
    try {
      await deleteLibraryNovel(dn.id);
      messageApi.success(`已删除《${dn.title || '未知'}》`);
      setLibraryDrawerNovel((prev: any) => (prev?.id === dn.id ? null : prev));
      loadDownloadedNovels();
    } catch (e: any) {
      messageApi.error(`删除失败: ${e?.message || '未知错误'}`);
      // 失败也刷新：列表可能已过期（书在别处被删），避免残留幽灵卡片
      loadDownloadedNovels();
    } finally {
      setDeletingLibraryId(null);
    }
  }, [messageApi, loadDownloadedNovels]);

  // 搜索、筛选、排序状态
  const [searchText, setSearchText] = useState('');
  /* 批4B 类别1：频道筛选与排序记住上次选择，进书架不用每次重选 */
  const [channelFilter, setChannelFilterState] = useState<string>(() => {
    try { const v = localStorage.getItem('libai_bookshelf_channel') || 'all'; return ['all', '男频', '女频', '短篇', '剧本', '未分类'].includes(v) ? v : 'all'; } catch { return 'all'; }
  });
  const setChannelFilter = (v: string) => { setChannelFilterState(v); try { localStorage.setItem('libai_bookshelf_channel', v); } catch { /* 本页生效 */ } };
  const [sortBy, setSortByState] = useState<string>(() => {
    try { const v = localStorage.getItem('libai_bookshelf_sort') || 'updatedAt'; return SORT_OPTIONS.some((o: any) => o.value === v) ? v : 'updatedAt'; } catch { return 'updatedAt'; }
  });
  const setSortBy = (v: string) => { setSortByState(v); try { localStorage.setItem('libai_bookshelf_sort', v); } catch { /* 本页生效 */ } };

  // 导入作品弹窗状态
  const [importModalOpen, setImportModalOpen] = useState(false);
  const [importEncoding, setImportEncoding] = useState('auto'); // 批2B 默认自动检测，原默认 utf-8 绕过后端检测、GBK 文件导入乱码
  const [importAutoChapter, setImportAutoChapter] = useState(true);
  const [importUploading, setImportUploading] = useState(false);
  const [importProgress, setImportProgress] = useState(0);
  const [importFileName, setImportFileName] = useState('');
  // AI 识别正在跑的作品（菜单据此只在运行时显示「取消 AI 识别」）
  const [aiScanningIds, setAiScanningIds] = useState<Set<string>>(new Set());

  // 删除确认弹窗状态
  const [isDeleting, setIsDeleting] = useState(false);

  // 批量删除模式
  const [batchMode, setBatchMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [batchDeleteModalOpen, setBatchDeleteModalOpen] = useState(false);

  // 孵化项目批量管理
  const [incubationBatch, setIncubationBatch] = useState(false);
  const [selectedPids, setSelectedPids] = useState<Set<string>>(new Set());
  // 下载书库批量管理
  const [downloadBatch, setDownloadBatch] = useState(false);
  const [selectedDids, setSelectedDids] = useState<Set<string>>(new Set());

  // ==================== 筛选与排序逻辑 ====================

  const filteredNovels = useMemo(() => {
    let result = [...novels];

    // 搜索过滤
    if (searchText.trim()) {
      const keyword = searchText.trim().toLowerCase();
      result = result.filter((n) => {
        const genreText = Array.isArray(n.genre) ? n.genre.join(' ') : String(n.genre || '');
        const tagText = Array.isArray(n.tags) ? n.tags.join(' ') : '';
        return (
          searchMatch([n.title, n.description, n.author, genreText, tagText], keyword)
        );
      });
    }

    // 频道过滤：与卡片标签共用 getNovelChannel，保证"显示什么标签、点筛选就出现什么"
    if (channelFilter !== 'all') {
      result = result.filter((n) => getNovelChannel(n) === channelFilter);
    }

    // 排序
    result.sort((a, b) => {
      switch (sortBy) {
        case 'updatedAt':
          return new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime();
        case 'createdAt':
          return new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime();
        case 'wordCount':
          return (b.wordCount || 0) - (a.wordCount || 0);
        case 'title':
          return String(a.title || '').localeCompare(String(b.title || ''), 'zh-Hans-CN');
        default:
          return 0;
      }
    });

    return result;
  }, [novels, searchText, channelFilter, sortBy]);

  /* 帧率第三轮：窗口化网格抽成 ShelfGrid 独立组件（见文件上方），
     滚动窗口状态只在网格内部变化，不再让整页（页头/页签/弹窗 JSX）
     跟着每行滚动重渲染。搜索/排序/筛选只换 filteredNovels 传下去。 */

  // ==================== 统计信息 ====================

  const stats = useMemo(() => {
    const totalNovels = novels.length;
    const totalWords = novels.reduce((sum, n) => sum + (n.wordCount || 0), 0);
    return { totalNovels, totalWords };
  }, [novels]);

  // ==================== 事件处理 ====================

  /** 2026-09-30 C1：/incubate 中转页已退役——点击直接创建孵化项目并进入工作区，
      与孵化 tab 的 CreateProjectButton 同一套 store 动作。 */
  const createProject = useIncubationStore((s) => s.createProject);
  const creatingRef = useRef(false);
  const [creatingProject, setCreatingProject] = useState(false);
  const handleOpenCreate = useCallback(async () => {
    if (creatingRef.current) return;
    creatingRef.current = true;
    setCreatingProject(true);
    messageApi.loading?.({ content: '正在创建新作品工作区…', key: 'create-project-loading', duration: 0 });
    try {
      const project = await createProject();
      messageApi.destroy?.('create-project-loading');
      navigate(`/incubate/${project.project_id}/workspace`);
    } catch (err) {
      messageApi.destroy?.('create-project-loading');
      console.error('创建孵化项目失败:', err);
      messageApi.error('创建孵化项目失败，请重试');
    } finally {
      creatingRef.current = false;
      setCreatingProject(false);
    }
  }, [createProject, navigate, messageApi]);

  /** 点击卡片 - 直达编辑器（详情页已删） */
  const handleViewNovel = useCallback(
    (novelId: string) => {
      const novel = novels.find((n) => n.id === novelId);
      if (novel) {
        setCurrentNovel(novel);
      }
      navigate(`/chapters/${novelId}`);
    },
    [novels, setCurrentNovel, navigate]
  );

  /** 编辑作品 - 跳转到章节创作页 */
  const handleEditNovel = useCallback(
    (novelId: string) => {
      const novel = novels.find((n) => n.id === novelId);
      if (novel) {
        setCurrentNovel(novel);
      }
      navigate(`/chapters/${novelId}`);
    },
    [novels, setCurrentNovel, navigate]
  );

  /** 30 天回收站状态（Phase 2.5） */
  const [trashOpen, setTrashOpen] = useState(false);

  /** 多书并行写作状态（Phase 4.3：最多 4 本隔离并发） */
  const [parallelOpen, setParallelOpen] = useState(false);
  const [parallelSelected, setParallelSelected] = useState<Record<string, number>>({});
  const [parallelSkipOver500, setParallelSkipOver500] = useState(true);
  const [parallelTasks, setParallelTasks] = useState<any[]>([]);
  const [parallelStarting, setParallelStarting] = useState(false);

  useEffect(() => {
    if (!parallelOpen || !parallelTasks.some((t) => ['running', 'pausing'].includes(t.status))) return;
    const timer = window.setInterval(() => {
      void client
        .get('/novel/batch-write/tasks')
        .then((res: any) => {
          const all = Array.isArray(res?.data) ? res.data : [];
          const ids = new Set(parallelTasks.map((t) => t.task_id));
          setParallelTasks(all.filter((t: any) => ids.has(t.task_id)));
        })
        .catch((err) => {
          console.warn('[Bookshelf] 轮询多书并行进度失败:', err);
        });
    }, 2500);
    return () => window.clearInterval(timer);
  }, [parallelOpen, parallelTasks]);

  const handleStartMultiBookWrite = async () => {
    const entries = Object.entries(parallelSelected);
    if (entries.length === 0) {
      messageApi.warning('请至少勾选 1 本作品');
      return;
    }
    if (entries.length > 4) {
      messageApi.warning('最多同时并行 4 本作品');
      return;
    }
    setParallelStarting(true);
    try {
      const books = entries.map(([nid, count]) => {
        const n = novels.find((x) => x.id === nid);
        return {
          novel_id: nid,
          novel_title: n?.title || nid,
          chapter_count: count,
          skip_written_over_500: parallelSkipOver500,
        };
      });
      const res: any = await client.post('/novel/batch-write/multi', { books });
      const started = Array.isArray(res?.data) ? res.data : [];
      setParallelTasks(started);
      messageApi.success(`已启动 ${started.length} 本作品隔离并行写作`);
    } catch (err) {
      console.error('[Bookshelf] 启动多书并行失败:', err);
      messageApi.error('启动多书并行失败，请稍后再试');
    } finally {
      setParallelStarting(false);
    }
  };

  const handlePauseParallelBook = async (taskId: string) => {
    try {
      const res: any = await client.post(`/novel/batch-write/${encodeURIComponent(taskId)}/pause`);
      const updated = res?.data;
      if (updated) {
        setParallelTasks((prev) => prev.map((t) => (t.task_id === taskId ? updated : t)));
        messageApi.info('已发出单本暂停信号，不影响其他并行作品');
      } else {
        messageApi.warning('暂停信号未确认生效，请刷新进度后重试');
      }
    } catch (err) {
      console.error('[Bookshelf] 暂停并行作品失败:', err);
      messageApi.error('暂停并行作品失败，请稍后再试');
    }
  };
  const [trashLoading, setTrashLoading] = useState(false);
  const [trashItems, setTrashItems] = useState<Array<{
    id: string;
    novel_id: string;
    title: string;
    genre: string;
    word_count: number;
    chapter_count: number;
    deleted_at: string;
    days_left: number;
  }>>([]);

  const loadTrashList = useCallback(async () => {
    setTrashLoading(true);
    try {
      const res: any = await client.get('/novel/trash/list');
      const list = Array.isArray(res?.data) ? res.data : Array.isArray(res) ? res : [];
      setTrashItems(list);
    } catch (err) {
      console.warn('[Bookshelf] 加载回收站列表失败:', err);
      messageApi.error('回收站列表加载失败，当前显示可能不完整，请重试');
    } finally {
      setTrashLoading(false);
    }
  }, [messageApi]);

  const handleRestoreTrash = useCallback(async (trashId: string, title: string) => {
    try {
      await client.post(`/novel/trash/${encodeURIComponent(trashId)}/restore`);
      messageApi.success(`已恢复作品「${title}」`);
      await Promise.all([loadTrashList(), loadNovels()]);
    } catch (err) {
      console.error('[Bookshelf] 恢复作品失败:', err);
      messageApi.error('恢复失败，请稍后再试');
    }
  }, [loadTrashList, loadNovels, messageApi]);

  const handlePurgeTrash = useCallback(async (trashId: string, title: string) => {
    try {
      await client.delete(`/novel/trash/${encodeURIComponent(trashId)}`);
      messageApi.success(`已彻底清除「${title}」`);
      await loadTrashList();
    } catch (err) {
      console.error('[Bookshelf] 彻底清除作品失败:', err);
      messageApi.error('清除失败，请稍后再试');
    }
  }, [loadTrashList, messageApi]);

  /** 删除作品（默认移入 30 天回收站，支持无损恢复） */
  const handleDeleteNovel = useCallback(
    async (novelId: string) => {
      if (isDeleting) return;
      setIsDeleting(true);
      try {
        const novel = novels.find((n) => n.id === novelId);
        // 批2B 删除语义统一：单删/批量/作品设置三处全走 30 天回收站。
        // 原实现移入回收站失败会静默回退物理删除（不可恢复），与确认
        // 文案说的「可恢复」相反；现在失败就明示未删除，绝不硬删。
        try {
          await client.post(`/novel/${encodeURIComponent(novelId)}/trash`);
        } catch (trashErr) {
          console.warn('[Bookshelf] 移入回收站失败:', trashErr);
          messageApi.error(`作品「${novel?.title || ''}」移入回收站失败，未删除，请稍后再试`);
          return;
        }
        if (currentNovel?.id === novelId) {
          setCurrentNovel(null);
          navigate('/');
        }
        await loadNovels();
        messageApi.success(`作品「${novel?.title || ''}」已移入 30 天回收站，可随时恢复`);
      } finally {
        setIsDeleting(false);
      }
    },
    [novels, deleteNovel, loadNovels, messageApi, currentNovel, setCurrentNovel, navigate, isDeleting]
  );

  /** 切换批量选择模式 */
  const toggleBatchMode = useCallback(() => {
    setBatchMode((prev) => {
      if (prev) setSelectedIds(new Set()); // 退出时清空选择
      return !prev;
    });
  }, []);

  /** 切换单个作品选中状态 */
  const toggleSelect = useCallback((id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  /** 全选/取消全选（所有作品） */
  const toggleSelectAll = useCallback(() => {
    const allIds = filteredNovels.map((n) => n.id);
    setSelectedIds((prev) => {
      const allSelected = allIds.every((id) => prev.has(id));
      return allSelected ? new Set() : new Set(allIds);
    });
  }, [filteredNovels]);

  /** 确认批量删除 */
  const handleBatchDelete = useCallback(async () => {
    if (isDeleting) return;
    const ids = Array.from(selectedIds);
    setBatchDeleteModalOpen(false);
    setIsDeleting(true);
    try {
      // 批2B：批量删除与单删同语义，逐本移入 30 天回收站（原走物理
      // 批量删除、不可恢复，与单删可恢复自相矛盾）。失败逐本计数明示。
      let ok = 0;
      let failed = 0;
      for (const id of ids) {
        try {
          await client.post(`/novel/${encodeURIComponent(id)}/trash`);
          ok += 1;
        } catch (err) {
          console.warn('[Bookshelf] 批量移入回收站失败:', id, err);
          failed += 1;
        }
      }
      await loadNovels();
      if (ok > 0) messageApi.success(`已将 ${ok} 部作品移入 30 天回收站，可随时恢复`);
      if (failed > 0) messageApi.error(`${failed} 部作品移入回收站失败，未删除`);
      if (ok > 0) {
        setSelectedIds(new Set());
        setBatchMode(false);
        if (currentNovel && ids.includes(currentNovel.id)) {
          setCurrentNovel(null);
          navigate('/');
        }
      }
    } finally {
      setIsDeleting(false);
    }
  }, [selectedIds, loadNovels, messageApi, currentNovel, setCurrentNovel, navigate, isDeleting]);

  /** 孵化项目批量模式切换（退出时清空选择） */
  const toggleIncubationBatch = useCallback(() => {
    setIncubationBatch((prev) => {
      if (prev) setSelectedPids(new Set());
      return !prev;
    });
  }, []);

  /** 孵化项目单选切换 */
  const togglePid = useCallback((id: string) => {
    setSelectedPids((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  /** 孵化项目全选/取消全选（当前筛选范围） */
  const toggleSelectAllPids = useCallback(() => {
    const allIds = filteredIncubation.map((p) => p.project_id);
    setSelectedPids((prev) => (allIds.length > 0 && allIds.every((id) => prev.has(id)) ? new Set() : new Set(allIds)));
  }, [filteredIncubation]);

  /** 孵化项目确认批量删除 */
  const handleBatchDeleteIncubation = useCallback(async () => {
    const ids = Array.from(selectedPids);
    if (ids.length === 0 || isDeleting) return;
    setIsDeleting(true);
    try {
      let ok = 0;
      for (const id of ids) {
        try {
          await deleteProject(id);
          ok += 1;
        } catch {
          // 单个失败不中断，继续处理其余
        }
      }
      if (ok > 0) messageApi.success(`已删除 ${ok} 个孵化项目`);
      setSelectedPids(new Set());
      setIncubationBatch(false);
    } finally {
      setIsDeleting(false);
    }
  }, [selectedPids, deleteProject, messageApi, isDeleting]);

  /** 下载书库批量模式切换（退出时清空选择） */
  const toggleDownloadBatch = useCallback(() => {
    setDownloadBatch((prev) => {
      if (prev) setSelectedDids(new Set());
      return !prev;
    });
  }, []);

  /** 下载作品单选切换 */
  const toggleDid = useCallback((id: string) => {
    setSelectedDids((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  /** 下载作品全选/取消全选 */
  const toggleSelectAllDids = useCallback(() => {
    const allIds = downloadedNovels.map((dn: any) => dn.id);
    setSelectedDids((prev) => (allIds.length > 0 && allIds.every((id: string) => prev.has(id)) ? new Set() : new Set(allIds)));
  }, [downloadedNovels]);

  /** 下载书库确认批量删除 */
  const handleBatchDeleteDownload = useCallback(async () => {
    const ids = Array.from(selectedDids);
    if (ids.length === 0 || isDeleting) return;
    setIsDeleting(true);
    try {
      let ok = 0;
      for (const id of ids) {
        try {
          await deleteLibraryNovel(id);
          ok += 1;
        } catch {
          // 单个失败不中断，继续处理其余
        }
      }
      if (ok > 0) messageApi.success(`已删除 ${ok} 本下载作品`);
      setSelectedDids(new Set());
      setDownloadBatch(false);
      loadDownloadedNovels();
    } finally {
      setIsDeleting(false);
    }
  }, [selectedDids, loadDownloadedNovels, messageApi, isDeleting]);

  /** 导入作品 - 打开弹窗 */
  const handleImport = useCallback(() => {
    setImportModalOpen(true);
  }, []);

  /** AI 全文识别：识别角色/世界观/伏笔等并写入设定库（后台执行 + 进度轮询） */
  const handleAiScan = useCallback(
    async (novelId: string) => {
      const msgKey = `ai-scan-${novelId}`;
      setAiScanningIds((prev) => new Set(prev).add(novelId));
      try {
        const res = await discoveryApi.startImportScan(novelId);
        if (res.message === 'already_running') {
          messageApi.info({ content: 'AI 识别已在后台运行中', key: msgKey });
        } else {
          messageApi.loading?.({ content: 'AI 正在识别全文设定…', key: msgKey, duration: 0 });
        }

        // 轮询进度（4s 间隔，最长 40 分钟；推理模型慢，10 分钟不够）
        for (let i = 0; i < 600; i++) {
          await new Promise((resolve) => setTimeout(resolve, 4000));
          const statusRes = await discoveryApi.getImportScanStatus(novelId);
          const status: any = statusRes?.data;
          if (!status) continue;
          if (status.phase === 'done') {
            const total = status.result?.totalItems ?? status.result?.total_items ?? 0;
            const errCount = status.result?.errors?.length ?? 0;
            if (total === 0 && errCount > 0) {
              messageApi.error({
                content: `AI 分析失败：${errCount} 个片段全部没跑成（多为模型超时）。换更快的模型后，在书架菜单点「AI 识别设定」重试。`,
                key: msgKey, duration: 8,
              });
              return;
            }
            messageApi.success({
              content: `AI 识别完成，共发现 ${total} 项设定，请前往角色/世界观库查看`,
              key: msgKey,
              duration: 6,
            });
            return;
          }
          if (status.phase === 'failed' || status.phase === 'cancelled') {
            messageApi.error({ content: status.message || 'AI 识别失败', key: msgKey, duration: 8 });
            return;
          }
          if (status.phase === 'partial') {
            messageApi.warning({ content: status.message || 'AI 识别部分完成', key: msgKey, duration: 8 });
            return;
          }
          messageApi.loading?.({
            content: `AI 识别中 ${status.progress || 0}%：${status.message || ''}`,
            key: msgKey,
            duration: 0,
          });
        }
        messageApi.warning({ content: 'AI 识别仍在后台运行，稍后可在设定库查看结果', key: msgKey, duration: 6 });
      } catch (err) {
        console.error('AI 全文识别失败:', err);
        messageApi.error({ content: 'AI 识别启动失败，请检查后端服务', key: msgKey });
      } finally {
        setAiScanningIds((prev) => { const next = new Set(prev); next.delete(novelId); return next; });
      }
    },
    [messageApi]
  );

  /** 导入到指定空白作品（调用后端 API 解析章节） */
  const handleImportToNovel = useCallback((novelId: string, e?: React.MouseEvent | MouseEvent) => {
    // 阻止事件冒泡，防止触发卡片的 onClick
    if (e) {
      e.stopPropagation();
      e.preventDefault();
    }

    // 延迟执行，确保 Dropdown 菜单关闭后再弹出文件选择框
    setTimeout(() => {
      const input = document.createElement('input');
      input.type = 'file';
      input.accept = '.txt,.md,.docx,.epub';
      input.onchange = async (ev) => {
        const file = (ev.target as HTMLInputElement).files?.[0];
        if (!file) return;

        // 验证文件类型
        const allowedTypes = ['.txt', '.md', '.docx', '.epub'];
        const fileExt = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
        if (!allowedTypes.includes(fileExt)) {
          messageApi.error(`导入功能暂支持 TXT/MD/DOCX/EPUB 格式`);
          return;
        }

        // 验证文件大小 (50MB)
        if (file.size > 50 * 1024 * 1024) {
          messageApi.error('文件过大，最大支持 50MB');
          return;
        }

        try {
          messageApi.loading?.({ content: `正在导入 ${file.name}...`, key: 'import-novel' });

          // 调用后端 API（后端负责编码检测、章节解析、数据库写入）
          const response = await novelApi.importFile(novelId, file);

          if (response.code === 0 && response.data) {
            const { title, chapter_count, total_words } = response.data;
            messageApi.success({
              content: `已导入「${title}」，共 ${chapter_count} 章 ${total_words} 字`,
              key: 'import-novel',
            });
            // 重新加载章节列表和小说列表
            await loadChapters(novelId);
            loadNovels();
            // 自动触发 AI 全文识别（后台执行）
            handleAiScan(novelId);
          } else {
            messageApi.error({ content: response.message || '导入失败', key: 'import-novel' });
          }
        } catch (error: any) {
          const detail = error?.response?.data?.detail || error.message || '导入失败';
          messageApi.error({ content: detail, key: 'import-novel' });
        }
      };
      input.click();
    }, 100);
  }, [messageApi, loadChapters, loadNovels, handleAiScan]);

  /** 处理文件上传（顶部"导入作品"按钮）；批量时逐个排队、留在书架不跳走 */
  const importQueueRef = useRef<Promise<unknown>>(Promise.resolve());
  const handleImportUploadOne = useCallback(async (file: File, isBatch: boolean) => {
    // 验证文件类型
    const allowedTypes = ['.txt', '.docx', '.md', '.epub'];
    const fileExt = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
    if (!allowedTypes.includes(fileExt)) {
      messageApi.error(`不支持的文件类型: ${fileExt}，仅支持 ${allowedTypes.join(', ')}`);
      return false;
    }

    // 验证文件大小 (50MB)
    const maxSize = 50 * 1024 * 1024;
    if (file.size > maxSize) {
      messageApi.error('文件过大，最大支持 50MB');
      return false;
    }

    setImportUploading(true);
    setImportProgress(0);
    setImportFileName(file.name);

    let createdNovelId: string | null = null;
    try {
      // 1. 先创建空白小说记录，获取真实的 novel_id
      messageApi.loading?.({ content: '正在创建作品...', key: 'import-upload' });
      setImportProgress(10);

      const newNovel = await addNovel({
        title: file.name.replace(/\.[^.]+$/, ''),
        author: '',
        synopsis: '',
        tags: [],
        status: 'writing',
        genre: [],
        wordCount: 0,
        chapterCount: 0,
      });

      if (!newNovel) {
        messageApi.error({ content: '创建作品失败', key: 'import-upload' });
        return false;
      }
      createdNovelId = newNovel.id;

      setImportProgress(30);

      // 2. 用 import-file API 导入文件（传递编码与分章设置，支持上传进度追踪）
      messageApi.loading?.({ content: '正在上传并解析文件...', key: 'import-upload' });
      const importResult = await novelApi.importFile(newNovel.id, file, {
        encoding: importEncoding && importEncoding !== 'auto' ? importEncoding : undefined,
        autoChapter: importAutoChapter,
        onUploadProgress: (progressEvent) => {
          if (progressEvent.total) {
            const pct = Math.min(40, Math.round((progressEvent.loaded * 40) / progressEvent.total));
            setImportProgress(30 + pct);
          }
        },
      });

      setImportProgress(85);

      if (importResult.code === 0 && importResult.data) {
        createdNovelId = null; // 导入成功，保留该作品
        const { title, chapter_count, total_words } = importResult.data;
        messageApi.loading?.({ content: `已解析 ${chapter_count} 章，正在加载...`, key: 'import-upload' });

        // 3. 加载章节到 store（确保创作页面能立即看到所有章节）
        await loadChapters(newNovel.id);

        // 4. 刷新书架列表（更新简介、字数等）
        await loadNovels();

        setImportProgress(100);

        // 5. 设置当前作品并跳转到编辑器
        const refreshedNovel = useNovelStore.getState().novels.find(n => n.id === newNovel.id);
        if (refreshedNovel) {
          setCurrentNovel(refreshedNovel);
        }

        messageApi.success({
          content: `导入成功！「${title}」共 ${chapter_count} 章 ${total_words} 字`,
          key: 'import-upload',
        });

        // 6. 自动触发 AI 全文识别（后台执行，不阻塞跳转）
        handleAiScan(newNovel.id);

        if (!isBatch) {
          // 单本导入：关闭弹窗并跳转到编辑器
          setImportModalOpen(false);
          navigate(`/chapters/${newNovel.id}`);
        }
        // 批量导入：留在书架，弹窗保持打开看逐本结果，不被第一本带走
      } else {
        if (createdNovelId) {
          try { await deleteNovel(createdNovelId); } catch (cleanupErr) { console.warn('[Bookshelf] 清理失败空作品异常:', cleanupErr); messageApi.warning('导入失败且空作品清理未成功，书架上可能留一本空书，可手动移入回收站'); }
          createdNovelId = null;
        }
        messageApi.error({ content: '文件解析失败', key: 'import-upload' });
      }
    } catch (error: any) {
      if (createdNovelId) {
        try { await deleteNovel(createdNovelId); } catch (cleanupErr) { console.warn('[Bookshelf] 清理失败空作品异常:', cleanupErr); messageApi.warning('导入失败且空作品清理未成功，书架上可能留一本空书，可手动移入回收站'); }
        createdNovelId = null;
      }
      messageApi.error({
        content: error.message || '导入失败，请检查网络连接',
        key: 'import-upload',
      });
    } finally {
      setImportUploading(false);
      setImportProgress(0);
      setImportFileName('');
    }

    return false;
  }, [messageApi, addNovel, deleteNovel, loadChapters, loadNovels, setCurrentNovel, navigate, handleAiScan, importEncoding, importAutoChapter]);

  const handleImportUpload = useCallback((file: File, fileList?: File[]) => {
    const isBatch = (fileList?.length || 1) > 1;
    // 串行排队：原多文件并发共用同一进度状态、第一本成功就跳编辑器，其余静默丢
    const run = importQueueRef.current.then(() => handleImportUploadOne(file, isBatch));
    importQueueRef.current = run.catch(() => undefined);
    return run.then(() => false);
  }, [handleImportUploadOne]);

  /** 导出作品 JSON：含全部章节正文（原只导书卡信息却报成功，是假成功） */
  const handleExport = useCallback(
    async (novelId: string) => {
      const novel = novels.find((n) => n.id === novelId);
      if (!novel) {
        messageApi.warning('未找到对应作品，无法导出');
        return;
      }
      const msgKey = `export-json-${novelId}`;
      messageApi.loading?.({ content: `正在打包《${novel.title}》JSON（含正文）...`, key: msgKey });
      try {
        const res: any = await client.get(`/novel/${novelId}/chapters`);
        const chaptersData = Array.isArray(res) ? res : (res?.data?.chapters || res?.chapters || []);
        const sorted = [...chaptersData].sort((a, b) => (a.chapter_number || a.order || 0) - (b.chapter_number || b.order || 0));
        const chapters = [];
        for (const ch of sorted) {
          let content = ch.content || '';
          if (!content && ch.id) {
            const detailRes: any = await client.get(`/novel/${novelId}/chapters/${ch.id}`);
            content = (detailRes?.data || detailRes)?.content || '';
          }
          chapters.push({ title: ch.title, chapter_number: ch.chapter_number, word_count: ch.word_count, content });
        }
        const exportData = JSON.stringify({ novel, chapters }, null, 2);
        const blob = new Blob([exportData], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${novel.title}.json`;
        a.click();
        URL.revokeObjectURL(url);
        messageApi.success({ content: `作品「${novel.title}」JSON 导出成功（${chapters.length} 章含正文）`, key: msgKey });
      } catch (err: any) {
        messageApi.error({ content: `JSON 导出失败：${err?.message || '未知错误'}`, key: msgKey });
      }
    },
    [novels, messageApi]
  );

  /** V11.3: 导出TXT（自愈型导出） */
  const [exportingTxt, setExportingTxt] = useState<string | null>(null);
  const [healingProgress, setHealingProgress] = useState<{ key: string; percent: number; message: string } | null>(null);

  const handleExportTxt = useCallback(
    async (novelId: string) => {
      // 1. 先检查是否为下载书库的书
      const downloadedNovel = downloadedNovels.find((n: any) => n.id === novelId);
      if (downloadedNovel) {
        setExportingTxt(novelId);
        try {
          const res = await exportNovelTxt(novelId);
          if ('success' in res && res.success) {
            messageApi.success(`「${res.title}」TXT 导出成功（${res.chapter_count} 章，${(res.file_size / 1024).toFixed(1)} KB）`);
            setExportingTxt(null);
            return;
          }
          if ('status' in res && res.status === 'healing') {
            const progressKey = res.progress_key;
            messageApi.info(`检测到 ${res.missing_count} 章缺失，正在后台自动补齐并导出...`);
            setHealingProgress({ key: progressKey, percent: 0, message: res.message });
            let pollCount = 0;
            const maxPolls = 300;
            const poll = async () => {
              while (pollCount < maxPolls) {
                await new Promise((r) => setTimeout(r, 2000));
                pollCount++;
                try {
                  const prog: any = await getDownloadProgress(progressKey);
                  const p = prog?.data ?? prog;
                  const status = p?.status ?? 'unknown';
                  const percent = p?.percent ?? 0;
                  const msg = p?.message ?? '';
                  setHealingProgress({ key: progressKey, percent, message: msg });
                  if (status === 'completed' || status === 'completed_with_errors') {
                    try {
                      const res2 = await exportNovelTxt(novelId);
                      if ('success' in res2 && res2.success) {
                        messageApi.success(`「${res2.title}」自愈+导出成功（${res2.chapter_count} 章，${(res2.file_size / 1024).toFixed(1)} KB）`);
                      } else {
                        messageApi.success('自愈补齐完成，TXT 文件已生成');
                      }
                    } catch {
                      messageApi.success('自愈补齐完成，TXT 文件已生成');
                    }
                    setHealingProgress(null);
                    setExportingTxt(null);
                    return;
                  }
                  if (status === 'failed' || status === 'partial') {
                    messageApi.warning(`自愈补齐结束（状态: ${status}），请检查导出文件`);
                    setHealingProgress(null);
                    setExportingTxt(null);
                    return;
                  }
                } catch {
                  // 忽略单次网络轮询异常
                }
              }
              messageApi.warning('自愈补齐超时，请稍后查看导出文件');
              setHealingProgress(null);
              setExportingTxt(null);
            };
            poll();
            return;
          }
          messageApi.error('导出失败：未知响应');
          setExportingTxt(null);
          return;
        } catch (err) {
          console.error('下载书库导出 TXT 失败:', err);
          messageApi.error('导出失败，请重试');
          setExportingTxt(null);
          return;
        }
      }

      // 2. 检查是否为原创创作库的书（支持直接打包全书正文 TXT 下载）
      const creativeNovel = novels.find((n) => n.id === novelId);
      if (creativeNovel) {
        const novelTitle = creativeNovel.title || '未命名作品';
        messageApi.loading?.({ content: `正在打包《${novelTitle}》全书 TXT...`, key: `export-txt-${novelId}` });
        try {
          const res: any = await client.get(`/novel/${novelId}/chapters`);
          const chaptersData = Array.isArray(res) ? res : (res?.data?.chapters || res?.chapters || []);
          if (!chaptersData || chaptersData.length === 0) {
            messageApi.info({ content: '该作品暂无章节内容可导出', key: `export-txt-${novelId}` });
            return;
          }
          const sorted = [...chaptersData].sort((a, b) => (a.chapter_number || a.order || 0) - (b.chapter_number || b.order || 0));
          const chunks: string[] = [
            `《${novelTitle}》\n作者：${creativeNovel.author || '佚名'}\n简介：${creativeNovel.description || creativeNovel.synopsis || ''}\n\n====================\n\n`,
          ];
          for (let i = 0; i < sorted.length; i++) {
            const ch = sorted[i];
            let chContent = ch.content || '';
            if (!chContent && ch.id) {
              try {
                const detailRes: any = await client.get(`/novel/${novelId}/chapters/${ch.id}`);
                const detailData = detailRes?.data || detailRes;
                chContent = detailData?.content || '';
              } catch (e) {
                console.warn(`拉取章节 ${ch.id} 详情失败:`, e);
              }
            }
            const plain = chContent
              .replace(/<br\s*\/?>/gi, '\n')
              .replace(/<\/p>/gi, '\n')
              .replace(/<[^>]+>/g, '')
              .replace(/&nbsp;/g, ' ')
              .replace(/&lt;/g, '<')
              .replace(/&gt;/g, '>')
              .replace(/&amp;/g, '&')
              .trim();
            const chTitle = ch.title || `第${i + 1}章`;
            chunks.push(`${chTitle}\n\n${plain}\n\n`);
          }
          const blob = new Blob([chunks.join('\n')], { type: 'text/plain;charset=utf-8' });
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = `《${novelTitle}》.txt`;
          a.click();
          URL.revokeObjectURL(url);
          messageApi.success({ content: `《${novelTitle}》全书 TXT 导出成功（共 ${sorted.length} 章）`, key: `export-txt-${novelId}` });
        } catch (err: any) {
          console.error('原创作品全书导出失败:', err);
          messageApi.error({ content: `全书导出失败：${err?.message || '未知错误'}`, key: `export-txt-${novelId}` });
        }
        return;
      }

      messageApi.warning('未找到对应作品，无法导出');
    },
    [downloadedNovels, novels, messageApi]
  );

  /** 作品设置 */
  const handleSettings = useCallback(
    (novelId: string) => {
      const novel = novels.find((n) => n.id === novelId);
      if (novel) {
        setCurrentNovel(novel);
      }
      navigate(`/books/${novelId}/settings`);
    },
    [novels, setCurrentNovel, navigate]
  );

  /** 更多操作下拉菜单 */
  const getMoreMenuItems = useCallback(
    (novelId: string) => {
      const novel = novels.find(n => n.id === novelId);
      const isEmpty = !novel || (novel.wordCount || 0) === 0;

      // 包装菜单项 onClick，阻止事件冒泡到 Card（防止触发详情页跳转）
      const stopAndRun = (fn: () => void) => ({
        onClick: ({ domEvent }: { domEvent: MouseEvent }) => {
          domEvent.stopPropagation();
          domEvent.preventDefault();
          fn();
        },
      });

      const items: any[] = [];

      // 仅空白作品显示"导入"
      if (isEmpty) {
        items.push({
            key: 'import-to-novel',
            label: '导入文件',
            icon: <ImportOutlined />,
            ...stopAndRun(() => handleImportToNovel(novelId)),
          });
        items.push({ type: 'divider' as const });
      }

      // 非空作品显示"AI 识别设定"（全文识别角色/世界观/伏笔）
      if (!isEmpty) {
        items.push({
          key: 'ai-scan',
          label: 'AI 识别设定',
          icon: <RobotOutlined />,
          ...stopAndRun(() => handleAiScan(novelId)),
        });
        if (aiScanningIds.has(novelId)) items.push({
          key: 'ai-scan-cancel',
          label: '取消 AI 识别',
          icon: <RobotOutlined />,
          ...stopAndRun(() => {
            void (async () => {
              try {
                const r: any = await discoveryApi.cancelImportScan(novelId);
                messageApi.info(r?.message === 'cancelled' ? 'AI 识别已取消' : '当前没有正在跑的 AI 识别');
              } catch { messageApi.error('取消失败，请稍后再试'); }
            })();
          }),
        });
      }

      items.push(
        {
          key: 'recalc-word-count',
          label: '重算字数',
          icon: <ReloadOutlined />,
          ...stopAndRun(() => {
            void (async () => {
              try {
                const res: any = await client.post(
                  `/novel/${encodeURIComponent(novelId)}/recalculate-word-count`);
                const data = res?.data ?? res;
                await loadNovels();
                messageApi.success(
                  `字数已重算：${data?.updated_chapters ?? 0} 章，全书 ${data?.total_word_count ?? 0} 字`);
              } catch (e: any) {
                messageApi.error(`重算字数失败，未改动：${e?.message || '请求异常'}`);
              }
            })();
          }),
        },
        { type: 'divider' as const },
        {
          key: 'settings',
          label: '作品设置',
          icon: <SettingOutlined />,
          ...stopAndRun(() => handleSettings(novelId)),
        },
        {
          key: 'export',
          label: '导出JSON',
          icon: <ExportOutlined />,
          ...stopAndRun(() => handleExport(novelId)),
        },
        {
          key: 'export-txt',
          label: '导出TXT',
          icon: <FileTextOutlined />,
          ...stopAndRun(() => handleExportTxt(novelId)),
        },
        { type: 'divider' as const },
        {
          // 批2B：单书删除入口原先不存在（onDelete 传了但菜单里没有，
          // 回收站只能看不能进），补齐并与批量/设置页同语义。
          key: 'trash',
          label: '移入回收站',
          icon: <DeleteOutlined />,
          danger: true,
          ...stopAndRun(() => {
            Modal.confirm({
              title: `把《${novel?.title || '未命名作品'}》移入回收站？`,
              content: '作品和全部章节会保留在回收站 30 天，期间可随时恢复；30 天后自动彻底清除。',
              okText: '移入回收站',
              okType: 'danger',
              cancelText: '取消',
              onOk: () => handleDeleteNovel(novelId),
            });
          }),
        },
      );

      return items;
    },
    [novels, setCurrentNovel, navigate, handleSettings, handleExport, handleExportTxt, handleImportToNovel, handleAiScan, handleDeleteNovel, loadNovels, messageApi, aiScanningIds]
  );

  // ==================== 渲染 ====================

  /* P0-1 补完：页签胶囊并入筛选行（书架态一行：页签+搜索+分类+排序/动作+统计）；
     孵化/下载/番茄平台态没有筛选行，页签仍独立成行保证可切回。 */
  const tabSwitcher = (
      <div className="ds-pill-switcher">
        <button
          type="button"
          onClick={() => { setActiveTab('bookshelf'); setShowAuthorPlatform(false); }}
          className={`ds-pill-switcher-item${activeTab === 'bookshelf' && !showAuthorPlatform ? ' ds-pill-switcher-item-active' : ''}`}
        >
          <BookOutlined />
          <span>书架主页</span>
          {novels.length > 0 && <span className="ds-pill-badge">{novels.length}</span>}
        </button>
        <button
          type="button"
          onClick={() => { setActiveTab('incubation'); setShowAuthorPlatform(false); }}
          className={`ds-pill-switcher-item${activeTab === 'incubation' && !showAuthorPlatform ? ' ds-pill-switcher-item-active' : ''}`}
        >
          <RocketOutlined />
          <span>作品孵化</span>
          {incubationProjects.filter((p) => !p.archived).length > 0 && (
            <span className="ds-pill-badge">{incubationProjects.filter((p) => !p.archived).length}</span>
          )}
        </button>
        <button
          type="button"
          onClick={() => { setActiveTab('download'); setShowAuthorPlatform(false); }}
          className={`ds-pill-switcher-item${activeTab === 'download' && !showAuthorPlatform ? ' ds-pill-switcher-item-active' : ''}`}
        >
          <FileTextOutlined />
          <span>下载书库</span>
          {downloadedNovels.length > 0 && <span className="ds-pill-badge">{downloadedNovels.length}</span>}
        </button>
      </div>
  );

  return (
    <KeepAlive id="bookshelf" saveScrollPosition>
    <div style={styles.container}>

      {/* ====== V10.5 爆款策略日报 — 今日最重要任务 ====== */}
      <HomeScreenActionWidget />

      {/* ====== V11.3: 自愈导出进度浮动提示 ====== */}
      {healingProgress && (
        <div style={{
          position: 'fixed',
          bottom: 24,
          right: 24,
          zIndex: DS_Z.fab,
          background: 'var(--ds-surface)',
          border: '1px solid var(--ds-border)',
          borderRadius: 12,
          padding: '16px 20px',
          boxShadow: 'var(--ds-shadow-lg)',
          minWidth: 320,
          maxWidth: 400,
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
            <Spin size="small" />
            <Text strong style={{ fontSize: 14 }}>自愈补齐中...</Text>
          </div>
          <Progress percent={Math.round(healingProgress.percent)} size="small" status="active" />
          <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 4 }}>
            {healingProgress.message}
          </Text>
        </div>
      )}


      {/* ====== 作品孵化顶部头卡 ====== */}
      {activeTab === 'incubation' && !showAuthorPlatform && (
      <Card
        style={{
          ...styles.headerCard,
          ...(incubationBatch ? {
            background: 'var(--ds-surface-selected)',
            border: '1px solid var(--ds-border)',
            boxShadow: isDark
              ? 'inset 0 0 0 1px var(--ds-accent-soft), 0 2px 8px var(--ds-shadow-xs)'
              : 'inset 0 0 0 1px var(--ds-accent-soft), 0 2px 8px var(--ds-shadow-xs)',
          } : {}),
        }}
        styles={{ body: { padding: '20px 24px' } }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16, flexWrap: 'wrap' }}>
          <div style={styles.headerLeft}>
            <RocketOutlined style={{ fontSize: 28, color: 'var(--ds-accent)' }} />
            <div>
              <Title level={4} style={styles.headerTitle}>
                {incubationBatch ? '批量管理模式' : '作品孵化'}
              </Title>
              <Text style={styles.headerSubtitle}>
                {incubationBatch
                  ? `已选中 ${selectedPids.size} / ${filteredIncubation.length} 个项目`
                  : !incubationLoaded
                    ? '正在加载项目…'
                    : `共 ${incubationProjects.filter((p) => !p.archived).length} 个项目`}
              </Text>
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            {!incubationBatch ? (
              <>
                <Button
                  icon={<CheckSquareOutlined />}
                  disabled={filteredIncubation.length === 0}
                  onClick={toggleIncubationBatch}
                  style={{
                    borderColor: 'var(--ds-border)',
                    color: 'var(--ds-text-secondary)',
                    background: 'var(--ds-surface)',
                  }}
                >
                  批量管理
                </Button>
                {/* 加载中/空列表时新建入口也不能消失，否则用户以为项目没了且无路可走 */}
                <CreateProjectButton isDark={isDark} onCreated={handleIncubationCreated} />
              </>
            ) : (
              <>
                {selectedPids.size > 0 && (
                  <span style={{
                    fontSize: 13,
                    color: 'var(--ds-accent)',
                    fontWeight: 500,
                    whiteSpace: 'nowrap',
                    marginRight: 4,
                  }}>
                    已选中 {selectedPids.size} 个
                  </span>
                )}
                <Button
                  type="text"
                  size="small"
                  onClick={toggleSelectAllPids}
                  icon={<CheckSquareOutlined />}
                  style={{ color: 'var(--ds-accent)' }}
                >
                  {filteredIncubation.length > 0 && filteredIncubation.every((p) => selectedPids.has(p.project_id)) ? '取消全选' : '全选'}
                </Button>
                {selectedPids.size > 0 && (
                  <Popconfirm
                    title={`删除选中的 ${selectedPids.size} 个孵化项目？`}
                    description="删除后不可恢复，请谨慎操作"
                    okText="删除"
                    okButtonProps={{ danger: true }}
                    cancelText="取消"
                    onConfirm={handleBatchDeleteIncubation}
                  >
                    <Button
                      danger
                      icon={<DeleteOutlined />}
                      style={{
                        borderColor: 'var(--ds-error)',
                        color: 'var(--ds-error)',
                        background: 'var(--ds-surface-hover)',
                      }}
                    >
                      删除选中
                    </Button>
                  </Popconfirm>
                )}
                <Button
                  icon={<CloseSquareOutlined />}
                  onClick={toggleIncubationBatch}
                  style={{
                    borderColor: 'var(--ds-border)',
                    color: 'var(--ds-text-secondary)',
                    background: 'var(--ds-surface)',
                  }}
                >
                  退出批量
                </Button>
              </>
            )}
          </div>
        </div>
      </Card>
      )}

      {/* ====== 下载书库顶部头卡 ====== */}
      {activeTab === 'download' && !showAuthorPlatform && (
      <Card
        style={{
          ...styles.headerCard,
          ...(downloadBatch ? {
            background: 'var(--ds-surface-selected)',
            border: '1px solid var(--ds-border)',
            boxShadow: isDark
              ? 'inset 0 0 0 1px var(--ds-accent-soft), 0 2px 8px var(--ds-shadow-xs)'
              : 'inset 0 0 0 1px var(--ds-accent-soft), 0 2px 8px var(--ds-shadow-xs)',
          } : {}),
        }}
        styles={{ body: { padding: '20px 24px' } }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16, flexWrap: 'wrap' }}>
          <div style={styles.headerLeft}>
            <FileTextOutlined style={{ fontSize: 28, color: 'var(--ds-accent)' }} />
            <div>
              <Title level={4} style={styles.headerTitle}>
                {downloadBatch ? '批量管理模式' : '下载书库'}
              </Title>
              <Text style={styles.headerSubtitle}>
                {downloadBatch
                  ? `已选中 ${selectedDids.size} / ${downloadedNovels.length} 本`
                  : `共 ${downloadedNovels.length} 本 · 从番茄小说下载的作品`}
              </Text>
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            {!downloadBatch ? (
              <Button
                icon={<CheckSquareOutlined />}
                disabled={downloadedNovels.length === 0}
                onClick={toggleDownloadBatch}
                style={{
                  borderColor: 'var(--ds-border)',
                  color: 'var(--ds-text-secondary)',
                  background: 'var(--ds-surface)',
                }}
              >
                批量管理
              </Button>
            ) : (
              <>
                {selectedDids.size > 0 && (
                  <span style={{
                    fontSize: 13,
                    color: 'var(--ds-accent)',
                    fontWeight: 500,
                    whiteSpace: 'nowrap',
                    marginRight: 4,
                  }}>
                    已选中 {selectedDids.size} 本
                  </span>
                )}
                <Button
                  type="text"
                  size="small"
                  onClick={toggleSelectAllDids}
                  icon={<CheckSquareOutlined />}
                  style={{ color: 'var(--ds-accent)' }}
                >
                  {downloadedNovels.length > 0 && downloadedNovels.every((dn: any) => selectedDids.has(dn.id)) ? '取消全选' : '全选'}
                </Button>
                {selectedDids.size > 0 && (
                  <Popconfirm
                    title={`删除选中的 ${selectedDids.size} 本下载作品？`}
                    description="将删除本地已下载的全部章节，不可恢复"
                    okText="删除"
                    okButtonProps={{ danger: true }}
                    cancelText="取消"
                    onConfirm={handleBatchDeleteDownload}
                  >
                    <Button
                      danger
                      icon={<DeleteOutlined />}
                      style={{
                        borderColor: 'var(--ds-error)',
                        color: 'var(--ds-error)',
                        background: 'var(--ds-surface-hover)',
                      }}
                    >
                      删除选中
                    </Button>
                  </Popconfirm>
                )}
                <Button
                  icon={<CloseSquareOutlined />}
                  onClick={toggleDownloadBatch}
                  style={{
                    borderColor: 'var(--ds-border)',
                    color: 'var(--ds-text-secondary)',
                    background: 'var(--ds-surface)',
                  }}
                >
                  退出批量
                </Button>
              </>
            )}
          </div>
        </div>
      </Card>
      )}

      {/* ====== 顶部主导航 Tab 栏：书架态并入下方筛选行，此处只在无筛选行时渲染 ====== */}
      {!(activeTab === 'bookshelf' && !showAuthorPlatform) && (
      <div
        className="ds-mobile-scroll-x"
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          marginBottom: 0,
          borderBottom: '1px solid var(--ds-separator)',
          paddingBottom: 10,
          flexShrink: 0,
          minHeight: 38,
          overflowX: 'auto',
          whiteSpace: 'nowrap',
          scrollbarWidth: 'none',
        }}
      >
        {tabSwitcher}
      </div>
      )}

      {activeTab === 'bookshelf' && !showAuthorPlatform && (
      <BookshelfErrorBoundary>
      <>
      {/* ====== 页头三层（批3 小改）：眉题 / 大标题 / 副信息；书架仍是首屏内容 ====== */}
      {/* 边角批1 第10项：页头左右与筛选行/卡网格同一右边缘（容器 padding 24），不再多缩 4px 成阶梯 */}
      <div style={{ padding: '26px 0 2px', display: 'flex', alignItems: 'flex-end', justifyContent: 'space-between', gap: 16, flexWrap: 'wrap' }}>
        <div>
          <h1 style={{
            margin: 0, fontSize: 38, lineHeight: 1.15, fontWeight: 700,
            color: 'var(--ds-text-primary)',
            fontFamily: '"Noto Serif SC", "Songti SC", "SimSun", serif',
          }}>我的作品</h1>
          {isInitialized && novels.length > 0 && (
            <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)', marginTop: 8 }}>
              {novels.length} 部作品 · 共 {formatWordCount(stats.totalWords)} · {novels.reduce((sum, n) => sum + (n.chapterCount || 0), 0)} 章
            </div>
          )}
        </div>
      {/* 书架操作回主页页头（2026-12-19 用户：不要堆顶栏） */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
      {!batchMode ? (
        /* P0-3 普通模式分权重：新建作品唯一实心主按钮；导入/AI检索次级描边；
           低频的批量管理与番茄作家平台收进「更多」菜单，原动作全可达 */
        <>
          <Button
            className="ds-bookshelf-tool-secondary"
            icon={<ImportOutlined />}
            onClick={handleImport}
          >
            导入作品
          </Button>
          <Button
            className="ds-bookshelf-tool-secondary"
            icon={<DatabaseOutlined />}
            onClick={openRagTab}
          >
            AI 智能检索
          </Button>
          <Dropdown
            trigger={['click']}
            menu={{
              items: [
                {
                  key: 'batch',
                  label: '批量管理',
                  icon: <CheckSquareOutlined />,
                  disabled: novels.length === 0,
                  onClick: toggleBatchMode,
                },
                {
                  key: 'author-platform',
                  label: '番茄作家平台',
                  icon: <CloudDownloadOutlined />,
                  onClick: () => setShowAuthorPlatform(true),
                },
              ],
            }}
          >
            <Button
              className="ds-bookshelf-tool-secondary"
              icon={<EllipsisOutlined />}
              aria-label="更多"
              style={{
                borderColor: 'var(--ds-border)',
                color: 'var(--ds-text-secondary)',
                background: 'var(--ds-surface)',
                borderRadius: 'var(--ds-radius-small)',
              }}
            >
              更多
            </Button>
          </Dropdown>
          <button
            type="button"
            className="ds-btn-luxury-primary"
            onClick={handleOpenCreate}
            disabled={creatingProject}
            style={{ opacity: creatingProject ? 0.7 : 1, cursor: creatingProject ? 'wait' : 'pointer' }}
          >
            <PlusOutlined spin={creatingProject} />
            <span>{creatingProject ? '正在创建…' : '新建作品'}</span>
          </button>
        </>
      ) : (
        /* 批量模式：全选(文字按钮) + 删除(红色描边) + 退出(次要) */
        <>
          {selectedIds.size > 0 && (
            <span style={{
              fontSize: 13,
              color: 'var(--ds-accent)',
              fontWeight: 500,
              whiteSpace: 'nowrap',
              marginRight: 4,
            }}>
              已选中 {selectedIds.size} 部
            </span>
          )}
          <Button
            type="text"
            size="small"
            onClick={toggleSelectAll}
            icon={<CheckSquareOutlined />}
            style={{
              color: 'var(--ds-accent)',
            }}
          >
            {filteredNovels.every((n) => selectedIds.has(n.id)) ? '取消全选' : '全选'}
          </Button>
          {selectedIds.size > 0 && (
            <Button
              danger
              icon={<DeleteOutlined />}
              onClick={() => setBatchDeleteModalOpen(true)}
              style={{
                borderColor: 'var(--ds-error)',
                color: 'var(--ds-error)',
                background: 'var(--ds-surface-hover)',
              }}
            >
              删除选中
            </Button>
          )}
          <Button
            icon={<CloseSquareOutlined />}
            onClick={toggleBatchMode}
            style={{
              borderColor: 'var(--ds-border)',
              color: 'var(--ds-text-secondary)',
              background: 'var(--ds-surface)',
            }}
          >
            退出批量
          </Button>
        </>
      )}
      </div>
      </div>
      {/* ====== 筛选/搜索与统计集成栏（VVD 极简高效工作区） ====== */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          marginTop: 18,
          marginBottom: 22,
          paddingBottom: 14,
          borderBottom: '1px solid var(--ds-separator)',
          flexWrap: 'wrap',
          rowGap: 10,
        }}
        className="ds-bookshelf-filter-bar"
      >
        {/* 左：页签 + 搜索 + 分类胶囊（页签行与筛选行合并为一行，窄宽自动换行） */}
        <div className="ds-bookshelf-filter-left" style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0, flex: '1 1 auto', rowGap: 8 }}>
          {tabSwitcher}
          <Input
            placeholder="筛选作品"
            aria-label="筛选本页作品（与全局搜索区分）"
            prefix={<SearchOutlined style={{ color: 'var(--ds-text-tertiary)' }} />}
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            allowClear
            style={{
              width: 150,
              flexShrink: 1,
              minWidth: 84,
              background: 'var(--ds-field-bg)',
              borderColor: 'var(--ds-border)',
              color: 'var(--ds-text-primary)',
              borderRadius: 'var(--ds-radius-small)',
            }}
          />
          {/* 分组胶囊带计数（批3 小改）：频道筛选只留主区这一套，左栏不再重复 */}
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }} role="tablist" aria-label="频道筛选">
            {([
              { value: 'all', label: '全部', count: novels.length },
              { value: '男频', label: '男频', count: novels.filter((n) => getNovelChannel(n) === '男频').length },
              { value: '女频', label: '女频', count: novels.filter((n) => getNovelChannel(n) === '女频').length },
              { value: '短篇', label: '短篇', count: novels.filter((n) => getNovelChannel(n) === '短篇').length },
              { value: '剧本', label: '剧本', count: novels.filter((n) => getNovelChannel(n) === '剧本').length },
              ...(novels.some((n) => getNovelChannel(n) === '未分类')
                ? [{ value: '未分类', label: '未分类', count: novels.filter((n) => getNovelChannel(n) === '未分类').length }]
                : []),
            ] as const).map((opt) => {
              const active = channelFilter === opt.value;
              const empty = opt.value !== 'all' && opt.count === 0 && !active;
              return (
                <button
                  key={opt.value}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  disabled={empty}
                  title={empty ? `还没有${opt.label}作品` : undefined}
                  onClick={() => setChannelFilter(opt.value)}
                  style={{
                    display: 'inline-flex', alignItems: 'center', gap: 5,
                    height: 30, padding: '0 10px', borderRadius: 'var(--ds-radius-pill)', cursor: empty ? 'not-allowed' : 'pointer', whiteSpace: 'nowrap', flexShrink: 0,
                    fontSize: 13, lineHeight: 1, fontWeight: active ? 600 : 500, opacity: empty ? 0.62 : 1,
                    border: active ? '1px solid var(--ds-accent)' : '1px solid var(--ds-border)',
                    background: active ? 'var(--ds-accent-soft)' : 'var(--ds-surface)',
                    color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
                  }}
                >
                  {opt.label}
                  <span style={{ fontSize: 11, lineHeight: 1, opacity: 0.75, fontVariantNumeric: 'tabular-nums' }}>{opt.count}</span>
                </button>
              );
            })}
          </div>
        </div>
        {/* 右：排序/多书并行/回收站——与左组同级（边角批1：原嵌在左组内，
            窄宽整组被挤到第二行靠右成孤行，右边缘也与页头/网格错位） */}
        <div className="ds-bookshelf-filter-right" style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginLeft: 'auto', flexShrink: 1 }}>
          <Select
            value={sortBy}
            onChange={(val) => setSortBy(val)}
            options={SORT_OPTIONS}
            style={{
              minWidth: 88,
              borderRadius: 'var(--ds-radius-small)',
            }}
            popupMatchSelectWidth={false}
          />
          <Button
            data-testid="bookshelf-parallel-write-btn"
            icon={<RocketOutlined />}
            onClick={() => setParallelOpen(true)}
            style={{ borderRadius: 8 }}
          >
            多书并行
          </Button>
          <Button
            data-testid="bookshelf-trash-btn"
            icon={<DeleteOutlined />}
            onClick={() => {
              setTrashOpen(true);
              void loadTrashList();
            }}
            style={{ borderRadius: 8 }}
          >
            回收站
          </Button>
        </div>
      </div>

      {/* ====== 内容区域：100% 宽屏书架列表 ====== */}
      {(!isInitialized || (isLoading && novels.length === 0)) ? (
        // 首次加载/冷启动重试期间显示骨架，不能先甩「还没有作品」——
        // 那会让用户以为数据丢了（2026-10-21 一键启动复盘）。
        <div className="bookshelf-home-skeleton">
          <style>{`.bookshelf-home-skeleton .ds-skeleton-grid{grid-template-columns:repeat(auto-fill,minmax(216px,1fr));gap:26px}.bookshelf-home-skeleton .ds-skeleton-cover{height:auto;aspect-ratio:3/4}`}</style>
          <LoadingSkeleton variant="cards" count={5} />
        </div>
      ) : filteredNovels.length === 0 ? (
        <EmptyState
          className="ds-empty-state-fill"
          icon="library"
          title={novels.length === 0
            ? '还没有作品，点击上方按钮创建你的第一部作品'
            : '没有找到匹配的作品，试试其他搜索条件'}
          action={undefined}
        />
      ) : (
        <ShelfGrid
          novels={filteredNovels}
          isDark={isDark}
          onEdit={handleEditNovel}
          onViewNovel={handleViewNovel}
          onDelete={handleDeleteNovel}
          getMoreMenuItems={getMoreMenuItems}
          batchMode={batchMode}
          selectedIds={selectedIds}
          onToggleSelect={toggleSelect}
        />
      )}
      </>
      </BookshelfErrorBoundary>
      )}

      {activeTab === 'incubation' && !showAuthorPlatform && (
      <>
      {/* ====== 第一阶段·第一步：作品孵化区 ======
          边角批1 第11项：不再套整宽大白卡（1600 时卡内右侧 430px 白空 + 页底灰空叠两层）；
          筛选行与项目卡直接落在画布上，与书架页签同一口径，空白只剩一层画布色。 */}
      <div style={{ marginTop: 18 }}>
        {/* 筛选行：加载中不摆全 0 计数（状态撒谎，用户以为项目丢了） */}
        {!incubationLoaded && incubationProjects.length === 0 ? (
          <div style={{ marginBottom: 16, fontSize: 13, color: 'var(--ds-text-secondary)' }}>
            正在加载孵化项目…
          </div>
        ) : (
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 16 }}>
          <ProjectFilter
            value={incubationFilter}
            onChange={setIncubationFilter}
            counts={{
              all: incubationProjects.filter((p) => !p.archived).length,
              not_started: incubationProjects.filter((p) => !p.archived && p.status === 'not_started').length,
              in_progress: incubationProjects.filter((p) => !p.archived && p.status === 'in_progress').length,
              completed: incubationProjects.filter((p) => !p.archived && (p.status === 'completed_pending' || p.status === 'completed_linked')).length,
              archived: incubationProjects.filter((p) => p.archived).length,
            }}
          />
        </div>
        )}

        {/* 项目卡片列表 / 空态 */}
        {!incubationLoaded && incubationProjects.length === 0 ? (
          <LoadingSkeleton variant="cards" count={3} />
        ) : filteredIncubation.length === 0 ? (
          <EmptyIncubationState
            isDark={isDark}
            filtered={incubationProjects.length > 0}
            onCreate={handleIncubationCreated}
          />
        ) : (
          <div
            style={{
              display: 'grid',
              /* auto-fill 保留空列占位，单个项目不被撑成整宽长条（同书架巨卡修复） */
              gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))',
              gap: 16,
              alignItems: 'stretch',
            }}
          >
            {filteredIncubation.map((project) => (
              <div key={project.project_id} style={{ minWidth: 0, width: '100%', maxWidth: 640 }}>
                <IncubationCard
                  project={project}
                  isDark={isDark}
                  batchMode={incubationBatch}
                  selected={selectedPids.has(project.project_id)}
                  onToggleSelect={togglePid}
                  onOpen={handleOpenIncubation}
                  onOpenNovel={handleOpenIncubationNovel}
                  onRename={(p) => {
                    setRenameTarget(p);
                    setRenameDraft(p.project_name);
                  }}
                  onDuplicate={handleDuplicateIncubation}
                  onToggleArchive={handleToggleArchive}
                  onDelete={handleDeleteIncubation}
                />
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 孵化项目重命名弹窗 */}
      <Modal
        title="重命名孵化项目"
        open={renameTarget !== null}
        onCancel={() => { setRenameTarget(null); setRenameDraft(''); }}
        onOk={handleRenameIncubation}
        okText="保存"
        cancelText="取消"
        width={400}
      >
        <Input
          value={renameDraft}
          onChange={(e) => setRenameDraft(e.target.value)}
          placeholder="输入新的项目名称"
          maxLength={40}
          onPressEnter={handleRenameIncubation}
        />
      </Modal>
      </>
      )}

      {activeTab === 'download' && !showAuthorPlatform && (
      <>
      {/* ====== 下载书库（已下载小说，支持自愈型导出TXT） ====== */}
      {/* V26.8: 失败记录默认隐藏（目录对齐语义——无 TXT 的失败下载不占书库），
          「显示失败记录」开关 + 一键清理（同步删 DB+本地文件） */}
      {(() => {
        const failedCount = downloadedNovels.filter((dn: any) => dn.status === 'failed').length;
        const visible = showFailedRecords
          ? downloadedNovels
          : downloadedNovels.filter((dn: any) => dn.status !== 'failed');
        const handleCleanupFailed = async () => {
          const failedList = downloadedNovels.filter((dn: any) => dn.status === 'failed');
          if (failedList.length === 0) return;
          Modal.confirm({
            title: `清理 ${failedList.length} 条失败下载记录？`,
            content: '将同步删除后端数据库记录与本地文件（如有），不可恢复。',
            okText: '清理',
            okType: 'danger',
            onOk: async () => {
              // V26.8: 批量端点单请求（≤3 秒），替代逐条串行删除
              try {
                const res: any = await clientV1.post('/downloader/library/cleanup-failed');
                const removed = res?.data?.removed ?? failedList.length;
                messageApi.success(`已清理 ${removed} 条失败记录（含本地文件同步删除）`);
              } catch {
                messageApi.error('清理失败，请重试');
              }
              loadDownloadedNovels();
            },
          });
        };
        // V26.8 修正：无条件渲染 Card（visible 空时 Card 内显示空态提示）
        // ——此前「failedCount===0 && len>0」条件把混合场景（有失败也有正常书）误入空态分支
        return (
        <Card
          style={{
            ...styles.headerCard, marginTop: 24,
            ...(visible.length === 0 && failedCount === 0
              ? { background: 'transparent', border: 'none', boxShadow: 'none' }
              : {}),
          }}
          styles={{ body: { padding: '20px 24px' } }}
        >
          {visible.length > 0 && (
            <Text type="secondary" style={{ display: 'block', marginBottom: 16 }}>
              从番茄小说下载的作品，点击卡片阅读章节；导出 TXT 时会自动补齐缺失章节。
            </Text>
          )}
          {failedCount > 0 && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 12 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                已隐藏 {failedCount} 条失败下载记录（无本地 TXT）
              </Text>
              <Switch
                size="small"
                checked={showFailedRecords}
                onChange={setShowFailedRecords}
                checkedChildren="显示"
                unCheckedChildren="隐藏"
              />
              <Button size="small" danger onClick={handleCleanupFailed}>
                一键清理失败记录
              </Button>
            </div>
          )}
          {visible.length === 0 ? (
            <EmptyState
              icon="download"
              title={failedCount > 0 && !showFailedRecords ? '暂无作品（失败记录已隐藏）' : '暂无作品'}
              description={failedCount > 0 && !showFailedRecords ? '打开上方开关可以查看失败记录。' : '下载的作品会存放在这里。'}
            />
          ) : (
          <Row gutter={[16, 16]}>
            {visible.map((dn: any) => (
              <Col key={dn.id} xs={24} sm={12} md={8} lg={6}>
                <Card
                  size="small"
                  hoverable
                  onClick={(e) => {
                    if (downloadBatch) {
                      const el = e.target as HTMLElement;
                      if (el.closest('button, a, input')) return;
                      toggleDid(dn.id);
                    } else {
                      openDownloadedNovelTab(dn);
                    }
                  }}
                  style={{
                    ...styles.novelCard,
                    position: 'relative',
                    border: '1px solid var(--ds-border)',
                    cursor: 'pointer',
                    ...(downloadBatch && selectedDids.has(dn.id)
                      ? { border: '1px solid var(--ds-accent)', boxShadow: '0 0 0 1px var(--ds-accent)' }
                      : {}),
                  }}
                  styles={{ body: { padding: 12 } }}
                >
                  {downloadBatch && (
                    <div
                      style={{ position: 'absolute', top: 8, right: 8, zIndex: DS_Z.control }}
                      onClick={(e) => {
                        e.stopPropagation();
                        toggleDid(dn.id);
                      }}
                    >
                      <Checkbox checked={selectedDids.has(dn.id)} />
                    </div>
                  )}
                  <div style={{ marginBottom: 8 }}>
                    <Text strong style={{ fontSize: 13, display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {dn.title || '未知'}
                    </Text>
                    <Text type="secondary" style={{ fontSize: 11 }}>
                      {dn.author || '未知作者'} · {dn.downloaded_chapters || 0}/{dn.total_chapters || 0} 章
                    </Text>
                  </div>
                  {/* V26.8 两行布局：状态+TXT标注一行（收缩省略），按钮独立一行（不再被长书名挤出卡片） */}
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginBottom: 8, minWidth: 0 }}>
                    <Tag
                      color={
                        dn.status === 'completed' ? 'green'
                          : dn.status === 'downloading' ? 'blue'
                          : dn.status === 'partial' ? 'orange'
                          : dn.status === 'failed' ? 'red'
                          : 'default'
                      }
                      style={{ fontSize: 11, margin: 0, flexShrink: 0 }}
                    >
                      {dn.status || 'unknown'}
                    </Tag>
                    {/* novels 目录合并版 TXT 同步标注（书名.txt 存在即显示；过长收缩省略） */}
                    {dn.title && exportedTxtNames.includes(dn.title) && (
                      <Tag
                        color="purple"
                        style={{
                          fontSize: 11, margin: 0, minWidth: 0,
                          maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                          flexShrink: 1,
                        }}
                        title={`已导出合并版 TXT：${dn.title}.txt`}
                      >
                        📄 {dn.title}.txt
                      </Tag>
                    )}
                  </div>
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                    <Button
                      size="small"
                      type="primary"
                      ghost
                      loading={exportingTxt === dn.id}
                      onClick={(e) => {
                        e.stopPropagation();
                        handleExportTxt(dn.id);
                      }}
                      style={{ flexShrink: 0 }}
                    >
                      导出TXT
                    </Button>
                    <Button
                      size="small"
                      onClick={(e) => {
                        e.stopPropagation();
                        openDownloadedNovelTab(dn);
                      }}
                      style={{ flexShrink: 0 }}
                    >
                      详情
                    </Button>
                    <Popconfirm
                      title="删除这本书？"
                      description="将删除本地已下载的全部章节与本地 TXT 文件，不可恢复"
                      okText="删除"
                      okButtonProps={{ danger: true }}
                      cancelText="取消"
                      onConfirm={(e) => {
                        e?.stopPropagation();
                        handleDeleteLibraryNovel(dn);
                      }}
                      onCancel={(e) => e?.stopPropagation()}
                    >
                      <Button
                        size="small"
                        danger
                        icon={<DeleteOutlined />}
                        loading={deletingLibraryId === dn.id}
                        onClick={(e) => e.stopPropagation()}
                        style={{ marginLeft: 'auto', flexShrink: 0 }}
                      />
                    </Popconfirm>
                  </div>
                </Card>
              </Col>
            ))}
          </Row>
          )}
        </Card>
        );
      })()}
      </>
      )}

      {/* ====== 番茄作家平台面板 ====== */}
      {showAuthorPlatform && (
        <Suspense fallback={<Spin size="large" style={{ display: 'block', margin: '40px auto' }} />}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 16 }}>
            <Button
              icon={<ArrowLeftOutlined />}
              onClick={() => setShowAuthorPlatform(false)}
              style={{ borderColor: 'var(--ds-border)', color: 'var(--ds-text-secondary)', background: 'var(--ds-surface)' }}
            >
              返回书架
            </Button>
            <Title level={4} style={{ margin: 0, color: 'var(--ds-text-primary)' }}>番茄作家平台</Title>
            <Text type="secondary">查看作家平台数据和作品信息</Text>
          </div>
          <AuthorPlatformPanel />
        </Suspense>
      )}

      {/* ====== V11.4: 下载书库详情抽屉（质检报告/补齐/阅读/删除） ====== */}
      <DownloadedNovelDrawer
        open={libraryDrawerNovel !== null}
        novel={libraryDrawerNovel}
        isDark={isDark}
        exporting={exportingTxt === libraryDrawerNovel?.id}
        onClose={() => setLibraryDrawerNovel(null)}
        onDeleted={loadDownloadedNovels}
        onExportTxt={handleExportTxt}
      />

      {/* ====== 导入作品弹窗（已抽取到独立子组件 ImportNovelModal） ====== */}
      <ImportNovelModal
        open={importModalOpen}
        onCancel={() => setImportModalOpen(false)}
        isDark={isDark}
        handleImportUpload={handleImportUpload}
        importUploading={importUploading}
        importFileName={importFileName}
        importProgress={importProgress}
        importEncoding={importEncoding}
        setImportEncoding={setImportEncoding}
        importAutoChapter={importAutoChapter}
        setImportAutoChapter={setImportAutoChapter}
      />

      {/* ====== 批量删除确认弹窗（已抽取到独立子组件 BatchDeleteConfirmModal） ====== */}
      <BatchDeleteConfirmModal
        open={batchDeleteModalOpen}
        onCancel={() => setBatchDeleteModalOpen(false)}
        onOk={handleBatchDelete}
        selectedCount={selectedIds.size}
        isDeleting={isDeleting}
      />

      {/* ====== 多书并行写作弹窗（Phase 4.3：最多 4 本隔离并发） ====== */}
      <Modal
        open={parallelOpen}
        title="多书并行写作（最多 4 本隔离并发）"
        onCancel={() => setParallelOpen(false)}
        footer={[
          <Button
            key="start"
            type="primary"
            loading={parallelStarting}
            disabled={Object.keys(parallelSelected).length === 0}
            onClick={() => void handleStartMultiBookWrite()}
          >
            启动并行写作（已选 {Object.keys(parallelSelected).length}/4）
          </Button>,
          <Button key="close" onClick={() => setParallelOpen(false)}>
            关闭
          </Button>,
        ]}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12, paddingTop: 4 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 12.5 }}>
            <span>跳过 &gt;500 字已写章（每本书独立记忆流与暂停控制）</span>
            <Switch size="small" checked={parallelSkipOver500} onChange={setParallelSkipOver500} />
          </div>
          <div style={{ maxHeight: 220, overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
            {novels.map((n) => {
              const checked = n.id in parallelSelected;
              const disabledCheck = !checked && Object.keys(parallelSelected).length >= 4;
              return (
                <div
                  key={n.id}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    padding: '6px 10px',
                    borderRadius: 6,
                    border: '1px solid var(--ds-border)',
                  }}
                >
                  <Checkbox
                    checked={checked}
                    disabled={disabledCheck}
                    onChange={(e) => {
                      setParallelSelected((prev) => {
                        const next = { ...prev };
                        if (e.target.checked) next[n.id] = 3;
                        else delete next[n.id];
                        return next;
                      });
                    }}
                  >
                    <span style={{ fontSize: 13 }}>{n.title}</span>
                  </Checkbox>
                  {checked && (
                    <Space size={4}>
                      <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>写</span>
                      <InputNumber
                        size="small"
                        min={1}
                        max={30}
                        value={parallelSelected[n.id]}
                        onChange={(v) =>
                          setParallelSelected((prev) => ({ ...prev, [n.id]: Number(v) || 1 }))
                        }
                        style={{ width: 64 }}
                      />
                      <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>章</span>
                    </Space>
                  )}
                </div>
              );
            })}
          </div>
          {parallelTasks.length > 0 && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, paddingTop: 6, borderTop: '1px dashed var(--ds-border)' }}>
              {parallelTasks.map((t) => (
                <div key={t.task_id} style={{ padding: '8px 10px', borderRadius: 6, border: '1px solid var(--ds-border)', fontSize: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                    <span style={{ fontWeight: 600 }}>{t.novel_title}</span>
                    <Space size={6}>
                      <Tag color={t.status === 'completed' ? 'success' : ['paused', 'degraded'].includes(t.status) ? 'warning' : 'processing'} style={{ marginInlineEnd: 0 }}>
                        达标 {t.completed_chapters}/{t.total_chapters} · {t.status === 'degraded' ? '未达标（降级）' : t.status}
                      </Tag>
                      {['running', 'pausing'].includes(t.status) && (
                        <Button size="small" danger onClick={() => void handlePauseParallelBook(t.task_id)}>
                          暂停
                        </Button>
                      )}
                    </Space>
                  </div>
                  <Progress
                    percent={Math.round((t.completed_chapters / Math.max(1, t.total_chapters)) * 100)}
                    size="small"
                    showInfo={false}
                  />
                  {t.status === 'degraded' && t.degraded_reason && (
                    <div style={{ marginTop: 4, fontSize: 11.5, color: 'var(--ds-status-warning-fg)', lineHeight: 1.5 }}>
                      降级原因：{t.degraded_reason}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </Modal>

      {/* ====== 30 天作品回收站弹窗（Phase 2.5） ====== */}
      <Modal
        open={trashOpen}
        onCancel={() => setTrashOpen(false)}
        title="作品回收站（保留 30 天）"
        footer={null}
        centered
        width={520}
        zIndex={DS_Z.modal}
      >
        {trashLoading ? (
          <LoadingSkeleton variant="list" count={3} />
        ) : trashItems.length === 0 ? (
          <EmptyState icon="trash" title="回收站空空如也" size="compact" />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {trashItems.map((item) => (
              <div
                key={item.id}
                style={{
                  padding: '10px 12px',
                  borderRadius: 'var(--ds-radius-small)',
                  border: '1px solid var(--ds-border)',
                  background: 'var(--ds-surface)',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                  <span style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--ds-text-primary)' }}>
                    {item.title}
                  </span>
                  <Tag color="warning" style={{ marginInlineEnd: 0, fontSize: 11 }}>
                    剩 {item.days_left} 天
                  </Tag>
                </div>
                <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 8 }}>
                  {item.genre || '未分类'} · {item.chapter_count} 章 · {item.word_count.toLocaleString()} 字
                </div>
                <Space size={8}>
                  <Button
                    size="small"
                    type="primary"
                    onClick={() => void handleRestoreTrash(item.id, item.title)}
                  >
                    一键恢复
                  </Button>
                  <Popconfirm
                    title="彻底清除后不可恢复，确认清除？"
                    okText="彻底清除"
                    cancelText="取消"
                    onConfirm={() => void handlePurgeTrash(item.id, item.title)}
                  >
                    <Button size="small" danger>
                      彻底清除
                    </Button>
                  </Popconfirm>
                </Space>
              </div>
            ))}
          </div>
        )}
      </Modal>
    </div>
    </KeepAlive>
  );
}

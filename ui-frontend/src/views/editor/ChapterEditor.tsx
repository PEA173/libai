import React, { useState, useRef, useEffect, useMemo, useCallback, lazy, Suspense } from 'react';
import { useDebouncedCallback } from '../../hooks/useDebounce';
import {
  Button,
  Dropdown,
  Popover,
  Input,
  Modal as AntModal,
  Skeleton,
} from 'antd';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { useNovelStore, getCachedChapterContent, setCachedChapterContent } from '../../stores/useNovelStore';
import SafeErrorBoundary from '../../components/SafeErrorBoundary';
import { useWordCountStats } from '../../hooks/useWordCountStats';
import { CTX_ACTION_EVENT, type ContextActionDetail } from '../../components/context-menu/actions';

import { usePageCapability } from '../../hooks/usePageCapability';
import { useViewportWidth } from '../../hooks/useViewportWidth';
import { useEditor, EditorContent } from '@tiptap/react';
// T-475：目录/文件外部变更的提示与自动刷新开关（域C D1-6）
import ExternalChangeBanner from '@/components/editor/ExternalChangeBanner';
import AutoRefreshToggle from '@/components/editor/AutoRefreshToggle';
import StarterKit from '@tiptap/starter-kit';
import { planKeepFormatCleanupDetailed, smartFormatNovelContent } from '../../utils/textFormatter';
// P0-1 撤销毁章防护：载入不入撤销栈 + 撤销到空/大幅删减先确认（见 utils/undoSafety）
import { createHistoryShrinkGuard, isAtSavedBaseline, replaceEditorContentWithoutHistory } from './utils/undoSafety';
import Highlight from '@tiptap/extension-highlight';
import TextAlign from '@tiptap/extension-text-align';
import Placeholder from '@tiptap/extension-placeholder';
import { EntityHighlighter, type HighlightEntity } from './extensions/EntityHighlighter';
import { TabooWordHighlighter, type TabooWordItem } from './extensions/TabooWordHighlighter';
import { EntityMention } from './extensions/EntityMention';
import { CreativeTrackExtension } from './extensions/CreativeTrackExtension';
import { AiChangeHighlight, flashCitationHighlight } from './extensions/AiChangeHighlight';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import { message } from 'antd';
import client from '../../api/client';
import { novelApi } from '../../api/novel';
import { reorderChapterKeys } from './chapterReorder';
import { charactersApi, foreshadowingsApi, worldApi, entitiesApi, outlinesApi } from '../../api/creative';
import { useScreenRegistration } from '../../stores/useScreenRegistryStore';
/* ========== 模块化组件 ========== */
import EditorDrawerCluster from './components/EditorDrawerCluster';
import { scheduleIdle, useDeferredMount } from '../../utils/deferIdle';
import type { StateLedgerTab } from './StateDeltaDrawer';
/* 冷启动分帧（2026-12-23）：默认收起/关闭的重面板改按需加载，不进编辑器首帧 chunk 解析 */
const EditorPluginDrawer = lazy(() => import('./components/EditorPluginDrawer'));
const OutlineManagementPanel = lazy(() => import('./OutlineManagementPanel'));
import EditorFindReplaceBar from './EditorFindReplaceBar';
import { getGovernanceRules, deleteGovernanceRule } from '../../utils/governance';
import { policyApi } from '../../api/policy';
import { memosApi, type ExtractedCharacter, type ExtractedWorldNode } from '../../api/creative';
import { fetchModelQueue, formatQueueAhead } from '../../api/modelQueue';
import {
  getActiveStyleProfile,
  type StyleProfile,
} from '../../utils/styleProfile';
import { DS_Z } from '@/design-system/tokens/layers';

/* ========== 共享类型与常量 ========== */
import type {
  ChapterItem,
  MemoItem,
} from './editorTypes';
import {
  getThemedColors,
} from './editorTypes';

/* ========== 拆分后的子组件 ========== */
import EditorToolbar from './EditorToolbar';
import {
  ChapterEditorStyles,
  ChapterWriteStreamBar,
  ChapterEmptyState,
  ChapterEditorSkeleton,
  ChapterNotFound,
  ChapterContinuationModal,
  ChapterWorkbenchResizer,
  ChapterWorkbenchPanel,
} from './chapter';
import { useWebSearchMode } from '@/components/ai/ComposerWebSearchToggle';
import { useLeaderMode } from '@/components/ai/ComposerLeaderModeToggle';
// P1-7：作者规则两态 —— 与联网同一颗家族、同一份存储纪律（真源在共享件）
import { useAuthorRulesMode } from '@/components/ai/ComposerAuthorRulesToggle';
import { useGlobalAIAssistantStore, computeEffectivePanelWidth, chatListWidthFor } from '@/stores/useGlobalAIAssistantStore';
import { INLINE_POPUP_CLOSE_EVENT } from './InlineAIPopup';
const InlineAIPopup = lazy(() => import('./InlineAIPopup'));
import { useRegisterShortcutHandler } from '../../hooks/useKeyboardShortcuts';
import { editorLineWidthOption, useEditorLineWidth } from './lineWidthPrefs';
import {
  atmosphereOpacity, atmosphereOption, effectiveAtmosphereSource, useAtmospherePrefs,
} from './atmospherePrefs';
import { readAtmosphereImage, fetchAtmosphereImage, uploadAtmosphereFile, ATMOSPHERE_IMG_EVENT } from './atmosphereImage';
import AiChangeBar from './AiChangeBar';
import EntityWritebackCard from './EntityWritebackCard';
import EditorAppearancePopover from './components/EditorAppearancePopover';
import { useReadingPrefs } from '../reader/readingPrefs';

/* ========== 提取的自定义 Hooks ========== */
import { useInlineAI } from './hooks/useInlineAI';
import { useChapterSave } from './hooks/useChapterSave';
import { useWriteStream } from './hooks/useWriteStream';

/* ========== 提取的子面板组件 ========== */

/* ========== 编辑器侧边栏面板组件 ========== */
import SidebarDirectory from './SidebarDirectory';
const WorkMaterialsTree = lazy(() => import('./WorkMaterialsTree'));
import type { OutlinePanelTab } from './workMaterials';
import { StatusBarSlot } from '../../components/layout/StatusBarHost';
import EditorStatusBar from './EditorStatusBar';
const EditorHealthStrip = lazy(() => import('./EditorHealthStrip'));
import ChapterNavigationFooter from './components/ChapterNavigationFooter';
const PolicySettingsDrawer = lazy(() => import('./components/PolicySettingsDrawer'));
import {
  P1_PANEL_AI_WIDTH_KEY,
  P1_PANEL_LEFT_WIDTH_KEY,
  readP1Number,
  writeP1,
} from './chapterEditorHelpers';
const InspirationSelectorDrawer = lazy(() => import('./InspirationSelectorDrawer'));
import { createInspiration } from '../../api/inspirationBox';
import { useEditorAIAdapter } from './hooks/useEditorAIAdapter';

/* ========== 主组件 ========== */
function ChapterEditorInner() {
  /* ---- 主题状态（Selector 模式，避免不必要的重渲染） ---- */
  const currentTheme = useSettingsStore((state) => state.theme);
  const worldBackdropEnabled = useSettingsStore((state) => state.worldBackdropEnabled);
  /* B3 纸面字号/背景真源 readingPrefs（与阅读预览共用）；B1 目录自动更新
     订阅提升到顶层，开关 UI 随目录列折叠卸载也不丢订阅 */
  const [readingPrefs] = useReadingPrefs();
  const autoRefresh = useNovelStore((state) => state.autoRefresh);
  const startAutoRefresh = useNovelStore((state) => state.startAutoRefresh);
  useEffect(() => {
    if (autoRefresh) startAutoRefresh();
  }, [autoRefresh, startAutoRefresh]);
  const isDark = currentTheme === 'dark';
  const THEME = useMemo(() => getThemedColors(isDark), [isDark]);

  /* ---- 纯文本 → HTML 转换（保留原始排版：换行、段落） ---- */
  const plainTextToHtml = useCallback((text: string): string => {
    if (!text) return '';
    // 如果已经是 HTML（包含 <p> 或 <br> 标签），直接返回
    if (/<p[\s>]|<br[\s/>]/.test(text)) return text;
    // 将 \r\n 和 \n 转为 </p><p>，保留段落结构与全角空格
    const escaped = text
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
    const paragraphs = escaped.split(/\r?\n/).filter(p => p.trim().length > 0);
    if (paragraphs.length === 0) return '<p></p>';
    return paragraphs.map(p => `<p>${p}</p>`).join('');
  }, []);

  /* ---- Store 数据（Selector 模式，精细化订阅） ---- */
  const novels = useNovelStore((state) => state.novels);
  const currentNovel = useNovelStore((state) => state.currentNovel);
  const currentChapter = useNovelStore((state) => state.currentChapter);
  const chapters = useNovelStore((state) => state.chapters);
  const loadChapters = useNovelStore((state) => state.loadChapters);
  const storeAddChapter = useNovelStore((state) => state.addChapter);
  const storeUpdateChapter = useNovelStore((state) => state.updateChapter);
  const storeDeleteChapter = useNovelStore((state) => state.deleteChapter);
  const setCurrentNovel = useNovelStore((state) => state.setCurrentNovel);
  const addNovel = useNovelStore((state) => state.addNovel);
  const loadNovels = useNovelStore((state) => state.loadNovels);

  const { id: novelId } = useParams<{ id: string }>();
  const [searchParams] = useSearchParams();
  const chapterQueryId = searchParams.get('chapter');
  const snippetQuery = searchParams.get('snippet');

  /* ---- V15.0 Agent 页面能力注册 ---- */
  usePageCapability(
    '/chapters/:id',
    'ChapterEditor',
    'editor',
    [
      { id: 'editor.get_content', description: '获取编辑器全文内容', type: 'query', permission: 'auto' },
      { id: 'editor.insert_text', description: '向编辑器插入文本（受心流保护锁约束）', type: 'mutation', permission: 'confirm' },
      { id: 'editor.replace_text', description: '替换编辑器中的文本', type: 'mutation', permission: 'confirm' },
      { id: 'editor.save', description: '保存当前章节', type: 'mutation', permission: 'auto' },
      { id: 'editor.toggle_immersive', description: '切换沉浸模式', type: 'ui_control', permission: 'auto' },
      { id: 'editor.run_proseforge', description: '执行质量检查', type: 'query', permission: 'auto' },
    ],
    () => [
      { name: 'currentNovel.title', type: 'string', description: '当前小说标题', value: currentNovel?.title || '' },
      { name: 'currentChapter.title', type: 'string', description: '当前章节标题', value: currentChapter?.title || '' },
      { name: 'currentChapter.wordCount', type: 'number', description: '当前字数', value: currentChapter?.wordCount || 0 },
      { name: 'currentChapter.status', type: 'string', description: '章节状态', value: currentChapter?.status || 'draft' },
    ]
  );

  /* ---- 加载小说列表（仅在需要时） ---- */
  useEffect(() => {
    // 如果 novels 已有数据，避免重复加载
    if (novels.length === 0) {
      loadNovels();
    }
  }, [loadNovels, novels.length]);

  /* ---- P1-B：监听流式 draft 补丁事件，实时拉起无损预览沙盒或 TrustDialog ---- */
  useEffect(() => {
    const handleDraftPatch = (e: Event) => {
      const detail = (e as CustomEvent)?.detail;
      if (!detail) return;
      if (detail.dialogId && detail.diff) {
        useNovelStore.getState().openTrustDialog(detail.dialogId, detail.diff);
      } else if (detail.content) {
        useNovelStore.getState().setTempDraft(detail.content, detail.diff);
      }
    };
    window.addEventListener('agent-draft-patch', handleDraftPatch);
    return () => {
      window.removeEventListener('agent-draft-patch', handleDraftPatch);
    };
  }, []);

  /* ---- 加载章节：按小说加载，切书（novelId 变化）时重新加载 ----
     原实现用「只跑一次」的布尔锁 + currentNovel 从不随 URL 更新：侧栏点另一本书
     （同路由换参，组件不重挂载）时新书章节永远不加载，目录/正文停留在旧书
     （2026-09-30 用户实测：切书后目录与正文仍是《人在高武》内容）。
     改为按 nid 记录已加载书目；切书时同步 currentNovel 并清选中态。 ---- */
  const hydratedNovelIdRef = useRef<string>('');
  /* 铁律严查B：章节列表加载态按书记录。未就绪/失败时绝不渲染「暂无章节+创建第一章」
     假空态（加载中误报空、失败时点创建会造重复章）；失败给重试入口。 */
  const [chaptersLoad, setChaptersLoad] = useState<{ novelId: string; status: 'loading' | 'ready' | 'error' }>({ novelId: '', status: 'loading' });
  // P0-5：URL 书 id 为真源。loadNovels 后到时会把 currentNovel 设成列表第一本，
  // 旧守卫（hydrated 已记录）便不再同步 → 直达/刷新打开错书、误报无章节。
  // 同步与「加载守卫」拆开：只要 URL 有 id 且 currentNovel 不是它、且书目已到，就强制同步。
  useEffect(() => {
    if (!novelId) return;
    if (String(currentNovel?.id || '') === String(novelId)) return;
    const meta = novels.find((n) => String(n.id) === String(novelId));
    if (meta) setCurrentNovel(meta);
  }, [novelId, currentNovel?.id, novels, setCurrentNovel]);
  useEffect(() => {
    const nid = novelId || currentNovel?.id;
    if (!nid) return;
    const nidStr = String(nid);
    if (hydratedNovelIdRef.current !== nidStr) {
      hydratedNovelIdRef.current = nidStr;
      // 清选中态：自动选章 effect 会立即选中新书上次编辑章或第一章
      setSelectedChapter('');
      setLocalChapterId(null);

      // 仅当内存里尚未命中该书章节时显示骨架屏；已命中直接 0ms 渲染不闪白屏
      const existingChapters = useNovelStore.getState().chapters.filter((c) => String(c.novelId) === nidStr);
      if (existingChapters.length === 0) {
        setPageLoading(true);
      }
      // 始终触发去重后台刷新以同步最新章节（命中内存缓存时无感后台更新，绝不发全书写锁 recalculate-word-count）
      setChaptersLoad({ novelId: nidStr, status: 'loading' });
      loadChapters(nidStr).then((ok) => {
        if (ok === false) { setChaptersLoad({ novelId: nidStr, status: 'error' }); setPageLoading(false); return; }
        setChaptersLoad((s) => (s.novelId === nidStr ? { novelId: nidStr, status: 'ready' } : s));
      }).catch((err) => {
        console.warn('[ChapterEditor] 切书加载章节失败:', err);
        setChaptersLoad({ novelId: nidStr, status: 'error' });
        setPageLoading(false);
      });
    }
  }, [novelId, currentNovel?.id, novels, chapters, loadChapters, setCurrentNovel]);

  /* ---- 扁平章节列表（仅当前小说） ---- */
  const chapterList = useMemo(() => {
    // P0-5：URL 书 id 优先于 currentNovel（后者可能被 loadNovels 设成第一本）
    const activeNovelId = novelId || currentNovel?.id || '';
    return chapters
      .filter((ch) => String(ch.novelId) === String(activeNovelId))
      // 按 order 稳定排序：新章节虽追加到 store 数组末尾，目录/E.current_index 都按此顺序呈现，
      // 避免"在此后新建章节"的新章节被排到列表底部、序号与位置错位
      .sort((a, b) => ((a.order || 0) - (b.order || 0)) || String(a.id).localeCompare(String(b.id)))
      .map((ch, idx) => ({
        key: String(ch.id),
        index: ch.order || idx + 1,
        title: ch.title || '未命名章节',
        wordCount: ch.wordCount || 0,
        status: (ch.status || 'draft') as ChapterItem['status'],
      }));
  }, [chapters, currentNovel?.id, novelId]);

  /* ---- 章节选中状态 ---- */
  const [selectedChapter, setSelectedChapter] = useState<string>('');
  // P0-1：正文已加载进编辑器的章节（保存守卫：未加载完的空编辑器不许落盘覆写）
  const [loadedChapterId, setLoadedChapterId] = useState<string | null>(null);
  const loadedChapterIdRef = useRef<string | null>(null);
  loadedChapterIdRef.current = loadedChapterId;
  // 上次成功加载的章节：连续切章中途失败时编辑面仍是它，loaded 恢复到它
  const lastLoadedChapterIdRef = useRef<string | null>(null);
  if (loadedChapterId) lastLoadedChapterIdRef.current = loadedChapterId;

  /* ---- 纯净沉浸心流模式 (Zen Mode, 阶段 L.2) ---- */
  const [isZenMode, setIsZenMode] = useState<boolean>(false);
  /* 批3：章节目录列迁入编辑器内（左栏纯导航后不再 portal 进壳侧栏），可折叠 */
  const [chapterColumnOpen, setChapterColumnOpen] = useState<boolean>(true);
  /* 左栏宽度可拖拽调宽并记住（2026-12-21 左右两栏同时打开口径） */
  const [leftColumnWidth, setLeftColumnWidth] = useState(() =>
    Math.max(200, Math.min(480, readP1Number(P1_PANEL_LEFT_WIDTH_KEY, 260))),
  );
  useEffect(() => {
    const t = setTimeout(() => writeP1(P1_PANEL_LEFT_WIDTH_KEY, leftColumnWidth), 300);
    return () => clearTimeout(t);
  }, [leftColumnWidth]);
  /* 左栏分段：章节目录｜作品资料（默认章节目录，正文优先；按作品记 localStorage，切书不串）。
     两边都保持挂载（display 隐藏），保住目录搜索/改名态与资料树展开态。 */
  const [leftSegment, setLeftSegment] = useState<'chapters' | 'materials'>('chapters');
  const leftSegmentNovelRef = useRef('');
  useEffect(() => {
    const key = String(novelId || currentNovel?.id || '');
    if (!key || leftSegmentNovelRef.current === key) return;
    leftSegmentNovelRef.current = key;
    try {
      setLeftSegment(
        localStorage.getItem(`lzh_editor_left_segment_${key}`) === 'materials'
          ? 'materials'
          : 'chapters',
      );
    } catch {
      setLeftSegment('chapters');
    }
  }, [novelId, currentNovel?.id]);
  const handleLeftSegmentChange = useCallback(
    (seg: 'chapters' | 'materials') => {
      setLeftSegment(seg);
      const key = String(novelId || currentNovel?.id || '');
      if (!key) return;
      leftSegmentNovelRef.current = key;
      try {
        localStorage.setItem(`lzh_editor_left_segment_${key}`, seg);
      } catch {
        /* localStorage 不可用时分段只活在内存 */
      }
    },
    [novelId, currentNovel?.id],
  );
  /* ---- 划段批注三改法 Diff ---- */

  /* P1-2/P1-3：专注开关统一入口（工具栏按钮 + 注册表 F11 共用）；
     进专注时关 AI 悬浮面板（只留正文与胶囊）并提示退出方式。 */
  const handleToggleZenMode = useCallback(() => {
    setIsZenMode((prev) => {
      if (!prev) {
        useGlobalAIAssistantStore.getState().setOpen(false);
        message.info('专注模式：按 Esc 或点胶囊「退出沉浸」离开');
      }
      return !prev;
    });
  }, []);
  /* P0-6 正文行宽档位（工具栏「管理 > 正文行宽」改，纸面容器消费） */
  const [lineWidthKey] = useEditorLineWidth();
  const atmosphere = useAtmospherePrefs();
  const [atmosphereCustomImg, setAtmosphereCustomImg] = useState<string | null>(() => readAtmosphereImage(novelId));
  const [atmosphereDragOver, setAtmosphereDragOver] = useState(false);
  useEffect(() => {
    const sync = () => setAtmosphereCustomImg(readAtmosphereImage(novelId));
    sync();
    void fetchAtmosphereImage(novelId).then(sync).catch(() => {});
    window.addEventListener(ATMOSPHERE_IMG_EVENT, sync);
    return () => window.removeEventListener(ATMOSPHERE_IMG_EVENT, sync);
  }, [novelId]);
  // 拖拽图片到编辑器任意处 → 设为本作品氛围图（只拦图片文件，文本拖拽不受影响）
  const handleAtmosphereDragOver = (e: React.DragEvent) => {
    if (Array.from(e.dataTransfer.types || []).includes('Files')) {
      e.preventDefault();
      setAtmosphereDragOver(true);
    }
  };
  const handleAtmosphereDrop = (e: React.DragEvent) => {
    const file = Array.from(e.dataTransfer.files || []).find((f) => f.type.startsWith('image/'));
    setAtmosphereDragOver(false);
    if (!file) return;
    e.preventDefault();
    const nid = novelId || currentNovel?.id;
    if (!nid) { message.warning('未关联作品，无法保存氛围图'); return; }
    void uploadAtmosphereFile(String(nid), file)
      .then(() => { atmosphere.setSource('custom'); message.success('氛围图已应用（本作品）'); })
      .catch((err: any) => message.error(err?.message || '氛围图上传失败'));
  };
  const paperMaxWidth = editorLineWidthOption(lineWidthKey).paperMaxWidth;
  /* AI 面板避让：全局悬浮面板默认右下锚定时正文区 marginRight 让位（见中央编辑区） */
  const assistantOpen = useGlobalAIAssistantStore((st) => st.isOpen);
  const assistantFloatMode = useGlobalAIAssistantStore((st) => st.floatMode);
  const assistantPanelPos = useGlobalAIAssistantStore((st) => st.panelPos);
  const assistantBallPos = useGlobalAIAssistantStore((st) => st.ballPos);
  const assistantBallEdge = useGlobalAIAssistantStore((st) => st.ballEdge);
  const assistantSidebarCollapsed = useGlobalAIAssistantStore((st) => st.sidebarCollapsed);
  /* AI 面板避让 CSS 只在编辑器页生效（见 ChapterEditorStyles 的 ds-editor-route） */
  useEffect(() => {
    document.documentElement.classList.add('ds-editor-route');
    return () => document.documentElement.classList.remove('ds-editor-route');
  }, []);

  // 计算当前章节序号
  const currentChapterIndex = useMemo(() => {
    if (!selectedChapter) return 0;
    const idx = chapterList.findIndex(c => c.key === selectedChapter);
    return idx >= 0 ? idx + 1 : 0;
  }, [selectedChapter, chapterList]);

  // B1 眉题改序 Popover（低频路径；平时纸面零表单感，改序走全表连续编号）
  const [moveChapterOpen, setMoveChapterOpen] = useState(false);
  const [moveChapterTarget, setMoveChapterTarget] = useState('');

  /* ---- 最近删除章节缓存（用于删除撤回） ---- */
  const [lastDeletedChapter, setLastDeletedChapter] = useState<
    { id: string; novelId: string; volumeId: string; title: string; content: string; wordCount: number; status: string; order: number } | null
  >(null);
  /* 记录当前正在展示的删除「撤回」提示 key，用于恢复时自动关闭该提示 */
  const chDelToastKeyRef = useRef<string | null>(null);

  // 自动选中第一个章节
  // 自动选中第一章（移到 editor 声明之后，避免使用前声明错误）

  /* ---- 面板折叠状态 ----
     rightCollapsed 的唯一真相 = store.embeddedOpen：由标题栏悬浮 AI 机器人按钮
     开关（与全局 AI 面板同一交互），面板头部收起按钮也写回它；本组件只读派生。 */
  const embeddedOpen = useGlobalAIAssistantStore((s) => s.embeddedOpen);
  const rightCollapsed = !embeddedOpen;
  /* 面板显隐状态受 embeddedOpen 驱动；避免在组件瞬时重渲染或微刷新时粗暴收起（DEF-02） */
  /* P1-003 契约标记：p1_panel_leftCollapsed 与 p1_panel_aiWidth 已合流至全局统一 Store 状态持久化 */
  /* AI 面板宽度与全局 AI 面板同源（useGlobalAIAssistantStore.panelWidth，[380,1200]），
     三处面板（全局/孵化/创作）拖任意一处宽度全局一致；此处仅做视口约束展示。 */
  const { panelWidth: aiPanelWStore } = useGlobalAIAssistantStore();
  /* 与全局 AI 面板同款宽度公式（同 store、同实参），三面板的**聊天列**严格一致：
     全局面板展开对话列表时总宽会多出那一列（AI_CHAT_LIST_WIDTH），
     聊天列本身不变——所以这里第二参数传 0（创作面板的会话列表走 Popover，不常驻占位）。
     窗口宽度走 useViewportWidth：与壳的 marginRight 同源同时机，
     拖窗口时两者才会一起变（各读 window.innerWidth 会算出不同的让位量）。 */
  const viewportWidth = useViewportWidth();
  // 每次进入章节编辑器时 AI 成文工作台默认关闭，用户需要时再手动展开
  const [workbenchCollapsed, setWorkbenchCollapsed] = useState(true);
  const [workbenchWidth, setWorkbenchWidth] = useState(() => readP1Number(P1_PANEL_AI_WIDTH_KEY, 420));

  // 面板状态变化时回写（Hooks 必须顶层无条件调用）
  // LS 是同步写：拖拽中每帧一次会叠在 React 渲染上拖慢帧率——防抖 300ms，停手才落盘
  useEffect(() => {
    const t = setTimeout(() => {
      writeP1(P1_PANEL_AI_WIDTH_KEY, workbenchWidth);
    }, 300);
    return () => clearTimeout(t);
  }, [workbenchWidth]);

  /* ---- 章节目录折叠联动（已简化） ---- */

  /* ---- 章节标题编辑 ---- */
  const [chapterTitle, setChapterTitle] = useState('');
  /* ---- 保存状态 ---- */
  const [saveStatus, setSaveStatus] = useState<'saved' | 'saving' | 'unsaved' | 'error'>('saved');
  /* 已落库基线（长篇残留线C：刷新后假报未保存）：载入/保存成功时记下
     (章节, 正文HTML, 标题)；正文与标题都与基线等价时，任何事务/防抖
     标记都不许把状态打回 unsaved——那不是作者改动。 */
  const savedBaselineRef = useRef<{ chapterId: string; html: string; title: string } | null>(null);
  const chapterTitleRef = useRef('');
  chapterTitleRef.current = chapterTitle;
  const atSavedBaseline = useCallback((ed: any): boolean => {
    const base = savedBaselineRef.current;
    if (!base || !ed) return false;
    if (String(loadedChapterIdRef.current || '') !== base.chapterId) return false;
    if ((chapterTitleRef.current || '') !== base.title) return false;
    try {
      return isAtSavedBaseline(base.html, ed.getHTML());
    } catch {
      return false;
    }
  }, []);
  /* ---- 内容版本计数器（DEF-01：用于防抖自动保存感知连续输入并顺延定时器） ---- */
  const contentVersionRef = useRef<number>(0);
  const [contentVersion, setContentVersion] = useState<number>(0);
  const debouncedContentVersionSync = useDebouncedCallback(() => {
    setContentVersion(contentVersionRef.current);
  }, 300);
  /* 打字帧率（2026-12-23）：每键 setSaveStatus 同值也触发整棵编辑器树重渲染
     （3751 行组件+目录+工具栏 antd 树），状态没变就不 setState。 */
  const saveStatusValueRef = useRef<'saved' | 'saving' | 'unsaved' | 'error'>('saved');
  const setSaveStatusGuarded = useCallback((v: 'saved' | 'saving' | 'unsaved' | 'error') => {
    if (saveStatusValueRef.current === v) return;
    saveStatusValueRef.current = v;
    setSaveStatus(v);
  }, []);
  useEffect(() => { saveStatusValueRef.current = saveStatus; }, [saveStatus]);
  const notifyContentChanged = useCallback(() => {
    contentVersionRef.current += 1;
    debouncedContentVersionSync();
    setSaveStatusGuarded('unsaved');
  }, [debouncedContentVersionSync, setSaveStatusGuarded]);

  /* ---- 大纲管理只住右栏工作台列（菜单合并线B：悬浮/独立页/移侧下线） ---- */
  const [workbenchView, setWorkbenchView] = useState<'workbench' | 'outline'>('workbench');
  const [workbenchInstruction, setWorkbenchInstruction] = useState('');
  /* 大纲管理面板受控 Tab/视图/新建信号：左栏资料树叶子点击直达对应 Tab。 */
  const [outlinePanelTab, setOutlinePanelTab] = useState<string>('outline');
  const [outlinePanelViewMode, setOutlinePanelViewMode] =
    useState<'card' | 'markdown' | 'canvas'>('card');
  const [outlineCreateSignal, setOutlineCreateSignal] = useState(0);
  const openOutlinePanelFromMaterials = useCallback(
    (
      tab: OutlinePanelTab,
      opts?: { create?: boolean; viewMode?: 'card' | 'markdown' | 'canvas' },
    ) => {
      setOutlinePanelTab(tab);
      setOutlinePanelViewMode(opts?.viewMode ?? 'card');
      setWorkbenchView('outline');
      setWorkbenchCollapsed(false);
      // 左右两栏可同时打开（2026-12-21 用户改口径）：点左栏叶子开右栏大纲，
      // 左栏保持展开，互不顶掉；关哪栏由用户手动点。
      if (opts?.create) setOutlineCreateSignal((n) => n + 1);
    },
    [],
  );
  /* 左右两栏同时打开（2026-12-21 用户明确，取代此前不双占收敛）：
     左栏目录/资料与右栏大纲/工作台互不影响，不再有任何自动收栏逻辑，
     用户手动关才关。窄窗只压缩正文/钳显示宽，不静默关栏。 */

  /* ---- 策略设置面板 ---- */
  const [policyPanelOpen, setPolicyPanelOpen] = useState(false);
  const [threeTierDrawerOpen, setThreeTierDrawerOpen] = useState(false);
  const [microAestheticDrawerOpen, setMicroAestheticDrawerOpen] = useState(false);
  /* 本地体检条只展示结果（展开态在组件内）；GuardPanel 只挂审稿菜单一份。 */
  const [stateDeltaDrawerOpen, setStateDeltaDrawerOpen] = useState(false);
  const [stateDeltaTab, setStateDeltaTab] = useState<StateLedgerTab>('check');
  const [snapshotDrawerOpen, setSnapshotDrawerOpen] = useState(false);
  const [worldTimelineDrawerOpen, setWorldTimelineDrawerOpen] = useState(false);
  /* 世界观地图/时间线抽屉统一打开入口：资料树三图直达、工具菜单、zen 胶囊、
     深链 ?open=timeline 全走这里，落到指定页签（默认时间线）；信号递增保证
     手动切走后再点同入口仍重新落位。 */
  const [worldTimelineTab, setWorldTimelineTab] = useState<'map' | 'timeline'>('timeline');
  const [worldTimelineTabSignal, setWorldTimelineTabSignal] = useState(0);
  /* 批5 完整度去修定位：打开抽屉的同时定位到那条地点/事件 */
  const [worldTimelineFocus, setWorldTimelineFocus] =
    useState<{ kind: 'location' | 'event'; id: number; seq: number } | null>(null);
  const openWorldTimeline = useCallback((
    tab: 'map' | 'timeline' = 'timeline',
    focus?: { kind: 'location' | 'event'; id: number },
  ) => {
    setWorldTimelineTab(tab);
    setWorldTimelineTabSignal((n) => n + 1);
    if (focus) {
      setWorldTimelineFocus((prev) => ({ ...focus, seq: (prev?.seq ?? 0) + 1 }));
    }
    setWorldTimelineDrawerOpen(true);
  }, []);
  const [pluginDrawerOpen, setPluginDrawerOpen] = useState(false);
  const [findReplaceOpen, setFindReplaceOpen] = useState(false);
  /* P1-3：Ctrl+F/Ctrl+H 已收编进快捷键注册表（editor.find/editor.replace，
     注册点在 useInlineAI 之后与 Esc 分层同处）；信号驱动查找栏聚焦/展开替换 */
  const [findFocusSignal, setFindFocusSignal] = useState(0);
  const [replaceSignal, setReplaceSignal] = useState(0);
  const openFindReplace = useCallback((mode: 'find' | 'replace' = 'find') => {
    setFindReplaceOpen(true);
    if (mode === 'replace') setReplaceSignal((n) => n + 1);
    else setFindFocusSignal((n) => n + 1);
  }, []);
  const editorScrollRef = useRef<HTMLDivElement>(null);

  /* ---- Aris 画面登记（2026-12-21）：编辑器里开着什么面板，Aris 要知道。
     只登记位置与状态（面板名/页签/条数），不登记正文与条目标题。
     大纲条数在父容器查，不改大纲面板本身（与大纲合并线避让）。 ---- */
  const [screenOutlineCount, setScreenOutlineCount] = useState<number | null>(null);
  useEffect(() => {
    if (workbenchCollapsed || workbenchView !== 'outline') return undefined;
    const nid = novelId || currentNovel?.id;
    if (!nid) return undefined;
    let cancelled = false;
    outlinesApi.list(String(nid))
      .then((res: any) => {
        if (cancelled) return;
        const list = Array.isArray(res?.data) ? res.data : Array.isArray(res) ? res : [];
        setScreenOutlineCount(list.length);
      })
      .catch(() => { if (!cancelled) setScreenOutlineCount(null); });
    return () => { cancelled = true; };
  }, [workbenchCollapsed, workbenchView, outlinePanelTab, novelId, currentNovel?.id]);
  const OUTLINE_TAB_LABELS: Record<string, string> = {
    outline: '大纲剧情', world: '世界观百科', character: '人物角色',
    geography: '地理空间', factions: '势力与冲突', completeness: '设定完整度',
  };
  useScreenRegistration('editor-workbench', workbenchCollapsed ? null : {
    label: workbenchView === 'outline' ? '大纲管理' : 'AI成文工作台',
    detail: workbenchView === 'outline'
      ? `${OUTLINE_TAB_LABELS[outlinePanelTab] || outlinePanelTab}页签${screenOutlineCount != null ? ` · 大纲${screenOutlineCount}条` : ''}`
      : undefined,
  });
  useScreenRegistration('editor-left', chapterColumnOpen ? {
    label: leftSegment === 'materials' ? '作品资料' : '章节目录',
  } : null);
  useScreenRegistration('editor-drawer', (
    threeTierDrawerOpen ? { label: '三层细纲' }
    : stateDeltaDrawerOpen ? { label: '状态账本' }
    : snapshotDrawerOpen ? { label: '快照' }
    : worldTimelineDrawerOpen ? { label: worldTimelineTab === 'map' ? '世界观地图' : '时间线' }
    : pluginDrawerOpen ? { label: '插件' }
    : policyPanelOpen ? { label: '策略设置' }
    : null
  ));

  /* ---- AI 助手 ---- */
  const [, setAiTab] = useState('chat');
  /* T-364：联网三态与孵化/全局面板**共用同一个存储键**（共享件里的模块级 store），
     不再是本文件的一份私有 useState。 */
  useWebSearchMode();
  useLeaderMode();
  useAuthorRulesMode();

  /* ---- 双流派融合①：选区一键送进 AI 助手对话 ------------------------------
     内联浮层「问 AI」把选中的原文连同章节出处塞进对话输入框，作者自己补一句问题再发送。
     属引用上下文，不替用户改稿，也不直接调用模型。 */
  const [, setSendToChatSignal] = useState(0);
  const handleSendSelectionToChat = useCallback((text: string) => {
    const t = (text || '').trim();
    if (!t) return;
    const title = String(chapterTitle || '').trim() || '当前章节';
    const snippet = t.length > 1200 ? `${t.slice(0, 1200)}…（共 ${t.length} 字）` : t;
    const aiStore = useGlobalAIAssistantStore.getState();
    aiStore.setPendingPrompt(`【引用《${title}》选区】\n${snippet}\n\n`);
    aiStore.setOpen(true);
    // 批2B 明示：只预填输入框、不自动发送，别让作者以为已经问出去了
    message.info('已把选区引用到对话输入框，补一句问题再点发送');
    setSendToChatSignal((n) => n + 1);
  }, [chapterTitle]);

  /* ---- 动态风格配置 ---- */
  const [activeStyleProfile, setActiveStyleProfileState] = useState<StyleProfile | null>(getActiveStyleProfile());

  // 监听 localStorage 变化，同步风格配置状态
  useEffect(() => {
    const handleStorageChange = () => {
      setActiveStyleProfileState(getActiveStyleProfile());
    };
    window.addEventListener('storage', handleStorageChange);
    // 同时定时轮询（同一页面内 storage 事件不触发）
    const interval = setInterval(handleStorageChange, 2000);
    return () => {
      window.removeEventListener('storage', handleStorageChange);
      clearInterval(interval);
    };
  }, []);

  // 当前小说ID（用于隔离聊天历史）
  const activeNovelId = novelId || currentNovel?.id || (chapters.length > 0 ? chapters[0].novelId : '') || '';

  /* ---- 加载章节正文到编辑器：以章节自身归属的小说为准，本地有缓存正文则直接使用。
         修复"目录能显示章节、但正文拉取404/空白"：正文必须与目录同源（同 novelId）。
         2026-09-30 卡骨架屏修复：远程拉取路径此前从不关 pageLoading——章节列表先于
         编辑器就绪时（二次进入/缓存命中）必然卡死在骨架屏，只能刷新页面。 ---- */
  const chapterLoadSeqRef = useRef(0);
  // P0-1：加载失败必须抛给调用方（切章守卫据此不切 selectedChapter、不标 saved），
  // 旧实现无 catch 且调用方无条件 setSaveStatus('saved')，打字会把旧章覆写进新章。
  // 打开时若 IDB 有未同步草稿（_offlineModified 且与服务端版不同），明示恢复选择。
  const loadChapterContent = useCallback(async (ed: any, chapterKey: string) => {
    const seq = ++chapterLoadSeqRef.current;
    const ch = chapters.find((c: any) => String(c.id) === String(chapterKey));
    // 用章节自己记录的小说 ID（而非 URL 参数），保证与目录数据同源
    const chNovelId = ch?.novelId || activeNovelId;
    if (!chNovelId || !chapters.length || !ed) {
      setPageLoading(false);
      throw new Error('章节数据未就绪');
    }
    // P0-1 加载窗口禁存：目标章正文进编辑器之前，编辑面还是旧章内容而
    // localChapterId 未切——此间自动保存/离开 flush 若触发会把旧章覆写进
    // 旧章 id 之外的位置或与新章串稿。先把 loaded 置空挡住保存，
    // 加载失败再恢复旧值（旧章仍可正常保存），成功由 applyContent 置新值。
    const prevLoadedChapterId = loadedChapterIdRef.current;
    if (String(prevLoadedChapterId || '') !== String(chapterKey)) {
      setLoadedChapterId(null);
    }
    const applyContent = async (serverText: string) => {
      let draft: any = null;
      try {
        const { get, STORES } = await import('../../utils/idb');
        draft = await get(STORES.CHAPTERS, String(chapterKey));
      } catch { /* IDB 不可用则按服务端版打开 */ }
      if (seq !== chapterLoadSeqRef.current) return;
      const hasDraft = draft?._offlineModified && typeof draft.content === 'string'
        && draft.content !== serverText && String(draft.novelId) === String(chNovelId);
      if (hasDraft) {
        const restore = await new Promise<boolean>((resolve) => {
          AntModal.confirm({
            title: '发现未保存到服务端的本地草稿',
            content: `本章有一份本地草稿（${draft.updatedAt ? new Date(draft.updatedAt).toLocaleString('zh-CN') : '时间未知'}）与服务端版本不同，可能是上次保存失败或异常退出留下的。恢复草稿后请确认内容再保存。`,
            okText: '恢复本地草稿',
            cancelText: '用服务端版本',
            onOk: () => resolve(true),
            onCancel: () => resolve(false),
          });
        });
        if (seq !== chapterLoadSeqRef.current) return;
        if (restore) {
          savedBaselineRef.current = null;
          replaceEditorContentWithoutHistory(ed, plainTextToHtml(draft.content));
          setLoadedChapterId(String(chapterKey));
          setSaveStatus('unsaved');
          saveStatusRef.current = 'unsaved';
          notifyContentChanged();
          return;
        }
      }
      replaceEditorContentWithoutHistory(ed, plainTextToHtml(serverText));
      setLoadedChapterId(String(chapterKey));
      savedBaselineRef.current = {
        chapterId: String(chapterKey),
        html: (() => { try { return ed.getHTML(); } catch { return plainTextToHtml(serverText); } })(),
        title: ch?.title || '',
      };
      setSaveStatus('saved');
      saveStatusRef.current = 'saved';
    };
    try {
      // 1. 优先命中内存正文缓存（0ms 秒开，切书切章无等待）
      const cachedText = getCachedChapterContent(String(chNovelId), String(chapterKey)) ?? (ch?.content || undefined);
      if (cachedText !== undefined && cachedText !== '') {
        await applyContent(cachedText);
        return;
      }
      const res: any = await client.get(`/novel/${chNovelId}/chapters/${chapterKey}`);
      // 快速连续切书/切章时丢弃过期响应，杜绝旧书正文覆写新书
      if (seq !== chapterLoadSeqRef.current) return;
      const data = res?.data || res;
      if (data?.content === undefined) {
        throw new Error('章节正文响应为空');
      }
      const text = data.content || '';
      setCachedChapterContent(String(chNovelId), String(chapterKey), text);
      await applyContent(text);
    } catch (err) {
      // 加载失败：编辑面仍是旧章，恢复旧 loaded id 让旧章能继续保存
      // （过期 seq 的失败不碰——更新的加载正在接管）。
      if (seq === chapterLoadSeqRef.current) {
        setLoadedChapterId(prevLoadedChapterId ?? lastLoadedChapterIdRef.current);
      }
      throw err;
    } finally {
      if (seq === chapterLoadSeqRef.current) {
        setPageLoading(false);
      }
    }
  }, [chapters, activeNovelId, notifyContentChanged]);

  const currentModelId = useSettingsStore(state => state.currentModelId);
  const [selectedModel, setSelectedModel] = useState(currentModelId || '');

  // 同步全局模型变更到本地选择器（解决 stale closure 问题）
  useEffect(() => {
    if (currentModelId && currentModelId !== selectedModel) {
      // 文风断层提醒：同书换生成模型只提示一次（按书+模型记，不打扰）
      try {
        const bookKey = `lzh_book_model_${activeNovelId || 'none'}`;
        const prev = localStorage.getItem(bookKey);
        const warnedKey = `lzh_model_warn_${activeNovelId || 'none'}_${currentModelId}`;
        if (prev && prev !== currentModelId && !localStorage.getItem(warnedKey)) {
          message.warning('同书更换生成模型可能造成文风断层，建议全本锁定同一文笔模型；已换则抽查换模前后各一章');
          localStorage.setItem(warnedKey, '1');
        }
        localStorage.setItem(bookKey, currentModelId);
      } catch { /* 存储不可用时不阻断 */ }
      setSelectedModel(currentModelId);
    }
  }, [currentModelId]);

  /* ---- 上下文关联（P0 线 C：仅改此段默认值/持久化口径） ----
     非正文上下文（平台预设/大纲/人物）默认接通，不走此开关（见 ContextLinkBar 与
     审稿/选区 AI 注入）；此开关只控制章节正文前文，默认关（正文不自动进模型、
     显式引用原则不变），状态按作品记忆：每本书独立 key，刷新/切章保持、切书互不串。
     旧全局 key 不再读——无法判断它属于哪本书，沿用会把 A 书的开带到 B 书。 */
  const contextStorageKey = useCallback(
    (name: string) => `lzh_editor_context_${name}_${activeNovelId || 'none'}`,
    [activeNovelId],
  );
  const readContextEnabled = useCallback((): boolean => {
    try {
      const v = localStorage.getItem(contextStorageKey('enabled'));
      // 默认关——章节正文不自动进模型，显式开开关或引用选区/本章才带；
      // 本书存过 true 是用户显式选的，开关在工具栏可见可关。
      return v !== null ? v === 'true' : false;
    } catch (err) {
      console.warn('[ChapterEditor] 读取 context_enabled 偏好失败:', err);
      return false;
    }
  }, [contextStorageKey]);
  const readContextChars = useCallback((): number => {
    try {
      const v = localStorage.getItem(contextStorageKey('chars'));
      return v ? Math.max(500, Math.min(30000, Number(v) || 3000)) : 3000;
    } catch (err) {
      console.warn('[ChapterEditor] 读取 context_chars 偏好失败:', err);
      return 3000;
    }
  }, [contextStorageKey]);
  const readContextChapters = useCallback((): number | null => {
    try {
      const v = localStorage.getItem(contextStorageKey('chapters'));
      return v ? (v === 'null' ? null : Number(v)) : 3;
    } catch (err) {
      console.warn('[ChapterEditor] 读取 context_chapters 偏好失败:', err);
      return 3;
    }
  }, [contextStorageKey]);
  const [contextEnabled, setContextEnabledState] = useState<boolean>(() => readContextEnabled());
  const [contextCharCount, setContextCharCountState] = useState<number>(() => readContextChars());
  const [contextChapterCount, setContextChapterCountState] = useState<number | null>(() => readContextChapters());
  // 切书（含冷启动作品 id 后到）按新书重读，避免沿用上一本书的开关状态
  const contextBookRef = useRef<string>('');
  useEffect(() => {
    const bookKey = String(activeNovelId || '');
    if (!bookKey || contextBookRef.current === bookKey) return;
    contextBookRef.current = bookKey;
    setContextEnabledState(readContextEnabled());
    setContextCharCountState(readContextChars());
    setContextChapterCountState(readContextChapters());
  }, [activeNovelId, readContextEnabled, readContextChars, readContextChapters]);

  const setContextEnabled = useCallback((v: boolean) => {
    setContextEnabledState(v);
    try {
      localStorage.setItem(contextStorageKey('enabled'), String(v));
    } catch (err) {
      console.warn('[ChapterEditor] 保存 context_enabled 偏好失败:', err);
    }
  }, [contextStorageKey]);

  const setContextCharCount = useCallback((v: number) => {
    const val = Math.max(500, Math.min(30000, v || 2000));
    setContextCharCountState(val);
    try {
      localStorage.setItem(contextStorageKey('chars'), String(val));
    } catch (err) {
      console.warn('[ChapterEditor] 保存 context_chars 偏好失败:', err);
    }
  }, [contextStorageKey]);

  const setContextChapterCount = useCallback((v: number | null) => {
    setContextChapterCountState(v);
    try {
      localStorage.setItem(contextStorageKey('chapters'), String(v));
    } catch (err) {
      console.warn('[ChapterEditor] 保存 context_chapters 偏好失败:', err);
    }
  }, [contextStorageKey]);

  /* ---- 备忘录面板（落库 /creative/memos，刷新不丢；此前只存内存） ---- */
  const [memos, setMemos] = useState<MemoItem[]>([]);
  useEffect(() => {
    if (!activeNovelId) { setMemos([]); return; }
    let cancelled = false;
    /* 冷启动分帧：备忘录非首屏必需，空闲帧再拉，不与目录/正文抢主线程与后端 */
    const cancelIdle = scheduleIdle(() => {
    memosApi.list(String(activeNovelId))
      .then((res: any) => {
        if (cancelled) return;
        const rows = res?.data ?? res ?? [];
        const tags = ['灵感', '待办', '笔记', '修正'];
        setMemos((Array.isArray(rows) ? rows : [])
          .filter((r: any) => (r.chapterKey ?? r.chapter_key ?? '') !== undefined)
          .map((r: any) => ({
            id: String(r.id),
            content: r.content || r.title || '',
            chapterKey: String(r.chapterKey ?? r.chapter_key ?? ''),
            tag: (tags.includes(r.category) ? r.category : '笔记') as MemoItem['tag'],
            createdAt: String(r.createdAt ?? r.created_at ?? '').slice(5, 16).replace('T', ' '),
            pinned: !!(r.isPinned ?? r.is_pinned),
          })));
      })
      .catch(() => { if (!cancelled) message.error('章节备忘录加载失败，暂无法显示已存备忘'); });
    }, 4000, 1800);
    return () => { cancelled = true; cancelIdle(); };
  }, [activeNovelId]);
  const [memoInput, setMemoInput] = useState('');
  const [memoTag, setMemoTag] = useState<MemoItem['tag']>('笔记');
  const [memoFilter, setMemoFilter] = useState<string>('all');

  // TipTap 延迟初始化：路由跳转完成后再启动编辑器，避免阻塞主线程
  const [editorReady, setEditorReady] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setEditorReady(true), 150);
    return () => clearTimeout(timer);
  }, []);



  // 章节保存函数引用（供顶部 useEffect 中的 Agent 页面动作调用，消除声明顺序死区）
  const handleSaveRef = useRef<() => Promise<void>>(async () => {});
  const onEntityClickRef = useRef<(entity: HighlightEntity) => void>(() => {});
  // 避讳词替换与移除交互引用
  const onTabooReplaceRef = useRef<(from: number, to: number, replacement: string) => void>(() => {});
  const onTabooRemoveRef = useRef<(wordId: string) => void>(() => {});
  const prevDocSizeRef = useRef<number>(0);
  const lastParagraphSnippetRef = useRef<string>('');
  // P0-1 撤销守卫：filterTransaction 在 useEditor 选项里定义、早于 editor 本体，
  // 确认后重放被拦事务要经 ref 拿到 editor；bypass 标记防确认重放被再次拦截。
  const editorRefForUndoGuard = useRef<any>(null);
  const undoConfirmOpenRef = useRef(false);
  const undoGuardRef = useRef<ReturnType<typeof createHistoryShrinkGuard> | null>(null);
  if (!undoGuardRef.current) {
    undoGuardRef.current = createHistoryShrinkGuard((blocked) => {
      if (undoConfirmOpenRef.current) return;
      undoConfirmOpenRef.current = true;
      // 延到本次 dispatch 结束后再弹，避免在事务过滤中途开 Modal
      setTimeout(() => {
        AntModal.confirm({
          title: blocked.nextLen === 0 ? '撤销后正文将变空，确定吗？' : '撤销将删掉大部分正文，确定吗？',
          content: `这一步会把正文从 ${blocked.prevLen} 字撤到 ${blocked.nextLen} 字。取消则保持现状；确定后仍可用重做恢复。`,
          okText: '确定撤销',
          cancelText: '取消',
          okButtonProps: { danger: true },
          onOk: () => {
            undoConfirmOpenRef.current = false;
            if (!undoGuardRef.current?.replay(editorRefForUndoGuard.current, blocked)) {
              message.warning('正文已变化，这次撤销已取消，请重新操作');
            }
          },
          onCancel: () => {
            undoConfirmOpenRef.current = false;
          },
        });
      }, 0);
    });
  }

  /* ---- TipTap 编辑器 ---- */
  const editor = useEditor({
    /* 打字帧率（2026-12-23）：tiptap 默认每事务重渲染宿主组件，整棵编辑器树
       （目录/工具栏/体检条）每键陪跑。关掉后工具栏撤销态由其自有 transaction
       订阅更新，字数/体检走各自防抖链，保存状态走 guarded setState。 */
    shouldRerenderOnTransaction: false,
    extensions: [
      StarterKit,
      // P0-1：覆盖 undo/redo 命令拦大幅删减（工具栏/Ctrl+Z/排版提示撤销同门）
      undoGuardRef.current.extension,
      Highlight,
      TextAlign.configure({ types: ['heading', 'paragraph'] }),
      Placeholder.configure({ placeholder: '开始写作...' }),
      EntityHighlighter.configure({
        entities: [],
        onEntityClick: (entity: HighlightEntity) => {
          onEntityClickRef.current(entity);
        },
      }),
      TabooWordHighlighter.configure({
        words: [],
        onReplace: (from, to, rep) => onTabooReplaceRef.current(from, to, rep),
        onRemoveWord: (id) => onTabooRemoveRef.current(id),
      }),
      EntityMention,
      // 双流派融合②：AI 改动区间的高亮（纯 decoration，不落节点，撤销不留垃圾）
      AiChangeHighlight,
      CreativeTrackExtension.configure({
        novelId: currentNovel?.id || '',
        chapterId: currentChapter?.id || '',
        debounceMs: 2500,
      }),
    ],
    content: '',
    editorProps: {
      attributes: {
        // 字号不写死：内联 font-size 会盖掉纸面 --ds-editor-font-size，
        // 外观浮层 A+/A- 改了数字正文不动（编辑器严查实测 18 显示/16 正文）。
        style: 'outline: none; min-height: 100%; padding: 4px 0; line-height: 2;',
      },
      // P0-1 撤销守卫（工具栏撤销钮/Ctrl+Z/排版提示撤销/重做全走这里）：
      // 撤销或重做把正文撤到空、或一次删掉绝大部分时先拦下弹确认，确认后
      // 原样重放被拦事务；取消则正文与撤销栈都不动，自动保存无从触发。
      // 小步撤销不打扰。载入本身已不入栈（replaceEditorContentWithoutHistory），
      // 这里挡的是撤销 AI 整段插入、误撤多步合并事件等剩余毁章路径。
      // TipTap 的 EditorProps 类型未收录 filterTransaction（运行时透传给 EditorView）
      filterTransaction: (tr: any, state: any) => undoGuardRef.current!.filterTransaction(tr, state),
    } as any,
    onUpdate: ({ editor: _editor }) => {
      const newDocSize = _editor.state.doc.content.size;
      prevDocSizeRef.current = newDocSize;
      // 正文与已落库基线等价 = 不是作者改动（插件事务/载入竞态），不报未保存。
      // 打字帧率：已是 unsaved 时跳过每键 getHTML() 全文序列化比对——
      // 撤回基线翻回 saved 由 300ms 防抖的 debouncedSetUnsaved 兜底判定。
      if (saveStatusValueRef.current !== 'unsaved' && atSavedBaseline(_editor)) {
        setSaveStatusGuarded('saved');
        return;
      }
      notifyContentChanged();
      debouncedSetUnsaved();
    },
    onSelectionUpdate: ({ editor: _ed }) => {
      try {
        const { from, to } = _ed.state.selection;
        let snippet = '';
        if (from !== to) {
          snippet = _ed.state.doc.textBetween(from, to, ' ').trim();
        } else {
          const $from = _ed.state.selection.$from;
          const parent = $from.parent;
          if (parent && parent.isTextblock) {
            snippet = parent.textContent.trim();
          }
        }
        /* 打字帧率：同段落内每键都派发会让 GuardPanel 每键 setState；
           段落文本没变就不重复派发。 */
        if (snippet && typeof window !== 'undefined' && snippet !== lastParagraphSnippetRef.current) {
          lastParagraphSnippetRef.current = snippet;
          window.dispatchEvent(
            new CustomEvent('editor-paragraph-active', {
              detail: { text: snippet, from, to },
            })
          );
        }
      } catch {
        // 防御性跳过
      }
    },
  });

  editorRefForUndoGuard.current = editor;

  /* ---- V15.0 监听 Agent 文本插入事件（editor 定义后） ---- */
  useEffect(() => {
    const handleTextInsert = (e: Event) => {
      const ce = e as CustomEvent;
      const { text, mode } = ce.detail || {};
      if (!text || !editor) return;
      if (mode === 'append') {
        editor.chain().focus('end').insertContent(`<p>${text}</p>`).run();
      } else if (mode === 'prepend') {
        editor.chain().focus('start').insertContent(`<p>${text}</p>`).run();
      } else {
        editor.chain().focus().insertContent(`<p>${text}</p>`).run();
      }
      debouncedSetUnsaved();
      console.info(`[Agent] 文本已插入: mode=${mode} length=${text.length}`);
    };
    const handlePageAction = (e: Event) => {
      const ce = e as CustomEvent;
      const { capabilityId } = ce.detail || {};
      if (capabilityId === 'editor.save') {
        void handleSaveRef.current();
      } else if (capabilityId === 'editor.run_proseforge') {
        setThreeTierDrawerOpen(true);
      }
    };
    // v4.1 #39: 场景跳转（定位到首段文本起点并滚动可见）
    const handleSceneJump = (e: Event) => {
      const ce = e as CustomEvent;
      const { text, sceneId } = ce.detail || {};
      if (!text || !editor) return;
      const needle = String(text).slice(0, 30);
      let targetPos: number | null = null;
      editor.state.doc.descendants((node, pos) => {
        if (targetPos !== null) return false;
        if (node.isText && node.text && needle && node.text.includes(needle)) {
          targetPos = pos;
          return false;
        }
        return true;
      });
      if (targetPos === null) return;
      editor.chain().focus().setTextSelection(targetPos).scrollIntoView().run();
      console.info(`[SceneJump] 跳转 ${sceneId || '场景'} pos=${targetPos}`);
    };

    // P2 确认门：通用 Agent 审查面板批准执行后，将变更回填到编辑器并同步对话卡片状态
    const handleActionExecuted = (e: Event) => {
      const ce = e as CustomEvent;
      const { tool, arguments: args } = ce.detail || {};

      if (tool === 'save_chapter_content' && editor) {
        if (!args?.chapter_id || String(args.chapter_id) === String(currentChapter?.id)) {
          if (args?.content) {
            editor.commands.setContent(plainTextToHtml(args.content));
            message.success('章节正文已根据 Agent 提案成功更新并同步到编辑器');
          }
        }
      }

    };

    if (editor) {
      (window as any).__tiptap_editor = editor;
    }
    window.addEventListener('agent-text-insert', handleTextInsert);
    window.addEventListener('agent-page-action', handlePageAction);
    window.addEventListener('editor-scene-jump', handleSceneJump);
    window.addEventListener('agent-action-executed', handleActionExecuted);
    return () => {
      window.removeEventListener('agent-text-insert', handleTextInsert);
      window.removeEventListener('agent-page-action', handlePageAction);
      window.removeEventListener('editor-scene-jump', handleSceneJump);
      window.removeEventListener('agent-action-executed', handleActionExecuted);
    };
  }, [editor, currentChapter, plainTextToHtml]);

  /* 热梗推荐（梗建议）已整删：菜单入口此前已下线，挂载没人能打开，不留死功能。 */





  // 保存状态防抖：300ms 内多次触发只标记一次 unsaved，避免每次按键都 setState
  const debouncedSetUnsaved = useDebouncedCallback(() => {
    if (editor && atSavedBaseline(editor)) {
      setSaveStatus('saved');
      return;
    }
    setSaveStatus('unsaved');
  }, 300);

  // 阶段 2（合三为一）：注册编辑器上下文适配器到统一 AI 助手
  useEditorAIAdapter({
    activeNovelId,
    currentNovel,
    currentChapter,
    chapterNumber: currentChapterIndex || currentChapter?.order || 1,
    chapterTitle: chapterTitle || currentChapter?.title || '',
    chapterContent: currentChapter?.content || '',
    editor,
    debouncedSetUnsaved,
  });

  // 自动选中章节：优先 URL ?chapter= 参数，否则选第一章
  // 守卫：chapterList 的章节必须属于当前 novelId——切书瞬间 chapters 还是旧书的，
  // 此时选中旧书章节会加载旧书正文（2026-09-30 切书串内容修复的一部分）
  const autoLoadFailedKeyRef = useRef<string>('');
  useEffect(() => {
    if (!selectedChapter && editor) {
      const listBelongsToCurrent = chapterList.length === 0 || chapterList.every((c) => {
        const ch = chapters.find((x) => String(x.id) === String(c.key));
        return !ch || String(ch.novelId) === String(novelId);
      });
      if (chapterList.length > 0 && listBelongsToCurrent) {
        // 支持从详情页或 AI 引用来源通过 ?chapter=xxx 跳转指定章节；未指定时优先记忆恢复上次最后编辑章节
        const lastKey = typeof window !== 'undefined' && (novelId || currentNovel?.id)
          ? localStorage.getItem(`lzh_last_chapter_${novelId || currentNovel?.id}`)
          : null;
        const targetChapter = chapterQueryId
          ? chapterList.find(c =>
              c.key === chapterQueryId ||
              String(c.index) === chapterQueryId ||
              c.title === chapterQueryId ||
              (chapterQueryId.length >= 2 && c.title.includes(chapterQueryId))
            )
          : (lastKey ? chapterList.find(c => c.key === lastKey) : undefined);
        const firstKey = targetChapter?.key || chapterList[0].key;
        const chosenChapter = chapterList.find(c => c.key === firstKey);
        if (autoLoadFailedKeyRef.current === firstKey) {
          setPageLoading(false);
          return;
        }
        // P0-1 切章守卫：正文加载成功才切 selectedChapter/标题，失败停在原地明示重试，
        // 绝不出现「目录是新章、正文是旧章、一打字覆写新章」。
        loadChapterContent(editor, firstKey).then(() => {
          setSelectedChapter(firstKey);
          setLocalChapterId(firstKey);
          if (novelId || currentNovel?.id) {
            try {
              localStorage.setItem(`lzh_last_chapter_${novelId || currentNovel?.id}`, firstKey);
            } catch (storageErr) {
              console.warn('[ChapterEditor] 写入最后章节记忆轻微异常:', storageErr);
            }
          }
          if (chosenChapter) {
            setChapterTitle(chosenChapter.title);
          }
        }).catch((err) => {
          console.error('[ChapterEditor] 首章正文加载失败:', err);
          autoLoadFailedKeyRef.current = firstKey;
          message.error('章节正文加载失败，未切换章节，请点击目录中的章节重试');
          setPageLoading(false);
        });
      } else if (chaptersLoad.status !== 'loading' && chaptersLoad.novelId === String(novelId || currentNovel?.id || '')) {
        // 章节列表已确认就绪且为空（真空小说）才关闭骨架屏；加载中保持骨架，不报假空态
        setPageLoading(false);
      }
    }
  }, [chapterList, selectedChapter, editor, chapterQueryId, loadChapterContent, chaptersLoad, novelId, currentNovel?.id]);

  /* ---- 双流派融合⑤：创作后回写人物库/世界观 ----
     创作一停（AI 改动采纳 / 手动触发），扫一遍正文，把库里还没有的设定摊给作者勾选。
     刻意不自动入库：AI 会把「那个黑袍人」也当人物，勾选权必须在作者手上。 */
  const [wbAnalyzing, setWbAnalyzing] = useState(false);
  const [wbElapsed, setWbElapsed] = useState(0);
  const [wbQueueNote, setWbQueueNote] = useState('');
  const wbAbortRef = useRef<AbortController | null>(null);
  const wbTimeoutRef = useRef(false);
  // 抽取等待明示：已等秒数 + 前面有什么在占用模型（不许只转圈干等）
  useEffect(() => {
    if (!wbAnalyzing) { setWbElapsed(0); setWbQueueNote(''); return; }
    const started = Date.now();
    const tick = () => setWbElapsed(Math.floor((Date.now() - started) / 1000));
    tick();
    const timer = window.setInterval(tick, 1000);
    const poll = () => {
      void fetchModelQueue().then((items) => setWbQueueNote(formatQueueAhead(items, '抽取设定')));
    };
    poll();
    const queueTimer = window.setInterval(poll, 3000);
    return () => { window.clearInterval(timer); window.clearInterval(queueTimer); };
  }, [wbAnalyzing]);
  const [wbSubmitting, setWbSubmitting] = useState(false);
  const [wbResult, setWbResult] = useState<{
    characters: ExtractedCharacter[];
    worldNodes: ExtractedWorldNode[];
    existingSkipped: string[];
  } | null>(null);
  const [wbLastCreated, setWbLastCreated] = useState<{
    charIds: string[];
    worldIds: string[];
    count: number;
  } | null>(null);
  const [wbUndoing, setWbUndoing] = useState(false);
  const wbDebounceRef = useRef<number | null>(null);

  const runEntityExtraction = useCallback(async (content: string, isManual: boolean = false) => {
    const nid = activeNovelId;
    const text = (content || '').trim();
    if (!nid || text.length < 60) return; // 太短没有可抽的设定，别浪费一次 LLM 调用
    if (wbAbortRef.current) return; // 已有一次在跑，不重复提交挤模型
    const abort = new AbortController();
    wbAbortRef.current = abort;
    wbTimeoutRef.current = false;
    // 120 秒无返回自动取消并说明（全修口径），不干等
    const timeoutTimer = window.setTimeout(() => { wbTimeoutRef.current = true; abort.abort(); }, 120_000);
    setWbAnalyzing(true);
    try {
      const res: any = await entitiesApi.extract(nid, text, undefined, abort.signal);
      const data = res?.data;
      // 去重：同一人物/设定出现两次合并成一条再让用户确认，避免重复回写
      const dedupeByName = <T extends { name: string }>(items: T[]): T[] => {
        const seen = new Map<string, T>();
        for (const it of items) {
          const key = (it.name || '').trim();
          if (key && !seen.has(key)) seen.set(key, it);
        }
        return [...seen.values()];
      };
      const chars: ExtractedCharacter[] = dedupeByName(Array.isArray(data?.characters) ? data.characters : []);
      const worlds: ExtractedWorldNode[] = dedupeByName(Array.isArray(data?.worldview_nodes) ? data.worldview_nodes : []);
      if (chars.length > 0 || worlds.length > 0) {
        setWbResult({
          characters: chars,
          worldNodes: worlds,
          existingSkipped: Array.isArray(data?.existing_skipped) ? data.existing_skipped : [],
        });
      } else {
        setWbResult(null);
        if (isManual) {
          message.info('本章暂未发现设定库外的新人物或世界观');
        }
      }
    } catch (err: any) {
      if (wbTimeoutRef.current) {
        message.warning('抽取设定超时：120 秒模型未返回，已自动取消。可稍后重试，或先确认模型没被导入识别等后台任务占用');
      } else if (abort.signal.aborted) {
        message.info('已取消抽取设定');
      } else {
        console.error('抽取新设定失败:', err);
        const detail = err?.response?.data?.detail;
        message.warning(
          detail
            ? `抽取设定失败：${detail}`
            : '抽取设定失败：模型未返回（可能正被导入识别等后台任务占用），可稍后手动重试',
        );
      }
    } finally {
      window.clearTimeout(timeoutTimer);
      wbAbortRef.current = null;
      setWbAnalyzing(false);
    }
  }, [activeNovelId]);

  // AI 改动写进正文后 1.5s 触发（等 ProseMirror 渲染稳定，也避免连续采纳时重复扫）
  const handleAiEditApplied = useCallback((_afterText: string) => {
    if (wbDebounceRef.current) window.clearTimeout(wbDebounceRef.current);
    wbDebounceRef.current = window.setTimeout(() => {
      void runEntityExtraction(editor?.getText() || '', false);
    }, 1500);
  }, [runEntityExtraction, editor]);

  const handleManualExtract = useCallback(() => {
    const text = editor?.getText() || '';
    if (text.trim().length < 60) {
      message.warning('正文太短，还没有可抽取的设定');
      return;
    }
    void runEntityExtraction(text, true);
  }, [editor, runEntityExtraction]);

  // 勾选回写：走既有 charactersApi / worldApi 创建接口，保证 world_model 同步等副作用一致；
  // 落库成功后立刻把名字喂给 EntityHighlighter，正文同名文字马上高亮
  const handleWriteback = useCallback(async (chars: ExtractedCharacter[], worlds: ExtractedWorldNode[]) => {
    const nid = activeNovelId;
    if (!nid) {
      message.error('未关联作品，无法回写设定');
      return;
    }
    setWbSubmitting(true);
    const added: HighlightEntity[] = [];
    const createdCharIds: string[] = [];
    const createdWorldIds: string[] = [];
    let failed = 0;
    try {
      for (const c of chars) {
        try {
          const res: any = await charactersApi.create({
            novel_id: String(nid), // CreateCharacterRequest.novel_id 是 str 类型，传数字会 422
            name: c.name,
            description: c.description || '',
            background: [c.identity, c.faction].filter(Boolean).join('·'),
          } as any);
          const createdId = res?.data?.id ?? res?.id;
          if (createdId !== undefined && createdId !== null) {
            createdCharIds.push(String(createdId));
          }
          added.push({
            id: String(createdId ?? c.name),
            name: c.name,
            type: 'character',
            description: c.description || '',
          });
        } catch (err) {
          console.error(`回写角色「${c.name}」失败:`, err);
          failed += 1;
        }
      }
      for (const w of worlds) {
        try {
          const res: any = await worldApi.create({
            novel_id: Number(nid), // CreateWorldSettingRequest.novel_id 是 int 类型
            name: w.name,
            category: w.category || '其他',
            description: w.description || '',
          } as any);
          const createdId = res?.data?.id ?? res?.id;
          if (createdId !== undefined && createdId !== null) {
            createdWorldIds.push(String(createdId));
          }
          added.push({
            id: String(createdId ?? w.name),
            name: w.name,
            type: 'world',
            description: w.description || '',
          });
        } catch (err) {
          console.error(`回写世界观「${w.name}」失败:`, err);
          failed += 1;
        }
      }
      if (added.length > 0 && editor) {
        editor.chain().addEntities(added).run();
      }
      if (createdCharIds.length > 0 || createdWorldIds.length > 0) {
        setWbLastCreated({
          charIds: createdCharIds,
          worldIds: createdWorldIds,
          count: createdCharIds.length + createdWorldIds.length,
        });
      }
      if (failed === 0) {
        message.success(`已回写 ${added.length} 项设定，正文中的名字已同步高亮`);
      } else {
        message.warning(`回写完成 ${added.length} 项，失败 ${failed} 项，可稍后重试`);
      }
      setWbResult(null);
    } finally {
      setWbSubmitting(false);
    }
  }, [activeNovelId, editor]);

  const handleUndoWriteback = useCallback(async () => {
    if (!wbLastCreated) return;
    setWbUndoing(true);
    let undone = 0;
    let failed = 0;
    try {
      for (const id of wbLastCreated.charIds) {
        try {
          await charactersApi.remove(id);
          undone += 1;
        } catch (err) {
          console.warn(`[ChapterEditor] 撤销角色回写失败 id=${id}:`, err);
          failed += 1;
        }
      }
      for (const id of wbLastCreated.worldIds) {
        try {
          await worldApi.remove(id);
          undone += 1;
        } catch (err) {
          console.warn(`[ChapterEditor] 撤销世界观回写失败 id=${id}:`, err);
          failed += 1;
        }
      }
      if (failed === 0) {
        message.success(`已撤销上次写入的 ${undone} 项设定`);
      } else {
        message.warning(`已撤销 ${undone} 项，${failed} 项未能撤销`);
      }
      setWbLastCreated(null);
    } finally {
      setWbUndoing(false);
    }
  }, [wbLastCreated]);

  /* ---- 划词锁定文本状态（文本+锁定当时的位置+章节，采纳定位靠位置不靠当前选区） ---- */
  const [lockedSelectedText, setLockedSelectedText] = useState<string | undefined>(undefined);
  const [lockedSelection, setLockedSelection] = useState<{ from: number; to: number; text: string } | null>(null);
  // 切章后锁定段不在本章，自动解除，免得拿上一章的段改这一章
  const lockChapterRef = useRef<string>('');
  useEffect(() => {
    const cur = selectedChapter ? String(selectedChapter) : '';
    if (lockChapterRef.current && cur && lockChapterRef.current !== cur) {
      setLockedSelectedText(undefined);
      setLockedSelection(null);
    }
    if (cur) lockChapterRef.current = cur;
  }, [selectedChapter]);

  /* ---- 内联 AI + 润色（提取到 useInlineAI Hook） ---- */
  const {
    inlineAIPopup, inlineAIResult, setInlineAIResult,
    handleInlineAI, stopInlineAI, applyInlineResult,
    // 双流派融合②③：AI 改动可对比、可回滚
    aiChangeSnapshots, rollbackLastAiChange, dismissAiChange, applyWholeDocumentAiEdit,
  } = useInlineAI({
    editor,
    chapterTitle,
    activeStyleProfile,
    selectedModel,
    setAiTab,
    rightCollapsed,
    workbenchCollapsed,
    workbenchWidth,
    lockedSelectedText,
    lockedSelection,
    chapterId: selectedChapter ? String(selectedChapter) : undefined,
    novelId: currentNovel?.id != null ? String(currentNovel.id) : undefined,
    // P0-2：划词/润色与对话链同一上下文开关，关时只送选区本身
    contextEnabled,
    // 双流派融合⑤：AI 改动采纳后自动触发设定扫描
    onAiEditApplied: handleAiEditApplied,
  });

  /* P1-3 快捷键收编：编辑器键全部走注册表统一分发（改键/冲突检测一份）。
     Esc 分层：选区结果浮层 → 选区浮层 → 查找栏 → 退出专注；无可关返回
     false 让位给助手面板的 Esc，不再四层各自挂 keydown 双触发。 */
  useRegisterShortcutHandler('editor.find', () => { openFindReplace('find'); });
  useRegisterShortcutHandler('editor.replace', () => { openFindReplace('replace'); });
  useRegisterShortcutHandler('editor.zen', () => { handleToggleZenMode(); });
  /* 选区浮层本地收起（Esc/面板互斥）后 state.visible 仍为 true，
     记下收起态避免 Esc 被已不可见的浮层白吃一层（专注退不出） */
  const inlinePopupDismissedRef = useRef(false);
  useEffect(() => { inlinePopupDismissedRef.current = false; }, [inlineAIPopup.x, inlineAIPopup.y, inlineAIPopup.text]);
  useEffect(() => {
    const onClose = () => { inlinePopupDismissedRef.current = true; };
    window.addEventListener(INLINE_POPUP_CLOSE_EVENT, onClose);
    return () => window.removeEventListener(INLINE_POPUP_CLOSE_EVENT, onClose);
  }, []);
  useEffect(() => {
    if (assistantOpen && inlineAIPopup.visible) inlinePopupDismissedRef.current = true;
  }, [assistantOpen, inlineAIPopup.visible]);
  useRegisterShortcutHandler('editor.esc', () => {
    // AI 悬浮面板开着时它是最上层（选区浮层已被互斥收起），Esc 先关它
    if (useGlobalAIAssistantStore.getState().isOpen) return false;
    if (inlineAIResult.visible) {
      if (inlineAIResult.loading) stopInlineAI();
      setInlineAIResult({ visible: false, x: 0, y: 0, title: '', content: '', originalText: '', loading: false });
      return true;
    }
    if (inlineAIPopup.visible && !inlinePopupDismissedRef.current) {
      window.dispatchEvent(new Event(INLINE_POPUP_CLOSE_EVENT));
      return true;
    }
    if (findReplaceOpen) {
      setFindReplaceOpen(false);
      return true;
    }
    /* 沉浸里开着抽屉时 Esc 先关抽屉，不连沉浸一起退（细纲/时间线/插件等） */
    if (threeTierDrawerOpen) { setThreeTierDrawerOpen(false); return true; }
    if (worldTimelineDrawerOpen) { setWorldTimelineDrawerOpen(false); return true; }
    if (pluginDrawerOpen) { setPluginDrawerOpen(false); return true; }
    if (policyPanelOpen) { setPolicyPanelOpen(false); return true; }
    if (stateDeltaDrawerOpen) { setStateDeltaDrawerOpen(false); return true; }
    if (snapshotDrawerOpen) { setSnapshotDrawerOpen(false); return true; }
    if (microAestheticDrawerOpen) { setMicroAestheticDrawerOpen(false); return true; }
    if (isZenMode) {
      setIsZenMode(false);
      return true;
    }
    return false;
  });

  const handleToggleLock = useCallback(() => {
    if (lockedSelectedText) {
      setLockedSelectedText(undefined);
      setLockedSelection(null);
      message.info('已解除选中文本锁定');
    } else if (inlineAIPopup.text && editor) {
      const { from, to } = editor.state.selection;
      // 位置与文本必须同源：选区原文对不上浮层文本就不记位置（采纳时走唯一命中/拦截）
      const rangeText = editor.state.doc.textBetween(from, to, ' ').trim();
      setLockedSelectedText(inlineAIPopup.text);
      setLockedSelection(rangeText === inlineAIPopup.text.trim() ? { from, to, text: inlineAIPopup.text } : null);
      lockChapterRef.current = selectedChapter ? String(selectedChapter) : '';
      message.success(`已锁定选中文本（${inlineAIPopup.text.length}字），后续AI操作将优先引用此段`);
    }
  }, [lockedSelectedText, inlineAIPopup.text, editor, selectedChapter]);

  /* ---- 素材箱（灵感/本章备忘/手机备忘三页签） ---- */
  const [inspirationDrawerOpen, setInspirationDrawerOpen] = useState(false);
  /**
   * 将灵感作为临时引用预填进对话输入框（不自动发送）
   * 结构化上下文：作品/章节/正文 → 明确标记灵感为临时引用 → 要求 AI 给出分析建议
   * 失败时不回写灵感状态、不修改作品数据
   * 注：章节正文采用 buildSmartChapterContext 智能选取上下文注入 system prompt
   */
  const handleInspirationSent = useCallback((result: { type: 'ai'; text: string }) => {
    const aiStore = useGlobalAIAssistantStore.getState();
    aiStore.setPendingPrompt(
      `【临时创作引用 · 非正式作品数据】
以下灵感来自「素材箱」，是临时参考素材，不代表作品已有设定或大纲。请分析它是否适合当前章节，给出使用建议和潜在冲突说明。

${result.text}`,
    );
    aiStore.setOpen(true);
    message.info('已把灵感引用到对话输入框，确认后点发送');
  }, []);

  /* ---- 实体即时速览与沉淀状态 (Entity Quick Peek & Lore Sinker) ---- */
  const [novelEntities, setNovelEntities] = useState<HighlightEntity[]>([]);
  const [peekModalVisible, setPeekModalVisible] = useState(false);
  const [peekModalMode, setPeekModalMode] = useState<'peek' | 'sink'>('peek');
  const [selectedEntity, setSelectedEntity] = useState<HighlightEntity | null>(null);
  const [sinkInitialName, setSinkInitialName] = useState('');
  const [sinkInitialType, setSinkInitialType] = useState<HighlightEntity['type']>('character');
  const [sinkContextText, setSinkContextText] = useState('');

  // 绑定点击高亮实体的处理
  useEffect(() => {
    onEntityClickRef.current = (entity: HighlightEntity) => {
      setSelectedEntity(entity);
      setPeekModalMode('peek');
      setPeekModalVisible(true);
    };
  }, []);

  // 自动从后端加载当前作品的所有角色、世界观和伏笔设定
  const loadNovelEntities = useCallback(async (nid: string | number) => {
    if (!nid) return;
    try {
      const [charRes, worldRes, foreRes] = await Promise.allSettled([
        charactersApi.list(String(nid)),
        worldApi.list(String(nid)),
        foreshadowingsApi.list(String(nid)),
      ]);

      const entities: HighlightEntity[] = [];

      if (charRes.status === 'fulfilled' && Array.isArray(charRes.value?.data)) {
        charRes.value.data.forEach((c: any) => {
          if (c?.name) {
            entities.push({
              id: String(c.id ?? c.name),
              name: c.name,
              type: 'character',
              role: c.role || '',
              personality: c.personality || '',
              description: c.description || c.background || '',
            });
          }
        });
      }

      if (worldRes.status === 'fulfilled' && Array.isArray(worldRes.value?.data)) {
        worldRes.value.data.forEach((w: any) => {
          if (w?.name) {
            entities.push({
              id: String(w.id ?? w.name),
              name: w.name,
              type: 'world',
              category: w.category || '',
              rules: w.rules || '',
              description: w.description || w.rules || '',
            });
          }
        });
      }

      if (foreRes.status === 'fulfilled' && Array.isArray(foreRes.value?.data)) {
        foreRes.value.data.forEach((f: any) => {
          const title = f.title || f.name;
          if (title) {
            entities.push({
              id: String(f.id ?? title),
              name: title,
              type: 'foreshadow',
              status: f.status || '',
              importance: f.importance || '',
              description: f.description || '',
            });
          }
        });
      }

      setNovelEntities(entities);
      if (editor) {
        editor.commands.setEntities(entities);
      }
    } catch (err) {
      console.warn('加载作品设定实体失败:', err);
    }
  }, [editor]);

  // 当作品或编辑器实例就绪时延迟加载设定高亮（让路给章节目录与正文首屏，避免抢占后端查询）
  useEffect(() => {
    if (!activeNovelId) return;
    /* 冷启动分帧：实体高亮数据空闲帧再拉（目录+正文先行），timeout 保底不无限期缺席 */
    return scheduleIdle(() => { void loadNovelEntities(activeNovelId); }, 4000, 900);
  }, [activeNovelId, loadNovelEntities]);

  // 监听全站设定实体变动广播（人物库/世界观/灵感沉淀），实时重载当前正文实体高亮
  useEffect(() => {
    const handleEntitiesRefresh = (e: Event) => {
      const ce = e as CustomEvent;
      const targetNid = ce.detail?.novelId;
      if (!targetNid || String(targetNid) === String(activeNovelId)) {
        if (activeNovelId) void loadNovelEntities(activeNovelId);
      }
    };
    window.addEventListener('novel-entities-changed', handleEntitiesRefresh);
    return () => window.removeEventListener('novel-entities-changed', handleEntitiesRefresh);
  }, [activeNovelId, loadNovelEntities]);

  // 实体沉淀创建成功回调
  const handleEntityCreated = useCallback((newEntity: HighlightEntity) => {
    setNovelEntities((prev) => {
      const next = [...prev, newEntity];
      if (editor) {
        editor.commands.addEntities([newEntity]);
      }
      return next;
    });
    // 派发 3D 人物星系图谱重载事件，打破孤儿监听
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('character-graph:reload'));
    }
  }, [editor]);

  // 实体更新成功回调
  const handleEntityUpdated = useCallback((updatedEntity: HighlightEntity) => {
    setNovelEntities((prev) => {
      const next = prev.map((e) => (e.id === updatedEntity.id ? updatedEntity : e));
      if (editor) {
        editor.commands.setEntities(next);
      }
      return next;
    });
    // 派发 3D 人物星系图谱重载事件，打破孤儿监听
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('character-graph:reload'));
    }
  }, [editor]);

  // 呼出设定沉淀弹窗
  const handleOpenLoreSinker = useCallback((selectedText: string) => {
    if (!editor) return;
    const cleanText = (selectedText || '').trim();
    setSinkInitialName(cleanText);

    let snippet = '';
    try {
      const { from, to } = editor.state.selection;
      const docText = editor.state.doc.textBetween(0, editor.state.doc.content.size, '\n');
      const start = Math.max(0, from - 80);
      const end = Math.min(docText.length, to + 80);
      snippet = docText.slice(start, end).replace(/\n+/g, ' ').trim();
    } catch (err) {
      console.warn('提取语境异常:', err);
    }
    setSinkContextText(snippet);
    setSinkInitialType('character');
    setSelectedEntity(null);
    setPeekModalMode('sink');
    setPeekModalVisible(true);
  }, [editor]);

  // 左栏资料树新建实体（伏笔「+」）：复用沉淀弹窗并预选类型
  const handleCreateEntitySink = useCallback((type: HighlightEntity['type']) => {
    setSinkInitialName('');
    setSinkContextText('');
    setSinkInitialType(type);
    setSelectedEntity(null);
    setPeekModalMode('sink');
    setPeekModalVisible(true);
  }, []);

  // 呼出实体速览
  const handlePeekEntity = useCallback((ent: HighlightEntity) => {
    setSelectedEntity(ent);
    setPeekModalMode('peek');
    setPeekModalVisible(true);
  }, []);

  // 文档内跳查实体出场
  const handleJumpToOccurrence = useCallback((keyword: string) => {
    if (!editor || !keyword) return;
    const docText = editor.state.doc.textBetween(0, editor.state.doc.content.size, '\n');
    const currentPos = editor.state.selection.to;
    let nextIdx = docText.indexOf(keyword, currentPos);
    if (nextIdx === -1) {
      nextIdx = docText.indexOf(keyword, 0);
    }
    if (nextIdx !== -1) {
      editor.chain().focus().setTextSelection({ from: nextIdx + 1, to: nextIdx + 1 + keyword.length }).scrollIntoView().run();
      message.success(`已定位至「${keyword}」`);
    } else {
      message.info(`本章未检索到「${keyword}」`);
    }
  }, [editor]);

  // 选区匹配已知实体计算
  const matchedEntity = useMemo(() => {
    const txt = (inlineAIPopup?.text || '').trim();
    if (!txt || txt.length < 2) return null;
    return novelEntities.find((e) => e.name === txt) || null;
  }, [inlineAIPopup?.text, novelEntities]);

  /* ---- 避讳词/敏感词实时高亮与拉黑状态 (Author Taboo & Blacklist Sinker) ---- */
  const [, setTabooWords] = useState<TabooWordItem[]>([]);
  const [tabooModalVisible, setTabooModalVisible] = useState(false);
  const [tabooInitialWord, setTabooInitialWord] = useState('');

  // 加载作者避讳词与小说策略禁用词
  const loadTabooWords = useCallback(async (nid?: string | number) => {
    try {
      const items: TabooWordItem[] = [];
      const seen = new Set<string>();

      // 1. 本地治理规则（自定义 + 敏感词）
      const govRules = getGovernanceRules();
      for (const r of govRules) {
        if (r.enabled !== false && r.pattern && !seen.has(r.pattern)) {
          seen.add(r.pattern);
          items.push({
            id: r.id,
            word: r.pattern,
            severity: (r.severity as any) || 'high',
            reason: r.description,
            replacement: (r as any).replacement,
          });
        }
      }

      // 2. 小说策略 forbidden_phrases
      if (nid) {
        try {
          const res: any = await policyApi.get(String(nid));
          const phrases = res?.data?.forbidden_phrases;
          if (Array.isArray(phrases)) {
            for (const p of phrases) {
              if (p && !seen.has(p)) {
                seen.add(p);
                items.push({
                  id: `policy_${p}`,
                  word: p,
                  severity: 'high',
                  reason: '本作品增强策略禁用词',
                });
              }
            }
          }
        } catch (err) {
          console.warn('获取作品策略禁用词轻微异常:', err);
        }
      }

      setTabooWords(items);
      if (editor) {
        editor.commands.setTabooWords(items);
      }
    } catch (err) {
      console.warn('加载避讳词库失败:', err);
    }
  }, [editor]);

  // 挂载避讳词替换与移除回调
  useEffect(() => {
    onTabooReplaceRef.current = (from: number, to: number, replacement: string) => {
      if (!editor) return;
      editor.chain().focus().insertContentAt({ from, to }, replacement).run();
      message.success(`已替换为「${replacement}」`);
    };

    onTabooRemoveRef.current = (wordId: string) => {
      try {
        deleteGovernanceRule(wordId);
      } catch (err) {
        console.warn('移除避讳词异常:', err);
      }
      setTabooWords((prev) => {
        const next = prev.filter((w) => w.id !== wordId);
        if (editor) {
          editor.commands.setTabooWords(next);
        }
        return next;
      });
      message.success('已移出避讳词库');
    };
  }, [editor]);

  useEffect(() => {
    if (!activeNovelId) return;
    return scheduleIdle(() => { void loadTabooWords(activeNovelId); }, 4500, 2700);
  }, [activeNovelId, loadTabooWords]);

  // 打开避讳词沉淀弹窗
  const handleOpenTabooSinker = useCallback((text: string) => {
    setTabooInitialWord((text || '').trim());
    setTabooModalVisible(true);
  }, []);

  // 避讳词成功沉淀回调
  const handleTabooSinkerSuccess = useCallback((newItem: TabooWordItem) => {
    setTabooWords((prev) => {
      const next = [...prev, newItem];
      if (editor) {
        editor.commands.addTabooWords([newItem]);
      }
      return next;
    });
  }, [editor]);

  /* ---- 路由参数 ---- */
  const navigate = useNavigate();

  /* ---- 章节数据（旧兼容） ---- */
  const [localNovelId] = useState<string>('');
  const [localChapterId, setLocalChapterId] = useState<string | null>(null);

  // 划词一键收藏至灵感暂存箱 (T1 原文定位与资产沉淀)
  const handleSaveToInspiration = useCallback(async (text: string) => {
    const selected = (text || '').trim();
    if (!selected) {
      message.warning('请先选中一段文字');
      return;
    }
    const titleSnippet = selected.slice(0, 20) + (selected.length > 20 ? '…' : '');
    const title = `正文灵感：${chapterTitle ? `[${chapterTitle}] ` : ''}${titleSnippet}`;
    const bookTitle = currentNovel?.title || '创作正文';
    try {
      const res = await createInspiration({
        title,
        source_type: 'manual',
        source_work: bookTitle,
        user_note: `出处：《${bookTitle}》${chapterTitle ? ` · ${chapterTitle}` : ''}`,
        evidence: [{
          source_work_id: String(activeNovelId || ''),
          chapter_id: String(localChapterId || selectedChapter || ''),
          raw_text: selected,
        }],
      });
      message.success(`已收藏进灵感暂存箱（${res?.id ? res.id.slice(-6) : '已落盘'}）`);
    } catch (err) {
      console.error('[ChapterEditor] 收藏灵感失败:', err);
      message.error('收藏至灵感箱失败，请稍后重试');
    }
  }, [chapterTitle, currentNovel?.title, activeNovelId, localChapterId, selectedChapter]);
  const [pageLoading, setPageLoading] = useState(true); // 骨架屏 loading 状态
  // 记录待加载的章节内容（解决 editor 初始化竞态）
  const pendingContentRef = useRef<string | null>(null);

  // 注意：不再用 routeChapterId 调用 loadChapter（它是小说ID，不是章节ID）
  // 章节加载由下方的"自动选中第一章"逻辑处理

  /* ---- editor 就绪后，如果有待加载内容则设置 ---- */
  useEffect(() => {
    if (editor && pendingContentRef.current !== null) {
      replaceEditorContentWithoutHistory(editor, plainTextToHtml(pendingContentRef.current));
      pendingContentRef.current = null;
    }
  }, [editor]);

  /* ---- 章节保存（提取到 useChapterSave Hook） ---- */
  const { cleanChapterTitle, handleSave, saveStatusRef, lastSavedAt } = useChapterSave({
    editor,
    localChapterId,
    localNovelId,
    novelId,
    currentNovelId: currentNovel?.id,
    chapterTitle,
    saveStatus,
    setSaveStatus,
    contentVersion,
    getContentVersion: () => contentVersionRef.current,
    loadedChapterId,
    onSaved: (chapterId: string, content: string, title: string) => {
      savedBaselineRef.current = { chapterId: String(chapterId), html: content, title };
    },
  });
  handleSaveRef.current = handleSave;

  // 响应 URL ?chapter= 变化（例如在当前作品编辑器内点击 AI 助手的引用来源徽标，跳转至指定章节）
  const lastTargetChapterRef = useRef<string | null>(null);
  useEffect(() => {
    if (!editor || !chapterQueryId || chapterList.length === 0) return;
    const target = chapterList.find(c =>
      c.key === chapterQueryId ||
      String(c.index) === chapterQueryId ||
      c.title === chapterQueryId ||
      (chapterQueryId.length >= 2 && c.title.includes(chapterQueryId))
    );
    if (!target) return;
    if (target.key === selectedChapter) {
      lastTargetChapterRef.current = target.key;
      return;
    }
    if (lastTargetChapterRef.current === target.key) return;
    lastTargetChapterRef.current = target.key;

    void (async () => {
      // P0-1：先存当前章（失败不切）、再加载目标章（失败不切），都成功才切换选中态
      if ((saveStatusRef.current === 'unsaved' || saveStatusRef.current === 'error') && editor && localChapterId && localChapterId !== target.key) {
        try { await handleSave(); } catch {
          message.error('当前章保存失败，未跳转，请先保存后重试');
          lastTargetChapterRef.current = null;
          return;
        }
      }
      try {
        await loadChapterContent(editor, target.key);
      } catch (err) {
        console.error('[ChapterEditor] 跳转章节加载失败:', err);
        message.error('跳转章节加载失败，未切换章节，请重试');
        lastTargetChapterRef.current = null;
        return;
      }
      setSelectedChapter(target.key);
      setLocalChapterId(target.key);
      setChapterTitle(target.title);
    })();
  }, [chapterQueryId, chapterList, selectedChapter, editor, localChapterId, handleSave, loadChapterContent]);

  /* ---- P1-2: 证据源与引用动态回查定位与高亮闪烁 ---- */
  const jumpToSnippet = useCallback((snippetText: string) => {
    if (!editor) return;
    const cleanSnippet = snippetText.trim();
    if (!cleanSnippet) return;
    const term = cleanSnippet.length > 25 ? cleanSnippet.slice(0, 25) : cleanSnippet;
    let foundFrom = -1;
    let foundTo = -1;
    editor.state.doc.descendants((node, pos) => {
      if (foundFrom >= 0) return false;
      if (node.isText && node.text) {
        const idx = node.text.indexOf(term);
        if (idx >= 0) {
          foundFrom = pos + idx;
          foundTo = foundFrom + term.length;
          return false;
        }
      }
      return true;
    });
    if (foundFrom >= 0 && foundTo >= foundFrom) {
      editor.commands.setTextSelection({ from: foundFrom, to: foundTo });
      editor.commands.scrollIntoView();
      flashCitationHighlight(editor, foundFrom, foundTo);
    }
  }, [editor]);

  /* ---- G-06: 微观文字美学审读一键采纳修补正文 ---- */
  const handleAestheticApplyPatch = useCallback((originalText: string, replacementText: string) => {
    if (!editor) return;
    const cleanOrig = originalText.trim().replace(/\.\.\.$/, '');
    const cleanRepl = replacementText.trim().replace(/\.\.\.$/, '');
    if (!cleanOrig) return;

    const currentText = editor.getText();
    let matchPos = currentText.indexOf(cleanOrig);
    let matchLen = cleanOrig.length;
    let replText = cleanRepl;

    if (matchPos < 0) {
      const shortOrig = cleanOrig.slice(0, 15);
      matchPos = currentText.indexOf(shortOrig);
      matchLen = shortOrig.length;
      replText = cleanRepl.slice(0, 15);
    }

    if (matchPos >= 0) {
      const targetStr = matchLen === cleanOrig.length ? cleanOrig : cleanOrig.slice(0, 15);
      let foundFrom = -1;
      let foundTo = -1;
      editor.state.doc.descendants((node, pos) => {
        if (foundFrom >= 0) return false;
        if (node.isText && node.text) {
          const idx = node.text.indexOf(targetStr);
          if (idx >= 0) {
            foundFrom = pos + idx;
            foundTo = foundFrom + matchLen;
            return false;
          }
        }
        return true;
      });

      if (foundFrom >= 0 && foundTo >= foundFrom) {
        editor.chain().focus().insertContentAt({ from: foundFrom, to: foundTo }, replText).run();
        debouncedSetUnsaved();
        message.success('已一键采纳美学优化修补正文');
      } else if (currentText.includes(targetStr)) {
        const updated = currentText.replace(targetStr, replText);
        editor.chain().focus().selectAll().deleteSelection().insertContent(plainTextToHtml(updated)).run();
        debouncedSetUnsaved();
        message.success('已一键采纳美学优化修补正文');
      } else {
        message.warning('正文中未定位到对应语句，请手动微调');
      }
    } else {
      message.warning('正文中未定位到对应语句，请手动微调');
    }
  }, [editor, debouncedSetUnsaved]);

  /* ---- G-07: 移动端灵感闪记一键插入正文草稿 ---- */
  const handleInsertMemoToEditor = useCallback((memoContent: string) => {
    if (!editor) return;
    const cleanContent = memoContent.trim();
    if (!cleanContent) return;
    editor.chain().focus().insertContent(`<p>${cleanContent}</p>`).run();
    debouncedSetUnsaved();
    message.success('已插入当前正文光标处');
  }, [editor, debouncedSetUnsaved]);

  // URL snippet 参数定位
  useEffect(() => {
    if (!editor || !snippetQuery) return;
    const timer = setTimeout(() => {
      try {
        jumpToSnippet(decodeURIComponent(snippetQuery));
      } catch {
        jumpToSnippet(snippetQuery);
      }
    }, 450);
    return () => clearTimeout(timer);
  }, [editor, snippetQuery, localChapterId, jumpToSnippet]);

  // 同屏事件广播定位
  useEffect(() => {
    const handleJump = (e: any) => {
      if (e?.detail?.snippet) {
        jumpToSnippet(e.detail.snippet);
      }
    };
    window.addEventListener('editor-jump-citation', handleJump);
    return () => window.removeEventListener('editor-jump-citation', handleJump);
  }, [jumpToSnippet]);

  /* ---- AI 续写流式生成 + 门禁隔离（P0-2）----
     服务端装配完整 Chapter-Context；流式文本先隔离预览，过 hook/state 等
     门禁才写入正文，未过待作者采纳/丢弃（不插入、不自动保存）。 */
  const {
    writeState: writeStreamState,
    startWrite: startWriteStream,
    stopWrite: stopWriteStream,
    undoWrite: undoWriteStream,
    resumeWrite: resumeWriteStream,
    adoptPending: adoptWriteStream,
    discardPending: discardWriteStream,
  } = useWriteStream({
    editor,
    novelId: activeNovelId,
    chapterId: localChapterId || '',
    chapterNumber: currentChapter?.order || 0,
    title: chapterTitle,
    modelId: selectedModel,
    contextEnabled,
    contextCharCount,
    contextChapterCount,
  });
  const [writeModalOpen, setWriteModalOpen] = useState(false);
  const [writeInstruction, setWriteInstruction] = useState('');
  const [writeTarget, setWriteTarget] = useState<number>(800);

  /* ---- 工作台页面页签切换（AI 成文工作台 / 大纲管理，大纲入口固定在工作台） ---- */
  const handleSwitchWorkbenchPage = useCallback((v: 'workbench' | 'outline') => {
    // 切右栏页签不动左栏（左右可同时打开）
    setWorkbenchView(v);
  }, []);

  /* 旧大纲独立页/分析页卡片深链改指：?outlineTab=character&outlineView=canvas
     开右栏大纲管理对应页签；?open=timeline 开时间线抽屉（只消费一次） */
  const deepLinkConsumedRef = useRef(false);
  useEffect(() => {
    if (deepLinkConsumedRef.current) return;
    const tab = searchParams.get('outlineTab');
    const view = searchParams.get('outlineView');
    const open = searchParams.get('open');
    if (!tab && open !== 'timeline' && open !== 'map') return;
    deepLinkConsumedRef.current = true;
    if (open === 'timeline' || open === 'map') {
      openWorldTimeline(open);
    } else if (tab) {
      openOutlinePanelFromMaterials(tab as OutlinePanelTab, {
        viewMode: view === 'canvas' || view === 'markdown' ? view : 'card',
      });
    }
  }, [searchParams, openOutlinePanelFromMaterials, openWorldTimeline]);

  /* ---- 选择章节（SidebarDirectory 回调） ---- */
  /* 切章竞态+无反馈（流程卡死排查）：保存+加载都是 await，旧实现点完毫无
     反应，连点两章时慢的那次后完成会盖掉后点的。序号只认最后一次；
     超过 400ms 还没切完才亮 loading（快切不闪）。 */
  const chapterSwitchSeqRef = useRef(0);
  const handleSelectChapter = useCallback(async (keys: React.Key[]) => {
    if (keys.length === 0) return;
    const selectedKey = keys[0] as string;
    const ch = chapterList.find(c => c.key === selectedKey);
    if (!ch || !editor) return;
    if (selectedKey === localChapterId) return;
    const switchSeq = ++chapterSwitchSeqRef.current;
    const loadingTimer = window.setTimeout(() => {
      if (chapterSwitchSeqRef.current === switchSeq) {
        message.loading({ content: `正在切换到「${ch.title}」…`, key: 'chapter-switch', duration: 0 });
      }
    }, 400);
    const finishSwitchUi = () => {
      window.clearTimeout(loadingTimer);
      if (chapterSwitchSeqRef.current === switchSeq) message.destroy('chapter-switch');
    };
    // P0-1 切章守卫三段：①当前章保存失败不切；②目标章加载失败不切
    // selectedChapter/标题/URL、不标 saved；③都成功才切换。旧实现先切选中态
    // 再加载且末尾无条件 setSaveStatus('saved')，加载失败时打字会把旧章
    // 全文自动保存覆写进新章（串稿）。
    if ((saveStatusRef.current === 'unsaved' || saveStatusRef.current === 'error') && localChapterId) {
      try {
        await handleSave();
      } catch (e) {
        console.warn('[ChapterEditor] 切换章节前自动保存失败，未切换:', e);
        message.error('当前章保存失败，未切换章节，草稿已存本地并在重试');
        finishSwitchUi();
        return;
      }
    }
    if (chapterSwitchSeqRef.current !== switchSeq) { finishSwitchUi(); return; }
    try {
      await loadChapterContent(editor, ch.key);
    } catch (err: any) {
      console.error('[ChapterEditor] 加载章节内容失败，未切换:', err);
      if (err?.response?.status === 404 || err?.status === 404) {
        message.warning('该章节不存在或已被删除，正在刷新目录；未切换章节');
        if (activeNovelId) {
          void useNovelStore.getState().forceRefreshChapters(activeNovelId).catch(() => {});
        }
      } else {
        message.error('章节加载失败，未切换章节，请点击该章重试');
      }
      finishSwitchUi();
      return;
    }
    if (chapterSwitchSeqRef.current !== switchSeq) { finishSwitchUi(); return; }
    autoLoadFailedKeyRef.current = '';
    setSelectedChapter(selectedKey);
    setChapterTitle(ch.title);
    setLocalChapterId(ch.key);
    if (activeNovelId) {
      try {
        localStorage.setItem(`lzh_last_chapter_${activeNovelId}`, selectedKey);
      } catch (storageErr) {
        console.warn('[ChapterEditor] 写入最后章节记忆轻微异常:', storageErr);
      }
    }
    navigate(`?chapter=${selectedKey}`, { replace: true });
    finishSwitchUi();
  }, [chapterList, editor, localChapterId, activeNovelId, loadChapterContent, navigate, handleSave]);

  /**
   * G-02 闭环：从伏笔、因果暗线、雷达卡片一键穿透直达目标章节正文，并高亮定位关键词
   */
  const handleJumpToChapter = useCallback(async (chapterNumOrIndex: number, keyword?: string) => {
    if (!chapterList || chapterList.length === 0) {
      message.warning('当前作品暂无可用章节');
      return;
    }
    let matched = chapterList.find((c: any, idx) => (idx + 1) === chapterNumOrIndex || c.chapter_num === chapterNumOrIndex || c.key === String(chapterNumOrIndex));
    if (!matched && chapterNumOrIndex >= 0 && chapterNumOrIndex < chapterList.length) {
      matched = chapterList[chapterNumOrIndex];
    }
    if (!matched) {
      message.warning(`未找到第 ${chapterNumOrIndex} 章`);
      return;
    }
    // 关闭可能遮挡编辑器的抽屉，让作者直接看到正文定位
    setThreeTierDrawerOpen(false);

    await handleSelectChapter([matched.key]);
    message.success(`已穿透跳转至第 ${chapterNumOrIndex} 章《${matched.title}》`);

    if (keyword && editor) {
      setTimeout(() => {
        try {
          const cleanKeyword = keyword.replace(/[《》]/g, '').trim();
          if (!cleanKeyword) return;
          const term = cleanKeyword.length > 25 ? cleanKeyword.slice(0, 25) : cleanKeyword;
          let foundFrom = -1;
          let foundTo = -1;
          editor.state.doc.descendants((node, pos) => {
            if (foundFrom >= 0) return false;
            if (node.isText && node.text) {
              const idx = node.text.indexOf(term);
              if (idx >= 0) {
                foundFrom = pos + idx;
                foundTo = foundFrom + term.length;
                return false;
              }
            }
            return true;
          });
          if (foundFrom >= 0 && foundTo >= foundFrom) {
            editor.commands.setTextSelection({ from: foundFrom, to: foundTo });
            editor.commands.scrollIntoView();
            flashCitationHighlight(editor, foundFrom, foundTo);
          }
        } catch {
          // 容错处理
        }
      }, 500);
    }
  }, [chapterList, editor, handleSelectChapter]);

  /* ---- 智能排版（B4 双档）：keep=保格式（默认，只删空段/段首尾空白）；
     full=段落+中文标点规范化但清格式，代价在按钮 Tooltip 与完成提示里明示。
     两档都走 ProseMirror 事务进撤销历史，完成提示带「撤销」动作。 ---- */
  const handleFormatOneClick = useCallback((mode: 'keep' | 'full' = 'keep') => {
    if (!editor) return;
    const rawText = editor.getText();
    if (!rawText.trim()) {
      message.info('正文内容为空，无需排版');
      return;
    }
    const undoBtn = (
      <Button size="small" type="link" onClick={() => { editor.chain().focus().undo().run(); message.destroy('smart-format'); }}>
        撤销
      </Button>
    );
    if (mode === 'keep') {
      const { ranges, skippedAtomParagraphs } = planKeepFormatCleanupDetailed(editor.state.doc as any);
      const skippedNote = skippedAtomParagraphs > 0
        ? `；另有 ${skippedAtomParagraphs} 段含图片/提及等特殊节点，段首尾空白未动`
        : '';
      if (ranges.length === 0) {
        message.info(skippedAtomParagraphs > 0
          ? `其余段落已经整齐${skippedNote}`
          : '段落已经整齐，无需整理');
        return;
      }
      const tr = editor.state.tr;
      for (const r of ranges) tr.delete(r.from, r.to);
      editor.view.dispatch(tr);
      debouncedSetUnsaved();
      message.success({ key: 'smart-format', content: <span>已整理空行与缩进（{ranges.length} 处，格式保留）{skippedNote}{undoBtn}</span> });
      return;
    }
    // 清格式档会把正文重建成纯段落：图片/分隔线/代码块/人物提及等特殊
    // 节点会被吞掉，先拦下明示，不许静默丢内容。
    const specialNodes = new Set<string>();
    editor.state.doc.descendants((node: any) => {
      const name = node.type?.name;
      if (['image', 'horizontalRule', 'codeBlock', 'table', 'entityMention'].includes(name)) {
        specialNodes.add(name);
      }
      return true;
    });
    if (specialNodes.size > 0) {
      const label: Record<string, string> = {
        image: '图片', horizontalRule: '分隔线', codeBlock: '代码块',
        table: '表格', entityMention: '人物提及',
      };
      const names = [...specialNodes].map((n) => label[n] || n).join('、');
      message.warning(`本章含${names}，清格式排版会把它们删掉，已拦下。只整理空行请点左侧「排版」（保格式）`);
      return;
    }
    const { paragraphs, html } = smartFormatNovelContent(rawText);
    if (paragraphs.length === 0) {
      message.info('正文内容为空，无需排版');
      return;
    }
    // P0-1：排版结果与原文逐段相同且无加粗/斜体可清时是无变更——不派发事务、
    // 不入撤销栈（否则紧接着的「撤销」会撤掉这次假排版甚至更早的动作）。
    const rawParas = rawText.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    // 标题/列表/引用/对齐/链接/高亮等都算格式：只有这类格式、标点已整齐时
    // 也要真清，不能假报无需整理（旧版只认加粗斜体）。
    const hasFormatting = /<(?!p[\s>]|\/p>|br[\s/>])[a-z][^>]*>|style=/.test(editor.getHTML());
    const changedParas = paragraphs.filter((para, i) => para !== rawParas[i]).length
      + Math.abs(paragraphs.length - rawParas.length);
    if (!hasFormatting && changedParas === 0) {
      message.info('段落已经整齐，无需整理');
      return;
    }
    editor.chain().focus().selectAll().deleteSelection().insertContent(html).run();
    debouncedSetUnsaved();
    message.success({ key: 'smart-format', content: <span>智能排版完成（改动 {changedParas} 段{hasFormatting ? '，加粗/标题/列表/对齐等格式已清除' : ''}）{undoBtn}</span> });
  }, [editor, debouncedSetUnsaved]);

  /* ---- 按给定顺序保存章节序号：优先批量接口单事务一次写完 ----
     删/恢复/拖拽一章，后面上百章序号都变；逐章 PUT 是上百个请求，
     目录长时间重号且卡。批量接口不可用（后端未重启到新版）时退回逐章并发。 */
  const applyChapterOrder = useCallback(async (nid: string, orderedIds: string[]): Promise<boolean> => {
    const current = useNovelStore.getState().chapters.filter(c => String(c.novelId) === String(nid));
    const orderById = new Map(current.map(c => [String(c.id), c.order || 0]));
    const changed = orderedIds.filter((id, i) => orderById.get(String(id)) !== i + 1);
    if (changed.length === 0) return true;
    try {
      await novelApi.reorderChapters(nid, orderedIds.map(String));
      // 本地 store 同步新序号，目录立即按新顺序显示，不等重载
      const targetById = new Map(orderedIds.map((id, i) => [String(id), i + 1]));
      useNovelStore.setState((state) => ({
        chapters: state.chapters.map(c => (
          String(c.novelId) === String(nid) && targetById.has(String(c.id))
            ? { ...c, order: targetById.get(String(c.id)) ?? c.order }
            : c
        )),
      }));
      return true;
    } catch {
      // 旧后端无批量接口/批量失败：退回逐章并发（失败返回 false 不抛错，查返回值）
      const results = await Promise.all(
        changed.map(id => storeUpdateChapter(String(id), { order: orderedIds.indexOf(id) + 1 })),
      );
      return results.every(Boolean);
    }
  }, [storeUpdateChapter]);

  /* ---- 归一化章节序号：删除/插入后对该作品所有章节按 order 重新连续编号（1..N） ---- */
  const renumberChapterOrders = useCallback(async (nid: string, priorityChapterId?: string): Promise<boolean> => {
    // 读 store 最新章节表：删除/恢复刚改完 store 时，闭包里的 chapters 还是旧表，
    // 按旧表重排会漏掉刚恢复的章、序号撞号。
    const list = useNovelStore.getState().chapters
      .filter(c => String(c.novelId) === String(nid))
      // 同序号（恢复章带着旧序号撞号）时恢复章排前面（它占回原位，后面依次后移），
      // 其余按 id 定序，与目录 chapterList 同口径
      .sort((a, b) => ((a.order || 0) - (b.order || 0))
        || (String(a.id) === String(priorityChapterId) ? -1 : String(b.id) === String(priorityChapterId) ? 1 : 0)
        || String(a.id).localeCompare(String(b.id)));
    return applyChapterOrder(nid, list.map(c => String(c.id)));
  }, [applyChapterOrder]);

  /* B1 眉题改序：把当前章移到第 N 位后全表连续编号（1..N），
     修掉旧纸面序号框直写 order 产生重复/与列表序号脱节的问题 */
  const handleMoveChapterTo = useCallback(async (targetIndex: number) => {
    if (!selectedChapter || !Number.isFinite(targetIndex)) return;
    const keys = chapterList.map((c) => c.key);
    const from = keys.indexOf(selectedChapter);
    if (from < 0) return;
    const to = Math.min(keys.length, Math.max(1, Math.trunc(targetIndex))) - 1;
    if (to === from) { setMoveChapterOpen(false); return; }
    const reordered = [...keys];
    reordered.splice(from, 1);
    reordered.splice(to, 0, selectedChapter);
    try {
      let allOk = true;
      for (let i = 0; i < reordered.length; i++) {
        const ch = chapters.find((c) => String(c.id) === reordered[i]);
        if (ch && (ch.order || 0) !== i + 1) {
          if (!(await storeUpdateChapter(reordered[i], { order: i + 1 }))) allOk = false;
        }
      }
      if (!allOk) {
        message.error('移动章节未全部保存成功，序号可能未变更完成，请刷新目录确认');
        return;
      }
      message.success(`本章已移到第 ${to + 1} 章，目录序号已连续重排`);
      setMoveChapterOpen(false);
    } catch {
      message.error('移动章节失败，序号未变更完成，请刷新目录确认');
    }
  }, [chapterList, chapters, selectedChapter, storeUpdateChapter]);

  /* ---- 新建章节（SidebarDirectory 回调） ---- */
  const handleAddChapter = useCallback(async () => {
    const nid = activeNovelId;
    if (!nid) { message.warning('请先选择作品'); return; }
    // 新建章节前保存当前未保存的正文，防止作者辛苦写的文字被清空丢弃
    if ((saveStatusRef.current === 'unsaved' || saveStatusRef.current === 'error') && editor && localChapterId) {
      try {
        await handleSave();
      } catch (e) {
        // P0-1：当前章没存上就不新建/插入（下一步会清空编辑器，未存正文会被丢掉）
        console.warn('[ChapterEditor] 新建章节前自动保存当前章节失败，已取消:', e);
        message.error('当前章保存失败，已取消新建章节，草稿已存本地并在重试');
        return;
      }
    }
    const volId = 'vol-1';
    const chCount = chapterList.length;
    const newChapter = await storeAddChapter({
      novelId: nid,
      volumeId: volId,
      title: '',
      content: '',
      wordCount: 0,
      status: 'draft',
      order: chCount + 1,
    });
    if (newChapter) {
      await renumberChapterOrders(nid);
      message.success('新章节已创建');
      setSelectedChapter(newChapter.id);
      setLocalChapterId(newChapter.id);
      setLoadedChapterId(String(newChapter.id));
      try {
        localStorage.setItem(`lzh_last_chapter_${nid}`, newChapter.id);
      } catch (storageErr) {
        console.warn('[ChapterEditor] 记忆新章节失败:', storageErr);
      }
      setChapterTitle(newChapter.title || '');
      navigate(`?chapter=${newChapter.id}`, { replace: true });
      if (editor) replaceEditorContentWithoutHistory(editor, '');
      setSaveStatus('saved');
    }
  }, [chapterList.length, currentNovel?.id, editor, novelId, renumberChapterOrders, storeAddChapter, navigate, localChapterId, handleSave]);

  /* 新建章节只留目录底部 + 页脚下一章两入口（菜单合并线B） */

  /* ---- 删除撤回：走回收站恢复（与目录底部「已删除章节」同一份、同一条路）----
     旧实现是前端自己新建一章，回收站里那份没人删，再从回收站恢复就多出一章重复。
     现在撤回 = 恢复回收站那份（原 id 回来、回收站那份同事务消失）；
     找不到（已从回收站恢复/彻底删除）就明示、不新建，重复恢复不可能。 */
  const restoringDeletedRef = useRef(false);
  const handleRestoreLastDeleted = useCallback(async () => {
    const c = lastDeletedChapter;
    if (!c || restoringDeletedRef.current) return;
    restoringDeletedRef.current = true;
    try {
      const items = await novelApi.listRecycleChapters(c.novelId);
      const item = items.find((it) => String(it.chapterId) === String(c.id));
      if (!item) {
        setLastDeletedChapter(null);
        if (chDelToastKeyRef.current) {
          message.destroy(chDelToastKeyRef.current);
          chDelToastKeyRef.current = null;
        }
        await loadChapters(c.novelId);
        message.info('这一章不在回收站里（可能已恢复），没有重复创建');
        return;
      }
      await novelApi.restoreRecycleChapter(c.novelId, item.id);
      await loadChapters(c.novelId);
      await renumberChapterOrders(c.novelId, c.id);
      if (chDelToastKeyRef.current) {
        message.destroy(chDelToastKeyRef.current);
        chDelToastKeyRef.current = null;
      }
      setLastDeletedChapter(null);
      message.success('已恢复删除的章节');
      setSelectedChapter(c.id);
      setLocalChapterId(c.id);
      setLoadedChapterId(String(c.id));
      setChapterTitle(c.title || '');
      if (editor) replaceEditorContentWithoutHistory(editor, c.content || '');
      setSaveStatus('saved');
    } catch (e) {
      // 失败保留撤回入口可重试，不假报已恢复
      message.error(e instanceof Error && e.message ? `恢复失败：${e.message}` : '恢复失败，请重试');
    } finally {
      restoringDeletedRef.current = false;
    }
  }, [editor, lastDeletedChapter, loadChapters, renumberChapterOrders]);

  /* ---- 删除章节（SidebarDirectory 回调）：删除后重排序号，缓存最近删除，并弹出可撤销提示 ---- */
  const handleDeleteChapter = useCallback(async (chapterId: string) => {
    const nid = activeNovelId;
    if (!nid) { message.warning('请先选择作品'); return; }
    const idx = chapterList.findIndex(ch => ch.key === chapterId);
    // 记录被删章节（用于删除撤回），正文以当前编辑器或已有缓存为准，确保撤销时恢复完整文本
    const doomed = chapters.find(c => String(c.id) === String(chapterId));
    const doomedContent = (String(chapterId) === String(selectedChapter) && editor)
      ? editor.getHTML()
      : (doomed?.content || '');
    const ok = await storeDeleteChapter(chapterId);
    if (ok) {
      if (doomed) {
        setLastDeletedChapter({
          id: String(doomed.id),
          novelId: String(doomed.novelId),
          volumeId: doomed.volumeId || 'vol-1',
          title: doomed.title || '',
          content: doomedContent,
          wordCount: doomed.wordCount || 0,
          status: doomed.status || 'draft',
          order: doomed.order || idx + 1,
        });
      }
      await renumberChapterOrders(nid);
      // 弹出带「撤回」动作的提示：让撤销入口紧跟删除动作出现，避免用户找不到撤销按钮
      const toastKey = `undo-del-${chapterId}`;
      // 仅保留最近一次删除的可撤销提示，避免多提示叠加导致“撤回”目标错乱
      if (chDelToastKeyRef.current && chDelToastKeyRef.current !== toastKey) {
        message.destroy(chDelToastKeyRef.current);
      }
      chDelToastKeyRef.current = toastKey;
      message.open({
        key: toastKey,
        type: 'success',
        content: `已删除「${doomed?.title || '章节'}」，可在左侧目录底部或点此撤销`,
        duration: 8,
        onClose: () => { if (chDelToastKeyRef.current === toastKey) chDelToastKeyRef.current = null; },
        ...({
          action: (
            <Button
              size="small"
              type="link"
              style={{ padding: 0, height: 'auto', fontWeight: 600 }}
              onClick={() => {
                message.destroy(toastKey);
                handleRestoreLastDeleted();
              }}
            >
              撤回
            </Button>
          ),
        } as any),
      });
      if (chapterId === selectedChapter) {
        const remaining = chapterList.filter(ch => ch.key !== chapterId);
        if (remaining.length > 0) {
          const next = remaining[Math.min(Math.max(idx, 0), remaining.length - 1)];
          setSelectedChapter(next.key);
          setChapterTitle(next.title);
          navigate(`?chapter=${next.key}`, { replace: true });
          // P0-1：下一章正文加载成功才把 localChapterId 切过去；失败时编辑器
          // 清空且 localChapterId=null，保存守卫挡住把已删章正文写进下一章。
          setLocalChapterId(null);
          setLoadedChapterId(null);
          if (editor) {
            loadChapterContent(editor, next.key).then(() => {
              setLocalChapterId(next.key);
            }).catch((err) => {
              console.error('[ChapterEditor] 删除后加载下一章失败:', err);
              replaceEditorContentWithoutHistory(editor, '');
              message.error('下一章加载失败，请点击目录中的章节重试');
            });
          }
        } else {
          setSelectedChapter('');
          setLocalChapterId('');
          setLoadedChapterId(null);
          setChapterTitle('');
          navigate('', { replace: true });
          if (editor) replaceEditorContentWithoutHistory(editor, '');
          setSaveStatus('saved');
        }
      }
    }
  }, [chapterList, chapters, currentNovel?.id, editor, message, novelId, renumberChapterOrders, selectedChapter, storeDeleteChapter, handleRestoreLastDeleted]);

  /* ---- 目录内联改名：更新 store（目录即时同步）+ 后端；若为当前章节则同步正文标题 ---- */
  const handleRenameChapter = useCallback(async (chapterId: string, newTitle: string) => {
    const cleaned = cleanChapterTitle(newTitle);
    if (!cleaned) {
      message.warning('章节名不能为空');
      return;
    }
    const ok = await storeUpdateChapter(chapterId, { title: cleaned });
    if (ok) {
      // 若重命名的是当前正在编辑的章节，立即同步正文编辑器标题（后端已落盘，无需标记为 unsaved）
      if (String(chapterId) === String(selectedChapter)) {
        setChapterTitle(cleaned);
      }
      message.success('章节名已更新');
    }
  }, [cleanChapterTitle, message, selectedChapter, storeUpdateChapter]);

  /* 回收站恢复后重载章节（useCallback 保持引用稳定，目录 memo 才生效） */
  const handleChaptersRestored = useCallback((restoredChapterId?: string) => {
    if (!activeNovelId) return;
    // 恢复回来的章带着删除前的旧序号，与删章后已前移的序号撞号；
    // 重载后按当前顺序连续重排，目录序号才不断号/不重号。
    void (async () => {
      await loadChapters(activeNovelId);
      await renumberChapterOrders(activeNovelId, restoredChapterId);
      await loadChapters(activeNovelId);
    })();
  }, [activeNovelId, loadChapters, renumberChapterOrders]);

  /* ---- 目录拖拽重新排序（仅更新实际变动章节并并发提交，避免数十次串行卡死） ---- */
  const handleReorderChapters = useCallback(async (dragKey: string, targetKey: string, dropPosition: number) => {
    const nid = activeNovelId;
    if (!nid) return;
    // 落点计算见 chapterReorder（向下拖须减 1，旧代码错位一格）
    const orderedKeys = reorderChapterKeys(chapterList.map(c => c.key), dragKey, targetKey, dropPosition);
    if (!orderedKeys) return;
    const ok = await applyChapterOrder(nid, orderedKeys);
    if (!ok) {
      message.error('章节顺序未全部保存成功，请以刷新后的目录为准');
      return;
    }
    message.success('章节目录顺序已调整');
  }, [activeNovelId, chapterList, applyChapterOrder]);

  /**
   * 全局右键菜单将章节写操作交回编辑器：
   * 删除沿用这里的撤回/重排/当前选中章节切换流程；重命名沿用标题清洗；
   * 复制先保住当前未保存正文，再经现有 store + 章节重排流程创建副本。
   */
  useEffect(() => {
    const handleContextMenuAction = (event: Event) => {
      const detail = (event as CustomEvent<ContextActionDetail>).detail;
      const action = detail?.action;
      const chapterId = String(detail?.payload ?? '');
      if (!action || !chapterId || !['rename-chapter', 'delete-chapter', 'duplicate-chapter'].includes(action)) {
        return;
      }

      const chapter = chapters.find((item) =>
        String(item.id) === chapterId && String(item.novelId) === String(activeNovelId),
      );
      if (!chapter) return; // 未找到当前作品的目标章节，不拦截，调用方会给出未接管提示。
      event.preventDefault();

      if (action === 'rename-chapter') {
        let nextTitle = chapter.title;
        AntModal.confirm({
          title: '重命名章节',
          content: React.createElement(Input, {
            autoFocus: true,
            defaultValue: chapter.title,
            'aria-label': '新章节名称',
            onChange: (inputEvent: React.ChangeEvent<HTMLInputElement>) => {
              nextTitle = inputEvent.target.value;
            },
          }),
          okText: '保存',
          cancelText: '取消',
          onOk: async () => {
            if (!nextTitle.trim()) {
              message.warning('章节名不能为空');
              throw new Error('empty chapter title');
            }
            await handleRenameChapter(chapterId, nextTitle);
          },
        });
        return;
      }

      if (action === 'delete-chapter') {
        AntModal.confirm({
          title: `删除章节「${chapter.title}」？`,
          content: '删除后将重新排列章节序号，并提供“撤回”入口恢复该章节。',
          okText: '删除章节',
          cancelText: '取消',
          okType: 'danger',
          onOk: () => handleDeleteChapter(chapterId),
        });
        return;
      }

      void (async () => {
        // 先保存当前章节再复制；正文以编辑器当前内容为准，避免复制到旧缓存。
        const sourceContent = String(chapterId) === String(selectedChapter) && editor
          ? editor.getHTML()
          : (chapter.content || '');
        if (String(chapterId) === String(selectedChapter) && (saveStatusRef.current === 'unsaved' || saveStatusRef.current === 'error')) {
          await handleSave();
        }
        const latestStore = useNovelStore.getState();
        const siblings = latestStore.chapters.filter(
          (item) => String(item.novelId) === String(chapter.novelId),
        );
        const created = await storeAddChapter({
          novelId: chapter.novelId,
          volumeId: chapter.volumeId || 'vol-1',
          title: `${cleanChapterTitle(chapter.title) || '未命名章节'}（副本）`,
          content: sourceContent,
          wordCount: chapter.wordCount || 0,
          status: 'draft',
          order: siblings.reduce((max, item) => Math.max(max, item.order || 0), 0) + 1,
        });
        if (!created) {
          message.error('复制章节失败，原章节未被修改。');
          return;
        }
        await renumberChapterOrders(chapter.novelId);
        setSelectedChapter(created.id);
        setLocalChapterId(created.id);
        setLoadedChapterId(String(created.id));
        setChapterTitle(created.title || '');
        if (editor) replaceEditorContentWithoutHistory(editor, sourceContent);
        setSaveStatus('saved');
        navigate(`?chapter=${encodeURIComponent(created.id)}`, { replace: true });
        message.success(`已复制章节「${chapter.title}」`);
      })().catch((error) => {
        console.error('[ChapterEditor] 右键复制章节失败:', error);
        message.error('复制章节失败，原章节未被修改。');
      });
    };

    window.addEventListener(CTX_ACTION_EVENT, handleContextMenuAction);
    return () => window.removeEventListener(CTX_ACTION_EVENT, handleContextMenuAction);
  }, [
    activeNovelId,
    chapters,
    cleanChapterTitle,
    editor,
    handleDeleteChapter,
    handleRenameChapter,
    handleSave,
    message,
    navigate,
    renumberChapterOrders,
    saveStatusRef,
    selectedChapter,
    setSaveStatus,
    storeAddChapter,
  ]);

  /* ---- 章节列表数据：目录统一显示「第X章 + 纯章名」，序号与章名分离（由 order 决定） ---- */
  const treeData = useMemo(() => chapterList.map(ch => {
    const plain = cleanChapterTitle(ch.title);
    return {
      key: ch.key,
      // 序号统一为阿拉伯数字「第X章」，章名不内嵌序号，避免删改后错乱
      title: `${plain ? `第${ch.index}章 ${plain}` : `第${ch.index}章`}`,
      rawTitle: plain || ch.title || '',
      wordCount: ch.wordCount,
      status: ch.status,
    };
  }), [chapterList, cleanChapterTitle]);

  /* ---- 字数统计（使用 Hook） ---- */
  const activeNovelChapters = useMemo(
    () => chapters.filter((ch) => String(ch.novelId) === String(activeNovelId)),
    [chapters, activeNovelId]
  );
  const { chapterStats, totalWordCount, currentChapterText } = useWordCountStats(editor, selectedChapter, activeNovelChapters);
  // P0-4：选区字数接通状态栏（此前 EditorStatusBar 有渲染、ChapterEditor 没传 prop，是死功能）
  const [selectedTextCount, setSelectedTextCount] = useState(0);
  useEffect(() => {
    if (!editor) { setSelectedTextCount(0); return; }
    const onSel = () => {
      const { from, to, empty } = editor.state.selection;
      const next = empty ? 0 : editor.state.doc.textBetween(from, to, '').replace(/\s/g, '').length;
      setSelectedTextCount((prev) => (prev === next ? prev : next));
    };
    editor.on('selectionUpdate', onSel);
    return () => { editor.off('selectionUpdate', onSel); };
  }, [editor]);

  /* ---- 冷启动分帧挂载（2026-12-23）----
     资料树/策略抽屉/插件抽屉/内联AI浮层：首次打开才挂载（旧实现关着也挂载，
     资料树 display:none 藏着仍发请求+渲染，与目录/正文首帧抢主线程）；
     体检条：空闲帧再挂载，先占位防布局跳动。 */
  const [materialsEverOpened, setMaterialsEverOpened] = useState(false);
  useEffect(() => { if (leftSegment === 'materials') setMaterialsEverOpened(true); }, [leftSegment]);
  const [policyEverOpened, setPolicyEverOpened] = useState(false);
  useEffect(() => { if (policyPanelOpen) setPolicyEverOpened(true); }, [policyPanelOpen]);
  const [pluginEverOpened, setPluginEverOpened] = useState(false);
  useEffect(() => { if (pluginDrawerOpen) setPluginEverOpened(true); }, [pluginDrawerOpen]);
  const [inlinePopupEverVisible, setInlinePopupEverVisible] = useState(false);
  useEffect(() => { if (inlineAIPopup.visible) setInlinePopupEverVisible(true); }, [inlineAIPopup.visible]);
  const healthStripMounted = useDeferredMount(3500, false, 600);

  /* ========== 渲染 ========== */

  /* 窄宽钳制：右栏存储宽（默认 420）不能把正文挤出视口（900 宽实测右栏被裁一半）。
     有效宽 = min(存储宽, 视口 - 左列 - 正文保底 320 - 把手 4)，下限 280；
     只钳显示，存储宽不动，窗口拉宽自动恢复。 */
  const effectiveLeftWidth = chapterColumnOpen ? leftColumnWidth : 28;
  const effectiveWorkbenchWidth = Math.max(
    280,
    Math.min(
      workbenchWidth,
      viewportWidth - (!isZenMode ? effectiveLeftWidth : 0) - 280 - 8,
    ),
  );
  /* 窄窗明示：两栏同时打开且窗口窄时正文变窄，不自动关栏 */
  const bothColumnsOpen = !isZenMode && chapterColumnOpen && !workbenchCollapsed;
  const narrowBothOpen = bothColumnsOpen && viewportWidth < effectiveLeftWidth + effectiveWorkbenchWidth + 420;

  /* 标题行显示值：章名带「第X章」前缀时只显示章名部分，计数与显示同源 */
  const displayChapterTitle =
    /^第\s*[\d一二三四五六七八九十百千零两]+\s*[章话卷]\s*/i.test(chapterTitle) ||
    /^chapter\s*\d+\s*/i.test(chapterTitle)
      ? cleanChapterTitle(chapterTitle)
      : chapterTitle;

  // 骨架屏：页面初始化或编辑器未就绪时显示，提升视觉响应速度
  if (pageLoading || !editorReady) {
    return <ChapterEditorSkeleton theme={THEME} />;
  }

  // DEF-06：作品列表加载完毕后，若 URL 指定的 novelId 不存在则渲染统一友好 404，不挂载空壳编辑器
  if (novelId && novels.length > 0 && !novels.some((n) => String(n.id) === String(novelId))) {
    return (
      <ChapterNotFound
        novelId={novelId}
        theme={THEME}
        onNavigateHome={() => navigate('/')}
      />
    );
  }

  return (
    <div
      onDragOver={handleAtmosphereDragOver}
      onDragLeave={() => setAtmosphereDragOver(false)}
      onDrop={handleAtmosphereDrop}
      style={
        isZenMode
          ? {
              position: 'fixed',
              top: 0,
              left: 0,
              right: 0,
              bottom: 0,
              /* 沉浸层必须低于抽屉/浮层/提示条（antd 1010 起、插件 1002、message 2020），
                 否则沉浸里点细纲/时间线/插件/外观全开在沉浸层底下看不见；
                 fab(1000) 仍盖住顶栏(80)与悬浮球(890)。 */
              zIndex: DS_Z.fab,
              background: THEME.bg,
              overflow: 'hidden',
            }
          : {
              position: 'relative',
              height: '100%',
              background: THEME.bg,
              borderRadius: 8,
              overflow: 'hidden',
            }
      }
    >
      {/* 氛围背景场：封面柔焦或内置渐变（无封面不灰死）；强度封顶+纸面实底守对比 */}
      {worldBackdropEnabled && (() => {
        const coverUrl = (currentNovel as any)?.coverUrl || (currentNovel as any)?.cover_url;
        const effective = effectiveAtmosphereSource(atmosphere.source, Boolean(coverUrl), Boolean(atmosphereCustomImg));
        const isCover = effective === 'cover' && Boolean(coverUrl);
        const isCustom = effective === 'custom' && Boolean(atmosphereCustomImg);
        const isImage = isCover || isCustom;
        return (
          <div
            className={isImage ? 'ds-world-backdrop' : 'ds-world-backdrop ds-atmosphere-gradient'}
            data-testid="world-backdrop"
            data-atmosphere={effective}
            aria-hidden="true"
            style={{
              backgroundImage: isCustom
                ? `url("${atmosphereCustomImg}")`
                : isCover
                  ? `url("${String(coverUrl).replace(/"/g, '%22')}")`
                  : atmosphereOption(effective).gradient || undefined,
              ...(isImage ? {
                backgroundPosition: `${atmosphere.frame.posX}% ${atmosphere.frame.posY}%`,
                backgroundSize: `${atmosphere.frame.scale}% auto`,
                filter: `blur(${atmosphere.frame.blur}px) brightness(${1 - (atmosphere.frame.darken || 0) / 100})`,
                transform: 'scale(1.08)',
              } : {}),
              ['--ds-atmosphere-opacity' as any]: atmosphereOpacity(effective, atmosphere.intensity, isDark),
            }}
          />
        );
      })()}
      {atmosphereDragOver && (
        <div data-testid="atmosphere-drop-overlay" style={{
          position: 'absolute', inset: 12, zIndex: 60, pointerEvents: 'none',
          border: '2px dashed var(--ds-accent)', borderRadius: 12,
          background: 'var(--ds-accent-soft)', display: 'flex',
          alignItems: 'center', justifyContent: 'center',
          fontSize: 15, color: 'var(--ds-text-primary)',
        }}>
          松开设为本作品氛围背景图
        </div>
      )}
      {/* 沉浸心流模式悬浮胶囊工具栏（鼠标离开时半透明退隐，悬停浮现） */}
      {isZenMode && (
        <div className="ds-zen-chrome" data-testid="editor-zen-chrome">
          <span
            title={cleanChapterTitle(chapterTitle) || chapterTitle || '沉浸创作'}
            style={{ fontSize: 12, color: THEME.textSecondary, whiteSpace: 'nowrap', maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis' }}
          >
            {cleanChapterTitle(chapterTitle) || chapterTitle || '沉浸创作'} · {chapterStats.textCount} 字 ·{' '}
            {saveStatus === 'saving' ? '保存中…' : saveStatus === 'unsaved' ? '待保存…' : saveStatus === 'error' ? '保存失败' : '已保存'}
          </span>
          <span className="ds-zen-chrome-divider" />
          <Button
            size="small"
            type="text"
            disabled={saveStatus === 'saving'}
            onClick={() => void handleSave()}
            style={{ fontSize: 12, color: THEME.textPrimary, padding: '0 6px' }}
          >
            {saveStatus === 'saving' ? '保存中…' : '保存'}
          </Button>
          <Dropdown
            trigger={['click']}
            menu={{
              items: [
                { key: 'keep', label: '智能排版（保格式）', onClick: () => handleFormatOneClick('keep') },
                { key: 'full', label: '智能排版（段落+标点，清加粗/标题/列表，可撤销）', onClick: () => handleFormatOneClick('full') },
              ],
            }}
          >
            <Button
              size="small"
              type="text"
              aria-label="智能排版"
              style={{ fontSize: 12, color: THEME.textPrimary, padding: '0 6px' }}
            >
              智能排版
            </Button>
          </Dropdown>
          <Button
            size="small"
            type="text"
            onClick={() => setThreeTierDrawerOpen(true)}
            style={{ fontSize: 12, color: THEME.textPrimary, padding: '0 6px' }}
          >
            细纲
          </Button>
          <Button
            size="small"
            type="text"
            onClick={() => openWorldTimeline('timeline')}
            style={{ fontSize: 12, color: THEME.textPrimary, padding: '0 6px' }}
          >
            时间线
          </Button>
          <Button
            size="small"
            type="text"
            onClick={() => setPluginDrawerOpen(true)}
            style={{ fontSize: 12, color: THEME.textPrimary, padding: '0 6px' }}
          >
            插件
          </Button>
          {/* B3 密度/氛围/字号等统一收进外观浮层，胶囊不再散放 */}
          <EditorAppearancePopover
            variant="zen"
            hasCover={Boolean((currentNovel as any)?.coverUrl || (currentNovel as any)?.cover_url)}
            coverUrl={(currentNovel as any)?.coverUrl || (currentNovel as any)?.cover_url || undefined}
            novelId={novelId}
            novelTitle={currentNovel?.title}
            textColor={THEME.textPrimary}
          />
          <span className="ds-zen-chrome-divider" />
          <Button
            size="small"
            type="text"
            onClick={() => setIsZenMode(false)}
            style={{ fontSize: 12, color: THEME.accent, padding: '0 4px' }}
          >
            退出沉浸 (Esc)
          </Button>
        </div>
      )}

      {/* ==================== 中央+右侧区域（平滑平移，无 Reflow） ==================== */}
      <div
        style={{
          position: 'absolute',
          top: 0,
          bottom: 0,
          left: 0,
          right: 0,
          display: 'flex',
          overflow: 'hidden',
        }}
      >
      {/* 批3 章节目录列：编辑器内左列（260px，可折叠，沉浸模式隐藏）；
          状态与 handler 仍在本组件，目录只有一份，不再 portal 进壳侧栏。 */}
      {!isZenMode && chapterColumnOpen && (
        <div
          data-testid="editor-chapter-column"
          style={{
            width: leftColumnWidth, flexShrink: 0, height: '100%', minHeight: 0,
            display: 'flex', flexDirection: 'column',
            borderRight: '1px solid var(--ds-separator)',
            background: 'var(--ds-surface)',
            overflow: 'hidden',
          }}
        >
          {/* 左栏分段切换：章节目录｜作品资料，只换列主体，列宽/折叠/沉浸隐藏不变 */}
          <div style={{
            display: 'flex', alignItems: 'center', gap: 6,
            padding: '8px 10px 6px', flexShrink: 0,
          }}>
            <div
              role="tablist"
              aria-label="左栏切换"
              style={{
                display: 'flex', flex: 1, padding: 2, borderRadius: 8,
                background: 'var(--ds-surface-hover, var(--ds-bg-surface-hover))',
              }}
            >
              {([
                { key: 'chapters', label: '章节目录' },
                { key: 'materials', label: '作品资料' },
              ] as const).map((seg) => (
                <button
                  key={seg.key}
                  type="button"
                  role="tab"
                  aria-selected={leftSegment === seg.key}
                  data-testid={`editor-left-segment-${seg.key}`}
                  onClick={() => {
                    // 切左栏分段不动右栏（左右可同时打开）
                    handleLeftSegmentChange(seg.key);
                  }}
                  style={{
                    flex: 1, border: 'none', borderRadius: 6, padding: '4px 0',
                    fontSize: 12.5, cursor: 'pointer',
                    fontWeight: leftSegment === seg.key ? 600 : 400,
                    background: leftSegment === seg.key ? 'var(--ds-surface)' : 'transparent',
                    color: leftSegment === seg.key
                      ? 'var(--ds-text-primary)'
                      : 'var(--ds-text-secondary)',
                    boxShadow: leftSegment === seg.key ? 'var(--ds-shadow-sm, 0 1px 2px rgba(0,0,0,0.08))' : 'none',
                  }}
                >
                  {seg.label}
                </button>
              ))}
            </div>
            {/* B1 目录自动更新开关迁到目录列头（原正文纸面浮字已移出） */}
            <AutoRefreshToggle compact />
            <button
              type="button"
              aria-label="收起左栏"
              title="收起左栏"
              onClick={() => setChapterColumnOpen(false)}
              style={{
                width: 24, height: 24, border: 'none', borderRadius: 6, flexShrink: 0,
                background: 'transparent', color: 'var(--ds-text-tertiary)', cursor: 'pointer',
                display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 13,
              }}
            >‹</button>
          </div>
          {/* 两边保持挂载（display 隐藏而非卸载）：保住目录搜索/改名/滚动与资料树展开态 */}
          {/* 目录列只让内部虚拟列表滚：外层 overflowY auto 会多出一条滚动条（双滚动条） */}
          <div style={{
            flex: 1, minHeight: 0, overflow: 'hidden',
            display: leftSegment === 'chapters' ? 'flex' : 'none',
            flexDirection: 'column',
          }}>
        <SidebarDirectory
          treeData={treeData}
          chapterList={chapterList}
          selectedChapter={selectedChapter}
          onSelectChapter={handleSelectChapter}
          onAddChapter={handleAddChapter}
          onDeleteChapter={handleDeleteChapter}
          onRenameChapter={handleRenameChapter}
          onReorderChapters={handleReorderChapters}
          lastDeletedTitle={lastDeletedChapter?.title}
          onRestoreDeleted={handleRestoreLastDeleted}
          novelId={String(activeNovelId || '')}
          onChaptersRestored={handleChaptersRestored}
          theme={THEME}
        />
          </div>
          <div style={{
            flex: 1, minHeight: 0, overflow: 'hidden',
            display: leftSegment === 'materials' ? 'flex' : 'none',
            flexDirection: 'column',
          }}>
            {materialsEverOpened && (
            <Suspense fallback={null}>
            <WorkMaterialsTree
              novelId={String(activeNovelId || '')}
              active={leftSegment === 'materials'}
              theme={THEME}
              currentChapterId={localChapterId || selectedChapter || undefined}
              currentChapterIndex={currentChapterIndex}
              onOpenOutlinePanel={openOutlinePanelFromMaterials}
              onOpenWorldTimeline={openWorldTimeline}
              onOpenThreeTier={() => setThreeTierDrawerOpen(true)}
                  onPeekEntity={handlePeekEntity}
              onCreateEntitySink={handleCreateEntitySink}
              onJumpToOccurrence={handleJumpToOccurrence}
              onOpenStateDelta={() => { setStateDeltaTab('check'); setStateDeltaDrawerOpen(true); }}
            />
            </Suspense>
            )}
          </div>
        </div>
      )}
      {!isZenMode && chapterColumnOpen && (
        <div
          data-testid="editor-left-column-resizer"
          title="拖拽调整左栏宽度，双击恢复默认 260px"
          onDoubleClick={() => setLeftColumnWidth(260)}
          onMouseDown={(e) => {
            if (e.button !== 0) return;
            e.preventDefault();
            const startX = e.clientX;
            const startWidth = leftColumnWidth;
            document.documentElement.classList.add('ds-resizing');
            const onMouseMove = (ev: MouseEvent) => {
              setLeftColumnWidth(Math.max(200, Math.min(480, startWidth + ev.clientX - startX)));
            };
            const onMouseUp = () => {
              document.documentElement.classList.remove('ds-resizing');
              window.removeEventListener('mousemove', onMouseMove);
              window.removeEventListener('mouseup', onMouseUp);
            };
            window.addEventListener('mousemove', onMouseMove);
            window.addEventListener('mouseup', onMouseUp);
          }}
          style={{ width: 4, cursor: 'col-resize', flexShrink: 0, background: 'transparent' }}
          onMouseEnter={(e) => { (e.currentTarget as HTMLElement).style.background = 'var(--ds-accent-soft)'; }}
          onMouseLeave={(e) => { (e.currentTarget as HTMLElement).style.background = 'transparent'; }}
        />
      )}
      {!isZenMode && !chapterColumnOpen && (
        <button
          type="button"
          data-testid="editor-chapter-column-open"
          aria-label={leftSegment === 'materials' ? '展开作品资料' : '展开章节目录'}
          title={leftSegment === 'materials' ? '展开作品资料' : '展开章节目录'}
          onClick={() => {
            // 展开左栏不动右栏（左右可同时打开）
            setChapterColumnOpen(true);
          }}
          style={{
            width: 28, flexShrink: 0, height: '100%', border: 'none',
            borderRight: '1px solid var(--ds-separator)', background: 'var(--ds-surface)',
            color: 'var(--ds-text-tertiary)', cursor: 'pointer', fontSize: 13,
            writingMode: 'vertical-rl', letterSpacing: '0.2em', padding: '12px 0',
          }}
        >{leftSegment === 'materials' ? '作品资料' : '章节目录'} ›</button>
      )}
      {/* ==================== 中央编辑区 ==================== */}
      <div
        data-testid="editor-central-column"
        style={{
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          minWidth: bothColumnsOpen ? 240 : (!isZenMode && !workbenchCollapsed ? 320 : 420),
          overflow: 'hidden',
          position: 'relative',
          /* AI 面板避让：面板默认右下锚定（未拖动/非居中/球不在左）时，
             正文区按面板有效宽 + 18px 边距让位，不再盖住 41% 正文；
             <=1400px 面板被 CSS 钳到 480px，这里同口径。用户拖走面板后
             不强制让位（位置是用户自己定的）。 */
          marginRight:
            !isZenMode && assistantOpen && assistantFloatMode === 'panel' && !assistantPanelPos &&
            !(assistantBallPos && assistantBallPos.x + 26 < viewportWidth / 2)
              ? Math.min(
                  Math.min(
                    computeEffectivePanelWidth(aiPanelWStore, chatListWidthFor(assistantSidebarCollapsed, viewportWidth), viewportWidth),
                    880,
                    Math.max(360, viewportWidth - 24),
                    viewportWidth <= 1400 ? 480 : 880,
                  ) + 18,
                  Math.max(0, Math.floor(viewportWidth * 0.46)),
                )
              : 0,
          transition: 'margin-right 0.25s ease',
        }}
      >
        {narrowBothOpen && (
          <div data-testid="editor-narrow-both-open-hint" style={{ flexShrink: 0, padding: '4px 10px', fontSize: 12, color: 'var(--ds-text-secondary)', background: 'var(--ds-surface-hover, transparent)', textAlign: 'center' }}>
            窗口较窄，左右两栏已同时打开，正文变窄；可拖栏边调宽，或手动关一栏
          </div>
        )}
        {/* 正文专属浮动查找与替换栏 */}
        <EditorFindReplaceBar
          open={findReplaceOpen}
          focusSignal={findFocusSignal}
          replaceSignal={replaceSignal}
          editor={editor}
          novelId={activeNovelId ? String(activeNovelId) : undefined}
          onClose={() => setFindReplaceOpen(false)}
          onChanged={debouncedSetUnsaved}
          onBookReplaced={() => {
            if (activeNovelId && selectedChapter && editor) {
              void useNovelStore.getState().loadChapters(activeNovelId).then(() =>
                loadChapterContent(editor, String(selectedChapter)),
              );
            }
          }}
        />
        {/* --- 顶部工具栏（P1-2 专注模式真隐藏，只留正文与胶囊） --- */}
        {!isZenMode && (
        <div style={{ position: 'relative', flexShrink: 0 }}>
          <EditorToolbar
          editor={editor}
          theme={THEME}
          isDark={isDark}
          novels={novels}
          currentNovel={currentNovel}
          novelId={novelId}
          chapterTitle={chapterTitle}
          setChapterTitle={setChapterTitle}
          currentChapterIndex={currentChapterIndex}
          saveStatus={saveStatus}
          handleSave={handleSave}
          onFormatOneClick={handleFormatOneClick}
          onExtractEntities={handleManualExtract}
          extractingEntities={wbAnalyzing}
          hasCover={Boolean((currentNovel as any)?.coverUrl || (currentNovel as any)?.cover_url)}
          coverUrl={(currentNovel as any)?.coverUrl || (currentNovel as any)?.cover_url || undefined}
          novelTitle={currentNovel?.title}
          onToggleZenMode={handleToggleZenMode}
          isZenMode={isZenMode}
          setPolicyPanelOpen={setPolicyPanelOpen}
          setCurrentNovel={setCurrentNovel}
          addNovel={addNovel}
          loadChapters={loadChapters}
          setSelectedChapter={setSelectedChapter}
          setLocalChapterId={setLocalChapterId}
          setLoadedChapterId={setLoadedChapterId}
          setSaveStatus={setSaveStatus}
          onOpenWorkbench={() => {
            // 入口名是「AI 成文工作台」就直达成文页：不清 view 会把上次
            // 的大纲管理原样重开（入口语义对齐；左右栏可同时打开，不收左栏）
            setWorkbenchView('workbench');
            setWorkbenchCollapsed(false);
          }}
          onOpenPluginExtensions={() => setPluginDrawerOpen(true)}
          onOpenWriteStream={() => setWriteModalOpen(true)}
          onOpenMicroAesthetic={() => setMicroAestheticDrawerOpen(true)}
          onOpenInspiration={() => setInspirationDrawerOpen(true)}
          onOpenSnapshots={() => setSnapshotDrawerOpen(true)}
          onOpenFindReplace={openFindReplace}
          contextEnabled={contextEnabled}
          setContextEnabled={setContextEnabled}
          contextCharCount={contextCharCount}
          setContextCharCount={setContextCharCount}
          contextChapterCount={contextChapterCount}
          setContextChapterCount={setContextChapterCount}
          chapterId={localChapterId || undefined}
        />
        </div>
        )}
        {/* 抽取设定进度条：固定在工具栏下方，正文滚到哪都看得见（2026-12-21 用户：看不到进度） */}
        {wbAnalyzing && (
          <div
            data-testid="entity-extract-waiting"
            style={{ flexShrink: 0, display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', padding: '6px 12px', fontSize: 12, color: THEME.textSecondary, borderBottom: `1px solid ${THEME.border}`, background: 'var(--ds-surface-hover, transparent)' }}
          >
            <span style={{ fontWeight: 600, color: THEME.textPrimary }}>
              抽取设定中：{wbElapsed < 5 ? '扫描本章正文' : wbElapsed < 40 ? '识别新人物与世界观' : '整理清单（模型较慢，请稍候）'}
            </span>
            <span>已等 {wbElapsed} 秒 · 120 秒无返回自动取消</span>
            <span style={{ flex: '0 1 220px', height: 6, borderRadius: 3, background: 'var(--ds-border, #e5e5e5)', overflow: 'hidden' }}>
              <span style={{ display: 'block', height: '100%', width: `${Math.min(95, Math.round((wbElapsed / 120) * 100))}%`, background: 'var(--ds-success-500, #22a06b)', transition: 'width 1s linear' }} />
            </span>
            {wbQueueNote && <span style={{ color: 'var(--ds-warning, #d48806)' }}>{wbQueueNote}</span>}
            <Button size="small" danger onClick={() => wbAbortRef.current?.abort()}>
              取消抽取
            </Button>
          </div>
        )}

        {/* AI 续写状态条：固定工具栏下方整行，不浮正文上压标题（2026-12-21 用户截图） */}
        <ChapterWriteStreamBar
          writeStreamState={writeStreamState}
          theme={THEME}
          onStop={stopWriteStream}
          onResume={resumeWriteStream}
          onUndo={undoWriteStream}
          onAdopt={adoptWriteStream}
          onDiscard={discardWriteStream}
        />

        {/* 上下文关联面板已并入上方工具栏行尾（2026-09-30）：正文上方不再占独立一行 */}

        {/* --- 编辑器区域 --- */}
        <div
          ref={editorScrollRef}
          className="ds-mobile-editor-paper ds-editor-scroll"
          style={{
            flex: 1,
            overflow: 'auto',
            paddingTop: isZenMode ? 56 : 16,
            paddingLeft: 20,
            paddingRight: 20,
            paddingBottom: 40,
            // 光标滚入视野（Ctrl+End/查找定位）时底部留出体检条高度，不贴边半行
            scrollPaddingBottom: 72,
            transition: 'padding 0.3s ease',
          }}
        >
          {/* P0-6 纸面：限宽居中（默认 760px ≈ 42 字/行，档位在外观浮层）；
              B3 字号/纸面背景经 readingPrefs 写到纸面变量与 data 属性 */}
          <div
            className="ds-editor-paper"
            data-testid="editor-paper"
            data-paper-theme={readingPrefs.themeMode === 'follow' ? undefined : readingPrefs.themeMode}
            style={{
              minHeight: '100%',
              // 纸面底部外边距：滚动容器 padding-bottom 在部分引擎不计入可滚高度，
              // 留白记在纸面身上，滚到底最后一行+翻章脚注完整露出、不贴体检条
              marginBottom: 40,
              maxWidth: paperMaxWidth ?? undefined,
              ['--ds-editor-font-size' as any]: `${readingPrefs.fontSize}px`,
            }}
          >
            {/* 标题一行式（番茄作家后台同款，2026-12-21 用户定）：
                第 [章号] 章 [章名输入框] [字数/30]，靠左与正文左边缘对齐。
                章号点开仍是原来的「移动到第几章」弹窗，功能不变。 */}
            <div className="ds-chapter-title-row">
              <Popover
                trigger="click"
                open={moveChapterOpen}
                onOpenChange={(open) => { setMoveChapterOpen(open); if (open) setMoveChapterTarget(String(currentChapterIndex || '')); }}
                content={(
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <span style={{ fontSize: 13 }}>移动到第</span>
                    <Input
                      size="small"
                      style={{ width: 64, textAlign: 'center' }}
                      value={moveChapterTarget}
                      onChange={(e) => setMoveChapterTarget(e.target.value.replace(/\D/g, ''))}
                      onPressEnter={() => void handleMoveChapterTo(parseInt(moveChapterTarget, 10))}
                      aria-label="移动到第几章"
                    />
                    <span style={{ fontSize: 13 }}>章</span>
                    <Button size="small" type="primary"
                      onClick={() => void handleMoveChapterTo(parseInt(moveChapterTarget, 10))}>
                      确认
                    </Button>
                  </div>
                )}
              >
                <button
                  type="button"
                  className="ds-chapter-eyebrow"
                  data-testid="chapter-eyebrow"
                  title="点击调整本章在目录中的位置（也可直接在目录拖拽排序）"
                >
                  {currentChapterIndex > 0 ? `第 ${currentChapterIndex} 章` : '未选章节'}
                </button>
              </Popover>
              <Input
                className="ds-chapter-title-input"
                variant="borderless"
                data-testid="chapter-title-input"
                value={displayChapterTitle}
                onChange={(e) => {
                  setChapterTitle(e.target.value);
                  // P0-1：标题改动同样 bump 内容版本，否则保存飞行回包可能把标题改动标成已保存
                  notifyContentChanged();
                }}
                onBlur={() => {
                  // 智能去重：失焦时智能剥离手误输入的重复前缀（如"第1章 "、"Chapter 1 "等），保留作者本意
                  const cleaned = cleanChapterTitle(chapterTitle);
                  if (cleaned && cleaned !== chapterTitle) {
                    setChapterTitle(cleaned);
                    notifyContentChanged();
                  }
                }}
                placeholder="请输入标题"
                style={{ flex: 1, minWidth: 0 }}
              />
              <span
                className="ds-chapter-title-count"
                data-testid="chapter-title-count"
                title={displayChapterTitle.length > 30 ? `章名已超 ${displayChapterTitle.length - 30} 字` : undefined}
                style={displayChapterTitle.length > 30 ? { color: 'var(--ds-status-error-fg, #d9534f)', opacity: 1 } : undefined}
              >
                {displayChapterTitle.length}/30
                {displayChapterTitle.length > 30 ? ` · 超${displayChapterTitle.length - 30}字` : ''}
              </span>
            </div>

            {/* 双流派融合②③：AI 改动留痕条——改完立刻能对比、能回滚，
                而不是改完就融进正文再也找不出哪段是 AI 写的 */}
            <AiChangeBar
              theme={THEME}
              snapshot={aiChangeSnapshots[aiChangeSnapshots.length - 1] ?? null}
              onRollback={() => rollbackLastAiChange()}
              onDismiss={() => dismissAiChange()}
            />

            {/* B1 抽取入口已迁工具栏创作组「抽取新设定」；纸面只留条件结果卡，
                撤销写入跟着结果走（写入后才出现，可关闭放弃撤销） */}
            {wbLastCreated && !wbResult && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, fontSize: 12, color: THEME.textTertiary }}>
                <span>已写入 {wbLastCreated.count} 项新设定</span>
                <Button
                  size="small"
                  type="link"
                  data-testid="entity-writeback-undo-btn"
                  loading={wbUndoing}
                  onClick={() => void handleUndoWriteback()}
                  style={{ paddingInline: 4 }}
                >
                  撤销上次写入（{wbLastCreated.count}）
                </Button>
                <Button size="small" type="text" onClick={() => setWbLastCreated(null)} style={{ paddingInline: 4 }}>
                  知道了
                </Button>
              </div>
            )}
            {wbResult && (
              <EntityWritebackCard
                theme={THEME}
                characters={wbResult.characters}
                worldNodes={wbResult.worldNodes}
                existingSkipped={wbResult.existingSkipped}
                submitting={wbSubmitting}
                onWriteback={handleWriteback}
                onDismiss={() => setWbResult(null)}
              />
            )}

            {/* 编辑器区域 + 内联AI浮层 */}
            <div style={{ position: 'relative' }}>
              {/* T-475：这个章节在外部被改过 ⇒ 中性提示 + 重新载入；绝不静默覆盖正文 */}
              <ExternalChangeBanner
                chapterId={selectedChapter ? String(selectedChapter) : null}
                getCurrentText={() => editor?.getText() ?? ''}
                onReload={() => {
                  const reloadNovelId = activeNovelId;
                  const reloadChapterId = selectedChapter;
                  if (!reloadNovelId || !reloadChapterId || !editor) return;
                  void (async () => {
                    try {
                      await useNovelStore.getState().loadChapters(reloadNovelId);
                      await loadChapterContent(editor, String(reloadChapterId));
                      message.success('已重新载入');
                    } catch (err) {
                      console.warn('[ChapterEditor] 重新载入外部改动失败:', err);
                      message.error('重新载入失败，请稍后再试');
                    }
                  })();
                }}
              />
              {!editorReady ? (
                <div style={{ padding: '40px 0' }}>
                  <Skeleton active title={{ width: '40%' }} paragraph={{ rows: 8, width: ['100%', '98%', '96%', '94%', '100%', '98%', '96%', '94%'] }} />
                </div>
              ) : pageLoading ? (
                <div style={{ textAlign: 'center', padding: '60px 0', color: THEME.textTertiary }}>
                  加载中...
                </div>
              ) : chaptersLoad.status === 'error' && chapterList.length === 0 ? (
                <div data-testid="chapters-load-error" style={{ textAlign: 'center', padding: '60px 24px', color: THEME.textSecondary }}>
                  <div style={{ fontSize: 15, fontWeight: 600, color: THEME.textPrimary, marginBottom: 8 }}>章节列表加载失败</div>
                  <div style={{ fontSize: 13, marginBottom: 16 }}>没能确认这本书有没有章节，先别新建——重试加载成功后再继续。</div>
                  <button type="button" onClick={() => { const nid = String(novelId || currentNovel?.id || ''); if (!nid) return; hydratedNovelIdRef.current = ''; setChaptersLoad({ novelId: nid, status: 'loading' }); setPageLoading(true); loadChapters(nid).then((ok) => { if (ok === false) { setChaptersLoad({ novelId: nid, status: 'error' }); setPageLoading(false); } else setChaptersLoad({ novelId: nid, status: 'ready' }); }).catch(() => { setChaptersLoad({ novelId: nid, status: 'error' }); setPageLoading(false); }); }}
                    style={{ padding: '8px 20px', borderRadius: 8, border: 'none', background: 'var(--ds-accent)', color: 'var(--ds-on-accent, #fff)', cursor: 'pointer', fontSize: 13 }}>重试加载章节</button>
                </div>
              ) : chapterList.length === 0 ? (
                <ChapterEmptyState
                  theme={THEME}
                  onAddChapter={handleAddChapter}
                />
              ) : (
                <>
                  {/* 空章引导：一行指路即可——大纲在右栏、作品资料在左栏，
                      不再放与左右栏重复的「看大纲/看作品资料」按钮（2026-12-20 截图） */}
                  {!isZenMode && loadedChapterId && String(loadedChapterId) === String(selectedChapter) && !(chapterList.find((c) => c.key === String(selectedChapter))?.wordCount) && !(currentChapterText || '').trim() && (
                    <div
                      data-testid="empty-chapter-guide"
                      style={{
                        padding: '8px 12px', marginBottom: 10, borderRadius: 8,
                        border: '1px dashed var(--ds-border)',
                        background: 'var(--ds-surface-secondary)',
                        fontSize: 12.5, color: THEME.textSecondary,
                      }}
                    >
                      这一章还是空的——大纲在右栏，人设/世界观在左栏「作品资料」；或直接在下方开始写，工具栏「AI 续写」可帮你起头。
                    </div>
                  )}
                  <EditorContent
                    editor={editor}
                    style={{ minHeight: 500 }}
                  />
                </>
              )}

              {/* ===== 内联AI操作浮层（首次选区出现才加载挂载） ===== */}
              {inlinePopupEverVisible && (
              <Suspense fallback={null}>
              <InlineAIPopup
                editor={editor}
                theme={THEME}
                isDark={isDark}
                popup={inlineAIPopup}
                result={inlineAIResult}
                setResult={setInlineAIResult}
                handleInlineAI={handleInlineAI}
                onStop={stopInlineAI}
                applyInlineResult={applyInlineResult}
                onOpenLoreSinker={handleOpenLoreSinker}
                onOpenTabooSinker={handleOpenTabooSinker}
                onSaveToInspiration={handleSaveToInspiration}
                matchedEntity={matchedEntity}
                onPeekEntity={handlePeekEntity}
                onSendToChat={handleSendSelectionToChat}
                lockedText={lockedSelectedText}
                onToggleLock={handleToggleLock}
                contextNote={contextEnabled
                  ? '本轮将带选区 + 前文 + 章首 · 上下文关联已开'
                  : '本轮仅带选区 · 上下文关联已关，未带本章正文'}
              />
              </Suspense>
              )}
            </div>

            {/* 章节末尾快捷翻章与续写入口（专注模式隐藏） */}
            {!isZenMode && (
            <ChapterNavigationFooter
              selectedChapter={selectedChapter}
              chapterList={chapterList}
              currentChapterIndex={currentChapterIndex}
              handleSelectChapter={handleSelectChapter}
              handleAddChapter={handleAddChapter}
              theme={THEME}
            />
            )}
          </div>
        </div>

        {/* --- 本地体检条（只展示结果；专注模式不显；冷启动空闲帧才挂载，先占位） --- */}
        {!isZenMode && !healthStripMounted && (
          <div aria-hidden style={{ minHeight: 37, borderTop: `1px solid ${THEME.border}` }} />
        )}
        {!isZenMode && healthStripMounted && (
        <Suspense fallback={<div aria-hidden style={{ minHeight: 37 }} />}>
        <EditorHealthStrip
          chapterText={currentChapterText}
          chapterNo={currentChapterIndex}
          novelId={String(activeNovelId || '')}
          currentChapterId={selectedChapter ? String(selectedChapter) : undefined}
          openingChapterIds={chapterList.slice(0, 3).map((c) => c.key)}
          chapterCount={chapterList.length}
          totalWordCount={totalWordCount}
          shortStorySpec={
            String(currentNovel?.genre || '').includes('短篇')
              ? {
                  targetWords: 12000,
                  totalSections: Math.max(8, activeNovelChapters.length),
                  completedSections: activeNovelChapters.filter((c: any) => (c.wordCount || 0) >= 300).length,
                }
              : undefined
          }
          reserveRightForBall={
            !assistantOpen && assistantBallEdge !== 'left' &&
            !(assistantBallPos && assistantBallPos.x + 26 < viewportWidth / 2)
          }
          onApplyHealthFix={(newText, label) => applyWholeDocumentAiEdit(plainTextToHtml(newText), label)}
          theme={THEME}
        />
        </Suspense>
        )}
        {/* --- 字数统计：数据留在这里，渲染位置桥进壳的底部状态栏（全应用只有一条状态栏） --- */}
        {!isZenMode && (
        <StatusBarSlot>
          <EditorStatusBar
            chapterStats={chapterStats}
            totalWordCount={totalWordCount}
            lastModifiedAt={(() => {
              const ch = chapters.find(c => c.id === selectedChapter);
              if (ch?.updatedAt) {
                const d = new Date(ch.updatedAt);
                return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')} ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`;
              }
              return '--';
            })()}
            saveStatus={saveStatus}
            lastSavedAt={lastSavedAt}
            onSave={() => void handleSave()}
            selectedTextCount={selectedTextCount}
            lockedText={lockedSelectedText}
            theme={THEME}
          />
        </StatusBarSlot>
        )}
      </div>

      {/* ==================== 右栏工作台（AI 成文 / 大纲管理，大纲唯一住所） ==================== */}
      {!isZenMode && !workbenchCollapsed && (
        <>
          <ChapterWorkbenchResizer
            workbenchWidth={effectiveWorkbenchWidth}
            setWorkbenchWidth={setWorkbenchWidth}
            theme={THEME}
          />
          <ChapterWorkbenchPanel
            workbenchWidth={effectiveWorkbenchWidth}
            workbenchView={workbenchView}
            onSwitchWorkbenchPage={handleSwitchWorkbenchPage}
            novelId={String(novelId || currentNovel?.id || '')}
            currentNovel={currentNovel}
            localChapterId={localChapterId || ''}
            currentChapter={currentChapter}
            chapterTitle={chapterTitle}
            editor={editor}
            totalWordCount={totalWordCount}
            selectedModel={selectedModel}
            workbenchInstruction={workbenchInstruction}
            plainTextToHtml={plainTextToHtml}
            debouncedSetUnsaved={debouncedSetUnsaved}
            onCollapse={() => setWorkbenchCollapsed(true)}
            activeNovelId={activeNovelId}
            onWriteWithOutline={(item) => {
              setWorkbenchView('workbench');
              setWorkbenchCollapsed(false);
              setWorkbenchInstruction(`参考大纲【${item.title}】：\n${item.content}`);
              message.success(`已切换至 AI 成文工作台并载入大纲【${item.title}】`);
            }}
            theme={THEME}
            isDark={isDark}
            outlinePanel={
              <Suspense fallback={null}>
              <OutlineManagementPanel
                novelId={activeNovelId}
                theme={THEME}
                isDark={isDark}
                activeTab={outlinePanelTab}
                onActiveTabChange={setOutlinePanelTab}
                viewMode={outlinePanelViewMode}
                onViewModeChange={setOutlinePanelViewMode}
                createRequestSignal={outlineCreateSignal}
                onCreateRequestHandled={() => setOutlineCreateSignal(0)}
                onOpenWorldTimelineFocus={openWorldTimeline}
                onExtractSettings={handleManualExtract}
                onPeekForeshadow={(issue) => handlePeekEntity({
                  id: String(issue.fix.foreshadow_id ?? issue.id),
                  name: issue.fix.name || issue.name,
                  type: 'foreshadow',
                  status: issue.fix.status || '',
                  importance: issue.fix.importance || '',
                  description: issue.fix.description || '',
                })}
                onCreateForeshadow={() => handleCreateEntitySink('foreshadow')}
                onWriteWithOutline={(item) => {
                  setWorkbenchView('workbench');
                  setWorkbenchCollapsed(false);
                  setWorkbenchInstruction(`参考大纲【${item.title}】：\n${item.content}`);
                  message.success(`已切换至 AI 成文工作台并载入大纲【${item.title}】`);
                }}
              />
              </Suspense>
            }
          />
        </>
      )}


      {/* P2：AI 续写指令弹窗——挂在根层（右侧面板收起时也能发起续写） */}
      <ChapterContinuationModal
        open={writeModalOpen}
        onCancel={() => setWriteModalOpen(false)}
        onStart={(instruction, target) => startWriteStream(instruction, target)}
        writeInstruction={writeInstruction}
        setWriteInstruction={setWriteInstruction}
        writeTarget={writeTarget}
        setWriteTarget={setWriteTarget}
        isStreamingActive={writeStreamState.active}
        theme={THEME}
      />

      {/* ==================== 策略设置面板抽屉（首次打开才挂载） ==================== */}
      {policyEverOpened && (
      <Suspense fallback={null}>
      <PolicySettingsDrawer
        policyPanelOpen={policyPanelOpen}
        setPolicyPanelOpen={setPolicyPanelOpen}
        novelId={currentNovel?.id || novelId || ''}
        chapterId={String(currentChapter?.id || '')}
        chapterNumber={currentChapter?.order || 0}
        editor={editor}
        theme={THEME}
      />
      </Suspense>
      )}

      {/* ==================== 工业级深水区大型抽屉集群 ==================== */}
      <EditorDrawerCluster
        threeTierDrawerOpen={threeTierDrawerOpen}
        setThreeTierDrawerOpen={setThreeTierDrawerOpen}
        novelId={String(currentNovel?.id || novelId || '')}
        handleJumpToChapter={handleJumpToChapter}
        onInsertOutlinePrompt={(promptText) => {
          if (editor) {
            const html = plainTextToHtml(promptText);
            editor.chain().focus().insertContentAt(0, html).run();
            debouncedSetUnsaved();
            setThreeTierDrawerOpen(false);
          }
        }}
        microAestheticDrawerOpen={microAestheticDrawerOpen}
        setMicroAestheticDrawerOpen={setMicroAestheticDrawerOpen}
        chapterTitle={chapterTitle}
        chapterContent={editor?.getText() || ''}
        jumpToSnippet={jumpToSnippet}
        handleAestheticApplyPatch={handleAestheticApplyPatch}
        onReplaceChapterContent={(nextText) => {
          if (!editor) return;
          editor.commands.setContent(plainTextToHtml(nextText));
          void handleSave();
        }}
        localChapterId={localChapterId || ''}
        stateDeltaDrawerOpen={stateDeltaDrawerOpen}
        setStateDeltaDrawerOpen={setStateDeltaDrawerOpen}
        stateDeltaTab={stateDeltaTab}
        currentChapterIndex={currentChapterIndex}
        snapshotDrawerOpen={snapshotDrawerOpen}
        setSnapshotDrawerOpen={setSnapshotDrawerOpen}
        onRollbackContent={(newContent) => {
          if (editor) {
            editor.commands.setContent(plainTextToHtml(newContent));
            void handleSave();
          }
        }}
        worldTimelineDrawerOpen={worldTimelineDrawerOpen}
        setWorldTimelineDrawerOpen={setWorldTimelineDrawerOpen}
        worldTimelineTab={worldTimelineTab}
        worldTimelineTabSignal={worldTimelineTabSignal}
        worldTimelineFocus={worldTimelineFocus}
        onOpenFullMap={() => {
          // 完整地图改指右栏大纲管理「地理空间」页签（独立页已下线）
          setWorldTimelineDrawerOpen(false);
          openOutlinePanelFromMaterials('geography');
        }}
        onExtractSettings={() => {
          // 地图空态抽取入口：关抽屉后走既有抽取设定，确认回写后地点进图
          setWorldTimelineDrawerOpen(false);
          handleManualExtract();
        }}
        peekModalVisible={peekModalVisible}
        setPeekModalVisible={setPeekModalVisible}
        peekModalMode={peekModalMode}
        selectedEntity={selectedEntity}
        sinkInitialName={sinkInitialName}
        sinkInitialType={sinkInitialType}
        sinkContextText={sinkContextText}
        activeNovelId={String(activeNovelId)}
        theme={THEME}
        isDark={isDark}
        handleEntityCreated={handleEntityCreated}
        handleEntityUpdated={handleEntityUpdated}
        handleSendSelectionToChat={handleSendSelectionToChat}
        handleJumpToOccurrence={handleJumpToOccurrence}
        tabooModalVisible={tabooModalVisible}
        setTabooModalVisible={setTabooModalVisible}
        tabooInitialWord={tabooInitialWord}
        handleTabooSinkerSuccess={handleTabooSinkerSuccess}
      />

      {/* V22.7: DraftPreviewPanel（含 TrustDialog 审批）已全局单挂载于 MainLayout，此处不再重复渲染 */}

      {/* TipTap 编辑器样式 */}
      <ChapterEditorStyles theme={THEME} />

      {pluginEverOpened && (
      <Suspense fallback={null}>
      <EditorPluginDrawer
        open={pluginDrawerOpen}
        onClose={() => setPluginDrawerOpen(false)}
        editor={editor}
        novelId={String(currentNovel?.id || novelId || '')}
        novelTitle={currentNovel?.title || ''}
        novelSummary={currentNovel?.description || ''}
        chapterId={String(localChapterId || '')}
        chapterTitle={chapterTitle}
        onAfterApply={() => debouncedSetUnsaved()}
        plainTextToHtml={plainTextToHtml}
      />
      </Suspense>
      )}

      {/* 素材箱（灵感/本章备忘/手机备忘，按需加载） */}
      <Suspense fallback={null}>
        <InspirationSelectorDrawer
          theme={THEME}
          isDark={isDark}
          open={inspirationDrawerOpen}
          onClose={() => setInspirationDrawerOpen(false)}
          novelId={currentNovel?.id}
          chapterTitle={chapterTitle}
          chapterContent={editor?.getText?.() || ''}
          onInsertToEditor={(text) => {
            if (editor) {
              const html = plainTextToHtml(text);
              editor.chain().focus().insertContent(html).run();
              debouncedSetUnsaved();
            }
          }}
          onSent={handleInspirationSent}
          memo={{
            memos,
            setMemos,
            memoInput,
            setMemoInput,
            memoTag,
            setMemoTag,
            memoFilter,
            setMemoFilter,
            selectedChapter,
          }}
          mobileMemo={{
            currentChapterId: localChapterId || undefined,
            onInsertToEditor: handleInsertMemoToEditor,
          }}
        />
      </Suspense>



      </div>
    </div>
  );
}

export default function ChapterEditor() {
  return (
    <SafeErrorBoundary title="章节编辑器工作区保护">
      <ChapterEditorInner />
    </SafeErrorBoundary>
  );
}

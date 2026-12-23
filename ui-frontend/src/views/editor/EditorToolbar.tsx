/**
 * EditorToolbar.tsx — 编辑器顶部工具栏（B2 四组收敛）
 *
 * 导航（作品选择器；回书架走顶部「主页」标签，工具栏不再放返回箭头）│ 创作（AI续写/上下文/抽取新设定/平台预设；大纲入口只留左栏资料树一行）
 * │ 编辑（查找/智能排版/撤销重做）      视图（外观Aa/专注）
 * │ 交付（审稿/导出/定稿）│ 工具（低频菜单）+ 保存异常态圆点
 * 2026-12-20 菜单合并线A：加粗/斜体/对齐/列表下线（网文正文不用，Ctrl+B/I 仍可用）；
 * 版本记录下线只留工具菜单「章节快照」；定稿先保存；检查剧情漏洞/句段节奏并入审稿菜单；
 * 工具菜单删梗建议/手机备忘/推演模拟/划段3改法/目录自动更新/格式，插件无插件隐藏。
 * 标题在纸面眉题区；保存常态只在底栏，异常态工具栏圆点可点重试；
 * Aa 浮层只留字号/行宽/纸面；字体/氛围开关/界面密度在设置页。
 *
 * 标签可发现性（2026-12-19）：图标猜不出的常用动作带文字标签，按工具栏
 * 实际宽度分档收起（视口 1600 时工具栏仅约 1330、1280 时约 1010、900 时
 * 约 630，旧阈值 1150/1480/1600 使标签在真实布局里几乎永不出现）：
 * 核心项（AI续写/审稿/导出/工具）≥600 带字，外观「Aa外观」≥980，
 * 次要项（上下文/查找/排版/专注/抽取设定）≥1240 带字；撤销/重做/加粗/
 * 等通用图标保留纯图标 + tooltip + aria-label。窄宽被折叠
 * 的动作进「工具」菜单（带文字），不横滚、不裁切。
 */
import { useState, useRef, useEffect, lazy, Suspense } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Button,
  Dropdown,
  Tooltip,
  Select,
  message,
  Popover,
  Modal,
  Spin,
  Tag,
  Space,
} from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import { runPersonaReview } from '@/api/creative';
import { readStoredGenerationStrategy } from './enhancementTypes';
import {
  UndoOutlined,
  RedoOutlined,
  SafetyOutlined,
  AppstoreOutlined,
  DownOutlined,
  ExportOutlined,
  HistoryOutlined,
  SafetyCertificateOutlined,
  FormatPainterOutlined,
  FileTextOutlined,
  BulbOutlined,
  CopyOutlined,
  RobotOutlined,
  FileMarkdownOutlined,
  SearchOutlined,
  FullscreenOutlined,
  EyeOutlined,
  DatabaseOutlined,
  LinkOutlined,
} from '@ant-design/icons';
import { useNovelStore } from '../../stores/useNovelStore';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import client, { unwrapData } from '@/api/client';
import { PlatformPresetDropdown } from './PlatformPresetDropdown';
import type { ThemeColors } from './editorTypes';
/* 冷启动分帧（2026-12-23）：关着的重抽屉/弹窗改按需加载+首次打开才挂载，
   不进编辑器首帧 chunk 解析（M2 967 行/导出 1427 行/体检 1524 行） */
const M2ControlDrawer = lazy(() => import('./M2ControlDrawer'));
const ExportModal = lazy(() => import('./ExportModal'));
const GuardPanel = lazy(() => import('./GuardPanel'));
import EditorBottomDock from './components/EditorBottomDock';
import ContextLinkBar from './components/ContextLinkBar';
import ChapterPublishControls from './components/ChapterPublishControls';
import { ReadingArticle } from '../reader/ReadingArticle';
import { resolveReadingTheme, useReadingPrefs } from '../reader/readingPrefs';
import { useSettingsStore } from '@/stores/useSettingsStore';
import EditorAppearancePopover from './components/EditorAppearancePopover';
import { writeClipboardText } from '@/components/ai/messageClipboard';

/* 工具栏悬停提示统一口径（2026-12-21 用户截图）：文字精简到一两行、
   框宽限 280、位置在按钮上方（工具栏靠上时默认翻到下方会压住章节标题）、
   停留 0.45 秒才出，快速划过不闪黑框。 */
const TOOLBAR_TIP = {
  placement: 'top' as const,
  mouseEnterDelay: 0.45,
  styles: { root: { maxWidth: 280 }, container: { padding: '6px 10px', fontSize: 12, lineHeight: 1.5 } },
};

/* ========== Props 接口 ========== */

interface EditorToolbarProps {
  editor: any;
  theme: ThemeColors;
  isDark: boolean;
  // 作品数据
  novels: any[];
  currentNovel: any;
  novelId: string | undefined;
  // 章节状态
  setChapterTitle: (v: string) => void;
  chapterTitle?: string;
  currentChapterIndex: number;
  // 保存
  saveStatus: 'saved' | 'saving' | 'unsaved' | 'error';
  handleSave: () => Promise<void>;
  // 策略
  setPolicyPanelOpen: (v: boolean) => void;
  // 作品操作
  setCurrentNovel: (novel: any) => void;
  addNovel: (data: any) => Promise<any>;
  loadChapters: (novelId: string) => Promise<any>;
  setSelectedChapter: (v: string) => void;
  setLocalChapterId: (v: string | null) => void;
  /** P0-1 保存守卫：正文已加载章节（新建作品首章为空章，须同步标记） */
  setLoadedChapterId?: (v: string | null) => void;
  setSaveStatus: (v: 'saved' | 'saving' | 'unsaved' | 'error') => void;
  // P0-004 一键排版回调 (可选, 由 ChapterEditor 注入)
  /** 智能排版：keep=保格式（默认）/ full=段落+标点清格式 */
  onFormatOneClick?: (mode?: 'keep' | 'full') => void;
  /** B1 抽取新设定（原纸面「更新本章资料」迁入创作组） */
  onExtractEntities?: () => void;
  extractingEntities?: boolean;
  /** 当前作品是否有封面（外观浮层氛围来源；无封面走内置渐变） */
  hasCover?: boolean;
  /** 作品封面图（外观浮层氛围预览） */
  coverUrl?: string;
  novelTitle?: string;
  // 打开/展开中间 AI 成文工作台（由 ChapterEditor 注入）
  onOpenWorkbench?: () => void;
  // AI 流式续写（唯一入口在工具栏，正文上方不再重复放）
  onOpenWriteStream?: () => void;
  // 打开微观文字美学审读矩阵
  onOpenMicroAesthetic?: () => void;
  // 打开素材箱（灵感/本章备忘/手机备忘，由 ChapterEditor 注入）
  onOpenInspiration?: () => void;
  // 打开章节历史快照时光机与双栏对照 (Snapshots)
  onOpenSnapshots?: () => void;
  // 打开正文查找与替换栏 (Ctrl+F / Ctrl+H 直达替换)
  onOpenFindReplace?: (mode?: 'find' | 'replace') => void;
  // 打开微插件编辑器扩展面板（editor_panel 槽位）
  onOpenPluginExtensions?: () => void;
  // 菜单合并：风格配置并入「策略与洗稿」面板，工具菜单不再单列
  // 上下文关联（2026-09-30 从正文上方独立行移入工具栏行尾；传入即渲染）
  contextEnabled?: boolean;
  setContextEnabled?: (v: boolean) => void;
  contextCharCount?: number;
  setContextCharCount?: (v: number) => void;
  contextChapterCount?: number | null;
  setContextChapterCount?: (v: number | null) => void;
  chapterId?: string;
  onToggleZenMode?: () => void;
  isZenMode?: boolean;
}

/* ========== 主组件 ========== */

export default function EditorToolbar(props: EditorToolbarProps) {
  const {
    editor,
    theme: THEME,
    isDark,
    novels,
    currentNovel,
    novelId,
    chapterTitle: propChapterTitle,
    setChapterTitle,
    currentChapterIndex,
    saveStatus,
    handleSave,
    setPolicyPanelOpen,
    setCurrentNovel,
    addNovel,
    loadChapters,
    setSelectedChapter,
    setLocalChapterId,
    setLoadedChapterId,
    setSaveStatus,
    onFormatOneClick,
    onExtractEntities,
    extractingEntities,
    hasCover,
    coverUrl,
    novelTitle,
    onOpenWorkbench,
    onOpenWriteStream,
    onOpenInspiration,
    onOpenSnapshots,
    onOpenFindReplace,
    onOpenPluginExtensions,
    onOpenMicroAesthetic,
    contextEnabled,
    setContextEnabled,
    contextCharCount,
    setContextCharCount,
    contextChapterCount,
    setContextChapterCount,
    chapterId,
    isZenMode,
    onToggleZenMode,
  } = props;
  const navigate = useNavigate();

  /* ---- 自适应分布：随工具栏可用宽度动态折叠次要控件，避免多面板展开时按钮重叠 ---- */
  const toolbarRef = useRef<HTMLDivElement>(null);
  const [toolbarWidth, setToolbarWidth] = useState<number>(Number.POSITIVE_INFINITY);

  useEffect(() => {
    const el = toolbarRef.current;
    if (!el) return;
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width ?? 0;
      setToolbarWidth(width);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);


  /* 标签分档（按工具栏实际宽度，量测见文件头）：短标签（大纲/排版/
     抽取设定，aria 与 tooltip 仍用全称）+ 收紧内边距后，1240 起全标签
     可容纳；600–1240 核心项带字、次要项纯图标；<600 核心项也收为纯图标（工具菜单内仍带字），
     导出/工具/标记定稿带字，其余折进「工具」菜单。 */
  const coreTextVisible = toolbarWidth >= 600;
  /* 铁律严查B：极窄工具栏（右栏工作台+左树同开）左组 overflow hidden 会把
     AI续写/智能排版裁掉且无补位=静默消失。极窄时这两项收进工具菜单，工具栏不再渲染半截图标。 */
  const ultraNarrow = toolbarWidth < 560;
  const btnTextVisible = toolbarWidth >= 1240;
  const appearanceTextVisible = toolbarWidth >= 980;
  /* 标签按钮统一内边距：antd small 默认偏宽，收紧后全标签才装得下 */
  const labelBtnStyle = { color: THEME.textSecondary, flexShrink: 0, padding: '0 5px', gap: 3 } as const;
  const labelSpan = (text: string) => <span style={{ fontSize: 13 }}>{text}</span>;
  const dropArrow = <DownOutlined style={{ fontSize: 10, marginLeft: 2 }} />;
  /* 菜单项两行式：名称 + 一句「查什么/与相邻项区别」，重叠项靠说明划清 */
  const menuLabel = (name: string, desc?: string) => (
    <span style={{ display: 'inline-block', lineHeight: 1.35, padding: '1px 0' }}>
      <span style={{ fontSize: 13 }}>{name}</span>
      {desc ? <span style={{ display: 'block', fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{desc}</span> : null}
    </span>
  );

  /* 扩展工具（微插件）入口常驻：没装插件时也显示，点开抽屉明示「还没装」
     并给去插件工坊的按钮（能力缺失不静默消失）；装了则说明文案换成已装。
     插件增删事件同步刷新说明。 */
  const [hasEditorPlugins, setHasEditorPlugins] = useState(false);
  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const resp: any = await client.get('/plugins/workbench/installed', { params: { slot: 'editor_panel' } });
        const raw = unwrapData(resp);
        if (!cancelled) setHasEditorPlugins(Array.isArray(raw) && raw.length > 0);
      } catch {
        if (!cancelled) setHasEditorPlugins(false);
      }
    };
    void load();
    const onChanged = () => void load();
    window.addEventListener('libai:micro-plugins-changed', onChanged);
    return () => { cancelled = true; window.removeEventListener('libai:micro-plugins-changed', onChanged); };
  }, []);
  const [m2DrawerOpen, setM2DrawerOpen] = useState(false);
  const [exportModalOpen, setExportModalOpen] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [contextSettingsOpen, setContextSettingsOpen] = useState(false);
  const [readingPrefs, updateReadingPrefs] = useReadingPrefs();
  const globalTheme = useSettingsStore((s) => s.theme);
  const [guardPanelOpen, setGuardPanelOpen] = useState(false);
  const [m2EverOpened, setM2EverOpened] = useState(false);
  useEffect(() => { if (m2DrawerOpen) setM2EverOpened(true); }, [m2DrawerOpen]);
  const [exportEverOpened, setExportEverOpened] = useState(false);
  useEffect(() => { if (exportModalOpen) setExportEverOpened(true); }, [exportModalOpen]);
  const [guardEverOpened, setGuardEverOpened] = useState(false);
  useEffect(() => { if (guardPanelOpen) setGuardEverOpened(true); }, [guardPanelOpen]);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [reviewLoading, setReviewLoading] = useState(false);
  const [reviewElapsed, setReviewElapsed] = useState(0);
  const reviewAbortRef = useRef<AbortController | null>(null);
  useEffect(() => {
    if (!reviewLoading) { setReviewElapsed(0); return; }
    const start = Date.now();
    const t = window.setInterval(() => setReviewElapsed(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => window.clearInterval(t);
  }, [reviewLoading]);
  const [reviewTitle, setReviewTitle] = useState('');
  const [reviewReport, setReviewReport] = useState('');
  // P0-3 分数口径：后端结构化字段（无分=null 明示、截断/剥离思维链如实标注），
  // 前端不再由分数硬映射 S/A/B/C「过签评级」。
  const [reviewMeta, setReviewMeta] = useState<{
    overallScore: number | null; scoreStatus: string; scoreNote: string;
    truncated: boolean; reasoningStripped: boolean; fallback: boolean;
  } | null>(null);

  /* 导出前先保存：快速导出/导出弹窗读的都是后端已保存正文，有未保存改动
     直接导会导出旧版还报成功。保存失败（handleSave 抛错）就取消导出明示。
     保存飞行中又打字会排队再存一轮，所以循环等到状态真变 saved 为止。 */
  const saveStatusRef = useRef(saveStatus);
  saveStatusRef.current = saveStatus;
  const ensureSavedBeforeExport = async (): Promise<boolean> => {
    for (let i = 0; i < 3; i += 1) {
      if (saveStatusRef.current === 'saved') return true;
      try {
        await handleSave();
      } catch {
        return false;
      }
      await new Promise((r) => setTimeout(r, 0));
    }
    return saveStatusRef.current === 'saved';
  };

  /* 撤销/重做置灰：没历史时按钮不置灰、点了没反馈。can() 随每次事务重判。 */
  const [, setHistoryTick] = useState(0);
  useEffect(() => {
    if (!editor?.on) return undefined;
    /* 打字帧率（2026-12-23）：旧实现每事务 bump 重渲染整条工具栏（antd 树）；
       撤销/重做可用性没变就不重渲染。 */
    let lastKey = '';
    const bump = () => {
      let key = '';
      try { key = `${!!editor.can?.().undo?.()}/${!!editor.can?.().redo?.()}`; } catch { key = ''; }
      if (key === lastKey) return;
      lastKey = key;
      setHistoryTick((t) => t + 1);
    };
    bump();
    editor.on('transaction', bump);
    return () => { editor.off?.('transaction', bump); };
  }, [editor]);
  const canUndo = (() => { try { return !!editor?.can?.().undo?.(); } catch { return false; } })();
  const canRedo = (() => { try { return !!editor?.can?.().redo?.(); } catch { return false; } })();

  const downloadTextFile = (content: string, filename: string, mimeType = 'text/plain;charset=utf-8') => {
    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const handleExportCurrentChapterTxt = () => {
    const text = String(editor?.getText?.() || '').trim();
    if (!text) { message.warning('当前章节无正文内容，无法导出'); return; }
    const formatted = text.split(/\r?\n/).map((line: string) => {
      const trimmed = line.trim().replace(/^[\s\u3000\t]+/, '');
      return trimmed ? `\u3000\u3000${trimmed}` : '';
    }).filter(Boolean).join('\n\n');
    const title = propChapterTitle || '当前章节';
    downloadTextFile(`${title}\n\n${formatted}`, `${title}.txt`);
    message.success(`已导出《${title}》TXT 文件`);
  };

  const handleExportCurrentChapterMd = () => {
    const text = String(editor?.getText?.() || '').trim();
    if (!text) { message.warning('当前章节无正文内容，无法导出'); return; }
    const title = propChapterTitle || '当前章节';
    downloadTextFile(`# ${title}\n\n${text}`, `${title}.md`, 'text/markdown;charset=utf-8');
    message.success(`已导出《${title}》Markdown 文件`);
  };

  const handleExportBookTxt = async () => {
    const nid = currentNovel?.id || novelId;
    if (!nid) { message.warning('未选择作品，无法导出'); return; }
    const novelTitle = currentNovel?.title || '未命名作品';
    if (saveStatusRef.current !== 'saved') {
      message.loading({ content: '有未保存改动，正在先保存再导出...', key: 'exportBook' });
      if (!(await ensureSavedBeforeExport())) {
        message.error({ content: '保存失败，已取消导出——直接导会导出旧版。先把保存修好再导', key: 'exportBook', duration: 6 });
        return;
      }
    }
    message.loading({ content: '正在打包导出全书 TXT...', key: 'exportBook' });
    try {
      const res: any = await client.get(`/novel/${nid}/chapters`);
      const chaptersData = Array.isArray(res) ? res : (res?.data?.chapters || res?.chapters || []);
      if (!chaptersData || chaptersData.length === 0) {
        message.info({ content: '该作品暂无章节内容', key: 'exportBook' });
        return;
      }
      const sorted = [...chaptersData].sort((a, b) => (a.chapter_number || a.order || 0) - (b.chapter_number || b.order || 0));
      const chunks: string[] = [
        `《${novelTitle}》\n作者：${currentNovel?.author || '佚名'}\n简介：${currentNovel?.description || currentNovel?.synopsis || ''}\n\n====================\n\n`,
      ];
      const failedChapters: string[] = [];
      for (let i = 0; i < sorted.length; i++) {
        const ch = sorted[i];
        let chContent = ch.content || '';
        if (!chContent && ch.id) {
          try {
            const detailRes: any = await client.get(`/novel/${nid}/chapters/${ch.id}`);
            const detailData = detailRes?.data || detailRes;
            chContent = detailData?.content || '';
          } catch (e) {
            console.warn(`拉取章节 ${ch.id} 详情失败:`, e);
            failedChapters.push(ch.title || `第${i + 1}章`);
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
        const formattedPlain = plain.split(/\r?\n/).map((line: string) => {
          const trimmed = line.trim().replace(/^[\s\u3000\t]+/, '');
          return trimmed ? `\u3000\u3000${trimmed}` : '';
        }).filter(Boolean).join('\n\n');
        const chTitle = ch.title || `第${i + 1}章`;
        chunks.push(`${chTitle}\n\n${formattedPlain}\n\n`);
      }
      downloadTextFile(chunks.join('\n'), `${novelTitle}.txt`);
      if (failedChapters.length > 0) {
        message.warning({ content: `《${novelTitle}》全书 TXT 已导出，但 ${failedChapters.length} 章正文拉取失败、以空正文混入：${failedChapters.slice(0, 5).join('、')}${failedChapters.length > 5 ? '…' : ''}，请重试或走导出弹窗排版导出`, key: 'exportBook', duration: 8 });
      } else {
        message.success({ content: `《${novelTitle}》全书 TXT 导出成功（共 ${sorted.length} 章）`, key: 'exportBook' });
      }
    } catch (err: any) {
      message.error({ content: `全书导出失败：${err?.message || '未知错误'}`, key: 'exportBook' });
    }
  };

  const startPersonaReview = async (persona: string, label: string) => {
    const content = String(editor?.getText?.() || '').trim();
    if (!content) { message.warning('当前章节没有正文，先写内容再审稿'); return; }
    setReviewTitle(label);
    setReviewReport('');
    setReviewMeta(null);
    setReviewOpen(true);
    const abort = new AbortController();
    reviewAbortRef.current = abort;
    setReviewLoading(true);
    try {
      const res = await runPersonaReview({
        signal: abort.signal,
        content,
        persona,
        chapter_no: currentChapterIndex + 1,
        novel_id: novelId || '',
        strategy: readStoredGenerationStrategy(String(novelId || '')),
      });
      setReviewReport(res.report || '审稿完成，但模型没有返回内容。');
      setReviewMeta({
        overallScore: res.overallScore, scoreStatus: res.scoreStatus,
        scoreNote: res.scoreNote, truncated: res.truncated,
        reasoningStripped: res.reasoningStripped, fallback: res.fallback,
      });
    } catch (e: any) {
      setReviewReport(abort.signal.aborted ? '已取消审稿，可重新发起。' : `审稿失败：${e?.response?.data?.detail || e?.message || '未知错误'}`);
    } finally {
      reviewAbortRef.current = null;
      setReviewLoading(false);
    }
  };

  /* 检查剧情漏洞（原工具菜单沙盘 consistency）并入审稿菜单，只开一致性页 */
  const openConsistencyCheck = () => setM2DrawerOpen(true);

  const sep = (
    <span aria-hidden="true" style={{ width: 1, height: 18, background: THEME.border, flexShrink: 0, margin: '0 2px' }} />
  );

  /* 工具菜单（2026-12-20 菜单合并线A 瘦身：20+ 项 → 约 10 项）：
     创作工具 / 文档。细纲、状态账、时间线/地图只留左栏资料树一个入口，工具菜单不再重复开门。已下线：梗建议、手机备忘同步、推演后续剧情、
     模拟角色互动、划段 3 改法、目录自动更新开关（目录列头有）、格式对齐/列表；
     检查剧情漏洞、句段节奏调优并入「审稿」菜单；扩展工具无插件隐藏。
     窄宽被折叠的编辑组/创作组项临时进「编辑」段，保证可达。 */
  const toolMenuItems: any[] = [
    ...(toolbarWidth < 820 ? [{
      type: 'group' as const, label: '编辑',
      children: [
        ...(contextEnabled !== undefined && setContextEnabled && toolbarWidth < 760
          ? [
              // 上下文开关只有 ContextLinkBar 里一个（窄宽从这里进设置弹窗），不再另放一个开关项
              { key: 'context_settings', label: menuLabel('上下文设置…', '调带入前文的字数/章数'), icon: <LinkOutlined />, onClick: () => setContextSettingsOpen(true) },
            ] : []),
        ...(onOpenFindReplace && toolbarWidth < 820 ? [{ key: 'find', label: '查找替换', icon: <SearchOutlined />, onClick: () => onOpenFindReplace('find') }] : []),
        ...(ultraNarrow && onOpenWriteStream ? [{ key: 'write_stream', label: menuLabel('AI续写', '在正文末尾接着写，可停止可撤销'), icon: <RobotOutlined />, onClick: onOpenWriteStream }] : []),
        ...(ultraNarrow && onFormatOneClick ? [
          { key: 'format_keep', label: menuLabel('智能排版（保格式）', '只删空段与段首尾空白，保留加粗/斜体/列表'), icon: <FormatPainterOutlined />, onClick: () => onFormatOneClick('keep') },
          { key: 'format_full', label: menuLabel('智能排版（段落+标点，清格式）', '规范化中文标点，但会清除加粗/标题/列表/对齐，可撤销'), icon: <FormatPainterOutlined />, onClick: () => onFormatOneClick('full') },
        ] : []),
        { key: 'undo', label: canUndo ? '撤销' : '撤销（没有可撤销的操作）', icon: <UndoOutlined />, disabled: !canUndo, onClick: () => editor?.chain().focus().undo().run() },
        { key: 'redo', label: canRedo ? '重做' : '重做（没有可重做的操作）', icon: <RedoOutlined />, disabled: !canRedo, onClick: () => editor?.chain().focus().redo().run() },
        ...(onToggleZenMode ? [{ key: 'zen', label: '专注模式', icon: <FullscreenOutlined />, onClick: onToggleZenMode }] : []),
      ],
    }] : []),
    {
      type: 'group' as const, label: '创作工具',
      children: [
        { key: 'workbench', label: menuLabel('AI成文工作台', '整章生成/改写流水线；「AI续写」只是接着往下写'), icon: <FileTextOutlined />, onClick: () => onOpenWorkbench?.() },
        ...(onExtractEntities && toolbarWidth < 900
          ? [{ key: 'extract_entities', label: <span data-testid="entity-scan-btn">{menuLabel('抽取新设定', '扫本章新人物/世界观，勾选后入库')}</span>, icon: <DatabaseOutlined />, onClick: onExtractEntities }] : []),
        { key: 'inspiration', label: menuLabel('素材箱', '灵感 / 本章备忘 / 手机备忘一箱取用'), icon: <BulbOutlined />, onClick: () => onOpenInspiration?.() },
        ...(onOpenPluginExtensions ? [{ key: 'extensions', label: menuLabel('扩展工具（微插件）', hasEditorPlugins ? '已装的编辑器扩展插件' : '还没装，点开可去插件工坊制作'), icon: <AppstoreOutlined />, onClick: onOpenPluginExtensions }] : []),
        { key: 'policy', label: menuLabel('策略与洗稿', '本书创作策略/文风（风格配置）/去AI味边界，注入生成与审稿；平台节奏准则是「平台预设」'), icon: <SafetyOutlined />, onClick: () => setPolicyPanelOpen(true) },
      ],
    },
    {
      type: 'group' as const, label: '文档',
      children: [
        ...(toolbarWidth < 1240 ? [{
          key: 'platform_preset',
          label: (
            <span onClick={(e) => e.stopPropagation()}>
              <PlatformPresetDropdown novelId={currentNovel?.id || novelId} textColor={THEME.textSecondary} />
            </span>
          ),
        }] : []),
        { key: 'preview', label: menuLabel('阅读预览', '按读者视角看本章；字号/纸面与写作区共用外观设置'), icon: <EyeOutlined />, onClick: () => setPreviewOpen(true) },
        ...(onOpenSnapshots ? [{ key: 'snapshots', label: menuLabel('章节快照', '历史版本对照与回滚（唯一版本入口）'), icon: <HistoryOutlined />, onClick: onOpenSnapshots }] : []),
      ],
    },
  ];

  /* 双工具栏合并为一行（B48）：不再往面包屑行传送第二栏 */
  return (
    <div
      ref={toolbarRef}
      style={{
        height: 44,
        minHeight: 44,
        borderBottom: `1px solid ${THEME.border}`,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        padding: '0 10px',
        background: THEME.toolbarBg,
        flexShrink: 0,
        overflow: 'hidden',
        whiteSpace: 'nowrap',
      }}
    >
      {/* 左组：导航 │ 创作 │ 编辑。窄宽按优先级折叠进「工具」菜单，不再横滚藏按钮 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 4,
          flex: 1,
          minWidth: 0,
          overflow: 'hidden',
        }}
      >
        <Select
          value={(currentNovel?.id || novelId) || undefined}
          placeholder={novelId ? '加载作品中…' : '选择作品'}
          loading={!!(currentNovel?.id || novelId) && !novels.some((n) => String(n.id) === String(currentNovel?.id || novelId || ''))}
          aria-label="选择作品"
          style={{ width: toolbarWidth < 760 ? 76 : 96, flexShrink: 0 }}
          size="small"
          onChange={async (value) => {
            if (value === '__new__') {
              if (saveStatus === 'unsaved' || saveStatus === 'error') {
                try { await handleSave(); } catch (e) { console.warn('新建作品前自动保存上一作品章节失败:', e); }
              }
              try {
                message.loading({ content: '正在创建新作品...', key: 'newNovel' });
                const newNovel = await addNovel({
                  title: '未命名作品', author: '', synopsis: '', tags: [],
                  status: 'writing', genre: [], wordCount: 0, chapterCount: 0,
                });
                if (newNovel) {
                  setCurrentNovel(newNovel);
                  await loadChapters(newNovel.id);
                  const state = useNovelStore.getState();
                  const firstChapter = state.chapters.find(c => c.novelId === newNovel.id);
                  if (firstChapter) {
                    setSelectedChapter(firstChapter.id);
                    setLocalChapterId(firstChapter.id);
                    setLoadedChapterId?.(String(firstChapter.id));
                    setChapterTitle(firstChapter.title);
                    editor?.commands.setContent('');
                    setSaveStatus('saved');
                  }
                  message.success({ content: '新作品已创建，已自动创建第一章!', key: 'newNovel' });
                  navigate(`/chapters/${newNovel.id}`);
                }
              } catch (err) {
                message.error({ content: '创建作品失败', key: 'newNovel' });
              }
            } else {
              if (saveStatus === 'unsaved' || saveStatus === 'error') {
                try { await handleSave(); } catch (e) { console.warn('切换作品前自动保存失败:', e); }
              }
              const novel = novels.find(n => n.id === value);
              if (novel) {
                setCurrentNovel(novel);
                void loadChapters(novel.id);
                setSelectedChapter('');
                setLocalChapterId(null);
                setLoadedChapterId?.(null);
                setChapterTitle('');
                navigate(`/chapters/${novel.id}`);
              }
            }
          }}
          options={(() => {
            const opts = novels.map(n => ({ value: n.id, label: n.title || '未命名作品' }));
            const curId = currentNovel?.id || novelId;
            // 冷启动作品列表还没回来（约2.5秒）：先把已知书名顶上，
            // 不然 value 对不上选项、只剩「选择作品」占位，像没选书。
            if (curId && !opts.some((o) => String(o.value) === String(curId))) {
              opts.unshift({ value: curId, label: currentNovel?.title || novelTitle || '加载作品中…' });
            }
            return opts.concat([{ value: '__new__', label: '+ 新建作品' }]);
          })()}
          popupMatchSelectWidth={false}
        />

        {sep}
        {/* ── 创作组 ── */}
        {onOpenWriteStream && !ultraNarrow && (
          <Tooltip {...TOOLBAR_TIP} title="在正文末尾接着写，可停止撤销">
            <Button type="text" size="small" icon={<RobotOutlined />} onClick={onOpenWriteStream}
              style={labelBtnStyle} aria-label="AI 续写">
              {coreTextVisible && labelSpan('AI续写')}
            </Button>
          </Tooltip>
        )}
        {contextEnabled !== undefined && setContextEnabled && toolbarWidth >= 760 && (
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
            <Popover trigger="click" placement="bottomLeft" content={
              <ContextLinkBar THEME={THEME} contextEnabled={contextEnabled} setContextEnabled={setContextEnabled}
                contextCharCount={contextCharCount ?? 2000} setContextCharCount={setContextCharCount ?? (() => {})}
                contextChapterCount={contextChapterCount ?? null} setContextChapterCount={setContextChapterCount ?? (() => {})}
                novelId={currentNovel?.id || novelId} chapterId={chapterId} />
            }>
              <Tooltip {...TOOLBAR_TIP} title="开启后续写带前文，点开调范围">
                <Button type="text" size="small" icon={<LinkOutlined />}
                  style={{ color: contextEnabled ? THEME.accent : THEME.textSecondary, padding: '0 6px', gap: 4 }}
                  aria-label="上下文关联设置">
                  {btnTextVisible && labelSpan('上下文')}
                </Button>
              </Tooltip>
            </Popover>
            {/* 开关只留弹层 ContextLinkBar 里一个，工具栏行内不再放第二个 */}
          </span>
        )}
        {/* B1 抽取新设定：原纸面「更新本章资料」迁入创作组；窄宽收进工具菜单（二选一不双显） */}
        {onExtractEntities && toolbarWidth >= 900 && (
          <Tooltip {...TOOLBAR_TIP} title="扫描本章，抽取新人物与世界观，确认后写入，可撤销">
            <Button type="text" size="small" icon={<DatabaseOutlined />}
              data-testid="entity-scan-btn" loading={extractingEntities}
              onClick={onExtractEntities}
              style={labelBtnStyle} aria-label="抽取新设定">
              {btnTextVisible && labelSpan(extractingEntities ? '抽取中…' : '抽取设定')}
            </Button>
          </Tooltip>
        )}
        {/* 平台预设上提：未设置状态常驻可见，不再藏在菜单底；窄宽收进工具菜单文档段首项 */}
        {toolbarWidth >= 1240 && (
          <span style={{ flexShrink: 0 }}>
            <PlatformPresetDropdown novelId={currentNovel?.id || novelId} textColor={THEME.textSecondary} />
          </span>
        )}

        {sep}
        {/* ── 编辑组 ── */}
        {onOpenFindReplace && toolbarWidth >= 820 && (
          <Tooltip {...TOOLBAR_TIP} title="正文查找替换 (Ctrl+F / Ctrl+H)">
            <Button type="text" size="small" icon={<SearchOutlined />}
              onClick={() => onOpenFindReplace('find')}
              style={labelBtnStyle} aria-label="查找替换">
              {btnTextVisible && labelSpan('查找')}
            </Button>
          </Tooltip>
        )}
        {onFormatOneClick && !ultraNarrow && (
          <span style={{ display: 'inline-flex', alignItems: 'center', flexShrink: 0 }}>
            <Tooltip {...TOOLBAR_TIP} title="删空段与首尾空白，保留格式；箭头选清格式">
              <Button type="text" size="small" icon={<FormatPainterOutlined />}
                onClick={() => onFormatOneClick('keep')}
                style={{ color: THEME.textSecondary, padding: '0 2px 0 6px', gap: 4 }} aria-label="智能排版">
                {btnTextVisible && labelSpan('排版')}
              </Button>
            </Tooltip>
            {/* 主按钮即保格式档，下拉不再自重复一档，只留清格式档 */}
            <Dropdown trigger={['click']} menu={{ items: [
              { key: 'full', label: menuLabel('智能排版（段落+标点，清格式）', '规范化中文标点，但会清除加粗/标题/列表/对齐，可撤销；只整理空行点左侧「排版」'), onClick: () => onFormatOneClick('full') },
            ] }}>
              <Tooltip {...TOOLBAR_TIP} title="智能排版选项：保格式 / 清格式">
                <Button type="text" size="small" aria-label="智能排版选项"
                  style={{ color: THEME.textSecondary, padding: '0 2px', minWidth: 16 }}>
                  <DownOutlined style={{ fontSize: 10 }} />
                </Button>
              </Tooltip>
            </Dropdown>
          </span>
        )}
        {toolbarWidth >= 820 && (<>
        <Tooltip {...TOOLBAR_TIP} title={canUndo ? '撤销 (Ctrl+Z)' : '没有可撤销的操作'}>
          <Button type="text" size="small" icon={<UndoOutlined />} aria-label="撤销" disabled={!canUndo}
            onClick={() => editor?.chain().focus().undo().run()}
            style={{ color: THEME.textSecondary, flexShrink: 0, padding: '0 6px' }} />
        </Tooltip>
        <Tooltip {...TOOLBAR_TIP} title={canRedo ? '重做 (Ctrl+Shift+Z)' : '没有可重做的操作'}>
          <Button type="text" size="small" icon={<RedoOutlined />} aria-label="重做" disabled={!canRedo}
            onClick={() => editor?.chain().focus().redo().run()}
            style={{ color: THEME.textSecondary, flexShrink: 0, padding: '0 6px' }} />
        </Tooltip>
        </>)}
      </div>

      {/* 右组常驻：视图（外观/专注）│ 交付（审稿/导出/发布）│ 工具 + 保存异常态 */}
      <div
        style={{
          display: 'flex', alignItems: 'center', gap: 2, flexShrink: 0,
          marginLeft: 'auto', background: THEME.toolbarBg, paddingLeft: 6,
          boxShadow: '-8px 0 12px -4px var(--ds-overlay-modal)',
        }}
      >
        <EditorAppearancePopover
          hasCover={hasCover}
          coverUrl={coverUrl}
          novelId={novelId}
          novelTitle={novelTitle}
          textColor={THEME.textSecondary}
          showLabel={appearanceTextVisible}
        />
        {onToggleZenMode && toolbarWidth >= 820 && (
          <Tooltip {...TOOLBAR_TIP} title={isZenMode ? '退出专注模式 (Esc)' : '专注模式：只留正文 (F11)'}>
            <Button type="text" size="small" icon={<FullscreenOutlined />}
              onClick={onToggleZenMode}
              style={{ ...labelBtnStyle, color: isZenMode ? THEME.accent : THEME.textSecondary }}
              aria-label={isZenMode ? '退出专注模式' : '专注模式'}>
              {btnTextVisible && labelSpan('专注')}
            </Button>
          </Tooltip>
        )}
        {sep}
        <Dropdown
          trigger={['click']}
          placement="bottomRight"
          menu={{
            items: [
              { key: 'review_chief_editor', label: menuLabel('全方位审稿', 'AI 精读：剧情/文笔/人物，耗模型；分数为模型判断，非过签预测') },
              { key: 'review_de_ai', label: menuLabel('去AI味与毒点质检', 'AI 专项：只查 AI 腔、套话与毒点，耗模型') },
              { type: 'divider' as const },
              { key: 'open_guard_panel', label: menuLabel('章节质量体检', '先跑这个：本地规则秒查（0 消耗）防吃书/错名；里面双模型终审才耗模型') },
              { key: 'open_consistency', label: menuLabel('检查剧情漏洞', '耗模型：只查因果/设定自相矛盾；文笔套话用上面两项') },
              ...(onOpenMicroAesthetic ? [{ key: 'open_micro_aesthetic', label: menuLabel('句段节奏调优', '本地秒查（0 消耗）：句式同模/段首撞车/对白雷同，可一键去套话') }] : []),
            ],
            onClick: ({ key }) => {
              if (key === 'open_guard_panel') { setGuardPanelOpen(true); return; }
              if (key === 'open_consistency') { openConsistencyCheck(); return; }
              if (key === 'open_micro_aesthetic') { onOpenMicroAesthetic?.(); return; }
              void startPersonaReview(key, {
                review_chief_editor: '全方位审稿',
                review_de_ai: '去AI味与毒点质检',
              }[key] || key);
            },
          }}
        >
          {/* D线：下拉钮不再叠 Tooltip 黑框盖菜单，菜单项自带说明 */}
            <Button type="text" size="small" icon={<SafetyCertificateOutlined />}
              style={labelBtnStyle} aria-label="审稿">
              {coreTextVisible && labelSpan('审稿')}
              {dropArrow}
            </Button>
        </Dropdown>
        <Dropdown
          trigger={['click']}
          menu={{ items: [
            { key: 'export_bible', label: '导出与投稿打包（全书 Word/TXT/MD/EPUB · 投稿ZIP · 建书包）', icon: <ExportOutlined />, onClick: () => setExportModalOpen(true) },
            { type: 'divider' as const },
            { key: 'export_chapter_txt', label: '导出本章 TXT', icon: <FileTextOutlined />, onClick: handleExportCurrentChapterTxt },
            { key: 'export_chapter_md', label: '导出本章 Markdown', icon: <FileMarkdownOutlined />, onClick: handleExportCurrentChapterMd },
            { key: 'export_book_txt', label: '快速导出全书 TXT（不排版）', icon: <ExportOutlined />, onClick: handleExportBookTxt },
          ] }}
        >
          {/* D线：下拉钮不再叠 Tooltip 黑框盖菜单，菜单项自带说明 */}
            <Button type="text" size="small" icon={<ExportOutlined />}
              style={labelBtnStyle} aria-label="导出">
              {coreTextVisible && labelSpan('导出')}
              {dropArrow}
            </Button>
        </Dropdown>
        <ChapterPublishControls
          onBeforePublish={async () => {
            // 定稿先保存：有未存改动先落盘再定眼前文本，保存失败抛错中止定稿
            if (saveStatus !== 'saved') await handleSave();
          }}
          entryLabel={toolbarWidth < 1240 ? '定稿' : undefined}
          novelId={currentNovel?.id || novelId}
          chapterId={chapterId}
          chapterTitle={propChapterTitle || ''}
          chapterContent={editor?.getHTML?.() || ''}
        />
        {/* 工具菜单（瘦身后约 10 项）：按任务三段分组、每项带一句区别说明 */}
        <Dropdown
          trigger={['click']}
          placement="bottomRight"
          menu={{ items: toolMenuItems, style: { maxHeight: '82vh', overflowY: 'auto' } }}
        >
          {/* D线：下拉钮不再叠 Tooltip 黑框盖菜单，菜单项自带说明 */}
            <Button type="text" size="small" icon={<AppstoreOutlined />}
              style={labelBtnStyle} aria-label="工具">
              {coreTextVisible && labelSpan('工具')}
              {dropArrow}
            </Button>
        </Dropdown>
        {/* B4 保存异常态圆点：常态不占位；待保存/失败/同步中才在余光区出现，点击立即保存 */}
        {saveStatus !== 'saved' && (
          <Tooltip {...TOOLBAR_TIP} title={saveStatus === 'error' ? '保存失败，点这里重试' : saveStatus === 'saving' ? '正在保存…' : '有未保存修改，点这里保存'}>
            <Button type="text" size="small" data-testid="toolbar-save-status"
              aria-label={saveStatus === 'error' ? '保存失败，点这里立即重试' : saveStatus === 'saving' ? '正在保存' : '有未保存修改，点这里立即保存'}
              disabled={saveStatus === 'saving'}
              onClick={() => void handleSave()}
              style={{ flexShrink: 0, padding: '0 6px', marginRight: 6, fontSize: 12,
                color: saveStatus === 'error' ? 'var(--ds-error)' : saveStatus === 'unsaved' ? 'var(--ds-warning)' : THEME.textTertiary }}>
              <span style={{ display: 'inline-block', width: 7, height: 7, borderRadius: '50%',
                marginRight: toolbarWidth >= 1400 ? 5 : 0,
                background: saveStatus === 'error' ? 'var(--ds-error)' : saveStatus === 'unsaved' ? 'var(--ds-warning)' : 'var(--ds-text-tertiary)' }} />
              {toolbarWidth >= 1400 && (saveStatus === 'error' ? '保存失败' : saveStatus === 'saving' ? '同步中' : '待保存')}
            </Button>
          </Tooltip>
        )}
      </div>

      {/* 检查剧情漏洞抽屉（只露逻辑一致性页；推演/模拟菜单项已下线） */}
      {/* A15：窄宽上下文设置（与工具栏 Popover 同一 ContextLinkBar，不另做一套） */}
      <Modal
        title="上下文关联设置"
        open={contextSettingsOpen}
        onCancel={() => setContextSettingsOpen(false)}
        footer={null}
        width={panelWidth(420)}
        destroyOnHidden
      >
        {contextEnabled !== undefined && setContextEnabled ? (
          <ContextLinkBar THEME={THEME} contextEnabled={contextEnabled} setContextEnabled={setContextEnabled}
            contextCharCount={contextCharCount ?? 2000} setContextCharCount={setContextCharCount ?? (() => {})}
            contextChapterCount={contextChapterCount ?? null} setContextChapterCount={setContextChapterCount ?? (() => {})}
            novelId={currentNovel?.id || novelId} chapterId={chapterId} />
        ) : (
          <div style={{ fontSize: 13, color: THEME.textSecondary }}>当前页面没有上下文关联设置。</div>
        )}
      </Modal>

      {m2EverOpened && (
      <Suspense fallback={null}>
      <M2ControlDrawer
        open={m2DrawerOpen}
        onClose={() => setM2DrawerOpen(false)}
        novelId={currentNovel?.id || novelId}
        currentChapterNo={currentChapterIndex || 1}
        getChapterText={() => (editor?.getText ? editor.getText() : '')}
        activeTab="consistency"
        onlyConsistency
      />
      </Suspense>
      )}

      <Modal
        title="阅读预览"
        open={previewOpen}
        onCancel={() => setPreviewOpen(false)}
        footer={null}
        width={panelWidth(760)}
        styles={{ body: { padding: 0, maxHeight: '75vh', overflowY: 'auto' } }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 16px', borderBottom: `1px solid ${THEME.border}` }}>
          <span style={{ fontSize: 12, color: THEME.textSecondary }}>字号</span>
          <Button size="small" type="text" onClick={() => updateReadingPrefs({ fontSize: Math.max(14, readingPrefs.fontSize - 1) })}>A-</Button>
          <span style={{ fontSize: 12 }}>{readingPrefs.fontSize}</span>
          <Button size="small" type="text" onClick={() => updateReadingPrefs({ fontSize: Math.min(28, readingPrefs.fontSize + 1) })}>A+</Button>
          <span style={{ fontSize: 12, color: THEME.textSecondary }}>
            阅读主题：{readingPrefs.themeMode === 'follow' ? '跟随全局' : '已单独覆盖'}（在阅读器里切换）
          </span>
        </div>
        <ReadingArticle
          title={propChapterTitle || '本章'}
          paragraphs={String(editor?.getText?.() || '').split(/\n+/).map((s: string) => s.trim()).filter(Boolean)}
          fontSize={readingPrefs.fontSize}
          theme={resolveReadingTheme(readingPrefs.themeMode, globalTheme === 'dark')}
        />
      </Modal>

      {/* V23: 导出面板（三段式 + 路径管理；首次打开才挂载） */}
      {exportEverOpened && (
      <Suspense fallback={null}>
      <ExportModal
        open={exportModalOpen}
        onClose={() => setExportModalOpen(false)}
        novelId={String(currentNovel?.id || novelId || '')}
        readerNovelId={currentNovel?.id || novelId ? `bridge-${currentNovel?.id || novelId}` : ''}
        novelTitle={currentNovel?.title || '当前作品'}
        onBeforeExport={async () => {
          if (!(await ensureSavedBeforeExport())) {
            throw new Error('保存失败，已取消导出——直接导会导出旧版。先把保存修好再导');
          }
        }}
        isDark={isDark}
        theme={THEME}
      />
      </Suspense>
      )}

      <Modal
        title={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <SafetyCertificateOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>{`${reviewTitle} · 审稿报告`}</span>
          </div>
        }
        open={reviewOpen}
        onCancel={() => { if (reviewLoading) reviewAbortRef.current?.abort(); setReviewOpen(false); }}
        footer={reviewLoading ? null : (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%' }}>
            <Button
              type="text"
              icon={<CopyOutlined />}
              onClick={async () => {
                if (await writeClipboardText(reviewReport)) message.success('已复制完整审稿报告');
                else message.error('复制失败，请手动选中报告文本复制');
              }}
            >
              复制报告
            </Button>
            <div style={{ display: 'flex', gap: 8 }}>
              <Button
                type="primary"
                icon={<RobotOutlined />}
                onClick={async () => {
                  const prompt = `请根据以下【${reviewTitle}】的审稿意见，对本章正文进行针对性修复与深度改写：\n\n${reviewReport}`;
                  if (!(await writeClipboardText(prompt))) {
                    message.error('复制失败，未打开 AI 助手——请手动选中报告文本复制');
                    return;
                  }
                  useGlobalAIAssistantStore.getState().setOpen(true);
                  setReviewOpen(false);
                  message.success('已复制改写指令并展开 AI 助手，可直接粘贴发送');
                }}
              >
                带入 AI 助手深度改写
              </Button>
              <Button onClick={() => { if (reviewLoading) reviewAbortRef.current?.abort(); setReviewOpen(false); }}>关闭</Button>
            </div>
          </div>
        )}
        width={panelWidth(780)}
      >
        {reviewLoading ? (
          <div style={{ padding: 40, textAlign: 'center' }}>
            <Spin size="large" />
            <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
              AI 正在精读审稿中…已等 {reviewElapsed} 秒，120 秒没回来会自动取消并说明；前面有任务占模型会排队
            </div>
            <Button danger style={{ marginTop: 16 }} onClick={() => reviewAbortRef.current?.abort()}>
              取消审稿
            </Button>
          </div>
        ) : (
          (() => {
            let parsed: any = null;
            const trimmed = (reviewReport || '').trim();
            const jsonMatch = trimmed.match(/```(?:json)?\s*([\s\S]*?)\s*```/i);
            const jsonStr = jsonMatch ? jsonMatch[1].trim() : (trimmed.startsWith('{') ? trimmed : '');
            if (jsonStr) {
              try {
                parsed = JSON.parse(jsonStr);
              } catch (e) {
                parsed = null;
              }
            }

            if (!parsed) {
              return (
                <div>
                  <div style={{ fontSize: 12, color: THEME.textSecondary, marginBottom: 8, lineHeight: 1.6 }}>
                    {reviewMeta
                      ? reviewMeta.overallScore !== null
                        ? `综合分 ${reviewMeta.overallScore} / 100。${reviewMeta.scoreNote}`
                        : `未评分：${reviewMeta.scoreNote || '报告未给出可解析的综合分，不以默认分冒充'}`
                      : '分数口径：AI 审稿分与本地文风体检、句段节奏启发式分不同维度，不可直接比较，非过签预测。'}
                    {reviewMeta?.truncated && ' 报告疑似截断，结论不完整，请重新审稿。'}
                    {reviewMeta?.reasoningStripped && ' 已剥离模型思维链/自言自语。'}
                    {reviewMeta?.fallback && ' 本次为本地规则诊断，非模型精读。'}
                  </div>
                <pre style={{
                  whiteSpace: 'pre-wrap',
                  wordBreak: 'break-word',
                  maxHeight: '60vh',
                  overflow: 'auto',
                  fontSize: 13,
                  lineHeight: 1.7,
                  background: 'var(--ds-hover)',
                  padding: 16,
                  borderRadius: 8,
                }}>
                  {reviewReport || '暂无审稿内容'}
                </pre>
                </div>
              );
            }

            const score = parsed.score ?? parsed.overall_score;
            const status = parsed.status || (score !== undefined ? (score >= 80 ? 'PASS' : score >= 60 ? 'WARNING' : 'FAIL') : undefined);
            const findings = parsed.findings || [
              ...(parsed.must_fix || []).map((f: any) => ({ level: 'fail', message: f.message, suggestion: f.suggestion })),
              ...(parsed.should_fix || []).map((f: any) => ({ level: 'warning', message: f.message, suggestion: f.suggestion })),
            ];

            return (
              <div style={{ maxHeight: '65vh', overflowY: 'auto', paddingRight: 4 }}>
                <div style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  padding: '12px 16px',
                  background: 'var(--ds-hover)',
                  borderRadius: 8,
                  marginBottom: 16,
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                    {score !== undefined && score !== null ? (
                      <div style={{
                        fontSize: 24,
                        fontWeight: 700,
                        color: score >= 80 ? 'var(--ds-success)' : score >= 60 ? 'var(--ds-warning)' : 'var(--ds-error)',
                      }}>
                        {score} <span style={{ fontSize: 13, fontWeight: 'normal', color: THEME.textSecondary }}>分</span>
                      </div>
                    ) : (
                      <Tag>未评分（报告未给出可解析分数）</Tag>
                    )}
                    {status && (
                      <Tag color={status === 'PASS' ? 'success' : status === 'WARNING' ? 'warning' : 'error'}>
                        {status === 'PASS' ? '质量合格' : status === 'WARNING' ? '建议优化' : '严重毒点/AI味'}
                      </Tag>
                    )}
                  </div>
                  {parsed.summary && (
                    <div style={{ fontSize: 13, color: THEME.textPrimary, flex: 1, marginLeft: 16, textAlign: 'right' }}>
                      {parsed.summary}
                    </div>
                  )}
                </div>

                {Array.isArray(findings) && findings.length > 0 ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    {findings.map((f: any, idx: number) => (
                      <div
                        key={idx}
                        style={{
                          border: `1px solid ${THEME.border}`,
                          borderRadius: 8,
                          padding: '12px 14px',
                          background: f.level === 'fail' ? 'var(--ds-hover)' : undefined,
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
                          <Space size={6} wrap>
                            <Tag color={f.level === 'fail' ? 'red' : f.level === 'warning' ? 'orange' : 'blue'}>
                              {f.level === 'fail' ? '严重' : f.level === 'warning' ? '建议' : '提示'}
                            </Tag>
                            {f.category && <Tag>{f.category}</Tag>}
                            <span style={{ fontWeight: 600, fontSize: 13.5, color: THEME.textPrimary }}>
                              {f.message}
                            </span>
                          </Space>
                          <Button
                            type="link"
                            size="small"
                            onClick={async () => {
                              const p = `请针对以下审稿问题对本章正文进行改写修复：\n【问题】${f.message}\n${f.evidence ? `【原文证据】${f.evidence}\n` : ''}${f.suggestion ? `【建议】${f.suggestion}\n` : ''}`;
                              if (!(await writeClipboardText(p))) {
                                message.error('复制失败，未打开 AI 助手——请手动选中问题文本复制');
                                return;
                              }
                              useGlobalAIAssistantStore.getState().setOpen(true);
                              setReviewOpen(false);
                              message.success('已复制单项修改指令并打开 AI 助手');
                            }}
                          >
                            交由 AI 修复
                          </Button>
                        </div>
                        {f.evidence && (
                          <div style={{
                            fontSize: 12,
                            color: THEME.textSecondary,
                            background: 'var(--ds-hover)',
                            padding: '6px 10px',
                            borderRadius: 4,
                            marginBottom: 6,
                            borderLeft: '3px solid var(--ds-accent)',
                          }}>
                            原文：{f.evidence}
                          </div>
                        )}
                        {f.suggestion && (
                          <div style={{ fontSize: 12.5, color: THEME.textPrimary }}>
                            <span style={{ color: 'var(--ds-success)', fontWeight: 500 }}>建议：</span>
                            {f.suggestion}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div style={{ padding: 24, textAlign: 'center', color: THEME.textSecondary }}>
                    未检出明显硬伤或AI味痕迹，表现良好。
                  </div>
                )}
              </div>
            );
          })()
        )}
      </Modal>

      {/* 全章质量体检底部工作台 (Scheme D) */}
      <EditorBottomDock
        dockId="guard-panel"
        open={guardPanelOpen}
        onClose={() => setGuardPanelOpen(false)}
        title="全章质量体检"
        defaultHeight={400}
      >
        {guardEverOpened && (
        <Suspense fallback={null}>
        <GuardPanel
          text={editor?.getText?.() || ''}
          chapterNo={Number(currentChapterIndex) + 1}
          novelId={String(currentNovel?.id || novelId || '')}
        />
        </Suspense>
        )}
      </EditorBottomDock>
    </div>
  );
}

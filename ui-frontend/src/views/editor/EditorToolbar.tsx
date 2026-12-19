/**
 * EditorToolbar.tsx — 编辑器顶部工具栏（B2 四组收敛）
 *
 * 导航（作品选择器；回书架走顶部「主页」标签，工具栏不再放返回箭头）│ 创作（AI续写/大纲/上下文/抽取新设定/平台预设）
 * │ 编辑（查找/智能排版/撤销重做/加粗斜体）      视图（外观Aa/专注）
 * │ 交付（审稿/导出/发布）│ 工具（低频三段菜单）+ 保存异常态圆点
 * 标题在纸面眉题区；保存常态只在底栏，异常态工具栏圆点可点重试；
 * 行宽/字号/字体/纸面背景/氛围统一在「外观 Aa」浮层。
 *
 * 标签可发现性（2026-12-19）：图标猜不出的常用动作带文字标签，按工具栏
 * 实际宽度分档收起（视口 1600 时工具栏仅约 1330、1280 时约 1010、900 时
 * 约 630，旧阈值 1150/1480/1600 使标签在真实布局里几乎永不出现）：
 * 核心项（AI续写/大纲/审稿/导出/工具）≥600 带字，外观「Aa外观」≥980，
 * 次要项（上下文/查找/排版/专注/抽取设定）≥1240 带字；撤销/重做/加粗/
 * 斜体/版本记录等通用图标保留纯图标 + tooltip + aria-label。窄宽被折叠
 * 的动作进「工具」菜单（带文字），不横滚、不裁切。
 */
import { useState, useRef, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Button,
  Dropdown,
  Tooltip,
  Select,
  message,
  Popover,
  Switch,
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
  BoldOutlined,
  ItalicOutlined,
  AlignLeftOutlined,
  UndoOutlined,
  OrderedListOutlined,
  UnorderedListOutlined as ListIcon,
  RedoOutlined,
  SafetyOutlined,
  AppstoreOutlined,
  DownOutlined,
  ExportOutlined,
  HistoryOutlined,
  ForkOutlined,
  PlayCircleOutlined,
  SafetyCertificateOutlined,
  FormatPainterOutlined,
  FileTextOutlined,
  BulbOutlined,
  CopyOutlined,
  RobotOutlined,
  FileMarkdownOutlined,
  BookOutlined,
  SearchOutlined,
  FullscreenOutlined,
  FieldTimeOutlined,
  EyeOutlined,
  CompassOutlined,
  ProfileOutlined,
  BarChartOutlined,
  DatabaseOutlined,
  SyncOutlined,
  LinkOutlined,
  MobileOutlined,
} from '@ant-design/icons';
import { useNovelStore } from '../../stores/useNovelStore';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import client from '@/api/client';
import { PlatformPresetDropdown } from './PlatformPresetDropdown';
import type { ThemeColors } from './editorTypes';
import M2ControlDrawer from './M2ControlDrawer';
import ExportModal from './ExportModal';
import GuardPanel from './GuardPanel';
import EditorBottomDock from './components/EditorBottomDock';
import ContextLinkBar from './components/ContextLinkBar';
import ChapterPublishControls from './components/ChapterPublishControls';
import { ReadingArticle } from '../reader/ReadingArticle';
import { resolveReadingTheme, useReadingPrefs } from '../reader/readingPrefs';
import { useSettingsStore } from '@/stores/useSettingsStore';
import EditorAppearancePopover from './components/EditorAppearancePopover';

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
  // 打开/切换大纲管理面板（由 ChapterEditor 注入）
  onOpenOutline?: () => void;
  // 打开三层因果大纲工业链路
  onOpenThreeTierOutline?: () => void;
  // 打开微观文字美学审读矩阵
  onOpenMicroAesthetic?: () => void;
  // 打开状态增量版本机
  onOpenStateDelta?: () => void;
  // 打开架空历法时间线与地理格局抽屉
  onOpenWorldTimeline?: () => void;
  // 打开灵感暂存箱选择器（由 ChapterEditor 注入）
  onOpenInspiration?: () => void;
  // 打开章节历史快照时光机与双栏对照 (Snapshots)
  onOpenSnapshots?: () => void;
  // 打开正文查找与替换栏 (Ctrl+F / Ctrl+H 直达替换)
  onOpenFindReplace?: (mode?: 'find' | 'replace') => void;
  // 打开划段批注三改法红绿 Diff 弹窗
  onOpenThreeWays?: () => void;
  // 打开「人物和账」写后结算确认单
  onOpenLedgerSettle?: () => void;
  // 打开微插件编辑器扩展面板（editor_panel 槽位）
  onOpenPluginExtensions?: () => void;
  // 批2B：手机备忘同步/梗建议原先只有弹窗组件、没有任何入口能打开
  onOpenMobileMemoSync?: () => void;
  onOpenMemeSuggest?: () => void;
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
    onOpenOutline,
    onOpenInspiration,
    onOpenWorldTimeline,
    onOpenSnapshots,
    onOpenFindReplace,
    onOpenThreeWays,
    onOpenLedgerSettle,
    onOpenPluginExtensions,
    onOpenThreeTierOutline,
    onOpenMicroAesthetic,
    onOpenStateDelta,
    contextEnabled,
    setContextEnabled,
    contextCharCount,
    setContextCharCount,
    contextChapterCount,
    setContextChapterCount,
    chapterId,
    onOpenMobileMemoSync,
    onOpenMemeSuggest,
    isZenMode,
    onToggleZenMode,
  } = props;
  const autoRefresh = useNovelStore((st) => st.autoRefresh);
  const setAutoRefresh = useNovelStore((st) => st.setAutoRefresh);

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
  const btnTextVisible = toolbarWidth >= 1240;
  const appearanceTextVisible = toolbarWidth >= 980;
  /* 加粗/斜体是通用图标：<1400 折进「工具 > 编辑」段给标签腾位
     （1600 视口工具栏 1330 时右组含标记定稿/已定稿徽标/保存态，不折会裁左组） */
  const formatCompact = toolbarWidth < 1400;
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

  /* 创作控制（M2）子项：收进「更多 > 剧情沙盘」 */
  /* 原「剧情沙盘」六项平铺进工具菜单「推演与检查」段，不再三级嵌套 */
  const creationControlItems = [
    { key: 'deduce', label: menuLabel('推演后续剧情', '推演还没写的走向，不查已写正文'), icon: <CompassOutlined /> },
    { key: 'emerge', label: menuLabel('模拟角色互动', '让角色在场景里试演对话'), icon: <PlayCircleOutlined /> },
    { key: 'consistency', label: menuLabel('检查剧情漏洞', '查因果/设定自相矛盾；文笔问题用「审稿」'), icon: <SafetyCertificateOutlined /> },
    ...(onOpenThreeTierOutline ? [{ key: 'three_tier_outline', label: menuLabel('章节细纲拆解', '把大纲拆到章级细纲；总览用「大纲管理」'), icon: <ProfileOutlined /> }] : []),
    ...(onOpenMicroAesthetic ? [{ key: 'micro_aesthetic', label: menuLabel('句段节奏调优', '句长/段落节奏的微观审读'), icon: <BarChartOutlined /> }] : []),
    ...(onOpenStateDelta ? [{ key: 'state_delta', label: menuLabel('人物伤势与物品状态', '查状态账里伤势/物品的当前值'), icon: <HistoryOutlined /> }] : []),
  ];
  const [m2DrawerOpen, setM2DrawerOpen] = useState(false);
  const [m2ActiveTab, setM2ActiveTab] = useState('deduce');
  const [exportModalOpen, setExportModalOpen] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [contextSettingsOpen, setContextSettingsOpen] = useState(false);
  const [readingPrefs, updateReadingPrefs] = useReadingPrefs();
  const globalTheme = useSettingsStore((s) => s.theme);
  const [guardPanelOpen, setGuardPanelOpen] = useState(false);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [reviewLoading, setReviewLoading] = useState(false);
  const [reviewTitle, setReviewTitle] = useState('');
  const [reviewReport, setReviewReport] = useState('');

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
      message.success({ content: `《${novelTitle}》全书 TXT 导出成功（共 ${sorted.length} 章）`, key: 'exportBook' });
    } catch (err: any) {
      message.error({ content: `全书导出失败：${err?.message || '未知错误'}`, key: 'exportBook' });
    }
  };

  const startPersonaReview = async (persona: string, label: string) => {
    const content = String(editor?.getText?.() || '').trim();
    if (!content) { message.warning('当前章节没有正文，先写内容再审稿'); return; }
    setReviewTitle(label);
    setReviewReport('');
    setReviewOpen(true);
    setReviewLoading(true);
    try {
      const res = await runPersonaReview({
        content,
        persona,
        chapter_no: currentChapterIndex + 1,
        novel_id: novelId || '',
        strategy: readStoredGenerationStrategy(String(novelId || '')),
      });
      setReviewReport(res.report || '审稿完成，但模型没有返回内容。');
    } catch (e: any) {
      setReviewReport(`审稿失败：${e?.response?.data?.detail || e?.message || '未知错误'}`);
    } finally {
      setReviewLoading(false);
    }
  };

  const openM2Tool = (tab: string) => {
    setM2ActiveTab(tab);
    setM2DrawerOpen(true);
  };

  const sep = (
    <span aria-hidden="true" style={{ width: 1, height: 18, background: THEME.border, flexShrink: 0, margin: '0 2px' }} />
  );

  /* 工具菜单三段（原管理 16 项逐项处置见汇报表）：
     创作工具 / 推演与检查（沙盘六项平铺，不再三级嵌套）/ 文档与格式。
     窄宽被折叠的编辑组/创作组项临时进「编辑」段，保证可达。 */
  const toolMenuItems: any[] = [
    ...(toolbarWidth < 820 || formatCompact ? [{
      type: 'group' as const, label: '编辑',
      children: [
        ...(onOpenOutline && toolbarWidth < 760 ? [{ key: 'outline', label: '大纲管理', icon: <BookOutlined />, onClick: onOpenOutline }] : []),
        ...(contextEnabled !== undefined && setContextEnabled && toolbarWidth < 760
          ? [
              { key: 'context_toggle', label: `上下文关联：${contextEnabled ? '开（点关）' : '关（点开）'}`, icon: <LinkOutlined />, onClick: () => setContextEnabled(!contextEnabled) },
              // A15：窄宽不只剩开关——字数/章数设置同入口可达（与宽宽 Popover 同一 ContextLinkBar）
              { key: 'context_settings', label: menuLabel('上下文设置…', '调带入前文的字数/章数'), icon: <LinkOutlined />, onClick: () => setContextSettingsOpen(true) },
            ] : []),
        ...(onOpenFindReplace && toolbarWidth < 820 ? [{ key: 'find', label: '查找替换', icon: <SearchOutlined />, onClick: () => onOpenFindReplace('find') }] : []),
        ...(toolbarWidth < 820 ? [
          { key: 'undo', label: '撤销', icon: <UndoOutlined />, onClick: () => editor?.chain().focus().undo().run() },
          { key: 'redo', label: '重做', icon: <RedoOutlined />, onClick: () => editor?.chain().focus().redo().run() },
          ...(onToggleZenMode ? [{ key: 'zen', label: '专注模式', icon: <FullscreenOutlined />, onClick: onToggleZenMode }] : []),
        ] : []),
        ...(formatCompact ? [
          { key: 'bold', label: '加粗', icon: <BoldOutlined />, onClick: () => editor?.chain().focus().toggleBold().run() },
          { key: 'italic', label: '斜体', icon: <ItalicOutlined />, onClick: () => editor?.chain().focus().toggleItalic().run() },
        ] : []),
      ],
    }] : []),
    {
      type: 'group' as const, label: '创作工具',
      children: [
        { key: 'workbench', label: menuLabel('AI成文工作台', '整章生成/改写流水线；「AI续写」只是接着往下写'), icon: <FileTextOutlined />, onClick: () => onOpenWorkbench?.() },
        ...(onExtractEntities && toolbarWidth < 900
          ? [{ key: 'extract_entities', label: <span data-testid="entity-scan-btn">{menuLabel('抽取新设定', '扫本章新人物/世界观，勾选后入库')}</span>, icon: <DatabaseOutlined />, onClick: onExtractEntities }] : []),
        { key: 'inspiration', label: menuLabel('灵感暂存箱', '存下来的灵感卡片，取用/插入正文'), icon: <BulbOutlined />, onClick: () => onOpenInspiration?.() },
        { key: 'three_ways', label: menuLabel('划段给出 3 种改法', '先在正文选中一段，再对比三种改写'), icon: <ForkOutlined />, onClick: () => onOpenThreeWays?.() },
        { key: 'ledger_settle', label: menuLabel('写完结算人物状态账', '结算已有角色的状态变化；新人物入库用「抽取新设定」'), icon: <FileTextOutlined />, onClick: () => onOpenLedgerSettle?.() },
        ...(onOpenMemeSuggest ? [{ key: 'meme_suggest', label: menuLabel('梗建议', '按本章内容推荐可用的梗'), icon: <BulbOutlined />, onClick: onOpenMemeSuggest }] : []),
        ...(onOpenMobileMemoSync ? [{ key: 'mobile_memo_sync', label: menuLabel('手机备忘同步', '把手机端备忘合并进本书'), icon: <MobileOutlined />, onClick: onOpenMobileMemoSync }] : []),
        ...(onOpenPluginExtensions ? [{ key: 'extensions', label: menuLabel('扩展工具（微插件）', '装了 editor_panel 插件才有内容'), icon: <AppstoreOutlined />, onClick: onOpenPluginExtensions }] : []),
        { key: 'policy', label: menuLabel('策略与洗稿', '本书创作策略/去AI味边界，注入生成与审稿；平台节奏准则是「平台预设」'), icon: <SafetyOutlined />, onClick: () => setPolicyPanelOpen(true) },
      ],
    },
    {
      type: 'group' as const, label: '推演与检查',
      children: [
        ...creationControlItems.map((item: any) => ({
          ...item,
          onClick: () => {
            if (item.key === 'three_tier_outline') onOpenThreeTierOutline?.();
            else if (item.key === 'micro_aesthetic') onOpenMicroAesthetic?.();
            else if (item.key === 'state_delta') onOpenStateDelta?.();
            else openM2Tool(item.key);
          },
        })),
        ...(onOpenWorldTimeline ? [{ key: 'timeline', label: menuLabel('时间线与地理速览', '查已写内容的时间线/地理，不推演新剧情'), icon: <FieldTimeOutlined />, onClick: onOpenWorldTimeline }] : []),
      ],
    },
    {
      type: 'group' as const, label: '文档与格式',
      children: [
        ...(toolbarWidth < 1240 ? [{
          key: 'platform_preset',
          label: (
            <span onClick={(e) => e.stopPropagation()}>
              <PlatformPresetDropdown novelId={currentNovel?.id || novelId} textColor={THEME.textSecondary} compact />
            </span>
          ),
        }] : []),
        { key: 'preview', label: menuLabel('阅读预览', '按读者视角看本章；字号/纸面与写作区共用外观设置'), icon: <EyeOutlined />, onClick: () => setPreviewOpen(true) },
        ...(onOpenSnapshots ? [{ key: 'snapshots', label: menuLabel('章节快照', '历史版本对照与回滚'), icon: <HistoryOutlined />, onClick: onOpenSnapshots }] : []),
        {
          key: 'auto_refresh',
          label: menuLabel(`目录自动更新：${autoRefresh ? '开（点关）' : '关（点开）'}`, '外部文件变了目录自动刷新；目录列头也有开关'),
          icon: <SyncOutlined />,
          onClick: () => setAutoRefresh(!autoRefresh),
        },
        {
          key: 'format_more', label: '格式（对齐 / 列表）', icon: <AlignLeftOutlined />,
          children: [
            { key: 'align_left', label: '左对齐', onClick: () => editor?.chain().focus().setTextAlign('left').run() },
            { key: 'align_center', label: '居中', onClick: () => editor?.chain().focus().setTextAlign('center').run() },
            { key: 'align_right', label: '右对齐', onClick: () => editor?.chain().focus().setTextAlign('right').run() },
            { type: 'divider' as const },
            { key: 'olist', label: '有序列表', icon: <OrderedListOutlined />, onClick: () => editor?.chain().focus().toggleOrderedList().run() },
            { key: 'bullet', label: '无序列表', icon: <ListIcon />, onClick: () => editor?.chain().focus().toggleBulletList().run() },
          ],
        },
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
          value={novels.some((n) => String(n.id) === String(currentNovel?.id || novelId || '')) ? (currentNovel?.id || novelId) : undefined}
          placeholder="选择作品"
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
          options={novels.map(n => ({ value: n.id, label: n.title || '未命名作品' })).concat([{ value: '__new__', label: '+ 新建作品' }])}
          popupMatchSelectWidth={false}
        />

        {sep}
        {/* ── 创作组 ── */}
        {onOpenWriteStream && (
          <Tooltip title="AI 流式续写：在正文末尾接着写，可停止可撤销">
            <Button type="text" size="small" icon={<RobotOutlined />} onClick={onOpenWriteStream}
              style={labelBtnStyle} aria-label="AI 续写">
              {coreTextVisible && labelSpan('AI续写')}
            </Button>
          </Tooltip>
        )}
        {onOpenOutline && toolbarWidth >= 760 && (
          <Tooltip title="大纲设定总览（剧情/百科/人物/空间/时间线/势力）">
            <Button type="text" size="small" icon={<BookOutlined />} onClick={onOpenOutline}
              style={{ ...labelBtnStyle, color: THEME.accent }} aria-label="大纲管理">
              {coreTextVisible && labelSpan('大纲')}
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
              <Tooltip title="上下文关联设置：开启后 AI 续写/改写会带前文（点开调字数/章数）">
                <Button type="text" size="small" icon={<LinkOutlined />}
                  style={{ color: contextEnabled ? THEME.accent : THEME.textSecondary, padding: '0 6px', gap: 4 }}
                  aria-label="上下文关联设置">
                  {btnTextVisible && labelSpan('上下文')}
                </Button>
              </Tooltip>
            </Popover>
            <Switch size="small" checked={contextEnabled} onChange={setContextEnabled} aria-label="上下文关联开关" />
          </span>
        )}
        {/* B1 抽取新设定：原纸面「更新本章资料」迁入创作组；窄宽收进工具菜单（二选一不双显） */}
        {onExtractEntities && toolbarWidth >= 900 && (
          <Tooltip title="扫描本章正文，抽取设定库外的新人物与世界观，勾选确认后写入并支持撤销">
            <Button type="text" size="small" icon={<DatabaseOutlined />}
              data-testid="entity-scan-btn" loading={extractingEntities}
              onClick={onExtractEntities}
              style={labelBtnStyle} aria-label="抽取新设定">
              {btnTextVisible && labelSpan('抽取设定')}
            </Button>
          </Tooltip>
        )}
        {/* 平台预设上提：未设置状态常驻可见，不再藏在菜单底；窄宽收进工具菜单文档段首项 */}
        {toolbarWidth >= 1240 && (
          <span style={{ flexShrink: 0 }}>
            <PlatformPresetDropdown novelId={currentNovel?.id || novelId} textColor={THEME.textSecondary} compact />
          </span>
        )}

        {sep}
        {/* ── 编辑组 ── */}
        {onOpenFindReplace && toolbarWidth >= 820 && (
          <Tooltip title="正文查找替换 (Ctrl+F / Ctrl+H)">
            <Button type="text" size="small" icon={<SearchOutlined />}
              onClick={() => onOpenFindReplace('find')}
              style={labelBtnStyle} aria-label="查找替换">
              {btnTextVisible && labelSpan('查找')}
            </Button>
          </Tooltip>
        )}
        {onFormatOneClick && (
          <span style={{ display: 'inline-flex', alignItems: 'center', flexShrink: 0 }}>
            <Tooltip title="智能排版（默认保格式）：只删空段与段首尾空白，加粗/斜体/列表保留；点右侧箭头可选清格式档">
              <Button type="text" size="small" icon={<FormatPainterOutlined />}
                onClick={() => onFormatOneClick('keep')}
                style={{ color: THEME.textSecondary, padding: '0 2px 0 6px', gap: 4 }} aria-label="智能排版">
                {btnTextVisible && labelSpan('排版')}
              </Button>
            </Tooltip>
            <Dropdown trigger={['click']} menu={{ items: [
              { key: 'keep', label: menuLabel('仅整理空行与缩进（保留格式）', '删空段、段首尾空白归一，不动加粗/斜体/列表'), onClick: () => onFormatOneClick('keep') },
              { key: 'full', label: menuLabel('智能排版（段落+标点，清格式）', '规范化中文标点，但会清除加粗/斜体/对齐/列表，可撤销'), onClick: () => onFormatOneClick('full') },
            ] }}>
              <Tooltip title="智能排版选项：保格式 / 清格式两档">
                <Button type="text" size="small" aria-label="智能排版选项"
                  style={{ color: THEME.textSecondary, padding: '0 2px', minWidth: 16 }}>
                  <DownOutlined style={{ fontSize: 10 }} />
                </Button>
              </Tooltip>
            </Dropdown>
          </span>
        )}
        {toolbarWidth >= 820 && (<>
        <Tooltip title="撤销 (Ctrl+Z)">
          <Button type="text" size="small" icon={<UndoOutlined />} aria-label="撤销"
            onClick={() => editor?.chain().focus().undo().run()}
            style={{ color: THEME.textSecondary, flexShrink: 0, padding: '0 6px' }} />
        </Tooltip>
        <Tooltip title="重做 (Ctrl+Shift+Z)">
          <Button type="text" size="small" icon={<RedoOutlined />} aria-label="重做"
            onClick={() => editor?.chain().focus().redo().run()}
            style={{ color: THEME.textSecondary, flexShrink: 0, padding: '0 6px' }} />
        </Tooltip>
        </>)}
        {!formatCompact && (
          <>
            <Tooltip title="加粗 (Ctrl+B)">
              <Button type="text" size="small" icon={<BoldOutlined />} aria-label="加粗"
                onClick={() => editor?.chain().focus().toggleBold().run()}
                style={{ color: THEME.textSecondary, flexShrink: 0, padding: '0 6px' }} />
            </Tooltip>
            <Tooltip title="斜体 (Ctrl+I)">
              <Button type="text" size="small" icon={<ItalicOutlined />} aria-label="斜体"
                onClick={() => editor?.chain().focus().toggleItalic().run()}
                style={{ color: THEME.textSecondary, flexShrink: 0, padding: '0 6px' }} />
            </Tooltip>
          </>
        )}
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
          <Tooltip title={isZenMode ? '退出专注模式 (Esc)' : '专注模式：只留正文 (F11)'}>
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
              { key: 'review_chief_editor', label: menuLabel('全方位审稿', 'AI 精读：剧情/文笔/人物/过签评级，耗模型') },
              { key: 'review_de_ai', label: menuLabel('去AI味与毒点质检', 'AI 专项：只查 AI 腔、套话与毒点，耗模型') },
              { type: 'divider' as const },
              { key: 'open_guard_panel', label: menuLabel('章节质量体检', '本地规则秒查（0 消耗）：防吃书/错名/已故人物，可再开双模型终审') },
            ],
            onClick: ({ key }) => {
              if (key === 'open_guard_panel') { setGuardPanelOpen(true); return; }
              void startPersonaReview(key, {
                review_chief_editor: '全方位审稿',
                review_de_ai: '去AI味与毒点质检',
              }[key] || key);
            },
          }}
        >
          <Tooltip title="审稿：全方位审稿 / 去AI味质检 / 章节质量体检">
            <Button type="text" size="small" icon={<SafetyCertificateOutlined />}
              style={labelBtnStyle} aria-label="审稿">
              {coreTextVisible && labelSpan('审稿')}
              {dropArrow}
            </Button>
          </Tooltip>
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
          <Tooltip title="导出：全书打包 / 本章 TXT·Markdown">
            <Button type="text" size="small" icon={<ExportOutlined />}
              style={labelBtnStyle} aria-label="导出">
              {coreTextVisible && labelSpan('导出')}
              {dropArrow}
            </Button>
          </Tooltip>
        </Dropdown>
        <ChapterPublishControls
          entryLabel={toolbarWidth < 1240 ? '定稿' : undefined}
          novelId={currentNovel?.id || novelId}
          chapterId={chapterId}
          chapterTitle={propChapterTitle || ''}
          chapterContent={editor?.getHTML?.() || ''}
        />
        {/* 工具菜单（原「管理」16 项平铺）：按任务三段分组、每项带一句区别说明；
            行宽已迁外观浮层，格式进编辑段，平台预设宽屏上提工具栏 */}
        <Dropdown
          trigger={['click']}
          placement="bottomRight"
          menu={{ items: toolMenuItems, style: { maxHeight: '82vh', overflowY: 'auto' } }}
        >
          <Tooltip title="工具：创作工具 / 推演与检查 / 文档与格式">
            <Button type="text" size="small" icon={<AppstoreOutlined />}
              style={labelBtnStyle} aria-label="工具">
              {coreTextVisible && labelSpan('工具')}
              {dropArrow}
            </Button>
          </Tooltip>
        </Dropdown>
        {/* B4 保存异常态圆点：常态不占位；待保存/失败/同步中才在余光区出现，点击立即保存 */}
        {saveStatus !== 'saved' && (
          <Tooltip title={saveStatus === 'error' ? '保存失败，草稿在本地重试中——点这里立即重试' : saveStatus === 'saving' ? '正在保存…' : '有未保存修改——点这里立即保存（或 Ctrl+S）'}>
            <Button type="text" size="small" data-testid="toolbar-save-status"
              aria-label={saveStatus === 'error' ? '保存失败，点这里立即重试' : saveStatus === 'saving' ? '正在保存' : '有未保存修改，点这里立即保存'}
              disabled={saveStatus === 'saving'}
              onClick={() => void handleSave()}
              style={{ flexShrink: 0, padding: '0 6px', fontSize: 12,
                color: saveStatus === 'error' ? 'var(--ds-error)' : saveStatus === 'unsaved' ? 'var(--ds-warning)' : THEME.textTertiary }}>
              <span style={{ display: 'inline-block', width: 7, height: 7, borderRadius: '50%',
                marginRight: toolbarWidth >= 1400 ? 5 : 0,
                background: saveStatus === 'error' ? 'var(--ds-error)' : saveStatus === 'unsaved' ? 'var(--ds-warning)' : 'var(--ds-text-tertiary)' }} />
              {toolbarWidth >= 1400 && (saveStatus === 'error' ? '保存失败' : saveStatus === 'saving' ? '同步中' : '待保存')}
            </Button>
          </Tooltip>
        )}
      </div>

      {/* 创作控制抽屉（M2：版本管理/世界分支/剧情模拟/一致性检查，数据走真实端点） */}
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

      <M2ControlDrawer
        open={m2DrawerOpen}
        onClose={() => setM2DrawerOpen(false)}
        novelId={currentNovel?.id || novelId}
        currentChapterNo={currentChapterIndex || 1}
        getChapterText={() => (editor?.getText ? editor.getText() : '')}
        activeTab={m2ActiveTab}
      />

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
          <Button size="small" type="text" onClick={() => updateReadingPrefs({ fontSize: Math.max(14, readingPrefs.fontSize - 2) })}>A-</Button>
          <span style={{ fontSize: 12 }}>{readingPrefs.fontSize}</span>
          <Button size="small" type="text" onClick={() => updateReadingPrefs({ fontSize: Math.min(28, readingPrefs.fontSize + 2) })}>A+</Button>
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

      {/* V23: 导出面板（三段式 + 路径管理） */}
      <ExportModal
        open={exportModalOpen}
        onClose={() => setExportModalOpen(false)}
        novelId={String(currentNovel?.id || novelId || '')}
        readerNovelId={currentNovel?.id || novelId ? `bridge-${currentNovel?.id || novelId}` : ''}
        novelTitle={currentNovel?.title || '当前作品'}
        isDark={isDark}
        theme={THEME}
      />

      <Modal
        title={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <SafetyCertificateOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>{`${reviewTitle} · 审稿报告`}</span>
          </div>
        }
        open={reviewOpen}
        onCancel={() => setReviewOpen(false)}
        footer={
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%' }}>
            <Button
              type="text"
              icon={<CopyOutlined />}
              onClick={() => {
                navigator.clipboard.writeText(reviewReport);
                message.success('已复制完整审稿报告');
              }}
            >
              复制报告
            </Button>
            <div style={{ display: 'flex', gap: 8 }}>
              <Button
                type="primary"
                icon={<RobotOutlined />}
                onClick={() => {
                  const prompt = `请根据以下【${reviewTitle}】的审稿意见，对本章正文进行针对性修复与深度改写：\n\n${reviewReport}`;
                  navigator.clipboard.writeText(prompt);
                  useGlobalAIAssistantStore.getState().setOpen(true);
                  setReviewOpen(false);
                  message.success('已复制改写指令并展开 AI 助手，可直接粘贴发送');
                }}
              >
                带入 AI 助手深度改写
              </Button>
              <Button onClick={() => setReviewOpen(false)}>关闭</Button>
            </div>
          </div>
        }
        width={panelWidth(780)}
      >
        {reviewLoading ? (
          <div style={{ padding: 40, textAlign: 'center' }}>
            <Spin size="large" />
            <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
              AI 专家正在精读审稿中（检查文笔、情节、AI味与网文毒点）...
            </div>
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
                    {score !== undefined && (
                      <div style={{
                        fontSize: 24,
                        fontWeight: 700,
                        color: score >= 80 ? 'var(--ds-success)' : score >= 60 ? 'var(--ds-warning)' : 'var(--ds-error)',
                      }}>
                        {score} <span style={{ fontSize: 13, fontWeight: 'normal', color: THEME.textSecondary }}>分</span>
                      </div>
                    )}
                    {(() => {
                      const gradeMatch = String(reviewReport || '').match(/过签评级[：:]\s*([SABC])/i);
                      const derivedGrade =
                        gradeMatch?.[1]?.toUpperCase() ||
                        (score !== undefined
                          ? score >= 88
                            ? 'S'
                            : score >= 78
                              ? 'A'
                              : score >= 65
                                ? 'B'
                                : 'C'
                          : null);
                      if (!derivedGrade) return null;
                      const gradeColor =
                        derivedGrade === 'S'
                          ? 'gold'
                          : derivedGrade === 'A'
                            ? 'success'
                            : derivedGrade === 'B'
                              ? 'warning'
                              : 'error';
                      return (
                        <Tag color={gradeColor} style={{ fontWeight: 700, fontSize: 13, marginInlineEnd: 0 }}>
                          过签评级 {derivedGrade}
                        </Tag>
                      );
                    })()}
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
                            onClick={() => {
                              const p = `请针对以下审稿问题对本章正文进行改写修复：\n【问题】${f.message}\n${f.evidence ? `【原文证据】${f.evidence}\n` : ''}${f.suggestion ? `【建议】${f.suggestion}\n` : ''}`;
                              navigator.clipboard.writeText(p);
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
        <GuardPanel
          text={editor?.getText?.() || ''}
          chapterNo={Number(currentChapterIndex) + 1}
          novelId={String(currentNovel?.id || novelId || '')}
        />
      </EditorBottomDock>
    </div>
  );
}

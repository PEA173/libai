/**
 * EditorToolbar.tsx
 * 编辑器顶部工具栏子组件
 *
 * 从 ChapterEditor.tsx 拆分而出（约235行JSX）
 *
 * 功能：
 * 1. 返回按钮（导航到 /）
 * 2. 作品选择器 Select（含新建作品功能）
 * 3. 章节标题编辑（inline editable Text）
 * 4. 格式工具栏（撤销/重做/加粗/斜体/下划线/对齐/列表）
 * 5. 保存状态指示 + 保存按钮
 * 6. 策略设置按钮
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
import { ToolbarActions } from '../../components/layout/WorkbenchToolbar';
import { runPersonaReview } from '@/api/creative';
import { readStoredGenerationStrategy } from './enhancementTypes';
import {
  ArrowLeftOutlined,
  SaveOutlined,
  BoldOutlined,
  ItalicOutlined,
  UnderlineOutlined,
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
  ShareAltOutlined,
  CopyOutlined,
  RobotOutlined,
  FileMarkdownOutlined,
  BookOutlined,
  SearchOutlined,
  FullscreenOutlined,
  FieldTimeOutlined,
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
  saveStatus: 'saved' | 'saving' | 'unsaved';
  handleSave: () => Promise<void>;
  // 策略
  setPolicyPanelOpen: (v: boolean) => void;
  // 热梗
  handleAcceptMeme?: (meme: any, adapted?: string) => void;
  // 作品操作
  setCurrentNovel: (novel: any) => void;
  addNovel: (data: any) => Promise<any>;
  loadChapters: (novelId: string) => Promise<any>;
  setSelectedChapter: (v: string) => void;
  setLocalChapterId: (v: string | null) => void;
  setSaveStatus: (v: 'saved' | 'saving' | 'unsaved') => void;
  // P0-004 一键排版回调 (可选, 由 ChapterEditor 注入)
  onFormatOneClick?: () => void;
  // 打开/展开中间 AI 成文工作台（由 ChapterEditor 注入）
  onOpenWorkbench?: () => void;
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
  // 打开移动端灵感闪记与局域网漫游
  onOpenMobileSync?: () => void;
  // 打开创作评审团面板（由 ChapterEditor 注入）
  onOpenSwarmWarRoom?: () => void;
  // 打开章节历史快照时光机与双栏对照 (Snapshots)
  onOpenSnapshots?: () => void;
  // 打开正文查找与替换栏 (Ctrl+F)
  onOpenFindReplace?: () => void;
  // 打开划段批注三改法红绿 Diff 弹窗
  onOpenThreeWays?: () => void;
  // 打开「人物和账」写后结算确认单
  onOpenLedgerSettle?: () => void;
  // 打字机垂直居中模式
  typewriterMode?: boolean;
  onToggleTypewriterMode?: () => void;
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
    setSaveStatus,
    onFormatOneClick,
    onOpenWorkbench,
    onOpenOutline,
    onOpenInspiration,
    onOpenWorldTimeline,
    onOpenSnapshots,
    onOpenFindReplace,
    onOpenThreeWays,
    onOpenLedgerSettle,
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

  // 阈值参考：辅助与上下文控件已上提至面包屑行右侧 ToolbarActions，主工具栏大幅减负
  // < 720px：次要按钮文字自适应折叠为图标；< 560px：格式/保存进一步紧凑，确保左右双面板全开时永不遮挡
  const btnTextVisible = toolbarWidth >= 720;
  const formatCompact = toolbarWidth < 560;

  /* ========== 创作控制（M2）：编辑器内抽屉，别处没有第二个入口 ==========
   * 这里原来还挂着 7 个「分析工具」（人物关系图谱/世界地图/…），与活动栏「创作工具」
   * 侧视图是同一批目的地，且名字各抄一份已经漂移（下拉写「人物关系图谱」，
   * 侧栏与工具条写「人物关系」）。下拉已删：8 个工具的唯一入口在左侧活动栏，
   * 名字只有一份（reader/toolLabels.ts）。未同步作品的引导由 ToolsLayout 的
   * ImportPanel 承接，不再由工具条弹确认框。
   */
  const creationControlItems = [
    { key: 'deduce', label: '推演后续剧情', icon: <ForkOutlined /> },
    { key: 'emerge', label: '模拟角色互动', icon: <PlayCircleOutlined /> },
    { key: 'consistency', label: '检查剧情漏洞', icon: <SafetyCertificateOutlined /> },
    ...(onOpenThreeTierOutline || onOpenMicroAesthetic || onOpenStateDelta
      ? [
          { type: 'divider' as const },
          ...(onOpenThreeTierOutline ? [{ key: 'three_tier_outline', label: '章节细纲拆解', icon: <BookOutlined /> }] : []),
          ...(onOpenMicroAesthetic ? [{ key: 'micro_aesthetic', label: '句段节奏调优', icon: <FormatPainterOutlined /> }] : []),
          ...(onOpenStateDelta ? [{ key: 'state_delta', label: '人物伤势与物品状态', icon: <HistoryOutlined /> }] : []),
        ]
      : []),
  ];
  const [m2DrawerOpen, setM2DrawerOpen] = useState(false);
  const [m2ActiveTab, setM2ActiveTab] = useState('deduce');
  /* 导出面板（编辑器内，三段式 + 路径管理） */
  const [exportModalOpen, setExportModalOpen] = useState(false);
  const [guardPanelOpen, setGuardPanelOpen] = useState(false);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [reviewLoading, setReviewLoading] = useState(false);
  const [reviewTitle, setReviewTitle] = useState('');
  const [reviewReport, setReviewReport] = useState('');

  /* ---- 文件下载辅助函数 ---- */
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

  /* ---- 导出当前章节 TXT（规范化段首全角双空格缩进） ---- */
  const handleExportCurrentChapterTxt = () => {
    const text = String(editor?.getText?.() || '').trim();
    if (!text) {
      message.warning('当前章节无正文内容，无法导出');
      return;
    }
    const formatted = text
      .split(/\r?\n/)
      .map((line: string) => {
        const trimmed = line.trim().replace(/^[\s\u3000\t]+/, '');
        return trimmed ? `\u3000\u3000${trimmed}` : '';
      })
      .filter(Boolean)
      .join('\n\n');
    const title = propChapterTitle || '当前章节';
    downloadTextFile(`${title}\n\n${formatted}`, `${title}.txt`);
    message.success(`已导出《${title}》TXT 文件`);
  };

  /* ---- 导出当前章节 Markdown ---- */
  const handleExportCurrentChapterMd = () => {
    const text = String(editor?.getText?.() || '').trim();
    if (!text) {
      message.warning('当前章节无正文内容，无法导出');
      return;
    }
    const title = propChapterTitle || '当前章节';
    downloadTextFile(`# ${title}\n\n${text}`, `${title}.md`, 'text/markdown;charset=utf-8');
    message.success(`已导出《${title}》Markdown 文件`);
  };

  /* ---- 导出全书 TXT ---- */
  const handleExportBookTxt = async () => {
    const nid = currentNovel?.id || novelId;
    if (!nid) {
      message.warning('未选择作品，无法导出');
      return;
    }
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
        const formattedPlain = plain
          .split(/\r?\n/)
          .map((line: string) => {
            const trimmed = line.trim().replace(/^[\s\u3000\t]+/, '');
            return trimmed ? `\u3000\u3000${trimmed}` : '';
          })
          .filter(Boolean)
          .join('\n\n');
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
    if (!content) {
      message.warning('当前章节没有正文，先写内容再审稿');
      return;
    }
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

  /** M2 创作控制入口：打开编辑器内抽屉并切到该 tab */
  const openM2Tool = (tab: string) => {
    setM2ActiveTab(tab);
    setM2DrawerOpen(true);
  };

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
        padding: '0 14px',
        background: THEME.toolbarBg,
        flexShrink: 0,
        overflow: 'hidden',
        whiteSpace: 'nowrap',
      }}
    >
      {/* 上提至面包屑行右侧（充分利用面包屑行空白区域，左右双面板展开时所有功能仍完整可见） */}
      <ToolbarActions>
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexWrap: 'nowrap' }}>
          {/* 平台特化微观节奏一键策略胶囊 */}
          <PlatformPresetDropdown
            novelId={currentNovel?.id || novelId}
            textColor={THEME.textSecondary}
          />

          {/* 故事时间线与地理格局速览 */}
          {onOpenWorldTimeline && (
            <Tooltip title="时间线与地理速览（查看或记录故事时间节点、纪年与世界地理）">
              <Button
                type="text"
                size="small"
                icon={<FieldTimeOutlined />}
                onClick={onOpenWorldTimeline}
                style={{ color: THEME.textSecondary, paddingInline: 6 }}
                aria-label="时间线与地理速览"
              >
                {btnTextVisible && '时间线'}
              </Button>
            </Tooltip>
          )}

          {/* 章节快照时光机与双栏对照 (Snapshots) */}
          {onOpenSnapshots && (
            <Tooltip title="章节快照与历史版本双栏对照 (Snapshots)">
              <Button
                type="text"
                size="small"
                icon={<HistoryOutlined />}
                onClick={onOpenSnapshots}
                style={{ color: THEME.textSecondary, paddingInline: 6 }}
                aria-label="章节快照"
              >
                {btnTextVisible && '快照'}
              </Button>
            </Tooltip>
          )}

          {/* AI 增强策略设置（含金手指保密 / 3档去AI味洗稿 / 按目标字数精简 / TXT文风蒸馏） */}
          <Tooltip title="AI 增强策略设置：金手指保密 / 3档去AI味洗稿 / 按目标字数精简 / 长文蒸馏文风卡">
            <Button
              type="text"
              size="small"
              data-testid="toolbar-policy-btn"
              icon={<SafetyOutlined />}
              onClick={() => setPolicyPanelOpen(true)}
              style={{ color: THEME.textSecondary, paddingInline: 6 }}
              aria-label="策略设置"
            >
              {btnTextVisible && '策略与洗稿'}
            </Button>
          </Tooltip>

          {/* 上下文关联开关 */}
          {contextEnabled !== undefined && setContextEnabled && (
            <>
              <div style={{ width: 1, height: 16, background: THEME.border, margin: '0 4px', flexShrink: 0 }} />
              <Popover
                trigger="click"
                placement="bottomRight"
                content={
                  <ContextLinkBar
                    THEME={THEME}
                    contextEnabled={contextEnabled}
                    setContextEnabled={setContextEnabled}
                    contextCharCount={contextCharCount ?? 2000}
                    setContextCharCount={setContextCharCount ?? (() => {})}
                    contextChapterCount={contextChapterCount ?? null}
                    setContextChapterCount={setContextChapterCount ?? (() => {})}
                    novelId={currentNovel?.id || novelId}
                    chapterId={chapterId}
                  />
                }
              >
                <Button
                  type="text"
                  size="small"
                  icon={<ShareAltOutlined />}
                  style={{
                    color: contextEnabled ? THEME.accent : THEME.textSecondary,
                    fontSize: 12,
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 3,
                    paddingInline: 6,
                  }}
                  aria-label="上下文关联选项"
                >
                  {btnTextVisible ? '上下文关联' : '上下文'}
                </Button>
              </Popover>
              <Switch
                size="small"
                checked={contextEnabled}
                onChange={setContextEnabled}
                style={{ background: contextEnabled ? THEME.accent : undefined }}
                aria-label="上下文关联开关"
              />
            </>
          )}
        </div>
      </ToolbarActions>

      {/* 左侧：返回 + 作品名 + 核心工具 + 深度推演下拉（自适应横向微滚动） */}
      <div
        className="ds-mobile-scroll-x"
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 6,
          flex: 1,
          minWidth: 0,
          overflowX: 'auto',
          scrollbarWidth: 'none',
        }}
      >
        <Tooltip title="返回书架">
          <Button
            type="text"
            icon={<ArrowLeftOutlined />}
            style={{ color: THEME.textSecondary, flexShrink: 0 }}
            size="small"
            onClick={async () => {
              if (saveStatus === 'unsaved') {
                try {
                  message.loading({ content: '正在保存当前章节...', key: 'nav-save', duration: 1 });
                  await handleSave();
                } catch (e) {
                  console.warn('返回书架前自动保存失败:', e);
                }
              }
              navigate('/');
            }}
            aria-label="返回书架"
          />
        </Tooltip>

        <Select
          value={currentNovel?.id || novelId || undefined}
          style={{ width: 128, flexShrink: 0 }}
          size="small"
          onChange={async (value) => {
            if (value === '__new__') {
              // 新建作品前先检查并保存当前未保存的章节
              if (saveStatus === 'unsaved') {
                try {
                  await handleSave();
                } catch (e) {
                  console.warn('新建作品前自动保存上一作品章节失败:', e);
                }
              }
              // 新建作品
              try {
                message.loading({ content: '正在创建新作品...', key: 'newNovel' });
                const newNovel = await addNovel({
                  title: '未命名作品',
                  author: '',
                  synopsis: '',
                  tags: [],
                  status: 'writing',
                  genre: [],
                  wordCount: 0,
                  chapterCount: 0,
                });
                if (newNovel) {
                  setCurrentNovel(newNovel);
                  await loadChapters(newNovel.id);
                  // 自动选中第一章（刚创建的）
                  const state = useNovelStore.getState();
                  const firstChapter = state.chapters.find(c => c.novelId === newNovel.id);
                  if (firstChapter) {
                    setSelectedChapter(firstChapter.id);
                    setLocalChapterId(firstChapter.id);
                    setChapterTitle(firstChapter.title);
                    editor?.commands.setContent('');
                    setSaveStatus('saved');
                  }
                  message.success({ content: '新作品已创建，已自动创建第一章!', key: 'newNovel' });
                  // P1-1 全入口上下文：同步 URL，保证刷新/恢复后仍停留在新作品
                  navigate(`/chapters/${newNovel.id}`);
                }
              } catch (err) {
                message.error({ content: '创建作品失败', key: 'newNovel' });
              }
            } else {
              // 切换作品前先检查并保存当前未保存的章节
              if (saveStatus === 'unsaved') {
                try {
                  await handleSave();
                } catch (e) {
                  console.warn('切换作品前自动保存失败:', e);
                }
              }
              const novel = novels.find(n => n.id === value);
              if (novel) {
                setCurrentNovel(novel);
                // 非阻塞触发后台章节刷新（已去重）；立刻切换路由由 ChapterEditor 从缓存 0ms 秒开或直拉首章
                void loadChapters(novel.id);
                setSelectedChapter('');
                setLocalChapterId(null);
                setChapterTitle('');
                navigate(`/chapters/${novel.id}`);
              }
            }
          }}
          options={novels.map(n => ({ value: n.id, label: n.title || '未命名作品' })).concat([{ value: '__new__', label: '+ 新建作品' }])}
          popupMatchSelectWidth={false}
        />

        {/* 剧情沙盘入口（四项推演 + 三层因果细纲/微观美学/物理状态追踪） */}
        <Dropdown
          menu={{
            items: creationControlItems,
            onClick: ({ key }) => {
              if (key === 'three_tier_outline') {
                onOpenThreeTierOutline?.();
              } else if (key === 'micro_aesthetic') {
                onOpenMicroAesthetic?.();
              } else if (key === 'state_delta') {
                onOpenStateDelta?.();
              } else {
                openM2Tool(key);
              }
            },
          }}
          trigger={['click']}
          placement="bottomLeft"
        >
          <Button
            type="text"
            size="small"
            icon={<AppstoreOutlined />}
            style={{ color: THEME.accent, flexShrink: 0 }}
            aria-label="剧情沙盘"
          >
            <span style={{ fontSize: 13 }}>{btnTextVisible ? '剧情沙盘' : '沙盘'}</span>
            <DownOutlined style={{ fontSize: 10 }} />
          </Button>
        </Dropdown>

        {/* AI成文工作台入口：明确中文文字按钮，一键展开中间 AI 成文工作台（含连写多章自动驾驶） */}
        <Tooltip title="打开 AI 成文工作台（含多卡生成与「连写多章」自动驾驶）">
          <Button
            type="text"
            size="small"
            icon={<FileTextOutlined />}
            onClick={onOpenWorkbench}
            style={{ color: THEME.textSecondary, flexShrink: 0 }}
            aria-label="打开AI成文工作台"
          >
            {btnTextVisible && <span style={{ fontSize: 13 }}>AI成文</span>}
          </Button>
        </Tooltip>

        {/* 大纲管理入口：一键直达六大维度大纲设定总览 */}
        {onOpenOutline && (
          <Tooltip title="大纲设定总览（剧情/百科/人物/空间/时间线/势力）">
            <Button
              type="text"
              size="small"
              icon={<BookOutlined />}
              onClick={onOpenOutline}
              style={{ color: THEME.accent, flexShrink: 0 }}
              aria-label="大纲管理"
            >
              {btnTextVisible && <span style={{ fontSize: 13 }}>大纲管理</span>}
            </Button>
          </Tooltip>
        )}

        {/* 灵感暂存箱入口：打开弹窗选择器，多选灵感临时引用 */}
        <Tooltip title="灵感暂存箱：选择灵感临时引用给创作AI或评审团讨论">
          <Button
            type="text"
            size="small"
            icon={<BulbOutlined />}
            onClick={onOpenInspiration}
            style={{ color: 'var(--ds-warning)', flexShrink: 0 }}
            aria-label="灵感暂存箱"
          >
            {btnTextVisible && <span style={{ fontSize: 13 }}>灵感</span>}
          </Button>
        </Tooltip>


        {/* 章节发布（T-261）：发布入口 + 已发布徽标 + 版本记录。
            徽标只在确实发布过时出现；未发布这块什么都不显示。 */}
        <ChapterPublishControls
          novelId={currentNovel?.id || novelId}
          chapterId={chapterId}
          chapterTitle={propChapterTitle || ''}
          chapterContent={editor?.getHTML?.() || ''}
        />

        <div style={{ width: 1, height: 20, background: THEME.border, flexShrink: 0 }} />
      </div>

      {/* 右侧：格式工具 + 保存状态 + 快照策略（常驻右侧，确保保存按钮 100% 始终可见） */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 4,
          flexShrink: 0,
          marginLeft: 'auto',
          background: THEME.toolbarBg,
          paddingLeft: 8,
          boxShadow: '-8px 0 12px -4px var(--ds-overlay-modal)',
        }}
      >
        {/* 格式工具 + 导出：统一收纳到单个下拉（避免多面板展开时顶部被挤压导致按钮重叠） */}
        <Dropdown
          menu={{
            items: [
              { key: 'export_bible', label: '导出与投稿打包（Word / 投稿ZIP / 建书包）', icon: <ExportOutlined />, onClick: () => setExportModalOpen(true) },
              { key: 'find_replace', label: '本章 / 全书查找替换 (Ctrl+F)', icon: <SearchOutlined />, onClick: () => onOpenFindReplace?.() },
              { type: 'divider' },
              { key: 'undo', label: '撤销', icon: <UndoOutlined />, onClick: () => editor?.chain().focus().undo().run() },
              { key: 'redo', label: '重做', icon: <RedoOutlined />, onClick: () => editor?.chain().focus().redo().run() },
              { type: 'divider' },
              { key: 'bold', label: '加粗', icon: <BoldOutlined />, onClick: () => editor?.chain().focus().toggleBold().run() },
              { key: 'italic', label: '斜体', icon: <ItalicOutlined />, onClick: () => editor?.chain().focus().toggleItalic().run() },
              { key: 'underline', label: '下划线', icon: <UnderlineOutlined />, disabled: true },
              { type: 'divider' },
              {
                key: 'align', label: '对齐方式', icon: <AlignLeftOutlined />,
                children: [
                  { key: 'left', label: '左对齐', onClick: () => editor?.chain().focus().setTextAlign('left').run() },
                  { key: 'center', label: '居中', onClick: () => editor?.chain().focus().setTextAlign('center').run() },
                  { key: 'right', label: '右对齐', onClick: () => editor?.chain().focus().setTextAlign('right').run() },
                ],
              },
              { type: 'divider' },
              { key: 'olist', label: '有序列表', icon: <OrderedListOutlined />, onClick: () => editor?.chain().focus().toggleOrderedList().run() },
              { key: 'bullet', label: '无序列表', icon: <ListIcon />, onClick: () => editor?.chain().focus().toggleBulletList().run() },
              { type: 'divider' },
              { key: 'three_ways', label: '划段给出 3 种改法', icon: <FormatPainterOutlined />, onClick: () => onOpenThreeWays?.() },
              { key: 'ledger_settle', label: '写完更新人物状态', icon: <FileTextOutlined />, onClick: () => onOpenLedgerSettle?.() },
              { key: 'format', label: '一键排版', icon: <FormatPainterOutlined />, onClick: () => onFormatOneClick?.() },
              { type: 'divider' },
              {
                key: 'quick_export_sub',
                label: '快捷导出单章 / TXT',
                icon: <FileTextOutlined />,
                children: [
                  { key: 'export_chapter_txt', label: '导出本章 TXT', icon: <FileTextOutlined />, onClick: handleExportCurrentChapterTxt },
                  { key: 'export_chapter_md', label: '导出本章 Markdown', icon: <FileMarkdownOutlined />, onClick: handleExportCurrentChapterMd },
                  { key: 'export_book_txt', label: '导出全书 TXT', icon: <ExportOutlined />, onClick: handleExportBookTxt },
                ],
              },
              { type: 'divider' },
              { key: 'zen_mode', label: props.isZenMode ? '退出全屏专注写作' : '全屏专注写作', icon: <FullscreenOutlined />, onClick: () => props.onToggleZenMode?.() },
            ],
          }}
          trigger={['click']}
        >
          <Tooltip title="格式工具与导出">
            <Button
              type="text"
              size="small"
              icon={<DownOutlined />}
              style={{ color: THEME.textSecondary, fontSize: 12, display: 'flex', alignItems: 'center', gap: 3 }}
            >
              {formatCompact ? '格式' : '格式与导出'}
            </Button>
          </Tooltip>
        </Dropdown>

        <div style={{ width: 1, height: 20, background: THEME.border, margin: '0 8px' }} />

        {/* 合并保存按钮：单一按钮按状态区分外观（未保存=高亮「保存」/ 已保存=绿色「已保存」/ 保存中=loading） */}
        <Button
          type={saveStatus === 'unsaved' ? 'primary' : 'text'}
          size="small"
          icon={<SaveOutlined />}
          onClick={handleSave}
          loading={saveStatus === 'saving'}
          aria-label="保存"
          style={{
            color: saveStatus === 'saved' ? 'var(--ds-success)' : saveStatus === 'unsaved' ? undefined : THEME.textSecondary,
            marginRight: 6,
          }}
        >
          {!formatCompact && (saveStatus === 'saved' ? '已保存' : saveStatus === 'saving' ? '保存中' : '保存')}
        </Button>

        <Dropdown
          trigger={['click']}
          menu={{
            items: [
              { key: 'review_chief_editor', label: '📝 全方位审稿（剧情/文笔/人物/过签评级）' },
              { key: 'review_de_ai', label: '🛡️ 去AI味与毒点质检' },
              { type: 'divider' },
              { key: 'open_guard_panel', label: '🔍 章节质量体检（本地秒查/防吃书/双模型终审）' },
            ],
            onClick: ({ key }) => {
              if (key === 'open_guard_panel') {
                setGuardPanelOpen(true);
                return;
              }
              void startPersonaReview(
                key,
                {
                  review_chief_editor: '全方位审稿',
                  review_de_ai: '去AI味与毒点质检',
                }[key] || key,
              );
            },
          }}
        >
          <Button type="text" size="small" icon={<SafetyCertificateOutlined />} style={{ color: THEME.textSecondary }}>
            {!formatCompact && '审稿'}
          </Button>
        </Dropdown>
      </div>

      {/* 创作控制抽屉（M2：版本管理/世界分支/剧情模拟/一致性检查，数据走真实端点） */}
      <M2ControlDrawer
        open={m2DrawerOpen}
        onClose={() => setM2DrawerOpen(false)}
        novelId={currentNovel?.id || novelId}
        currentChapterNo={currentChapterIndex || 1}
        getChapterText={() => (editor?.getText ? editor.getText() : '')}
        activeTab={m2ActiveTab}
      />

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

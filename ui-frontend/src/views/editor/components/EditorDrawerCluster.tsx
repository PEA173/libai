import React, { Suspense, lazy, useEffect, useState } from 'react';
import type { ThemeColors } from '../editorTypes';
import type { HighlightEntity } from '../extensions/EntityHighlighter';
import type { TabooWordItem } from '../extensions/TabooWordHighlighter';
import type { StateLedgerTab } from '../StateDeltaDrawer';
import type { WorldTimelineTab } from './WorldTimelineDrawer';

/* ========== 工业级深水区大型抽屉：按需代码分割（Code Splitting） ========== */
const ThreeTierOutlineDrawer = lazy(() =>
  import('../ThreeTierOutlineDrawer').then((m) => ({ default: m.ThreeTierOutlineDrawer }))
);
const MicroAestheticDrawer = lazy(() =>
  import('../MicroAestheticDrawer').then((m) => ({ default: m.MicroAestheticDrawer }))
);
const StateDeltaDrawer = lazy(() =>
  import('../StateDeltaDrawer').then((m) => ({ default: m.StateDeltaDrawer }))
);
const ChapterSnapshotDrawer = lazy(() => import('../ChapterSnapshotDrawer'));
const EntityQuickPeekModal = lazy(() => import('./EntityQuickPeekModal'));
const TabooWordSinkerModal = lazy(() => import('./TabooWordSinkerModal'));
const WorldTimelineDrawer = lazy(() => import('./WorldTimelineDrawer'));

/**
 * 首次打开才挂载（2026-12-23 冷启动帧率）：旧实现 7 个 lazy 抽屉关着也全挂载，
 * 冷启动即并发加载+解析全部抽屉 chunk（实测 3755ms 处 203ms 长任务且与正文首渲染抢主线程）。
 * 改为 open 过一次才挂载、之后保活（关闭动画/内部状态不丢）。
 */
function useEverOpened(open: boolean): boolean {
  const [ever, setEver] = useState(open);
  useEffect(() => { if (open) setEver(true); }, [open]);
  return ever || open;
}

export interface EditorDrawerClusterProps {
  threeTierDrawerOpen: boolean;
  setThreeTierDrawerOpen: (open: boolean) => void;
  novelId: string;
  handleJumpToChapter: (chapterNumOrIndex: number, keyword?: string) => any;
  onInsertOutlinePrompt: (promptText: string) => void;

  microAestheticDrawerOpen: boolean;
  setMicroAestheticDrawerOpen: (open: boolean) => void;
  chapterTitle: string;
  chapterContent: string;
  jumpToSnippet: (snippetText: string) => void;
  handleAestheticApplyPatch: (originalText: string, replacementText: string) => void;
  /** 整章正文替换（官方硬检测一键修正用） */
  onReplaceChapterContent: (nextText: string) => void;

  localChapterId: string;

  stateDeltaDrawerOpen: boolean;
  setStateDeltaDrawerOpen: (open: boolean) => void;
  /** 状态账打开时落到的页签（查账/结算） */
  stateDeltaTab: StateLedgerTab;
  currentChapterIndex: number;

  snapshotDrawerOpen: boolean;
  setSnapshotDrawerOpen: (open: boolean) => void;
  onRollbackContent: (newContent: string) => void;

  worldTimelineDrawerOpen: boolean;
  setWorldTimelineDrawerOpen: (open: boolean) => void;
  /** 世界观地图/时间线抽屉打开时落到的页签 + 每次打开递增的信号（直达落位） */
  worldTimelineTab: Extract<WorldTimelineTab, 'map' | 'timeline'>;
  worldTimelineTabSignal: number;
  /** 批5 完整度去修定位：地图定位地点 / 时间线定位事件 */
  worldTimelineFocus?: { kind: 'location' | 'event'; id: number; seq: number } | null;
  onOpenFullMap?: () => void;
  /** 地图空态「从本章抽取设定」入口 */
  onExtractSettings?: () => void;

  peekModalVisible: boolean;
  setPeekModalVisible: (visible: boolean) => void;
  peekModalMode: 'peek' | 'sink';
  selectedEntity: HighlightEntity | null;
  sinkInitialName: string;
  /** 沉淀模式预选类型（左栏伏笔新建直达） */
  sinkInitialType?: HighlightEntity['type'];
  sinkContextText: string;
  activeNovelId: string;
  theme: ThemeColors;
  isDark: boolean;
  handleEntityCreated: (newEntity: HighlightEntity) => void;
  handleEntityUpdated: (updatedEntity: HighlightEntity) => void;
  handleSendSelectionToChat: (text: string) => void;
  handleJumpToOccurrence: (keyword: string) => void;

  tabooModalVisible: boolean;
  setTabooModalVisible: (visible: boolean) => void;
  tabooInitialWord: string;
  handleTabooSinkerSuccess: (newItem: TabooWordItem) => void;

}

export const EditorDrawerCluster: React.FC<EditorDrawerClusterProps> = ({
  threeTierDrawerOpen,
  setThreeTierDrawerOpen,
  novelId,
  handleJumpToChapter,
  onInsertOutlinePrompt,

  microAestheticDrawerOpen,
  setMicroAestheticDrawerOpen,
  chapterTitle,
  chapterContent,
  jumpToSnippet,
  handleAestheticApplyPatch,
  onReplaceChapterContent,

  localChapterId,

  stateDeltaDrawerOpen,
  setStateDeltaDrawerOpen,
  stateDeltaTab,
  currentChapterIndex,

  snapshotDrawerOpen,
  setSnapshotDrawerOpen,
  onRollbackContent,

  worldTimelineDrawerOpen,
  setWorldTimelineDrawerOpen,
  worldTimelineTab,
  worldTimelineTabSignal,
  worldTimelineFocus,
  onOpenFullMap,
  onExtractSettings,

  peekModalVisible,
  setPeekModalVisible,
  peekModalMode,
  selectedEntity,
  sinkInitialName,
  sinkInitialType,
  sinkContextText,
  activeNovelId,
  theme,
  isDark,
  handleEntityCreated,
  handleEntityUpdated,
  handleSendSelectionToChat,
  handleJumpToOccurrence,

  tabooModalVisible,
  setTabooModalVisible,
  tabooInitialWord,
  handleTabooSinkerSuccess,

}) => {
  const mountThreeTier = useEverOpened(threeTierDrawerOpen);
  const mountMicro = useEverOpened(microAestheticDrawerOpen);
  const mountStateDelta = useEverOpened(stateDeltaDrawerOpen);
  const mountSnapshot = useEverOpened(snapshotDrawerOpen);
  const mountPeek = useEverOpened(peekModalVisible);
  const mountTaboo = useEverOpened(tabooModalVisible);
  const mountTimeline = useEverOpened(worldTimelineDrawerOpen);
  return (
    <>
      <Suspense fallback={null}>
        {/* 三层因果大纲工业链路抽屉 */}
        {mountThreeTier && (<ThreeTierOutlineDrawer
          open={threeTierDrawerOpen}
          onClose={() => setThreeTierDrawerOpen(false)}
          novelId={String(novelId)}
          onJumpToChapter={handleJumpToChapter}
          onInsertOutlinePrompt={onInsertOutlinePrompt}
        />)}

        {/* 微观文字美学审读矩阵抽屉 */}
        {mountMicro && (<MicroAestheticDrawer
          open={microAestheticDrawerOpen}
          onClose={() => setMicroAestheticDrawerOpen(false)}
          chapterTitle={chapterTitle}
          chapterContent={chapterContent}
          novelId={String(novelId)}
          chapterNo={currentChapterIndex}
          onJumpToExcerpt={jumpToSnippet}
          onApplyPatch={handleAestheticApplyPatch}
          onReplaceContent={onReplaceChapterContent}
        />)}

        {/* 状态账一账（伤势与物品 / 写完结算两页签；手机备忘已并入素材箱） */}
        {mountStateDelta && (<StateDeltaDrawer
          open={stateDeltaDrawerOpen}
          initialTab={stateDeltaTab}
          onClose={() => setStateDeltaDrawerOpen(false)}
          novelId={String(novelId)}
          currentChapterNo={currentChapterIndex}
          chapterTitle={chapterTitle}
          chapterContent={chapterContent}
        />)}

        {/* 章节快照时光机与双栏对照抽屉 */}
        {mountSnapshot && (<ChapterSnapshotDrawer
          open={snapshotDrawerOpen}
          onClose={() => setSnapshotDrawerOpen(false)}
          novelId={String(novelId)}
          chapterId={localChapterId}
          currentContent={chapterContent}
          onRollbackContent={onRollbackContent}
        />)}

        {/* 实体即时速览与沉淀卡片 */}
        {mountPeek && (<EntityQuickPeekModal
          visible={peekModalVisible}
          onClose={() => setPeekModalVisible(false)}
          mode={peekModalMode}
          entity={selectedEntity}
          initialName={sinkInitialName}
          initialSinkType={sinkInitialType}
          contextText={sinkContextText}
          novelId={String(activeNovelId)}
          theme={theme}
          isDark={isDark}
          onEntityCreated={handleEntityCreated}
          onEntityUpdated={handleEntityUpdated}
          onSendToChat={handleSendSelectionToChat}
          onJumpToOccurrence={handleJumpToOccurrence}
          onJumpToChapter={handleJumpToChapter}
        />)}

        {/* 避讳词拉黑沉淀卡片 */}
        {mountTaboo && (<TabooWordSinkerModal
          visible={tabooModalVisible}
          onClose={() => setTabooModalVisible(false)}
          initialWord={tabooInitialWord}
          novelId={String(activeNovelId)}
          theme={theme}
          onSuccess={handleTabooSinkerSuccess}
        />)}

        {/* 时间线与世界观地图抽屉 */}
        {mountTimeline && (<WorldTimelineDrawer
          open={worldTimelineDrawerOpen}
          requestedTab={worldTimelineTab}
          requestedTabSignal={worldTimelineTabSignal}
          focusTarget={worldTimelineFocus}
          onClose={() => setWorldTimelineDrawerOpen(false)}
          novelId={String(activeNovelId || novelId)}
          theme={theme}
          currentChapterNo={currentChapterIndex || 1}
          chapterContent={chapterContent}
          onSendToChat={handleSendSelectionToChat}
          onOpenFullMap={onOpenFullMap}
          onExtractSettings={onExtractSettings}
          onJumpToChapter={handleJumpToChapter}
        />)}
      </Suspense>

      {/* 热梗推荐浮层已整删（梗建议下线后挂载没人能打开，不留死功能） */}

      {/* 菜单合并：风格配置并入「策略与洗稿」面板，独立浮层下线 */}
    </>
  );
};

export default EditorDrawerCluster;

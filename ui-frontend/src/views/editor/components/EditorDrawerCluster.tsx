import React, { Suspense, lazy } from 'react';
import type { ThemeColors } from '../editorTypes';
import MemeSuggestCard from '../MemeSuggestCard';
import StyleProfileSelector from '../StyleProfileSelector';
import type { StyleProfile } from '../../../utils/styleProfile';
import type { HighlightEntity } from '../extensions/EntityHighlighter';
import type { TabooWordItem } from '../extensions/TabooWordHighlighter';
import type { Meme } from '../../../api/meme';

/* ========== 工业级深水区大型抽屉：按需代码分割（Code Splitting） ========== */
const ThreeTierOutlineDrawer = lazy(() =>
  import('../ThreeTierOutlineDrawer').then((m) => ({ default: m.ThreeTierOutlineDrawer }))
);
const MicroAestheticDrawer = lazy(() =>
  import('../MicroAestheticDrawer').then((m) => ({ default: m.MicroAestheticDrawer }))
);
const MobileMemoSyncModal = lazy(() =>
  import('../MobileMemoSyncModal').then((m) => ({ default: m.MobileMemoSyncModal }))
);
const StateDeltaDrawer = lazy(() =>
  import('../StateDeltaDrawer').then((m) => ({ default: m.StateDeltaDrawer }))
);
const ChapterSnapshotDrawer = lazy(() => import('../ChapterSnapshotDrawer'));
const EntityQuickPeekModal = lazy(() => import('./EntityQuickPeekModal'));
const TabooWordSinkerModal = lazy(() => import('./TabooWordSinkerModal'));
const WorldTimelineDrawer = lazy(() => import('./WorldTimelineDrawer'));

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

  mobileSyncModalOpen: boolean;
  setMobileSyncModalOpen: (open: boolean) => void;
  localChapterId: string;
  handleInsertMemoToEditor: (memoContent: string) => void;

  stateDeltaDrawerOpen: boolean;
  setStateDeltaDrawerOpen: (open: boolean) => void;
  currentChapterIndex: number;

  snapshotDrawerOpen: boolean;
  setSnapshotDrawerOpen: (open: boolean) => void;
  onRollbackContent: (newContent: string) => void;

  worldTimelineDrawerOpen: boolean;
  setWorldTimelineDrawerOpen: (open: boolean) => void;
  onOpenFullMap?: () => void;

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

  memeSuggestVisible: boolean;
  setMemeSuggestVisible: (visible: boolean) => void;
  handleAcceptMeme: (meme: Meme, adapted?: string) => void;

  styleProfileSelectorOpen: boolean;
  setStyleProfileSelectorOpen: (open: boolean) => void;
  activeStyleProfile: StyleProfile | null;
  setActiveStyleProfileState: (v: StyleProfile | null) => void;
  setActiveStyleProfile: (id: string | null) => void;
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

  mobileSyncModalOpen,
  setMobileSyncModalOpen,
  localChapterId,
  handleInsertMemoToEditor,

  stateDeltaDrawerOpen,
  setStateDeltaDrawerOpen,
  currentChapterIndex,

  snapshotDrawerOpen,
  setSnapshotDrawerOpen,
  onRollbackContent,

  worldTimelineDrawerOpen,
  setWorldTimelineDrawerOpen,
  onOpenFullMap,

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

  memeSuggestVisible,
  setMemeSuggestVisible,
  handleAcceptMeme,

  styleProfileSelectorOpen,
  setStyleProfileSelectorOpen,
  activeStyleProfile,
  setActiveStyleProfileState,
  setActiveStyleProfile,
}) => {
  return (
    <>
      <Suspense fallback={null}>
        {/* 三层因果大纲工业链路抽屉 */}
        <ThreeTierOutlineDrawer
          open={threeTierDrawerOpen}
          onClose={() => setThreeTierDrawerOpen(false)}
          novelId={String(novelId)}
          onJumpToChapter={handleJumpToChapter}
          onInsertOutlinePrompt={onInsertOutlinePrompt}
        />

        {/* 微观文字美学审读矩阵抽屉 */}
        <MicroAestheticDrawer
          open={microAestheticDrawerOpen}
          onClose={() => setMicroAestheticDrawerOpen(false)}
          chapterTitle={chapterTitle}
          chapterContent={chapterContent}
          novelId={String(novelId)}
          onJumpToExcerpt={jumpToSnippet}
          onApplyPatch={handleAestheticApplyPatch}
          onReplaceContent={onReplaceChapterContent}
        />

        {/* 移动端随身灵感闪记与局域网漫游弹窗 */}
        <MobileMemoSyncModal
          open={mobileSyncModalOpen}
          onClose={() => setMobileSyncModalOpen(false)}
          novelId={String(novelId)}
          currentChapterId={localChapterId}
          currentChapterTitle={chapterTitle}
          onInsertToEditor={handleInsertMemoToEditor}
        />

        {/* 跨章节物理状态增量版本机 */}
        <StateDeltaDrawer
          open={stateDeltaDrawerOpen}
          onClose={() => setStateDeltaDrawerOpen(false)}
          novelId={String(novelId)}
          currentChapterNo={currentChapterIndex}
          chapterTitle={chapterTitle}
          chapterContent={chapterContent}
        />

        {/* 章节快照时光机与双栏对照抽屉 */}
        <ChapterSnapshotDrawer
          open={snapshotDrawerOpen}
          onClose={() => setSnapshotDrawerOpen(false)}
          novelId={String(novelId)}
          chapterId={localChapterId}
          currentContent={chapterContent}
          onRollbackContent={onRollbackContent}
        />

        {/* 实体即时速览与沉淀卡片 */}
        <EntityQuickPeekModal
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
        />

        {/* 避讳词拉黑沉淀卡片 */}
        <TabooWordSinkerModal
          visible={tabooModalVisible}
          onClose={() => setTabooModalVisible(false)}
          initialWord={tabooInitialWord}
          novelId={String(activeNovelId)}
          theme={theme}
          onSuccess={handleTabooSinkerSuccess}
        />

        {/* 故事时间线与地理格局抽屉 */}
        <WorldTimelineDrawer
          open={worldTimelineDrawerOpen}
          onClose={() => setWorldTimelineDrawerOpen(false)}
          novelId={String(activeNovelId || novelId)}
          theme={theme}
          currentChapterNo={currentChapterIndex || 1}
          chapterContent={chapterContent}
          onSendToChat={handleSendSelectionToChat}
          onOpenFullMap={onOpenFullMap}
          onJumpToChapter={handleJumpToChapter}
        />
      </Suspense>

      {/* 热梗推荐浮层 */}
      <MemeSuggestCard
        theme={theme}
        isDark={isDark}
        editorContent={chapterContent}
        visible={memeSuggestVisible}
        onClose={() => setMemeSuggestVisible(false)}
        onAcceptMeme={handleAcceptMeme}
      />

      {/* 风格配置选择器浮层 */}
      <StyleProfileSelector
        theme={theme}
        open={styleProfileSelectorOpen}
        onClose={() => setStyleProfileSelectorOpen(false)}
        activeStyleProfile={activeStyleProfile}
        setActiveStyleProfileState={setActiveStyleProfileState}
        setActiveStyleProfile={setActiveStyleProfile}
      />
    </>
  );
};

export default EditorDrawerCluster;

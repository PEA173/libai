import React from 'react';
import { Segmented, Space, Tooltip, Button, message } from 'antd';
import { LeftOutlined, RightOutlined, PushpinOutlined, DoubleLeftOutlined, DoubleRightOutlined } from '@ant-design/icons';
import { DS_Z } from '@/design-system/tokens/layers';
import AIWritingWorkbench from '../AIWritingWorkbench';
import OutlineManagementPanel from '../OutlineManagementPanel';
import type { ThemeColors } from '../editorTypes';
import type { Novel, Chapter } from '@/stores/useNovelStore';

export interface ChapterWorkbenchResizerProps {
  side: 'left' | 'right';
  workbenchWidth: number;
  setWorkbenchWidth: (width: number) => void;
  theme: ThemeColors;
}

export const ChapterWorkbenchResizer: React.FC<ChapterWorkbenchResizerProps> = ({
  side,
  workbenchWidth,
  setWorkbenchWidth,
  theme,
}) => {
  return (
    <div
      onMouseDown={(e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        const startX = e.clientX;
        const startWidth = workbenchWidth;
        const wbRafRef = { current: null as number | null };
        const pendingX = { current: e.clientX };
        // 拖拽期间全站动画抑制 + rAF 节流：每帧最多一次 store 写
        document.documentElement.classList.add('ds-resizing');
        const onMouseMove = (ev: MouseEvent) => {
          pendingX.current = ev.clientX;
          if (wbRafRef.current != null) return;
          wbRafRef.current = requestAnimationFrame(() => {
            wbRafRef.current = null;
            const delta = pendingX.current - startX;
            // 左侧固定时把手在右缘，向右拖拽为增大宽度(+delta)；右侧固定时把手在左缘，向左拖拽为增大宽度(-delta)
            const effective = side === 'left' ? delta : -delta;
            const newWidth = Math.max(280, Math.min(800, startWidth + effective));
            setWorkbenchWidth(newWidth);
          });
        };
        const onMouseUp = () => {
          if (wbRafRef.current != null) {
            cancelAnimationFrame(wbRafRef.current);
            wbRafRef.current = null;
          }
          document.documentElement.classList.remove('ds-resizing');
          window.removeEventListener('mousemove', onMouseMove);
          window.removeEventListener('mouseup', onMouseUp);
        };
        window.addEventListener('mousemove', onMouseMove);
        window.addEventListener('mouseup', onMouseUp);
      }}
      onDoubleClick={() => setWorkbenchWidth(400)}
      title="拖拽调整宽度，双击恢复默认 400px"
      style={{
        width: 4,
        cursor: 'col-resize',
        background: 'transparent',
        flexShrink: 0,
        position: 'relative',
        zIndex: DS_Z.control,
      }}
      onMouseEnter={(e) => {
        (e.currentTarget as HTMLElement).style.background = 'var(--ds-accent-soft)';
      }}
      onMouseLeave={(e) => {
        (e.currentTarget as HTMLElement).style.background = 'transparent';
      }}
    >
      <div
        style={{
          position: 'absolute',
          top: '50%',
          left: '50%',
          transform: 'translate(-50%,-50%)',
          width: 4,
          height: 32,
          borderRadius: 2,
          background: theme.border,
        }}
      />
    </div>
  );
};

export interface ChapterWorkbenchPanelProps {
  side: 'left' | 'right';
  workbenchWidth: number;
  workbenchView: 'workbench' | 'outline';
  onSwitchWorkbenchPage: (view: 'workbench' | 'outline') => void;
  outlineDocked: boolean;
  dockedSide: 'left' | 'right';
  onToggleDockedSide: () => void;
  onOutlineUndock: () => void;
  novelId: string;
  currentNovel: Novel | null;
  localChapterId: string;
  currentChapter: Chapter | null;
  chapterTitle: string;
  editor: any;
  totalWordCount: number;
  selectedModel: string;
  workbenchInstruction: string;
  onOpenPolicy: () => void;
  plainTextToHtml: (text: string) => string;
  debouncedSetUnsaved: () => void;
  onCollapse: () => void;
  activeNovelId: string;
  onCloseOutline: () => void;
  onWriteWithOutline: (item: { title: string; content: string }) => void;
  theme: ThemeColors;
  isDark: boolean;
  outlinePanel?: React.ReactNode;
  /** 左栏资料树受控 Tab/视图/新建信号（outlinePanel 未传入时的内置面板用） */
  outlineActiveTab?: string;
  onOutlineActiveTabChange?: (tab: string) => void;
  outlineViewMode?: 'card' | 'markdown' | 'canvas';
  onOutlineViewModeChange?: (mode: 'card' | 'markdown' | 'canvas') => void;
  outlineCreateSignal?: number;
  onOutlineCreateHandled?: () => void;
}

export const ChapterWorkbenchPanel: React.FC<ChapterWorkbenchPanelProps> = ({
  side,
  workbenchWidth,
  workbenchView,
  onSwitchWorkbenchPage,
  dockedSide,
  onToggleDockedSide,
  onOutlineUndock,
  novelId,
  currentNovel,
  localChapterId,
  currentChapter,
  chapterTitle,
  editor,
  totalWordCount,
  selectedModel,
  workbenchInstruction,
  onOpenPolicy,
  plainTextToHtml,
  debouncedSetUnsaved,
  onCollapse,
  activeNovelId,
  onCloseOutline,
  onWriteWithOutline,
  theme,
  isDark,
  outlinePanel,
  outlineActiveTab,
  onOutlineActiveTabChange,
  outlineViewMode,
  onOutlineViewModeChange,
  outlineCreateSignal,
  onOutlineCreateHandled,
}) => {
  return (
    <div
      data-testid="editor-workbench-panel"
      style={{
        width: workbenchWidth,
        minWidth: 280,
        flexShrink: 0,
        ...(side === 'left'
          ? { borderRight: `1px solid ${theme.border}` }
          : { borderLeft: `1px solid ${theme.border}` }),
        display: 'flex',
        flexDirection: 'column',
        background: theme.cardBg,
        overflow: 'hidden',
      }}
    >
      {/* 右栏唯一标题层：AI 成文工作台 / 大纲管理页签（大纲面板内不再重复标题/徽标） */}
      <div
        style={{
          height: 40,
          minHeight: 40,
          borderBottom: `1px solid ${theme.border}`,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 6,
          flexWrap: 'nowrap',
          overflow: 'hidden',
          padding: '0 8px 0 12px',
          flexShrink: 0,
          background: theme.cardBg,
        }}
      >
        <Segmented
          size="small"
          value={workbenchView}
          onChange={(v) => onSwitchWorkbenchPage(v as 'workbench' | 'outline')}
          options={[
            { label: 'AI 成文工作台', value: 'workbench' },
            { label: '大纲管理', value: 'outline' },
          ]}
        />
        <Space size={2} style={{ flexShrink: 0 }}>
          {workbenchView === 'outline' && (
            <>
              <Tooltip title={dockedSide === 'right' ? '移至左侧（正文左侧）' : '移至右侧（正文右侧）'}>
                <Button
                  type="text"
                  size="small"
                  aria-label={dockedSide === 'right' ? '移至左侧' : '移至右侧'}
                  icon={dockedSide === 'right' ? <LeftOutlined /> : <RightOutlined />}
                  onClick={onToggleDockedSide}
                  style={{ color: theme.textSecondary, height: 24, width: 28, padding: 0 }}
                />
              </Tooltip>
              <Tooltip title="解除固定，大纲回到悬浮面板">
                <Button
                  type="text"
                  size="small"
                  aria-label="解除固定"
                  icon={<PushpinOutlined style={{ color: theme.accent }} />}
                  onClick={onOutlineUndock}
                  style={{ color: theme.textSecondary, height: 24, width: 28, padding: 0 }}
                />
              </Tooltip>
            </>
          )}
          <Tooltip title={side === 'right' ? '收起右栏（正文还给写作）' : '收起左栏（正文还给写作）'}>
            <Button
              type="text"
              size="small"
              aria-label={side === 'right' ? '收起右栏' : '收起左栏'}
              data-testid="editor-workbench-collapse"
              icon={side === 'right' ? <DoubleRightOutlined /> : <DoubleLeftOutlined />}
              onClick={onCollapse}
              style={{ color: theme.textSecondary, height: 24, width: 28, padding: 0 }}
            />
          </Tooltip>
        </Space>
      </div>
      {workbenchView === 'workbench' ? (
        <AIWritingWorkbench
          theme={theme}
          isDark={isDark}
          novelId={String(novelId || currentNovel?.id || '')}
          chapterId={String(localChapterId || currentChapter?.id || '')}
          chapterNumber={currentChapter?.order || 0}
          chapterTitle={chapterTitle}
          existingText={editor?.getText() || ''}
          targetWordCount={totalWordCount}
          selectedModel={selectedModel}
          initialInstruction={workbenchInstruction}
          onOpenPolicy={onOpenPolicy}
          onCommitted={(_chId, wc, tc, cardContent) => {
            if (cardContent && editor) {
              const html = plainTextToHtml(cardContent);
              const current = editor.getText().trim();
              if (current) {
                editor.chain().focus('end').insertContent(html).run();
              } else {
                editor.commands.setContent(html);
              }
              debouncedSetUnsaved();
            }
            message.success(`已提交 ${wc} 字，${tc} 条状态变更写入正文`);
          }}
          onCollapse={onCollapse}
        />
      ) : (
        outlinePanel || (
          <OutlineManagementPanel
            novelId={activeNovelId}
            theme={theme}
            isDark={isDark}
            onClose={onCloseOutline}
            docked
            hideTitle
            onWriteWithOutline={onWriteWithOutline}
            activeTab={outlineActiveTab}
            onActiveTabChange={onOutlineActiveTabChange}
            viewMode={outlineViewMode}
            onViewModeChange={onOutlineViewModeChange}
            createRequestSignal={outlineCreateSignal}
            onCreateRequestHandled={onOutlineCreateHandled}
          />
        )
      )}
    </div>
  );
};

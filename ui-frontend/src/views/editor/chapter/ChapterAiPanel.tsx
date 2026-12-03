import React from 'react';
import { Space, Typography, Badge, Tooltip, Tag, Popover, Button, message } from 'antd';
import { RobotOutlined } from '@ant-design/icons';
import { AiPanelFrame } from '@/components/ai/AiPanelFrame';
import PanelSidebarToggleIcon from '@/components/icons/PanelSidebarToggleIcon';
import { AiPanelToolGroup } from '@/components/ai/AiPanelAnatomy';
import { AssistantHeaderTools } from '@/components/ai/AssistantHeaderTools';
import { ChatSessionList, toChatSessionRows } from '@/components/ai/ChatSessionList';
import { MAX_NOVEL_CHAT_SESSIONS, type NovelChatSession } from '@/stores/useChatHistoryStore';
import AIChatPanel from '../AIChatPanel';
import CreativeToolsPanel from '../components/CreativeToolsPanel';
import { CREATIVE_BODY_COMMANDS, CREATIVE_SCENE_MODES } from '@/components/ai/QuickCommandRow';
import type { ThemeColors } from '../editorTypes';
import type { Novel, Chapter } from '@/stores/useNovelStore';
import type { WebSearchMode } from '@/components/ai/ComposerWebSearchToggle';
import type { AuthorRulesMode } from '@/components/ai/ComposerAuthorRulesToggle';

const { Text } = Typography;

export interface ChapterAiPanelProps {
  rightCollapsed: boolean;
  aiPanelW: number;
  onClose: () => void;
  onResize: (e: React.MouseEvent) => void;
  theme: ThemeColors;
  isDark: boolean;
  activeStyleProfile: any;
  onOpenStyleProfileSelector: () => void;
  aiLoading: boolean;
  setAiInput: (val: string) => void;
  onOpenSwarmWarRoom: () => void;
  onNewAiChat: () => void | Promise<void>;
  onClearChatHistory: () => void | Promise<void>;
  aiMessages: any[];
  aiSessions: NovelChatSession[];
  onSwitchAiChat: (id: string) => void | Promise<void>;
  onDeleteAiChat: (id: string) => void | Promise<void>;
  onRenameAiChat: (id: string, title: string) => void | Promise<void>;
  currentNovel: Novel | null;
  currentChapter: Chapter | null;
  selectedModel: string;
  aiInput: string;
  aiTab: string;
  setAiTab: (tab: string) => void;
  polishMode: boolean;
  setPolishMode: (val: boolean) => void;
  polishSelectedText: string;
  setPolishSelectedText: (val: string) => void;
  editor: any;
  setSelectedModel: (val: string) => void;
  models: any[];
  handleModelChange: (model: string) => void;
  connectionStatus: any;
  connectionMessage: string;
  modelConfigOpen: boolean;
  setModelConfigOpen: (val: boolean) => void;
  setAiMessages: any;
  activeNovelId: string;
  localChapterId: string;
  handleSendMessage: (text?: string) => Promise<void>;
  handleStopAiStream: () => void;
  chatAnchors: any[];
  addChatAnchor: (anchor: any) => void;
  removeChatAnchor: (idx: number) => void;
  sendToChatSignal: any;
  navigate: any;
  referenceNovelIds: number[];
  setReferenceNovelIds: (ids: number[]) => void;
  webSearchMode: WebSearchMode;
  setWebSearchMode: (val: WebSearchMode) => void;
  authorRulesMode: AuthorRulesMode;
  setAuthorRulesMode: (val: AuthorRulesMode) => void;
  debateMode: boolean;
  setDebateMode: (val: boolean) => void;
  debateTopic: string;
  debateMessages: any[];
  debateStatus: any;
  debateLoading: boolean;
  chapterTitle: string;
  debouncedSetUnsaved: () => void;
  handleStartDebate: (topic: string) => Promise<boolean>;
  handleDebateStep: () => void;
  handleDebateOracle: (oracle: string) => Promise<boolean>;
  handleDebateRefresh: () => void;
  polishResult: string;
  polishThinking: string;
  setPolishResult: (val: string) => void;
  polishLoading: boolean;
  polishStyle: string;
  setPolishStyle: (val: string) => void;
  handlePolish: () => Promise<void> | void;
  onStopPolish?: () => void;
  applyPolishResult: () => void;
  openPolishWithSelection: () => void;
  headerActions?: React.ReactNode;
  footerMeta?: React.ReactNode;
}

export const ChapterAiPanel: React.FC<ChapterAiPanelProps> = ({
  rightCollapsed,
  aiPanelW,
  onClose,
  onResize,
  theme,
  isDark,
  activeStyleProfile,
  onOpenStyleProfileSelector,
  aiLoading,
  setAiInput,
  onOpenSwarmWarRoom,
  onNewAiChat,
  onClearChatHistory,
  aiMessages,
  aiSessions,
  onSwitchAiChat,
  onDeleteAiChat,
  onRenameAiChat,
  currentNovel,
  currentChapter,
  selectedModel,
  aiInput,
  aiTab,
  setAiTab,
  setPolishMode,
  polishSelectedText,
  setPolishSelectedText,
  editor,
  setSelectedModel,
  models,
  handleModelChange,
  connectionStatus,
  connectionMessage,
  modelConfigOpen,
  setModelConfigOpen,
  setAiMessages,
  activeNovelId,
  localChapterId,
  handleSendMessage,
  handleStopAiStream,
  chatAnchors,
  addChatAnchor,
  removeChatAnchor,
  sendToChatSignal,
  navigate,
  referenceNovelIds,
  setReferenceNovelIds,
  webSearchMode,
  setWebSearchMode,
  authorRulesMode,
  setAuthorRulesMode,
  debateMode,
  setDebateMode,
  debateTopic,
  debateMessages,
  debateStatus,
  debateLoading,
  chapterTitle,
  debouncedSetUnsaved,
  handleStartDebate,
  handleDebateStep,
  handleDebateOracle,
  handleDebateRefresh,
  polishMode,
  polishResult,
  polishThinking,
  setPolishResult,
  polishLoading,
  polishStyle,
  setPolishStyle,
  handlePolish,
  onStopPolish,
  applyPolishResult,
  openPolishWithSelection,
  headerActions: externalHeaderActions,
  footerMeta: externalFooterMeta,
}) => {
  if (rightCollapsed) {
    return null;
  }

  return (
    <AiPanelFrame
      testId="embedded-ai-panel"
      width={aiPanelW}
      onClose={onClose}
      onResize={onResize}
      ariaLabel="AI 助手"
      closeTitle="收起面板"
      closeIcon={<PanelSidebarToggleIcon panelSide="right" size={13} />}
      title={
        <Space size={8} align="center">
          <RobotOutlined style={{ color: theme.accent, fontSize: 16 }} />
          <Text style={{ color: theme.textPrimary, fontWeight: 500, fontSize: 14 }}>
            AI 助手
          </Text>
          <Badge status="success" aria-label="AI助手在线状态" />
        </Space>
      }
      statusSlot={
        activeStyleProfile ? (
          <Tooltip title={`当前风格：${activeStyleProfile.name}。点击切换风格配置`}>
            <Tag
              color="transparent"
              style={{
                color: 'var(--ds-color-cyan, var(--ds-accent))',
                borderColor: 'var(--ds-color-cyan-border, var(--ds-border-accent))',
                background: 'var(--ds-color-cyan-bg, var(--ds-accent-soft))',
                fontSize: 11,
                borderRadius: 10,
                padding: '0 8px',
                cursor: 'pointer',
                margin: 0,
              }}
              onClick={onOpenStyleProfileSelector}
            >
              <span style={{ marginRight: 4 }}>✨</span>
              {activeStyleProfile.name}
            </Tag>
          </Tooltip>
        ) : null
      }
      toolsSlot={
        <AiPanelToolGroup
          testId="creation-tool-group"
          ariaLabel="快捷指令"
          primary={CREATIVE_BODY_COMMANDS.slice(0, 3).map((cmd: any) => ({
            key: cmd.key,
            label: cmd.short,
            hint: cmd.prompt,
            disabled: aiLoading,
            onClick: () => setAiInput(cmd.prompt),
          }))}
          more={[...CREATIVE_BODY_COMMANDS.slice(3), ...CREATIVE_SCENE_MODES].map((cmd: any) => ({
            key: cmd.key,
            label: cmd.short,
            hint: cmd.prompt,
            disabled: aiLoading,
            onClick: () => setAiInput(cmd.prompt),
          }))}
        />
      }
      headerActions={
        externalHeaderActions || (
          <AssistantHeaderTools
            testId="creation-header-tools"
            tools={['council', 'newChat', 'sessions', 'clear']}
            handlers={{
              council: onOpenSwarmWarRoom,
              newChat: () => { void onNewAiChat(); },
              clear: () => { void onClearChatHistory(); },
            }}
            state={{
              clear: { disabled: aiMessages.length === 0 },
            }}
            wrap={{
              sessions: (button: React.ReactNode) => (
                <Popover
                  trigger="click"
                  placement="bottomRight"
                  content={
                    <ChatSessionList
                      sessions={toChatSessionRows(aiSessions)}
                      activeId={aiSessions[0]?.id ?? null}
                      isDark={isDark}
                      cap={MAX_NOVEL_CHAT_SESSIONS}
                      onSelect={(id: string) => { void onSwitchAiChat(id); }}
                      onDelete={(id: string) => { void onDeleteAiChat(id); }}
                      onRename={(id: string, t: string) => { void onRenameAiChat(id, t); }}
                    />
                  }
                >
                  {button}
                </Popover>
              ),
            }}
          />
        )
      }
      footerMeta={externalFooterMeta}
    >
      {/* 模式切换：对话与智能精修 (P1-1 创作面板切换) */}
      <div
        style={{
          padding: '6px 16px',
          display: 'flex',
          gap: 8,
          borderBottom: `1px solid ${theme.border}`,
          background: 'var(--ds-surface)',
        }}
      >
        <Button
          size="small"
          type={aiTab === 'chat' ? 'primary' : 'default'}
          onClick={() => setAiTab('chat')}
          style={{ borderRadius: 6, fontSize: 12 }}
        >
          AI 对话
        </Button>
        <Button
          size="small"
          type={aiTab === 'tools' ? 'primary' : 'default'}
          onClick={() => {
            setAiTab('tools');
            setPolishMode(true);
            if (!polishSelectedText && editor) {
              const text = editor.getText().slice(0, 300);
              if (text) setPolishSelectedText(text);
            }
          }}
          style={{ borderRadius: 6, fontSize: 12 }}
        >
          ✨ 智能精修
        </Button>
      </div>

      {/* --- 对话消息区 --- */}
      {aiTab === 'chat' && (
        <AIChatPanel
          theme={theme}
          isDark={isDark}
          selectedModel={selectedModel}
          setSelectedModel={setSelectedModel}
          models={models}
          handleModelChange={handleModelChange}
          connectionStatus={connectionStatus}
          connectionMessage={connectionMessage}
          modelConfigOpen={modelConfigOpen}
          setModelConfigOpen={setModelConfigOpen}
          aiMessages={aiMessages}
          setAiMessages={setAiMessages}
          chatThread={{
            scope: 'editor',
            projectId: activeNovelId,
            chapterId: String(localChapterId || currentChapter?.id || ''),
          }}
          aiInput={aiInput}
          setAiInput={setAiInput}
          aiLoading={aiLoading}
          handleSendMessage={handleSendMessage}
          onStopStreaming={handleStopAiStream}
          chatAnchors={chatAnchors}
          onAddAnchor={addChatAnchor}
          onRemoveAnchor={removeChatAnchor}
          sendToChatSignal={sendToChatSignal}
          handleClearChatHistory={async () => { await onClearChatHistory(); }}
          navigate={navigate}
          referenceNovelIds={referenceNovelIds}
          setReferenceNovelIds={setReferenceNovelIds}
          webSearchMode={webSearchMode}
          setWebSearchMode={setWebSearchMode}
          authorRulesMode={authorRulesMode}
          setAuthorRulesMode={setAuthorRulesMode}
          debateMode={debateMode}
          setDebateMode={setDebateMode}
          debateTopic={debateTopic}
          debateMessages={debateMessages}
          debateStatus={debateStatus}
          debateLoading={debateLoading}
          currentNovelTitle={currentNovel?.title || ''}
          currentChapterNo={currentChapter?.order || 1}
          currentChapterTitle={chapterTitle || currentChapter?.title || ''}
          onInsertImage={(imageHtml: string) => {
            if (editor) {
              editor.chain().focus().insertContent(imageHtml).run();
              debouncedSetUnsaved();
              message.success('已将插图插入当前正文');
            }
          }}
          onStartDebate={handleStartDebate}
          onDebateStep={handleDebateStep}
          onDebateOracle={handleDebateOracle}
          onDebateRefresh={handleDebateRefresh}
        />
      )}

      {/* --- 创作工具面板 --- */}
      {aiTab === 'tools' && (
        <CreativeToolsPanel
          THEME={theme}
          isDark={isDark}
          polishMode={polishMode}
          setPolishMode={setPolishMode}
          polishResult={polishResult}
          polishThinking={polishThinking}
          setPolishResult={setPolishResult}
          polishLoading={polishLoading}
          polishSelectedText={polishSelectedText}
          polishStyle={polishStyle}
          setPolishStyle={setPolishStyle}
          handlePolish={async () => { await handlePolish(); }}
          onStopPolish={onStopPolish}
          applyPolishResult={applyPolishResult}
          openPolishWithSelection={openPolishWithSelection}
        />
      )}
    </AiPanelFrame>
  );
};

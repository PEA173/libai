import type { Message, ChatSession } from '@/components/GlobalAIAssistant.types';
import type { GroupModelOption, GroupCollaborationMode, SessionMemory } from '@/api/ai';

export interface AIAssistantState {
  messages: Message[];
  inputText: string;
  isStreaming: boolean;
  showSlashMenu: boolean;
  slashFilter: string;
  slashSelectedIdx: number;
  // 群聊状态
  isGroupMode: boolean;
  selectedGroupModels: GroupModelOption[];
  showGroupSelector: boolean;
  groupRounds: number;
  /** 批次 F：协作模式。auto=按任务结构自动选择；serial/parallel/hybrid=手动。 */
  groupMode: GroupCollaborationMode;
  /** 混合模式评审模型 id（空=默认第一个模型）。 */
  groupReviewerModelId: string;
  // SSE 实时进度
  groupProgress: {
    visible: boolean;
    phase: string;
    message: string;
    completed: number;
    total: number;
    modelName?: string;
    color?: string;
  } | null;
  // 引用状态
  replyDraft: { msgId: string; snippet: string; author: string } | null;
  // 记忆胶囊
  showMemoryDrawer: boolean;
  memories: SessionMemory[];
  // 多选引用
  selectedMsgIds: Set<string>;
  // 右键菜单
  contextMenu: { visible: boolean; x: number; y: number; msgId: string } | null;
  // 输入栏增强：手动添加的文本附件（回形针 / 拖拽 / 选文件）
  attachments: { id: string; name: string; size: string; content: string; mimeType?: string; isImage?: boolean }[];
  // V10 输入栏增强：上下文引用锚定
  contextAnchors: { type: string; label: string; content: string }[];
  // 多会话管理
  sessions: ChatSession[];
  currentSessionId: string | null;
  // 会话搜索
  sessionSearchText: string;
  // @ 添加标签页选择器（# 引用双入口留一、@专家已下线，菜单合并线C）
  showMentionMenu: boolean;
  mentionFilter: string;
  mentionIdx: number;
}

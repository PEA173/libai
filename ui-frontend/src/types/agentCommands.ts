/**
 * V15.0 Agent 前端操作总线 — WebSocket 扩展命令协议类型
 *
 * 对标 Agent 全功能打通方案 §四：WebSocket 协议扩展
 *
 * 新增下行命令（后端 → 前端）：
 *   page_query | page_action | registry_query | text_insert | form_fill | batch_action
 *
 * 新增上行事件（前端 → 后端）：
 *   action_result | page_state | registry_data | confirm_response
 *
 * 命令-响应匹配机制：
 *   后端通过 commandId 维护 _pending_commands: dict[str, asyncio.Future]
 *   前端回传结果时携带相同 commandId，唤醒对应的 Future
 */

import type { PageStateField, PermissionLevel } from './agentCapabilities';

// ============================================================
// 下行命令类型（后端 → 前端）
// ============================================================

/** Agent 下行命令的 action 枚举 */
export type AgentDownstreamAction =
  | 'page_query'       // Agent 查询页面状态
  | 'page_action'      // Agent 执行页面操作
  | 'registry_query'   // Agent 查询能力注册表
  | 'text_insert'      // Agent 向编辑器插入文本
  | 'form_fill'        // Agent 填充表单
  | 'batch_action'     // Agent 批量执行
  // 以下为 V12.0 已有命令（保持兼容）
  | 'ui_navigate'      // 页面跳转
  | 'ui_control'       // UI 控制
  | 'notification'     // 通知
  | 'assist_intention'; // 协助意图同步

// ============================================================
// 下行命令载荷
// ============================================================

/** 页面查询命令 */
export interface PageQueryCommand {
  action: 'page_query';
  commandId: string;
  /** 目标页面路由模式（可选，默认当前页面） */
  targetPage?: string;
  /** 查询类型: 'full' | 'fields' | 'capabilities' */
  queryType: 'full' | 'fields' | 'capabilities';
  /** 指定查询的字段名列表 */
  fields?: string[];
}

/** 页面操作命令 */
export interface PageActionCommand {
  action: 'page_action';
  commandId: string;
  /** 能力 ID，如 "editor.insert_text" */
  capabilityId: string;
  /** 操作参数 */
  data: Record<string, any>;
  /** 目标页面（可选） */
  targetPage?: string;
}

/** 注册表查询命令 */
export interface RegistryQueryCommand {
  action: 'registry_query';
  commandId: string;
  /** 查询类型: 'all' | 'current_page' | 'search_capability' */
  queryType: 'all' | 'current_page' | 'search_capability';
  /** 当 queryType 为 'search_capability' 时，描述目标能力 */
  goal?: string;
}

/** 文本插入命令 */
export interface TextInsertCommand {
  action: 'text_insert';
  commandId: string;
  data: {
    /** 要插入的文本 */
    text: string;
    /** 插入模式: 'append' | 'cursor' | 'replace' | 'prepend' */
    mode: 'append' | 'cursor' | 'replace' | 'prepend';
    /** 插入位置（当 mode='cursor' 时可选） */
    position?: number;
  };
}

/** 表单填充命令 */
export interface FormFillCommand {
  action: 'form_fill';
  commandId: string;
  data: {
    /** 表单标识 */
    form_id: string;
    /** 字段名→值映射 */
    fields: Record<string, any>;
  };
}

/** 批量执行命令 */
export interface BatchActionCommand {
  action: 'batch_action';
  commandId: string;
  /** 子命令列表 */
  actions: Array<Omit<PageActionCommand | TextInsertCommand | FormFillCommand, 'commandId'>>;
}

/** 所有下行命令的联合类型 */
export type AgentDownstreamCommand =
  | PageQueryCommand
  | PageActionCommand
  | RegistryQueryCommand
  | TextInsertCommand
  | FormFillCommand
  | BatchActionCommand;

// ============================================================
// 上行事件类型（前端 → 后端）
// ============================================================

/** 操作结果回传 */
export interface ActionResultEvent {
  event: 'action_result';
  /** 匹配下行命令的 commandId */
  commandId: string;
  /** 是否成功 */
  success: boolean;
  /** 返回数据 */
  data?: any;
  /** 错误信息 */
  error?: string;
  /** 执行耗时（毫秒） */
  elapsed: number;
  /** 自增序列号（保序） */
  sequence_id: number;
}

/** 页面状态快照上报 */
export interface PageStateEvent {
  event: 'page_state';
  /** 匹配下行命令的 commandId */
  commandId: string;
  /** 状态字段列表 */
  fields: PageStateField[];
  /** 当前页面路由 */
  currentPage?: string;
  /** 自增序列号 */
  sequence_id: number;
}

/** 注册表数据上报 */
export interface RegistryDataEvent {
  event: 'registry_data';
  /** 匹配下行命令的 commandId */
  commandId: string;
  /** 页面注册信息列表 */
  pages: Array<{
    routePattern: string;
    pageName: string;
    module: string;
    capabilities: Array<{ id: string; description: string; type: string; permission: string }>;
    mounted: boolean;
  }>;
  /** 自增序列号 */
  sequence_id: number;
}

/** 用户确认结果 */
export interface ConfirmResponseEvent {
  event: 'confirm_response';
  /** 匹配下行命令的 commandId */
  commandId: string;
  /** 用户是否确认 */
  confirmed: boolean;
  /** 用户备注（可选） */
  userNote?: string;
  /** 自增序列号 */
  sequence_id: number;
}

/** 所有上行事件的联合类型 */
export type AgentUpstreamEvent =
  | ActionResultEvent
  | PageStateEvent
  | RegistryDataEvent
  | ConfirmResponseEvent;

// ============================================================
// 命令执行状态（前端命令分发器内部使用）
// ============================================================

export interface PendingCommand {
  commandId: string;
  action: string;
  resolve: (value: any) => void;
  reject: (reason: any) => void;
  createdAt: number;
  timeout: ReturnType<typeof setTimeout>;
}

// ============================================================
// 安全策略配置
// ============================================================

export interface SecurityPolicy {
  [commandPattern: string]: PermissionLevel;
}

// ============================================================
// 心流保护锁配置
// ============================================================

export interface FocusLockConfig {
  /** 是否启用 */
  enabled: boolean;
  /** 阈值（毫秒），默认 30000 */
  thresholdMs: number;
  /** 受保护的操作类型 */
  protectedActions: string[];
}

/** 默认心流保护锁配置 */
export const DEFAULT_FOCUS_LOCK: FocusLockConfig = {
  enabled: true,
  thresholdMs: 30000,
  protectedActions: [
    'ui_navigate',
    'text_insert',
    'form_fill',
    'page_action.mutation',
  ],
};

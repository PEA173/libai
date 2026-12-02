/**
 * V15.0 Agent API 客户端
 * 与后端 /api/agent/* 端点通信
 *
 * 涵盖:
 *  - 核心状态 / 运行 / 取消
 *  - 看板任务
 *  - 诊断
 *  - 页面能力
 *  - 工具注册表
 *  - 钩子管理
 *  - 配置导入导出
 */
import axios from 'axios';

const API_BASE = '/api';

// ============================================================
// 类型定义
// ============================================================

export interface AgentStatus {
  success?: boolean;
  error?: string;
  agent_loop: {
    is_running: boolean;
    config: {
      max_iterations: number;
      max_react_steps: number;
      nudge_interval: number;
    };
    active_intention?: string;
    last_sync_time?: number;
  };
  goal_manager: {
    active_goal_id: string | null;
    active_goals: any[];
    completed_count: number;
    failed_count: number;
  };
  tool_policy: {
    global_policy: any;
    agent_policy: any;
    session_policy: any;
    creative_phase: string;
  };
  hooks: {
    total_hooks: number;
    hooks_by_name: Record<string, number>;
    // V16: 新钩子系统
    new_hook_system?: {
      total_hooks: number;
      total_plugins: number;
      hooks_by_event: Record<string, number>;
    };
    // V16: 详细钩子信息
    hook_details?: Record<string, { registered: number; fired: number; errors: number; timeouts: number }>;
  };
}

export interface AgentRunResult {
  success: boolean;
  response: string;
  turn_count: number;
  tool_calls: number;
  tokens_used: number;
  goal_status: string;
  session_type: string;
  error: string;
}

export interface KanbanStats {
  total_tasks: number;
  status_distribution: Record<string, number>;
  claimed_tasks: number;
  expired_claims: number;
}

export interface DiagnoseReport {
  total_tasks: number;
  stalled_tasks: any[];
  deadlock_tasks: any[];
  orphan_tasks: any[];
  expired_claims: number;
  status_distribution: Record<string, number>;
}

export interface PageCapability {
  name: string;
  description: string;
  cap_type: string;
  permission: string;
  parameters: Record<string, any>;
}

/** 已注册工具 */
export interface RegisteredTool {
  name: string;
  description: string;
  category: string;
  parameters: Record<string, any>;
}

/** 工具注册表统计 */
export interface ToolRegistryStats {
  total_tools: number;
  categories: Record<string, number>;
  tool_names: string[];
}

/** 钩子信息 */
export interface HookInfo {
  hook_name: string;
  handlers: string[];
}

// ============================================================
// 核心 API
// ============================================================

/** 获取 Agent 完整状态 */
export async function getAgentStatus(): Promise<AgentStatus> {
  const res = await axios.get(`${API_BASE}/agent/status`);
  return res.data;
}

/** 启动 Agent Loop（单一内核，多形态出口） */
export async function runAgent(
  message: string,
  novelId?: number,
  contextMessages?: any[],
  activeGoal?: string,
  sessionType: 'creative' | 'chat' = 'creative',
): Promise<AgentRunResult> {
  const res = await axios.post(`${API_BASE}/agent/run`, {
    message,
    novel_id: novelId,
    context_messages: contextMessages || [],
    active_goal: activeGoal,
    session_type: sessionType,
  });
  return res.data;
}

/** 取消运行中的 Agent */
export async function cancelAgent(): Promise<{ success: boolean; message: string }> {
  const res = await axios.post(`${API_BASE}/agent/cancel`, {});
  return res.data;
}

// ============================================================
// 看板 API
// ============================================================

/** 获取看板状态 */
export async function getKanbanStats(): Promise<KanbanStats> {
  const res = await axios.get(`${API_BASE}/agent/kanban`);
  return res.data.stats;
}

/** 创建看板任务 */
export async function createKanbanTask(
  title: string,
  description: string = '',
  priority: string = 'medium',
  novelId?: number,
): Promise<any> {
  const res = await axios.post(`${API_BASE}/agent/kanban/task`, {
    title,
    description,
    priority,
    novel_id: novelId,
  });
  return res.data;
}

/** 运行看板诊断 */
export async function runDiagnose(): Promise<DiagnoseReport> {
  const res = await axios.get(`${API_BASE}/agent/diagnose`);
  return res.data.report;
}

// ============================================================
// 页面能力 API
// ============================================================

/** 获取页面能力列表 */
export async function getCapabilities(): Promise<{
  stats: any;
  tools: PageCapability[];
}> {
  const res = await axios.get(`${API_BASE}/agent/capabilities`);
  return res.data;
}

// ============================================================
// 工具注册表 API
// ============================================================

/** 获取所有已注册工具 */
export async function getRegisteredTools(): Promise<{
  stats: ToolRegistryStats;
  tools: RegisteredTool[];
}> {
  const res = await axios.get(`${API_BASE}/agent/tools`);
  return res.data;
}

// ============================================================
// 钩子管理 API
// ============================================================

/** 获取已注册钩子 */
export async function getRegisteredHooks(): Promise<{
  hooks: HookInfo[];
  total: number;
}> {
  const res = await axios.get(`${API_BASE}/agent/hooks`);
  return res.data;
}

/** 注册自定义钩子 */
export async function registerHook(params: {
  hook_name: string;
  handler_name: string;
  action_type: string;
  params: Record<string, any>;
  priority?: number;
}): Promise<{ success: boolean; message?: string; error?: string }> {
  const res = await axios.post(`${API_BASE}/agent/hooks`, params);
  return res.data;
}

/** 注销自定义钩子 */
export async function unregisterHook(handlerName: string): Promise<{
  success: boolean;
  message?: string;
  error?: string;
}> {
  const res = await axios.delete(`${API_BASE}/agent/hooks/${handlerName}`);
  return res.data;
}

/** 获取所有自定义注册的钩子 */
export async function getCustomHooks(): Promise<{
  custom_hooks: Record<string, any>;
  total: number;
}> {
  const res = await axios.get(`${API_BASE}/agent/hooks/custom`);
  return res.data;
}

// ============================================================
// 配置导入导出 (前端本地)
// ============================================================

const STORAGE_PREFIX = 'agent_';

/** 导出全部 Agent 配置为 JSON */
export function exportAgentConfig(): string {
  const config: Record<string, any> = {};
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i);
    if (key && key.startsWith(STORAGE_PREFIX)) {
      config[key] = localStorage.getItem(key);
    }
  }
  return JSON.stringify(config, null, 2);
}

/** 从 JSON 导入 Agent 配置 */
export function importAgentConfig(json: string): number {
  const config = JSON.parse(json);
  let count = 0;
  for (const [key, value] of Object.entries(config)) {
    if (key.startsWith(STORAGE_PREFIX) && typeof value === 'string') {
      localStorage.setItem(key, value as string);
      count++;
    }
  }
  return count;
}

// ============================================================
// V15.0 Phase 5: 审计系统 API
// ============================================================

export interface AuditEntry {
  timestamp: number;
  event_type: string;
  command_id?: string;
  command_type?: string;
  target_page?: string;
  success?: boolean;
  elapsed_ms?: number;
  error?: string;
  confirmed?: boolean;
  user_note?: string;
  turns?: number;
  tools_called?: number;
  tokens_used?: number;
  loop_state?: string;
  block_reason?: string;
}

export interface AuditStats {
  total_dispatched: number;
  total_succeeded: number;
  total_failed: number;
  total_blocked: number;
  total_confirmed: number;
  total_rejected: number;
  buffer_size: number;
  buffer_capacity: number;
}

/** 获取审计日志 */
export async function getAuditLog(limit: number = 50, eventType: string = ''): Promise<{
  entries: AuditEntry[];
  total: number;
}> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (eventType) params.set('event_type', eventType);
  const res = await axios.get(`${API_BASE}/agent/audit`, { params });
  return res.data;
}

/** 清空审计日志 */
export async function clearAuditLog(): Promise<{ success: boolean; message?: string }> {
  const res = await axios.delete(`${API_BASE}/agent/audit`);
  return res.data;
}

/** 获取审计统计 */
export async function getAuditStats(): Promise<AuditStats> {
  const res = await axios.get(`${API_BASE}/agent/audit/stats`);
  return res.data;
}

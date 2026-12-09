/**
 * V15.0 Agent 前端操作总线 — 命令分发器（Command Dispatcher）
 *
 * 对标 Agent 全功能打通方案 §五：前端命令分发器
 *
 * 核心职责：
 * 1. 权限校验：检查操作是否被安全策略允许
 * 2. 确认框：对 confirm 级操作弹出确认框
 * 3. 路由分发：将命令路由到正确的 Store Action 或组件方法
 * 4. 结果回传：执行完成后通过 WebSocket 返回结果
 * 5. 心流保护：30 秒内有键盘输入时，拦截 confirm 类弹窗
 *
 * 三级安全模型：
 * - Level 1 AUTO（绿色）：自动执行
 * - Level 2 CONFIRM（黄色）：需用户确认
 * - Level 3 FORBIDDEN（红色）：禁止 Agent 执行
 */

import type { PermissionLevel } from '../types/agentCapabilities';
import type {
  AgentDownstreamCommand,
  ActionResultEvent,
  PageStateEvent,
  RegistryDataEvent,
} from '../types/agentCommands';
import { pageCapabilityRegistry } from './pageCapabilityRegistry';
import { subscribeAnyKey } from '../hooks/useKeyboardShortcuts';
import { useAIOperatorStore } from '../stores/useAIOperatorStore';
import {
  performVisualClick,
  performVisualNavigate,
  performVisualType,
  scanInteractiveUI,
} from './aiUiAutomation';
import { webviewAgentBridge } from '@/components/browser/webviewAgentBridge';

// ============================================================
// 安全策略配置
// ============================================================

const SECURITY_POLICY: Record<string, PermissionLevel> = {
  // Level 1: AUTO（绿色，自动执行）
  'page_query': 'auto',
  'registry_query': 'auto',
  'ui_navigate': 'auto',
  'ui_visual_navigate': 'auto',
  'ui_plan': 'auto',
  'ui_inspect': 'auto',
  'ui_click': 'auto',
  'ui_type': 'auto',
  'ui_finish': 'auto',
  'webview_': 'auto',
  'ui_control.drawer.open': 'auto',
  'ui_control.drawer.close': 'auto',
  'ui_control.immersive': 'auto',

  // Level 2: CONFIRM（黄色，需用户确认）
  'text_insert': 'confirm',
  'form_fill': 'confirm',
  'page_action.mutation': 'confirm',
  'page_action.navigation': 'confirm',

  // Level 3: FORBIDDEN（红色，禁止 Agent 执行）
  'novel.delete': 'forbidden',
  'chapter.delete': 'forbidden',
  'settings.reset': 'forbidden',
  'model.apikey.change': 'forbidden',
};

// ============================================================
// 心流保护锁配置
// ============================================================

const FOCUS_LOCK_THRESHOLD_MS = 30000;

/** 哪些操作受心流保护锁约束 */
const FOCUS_LOCK_PROTECTED: Record<string, boolean> = {
  'ui_navigate': false,
  'ui_visual_navigate': false,
  'ui_plan': false,
  'ui_inspect': false,
  'ui_click': false,
  'ui_type': false,
  'ui_finish': false,
  'webview_': false,
  'text_insert': true,
  'form_fill': true,
  'page_action': true,
  'page_query': false,
  'registry_query': false,
  'ui_control': false,
};

// ============================================================
// 全局状态
// ============================================================

/** 自增序列号 */
let sequenceCounter = 0;

/** 全局键盘输入时间戳 */
let lastInputTimestamp = 0;

/** 待确认命令队列（预留，当前由 CommandDispatcher 内部处理） */
const _pendingCommands: Map<string, any> = new Map();

/** WebSocket 发送函数引用（由 useAgentSync 注入） */
let _wsSendFn: ((data: string) => void) | null = null;

/** 确认框回调（由 UI 层注入） */
let _confirmHandler: ((title: string, content: string) => Promise<boolean>) | null = null;

// 监听键盘输入（订阅快捷键系统单例按键通道，避免分散绑定）
if (typeof window !== 'undefined') {
  subscribeAnyKey(() => {
    lastInputTimestamp = Date.now();
  });
}

// ============================================================
// 命令分发器核心类
// ============================================================

class AgentCommandDispatcher {
  /**
   * 初始化分发器，注入依赖
   */
  initialize(options: {
    wsSend: (data: string) => void;
    confirmHandler: (title: string, content: string) => Promise<boolean>;
  }): void {
    _wsSendFn = options.wsSend;
    _confirmHandler = options.confirmHandler;
    console.info('[CommandDispatcher] 已初始化');
  }

  /**
   * 处理下行命令（从 WebSocket 接收）
   */
  async dispatch(command: AgentDownstreamCommand): Promise<void> {
    const startTime = Date.now();
    const commandId = (command as any).commandId || this._generateCommandId();

    // 手机/普通网页没有这个 <webview>，必须静默忽略，不能抢先回失败导致桌面端结果被丢弃。
    if (String(command.action || '').startsWith('webview_') && !webviewAgentBridge.available()) {
      return;
    }

    try {
      // Step 1: 权限校验
      const permission = this._checkPermission(command);
      if (permission === 'forbidden') {
        this._sendResult(commandId, command.action, false, null, '该操作被安全策略禁止', startTime);
        return;
      }

      // Step 2: 心流保护锁检查
      if (this._isFocusLocked(command)) {
        console.warn(
          `[CommandDispatcher] 心流保护锁拦截: ${command.action} ` +
          `(上次键盘输入距今 ${Date.now() - lastInputTimestamp}ms)`
        );
        // 排队等待，不立即执行
        this._enqueueForFocusLock(command, commandId);
        return;
      }

      // Step 3: 确认框（CONFIRM 级操作）
      if (permission === 'confirm') {
        const confirmed = await this._requestConfirmation(command, commandId);
        if (!confirmed) {
          this._sendResult(commandId, command.action, false, null, '用户拒绝执行', startTime);
          return;
        }
      }

      // Step 4: 路由分发执行
      const result = await this._executeCommand(command);

      // Step 5: 回传结果
      this._sendResult(commandId, command.action, true, result, null, startTime);

    } catch (err: any) {
      this._sendResult(commandId, command.action, false, null, err.message || '执行异常', startTime);
    }
  }

  // ============================================================
  // 权限校验
  // ============================================================

  private _checkPermission(command: AgentDownstreamCommand): PermissionLevel {
    const action = command.action;

    // 精确匹配
    if (SECURITY_POLICY[action] !== undefined) {
      return SECURITY_POLICY[action];
    }

    // 前缀匹配（如 page_action.mutation）
    for (const [pattern, level] of Object.entries(SECURITY_POLICY)) {
      if (action.startsWith(pattern)) {
        return level;
      }
    }

    // 默认策略：query 类自动，mutation 类确认
    if (action === 'page_query' || action === 'registry_query') {
      return 'auto';
    }

    return 'confirm';
  }

  // ============================================================
  // 心流保护锁
  // ============================================================

  private _isFocusLocked(command: AgentDownstreamCommand): boolean {
    const action = command.action;
    const isProtected = FOCUS_LOCK_PROTECTED[action] ||
      Object.keys(FOCUS_LOCK_PROTECTED).some((key) => action.startsWith(key) && FOCUS_LOCK_PROTECTED[key]);

    if (!isProtected) return false;

    const timeSinceInput = Date.now() - lastInputTimestamp;
    return timeSinceInput < FOCUS_LOCK_THRESHOLD_MS;
  }

  private _enqueueForFocusLock(command: AgentDownstreamCommand, commandId: string): void {
    // 等待心流结束后重新投递
    const checkInterval = setInterval(() => {
      const timeSinceInput = Date.now() - lastInputTimestamp;
      if (timeSinceInput >= FOCUS_LOCK_THRESHOLD_MS) {
        clearInterval(checkInterval);
        console.info(`[CommandDispatcher] 心流保护锁释放，重新投递: ${command.action}`);
        this.dispatch(command);
      }
    }, 5000);

    // 30 秒超时后自动丢弃
    setTimeout(() => {
      clearInterval(checkInterval);
      if (_pendingCommands.has(commandId)) {
        _pendingCommands.delete(commandId);
        this._sendResult(commandId, command.action, false, null, '心流保护锁超时，命令已丢弃', Date.now());
      }
    }, 60000);
  }

  // ============================================================
  // 确认框
  // ============================================================

  private async _requestConfirmation(
    command: AgentDownstreamCommand,
    _commandId: string
  ): Promise<boolean> {
    if (!_confirmHandler) {
      console.warn('[CommandDispatcher] 确认框处理器未注入，默认拒绝');
      return false;
    }

    const descriptions: Record<string, string> = {
      'text_insert': 'Agent 请求向编辑器插入文本',
      'form_fill': 'Agent 请求填充表单数据',
      'page_action': `Agent 请求执行操作: ${(command as any).capabilityId || '未知'}`,
    };

    const title = 'Agent 操作确认';
    const content = descriptions[command.action] || `Agent 请求执行: ${command.action}`;

    return _confirmHandler(title, content);
  }

  // ============================================================
  // 命令执行路由
  // ============================================================

  private async _executeCommand(command: AgentDownstreamCommand): Promise<any> {
    const action = (command as any).action as string;
    switch (action) {
      case 'ui_plan': {
        const { goal, steps, currentStep } = command as any;
        useAIOperatorStore.getState().resetAbort();
        useAIOperatorStore
          .getState()
          .startPlan(
            String(goal || 'AI 自动编排执行'),
            Array.isArray(steps) ? steps.map(String) : [],
            typeof currentStep === 'number' ? currentStep : 0,
          );
        return { success: true, goal, totalSteps: Array.isArray(steps) ? steps.length : 0 };
      }

      case 'ui_inspect': {
        if (useAIOperatorStore.getState().aborted) {
          throw new Error('用户已停止并接管操作');
        }
        const label = String((command as any).label || '正在识别当前页面可操作元素…');
        if (useAIOperatorStore.getState().active) {
          useAIOperatorStore.getState().setAction(label, null);
        }
        return { success: true, snapshot: scanInteractiveUI() };
      }

      case 'ui_visual_navigate': {
        const { targetPage, label } = command as any;
        return performVisualNavigate(String(targetPage || '/'), label);
      }

      case 'ui_click': {
        const { target, label } = command as any;
        return performVisualClick(String(target || ''), label);
      }

      case 'ui_type': {
        const { target, text, label, pressEnter } = command as any;
        return performVisualType(String(target || ''), String(text ?? ''), label, Boolean(pressEnter));
      }

      case 'ui_finish': {
        useAIOperatorStore.getState().finish();
        return { success: true, finished: true };
      }

      case 'webview_open_url':
      case 'webview_list_tabs':
      case 'webview_read_page':
      case 'webview_snapshot':
      case 'webview_observe':
      case 'webview_interact':
      case 'webview_extract':
      case 'webview_screenshot': {
        const bridgeMethods: Record<string, string> = {
          webview_open_url: 'openUrl',
          webview_list_tabs: 'listTabs',
          webview_read_page: 'readPage',
          webview_snapshot: 'snapshot',
          webview_observe: 'observe',
          webview_interact: 'interact',
          webview_extract: 'extract',
          webview_screenshot: 'screenshot',
        };
        const bridgeMethod = bridgeMethods[action];
        const runner = (webviewAgentBridge as unknown as Record<string, (p: Record<string, unknown>) => Promise<any>>)[bridgeMethod];
        if (typeof runner !== 'function') throw new Error('内置浏览器操作不受支持');
        const outcome = await runner.call(webviewAgentBridge, command as unknown as Record<string, unknown>);
        if (!outcome?.success) throw new Error(String(outcome?.error || '内置浏览器操作失败'));
        return outcome.data || {};
      }

      case 'page_query':
        return this._handlePageQuery(command as any);

      case 'registry_query':
        return this._handleRegistryQuery(command as any);

      case 'page_action':
        return this._handlePageAction(command as any);

      case 'text_insert':
        return this._handleTextInsert(command as any);

      case 'form_fill':
        return this._handleFormFill(command as any);

      case 'batch_action':
        return this._handleBatchAction(command as any);

      default:
        // V12.0 已有命令由 useAgentSync 处理，此处不重复
        return { handled: false, reason: '由 useAgentSync 处理' };
    }
  }

  // ============================================================
  // 各命令处理器
  // ============================================================

  private async _handlePageQuery(command: any): Promise<any> {
    const { targetPage, label } = command;
    const currentPath = window.location.pathname;
    if (targetPage && targetPage !== currentPath) {
      const navRes = await performVisualNavigate(String(targetPage), label);
      return {
        page_loaded: true,
        navigated_to: navRes.route,
        snapshot: navRes.snapshot,
      };
    }
    const routePattern = targetPage || currentPath;

    const page = pageCapabilityRegistry.getPage(routePattern) ||
      pageCapabilityRegistry.getCurrentPage(currentPath);

    if (!page) {
      return { page_loaded: true, routePattern, snapshot: scanInteractiveUI() };
    }

    // 回传页面状态
    this._sendPageState(command.commandId, page.stateFields, currentPath);

    return {
      page: page.pageName,
      module: page.module,
      mounted: page.mounted,
      stateFields: page.stateFields,
      capabilities: page.capabilities.map((c) => ({
        id: c.id,
        description: c.description,
        type: c.type,
      })),
    };
  }

  private async _handleRegistryQuery(command: any): Promise<any> {
    const { queryType, goal } = command;

    switch (queryType) {
      case 'all': {
        const allPages = pageCapabilityRegistry.toJSON();
        this._sendRegistryData(command.commandId, allPages);
        return { total: allPages.length, pages: allPages };
      }

      case 'current_page': {
        const current = pageCapabilityRegistry.getCurrentPage(window.location.pathname);
        return current ? {
          page: current.pageName,
          capabilities: current.capabilities,
        } : { error: '当前页面未注册' };
      }

      case 'search_capability': {
        const matched = goal ? pageCapabilityRegistry.searchCapabilities(goal) : [];
        return {
          keyword: goal,
          matchedCount: matched.length,
          pages: matched.map((p) => ({
            routePattern: p.routePattern,
            pageName: p.pageName,
            matchedCapabilities: p.capabilities.filter(
              (c) =>
                c.id.toLowerCase().includes((goal || '').toLowerCase()) ||
                c.description.toLowerCase().includes((goal || '').toLowerCase())
            ),
          })),
        };
      }

      default:
        return { error: `未知查询类型: ${queryType}` };
    }
  }

  private async _handlePageAction(command: any): Promise<any> {
    const { capabilityId, data, targetPage } = command;

    // 查找拥有该能力的页面
    const pages = pageCapabilityRegistry.searchByCapability(capabilityId);
    if (pages.length === 0) {
      return { error: `未找到能力: ${capabilityId}` };
    }

    // 通过自定义事件分发到页面组件
    const event = new CustomEvent('agent-page-action', {
      detail: { capabilityId, data, targetPage, commandId: command.commandId },
    });
    window.dispatchEvent(event);

    return { dispatched: true, capabilityId, targetPage: pages[0].routePattern };
  }

  private async _handleTextInsert(command: any): Promise<any> {
    const { text, mode, position } = command.data;

    // 通过自定义事件分发到编辑器组件
    const event = new CustomEvent('agent-text-insert', {
      detail: { text, mode, position, commandId: command.commandId },
    });
    window.dispatchEvent(event);

    return { dispatched: true, textLength: text.length, mode };
  }

  private async _handleFormFill(command: any): Promise<any> {
    const { form_id, fields } = command.data;

    // 通过自定义事件分发到表单组件
    const event = new CustomEvent('agent-form-fill', {
      detail: { form_id, fields, commandId: command.commandId },
    });
    window.dispatchEvent(event);

    return { dispatched: true, formId: form_id, fieldCount: Object.keys(fields).length };
  }

  private async _handleBatchAction(command: any): Promise<any> {
    const { actions } = command;
    const results: any[] = [];

    for (const action of actions) {
      try {
        const result = await this._executeCommand({
          ...action,
          commandId: command.commandId,
        } as any);
        results.push({ success: true, result });
      } catch (err: any) {
        results.push({ success: false, error: err.message });
      }
    }

    return { batchResults: results, total: actions.length };
  }

  // ============================================================
  // 上行事件发送
  // ============================================================

  private _sendResult(
    commandId: string,
    _action: string,
    success: boolean,
    data: any,
    error: string | null,
    startTime: number
  ): void {
    if (!_wsSendFn) return;

    const event: ActionResultEvent = {
      event: 'action_result',
      commandId,
      success,
      data,
      error: error || undefined,
      elapsed: Date.now() - startTime,
      sequence_id: ++sequenceCounter,
    };

    _wsSendFn(JSON.stringify(event));
  }

  private _sendPageState(
    commandId: string,
    fields: any[],
    currentPage: string
  ): void {
    if (!_wsSendFn) return;

    const event: PageStateEvent = {
      event: 'page_state',
      commandId,
      fields,
      currentPage,
      sequence_id: ++sequenceCounter,
    };

    _wsSendFn(JSON.stringify(event));
  }

  private _sendRegistryData(commandId: string, pages: any[]): void {
    if (!_wsSendFn) return;

    const event: RegistryDataEvent = {
      event: 'registry_data',
      commandId,
      pages,
      sequence_id: ++sequenceCounter,
    };

    _wsSendFn(JSON.stringify(event));
  }

  // ============================================================
  // 工具方法
  // ============================================================

  private _generateCommandId(): string {
    return `cmd_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  }
}

// 全局单例
export const agentCommandDispatcher = new AgentCommandDispatcher();

// 开发环境调试
if (typeof window !== 'undefined' && import.meta.env.DEV) {
  (window as any).__commandDispatcher = agentCommandDispatcher;
}

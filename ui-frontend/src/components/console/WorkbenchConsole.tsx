import React, { useState, useEffect, useRef, useCallback } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { Space, Typography, Button, Tag, Modal, Dropdown, message as antdMessage } from 'antd';
import { DS_Z } from '../../design-system/tokens/layers';
import { prefillAssistantPrompt } from '../context-menu/actions';
import { useWorkbenchConsoleStore, type ConsoleTabType } from '../../stores/useWorkbenchConsoleStore';
import client from '../../api/client';
import { unwrapPayload } from '../../api/unwrap';
import { mcpApi, type CreateMCPServerParams } from '../../api/mcp';
import { CONSOLE_AUDIT_EMPTY, CONSOLE_AUDIT_UNREADABLE } from '../../design-system/copy/plainCopy';

const { Text } = Typography;

interface MCPServerItem {
  name: string;
  transport_type?: CreateMCPServerParams['transport_type'];
  status?: string;
  state?: string;
  command?: string;
  args?: string[];
  url?: string;
  headers?: Record<string, string>;
  env?: Record<string, string>;
  auto_reconnect?: boolean;
  timeout?: number;
  tool_count?: number;
  tools_count?: number;
  tools?: string[];
  last_error?: string;
  lastError?: string;
}

interface AuditRecord {
  id?: string;
  /** 后端字段（/ai-caps/audit 实际返回 created_at） */
  created_at?: string;
  /** 旧字段名，保留兼容 */
  timestamp?: string;
  action: string;
  /** 后端字段（实际操作者 actor） */
  actor?: string;
  /** 旧字段名，保留兼容 */
  user?: string;
  prompt_id?: string;
  status?: string;
  detail?: string;
}

/**
 * 从 /ai-caps/audit 的返回值里取出记录数组。
 *
 * client 的响应拦截器已经 `return response.data`，这里的 resp 就是后端 JSON 本身
 * （{success, audit, count}）。旧代码再取 `resp.data.logs` 等于在已剥壳的数据上多剥一层，
 * 结果永远是空数组、界面一直显示「暂无记录」。这里以顶层 `audit` 为准，兼容旧键与裸数组。
 */
export function pickAuditRecords(resp: unknown): AuditRecord[] {
  const r = resp as any;
  if (Array.isArray(r)) return r as AuditRecord[];
  const body = r && typeof r === 'object' && (r.audit !== undefined || r.logs !== undefined || r.audit_logs !== undefined)
    ? r
    : (r?.data ?? r);
  const list = body?.audit ?? body?.logs ?? body?.audit_logs ?? (Array.isArray(body) ? body : []);
  return Array.isArray(list) ? (list as AuditRecord[]) : [];
}

/**
 * 从 GET /api/mcp/tools 的返回值里取出工具清单。
 *
 * client 的响应拦截器已经 `return response.data`，所以 response 就是后端 JSON 信封
 * `{code, message, data:{total, tools}}`（backend/app/api/mcp.py:380-387）——
 * 工具清单在**信封 data 那一层的 tools 上**，即 `unwrapPayload(response).tools`。
 * 旧写法把三种形态混在一个 ?? 链里（response.data.tools / response.tools /
 * response.data.data.tools）：对 /mcp/tools 而言只有第一段会命中，后两段是从没生效过的
 * 死分支——注释按死写法读，读的人会以为"后端可能只给裸 tools"。统一走 unwrap.ts。
 */
export function pickMcpTools(response: unknown): unknown[] | undefined {
  const tools = unwrapPayload<any>(response)?.tools;
  return Array.isArray(tools) ? tools : undefined;
}

type ConsoleContextMenuState =
  | { kind: 'tab'; tab: ConsoleTabType; x: number; y: number }
  | { kind: 'mcp-server'; server: MCPServerItem; x: number; y: number };

const CONSOLE_TAB_LABELS: Record<ConsoleTabType, string> = {
  terminal: '终端',
  tasks: '任务监控',
  mcp: '外部服务',
  audit: '审计追踪',
};

const WorkbenchConsoleInner: React.FC = () => {
  const navigate = useNavigate();
  const [contextMenu, setContextMenu] = useState<ConsoleContextMenuState | null>(null);
  const contextMenuRef = useRef<HTMLDivElement>(null);

  const {
    isOpen,
    height,
    activeTab,
    terminalLines,
    commandHistory,
    historyIndex,
    isRunning,
    activeProcesses,
    allowTerminal,
    trustedRoots,
    currentCwd,
    taskEvents,
    loadingTaskEvents,
    setIsOpen,
    setHeight,
    setActiveTab,
    clearTerminal,
    executeCommand,
    terminateProcess,
    fetchStatus,
    fetchTaskEvents,
    enableTerminal,
  } = useWorkbenchConsoleStore();

  const [inputVal, setInputVal] = useState('');
  const [mcpServers, setMcpServers] = useState<MCPServerItem[]>([]);
  const [loadingMcp, setLoadingMcp] = useState(false);
  const [mcpBusyAction, setMcpBusyAction] = useState<string | null>(null);
  const [auditRecords, setAuditRecords] = useState<AuditRecord[]>([]);
  const [auditUnreadable, setAuditUnreadable] = useState(false);
  const [loadingAudit, setLoadingAudit] = useState(false);
  const [auditSubTab, setAuditSubTab] = useState<'tools' | 'prompts'>('tools');

  const logsEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const isDraggingRef = useRef(false);
  const startYRef = useRef(0);
  const startHeightRef = useRef(0);

  useEffect(() => {
    if (!contextMenu) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!contextMenuRef.current?.contains(event.target as Node)) setContextMenu(null);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setContextMenu(null);
    };
    const dismiss = () => setContextMenu(null);
    document.addEventListener('pointerdown', onPointerDown, true);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('scroll', dismiss, true);
    window.addEventListener('resize', dismiss);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true);
      document.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('scroll', dismiss, true);
      window.removeEventListener('resize', dismiss);
    };
  }, [contextMenu]);

  // Auto-scroll terminal to bottom
  useEffect(() => {
    if (activeTab === 'terminal' && isOpen) {
      logsEndRef.current?.scrollIntoView?.({ behavior: 'smooth' });
    }
  }, [terminalLines, activeTab, isOpen]);

  // Periodic poll for status & task events when open
  useEffect(() => {
    if (!isOpen) return;
    void fetchStatus();
    void fetchTaskEvents();
    const timer = setInterval(() => {
      void fetchStatus();
      void fetchTaskEvents();
    }, 4000);
    return () => clearInterval(timer);
  }, [isOpen, fetchStatus, fetchTaskEvents]);

  // Load MCP data when tab switches to 'mcp'
  const loadMcpServers = useCallback(async () => {
    setLoadingMcp(true);
    try {
      const resp: any = await client.get('/mcp/servers');
      const list = resp?.data?.servers ?? resp?.servers ?? (Array.isArray(resp?.data) ? resp.data : Array.isArray(resp) ? resp : []);
      if (Array.isArray(list)) {
        setMcpServers(list);
      }
    } catch {
      // 容错降级
    } finally {
      setLoadingMcp(false);
    }
  }, []);

  // Load audit data when tab switches to 'audit'
  const loadAuditRecords = useCallback(async () => {
    setLoadingAudit(true);
    try {
      const resp: any = await client.get('/ai-caps/audit');
      setAuditRecords(pickAuditRecords(resp));
      setAuditUnreadable(false);
    } catch (err) {
      // 读不到 ≠ 没有记录：清空列表并标记不可读，界面据实说「读不到」。
      setAuditRecords([]);
      setAuditUnreadable(true);
      console.warn('[控制台] 审计记录读取失败', err);
    } finally {
      setLoadingAudit(false);
    }
  }, []);

  useEffect(() => {
    if (!isOpen) return;
    if (activeTab === 'mcp') {
      void loadMcpServers();
    } else if (activeTab === 'audit') {
      void loadAuditRecords();
    }
  }, [activeTab, isOpen, loadMcpServers, loadAuditRecords]);

  const copyContextText = useCallback(async (value: string) => {
    if (!value.trim()) {
      antdMessage.info('没有可复制的内容。');
      return;
    }
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard-api-unavailable');
      await navigator.clipboard.writeText(value);
    } catch {
      const textarea = document.createElement('textarea');
      textarea.value = value;
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      let copied = false;
      try { copied = document.execCommand('copy'); } catch { copied = false; }
      textarea.remove();
      if (!copied) {
        antdMessage.error('复制失败，请检查剪贴板权限后重试。');
        return;
      }
    }
    antdMessage.success('已复制到剪贴板。');
    setContextMenu(null);
  }, []);

  const refreshConsoleTab = useCallback((tab: ConsoleTabType) => {
    switch (tab) {
      case 'terminal':
        void fetchStatus();
        void fetchTaskEvents();
        break;
      case 'tasks':
        void fetchStatus();
        void fetchTaskEvents();
        break;
      case 'mcp':
        void loadMcpServers();
        break;
      case 'audit':
        if (auditSubTab === 'tools') void fetchTaskEvents();
        else void loadAuditRecords();
        break;
    }
    setContextMenu(null);
  }, [auditSubTab, fetchStatus, fetchTaskEvents, loadAuditRecords, loadMcpServers]);

  const getMcpServerState = useCallback((server: MCPServerItem) =>
    server.state ?? server.status ?? 'disconnected', []);

  const mcpServerSummary = useCallback((server: MCPServerItem) => [
    '服务器：' + server.name,
    '状态：' + ({
      connected: '已连接/就绪',
      connecting: '连接中',
      reconnecting: '重新连接中',
      error: '连接异常',
      disconnected: '未连接',
    }[getMcpServerState(server)] ?? getMcpServerState(server)),
    '传输协议：' + (server.transport_type ?? 'stdio'),
    '工具数：' + (server.tool_count ?? server.tools_count ?? server.tools?.length ?? 0),
    ...(server.tools?.length ? ['工具列表：' + server.tools.join(', ')] : []),
    ...((server.last_error || server.lastError) ? ['错误：' + (server.last_error || server.lastError)] : []),
  ].join('\n'), [getMcpServerState]);

  const runMcpServerAction = useCallback(async (
    action: 'connect' | 'disconnect' | 'test' | 'refresh-tools' | 'delete',
    server: MCPServerItem,
  ) => {
    setContextMenu(null);
    setMcpBusyAction(server.name + ':' + action);
    try {
      if (action === 'connect') {
        const response: any = await mcpApi.connectServer(server.name);
        antdMessage.success(response?.data?.message || response?.message || `已请求连接外部服务「${server.name}」`);
      } else if (action === 'disconnect') {
        const response: any = await mcpApi.disconnectServer(server.name);
        antdMessage.success(response?.data?.message || response?.message || `已请求断开外部服务「${server.name}」`);
      } else if (action === 'test') {
        const params: CreateMCPServerParams = {
          name: server.name,
          transport_type: server.transport_type ?? 'stdio',
          command: server.command ?? '',
          args: server.args ?? [],
          url: server.url ?? '',
          headers: server.headers ?? {},
          env: server.env ?? {},
          auto_reconnect: server.auto_reconnect !== false,
          timeout: server.timeout ?? 10,
        };
        const response: any = await mcpApi.testConnection(params);
        const data = response?.data ?? response;
        if (data?.connected || data?.data?.connected) {
          antdMessage.success(`「${server.name}」连通性测试通过，探测到 ${data?.tools_count ?? data?.data?.tools_count ?? 0} 个工具`);
        } else {
          antdMessage.warning(response?.message || data?.message || `「${server.name}」连通性测试未通过`);
        }
      } else if (action === 'refresh-tools') {
        const response: any = await mcpApi.refreshTools(server.name);
        const data = response?.data ?? response;
        antdMessage.success(response?.message || `工具刷新完成，已注册 ${data?.tools_registered ?? data?.data?.tools_registered ?? 0} 个工具`);
      } else {
        await new Promise<void>((resolve, reject) => {
          Modal.confirm({
            title: `移除外部服务「${server.name}」？`,
            content: '将注销该服务器提供给 AI 助手的工具。此操作不会删除服务器程序本身。',
            okText: '确认移除',
            cancelText: '取消',
            okType: 'danger',
            onOk: async () => {
              try {
                const response: any = await mcpApi.deleteServer(server.name);
                antdMessage.success(response?.message || `已移除外部服务「${server.name}」`);
                resolve();
              } catch (error) {
                reject(error);
                throw error;
              }
            },
            onCancel: () => resolve(),
          });
        });
      }
      await loadMcpServers();
    } catch (error) {
      console.error('[WorkbenchConsole] MCP context action failed:', action, server.name, error);
      const detail = (error as any)?.response?.data?.detail || (error as any)?.message || '未知错误';
      antdMessage.error(`外部服务操作失败：${detail}`);
    } finally {
      setMcpBusyAction(null);
    }
  }, [loadMcpServers, getMcpServerState]);

  const copyMcpTools = useCallback(async (server: MCPServerItem) => {
    setContextMenu(null);
    try {
      let toolNames = Array.isArray(server.tools) ? server.tools : [];
      if (toolNames.length === 0) {
        const response: any = await mcpApi.listTools(server.name);
        const data = pickMcpTools(response);
        if (Array.isArray(data)) {
          toolNames = data.map((tool: unknown) => {
            if (typeof tool === 'string') return tool;
            if (tool && typeof tool === 'object' && 'name' in tool) return String((tool as { name?: unknown }).name ?? '');
            return '';
          }).filter(Boolean);
        }
      }
      if (toolNames.length === 0) {
        antdMessage.info(`外部服务「${server.name}」目前没有可复制的已注册工具。`);
        return;
      }
      await copyContextText(toolNames.join('\n'));
    } catch (error) {
      const detail = (error as any)?.response?.data?.detail || (error as any)?.message || '未知错误';
      antdMessage.error(`读取工具清单失败：${detail}`);
    }
  }, [copyContextText]);

  // Drag handle for resizing using pointer events and rAF
  const rafResizeRef = useRef<number | null>(null);
  const pendingHeightRef = useRef<number>(height);

  const onPointerDownResize = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      // ignore
    }
    isDraggingRef.current = true;
    startYRef.current = e.clientY;
    startHeightRef.current = height;
    pendingHeightRef.current = height;
    document.documentElement.classList.add('ds-resizing');
    document.body.style.cursor = 'row-resize';
    document.body.style.userSelect = 'none';
  };

  const onPointerMoveResize = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDraggingRef.current) return;
    const delta = startYRef.current - e.clientY;
    pendingHeightRef.current = startHeightRef.current + delta;
    if (rafResizeRef.current != null) return;
    rafResizeRef.current = requestAnimationFrame(() => {
      rafResizeRef.current = null;
      if (!isDraggingRef.current) return;
      setHeight(pendingHeightRef.current);
    });
  };

  const onPointerUpResize = (e: React.PointerEvent<HTMLDivElement>) => {
    try {
      if (e.currentTarget.hasPointerCapture(e.pointerId)) {
        e.currentTarget.releasePointerCapture(e.pointerId);
      }
    } catch {
      // ignore
    }
    if (rafResizeRef.current != null) {
      cancelAnimationFrame(rafResizeRef.current);
      rafResizeRef.current = null;
    }
    isDraggingRef.current = false;
    document.documentElement.classList.remove('ds-resizing');
    document.body.style.cursor = '';
    document.body.style.userSelect = '';
  };

  // Keyboard navigation for command history
  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (isRunning) {
      if (e.ctrlKey && e.key.toLowerCase() === 'c') {
        e.preventDefault();
        void terminateProcess();
      } else if (e.key === 'Enter') {
        e.preventDefault();
      }
      return;
    }
    // 中文输入法选词时不触发回车执行
    if (e.nativeEvent.isComposing || (e as any).isComposing) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      if (!inputVal.trim()) return;
      const cmd = inputVal;
      setInputVal('');
      void executeCommand(cmd);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (commandHistory.length === 0) return;
      const nextIdx = historyIndex < 0 ? commandHistory.length - 1 : Math.max(0, historyIndex - 1);
      useWorkbenchConsoleStore.setState({ historyIndex: nextIdx });
      setInputVal(commandHistory[nextIdx] || '');
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (historyIndex >= 0 && historyIndex < commandHistory.length - 1) {
        const nextIdx = historyIndex + 1;
        useWorkbenchConsoleStore.setState({ historyIndex: nextIdx });
        setInputVal(commandHistory[nextIdx] || '');
      } else {
        useWorkbenchConsoleStore.setState({ historyIndex: -1 });
        setInputVal('');
      }
    }
  };

  if (!isOpen) return null;

  /* ------------------------------------------------------------------
   * 控制台配色：一律使用 Design System V2 语义变量（--ds-*）。
   * 这些变量由 <html data-theme> 驱动，浅色/深色主题切换时终端、
   * 工具条、日志语义色同步变化——不再固定为一块深色终端。
   * ------------------------------------------------------------------ */
  const consoleBg = 'var(--ds-canvas)';
  const surfaceBg = 'var(--ds-surface)';
  const borderColor = 'var(--ds-border)';
  const textTheme = 'var(--ds-text-primary)';

  const tabItems: Array<{ key: ConsoleTabType; label: string; badge?: number }> = [
    { key: 'terminal', label: '>_ 终端' },
    { key: 'tasks', label: '⚡ 任务监控', badge: activeProcesses.length },
    { key: 'mcp', label: '🔌 外部服务', badge: mcpServers.length },
    { key: 'audit', label: '📊 审计追踪' },
  ];

  return (
    <div
      style={{
        position: 'relative',
        width: '100%',
        height: `${height}px`,
        backgroundColor: consoleBg,
        borderTop: `1px solid ${borderColor}`,
        display: 'flex',
        flexDirection: 'column',
        zIndex: DS_Z.panel,
        boxShadow: 'var(--ds-shadow-floating)',
        fontFamily: 'var(--ds-font-mono)',
      }}
    >
      {/* 拖拽调高条 */}
      <div
        onPointerDown={onPointerDownResize}
        onPointerMove={onPointerMoveResize}
        onPointerUp={onPointerUpResize}
        onPointerCancel={onPointerUpResize}
        onDoubleClick={() => setHeight(280)}
        style={{
          width: '100%',
          height: '6px',
          cursor: 'row-resize',
          position: 'absolute',
          top: 0,
          left: 0,
          zIndex: DS_Z.control,
          backgroundColor: 'transparent',
          transition: 'background-color 0.2s',
          touchAction: 'none',
        }}
        onMouseEnter={(e) => (e.currentTarget.style.backgroundColor = 'var(--ds-accent)')}
        onMouseLeave={(e) => (e.currentTarget.style.backgroundColor = 'transparent')}
        title="拖拽调节高度，双击恢复默认高度 (280px)"
      />

      {/* 控制台顶部工具条 */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          padding: '4px 12px',
          borderBottom: `1px solid ${borderColor}`,
          backgroundColor: surfaceBg,
          userSelect: 'none',
        }}
      >
        {/* 左侧标签页组 */}
        <Space size={4}>
          {tabItems.map((t) => {
            const isActive = activeTab === t.key;
            return (
              <button
                key={t.key}
                type="button"
                onClick={() => setActiveTab(t.key)}
                onContextMenu={(event) => {
                  event.preventDefault();
                  event.stopPropagation();
                  setContextMenu({ kind: 'tab', tab: t.key, x: event.clientX, y: event.clientY });
                }}
                style={{
                  background: isActive ? 'var(--ds-surface-selected)' : 'transparent',
                  color: isActive ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
                  border: 'none',
                  borderRadius: '4px',
                  padding: '3px 10px',
                  fontSize: '12px',
                  fontWeight: isActive ? 600 : 400,
                  cursor: 'pointer',
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '6px',
                  transition: 'all 0.15s ease',
                }}
              >
                <span>{t.label}</span>
                {typeof t.badge === 'number' && t.badge > 0 && (
                  <span
                    style={{
                      backgroundColor: isActive ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
                      color: 'var(--ds-text-inverse)',
                      fontSize: '10px',
                      borderRadius: '10px',
                      padding: '0 5px',
                      lineHeight: '14px',
                    }}
                  >
                    {t.badge}
                  </span>
                )}
              </button>
            );
          })}
        </Space>

        {/* 右侧动作按钮组 */}
        <Space size={8}>
          {activeTab === 'terminal' && (
            <>
              {isRunning && (
                <Button
                  size="small"
                  danger
                  type="primary"
                  onClick={() => void terminateProcess()}
                  style={{ fontSize: '11px', height: '22px', padding: '0 8px' }}
                >
                  ■ 终止进程 (Ctrl+C)
                </Button>
              )}
              <Button
                size="small"
                onClick={clearTerminal}
                style={{
                  fontSize: '11px',
                  height: '22px',
                  padding: '0 8px',
                  backgroundColor: 'transparent',
                  color: 'var(--ds-text-secondary)',
                  borderColor: 'var(--ds-border)',
                }}
              >
                清空
              </Button>
            </>
          )}

          {activeTab === 'tasks' && (
            <Button
              size="small"
              onClick={() => void fetchStatus()}
              style={{
                fontSize: '11px',
                height: '22px',
                padding: '0 8px',
                backgroundColor: 'transparent',
                color: 'var(--ds-text-secondary)',
                borderColor: 'var(--ds-border)',
              }}
            >
              刷新进程
            </Button>
          )}

          {activeTab === 'mcp' && (
            <Button
              size="small"
              loading={loadingMcp}
              onClick={() => void loadMcpServers()}
              style={{
                fontSize: '11px',
                height: '22px',
                padding: '0 8px',
                backgroundColor: 'transparent',
                color: 'var(--ds-text-secondary)',
                borderColor: 'var(--ds-border)',
              }}
            >
              刷新服务器
            </Button>
          )}

          {activeTab === 'audit' && (
            <Button
              size="small"
              loading={loadingAudit}
              onClick={() => void loadAuditRecords()}
              style={{
                fontSize: '11px',
                height: '22px',
                padding: '0 8px',
                backgroundColor: 'transparent',
                color: 'var(--ds-text-secondary)',
                borderColor: 'var(--ds-border)',
              }}
            >
              刷新审计
            </Button>
          )}

          {/* 收起控制台按钮 */}
          <button
            type="button"
            onClick={() => setIsOpen(false)}
            title="收起控制台 (Ctrl+`)"
            style={{
              background: 'transparent',
              border: 'none',
              color: 'var(--ds-text-secondary)',
              cursor: 'pointer',
              fontSize: '14px',
              padding: '0 4px',
              lineHeight: '1',
            }}
          >
            ✕
          </button>
        </Space>
      </div>

      {/* 控制台主体内容 */}
      <div style={{ flex: 1, overflow: 'hidden', display: 'flex', flexDirection: 'column' }}>
        {/* Tab 1: Terminal */}
        {activeTab === 'terminal' && (
          <div style={{ flex: 1, display: 'flex', flexDirection: 'column', height: '100%' }}>
            {/* 日志流输出区 */}
            <div
              style={{
                flex: 1,
                overflowY: 'auto',
                padding: '8px 12px',
                fontSize: '12.5px',
                lineHeight: 1.55,
                color: textTheme,
              }}
            >
              {terminalLines.map((l) => {
                let color = textTheme;
                if (l.type === 'cmd') color = 'var(--ds-accent)';
                else if (l.type === 'stderr' || l.type === 'error') color = 'var(--ds-error)';
                else if (l.type === 'success') color = 'var(--ds-success)';
                else if (l.type === 'info') color = 'var(--ds-text-secondary)';

                return (
                  <div
                    key={l.id}
                    style={{
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-all',
                      color,
                      marginBottom: '3px',
                      display: 'flex',
                      gap: '8px',
                    }}
                  >
                    <span style={{ color: 'var(--ds-text-tertiary)', fontSize: '11px', flexShrink: 0 }}>
                      [{l.timestamp}]
                    </span>
                    <span style={{ flex: 1 }}>{l.text}</span>
                  </div>
                );
              })}
              <div ref={logsEndRef} />
            </div>

            {/* 常用预设快捷运行条 */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: '6px',
                padding: '2px 12px',
                borderTop: `1px solid ${borderColor}`,
                backgroundColor: 'var(--ds-canvas-secondary)',
                overflowX: 'auto',
              }}
            >
              <span style={{ fontSize: '11px', color: 'var(--ds-text-tertiary)', flexShrink: 0 }}>快捷指令:</span>
              {!allowTerminal && (
                <div style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', flexShrink: 0 }}>
                  <span role="alert" style={{ color: 'var(--ds-error)', fontSize: '11px' }}>
                    终端已被安全策略禁用
                  </span>
                  <button
                    type="button"
                    onClick={() => void enableTerminal()}
                    style={{
                      background: 'var(--ds-accent)',
                      color: 'var(--ds-text-inverse)',
                      border: 'none',
                      borderRadius: '3px',
                      fontSize: '11px',
                      padding: '1px 8px',
                      cursor: 'pointer',
                      fontWeight: 600,
                    }}
                  >
                    一键启用终端
                  </button>
                </div>
              )}
              {[
                { label: '业务体检', cmd: 'python verify_logic.py --offline' },
                { label: '系统架构体检', cmd: 'python verify_system.py' },
                { label: '查看目录', cmd: 'dir' },
                { label: 'Git 状态', cmd: 'git status -s' },
                { label: '快速单元测试', cmd: 'python -m pytest tests/test_terminal_security_and_lifecycle.py -q' },
              ].map((p) => (
                <button
                  key={p.label}
                  type="button"
                  disabled={isRunning}
                  onClick={() => {
                    void executeCommand(p.cmd);
                  }}
                  style={{
                    background: 'var(--ds-surface)',
                    border: '1px solid var(--ds-border)',
                    borderRadius: '3px',
                    color: 'var(--ds-text-secondary)',
                    fontSize: '10.5px',
                    padding: '1px 6px',
                    cursor: isRunning ? 'not-allowed' : 'pointer',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {p.label}
                </button>
              ))}
            </div>

            {/* 命令行输入栏 */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                padding: '6px 12px',
                borderTop: `1px solid ${borderColor}`,
                backgroundColor: surfaceBg,
              }}
            >
              {/* 工作区路径徽标：完整路径（超长中间省略）+ 受信任根目录快速切换（默认软件根目录） */}
              <Dropdown
                trigger={['click']}
                disabled={isRunning}
                menu={{
                  items: (trustedRoots.length > 0
                    ? trustedRoots.map((root, idx) => ({
                        key: root,
                        label: (
                          <span style={{ fontSize: 12 }} title={root}>
                            {idx === 0 ? '软件根目录 · ' : ''}{root}
                          </span>
                        ),
                      }))
                    : [{ key: '__empty__', label: '暂无受信任工作区', disabled: true }]
                  ),
                  onClick: ({ key }) => {
                    if (key === '__empty__') return;
                    void executeCommand(`cd "${key}"`);
                  },
                  selectedKeys: trustedRoots
                    .filter((r) => currentCwd && currentCwd.replace(/\\/g, '/').toLowerCase().startsWith(r.replace(/\\/g, '/').toLowerCase()))
                    .slice(0, 1),
                }}
              >
                <span
                  style={{
                    color: 'var(--ds-text-secondary)',
                    marginRight: '6px',
                    fontSize: '11.5px',
                    userSelect: 'none',
                    cursor: isRunning ? 'not-allowed' : 'pointer',
                    borderBottom: '1px dashed var(--ds-border)',
                    maxWidth: 260,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    display: 'inline-block',
                    verticalAlign: 'bottom',
                  }}
                >
                  [{currentCwd
                    ? (() => {
                        const norm = currentCwd.replace(/\\/g, '/');
                        const segs = norm.split('/').filter(Boolean);
                        return segs.length <= 3 ? norm : `${segs[0]}/…/${segs.slice(-2).join('/')}`;
                      })()
                    : 'workspace'}]
                </span>
              </Dropdown>
              <span style={{ color: isRunning ? 'var(--ds-warning)' : 'var(--ds-accent)', marginRight: '8px', fontWeight: 700 }}>
                {isRunning ? '⏳' : '$'}
              </span>
              <input
                ref={inputRef}
                type="text"
                value={inputVal}
                readOnly={isRunning}
                onChange={(e) => setInputVal(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={isRunning ? '命令执行中，按 Ctrl+C 可中止...' : '输入命令后回车执行（支持 cd 导航，受限在工作区内，上下键翻阅历史）...'}
                style={{
                  flex: 1,
                  background: 'transparent',
                  border: 'none',
                  outline: 'none',
                  color: 'var(--ds-text-primary)',
                  fontSize: '12.5px',
                  fontFamily: 'inherit',
                }}
              />
              <span style={{ fontSize: '11px', color: 'var(--ds-text-tertiary)' }}>
                {isRunning ? (
                  <span style={{ color: 'var(--ds-warning)' }}>运行中...</span>
                ) : (
                  <span>Enter ↩</span>
                )}
              </span>
            </div>
          </div>
        )}

        {/* Tab 2: Tasks Monitor */}
        {activeTab === 'tasks' && (
          <div style={{ flex: 1, overflowY: 'auto', padding: '12px' }}>
            {/* 区域 A: 活跃子进程快照 (4s 轮询) */}
            <div style={{ marginBottom: '16px' }}>
              <div style={{ marginBottom: '8px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <Text style={{ color: 'var(--ds-text-secondary)', fontSize: '12px', fontWeight: 600 }}>
                  ⚡ 活跃子进程快照 <span style={{ fontSize: '11px', color: 'var(--ds-text-tertiary)', fontWeight: 400 }}>(基于 4s 系统状态轮询 · {activeProcesses.length} 个)</span>
                </Text>
                <Button
                  size="small"
                  onClick={() => void fetchStatus()}
                  style={{ fontSize: '11px', height: '22px', backgroundColor: 'transparent', color: 'var(--ds-text-secondary)', borderColor: 'var(--ds-border)' }}
                >
                  刷新快照
                </Button>
              </div>
              {activeProcesses.length === 0 ? (
                <div style={{ color: 'var(--ds-text-tertiary)', padding: '12px', backgroundColor: 'var(--ds-canvas-secondary)', borderRadius: '6px', fontSize: '12px' }}>
                  暂无运行中的后台命令子进程。
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                  {activeProcesses.map((proc) => (
                    <div
                      key={proc.process_session_id}
                      style={{
                        padding: '8px 12px',
                        backgroundColor: surfaceBg,
                        borderRadius: '6px',
                        border: `1px solid ${borderColor}`,
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                      }}
                    >
                      <div>
                        <div style={{ display: 'flex', gap: '8px', alignItems: 'center', marginBottom: '4px' }}>
                          <Tag color="processing" style={{ margin: 0, fontSize: '11px' }}>
                            PID: {proc.pid || 'N/A'}
                          </Tag>
                          <span style={{ color: 'var(--ds-accent)', fontWeight: 600, fontSize: '12px' }}>
                            {proc.command}
                          </span>
                        </div>
                        <div style={{ color: 'var(--ds-text-tertiary)', fontSize: '11px' }}>
                          会话: {proc.process_session_id} · 启动: {proc.started_at}
                        </div>
                      </div>
                      <Button
                        size="small"
                        danger
                        onClick={() => void terminateProcess(proc.process_session_id)}
                        style={{ fontSize: '11px', height: '24px' }}
                      >
                        终止进程
                      </Button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 区域 B: AI 任务规划与工具执行事件流 (真实历史流水线) */}
            <div>
              <div style={{ marginBottom: '8px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <Text style={{ color: 'var(--ds-text-secondary)', fontSize: '12px', fontWeight: 600 }}>
                  📋 AI 任务规划与工具执行事件流 <span style={{ fontSize: '11px', color: 'var(--ds-text-tertiary)', fontWeight: 400 }}>(真实事件时间线 · {taskEvents.length} 条)</span>
                </Text>
                <Button
                  size="small"
                  loading={loadingTaskEvents}
                  onClick={() => void fetchTaskEvents()}
                  style={{ fontSize: '11px', height: '22px', backgroundColor: 'transparent', color: 'var(--ds-text-secondary)', borderColor: 'var(--ds-border)' }}
                >
                  刷新事件流水
                </Button>
              </div>
              {taskEvents.length === 0 ? (
                <div style={{ color: 'var(--ds-text-tertiary)', padding: '16px', backgroundColor: 'var(--ds-canvas-secondary)', borderRadius: '6px', fontSize: '12px', textAlign: 'center' }}>
                  暂无工具调用或规划执行历史事件。在 AI 助手触发任务或工具执行后将在此流式归档。
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                  {taskEvents.map((ev) => (
                    <div
                      key={ev.id}
                      style={{
                        padding: '8px 12px',
                        backgroundColor: surfaceBg,
                        borderRadius: '6px',
                        border: `1px solid ${borderColor}`,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: '4px',
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
                          <span style={{ color: 'var(--ds-text-tertiary)', fontSize: '11px' }}>[{ev.created_at}]</span>
                          <Tag color={ev.success ? 'success' : 'error'} style={{ margin: 0, fontSize: '10.5px' }}>
                            {ev.success ? '✓ 成功' : '✕ 失败/拦截'}
                          </Tag>
                          <Tag color="cyan" style={{ margin: 0, fontSize: '10.5px' }}>
                            {ev.permission_level || 'READ'}
                          </Tag>
                          <span style={{ color: 'var(--ds-accent)', fontWeight: 600, fontSize: '12px' }}>
                            {ev.tool_name}
                          </span>
                        </div>
                        <span style={{ color: 'var(--ds-text-secondary)', fontSize: '11px' }}>
                          耗时: {ev.duration_ms}ms
                        </span>
                      </div>
                      {ev.arguments && (
                        <div style={{ color: 'var(--ds-text-secondary)', fontSize: '11px', fontFamily: 'var(--ds-font-mono)', background: 'var(--ds-canvas-secondary)', padding: '2px 6px', borderRadius: '3px', wordBreak: 'break-all' }}>
                          参数: {ev.arguments}
                        </div>
                      )}
                      {ev.result && (
                        <div style={{ color: 'var(--ds-text-secondary)', fontSize: '11px', whiteSpace: 'pre-wrap', maxHeight: '50px', overflowY: 'auto' }}>
                          结果: {ev.result}
                        </div>
                      )}
                      {ev.error && (
                        <div style={{ color: 'var(--ds-error)', fontSize: '11px' }}>
                          错误: {ev.error}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

        {/* Tab 3: MCP Pipeline */}
        {activeTab === 'mcp' && (
          <div style={{ flex: 1, overflowY: 'auto', padding: '12px' }}>
            <div style={{ marginBottom: '8px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Text style={{ color: 'var(--ds-text-secondary)', fontSize: '12px' }}>
                已配置/已连接的外部服务（{mcpServers.length} 个）
              </Text>
            </div>
            {mcpServers.length === 0 ? (
              <div style={{ color: 'var(--ds-text-tertiary)', textAlign: 'center', padding: '36px 0', fontSize: '12.5px' }}>
                🔌 暂未检测到外部服务。可在「设置 → MCP外部连接服务」中添加。
              </div>
            ) : (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: '8px' }}>
                {mcpServers.map((srv) => (
                  <div
                    key={srv.name}
                    onContextMenu={(event) => {
                      event.preventDefault();
                      event.stopPropagation();
                      setContextMenu({ kind: 'mcp-server', server: srv, x: event.clientX, y: event.clientY });
                    }}
                    style={{
                      padding: '10px 12px',
                      backgroundColor: surfaceBg,
                      borderRadius: '6px',
                      border: `1px solid ${borderColor}`,
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '6px' }}>
                      <span style={{ color: 'var(--ds-text-primary)', fontWeight: 600, fontSize: '13px' }}>
                        {srv.name}
                      </span>
                      <Tag color={srv.status === 'connected' ? 'success' : 'default'} style={{ margin: 0, fontSize: '10.5px' }}>
                        {srv.status === 'connected' ? '🟢 已就绪' : '⚪ 未连接'}
                      </Tag>
                    </div>
                    <div style={{ color: 'var(--ds-text-secondary)', fontSize: '11px', marginBottom: '4px' }}>
                      传输协议: <span style={{ color: 'var(--ds-accent)' }}>{srv.transport_type}</span> · 工具数: {srv.tool_count || srv.tools?.length || 0}
                    </div>
                    {srv.last_error && (
                      <div style={{ color: 'var(--ds-error)', fontSize: '10.5px', marginTop: '4px' }}>
                        异常: {srv.last_error}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Tab 4: Audit Trace */}
        {activeTab === 'audit' && (
          <div style={{ flex: 1, overflowY: 'auto', padding: '12px' }}>
            <div style={{ marginBottom: '10px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div style={{ display: 'flex', gap: '6px' }}>
                <Button
                  size="small"
                  type={auditSubTab === 'tools' ? 'primary' : 'default'}
                  onClick={() => setAuditSubTab('tools')}
                  style={{ fontSize: '11.5px', height: '24px' }}
                >
                  🛠️ 工具与写操作审计 ({taskEvents.length})
                </Button>
                <Button
                  size="small"
                  type={auditSubTab === 'prompts' ? 'primary' : 'default'}
                  onClick={() => setAuditSubTab('prompts')}
                  style={{ fontSize: '11.5px', height: '24px' }}
                >
                  📝 Prompt 注册表审计 ({auditUnreadable ? '—' : auditRecords.length})
                </Button>
              </div>
              <Button
                size="small"
                loading={auditSubTab === 'tools' ? loadingTaskEvents : loadingAudit}
                onClick={() => {
                  if (auditSubTab === 'tools') void fetchTaskEvents();
                  else void loadAuditRecords();
                }}
                style={{ fontSize: '11px', height: '22px', backgroundColor: 'transparent', color: 'var(--ds-text-secondary)', borderColor: 'var(--ds-border)' }}
              >
                刷新数据
              </Button>
            </div>

            {auditSubTab === 'tools' ? (
              taskEvents.length === 0 ? (
                <div style={{ color: 'var(--ds-text-tertiary)', textAlign: 'center', padding: '36px 0', fontSize: '12.5px' }}>
                  🛠️ 暂无工具调用审计记录。
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                  {taskEvents.map((ev) => (
                    <div
                      key={ev.id}
                      style={{
                        padding: '8px 12px',
                        backgroundColor: surfaceBg,
                        borderRadius: '4px',
                        border: `1px solid ${borderColor}`,
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                      }}
                    >
                      <div style={{ display: 'flex', gap: '8px', alignItems: 'center', overflow: 'hidden' }}>
                        <span style={{ color: 'var(--ds-text-tertiary)', fontSize: '11px', flexShrink: 0 }}>[{ev.created_at}]</span>
                        <Tag color={ev.success ? 'success' : 'error'} style={{ margin: 0, fontSize: '10.5px' }}>
                          {ev.success ? '成功' : '失败/拦截'}
                        </Tag>
                        <Tag color="blue" style={{ margin: 0, fontSize: '10.5px' }}>
                          {ev.permission_level || 'READ'}
                        </Tag>
                        <span style={{ color: 'var(--ds-accent)', fontWeight: 600, fontSize: '12px' }}>
                          {ev.tool_name}
                        </span>
                        <span style={{ color: 'var(--ds-text-secondary)', fontSize: '11px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {ev.arguments || ''}
                        </span>
                      </div>
                      <span style={{ color: 'var(--ds-text-tertiary)', fontSize: '11px', flexShrink: 0, marginLeft: '8px' }}>
                        {ev.duration_ms}ms
                      </span>
                    </div>
                  ))}
                </div>
              )
            ) : (
              auditRecords.length === 0 ? (
                <div
                  style={{ color: 'var(--ds-text-tertiary)', textAlign: 'center', padding: '36px 0', fontSize: '12.5px' }}
                  data-testid={auditUnreadable ? 'audit-unreadable' : 'audit-empty'}
                >
                  {auditUnreadable ? CONSOLE_AUDIT_UNREADABLE : CONSOLE_AUDIT_EMPTY}
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                  {auditRecords.map((item, idx) => (
                    <div
                      key={item.id || idx}
                      style={{
                        padding: '8px 12px',
                        backgroundColor: surfaceBg,
                        borderRadius: '4px',
                        border: `1px solid ${borderColor}`,
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                      }}
                    >
                      <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
                        <span style={{ color: 'var(--ds-text-tertiary)', fontSize: '11px' }}>[{item.created_at || item.timestamp || '—'}]</span>
                        <Tag color="blue" style={{ margin: 0, fontSize: '11px' }}>
                          {item.action}
                        </Tag>
                        <span style={{ color: 'var(--ds-text-primary)', fontSize: '12px' }}>
                          {item.detail || item.prompt_id || '—'}
                        </span>
                      </div>
                      <span style={{ color: 'var(--ds-text-secondary)', fontSize: '11px' }}>
                        操作者: {item.actor || item.user || '未记录'}
                      </span>
                    </div>
                  ))}
                </div>
              )
            )}
          </div>
        )}
      </div>
      {contextMenu && createPortal(
        <div
          ref={contextMenuRef}
          className="ctx-menu-container"
          role="menu"
          aria-label={contextMenu.kind === 'tab' ? '控制台标签操作' : '外部服务操作'}
          onContextMenu={(event) => { event.preventDefault(); event.stopPropagation(); }}
          style={{
            position: 'fixed',
            left: Math.max(8, Math.min(contextMenu.x, window.innerWidth - 280)),
            top: Math.max(8, Math.min(contextMenu.y, window.innerHeight - (contextMenu.kind === 'tab' ? 225 : 280))),
            zIndex: DS_Z.topmost,
            width: 264,
            minWidth: 240,
            maxWidth: 320,
            padding: 5,
            background: 'var(--ds-canvas)',
            color: 'var(--ds-text-primary)',
            border: '1px solid var(--ds-border)',
            borderRadius: 8,
            boxShadow: 'var(--ds-shadow-floating)',
          }}
        >
          {contextMenu.kind === 'tab' ? (
            <>
              {activeTab !== contextMenu.tab && (
                <button
                  type="button"
                  role="menuitem"
                  className="ctx-menu-item"
                  onClick={() => { setActiveTab(contextMenu.tab); setContextMenu(null); }}
                >
                  切换到{CONSOLE_TAB_LABELS[contextMenu.tab]}
                </button>
              )}
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                onClick={() => refreshConsoleTab(contextMenu.tab)}
              >
                刷新{CONSOLE_TAB_LABELS[contextMenu.tab]}数据
              </button>
              {contextMenu.tab === 'terminal' && (
                <button
                  type="button"
                  role="menuitem"
                  className="ctx-menu-item"
                  onClick={() => { clearTerminal(); setContextMenu(null); }}
                >
                  清空终端内容
                </button>
              )}
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                onClick={() => void copyContextText(CONSOLE_TAB_LABELS[contextMenu.tab])}
              >
                复制面板名称
              </button>
              <div className="ctx-menu-divider" role="separator" />
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                onClick={() => { setIsOpen(false); setContextMenu(null); }}
              >
                收起控制台
              </button>
            </>
          ) : (
            <>
              <div style={{ padding: '6px 9px 8px', fontWeight: 600, fontSize: 12, overflowWrap: 'anywhere' }}>
                {contextMenu.server.name}
              </div>
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                onClick={() => void copyContextText(contextMenu.server.name)}
              >
                复制服务器名称
              </button>
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                onClick={() => void copyContextText(mcpServerSummary(contextMenu.server))}
              >
                复制连接信息
              </button>
              {(['connecting', 'reconnecting'].includes(getMcpServerState(contextMenu.server))) ? (
                <button type="button" role="menuitem" className="ctx-menu-item" disabled>
                  服务器正在连接，请稍后刷新
                </button>
              ) : (
                <button
                  type="button"
                  role="menuitem"
                  className="ctx-menu-item"
                  disabled={mcpBusyAction === contextMenu.server.name + ':connect' || mcpBusyAction === contextMenu.server.name + ':disconnect'}
                  onClick={() => void runMcpServerAction(
                    getMcpServerState(contextMenu.server) === 'connected' ? 'disconnect' : 'connect',
                    contextMenu.server,
                  )}
                >
                  {getMcpServerState(contextMenu.server) === 'connected' ? '断开连接' : '连接服务器'}
                </button>
              )}
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                disabled={mcpBusyAction === contextMenu.server.name + ':test'}
                onClick={() => void runMcpServerAction('test', contextMenu.server)}
              >
                测试连接
              </button>
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                disabled={mcpBusyAction === contextMenu.server.name + ':refresh-tools'}
                onClick={() => void runMcpServerAction('refresh-tools', contextMenu.server)}
              >
                刷新发现工具
              </button>
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                onClick={() => { setContextMenu(null); void loadMcpServers(); }}
              >
                刷新服务器状态
              </button>
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                disabled={mcpBusyAction === contextMenu.server.name + ':tools'}
                onClick={() => void copyMcpTools(contextMenu.server)}
              >
                复制工具清单
              </button>
              {(contextMenu.server.last_error || contextMenu.server.lastError) && (
                <button
                  type="button"
                  role="menuitem"
                  className="ctx-menu-item"
                  onClick={() => void copyContextText(contextMenu.server.last_error || contextMenu.server.lastError || '')}
                >
                  复制错误详情
                </button>
              )}
              <div className="ctx-menu-divider" role="separator" />
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                onClick={() => {
                  const server = contextMenu.server;
                  setContextMenu(null);
                  navigate('/settings?tab=mcp&server=' + encodeURIComponent(server.name));
                }}
              >
                编辑服务器配置
              </button>
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                onClick={() => {
                  const server = contextMenu.server;
                  setContextMenu(null);
                  prefillAssistantPrompt('请分析以下外部服务的当前连接状态，并根据现有证据给出排查步骤。不要声称已执行连接/断开操作。\n\n' + mcpServerSummary(server));
                }}
              >
                让 AI 分析连接状态
              </button>
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item ctx-menu-item-danger"
                disabled={mcpBusyAction === contextMenu.server.name + ':delete'}
                onClick={() => void runMcpServerAction('delete', contextMenu.server)}
              >
                移除服务器…
              </button>
              <button
                type="button"
                role="menuitem"
                className="ctx-menu-item"
                onClick={() => { setContextMenu(null); navigate('/settings?tab=mcp'); }}
              >
                打开外部服务设置
              </button>
            </>
          )}
        </div>,
        document.body,
      )}
    </div>
  );
};

/** 外层轻量门控：控制台未展开时直接返回 null，不执行 1400 行内部 hooks 与整库订阅 */
export const WorkbenchConsole: React.FC = React.memo(function WorkbenchConsoleGate() {
  const isOpen = useWorkbenchConsoleStore((s) => s.isOpen);
  if (!isOpen) return null;
  return <WorkbenchConsoleInner />;
});

export default WorkbenchConsole;

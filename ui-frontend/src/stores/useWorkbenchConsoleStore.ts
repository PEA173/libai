import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import client from '../api/client';
import { unwrapPayload } from '../api/unwrap';

export type ConsoleTabType = 'terminal' | 'tasks' | 'mcp' | 'audit';

export interface TerminalLine {
  id: string;
  type: 'cmd' | 'stdout' | 'stderr' | 'info' | 'error' | 'success';
  text: string;
  timestamp: string;
}

export interface ActiveProcessItem {
  process_session_id: string;
  command: string;
  started_at: string;
  pid?: number;
  workdir?: string;
}

export interface ToolAuditEventItem {
  id: number | string;
  session_id?: string;
  novel_id?: number;
  tool_name: string;
  arguments?: string;
  result?: string;
  error?: string;
  success: boolean;
  duration_ms: number;
  permission_level?: string;
  created_at: string;
}

interface WorkbenchConsoleState {
  isOpen: boolean;
  height: number;
  activeTab: ConsoleTabType;
  terminalLines: TerminalLine[];
  commandHistory: string[];
  historyIndex: number;
  isRunning: boolean;
  currentProcessSessionId: string | null;
  activeProcesses: ActiveProcessItem[];
  allowTerminal: boolean;
  trustedRoots: string[];
  currentCwd: string;

  taskEvents: ToolAuditEventItem[];
  loadingTaskEvents: boolean;

  // Actions
  setIsOpen: (open: boolean) => void;
  toggleOpen: () => void;
  setHeight: (height: number) => void;
  setActiveTab: (tab: ConsoleTabType) => void;
  appendTerminalLine: (type: TerminalLine['type'], text: string) => void;
  clearTerminal: () => void;
  fetchStatus: () => Promise<void>;
  fetchTaskEvents: () => Promise<void>;
  executeCommand: (command: string) => Promise<void>;
  terminateProcess: (processSessionId?: string) => Promise<boolean>;
  enableTerminal: () => Promise<boolean>;
}

const CONSOLE_MIN_HEIGHT = 160;
const CONSOLE_MAX_HEIGHT = 650;
const CONSOLE_DEFAULT_HEIGHT = 280;

export const clampConsoleHeight = (h: number): number => {
  return Math.min(CONSOLE_MAX_HEIGHT, Math.max(CONSOLE_MIN_HEIGHT, Math.round(h)));
};

let activeTerminalAbortController: AbortController | null = null;

export const useWorkbenchConsoleStore = create<WorkbenchConsoleState>()(
  persist(
    (set, get) => ({
      isOpen: false,
      height: CONSOLE_DEFAULT_HEIGHT,
      activeTab: 'terminal',
      terminalLines: [
        {
          id: 'init-1',
          type: 'info',
          text: '梨最好食工作台底层控制台已就绪。输入命令或在 AI 助手中调用工具执行。快捷键 Ctrl + ` 可快速展开/收起。',
          timestamp: new Date().toLocaleTimeString(),
        },
      ],
      commandHistory: [],
      historyIndex: -1,
      isRunning: false,
      currentProcessSessionId: null,
      activeProcesses: [],
      allowTerminal: true,
      trustedRoots: [],
      currentCwd: '',
      taskEvents: [],
      loadingTaskEvents: false,

      setIsOpen: (open) => set({ isOpen: open }),
      toggleOpen: () => set((s) => ({ isOpen: !s.isOpen })),
      setHeight: (h) => set({ height: clampConsoleHeight(h) }),
      setActiveTab: (tab) => set({ activeTab: tab }),

      appendTerminalLine: (type, text) => {
        const line: TerminalLine = {
          id: `line-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
          type,
          text,
          timestamp: new Date().toLocaleTimeString(),
        };
        set((s) => {
          const nextLines = [...s.terminalLines, line];
          // Keep maximum 1000 lines to preserve performance
          return { terminalLines: nextLines.length > 1000 ? nextLines.slice(-800) : nextLines };
        });
      },

      clearTerminal: () => set({ terminalLines: [] }),

      enableTerminal: async () => {
        try {
          const resp: any = await client.post('/settings/agent-policy', {
            mutation_gate_mode: 'always_ask',
            plan_approval_enforced: true,
            audit_logging_enabled: true,
            allow_terminal: true,
            autonomous_whitelist: [],
          });
          const payload = resp?.data ?? resp;
          if (payload && payload.success !== false) {
            set({ allowTerminal: true });
            get().appendTerminalLine('success', '✓ [权限已生效] 终端执行权限已开启并持久化至系统策略。');
            return true;
          }
        } catch (err: any) {
          get().appendTerminalLine('error', `[开启失败] ${err?.message || '网络异常'}`);
        }
        return false;
      },

      fetchStatus: async () => {
        try {
          const resp: any = await client.get('/terminal/status');
          const payload = resp?.data ?? resp;
          if (payload && payload.success !== false) {
            const rawAllowed =
              payload.allow_terminal ??
              payload.allowTerminal ??
              payload.data?.allow_terminal ??
              payload.data?.allowTerminal;
            const isAllowed = rawAllowed !== undefined ? Boolean(rawAllowed) : true;
            const procs = payload.active_processes || payload.data?.active_processes || [];
            const roots = payload.trusted_roots || payload.data?.trusted_roots || [];
            const cwd = payload.current_cwd || payload.data?.current_cwd || '';
            set({
              allowTerminal: isAllowed,
              activeProcesses: procs,
              trustedRoots: roots,
              currentCwd: cwd,
            });
          }
        } catch {
          // 静默降级
        }
      },

      fetchTaskEvents: async () => {
        set({ loadingTaskEvents: true });
        try {
          const resp: any = await client.get('/settings/audit-logs?limit=50');
          // 拦截器已解一层 ⇒ resp 就是后端信封本身；审计流水直接是 data 那一层的数组
          // （backend/app/api/settings.py:792 返回 {"code":0,"success":true,"data":records}）。
          const list = unwrapPayload<any>(resp);
          if (Array.isArray(list)) {
            set({ taskEvents: list });
          }
        } catch {
          // 静默降级
        } finally {
          set({ loadingTaskEvents: false });
        }
      },

      executeCommand: async (command: string) => {
        const trimmed = command.trim();
        if (!trimmed) return;

        // 若前一个命令尚未终止，先中止前一个前端连接
        if (activeTerminalAbortController) {
          activeTerminalAbortController.abort();
          activeTerminalAbortController = null;
        }

        const processSessionId = `proc_ui_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
        get().appendTerminalLine('cmd', `$ ${trimmed}`);

        // Update command history & running state
        set((s) => {
          const filtered = s.commandHistory.filter((c) => c !== trimmed);
          return {
            commandHistory: [...filtered, trimmed],
            historyIndex: -1,
            isRunning: true,
            currentProcessSessionId: processSessionId,
          };
        });

        const abortCtrl = new AbortController();
        activeTerminalAbortController = abortCtrl;

        const token = typeof window !== 'undefined' && typeof localStorage !== 'undefined' ? localStorage.getItem('token') : null;
        const headers: Record<string, string> = {
          'Content-Type': 'application/json',
        };
        if (token) {
          headers['Authorization'] = `Bearer ${token}`;
        }

        try {
          // 真实接入 SSE 流式传输接口，逐 chunk 实时呈现标准输出与标准错误
          const resp = await fetch('/api/terminal/stream-execute', {
            method: 'POST',
            headers,
            body: JSON.stringify({
              command: trimmed,
              process_session_id: processSessionId,
              timeout: 60,
              actor: 'user',
            }),
            signal: abortCtrl.signal,
          });

          if (!resp.ok) {
            const errBody = await resp.text().catch(() => `HTTP ${resp.status}`);
            get().appendTerminalLine('error', `[终端请求失败 HTTP ${resp.status}] ${errBody}`);
            return;
          }

          if (!resp.body) {
            get().appendTerminalLine('error', '[终端执行异常] 服务端未返回响应体流');
            return;
          }

          const reader = resp.body.getReader();
          const decoder = new TextDecoder('utf-8');
          let buffer = '';

          while (true) {
            const { done, value } = await reader.read();
            if (done) break;

            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split('\n');
            buffer = lines.pop() || '';

            for (const line of lines) {
              const lineTrimmed = line.trim();
              if (!lineTrimmed.startsWith('data: ')) continue;
              const jsonStr = lineTrimmed.slice(6).trim();
              if (!jsonStr) continue;

              try {
                const event = JSON.parse(jsonStr);
                if (event.type === 'chunk') {
                  const streamType = event.stream === 'stderr' ? 'stderr' : 'stdout';
                  if (event.text) {
                    get().appendTerminalLine(streamType, event.text);
                  }
                } else if (event.type === 'end') {
                  const res = event.result || {};
                  if (res.current_cwd) {
                    set({ currentCwd: res.current_cwd });
                  }
                  if (res.blocked) {
                    get().appendTerminalLine('error', res.stderr || res.direct_response || '安全拦截：该命令被策略阻止执行');
                  } else if (res.is_cd) {
                    // cd 指令的结果已在 chunk 中打印完成，无需重复输出成功退出码
                  } else if (res.success) {
                    get().appendTerminalLine(
                      'success',
                      `[命令执行成功] 退出码: ${res.returncode ?? 0} (耗时: ${res.duration_ms ?? 0}ms)`
                    );
                  } else {
                    get().appendTerminalLine(
                      'error',
                      `[命令执行中断或失败] 退出码: ${res.returncode ?? -1} ${res.error ? '(' + res.error + ')' : ''}`
                    );
                  }
                } else if (event.type === 'cancelled') {
                  get().appendTerminalLine('info', `[已终止] ${event.msg || '客户端已断开并终止子进程'}`);
                } else if (event.type === 'error') {
                  get().appendTerminalLine('error', `[流式错误] ${event.error || '执行异常'}`);
                }
              } catch (parseErr: any) {
                // 非合法 JSON 时回显原始内容
                get().appendTerminalLine('stdout', jsonStr);
              }
            }
          }
        } catch (err: any) {
          if (err.name === 'AbortError') {
            get().appendTerminalLine('info', `[用户中断] 命令执行已主动取消。`);
          } else {
            const errMsg = err?.message || '网络或接口调用异常';
            get().appendTerminalLine('error', `[执行请求异常] ${errMsg}`);
          }
        } finally {
          if (activeTerminalAbortController === abortCtrl) {
            activeTerminalAbortController = null;
          }
          set({ isRunning: false, currentProcessSessionId: null });
          void get().fetchStatus();
          void get().fetchTaskEvents();
        }
      },

      terminateProcess: async (processSessionId?: string) => {
        const targetId = processSessionId || get().currentProcessSessionId;
        if (!targetId) return false;

        // 1. 中止前端 HTTP 流
        if (activeTerminalAbortController) {
          activeTerminalAbortController.abort();
          activeTerminalAbortController = null;
        }

        get().appendTerminalLine('info', `[发送中断信号 SIGINT] 正在终止进程 ${targetId}...`);
        try {
          const resp: any = await client.post('/terminal/terminate', {
            process_session_id: targetId,
          });
          const payload = resp?.data ?? resp;
          if (payload && payload.success) {
            get().appendTerminalLine('success', `[已终止] 进程 ${targetId} 已成功终止并释放。`);
            set({ isRunning: false, currentProcessSessionId: null });
            void get().fetchStatus();
            void get().fetchTaskEvents();
            return true;
          } else {
            get().appendTerminalLine('error', `[终止失败] ${payload?.msg || payload?.error || '未找到目标进程'}`);
            set({ isRunning: false, currentProcessSessionId: null });
            return false;
          }
        } catch (err: any) {
          get().appendTerminalLine('error', `[终止请求异常] ${err?.message || '请求失败'}`);
          set({ isRunning: false, currentProcessSessionId: null });
          return false;
        }
      },
    }),
    {
      name: 'workbench-console-preference',
      partialize: (s) => ({
        isOpen: s.isOpen,
        height: s.height,
        activeTab: s.activeTab,
      }),
    }
  )
);

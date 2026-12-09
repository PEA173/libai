/**
 * Agent 感觉-运动随动总线（Agent Sync Hook）
 *
 * V15.0 升级：
 * - 集成 CommandDispatcher：处理 6 种新增下行命令（page_query/page_action/registry_query/text_insert/form_fill/batch_action）
 * - 暴露 wsSend 给 CommandDispatcher，实现命令结果回传
 * - 通过 CustomEvent 分发 Agent 操作到页面组件
 *
 * V12.0 保留：
 * - 心流保护锁（Focus Lock）：30 秒内有键盘输入时，阻断 AGI 强行切页指令
 * - 感觉同步保序（Sequence ID）：自增序列号解决 WebSocket 竞态乱序
 *
 * 双向系统总线：
 * - 感觉系统（上行）：路由变化/小说切换 → WebSocket → 后端 Agent 内核
 * - 运动系统（下行）：Agent 决策 → WebSocket → 前端路由跳转/UI 控制/Agent 操作
 *
 * 使用方式：在 MainLayout.tsx 顶层调用 useAgentSync()
 */
import { useEffect, useRef, useCallback } from 'react';
import { subscribeAnyKey } from './useKeyboardShortcuts';
import { useLocation, useNavigate } from 'react-router-dom';
import { useNovelStore, type TrustDialogDiff } from '../stores/useNovelStore';
import { useUIStore } from '../stores/useUIStore';
import { useGlobalAIStore } from '../stores/useGlobalAIStore';
import { useLocalTaskEngine } from '../stores/useLocalTaskEngine';
import { message } from 'antd';
import { agentCommandDispatcher } from '../services/agentCommandDispatcher';
import { pageCapabilityRegistry } from '../services/pageCapabilityRegistry';
import { useFlowStore } from '../stores/useFlowStore';
import { webviewAgentBridge } from '@/components/browser/webviewAgentBridge';

// WebSocket 重连间隔
const RECONNECT_INTERVAL = 5000;
// 心跳间隔
const HEARTBEAT_INTERVAL = 30000;
// V12.0: 心流保护锁阈值（30 秒内有键盘输入则判定为心流状态）
const FOCUS_LOCK_THRESHOLD_MS = 30000;

// V12.0: 全局自增序列号，解决 WebSocket 感觉载荷乱序竞态
let sensorySequence = 0;
// V12.0: 全局键盘输入时间戳，用于心流保护锁
let lastInputTimestamp = 0;

// V17: 模块级 WebSocket 引用，供跨组件发送消息
let _sharedWs: WebSocket | null = null;

/** V17: 发送 TrustDialog 审批响应到后端 */
export function sendTrustDialogResponse(
  dialogId: string,
  action: 'accept' | 'reject' | 'partial',
  userNote: string = '',
  appliedHunks?: number[]
) {
  if (_sharedWs?.readyState === WebSocket.OPEN) {
    _sharedWs.send(JSON.stringify({
      event: 'trust_dialog_response',
      data: {
        dialog_id: dialogId,
        action,
        user_note: userNote,
        applied_hunks: appliedHunks ?? null,
      },
    }));
  } else {
    console.warn('[AgentSync] WebSocket 未连接，无法发送 trust_dialog_response');
  }
}

// V12.0: 监听任何键盘敲击，标记创作者处于心流状态。
// T-473：不再自己挂 window.addEventListener('keydown')——全仓只留一处（快捷键注册表的
// 单例监听），这里改订阅它的「任何按键」通道。心流计时的语义不变：任何键都算活动。
if (typeof window !== 'undefined') {
  subscribeAnyKey(() => {
    lastInputTimestamp = Date.now();
  });
}

export interface AgentNotification {
  type: string;
  title: string;
  message: string;
  priority: number;
  data: Record<string, any>;
  timestamp: number;
}

/** V15.0: 扩展后的 Agent 命令接口（兼容 V12.0 四种 + 新增六种） */
export interface AgentCommand {
  action: string;
  path?: string;
  component?: string;
  command?: string;
  data?: Record<string, any>;
  // V15.0 新增字段
  commandId?: string;
  targetPage?: string;
  queryType?: string;
  fields?: string[];
  capabilityId?: string;
  goal?: string;
  actions?: any[];
}

export function useAgentSync() {
  const location = useLocation();
  const navigate = useNavigate();
  const currentNovel = useNovelStore((state) => state.currentNovel);
  const openDrawer = useUIStore((state) => state.openDrawer);
  const closeDrawer = useUIStore((state) => state.closeDrawer);
  const toggleSettingsModal = useUIStore((state) => state.toggleSettingsModal);
  const setImmersiveMode = useUIStore((state) => state.setImmersiveMode);

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const heartbeatTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // V15.0: WebSocket 发送函数引用（供 CommandDispatcher 回传结果）
  const wsSendRef = useRef<((data: string) => void) | null>(null);

  // V15.0 Phase 4: 注册表变更监听取消订阅函数
  const registryUnsubRef = useRef<(() => void) | null>(null);

  // ============================================================
  // V15.0: 新增下行命令处理（委托给 CommandDispatcher）
  // ============================================================
  const V15_ACTIONS = new Set([
    'page_query',
    'page_action',
    'registry_query',
    'text_insert',
    'form_fill',
    'batch_action',
    'ui_plan',
    'ui_inspect',
    'ui_visual_navigate',
    'ui_click',
    'ui_type',
    'ui_finish',
    'webview_open_url',
    'webview_list_tabs',
    'webview_read_page',
    'webview_snapshot',
    'webview_observe',
    'webview_interact',
    'webview_extract',
    'webview_screenshot',
  ]);

  // ============================================================
  // 运动系统：处理来自 Agent 内核的控制指令
  // ============================================================
  const handleAgentCommand = useCallback(
    (cmd: AgentCommand) => {
      // V15.0: 新增命令委托给 CommandDispatcher
      if (V15_ACTIONS.has(cmd.action)) {
        agentCommandDispatcher.dispatch(cmd as any);
        return;
      }

      switch (cmd.action) {
        case 'ui_navigate': {
          // V12.0 心流保护锁：30 秒内有键盘输入时，阻断 AGI 强行切页指令
          const timeSinceLastInput = Date.now() - lastInputTimestamp;
          const isUserInFocus = timeSinceLastInput < FOCUS_LOCK_THRESHOLD_MS;

          if (isUserInFocus) {
            // 创作者正在心流写作，降级为抽屉通知，而非强行切页
            console.warn(
              `[AgentSync] V12.0 心流保护锁触发，阻断 ui_navigate(${cmd.path})，` +
              `上次键盘输入距今 ${timeSinceLastInput}ms < ${FOCUS_LOCK_THRESHOLD_MS}ms`
            );
            useGlobalAIStore.getState().addNotification({
              type: 'info',
              title: 'AGI 路由建议被心流保护锁拦截',
              message: `助手建议跳转到 ${cmd.path}，但检测到你正在专注创作，已静默拦截。`,
            });
          } else {
            if (cmd.path) {
              navigate(cmd.path);
            }
          }
          break;
        }

        case 'ui_control':
          if (cmd.component && cmd.command) {
            switch (cmd.component) {
              case 'drawer':
                if (cmd.command === 'open' && cmd.data?.type) {
                  openDrawer(cmd.data.type, cmd.data?.data || {});
                } else if (cmd.command === 'close') {
                  closeDrawer();
                }
                break;
              case 'settings':
                toggleSettingsModal(cmd.command === 'open');
                break;
              case 'immersive':
                setImmersiveMode(cmd.command === 'enable');
                break;
              default:
                console.warn('[AgentSync] 未知 UI 组件:', cmd.component);
            }
          }
          break;

        case 'notification':
          break;

        case 'assist_intention':
          // 从 Agent 内核接收执行意图（写作质量异常报警触发）
          if (cmd.data) {
            const { active_intention } = cmd.data;
            if (active_intention) {
              useGlobalAIStore.getState().setActiveIntention(active_intention);
            }
          }
          break;

        case 'trust_dialog': {
          // V17: 后端下发 TrustDialog 审批请求（包含 Diff）
          if (cmd.data?.dialog_id && cmd.data?.diff) {
            const { dialog_id, diff } = cmd.data;
            useNovelStore.getState().openTrustDialog(dialog_id, diff as TrustDialogDiff);
          }
          break;
        }

        case 'entity_extraction_done': {
          // V22.8: 后台全书实体提取完成（已经审批落库）→ 刷新轨迹列表 + 零 Token 重算
          const d = cmd.data || {};
          message.success(
            `全书实体提取完成：角色 +${d.inserted_characters ?? 0}/补${d.updated_characters ?? 0}，` +
            `道具 +${d.inserted_items ?? 0}/更新${d.updated_items ?? 0}`,
            6
          );
          if (d.novel_id != null) {
            void useNovelStore.getState().fetchItemTrajectories(String(d.novel_id));
          }
          void useLocalTaskEngine.getState().computeProposals(true);
          break;
        }

        case 'entity_extraction_failed': {
          // V22.8: 后台提取失败/未采纳（数据库未做任何修改）
          message.warning(cmd.data?.reason || '全书实体提取未完成，数据库未做任何修改', 6);
          break;
        }

        case 'a2ui': {
          // V17/P3-1: A2UI 命令 — Agent 驱动前端 UI（纯视觉反馈）
          if (cmd.data?.a2ui_type) {
            const {
              a2ui_type,
              node_ids,
              panel_name,
              view_path,
              color,
              duration_ms,
              notification_type,
              notification_message,
              target_url,
              browser_session_id,
            } = cmd.data;

            switch (a2ui_type) {
              case 'highlight_nodes':
                window.dispatchEvent(
                  new CustomEvent('agent-a2ui', {
                    detail: {
                      type: 'highlight',
                      nodeIds: Array.isArray(node_ids) ? node_ids : [],
                      color: color || 'var(--ds-error)',
                      duration: typeof duration_ms === 'number' ? duration_ms : 3000,
                    },
                  })
                );
                break;
              case 'draw_connection':
                window.dispatchEvent(
                  new CustomEvent('agent-a2ui', {
                    detail: {
                      type: 'connection',
                      nodeIds: Array.isArray(node_ids) ? node_ids : [],
                      color: color || 'var(--ds-error)',
                    },
                  })
                );
                break;
              case 'expand_panel':
                // 通过全局 store 展开 HUD 面板（实际方法名为 toggleHudPanel）
                if (panel_name === 'priority_task') {
                  useGlobalAIStore.getState().toggleHudPanel(true);
                }
                window.dispatchEvent(
                  new CustomEvent('agent-a2ui', {
                    detail: { type: 'expand_panel', panel: panel_name || '' },
                  })
                );
                break;
              case 'navigate_view':
                if (view_path) {
                  window.dispatchEvent(
                    new CustomEvent('agent-a2ui', {
                      detail: {
                      type: 'navigate',
                      path: view_path,
                      target_url: typeof target_url === 'string' ? target_url : '',
                      browser_session_id: typeof browser_session_id === 'string' ? browser_session_id : '',
                    },
                    })
                  );
                }
                break;
              case 'show_notification':
                // 通知通过 antd App.useApp() 在监听方处理
                window.dispatchEvent(
                  new CustomEvent('agent-a2ui', {
                    detail: {
                      type: 'notification',
                      notificationType: notification_type || 'info',
                      message: notification_message || '',
                    },
                  })
                );
                break;
              case 'confirm_delete_novels':
                window.dispatchEvent(
                  new CustomEvent('agent-confirm-delete-novels', {
                    detail: {
                      novels: Array.isArray(cmd.data.novels) ? cmd.data.novels : [],
                      message: cmd.data.message || '',
                    },
                  })
                );
                break;
              default:
                console.warn('[AgentSync] 未知 A2UI 子类型:', a2ui_type);
            }
          }
          break;
        }

        default:
          break;
      }
    },
    [navigate, openDrawer, closeDrawer, toggleSettingsModal, setImmersiveMode]
  );

  // ============================================================
  // WebSocket 连接管理
  // ============================================================
  const connectWebSocket = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) return;

    /* 走**同源**而不是拼绝对地址。
     * 原来这里硬编码 `:8001`，于是：
     *   - 开发期：绕开 vite 的 ws 代理，直连一个可能根本没在监听的端口，
     *     控制台刷 "WebSocket connection to 'ws://localhost:8001/ws/notifications' failed"，
     *     主动对话/通知通道静默失效（2026-10-04 实测）。
     *   - 打包后：location.host 是真实站点，8001 更是无从谈起。
     * 用 location.host 时开发期由 vite 代理转发、打包后直连同源，两边都对。
     * （内置浏览器的屏幕流同理由，见 api/webBrowser.ts 的 browserStreamUrl） */
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}/ws/notifications`;

    try {
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;
      // V17: 同步到模块级共享引用，供 sendTrustDialogResponse 使用
      _sharedWs = ws;

      // V15.0: 暴露 wsSend 给 CommandDispatcher
      wsSendRef.current = (data: string) => {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(data);
        }
      };

      ws.onopen = () => {
        console.warn('[AgentSync] WebSocket 已连接');

        // V15.0: 初始化 CommandDispatcher
        agentCommandDispatcher.initialize({
          wsSend: (data: string) => {
            if (ws.readyState === WebSocket.OPEN) {
              ws.send(data);
            }
          },
          confirmHandler: async (title: string, content: string): Promise<boolean> => {
            // 通过自定义事件弹出确认框，由 UI 层处理
            return new Promise<boolean>((resolve) => {
              const handler = (e: Event) => {
                const ce = e as CustomEvent;
                window.removeEventListener('agent-confirm-response', handler);
                resolve(ce.detail?.confirmed ?? false);
              };
              window.addEventListener('agent-confirm-response', handler);
              window.dispatchEvent(
                new CustomEvent('agent-confirm-request', {
                  detail: { title, content },
                })
              );
              // 30 秒超时自动拒绝
              setTimeout(() => {
                window.removeEventListener('agent-confirm-response', handler);
                resolve(false);
              }, 30000);
            });
          },
        });

        sendSensoryData();

        // V15.0 Phase 4: 连接成功后立即上报注册表快照，让 Agent 感知前端能力
        const sendRegistrySnapshot = () => {
          if (ws.readyState !== WebSocket.OPEN) return;
          const registryData = pageCapabilityRegistry.toJSON();
          if (registryData.length > 0) {
            ws.send(JSON.stringify({
              event: 'registry_data',
              data: { pages: registryData, sequence_id: ++sensorySequence },
            }));
          }
        };
        // 延迟 2 秒上报（等待所有页面组件完成 usePageCapability 注册）
        setTimeout(sendRegistrySnapshot, 2000);

        // 注册表变更监听：页面挂载/卸载时自动重新上报
        if (registryUnsubRef.current) registryUnsubRef.current();
        registryUnsubRef.current = pageCapabilityRegistry.subscribe(() => {
          setTimeout(sendRegistrySnapshot, 500);
        });

        if (heartbeatTimerRef.current) clearInterval(heartbeatTimerRef.current);
        heartbeatTimerRef.current = setInterval(() => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send('ping');
            // 每次心跳也上报注册表快照（保持后端缓存新鲜度）
            sendRegistrySnapshot();
          }
        }, HEARTBEAT_INTERVAL);
      };

      ws.onmessage = (event) => {
        try {
          const payload = JSON.parse(event.data);

          if (payload.action) {
            handleAgentCommand(payload as AgentCommand);
          } else if (payload.type) {
            if (payload.type === 'proactive_chat' && payload.message) {
              useGlobalAIStore.getState().setProactiveMessage(payload.message);
            }

            window.dispatchEvent(
              new CustomEvent('agent-notification', { detail: payload })
            );
          }
        } catch (err) {
          // 非 JSON 消息（如 pong）忽略
        }
      };

      ws.onclose = () => {
        console.warn('[AgentSync] WebSocket 已断开，准备重连...');
        wsRef.current = null;
        wsSendRef.current = null;
        // V17: 清理模块级共享引用
        _sharedWs = null;
        if (registryUnsubRef.current) {
          registryUnsubRef.current();
          registryUnsubRef.current = null;
        }
        if (heartbeatTimerRef.current) {
          clearInterval(heartbeatTimerRef.current);
          heartbeatTimerRef.current = null;
        }
        if (!reconnectTimerRef.current) {
          reconnectTimerRef.current = setTimeout(() => {
            reconnectTimerRef.current = null;
            connectWebSocket();
          }, RECONNECT_INTERVAL);
        }
      };

      ws.onerror = (err) => {
        console.error('[AgentSync] WebSocket 错误:', err);
      };
    } catch (err) {
      console.error('[AgentSync] WebSocket 连接失败:', err);
    }
  }, []);

  // ============================================================
  // 感觉系统：向 Agent 内核发送当前页面状态
  // ============================================================
  const sendSensoryData = useCallback(() => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;

    // P2-A: 从全局 flow store 读取心流数据
    const flowState = useFlowStore.getState();

    const sensoryPayload = {
      event: 'user_sensory_sync',
      data: {
        active_page: location.pathname,
        active_novel_id: currentNovel?.id || null,
        timestamp: Date.now(),
        sequence_id: ++sensorySequence,
        flow_index: flowState.flowIndex,
        blocker_index: flowState.blockerIndex,
        typing_speed: flowState.typingSpeed,
        pause_duration: flowState.pauseDuration,
        // 只报桌面桥是否可用与标签元数据，不传 URL、正文、Cookie 或截图。
        webview_bridge: webviewAgentBridge.status(),
      },
    };
    ws.send(JSON.stringify(sensoryPayload));
  }, [location.pathname, currentNovel]);

  // ============================================================
  // 生命周期：路由变化/小说切换时发送感觉数据
  // ============================================================
  useEffect(() => {
    sendSensoryData();
  }, [location.pathname, currentNovel?.id, sendSensoryData]);

  // P2-A: 心流数据需要周期性上报（10 秒间隔）
  useEffect(() => {
    const interval = setInterval(() => {
      sendSensoryData();
    }, 10000);
    return () => clearInterval(interval);
  }, [sendSensoryData]);

  // ============================================================
  // V15.1 Phase 5: 监听 stateFields 变化并上报后端
  // 当 usePageCapability 检测到 stateFields 值变化时，
  // 通过 CustomEvent 触发此监听，将最新字段数据经 WebSocket 上报
  // ============================================================
  useEffect(() => {
    const handler = (e: Event) => {
      const ce = e as CustomEvent;
      const { fields, routePattern: eventRoute } = ce.detail || {};
      if (!fields || !Array.isArray(fields)) return;

      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(
          JSON.stringify({
            event: 'page_state',
            data: {
              fields,
              currentPage: eventRoute || location.pathname,
              sequence_id: ++sensorySequence,
            },
          })
        );
      }
    };
    window.addEventListener(
      'agent-state-fields-update',
      handler as EventListener
    );
    return () =>
      window.removeEventListener(
        'agent-state-fields-update',
        handler as EventListener
      );
  }, [location.pathname]);

  // ============================================================
  // 生命周期：组件挂载时建立 WebSocket 连接
  // ============================================================
  useEffect(() => {
    connectWebSocket();

    return () => {
      if (registryUnsubRef.current) {
        registryUnsubRef.current();
        registryUnsubRef.current = null;
      }
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
        // V17: 清理模块级共享引用
        _sharedWs = null;
      }
      if (reconnectTimerRef.current) {
        clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = null;
      }
      if (heartbeatTimerRef.current) {
        clearInterval(heartbeatTimerRef.current);
        heartbeatTimerRef.current = null;
      }
    };
  }, [connectWebSocket]);

  return {
    wsRef,
    sendSensoryData,
  };
}

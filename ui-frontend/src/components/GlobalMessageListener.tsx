/**
 * 全局消息监听器
 *
 * 在 <App> 上下文内订阅 messageBus 事件，
 * 使用 App.useApp() 获取的 message 实例展示通知。
 *
 * 解决 api/client.ts 拦截器在 React 渲染树外无法使用 App.useApp() 的问题。
 * 此组件必须渲染在 <AntdApp> 内部。
 */
import { App } from 'antd';
import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { messageBus } from '../utils/messageBus';
import { useEditorTabsStore } from '../stores/useEditorTabsStore';
import { dispatchBrowserNavigate } from './browser/browserEvents';
import { registerWebviewBridgeNavigate } from './browser/webviewAgentBridge';

function GlobalMessageListener() {
  const { message, notification } = App.useApp();
  const navigate = useNavigate();

  useEffect(() => {
    registerWebviewBridgeNavigate((path) => navigate(path));
    return () => registerWebviewBridgeNavigate(null);
  }, [navigate]);

  useEffect(() => {
    const unsubscribe = messageBus.subscribe((event) => {
      // 特殊指令：销毁消息
      if (event.content === '__destroy__') {
        if (event.key) {
          message.destroy(event.key);
        } else {
          message.destroy();
        }
        return;
      }
      // 正常消息展示
      const config: {
        content: string;
        key?: string;
        duration?: number;
      } = { content: event.content };
      if (event.key) config.key = event.key;
      if (event.duration !== undefined) config.duration = event.duration;
      message[event.type](config);
    });

    // A2UI Agent-to-UI 随动监听（自然语言操作软件真实闭环）
    const handleA2UI = (e: Event) => {
      try {
        const customEvent = e as CustomEvent;
        const detail = customEvent?.detail;
        if (!detail || typeof detail !== 'object') return;

        const navigatePath = detail.type === 'navigate'
          ? detail.path
          : detail.a2ui_type === 'navigate_view' ? detail.view_path : '';
        if ((detail.type === 'navigate' || detail.a2ui_type === 'navigate_view')
          && typeof navigatePath === 'string' && navigatePath.trim().startsWith('/')) {
          const targetPath = navigatePath.trim();
          const pathSid = targetPath.startsWith('/browser/')
            ? targetPath.replace('/browser/', '').split('?')[0]
            : '';
          const sid = typeof detail.browser_session_id === 'string' && detail.browser_session_id
            ? detail.browser_session_id
            : pathSid;
          if (targetPath.startsWith('/browser/')) {
            if (sid) {
              useEditorTabsStore.getState().openTab({
                // BrowserTab / WorkbenchToolbar 的既有 key 就是裸 tabId，不能再加 browser: 前缀。
                key: sid,
                kind: 'browser',
                id: sid,
                path: targetPath,
                title: detail.title || '内置浏览器',
              });
            }
          }
          navigate(targetPath);
          // 已挂载的同 ID 标签不会因 query 变化而重新拿 initialUrl；显式发导航事件。
          if (sid && typeof detail.target_url === 'string' && /^https?:\/\//i.test(detail.target_url)) {
            dispatchBrowserNavigate(sid, detail.target_url);
          }
        } else if (detail.type === 'notification' && typeof detail.message === 'string' && detail.message.trim()) {
          const nType = (detail.notificationType || 'info') as 'info' | 'success' | 'warning' | 'error';
          if (typeof message[nType] === 'function') {
            message[nType](detail.message);
          } else {
            message.info(detail.message);
          }
        }
      } catch (err) {
        console.warn('[GlobalMessageListener] 处理 A2UI 事件异常:', err);
      }
    };

    window.addEventListener('agent-a2ui', handleA2UI);

    return () => {
      unsubscribe();
      window.removeEventListener('agent-a2ui', handleA2UI);
    };
  }, [message, notification, navigate]);

  return null;
}

export default GlobalMessageListener;

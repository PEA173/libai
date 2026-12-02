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

function GlobalMessageListener() {
  const { message, notification } = App.useApp();
  const navigate = useNavigate();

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

        if (detail.type === 'navigate' && typeof detail.path === 'string' && detail.path.trim().startsWith('/')) {
          const targetPath = detail.path.trim();
          if (targetPath.startsWith('/browser/')) {
            const sid = targetPath.replace('/browser/', '').split('?')[0];
            if (sid) {
              useEditorTabsStore.getState().openTab({
                key: `browser:${sid}`,
                kind: 'browser',
                id: sid,
                path: targetPath,
                title: detail.title || '内置浏览器',
              });
            }
          }
          navigate(targetPath);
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

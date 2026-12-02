/**
 * 全局消息事件总线
 *
 * 解决 antd v6 静态 message 在 React 渲染树外使用时的 context 警告。
 * api/client.ts 拦截器等非 React 模块通过 messageBus 发布事件，
 * GlobalMessageListener 组件在 <App> 上下文内订阅并使用 App.useApp() 展示。
 */

type MessageType = 'success' | 'error' | 'warning' | 'info';

interface MessageEvent {
  type: MessageType;
  content: string;
  key?: string;
  duration?: number;
}

type Listener = (event: MessageEvent) => void;

class MessageBus {
  private listeners: Set<Listener> = new Set();

  /** 订阅消息事件，返回取消订阅函数 */
  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  /** 发布消息事件 */
  emit(event: MessageEvent): void {
    this.listeners.forEach((listener) => {
      try {
        listener(event);
      } catch (e) {
        console.error('[MessageBus] listener error:', e);
      }
    });
  }

  /** 销毁指定 key 的消息（或全部） */
  destroy(key?: string): void {
    this.emit({ type: 'info', content: '__destroy__', key });
  }

  // ===== 便捷方法 =====
  error(content: string, key?: string, duration?: number): void {
    this.emit({ type: 'error', content, key, duration });
  }

  warning(content: string, key?: string, duration?: number): void {
    this.emit({ type: 'warning', content, key, duration });
  }

  success(content: string, key?: string, duration?: number): void {
    this.emit({ type: 'success', content, key, duration });
  }

  info(content: string, key?: string, duration?: number): void {
    this.emit({ type: 'info', content, key, duration });
  }
}

export const messageBus = new MessageBus();
export type { MessageEvent, MessageType };

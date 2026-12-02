/**
 * V15.0 Agent 前端操作总线 — 页面能力注册 Hook
 *
 * 对标 Agent 全功能打通方案 §三 3.2：注册机制
 *
 * 使用方式：
 * 每个页面组件在顶层调用 usePageCapability()，声明该页面的能力和状态字段。
 * 挂载时自动注册到全局注册表，卸载时自动注销。
 *
 * 示例：
 * ```tsx
 * function ChapterEditor() {
 *   usePageCapability(
 *     '/chapters/:id',
 *     'ChapterEditor',
 *     'editor',
 *     [
 *       { id: 'editor.get_content', description: '获取编辑器全文', type: 'query', permission: 'auto' },
 *       { id: 'editor.insert_text', description: '向编辑器插入文本', type: 'mutation', permission: 'confirm' },
 *     ],
 *     () => [
 *       { name: 'currentChapter.title', type: 'string', description: '当前章节标题', value: chapter?.title || '' },
 *       { name: 'currentChapter.wordCount', type: 'number', description: '当前字数', value: wordCount },
 *     ]
 *   );
 *   // ... 组件渲染
 * }
 * ```
 */

import { useEffect, useRef } from 'react';
import type { PageCapability, PageStateField, PageModule } from '../types/agentCapabilities';
import { pageCapabilityRegistry } from '../services/pageCapabilityRegistry';

export function usePageCapability(
  routePattern: string,
  pageName: string,
  module: PageModule,
  capabilities: PageCapability[],
  stateFieldsGetter: () => PageStateField[],
) {
  // 使用 ref 保存最新的 stateFields getter，避免闭包过期
  const stateFieldsRef = useRef(stateFieldsGetter);
  stateFieldsRef.current = stateFieldsGetter;

  // 使用 ref 保存 capabilities，支持动态更新
  const capabilitiesRef = useRef(capabilities);
  capabilitiesRef.current = capabilities;

  useEffect(() => {
    // 挂载时注册
    try {
      pageCapabilityRegistry.register({
        routePattern,
        pageName,
        module,
        capabilities: capabilitiesRef.current,
        stateFields: stateFieldsRef.current(),
        mounted: true,
      });
    } catch (err) {
      console.error(
        `[usePageCapability] 注册失败: ${pageName} (${routePattern})`,
        err
      );
    }

    // 卸载时注销
    return () => {
      try {
        pageCapabilityRegistry.unregister(routePattern);
      } catch (err) {
        console.error(
          `[usePageCapability] 注销失败: ${pageName} (${routePattern})`,
          err
        );
      }
    };
  }, [routePattern, pageName, module]);

  // ============================================================
  // V15.1 热更新：检测 stateFields 变化并通知后端
  // 每 2 秒轮询 stateFieldsGetter，通过浅比较检测值变化，
  // 变化时通过 CustomEvent 通知 useAgentSync 上报后端
  // ============================================================
  useEffect(() => {
    let lastSnapshot = '';
    // 防抖定时器：变化检测后延迟 500ms 再发出事件，避免高频更新
    let debounceTimer: ReturnType<typeof setTimeout> | null = null;

    const checkInterval = setInterval(() => {
      try {
        const fields = stateFieldsRef.current();
        const snapshot = JSON.stringify(fields.map((f) => f.value));
        if (snapshot !== lastSnapshot) {
          lastSnapshot = snapshot;

          // 防抖：清除上一次的定时器，延迟 500ms 发出
          if (debounceTimer) clearTimeout(debounceTimer);
          debounceTimer = setTimeout(() => {
            window.dispatchEvent(
              new CustomEvent('agent-state-fields-update', {
                detail: { routePattern, pageName, fields },
              })
            );
          }, 500);
        }
      } catch (err) {
        console.error(`[usePageCapability] 热更新检测失败: ${pageName}`, err);
      }
    }, 2000);

    return () => {
      clearInterval(checkInterval);
      if (debounceTimer) clearTimeout(debounceTimer);
    };
  }, [routePattern, pageName]);

  // 提供手动刷新状态快照的方法
  const refreshStateFields = () => {
    try {
      pageCapabilityRegistry.updateStateFields(routePattern, stateFieldsRef.current());
    } catch (err) {
      console.error(`[usePageCapability] 状态刷新失败: ${pageName}`, err);
    }
  };

  return { refreshStateFields };
}

import { useCallback, useState } from 'react';

/**
 * 「思考强度」说明区的展开状态（T-366）。
 *
 * 用户要求：那段解释默认收起、状态要记住。存储键与取值集中在这里，
 * 组件只调用本模块，测试也断言同一个键名（不各写一份字符串）。
 *
 * 纪律：
 * · 只存一个布尔值，不存文案、不存模型 —— 换模型/换面板共用同一份用户偏好；
 * · 读写都会失败（隐私模式、存储被禁用、配额满）：失败就当"收起"，绝不拦住界面。
 */

/** localStorage 键名（用户要求：ai_effort_explain_expanded） */
export const EFFORT_EXPLAIN_STORAGE_KEY = 'ai_effort_explain_expanded';

/** 读上次的展开状态；没有记录或读不到 = 收起（默认收起） */
export function readEffortExplainExpanded(): boolean {
  if (typeof window === 'undefined' || !window.localStorage) return false;
  try {
    return window.localStorage.getItem(EFFORT_EXPLAIN_STORAGE_KEY) === '1';
  } catch {
    /* 隐私模式 / 存储被禁用：按收起处理，不影响其他功能 */
    return false;
  }
}

/** 记住展开状态（失败静默：记不住也不该让切换失效） */
export function writeEffortExplainExpanded(expanded: boolean): void {
  if (typeof window === 'undefined' || !window.localStorage) return;
  try {
    window.localStorage.setItem(EFFORT_EXPLAIN_STORAGE_KEY, expanded ? '1' : '0');
  } catch {
    /* 存储满 / 隐私模式：本次会话照常切换，只是下次不记得 */
  }
}

/**
 * 展开状态 + 切换函数。首次挂载读本机记录（默认收起），
 * 每次切换先写本机再改界面 —— 两个面板同时开着也不会各自记岔。
 */
export function useEffortExplainExpanded(): [boolean, (next?: boolean) => void] {
  const [expanded, setExpanded] = useState<boolean>(readEffortExplainExpanded);
  const toggle = useCallback((next?: boolean) => {
    setExpanded((prev) => {
      const value = typeof next === 'boolean' ? next : !prev;
      writeEffortExplainExpanded(value);
      return value;
    });
  }, []);
  return [expanded, toggle];
}

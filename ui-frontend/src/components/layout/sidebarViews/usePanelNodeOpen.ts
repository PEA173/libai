/* ========================================
 * usePanelNodeOpen — 左栏父节点（树）的展开状态
 *
 * 规则（用户拍板）：
 * - 在**自己的页面**上默认展开（用户要知道「能切分区」）；不在就默认收起；
 * - 用户手动收起/展开过，就记住（localStorage），下次还按他说的来；
 * - 「记住」只认用户动作：没表过态时跟随路由，表过态后路由不再覆盖。
 * ======================================== */
import { useCallback, useEffect, useState } from 'react';

const NO_MEMORY = Symbol('no-memory');

function readFlag(storageKey: string): boolean | typeof NO_MEMORY {
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (raw === '1') return true;
    if (raw === '0') return false;
    return NO_MEMORY;
  } catch (err) {
    // localStorage 可能被禁用（隐私模式）：读不到就当「没表过态」，默认值由调用方给
    console.warn('读取左栏展开状态失败', err);
    return NO_MEMORY;
  }
}

function writeFlag(storageKey: string, open: boolean): void {
  try {
    window.localStorage.setItem(storageKey, open ? '1' : '0');
  } catch (err) {
    console.warn('保存左栏展开状态失败', err);
  }
}

export function usePanelNodeOpen(storageKey: string, onOwnPage: boolean) {
  const [open, setOpen] = useState<boolean>(() => {
    const remembered = readFlag(storageKey);
    return remembered === NO_MEMORY ? onOwnPage : remembered;
  });

  useEffect(() => {
    // 进到本组页面时（用户没手动表过态）自动展开，出去不自动收起——
    // 收起是用户的动作，路由不该替他决定
    if (onOwnPage && readFlag(storageKey) === NO_MEMORY) setOpen(true);
  }, [onOwnPage, storageKey]);

  const toggle = useCallback(() => {
    setOpen((prev) => {
      writeFlag(storageKey, !prev);
      return !prev;
    });
  }, [storageKey]);

  return { open, toggle };
}

import { useEffect, useRef, useCallback } from 'react';
import { useSettingsStore, useUIStore } from '../stores';
import { put, STORES } from '../utils/idb';

export interface AutoSaveOptions {
  /** 连续输入时最迟多久必存一次（默认 30s）；防抖间隔一直被打字重置也不能无限拖。 */
  maxWaitMs?: number;
  /** 保存失败回调（状态栏失败态）；成功后由 saveCallback 自己恢复状态。 */
  onError?: (error: unknown) => void;
}

export const AUTOSAVE_MAX_WAIT_MS = 30_000;
const RETRY_BASE_MS = 2_000;
const RETRY_CAP_MS = 30_000;

/**
 * 自动保存（P0-1 丢稿三件套修复）：
 * 1. maxWait：自首次未保存改动起最迟 maxWaitMs 必存，连续打字不再永不落盘；
 * 2. 卸载 flush：SPA 内导航离开（组件卸载）时若有未保存改动立即保存，
 *    不再只清定时器把 5 秒窗口内的字丢掉；
 * 3. IDB 草稿先写：先把草稿写进 IndexedDB 并标 _offlineModified=true，
 *    服务端保存成功后再清标记——崩溃/断网后打开能凭标记恢复；
 * 4. 失败退避重试：2s→4s→8s…上限 30s，挂载期间一直重试到成功。
 */
export function useAutoSave(
  saveCallback: () => Promise<void> | void,
  dependencies: any[] = [],
  getPersistData?: () => { id: string; content: string; title: string; novelId: string; updatedAt: string } | null,
  options?: AutoSaveOptions,
) {
  const { autoSave, autoSaveInterval } = useSettingsStore();
  const { setSaving, setLastSavedAt } = useUIStore();
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const retryCountRef = useRef(0);
  const dirtySinceRef = useRef<number | null>(null);
  const lastDepsRef = useRef<any[]>([...dependencies]);
  const lastConfigRef = useRef({ autoSave, autoSaveInterval });
  const depsRef = useRef<any[]>(dependencies);
  depsRef.current = dependencies;
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; };
  }, []);

  // Keep the latest callbacks without changing the active timer on each editor render.
  const saveCallbackRef = useRef(saveCallback);
  saveCallbackRef.current = saveCallback;
  const getPersistDataRef = useRef(getPersistData);
  getPersistDataRef.current = getPersistData;
  const onErrorRef = useRef(options?.onError);
  onErrorRef.current = options?.onError;
  const maxWaitRef = useRef(options?.maxWaitMs ?? AUTOSAVE_MAX_WAIT_MS);
  maxWaitRef.current = options?.maxWaitMs ?? AUTOSAVE_MAX_WAIT_MS;
  const setSavingRef = useRef(setSaving);
  setSavingRef.current = setSaving;
  const setLastSavedAtRef = useRef(setLastSavedAt);
  setLastSavedAtRef.current = setLastSavedAt;

  const save = useCallback(async () => {
    setSavingRef.current(true);
    // 1) 先写本地草稿（标未同步），再存服务端；服务端成功后清标记。
    //    顺序反过来（旧实现）时，服务端没存上本地也没有，离线恢复无从谈起。
    let draft: ReturnType<NonNullable<typeof getPersistDataRef.current>> = null;
    try {
      draft = getPersistDataRef.current?.() ?? null;
      if (draft) {
        await put(STORES.CHAPTERS, { ...draft, _offlineModified: true });
      }
    } catch (draftErr) {
      console.warn('[useAutoSave] 本地草稿写入失败（继续存服务端）:', draftErr);
      draft = null;
    }
    try {
      await saveCallbackRef.current();
      retryCountRef.current = 0;
      dirtySinceRef.current = null;
      setLastSavedAtRef.current(new Date().toISOString());
      if (draft) {
        try {
          await put(STORES.CHAPTERS, { ...draft, _offlineModified: false });
        } catch {
          // 清标记失败不算保存失败：下次打开恢复提示会多问一次，不丢稿。
        }
      }
    } catch (error) {
      console.error('Auto save failed:', error);
      onErrorRef.current?.(error);
      // 退避重试：草稿已在 IDB，服务端恢复后自动补存，不等用户下一次打字。
      // 已卸载不排重试（离开兜底靠 beacon/IDB 草稿，旧闭包重试可能覆写新内容）。
      if (!mountedRef.current) return;
      if (retryTimerRef.current !== null) clearTimeout(retryTimerRef.current);
      const delay = Math.min(RETRY_BASE_MS * 2 ** retryCountRef.current, RETRY_CAP_MS);
      retryCountRef.current += 1;
      retryTimerRef.current = setTimeout(() => {
        retryTimerRef.current = null;
        void save();
      }, delay);
    } finally {
      setSavingRef.current(false);
    }
  }, []);

  const schedule = useCallback(() => {
    if (timeoutRef.current !== null) {
      clearTimeout(timeoutRef.current);
      timeoutRef.current = null;
    }
    const now = Date.now();
    if (dirtySinceRef.current === null) dirtySinceRef.current = now;
    // 防抖间隔与 maxWait 取小：连续打字重置防抖，但 maxWait 到点必存。
    const maxWaitLeft = Math.max(0, dirtySinceRef.current + maxWaitRef.current - now);
    const delay = Math.min(autoSaveInterval, maxWaitLeft);
    timeoutRef.current = setTimeout(() => {
      timeoutRef.current = null;
      void save();
    }, delay);
  }, [autoSaveInterval, save]);

  // Compare dependency values on every render, but only replace the timer when
  // a dependency or autosave setting actually changes. `dependencies` is commonly
  // passed as an inline array; cleaning up on each new array identity cancels saves.
  useEffect(() => {
    const hasChanged =
      dependencies.length !== lastDepsRef.current.length ||
      dependencies.some((dep, i) => dep !== lastDepsRef.current[i]);
    const configChanged =
      autoSave !== lastConfigRef.current.autoSave ||
      autoSaveInterval !== lastConfigRef.current.autoSaveInterval;
    const hasUnsaved = dependencies.includes('unsaved') || dependencies.includes('error');
    const needsFallbackTimer = autoSave && hasUnsaved && timeoutRef.current === null && retryTimerRef.current === null;

    lastDepsRef.current = [...dependencies];
    lastConfigRef.current = { autoSave, autoSaveInterval };

    // 带保存状态 token 的调用方（编辑器）：已保存就不再排定时器；
    // 无 token 的通用调用方保持旧语义：依赖变化即排保存。
    const hasStatusToken = ['unsaved', 'error', 'saved', 'saving'].some((t) => dependencies.includes(t));
    if (hasStatusToken && !hasUnsaved) {
      dirtySinceRef.current = null;
      if (timeoutRef.current !== null) {
        clearTimeout(timeoutRef.current);
        timeoutRef.current = null;
      }
      return;
    }
    if (!hasChanged && !configChanged && !needsFallbackTimer) return;
    if (autoSave) schedule();
  });

  // SPA 导航离开 = 组件卸载：有未保存改动就立即 flush（旧实现只清定时器直接丢）。
  // 页面关闭/刷新走 useChapterSave 的 pagehide sendBeacon/keepalive 兜底。
  useEffect(() => () => {
    if (timeoutRef.current !== null) {
      clearTimeout(timeoutRef.current);
      timeoutRef.current = null;
    }
    if (retryTimerRef.current !== null) {
      clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }
    const deps = depsRef.current;
    if (deps.includes('unsaved') || deps.includes('error')) {
      void save();
    }
  }, [save]);

  return { save, flush: save };
}

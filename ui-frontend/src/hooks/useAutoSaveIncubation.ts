/**
 * useAutoSaveIncubation - 作品孵化中心自动保存 Hook（spec 十/十一/十二）
 *
 * 规则：
 * - 任何编辑（文字/选项/来源/AI 内容/步骤切换/页面切换）自动保存；
 * - 编辑后防抖（默认 600ms）自动落库，避免每次按键都写 IndexedDB；
 * - 组件卸载 / 路由离开前 flush 未保存内容（防抖窗口内也保存）；
 * - 返回保存状态：'saving' | 'saved' | 'error' | 'idle'，供 AutoSaveIndicator 展示；
 * - 保存失败不静默丢失：失败内容保留在队列中，暴露 retry() 支持再次提交
 *   （运行规则 v1.0 第六节：保存失败不得静默丢失内容，必须提示保存状态并支持再次提交）。
 *
 * 用法：
 *   const { status, schedule, retry } = useAutoSaveIncubation(projectId, { delay: 600 });
 *   schedule({ stage_contents: {...} });   // 防抖保存
 *   schedule({ ... }, { flush: true });    // 立即保存
 *   retry();                               // 重试上次失败的保存
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useIncubationStore, type ProjectPatch } from '@/stores/useIncubationStore';

export type AutoSaveStatus = 'idle' | 'saving' | 'saved' | 'error';

interface UseAutoSaveOptions {
  delay?: number;
}

interface ScheduleOptions {
  /** 立即保存（跳过防抖窗口） */
  flush?: boolean;
}

/**
 * 嵌套对象字段合并：蓝图/阶段内容/AI内容/阶段进度等对象型字段，
 * 多个编辑在防抖窗口内合并时必须逐层合并，避免后写的整对象覆盖先写的字段。
 * 数组字段（如 selected_sources）不在此列，始终整体替换。
 */
const NESTED_MERGE_KEYS = [
  'stage_contents',
  'blueprint',
  'ai_content',
  'ai_versions',
  'user_versions',
  'stage_progress',
  'source_processing_status',
] as const;

function isPlainObject(val: unknown): val is Record<string, unknown> {
  return Boolean(val) && typeof val === 'object' && !Array.isArray(val);
}

function mergePatch(prev: ProjectPatch, next: ProjectPatch): ProjectPatch {
  const out: ProjectPatch = { ...prev, ...next };
  for (const key of NESTED_MERGE_KEYS) {
    const a = prev[key] as Record<string, unknown> | undefined;
    const b = next[key] as Record<string, unknown> | undefined;
    if (isPlainObject(a) && isPlainObject(b)) {
      const mergedLevel1: Record<string, unknown> = { ...a, ...b };
      if (key === 'stage_contents' || key === 'ai_content') {
        for (const subKey of Object.keys(b)) {
          const aSub = a[subKey];
          const bSub = b[subKey];
          if (isPlainObject(aSub) && isPlainObject(bSub)) {
            const mergedSub: Record<string, unknown> = { ...aSub, ...bSub };
            if (isPlainObject(aSub.fields) && isPlainObject(bSub.fields)) {
              mergedSub.fields = { ...aSub.fields, ...bSub.fields };
            }
            mergedLevel1[subKey] = mergedSub;
          }
        }
      }
      (out as Record<string, unknown>)[key] = mergedLevel1;
    }
  }
  return out;
}

export function useAutoSaveIncubation(projectId: string, options?: UseAutoSaveOptions) {
  const delay = options?.delay ?? 600;
  const updateProject = useIncubationStore((s) => s.updateProject);
  const [status, setStatus] = useState<AutoSaveStatus>('idle');

  /** 待保存 patch 队列（只保留最新一份，保存即清空） */
  const pendingPatchRef = useRef<ProjectPatch | null>(null);
  /** 保存失败时保留的 patch（支持 retry 再次提交，不静默丢失） */
  const failedPatchRef = useRef<ProjectPatch | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(false);
  const projectIdRef = useRef(projectId);

  // 当 projectId 在组件保持挂载状态下发生变化时，先向旧 projectId 刷入未落库的 patch，防止跨项目串写
  useEffect(() => {
    const prevId = projectIdRef.current;
    if (prevId && prevId !== projectId) {
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      const patch = pendingPatchRef.current;
      pendingPatchRef.current = null;
      failedPatchRef.current = null;
      if (patch) {
        updateProject(prevId, patch).catch((err) =>
          console.error('孵化项目切换时保存旧项目失败:', err)
        );
      }
      setStatus('idle');
    }
    projectIdRef.current = projectId;
  }, [projectId, updateProject]);

  const flushNow = useCallback(async () => {
    // 优先提交新编辑；无新编辑但存在失败内容时重试失败内容
    const patch = pendingPatchRef.current ?? failedPatchRef.current;
    if (!patch) return;
    pendingPatchRef.current = null;
    if (timerRef.current) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (mountedRef.current) setStatus('saving');
    try {
      await updateProject(projectIdRef.current, patch);
      failedPatchRef.current = null;
      // 保存承诺继续兑现，但组件卸载后不再触发 React 状态更新。
      if (mountedRef.current) setStatus('saved');
    } catch (err) {
      console.error('孵化项目自动保存失败:', err);
      failedPatchRef.current = patch;
      if (mountedRef.current) setStatus('error');
    }
  }, [updateProject]);

  const schedule = useCallback(
    (patch: ProjectPatch, opts?: ScheduleOptions) => {
      // 失败内容与新编辑合并提交（不丢旧内容）；对象型字段逐层合并，见 mergePatch
      pendingPatchRef.current = mergePatch(failedPatchRef.current ?? pendingPatchRef.current ?? {}, {
        ...patch,
        last_saved_at: new Date().toISOString(),
      });
      failedPatchRef.current = null;
      if (opts?.flush) {
        flushNow();
        return;
      }
      if (mountedRef.current) setStatus('saving');
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(() => {
        flushNow();
      }, delay);
    },
    [delay, flushNow]
  );

  /** 再次提交上次保存失败的内容（运行规则 v1.0 第六节：支持再次提交） */
  const retry = useCallback(() => flushNow(), [flushNow]);

  // 卸载 / 路由离开前强制保存
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (timerRef.current) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
      const patch = pendingPatchRef.current;
      if (patch) {
        // 卸载时异步落库（不 await，避免阻塞切换）
        updateProject(projectIdRef.current, patch).catch((err) =>
          console.error('孵化项目离开时保存失败:', err)
        );
        pendingPatchRef.current = null;
      }
    };
  }, [updateProject]);

  return { status, schedule, flushNow, retry };
}

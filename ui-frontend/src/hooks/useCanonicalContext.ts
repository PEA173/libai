/**
 * useCanonicalContext — 编辑器统一上下文 Hook
 *
 * 从 Canonical Store 获取人物/关系/世界/时间线数据，
 * 用于 AI Chat 上下文注入和编辑器小组件。
 */

import { useState, useEffect, useCallback, useRef } from 'react';
import {
  getEditorContext,
  triggerCanonicalSync,
  type CanonicalContext,
} from '../api/canonical';

interface UseCanonicalContextOptions {
  novelId: string | null;
  chapterNum?: number;
  autoSync?: boolean;  // 是否自动触发 Reader → Canonical 同步
  refreshInterval?: number;  // 自动刷新间隔（ms），0 = 不自动刷新
}

interface UseCanonicalContextResult {
  context: CanonicalContext | null;
  loading: boolean;
  error: string | null;
  sync: () => Promise<void>;
  refresh: () => Promise<void>;
  // 便捷访问器
  characters: CanonicalContext['characters'];
  relationships: CanonicalContext['relationships'];
  worldEntities: CanonicalContext['world_entities'];
  worldSettings: CanonicalContext['world_settings'];
  timeline: CanonicalContext['timeline'];
  conflicts: CanonicalContext['conflicts'];
  summary: CanonicalContext['summary'] | null;
}

const EMPTY_CONTEXT: CanonicalContext = {
  characters: [],
  relationships: [],
  world_entities: [],
  world_settings: [],
  timeline: [],
  conflicts: [],
  summary: {
    character_count: 0,
    relationship_count: 0,
    world_entity_count: 0,
    timeline_count: 0,
    conflict_count: 0,
  },
};

export function useCanonicalContext(
  options: UseCanonicalContextOptions
): UseCanonicalContextResult {
  const { novelId, chapterNum, autoSync = false, refreshInterval = 0 } = options;

  const [context, setContext] = useState<CanonicalContext | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const fetchContext = useCallback(async () => {
    if (!novelId) return;

    // 取消之前的请求
    if (abortRef.current) {
      abortRef.current.abort();
    }
    const controller = new AbortController();
    abortRef.current = controller;

    setLoading(true);
    setError(null);

    try {
      const data = await getEditorContext(novelId, chapterNum);
      if (!controller.signal.aborted) {
        setContext(data);
      }
    } catch (err: any) {
      if (!controller.signal.aborted) {
        setError(err?.message || 'Failed to fetch canonical context');
        console.error('[useCanonicalContext] fetch failed:', err);
      }
    } finally {
      if (!controller.signal.aborted) {
        setLoading(false);
      }
    }
  }, [novelId, chapterNum]);

  const sync = useCallback(async () => {
    if (!novelId) return;
    try {
      await triggerCanonicalSync(novelId);
      // 同步后刷新上下文
      await fetchContext();
    } catch (err: any) {
      console.error('[useCanonicalContext] sync failed:', err);
    }
  }, [novelId, fetchContext]);

  const refresh = useCallback(async () => {
    await fetchContext();
  }, [fetchContext]);

  // 初始加载
  useEffect(() => {
    fetchContext();
    return () => {
      abortRef.current?.abort();
    };
  }, [fetchContext]);

  // 自动同步（仅首次）
  useEffect(() => {
    if (autoSync && novelId && !context) {
      sync();
    }
  }, [autoSync, novelId]); // eslint-disable-line react-hooks/exhaustive-deps

  // 自动刷新
  useEffect(() => {
    if (refreshInterval <= 0 || !novelId) return;
    const timer = setInterval(fetchContext, refreshInterval);
    return () => clearInterval(timer);
  }, [refreshInterval, novelId, fetchContext]);

  return {
    context,
    loading,
    error,
    sync,
    refresh,
    characters: context?.characters ?? EMPTY_CONTEXT.characters,
    relationships: context?.relationships ?? EMPTY_CONTEXT.relationships,
    worldEntities: context?.world_entities ?? EMPTY_CONTEXT.world_entities,
    worldSettings: context?.world_settings ?? EMPTY_CONTEXT.world_settings,
    timeline: context?.timeline ?? EMPTY_CONTEXT.timeline,
    conflicts: context?.conflicts ?? EMPTY_CONTEXT.conflicts,
    summary: context?.summary ?? EMPTY_CONTEXT.summary,
  };
}

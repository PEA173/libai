/**
 * useAutoIncubation - AI 全自动孵化流水线（Phase 1）
 *
 * 分阶段执行（用户确认顺序 v2，2026-09-17）：
 *   分类与标签 → 书名与简介（书名→简介）→ 世界观 → 金手指 → 核心人设 → 主线大纲
 * 本 hook 负责内容生成段；质量检查由 complete 阶段 AICheckPanel 承接。
 * 注：书名与简介在 UI 是合并阶段，数据层仍分 title / intro 两个 key，流水线连跑两步。
 *
 * 规则落实：
 * - 每阶段自动保存（结果写入 ai_content[stage].generated + ai_versions 版本历史）；
 * - AI 版本与用户内容分离：只写 generated，不碰 fields/draft（用户显式「采纳」才写入）；
 * - 支持 暂停 / 继续 / 重新生成（单步）；失败步骤可单独重跑；
 * - 步骤结果全量留痕（useCardPoolStore.addGenerationRecord）。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { generateStage, type GenerateStageResult } from '@/api/incubate';
import { buildIncubateContext } from '@/utils/incubationContext';
import type { RoutedStage } from '@/lib/deconDimensions';
import { useCardPoolStore } from '@/stores/useCardPoolStore';
import { useFusionStore } from '@/stores/useFusionStore';

/** 全自动孵化流水线顺序（长篇：分类与标签 → 书名与简介 → 世界观 → 金手指 → 核心人设 → 主线大纲） */
export const AUTO_STEP_ORDER: IncubationStageKey[] = [
  'category',
  'title',
  'intro',
  'world',
  'gold_finger',
  'characters',
  'outline',
];

/** 短篇全自动孵化顺序（跳过世界观与金手指，短篇共 4 步） */
export const SHORT_AUTO_STEP_ORDER: IncubationStageKey[] = [
  'category',
  'title',
  'intro',
  'characters',
  'outline',
];

export type AutoIncubationStatus = 'idle' | 'running' | 'paused' | 'done';

export interface AutoIncubationState {
  status: AutoIncubationStatus;
  /** 当前正在执行（或刚失败）的步骤 index，-1 = 无 */
  currentIndex: number;
  /** 每步最新一次生成结果（step key → 结果），供「采纳」写入与重新生成 */
  results: Partial<Record<IncubationStageKey, GenerateStageResult>>;
  error: string | null;
}

interface UseAutoIncubationOptions {
  project: IncubationProject;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

function genVersionId(): string {
  return `av_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

/** 把单步结果格式化为 AI 版本文本（fields 型合并为可读文本） */
export function formatStageResult(_stage: IncubationStageKey, r: GenerateStageResult): string {
  if (r.text) return r.text;
  if (r.fields) {
    return Object.entries(r.fields)
      .filter(([, v]) => v && v.trim())
      .map(([k, v]) => `${k}：${v}`)
      .join('\n');
  }
  return '';
}

export function useAutoIncubation({ project, autoSave }: UseAutoIncubationOptions) {
  const [state, setState] = useState<AutoIncubationState>({
    status: 'idle',
    currentIndex: -1,
    results: {},
    error: null,
  });
  /** 暂停标志：置位后当前步骤结果被丢弃，resume 时重跑该步骤 */
  const cancelRef = useRef(false);
  const runningRef = useRef(false);
  const stepResultsRef = useRef<Partial<Record<IncubationStageKey, GenerateStageResult>>>({});
  /**
   * 最新项目数据（连续步骤执行时 project 闭包不更新，用 ref 防覆盖与防「旧上下文」）：
   * ai_content / ai_versions 供保存防覆盖；stage_contents / blueprint 供步骤上下文，
   * 保证下一阶段读取上一阶段最新结果（V22.20 断链修复）。
   */
  const latestRef = useRef({
    ai_content: project.ai_content,
    ai_versions: project.ai_versions,
    stage_contents: project.stage_contents,
    blueprint: project.blueprint,
  });
  useEffect(() => {
    latestRef.current = {
      ai_content: project.ai_content,
      ai_versions: project.ai_versions,
      stage_contents: project.stage_contents,
      blueprint: project.blueprint,
    };
  }, [project.ai_content, project.ai_versions, project.stage_contents, project.blueprint]);
  const addGenerationRecord = useCardPoolStore((s) => s.addGenerationRecord);

  /** 步骤是否已生成过（用于 start 时跳过已完成步骤） */
  const hasResult = useCallback(
    (stage: IncubationStageKey) => {
      const versions = project.ai_versions?.[stage];
      return !!stepResultsRef.current[stage] || (Array.isArray(versions) && versions.length > 0);
    },
    [project.ai_versions]
  );

  /** 执行单步：调后端生成 → 写入 ai_content.generated + ai_versions（不覆盖用户内容） */
  const runStep = useCallback(
    async (stage: IncubationStageKey, index: number): Promise<boolean> => {
      cancelRef.current = false;
      setState((s) => ({ ...s, status: 'running', currentIndex: index, error: null }));
      const latest = latestRef.current;
      // V26.9: 全自动与手动生成走同一个上下文构建器。原先这里只塞
      // stage_contents.source.draft（用户在来源阶段手打的字），
      // 素材卡与拆书情报完全没进来——全自动孵化的每一步都比手动生成少一截依据。
      const baseCtx = buildIncubateContext(latest, stage as RoutedStage);
      // 接入百书熔炉：若当前有熔炉蓝图或已选原料，优先作为全自动孵化的核心依据
      const fusionState = useFusionStore.getState();
      const fusionLines: string[] = [];
      if (fusionState.session) {
        const picked = (fusionState.session.assets ?? []).filter((a) => a.selected).slice(0, 8);
        if (picked.length > 0) {
          fusionLines.push(
            `【百书熔炉已选原料（${fusionState.session.name}）】\n` +
              picked.map((a, idx) => `${idx + 1}. [${a.source_work_title || '灵感'}] ${String(a.modified_content || a.content || '').slice(0, 140)}`).join('\n'),
          );
        }
      }
      if (fusionState.blueprint) {
        const bp = fusionState.blueprint;
        const bpParts = [
          bp.positioning ? `商业定位：${bp.positioning}` : '',
          bp.story_core ? `故事核心：${bp.story_core}` : '',
          bp.main_conflict ? `核心冲突：${bp.main_conflict}` : '',
          bp.opening_hook ? `开篇钩子：${bp.opening_hook}` : '',
          bp.worldview ? `世界观：${bp.worldview}` : '',
          bp.characters ? `核心人设：${bp.characters}` : '',
          bp.plot_framework ? `剧情骨架：${bp.plot_framework}` : '',
          bp.pleasure_mechanism ? `爽点机制：${bp.pleasure_mechanism}` : '',
        ].filter(Boolean);
        if (bpParts.length > 0) {
          fusionLines.push(`【百书熔炉生成蓝图】\n${bpParts.join('\n')}`);
        }
      }
      const fusionPrefix = fusionLines.join('\n\n');
      const ctx = fusionPrefix
        ? {
            ...baseCtx,
            // 键名是 sources_text（此前写成 source_text，熔炉上下文被后端整段丢弃）
            sources_text: [fusionPrefix, baseCtx.sources_text].filter(Boolean).join('\n\n'),
          }
        : baseCtx;
      const res = await generateStage(stage, ctx);
      if (cancelRef.current) return false; // 暂停：丢弃结果，resume 重跑
      if (!res) {
        setState((s) => ({
          ...s,
          status: 'paused',
          currentIndex: index,
          error: `第 ${index + 1} 步「${stage}」生成失败（AI 服务不可用或超时），可重试`,
        }));
        return false;
      }
      const content = formatStageResult(stage, res);
      stepResultsRef.current = { ...stepResultsRef.current, [stage]: res };
      setState((s) => ({ ...s, results: { ...s.results, [stage]: res } }));
      if (content.trim()) {
        const version = {
          id: genVersionId(),
          action: 'auto_incubate',
          content,
          created_at: new Date().toISOString(),
        };
        // 生成产出即时落盘（flush，不等防抖窗口，刷新不丢）
        autoSave.schedule(
          {
            ai_content: {
              ...latest.ai_content,
              [stage]: {
                ...latest.ai_content[stage],
                generated: content,
                generated_fields: res.fields ?? {},
              },
            },
            ai_versions: {
              ...latest.ai_versions,
              [stage]: [...(latest.ai_versions?.[stage] ?? []), version],
            },
          },
          { flush: true },
        );
        latestRef.current = {
          ai_content: {
            ...latest.ai_content,
            [stage]: { ...latest.ai_content[stage], generated: content, generated_fields: res.fields ?? {} },
          },
          ai_versions: {
            ...latest.ai_versions,
            [stage]: [...(latest.ai_versions?.[stage] ?? []), version],
          },
          stage_contents: latest.stage_contents,
          blueprint: latest.blueprint,
        };
        void addGenerationRecord({
          kind: 'auto_incubate',
          project_id: project.project_id,
          input: `全自动孵化第 ${index + 1} 步：${stage}`,
          output: content.slice(0, 200),
        });
      }
      return true;
    },
    [project, autoSave, addGenerationRecord]
  );

  const activeStepOrder = project.blueprint?.story_length === 'short'
    ? SHORT_AUTO_STEP_ORDER
    : AUTO_STEP_ORDER;

  /** 顺序执行到结束（pause 后由 resume 从断点继续） */
  const runFrom = useCallback(
    async (startIndex: number) => {
      if (runningRef.current) return;
      runningRef.current = true;
      try {
        for (let i = startIndex; i < activeStepOrder.length; i++) {
          const stage = activeStepOrder[i];
          const ok = await runStep(stage, i);
          if (!ok || cancelRef.current) {
            setState((s) => ({ ...s, status: 'paused' }));
            return;
          }
        }
        setState((s) => ({ ...s, status: 'done', currentIndex: -1 }));
      } finally {
        runningRef.current = false;
      }
    },
    [runStep, activeStepOrder]
  );

  /** 开始：跳过已有结果的步骤，从未生成处继续；若全部已生成则从头重新跑完 */
  const start = useCallback(() => {
    let idx = 0;
    while (idx < activeStepOrder.length && hasResult(activeStepOrder[idx])) idx++;
    if (idx >= activeStepOrder.length) {
      stepResultsRef.current = {};
      setState((s) => ({ ...s, results: {}, error: null }));
      void runFrom(0);
      return;
    }
    void runFrom(idx);
  }, [hasResult, runFrom]);

  /** 暂停（保留已生成步骤，可随时继续） */
  const pause = useCallback(() => {
    cancelRef.current = true;
    setState((s) => (s.status === 'running' ? { ...s, status: 'paused' } : s));
  }, []);

  /** 继续：从暂停/失败的步骤重跑 */
  const resume = useCallback(() => {
    const idx = Math.max(0, state.currentIndex);
    void runFrom(idx);
  }, [state.currentIndex, runFrom]);

  /** 单步重新生成（替换该步 generated + 追加新版本）；完成后恢复之前状态（不卡在 running） */
  const regenerate = useCallback(
    (stage: IncubationStageKey) => {
      if (runningRef.current) return;
      const idx = AUTO_STEP_ORDER.indexOf(stage);
      if (idx < 0) return;
      const prev = state.status;
      runningRef.current = true;
      void runStep(stage, idx)
        .then((ok) => {
          if (ok) setState((s) => ({ ...s, status: prev, error: null }));
        })
        .finally(() => {
          runningRef.current = false;
        });
    },
    [runStep, state.status]
  );

  return useMemo(
    () => ({ state, start, pause, resume, regenerate }),
    [state, start, pause, resume, regenerate]
  );
}

export type UseAutoIncubationReturn = ReturnType<typeof useAutoIncubation>;

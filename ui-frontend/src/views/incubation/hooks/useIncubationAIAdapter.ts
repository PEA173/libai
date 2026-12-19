/**
 * useIncubationAIAdapter — 孵化工作区的统一 AI 上下文适配器（阶段 3）
 *
 * 职责：
 * - 在 IncubationWorkspace 挂载期间向 useAIContextStore 注册当前孵化项目与阶段上下文；
 * - 向统一 AI 助手注入当前阶段专属快捷指令芯片；
 * - 向统一 AI 助手每条回复注入一键写回动作（「写入当前阶段」「追加到当前阶段」）；
 * - 实时将项目定位、蓝图摘要、当前阶段草稿装配进统一 AI 助手的上下文。
 */
import { useEffect, useRef } from 'react';
import { message } from 'antd';
import { useAIContextStore } from '@/stores/useAIContextStore';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';

const STAGE_LABEL_MAP: Record<IncubationStageKey, string> = {
  source: '来源与书名',
  category: '来源与书名',
  title: '来源与书名',
  intro: '来源与书名',
  world: '世界观',
  gold_finger: '金手指',
  characters: '核心人设',
  outline: '主线大纲',
  complete: '孵化完成',
};

const SHORT_STAGE_LABEL_MAP: Partial<Record<IncubationStageKey, string>> = {
  source: '来源与标题',
  category: '来源与标题',
  title: '来源与标题',
  intro: '来源与标题',
  characters: '核心人设与冲突',
  outline: '节拍与反转大纲',
  complete: '完整短篇成稿',
};

function labelFor(
  project: IncubationProject | null | undefined,
  stage: IncubationStageKey,
): string {
  if (project?.blueprint?.story_length === 'short') {
    return SHORT_STAGE_LABEL_MAP[stage] ?? STAGE_LABEL_MAP[stage] ?? stage;
  }
  return STAGE_LABEL_MAP[stage] ?? stage;
}

export interface UseIncubationAIAdapterParams {
  project: IncubationProject | null;
  updateProject: (
    projectId: string,
    patch: Partial<IncubationProject>,
  ) => Promise<IncubationProject | null>;
}

function cleanWritableText(raw: string): string {
  const trimmed = (raw || '').trim();
  const fenced = trimmed.match(/^```(?:\w*)\n([\s\S]*?)\n```$/);
  return (fenced ? fenced[1] : trimmed).trim();
}

export function useIncubationAIAdapter({
  project,
  updateProject,
}: UseIncubationAIAdapterParams) {
  const projectRef = useRef(project);
  projectRef.current = project;
  const updateRef = useRef(updateProject);
  updateRef.current = updateProject;

  const projectId = project?.project_id || '';
  const projectName = project?.project_name || project?.blueprint?.title || '未命名孵化项目';
  const currentStage: IncubationStageKey = project?.current_stage || 'source';
  const stageLabel = labelFor(project, currentStage);

  const registeredTargetRef = useRef<string>('');
  // 真卸载才注销（A9）：切阶段只重注册，不闪断、不冲手动解绑/筛选。
  useEffect(
    () => () => {
      const st = useAIContextStore.getState();
      if (registeredTargetRef.current) {
        st.clearContext('incubation', registeredTargetRef.current);
      }
      st.clearMissingContext('incubation');
    },
    [],
  );

  useEffect(() => {
    if (!projectId) {
      const st = useAIContextStore.getState();
      if (registeredTargetRef.current) {
        st.clearContext('incubation', registeredTargetRef.current);
        registeredTargetRef.current = '';
      }
      st.setMissingContext({
        scope: 'incubation',
        reason: '未绑定孵化项目：项目还没加载好或加载失败，快捷指令、写回与项目上下文暂不可用。',
      });
      return;
    }
    registeredTargetRef.current = projectId;

    const writeToCurrentStage = async (rawContent: string, mode: 'replace' | 'append') => {
      const curProj = projectRef.current;
      if (!curProj) return;
      const text = cleanWritableText(rawContent);
      if (!text) {
        message.warning('该回复暂无可写入的内容');
        return;
      }
      const stageKey = curProj.current_stage || 'source';
      const label = labelFor(curProj, stageKey);
      const prevContents = { ...(curProj.stage_contents || {}) };
      const prevStage = prevContents[stageKey] || {};
      const existingDraft = (prevStage.draft || '').trim();
      const nextDraft =
        mode === 'append' && existingDraft
          ? `${existingDraft}\n\n${text}`
          : text;

      prevContents[stageKey] = {
        ...prevStage,
        draft: nextDraft,
      };

      const patch: Partial<IncubationProject> = {
        stage_contents: prevContents,
      };
      if (stageKey === 'intro' && mode === 'replace') {
        patch.blueprint = {
          ...(curProj.blueprint || ({} as IncubationProject['blueprint'])),
          intro: text.slice(0, 500),
        };
      }

      try {
        await updateRef.current(curProj.project_id, patch);
        message.success(
          mode === 'append'
            ? `已追加写入「${label}」阶段草稿（面板下方可见，可改）`
            : `已写入「${label}」阶段草稿（面板下方可见，可改）`,
        );
      } catch (err) {
        console.error('[useIncubationAIAdapter] 写回阶段失败:', err);
        message.error('写入阶段失败，请稍后再试');
      }
    };

    useAIContextStore.getState().registerContext({
      scope: 'incubation',
      targetId: projectId,
      targetTitle: projectName,
      subLabel: stageLabel,
      stage: currentStage,
      quickPrompts: [
        {
          id: 'inc-gen-stage',
          label: `生成「${stageLabel}」方案`,
          prompt: `请结合《${projectName}》当前频道定位与已有设定，为「${stageLabel}」阶段产出结构清晰、可直接落地的原创方案。`,
        },
        {
          id: 'inc-3-options',
          label: '给 3 个爆款备选',
          prompt: `针对「${stageLabel}」阶段，结合网文商业节奏与读者爽点，给出 3 个差异化高钩子备选思路供我挑选。`,
        },
        {
          id: 'inc-diagnose',
          label: '诊断逻辑与短板',
          prompt: `请审视《${projectName}》当前蓝图与「${stageLabel}」阶段草稿，指出潜在逻辑冲突、同质化风险与可优化方向。`,
        },
        {
          id: 'inc-link-stages',
          label: '串联前后阶段',
          prompt: project?.blueprint?.story_length === 'short'
            ? `请检查「${stageLabel}」与本项目标题导语、人设冲突及节拍反转大纲之间的因果衔接，给出补强建议。`
            : `请检查「${stageLabel}」与本项目世界观、金手指、人设及主线大纲之间的因果衔接，给出补强建议。`,
        },
      ],
      messageActions: [
        {
          id: 'write-to-stage',
          label: `写入「${stageLabel}」`,
          title: `将此回复写入当前「${stageLabel}」阶段草稿`,
          onClick: (content) => writeToCurrentStage(content, 'replace'),
        },
        {
          id: 'append-to-stage',
          label: `追加到「${stageLabel}」`,
          title: `保留原草稿，在末尾追加此回复到「${stageLabel}」阶段`,
          onClick: (content) => writeToCurrentStage(content, 'append'),
        },
      ],
      buildExtraContext: () => {
        const curProj = projectRef.current;
        if (!curProj) return {};
        const bp = curProj.blueprint;
        const stKey = curProj.current_stage || 'source';
        const stLabel = labelFor(curProj, stKey);
        const curDraft = (curProj.stage_contents?.[stKey]?.draft || '').trim();
        const curFields = curProj.stage_contents?.[stKey]?.fields ?? {};

        const lines: string[] = [
          `## 当前孵化项目上下文（真实数据）`,
          `- 项目名称：《${curProj.project_name || bp?.title || '未命名'}》`,
          `- 频道/分类：${bp?.genre || [bp?.channel === 'male' ? '男频' : bp?.channel === 'female' ? '女频' : '', bp?.category || ''].filter(Boolean).join('-') || '未定'}`,
          `- 当前所处阶段：${stLabel}`,
        ];
        if (bp?.one_liner) lines.push(`- 一句话概念：${bp.one_liner}`);
        if (bp?.intro) lines.push(`- 作品简介：${bp.intro.slice(0, 500)}`);
        const curFieldLines = Object.entries(curFields)
          .filter(([, v]) => typeof v === 'string' && v.trim())
          .map(([k, v]) => `  · ${k}：${String(v).slice(0, 400)}`);
        if (curFieldLines.length > 0) {
          lines.push(`- 当前「${stLabel}」已填格子：\n${curFieldLines.join('\n')}`);
        }
        if (bp?.lead) lines.push(`- 开篇导语：${bp.lead.slice(0, 300)}`);
        if (bp?.title) lines.push(`- 标题：${bp.title}`);
        if (curDraft) {
          lines.push(`- 当前「${stLabel}」阶段草稿：\n"""\n${curDraft.slice(0, 1800)}\n"""`);
        }

        // 简要附带其他已填写阶段摘要（防止上下文过长）
        const otherSummaries: string[] = [];
        for (const [k, v] of Object.entries(curProj.stage_contents || {})) {
          if (k === stKey) continue;
          const fieldText = Object.entries(v?.fields ?? {})
            .filter(([, fv]) => typeof fv === 'string' && fv.trim())
            .map(([fk, fv]) => `${fk}：${String(fv).slice(0, 160)}`)
            .join('；');
          const d = [(v?.draft || '').trim(), fieldText].filter(Boolean).join('；');
          if (d) {
            const lbl = labelFor(curProj, k as IncubationStageKey);
            otherSummaries.push(`  · ${lbl}：${d.slice(0, 360)}${d.length > 360 ? '…' : ''}`);
          }
        }
        if (otherSummaries.length > 0) {
          lines.push(`- 其他已完成阶段摘要：\n${otherSummaries.slice(0, 5).join('\n')}`);
        }

        return {
          scope: 'incubation',
          projectId: curProj.project_id,
          stage: stKey,
          extraPromptBlock: lines.join('\n'),
        };
      },
    });

  }, [projectId, projectName, currentStage, stageLabel]);
}

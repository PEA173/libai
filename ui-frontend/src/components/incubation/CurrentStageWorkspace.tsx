/**
 * CurrentStageWorkspace - 当前阶段工作区（确认版基线）
 *
 * 三栏布局中间栏：一次只展示一个阶段（project.current_stage），
 * 由阶段标题 + 阶段专用面板（七大核心信息类）+ 阶段操作组成。
 * - 分类与标签 / 书名 / 简介 / 世界观 / 金手指 / 核心人设 / 主线大纲 各有专用面板；
 * - 世界观为九项结构框架（世界认知与叙事系统设计，fields 型，自动保存）；
 * - 草稿输入自动保存（600ms 防抖，离开前 flush）；
 * - 首次编辑自动将阶段标记为「进行中」；「标记完成 / 重新打开」可随时切换；
 * - 「孵化完成」阶段展示孵化结果总览（七大核心信息类）。
 */
import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { App as AntdApp, Input, Button, Tag, Divider, Alert, Empty } from 'antd';
import {
  CheckOutlined,
  UndoOutlined,
  CheckCircleFilled,
  RocketOutlined,
  LinkOutlined,
  SafetyCertificateOutlined,
  FileDoneOutlined,
} from '@ant-design/icons';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import { stageMetaForProject, stageLabel, stageState } from '@/constants/incubationStages';
import { stageCheckStatus } from '@/utils/stageFlow';
import { LINKAGE_CHECK_MAP, moduleLayerName } from '@/constants/incubationRelations';
import { checkIncubationCompleteness, type CompletenessIssue } from '@/utils/incubationCheck';
import { gateDecision, stageBlockingIssues, uiStageForIssue } from '@/utils/incubationGate';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { novelApi } from '@/api/novel';
import { notifySessionsReassign } from '@/components/GlobalAIAssistant.types';
import { incubationToNovelPayload } from '@/utils/incubationToNovel';
import { useNovelStore } from '@/stores/useNovelStore';
import ClassificationPanel from '@/components/incubation/ClassificationPanel';
import TitlePanel from '@/components/incubation/TitlePanel';
import IntroPanel from '@/components/incubation/IntroPanel';
import CoverPanel from '@/components/incubation/CoverPanel';
import WorldViewPanel from '@/components/incubation/WorldViewPanel';
import GoldFingerPanel from '@/components/incubation/GoldFingerPanel';
import CharactersPanel from '@/components/incubation/CharactersPanel';
import OutlinePanel from '@/components/incubation/OutlinePanel';
import ShortDraftPanel from '@/components/incubation/ShortDraftPanel';
import SourceStagePanel from '@/components/incubation/SourceStagePanel';
import AICheckPanel, { type AiCheckUiState } from '@/components/incubation/AICheckPanel';
import ProseQualityPanel from '@/components/incubation/ProseQualityPanel';
import { channelName } from '@/constants/creationLexicon';
import { CONVERT_TO_NOVEL_CONSEQUENCE } from '@/design-system/copy/plainCopy';

interface CurrentStageWorkspaceProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
  /** 跳转指定阶段（孵化检查报告「前往修复」入口；anchor=第 1 步面板锚点） */
  onGotoStage?: (stage: IncubationStageKey, anchor?: string) => void;
  gateReasons?: CompletenessIssue[];
  focusAnchor?: string | null;
  onCancelComplete?: () => void;
  /** AI 质量检查状态上报（页面合并质量门：机械 + AI + 用户确认） */
  onAiCheckChange?: (s: AiCheckUiState) => void;
  /** 完成质量门是否放行（机械检查 + AI 检查）——「创建正式作品」与「标记孵化完成」共用 */
  canComplete?: boolean;
  /** AI 质量检查存在未通过项（用于给出准确的阻断原因） */
  aiBlocked?: boolean;
  /** 左侧来源区选中的来源（用于定位工作区中对应来源的填写位置） */
  activeSourceKey?: string | null;
}

/** 阶段内容文本（草稿优先，无草稿时拼接 fields，供 AI 助手分析） */
export function stageContentText(project: IncubationProject, stage: IncubationProject['current_stage']): string {
  const content = project.stage_contents[stage];
  if (content?.draft) return content.draft;
  if (content?.fields) {
    return Object.values(content.fields)
      .filter((v) => typeof v === 'string' && v.trim())
      .join('\n');
  }
  return '';
}

export const CurrentStageWorkspace: React.FC<CurrentStageWorkspaceProps> = ({
  project,
  isDark,
  autoSave,
  onGotoStage,
  onAiCheckChange,
  canComplete: _canComplete = true,
  aiBlocked = false,
  activeSourceKey,
  gateReasons,
  focusAnchor,
  onCancelComplete,
}) => {
  const stage = project.current_stage;
  const isShort = project.blueprint?.story_length === 'short';
  const meta = stageMetaForProject(stage, project);
  const state = stageState(project.stage_progress, stage);
  // 与流程条同一真源：手动确认 vs 已录入内容分开说，不再一处显未开始、
  // 另一处自动计数已完成
  const checkStatus = stageCheckStatus(project, stage);
  const navigate = useNavigate();
  const updateProject = useIncubationStore((s) => s.updateProject);
  // 使用根部全局 <App> 的 message 上下文，避免页面被 <KeepAlive> 冻结后本地 contextHolder 定时器停摆导致提示条永久挂死
  const { message: messageApi } = AntdApp.useApp();

  // 本地草稿（受控输入，落库由自动保存接管；fields 型面板不在此渲染）
  const [draft, setDraft] = useState(project.stage_contents[stage]?.draft ?? '');
  useEffect(() => {
    setDraft(project.stage_contents[stage]?.draft ?? '');
  }, [project, stage]);

  // 门禁问题直达：第 1 步五面板锚点滚动定位
  useEffect(() => {
    if (!focusAnchor) return;
    const t = window.setTimeout(() => {
      document.getElementById(focusAnchor)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 80);
    return () => window.clearTimeout(t);
  }, [focusAnchor, stage]);

  /** 孵化完成 → 创建正式作品（携带全部孵化成果，后端事务写入各领域表） */
  const [creating, setCreating] = useState(false);
  /** 创作来源阶段：已选来源数量（由 SourceStagePanel 上抛，用于外层阶段标题旁展示） */
  const [sourceCount, setSourceCount] = useState(project.selected_sources?.length ?? 0);
  const ensureFormalNovel = async (forceCreate = false): Promise<string> => {
    if (!forceCreate && project.status === 'completed_linked' && project.linked_novel_id) {
      const existing = useNovelStore.getState().novels.find((n) => String(n.id) === String(project.linked_novel_id));
      if (existing) {
        useNovelStore.getState().setCurrentNovel(existing);
      }
      return String(project.linked_novel_id);
    }
    if (!useNovelStore.getState().isInitialized) await useNovelStore.getState().loadNovels();
    const takenTitles = useNovelStore.getState().novels.map((n) => n.title);
    const payload = incubationToNovelPayload(project, takenTitles);
    if (project.blueprint?.story_length === 'short') {
      const cat = project.blueprint?.category || '短篇';
      payload.genre = payload.genre?.startsWith('短篇-') ? payload.genre : `短篇-${cat}`;
      const baseTags = Array.isArray(payload.tags) ? payload.tags : [];
      if (!baseTags.includes('短篇')) payload.tags = ['短篇', ...baseTags];
    }
    const res: any = await novelApi.fromIncubation(payload);
    const rawData = res?.data ?? res;
    const novelId = rawData?.id ? String(rawData.id) : '';
    if (!novelId) throw new Error('未返回小说 ID');

    const nowIso = new Date().toISOString();
    const createdNovel = {
      id: novelId,
      title: rawData?.title || payload.title || '未命名作品',
      author: rawData?.author || '',
      genre: rawData?.genre
        ? String(rawData.genre).split(',').filter(Boolean)
        : (payload.genre ? [payload.genre] : []),
      tags: Array.isArray(rawData?.tags) ? rawData.tags : (payload.tags || []),
      status: (rawData?.status || 'draft') as any,
      wordCount: Number(rawData?.word_count ?? 0),
      chapterCount: 1,
      createdAt: rawData?.created_at || nowIso,
      updatedAt: rawData?.updated_at || nowIso,
      description: rawData?.description ?? payload.description ?? '',
    };
    const curNovels = useNovelStore.getState().novels;
    useNovelStore.getState().setNovels([
      createdNovel,
      ...curNovels.filter((n) => String(n.id) !== novelId),
    ]);
    useNovelStore.getState().setCurrentNovel(createdNovel);
    await updateProject(project.project_id, { linked_novel_id: novelId, status: 'completed_linked' });
    // 对话转化继承：该项目会话改挂作品分区（移动非复制，幂等）
    notifySessionsReassign(project.project_id, novelId, createdNovel.title);
    return novelId;
  };

  const handleCreateNovel = async (forceCreate = false) => {
    if (!project) return;
    if (!forceCreate && project.status === 'completed_linked' && project.linked_novel_id) {
      const existing = useNovelStore.getState().novels.find((n) => String(n.id) === String(project.linked_novel_id));
      if (existing) {
        useNovelStore.getState().setCurrentNovel(existing);
      }
      navigate(`/chapters/${project.linked_novel_id}`);
      return;
    }
    const toastKey = 'incubation-create-novel';
    // 门禁硬阻断：blocking / AI failed 时禁止创建正式作品
    const decision = gateDecision(project, aiBlocked ? 'failed' : undefined);
    if (!decision.allowed) {
      messageApi.error({
        key: toastKey,
        content: `还有 ${decision.reasons.length} 项检查没过，不能创建正式作品：${decision.reasons.map((r) => `${r.module}：${r.message}`).join('；')}`,
      });
      return;
    }
    setCreating(true);
    try {
      const novelId = await ensureFormalNovel(forceCreate);
      messageApi.success({ key: toastKey, content: '正式作品已创建：孵化成果已写入人物/世界观/大纲，正在进入创作中心' });
      navigate(`/chapters/${novelId}`);
    } catch (err) {
      console.error('创建正式作品失败:', err);
      messageApi.error({ key: toastKey, content: `创建失败：${err instanceof Error ? err.message : '服务不可用'}（可稍后重试）` });
    } finally {
      setCreating(false);
    }
  };

  const blueprintField = meta.blueprintKey;
  const synced =
    blueprintField && draft.trim().length > 0
      ? project.blueprint[blueprintField] === draft.trim()
      : false;

  const handleDraftChange = (value: string) => {
    setDraft(value);
    const nextContents = {
      ...project.stage_contents,
      [stage]: { ...project.stage_contents[stage], draft: value },
    };
    autoSave.schedule({ stage_contents: nextContents });
    // 批4C 自适应：草稿改动自动同步到作品设定，不再要作者多点一次「同步」；
    // 只带被改字段（store 嵌套合并），空草稿不覆盖已有设定。
    if (blueprintField && value.trim()) {
      const patch = { [blueprintField]: value.trim() } as unknown as IncubationProject['blueprint'];
      autoSave.schedule({ blueprint: patch });
    }
    // 首次编辑自动标记「进行中」（三态自动推进）
    if (state === 'not_started') {
      autoSave.schedule({ stage_progress: { ...project.stage_progress, [stage]: 'in_progress' } });
    }
  };


  const handleToggleComplete = () => {
    const markingComplete = state !== 'completed';
    if (markingComplete) {
      const stageIssues = stageBlockingIssues(project, stage);
      if (stageIssues.length > 0) {
        messageApi.error(
          `本阶段还有 ${stageIssues.length} 项检查没过，不能标记完成：${stageIssues.map((r) => r.message).join('；')}`,
        );
        return;
      }
    }
    const patch: Partial<IncubationProject> = {
      stage_progress: {
        ...project.stage_progress,
        [stage]: markingComplete ? 'completed' : 'in_progress',
      },
    };
    if (markingComplete && (stage === 'source' || stage === 'category') && project.selected_sources?.length) {
      const nextStatus = { ...(project.source_processing_status ?? {}) };
      for (const sk of project.selected_sources) {
        nextStatus[sk] = 'completed';
      }
      patch.source_processing_status = nextStatus;
    }
    autoSave.schedule(patch, { flush: true });
    // 不再自动跳步：推进只走顶栏「下一步」一个入口，避免两个下一步打架
  };

  // 「孵化完成」阶段：孵化结果总览（七大核心信息类）
  const isCompleteStage = stage === 'complete';

  /** 孵化完成质量门检查（完成判定规则 v1.0：核心完整性 + 信息类 P0） */
  const checkReport = useMemo(() => checkIncubationCompleteness(project), [project]);

  const summary = useMemo(() => {
    const bp = project.blueprint;
    const gf = project.stage_contents.gold_finger?.fields ?? {};
    const ch = project.stage_contents.characters?.fields ?? {};
    const ol = project.stage_contents.outline?.fields ?? {};
    const genreText =
      bp.genre ||
      [channelName(bp.channel), bp.category].filter(Boolean).join(' · ') ||
      [bp.core_genres.join('、'), bp.key_tags.join('、')].filter(Boolean).join(' · ');
    const fieldSummary = (f: Record<string, string>) =>
      Object.values(f)
        .filter((v) => v && v.trim())
        .slice(0, 3)
        .map((v) => (v.length > 40 ? `${v.slice(0, 40)}…` : v))
        .join('；');
    const wv = project.stage_contents.world?.fields ?? {};
    if (bp.story_length === 'short') {
      return [
        { label: '短篇定位与标签', value: genreText },
        { label: '短篇标题', value: bp.title },
        { label: '开篇导语', value: bp.lead || bp.intro },
        { label: '核心人设与冲突', value: fieldSummary(ch) },
        { label: '节拍与反转大纲', value: fieldSummary(ol) },
      ];
    }
    const rows: Array<{ label: string; value: string }> = [
      { label: '分类与标签', value: genreText },
      { label: '书名', value: bp.title },
      { label: '作品简介', value: bp.intro },
      // 世界观：九项结构优先，兼容旧版 world_direction 草稿
      { label: '世界观', value: fieldSummary(wv) || bp.world_direction },
      { label: '金手指', value: fieldSummary(gf) },
      { label: '核心人设', value: fieldSummary(ch) },
      { label: '主线大纲', value: fieldSummary(ol) },
    ];
    return rows;
  }, [project.blueprint, project.stage_contents]);

  /** fields 型阶段（世界观/金手指/核心人设/主线大纲）不渲染通用草稿 */
  const isFieldsStage =
    stage === 'world' || stage === 'gold_finger' || stage === 'characters' || stage === 'outline';

  /** 联动重检提示（七大核心信息关联关系：修改 → 标记受影响模块，是否修改由用户决定） */
  const linkage = LINKAGE_CHECK_MAP[stage === 'source' ? 'category' : stage];
  const linkageText =
    linkage &&
    [
      // 短篇没有世界观/金手指步：联动提示不提不存在的模块，标签按短篇口径
      ...new Set(
        linkage.affected
          .filter((s) => !isShort || (s !== 'world' && s !== 'gold_finger'))
          .map((s) => stageLabel(s, project)),
      ),
      ...(isShort
        ? linkage.notes.map((n) => n.replace('金手指与主线', '冲突与反转').replace('违反世界铁则的剧情必须被阻断或补设定', '反转必须有前文伏笔支撑'))
        : linkage.notes),
    ].join(' · ');

  return (
    <section
      style={{
        flex: 1,
        minWidth: 0,
        display: 'flex',
        flexDirection: 'column',
        padding: '20px 24px 20px',
        overflowY: 'auto',
        gap: 14,
      }}
      aria-label={`当前阶段：${meta.label}`}
    >
      {/* 阶段标题区 */}
      <div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <span style={{ color: 'var(--ds-primary)', fontSize: 18 }}>{meta.icon}</span>
          <span style={{ fontSize: 17, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
            {meta.label}
          </span>
          {/* 双层标题合并：原内层「本次创作来源 (N)」的计数提到此处，避免重复一层标题 */}
          {stage === 'source' && (
            <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
              {sourceCount > 0 ? `已选 ${sourceCount} 个来源` : '未选择来源'}
            </span>
          )}
          <Tag
            color={
              checkStatus === 'confirmed' ? 'green'
                : checkStatus === 'content_only' ? 'blue'
                : checkStatus === 'in_progress' ? 'orange' : 'default'
            }
            style={{ margin: 0, fontSize: 11 }}
          >
            {checkStatus === 'confirmed' ? '已确认完成'
              : checkStatus === 'content_only' ? '已录入内容（未确认）'
              : checkStatus === 'in_progress' ? '进行中' : '未开始'}
          </Tag>
        </div>
        {meta.hint && (
          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 4 }}>
            {meta.hint}
          </div>
        )}
        {linkage && linkageText && (
          <div
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 7,
              marginTop: 8,
              padding: '6px 10px',
              borderRadius: 8,
              fontSize: 12,
              lineHeight: 1.6,
              color: 'var(--ds-primary)',
              background: 'var(--ds-accent-soft)',
              border: '1px dashed var(--ds-border)',
            }}
          >
            <LinkOutlined style={{ fontSize: 11, marginTop: 3 }} />
            <span>
              联动关系：修改后建议重检 →
              <span style={{ fontWeight: 500 }}>{linkageText}</span>
              <span style={{ opacity: 0.65 }}> · {moduleLayerName(stage)}</span>
            </span>
          </div>
        )}
      </div>

      {isCompleteStage ? (
        <>
          <Alert
            type={checkReport.passed && !aiBlocked ? 'success' : 'warning'}
            showIcon
            description={
              checkReport.passed && !aiBlocked
                ? isShort
                  ? '短篇核心设定检查已过。可在下方直接流式生成完整短篇成稿，并在线阅读、手动修改、单节重写、导出，或送编辑器继续改。'
                  : '各阶段内容检查已过。完成下方质量检查后，可一键创建正式作品并直接进入创作中心。'
                : `还有 ${(gateReasons ?? checkReport.blocking).length} 项检查没过：${(gateReasons ?? checkReport.blocking).map((r) => `${r.module}：${r.message}`).join('；')}。补齐前不能${isShort ? '生成完整成稿' : '标记完成或创建正式作品'}，点下方问题可直达修改。`
            }
            style={{ borderRadius: 10 }}
          />
          <div
            style={{
              borderRadius: 12,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-surface)',
              padding: '16px 18px',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
              <RocketOutlined style={{ color: 'var(--ds-primary)' }} />
              <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>
                孵化结果总览（摘要：每项只取前 3 格节选）
              </span>
            </div>
            {summary.every((r) => !r.value) ? (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={
                  <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                    蓝图暂未填写，可返回前面模块逐步完善
                  </span>
                }
              />
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {summary.map((row) => (
                  <div key={row.label} style={{ display: 'flex', gap: 10, fontSize: 13 }}>
                    <span
                      style={{
                        flex: '0 0 84px',
                        color: 'var(--ds-text-secondary)',
                        textAlign: 'right',
                      }}
                    >
                      {row.label}
                    </span>
                    <span style={{ flex: 1, color: 'var(--ds-text-primary)', whiteSpace: 'pre-wrap' }}>
                      {row.value || <span style={{ color: 'var(--ds-text-tertiary)' }}>—</span>}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
          {/* 作品孵化检查报告（完成判定规则 v1.0：核心完整性 + 信息类 P0；AI 类检查后续开放） */}
          <div
            style={{
              borderRadius: 12,
              border: checkReport.passed
                ? '1px solid var(--ds-success)'
                : '1px solid var(--ds-error)',
              background: 'var(--ds-surface)',
              padding: '16px 18px',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
              <SafetyCertificateOutlined style={{ color: checkReport.passed ? 'var(--ds-success)' : 'var(--ds-error)' }} />
              <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>
                作品孵化检查
              </span>
              <Tag color={checkReport.passed ? 'green' : 'red'} style={{ margin: 0, fontSize: 11 }}>
                {checkReport.passed
                  ? '✓ 可以完成孵化'
                  : `存在 ${checkReport.blocking.length} 项阻断问题`}
              </Tag>
              <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                扩展层留白 / 流派标签为空 / 配角不完整 = 合法留白，不阻断
              </span>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {checkReport.summary.map((m) => (
                <Tag
                  key={m.module}
                  color={m.ok ? 'green' : 'red'}
                  style={{ margin: 0, fontSize: 11.5 }}
                >
                  {m.module} {m.ok ? '✓' : '✕'}
                </Tag>
              ))}
            </div>
            {!checkReport.passed && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 10 }}>
                {checkReport.blocking.map((it, i) => (
                  <div
                    key={i}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 10,
                      fontSize: 12.5,
                      color: 'var(--ds-error)',
                      background: 'var(--ds-error-soft)',
                      borderRadius: 8,
                      padding: '7px 10px',
                    }}
                  >
                    <span>
                      ✕ {it.module}：{it.message}
                    </span>
                    <Button size="small" onClick={() => onGotoStage?.(uiStageForIssue(it), it.anchor)} style={{ fontSize: 12 }}>
                      直达修改
                    </Button>
                  </div>
                ))}
              </div>
            )}
            {checkReport.suggestions.length > 0 && (
              <div style={{ marginTop: 8, fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                建议（不阻断）：{checkReport.suggestions.map((s) => s.message).join('；')}
              </div>
            )}
          </div>
          {/* AI 质量检查长短篇都挂：failed 时长篇禁转书、短篇禁生成成稿 */}
          <AICheckPanel project={project} isDark={isDark} onStateChange={onAiCheckChange} autoSave={autoSave} />
          {!isShort && <ProseQualityPanel project={project} isDark={isDark} title="成品质感检查" autoSave={autoSave} />}
          {/* 短篇第 4 步：直接在孵化工作区内生成、阅读、修改与导出完整短篇成稿（不转正式作品）；长篇保留创建正式作品卡片 */}
          {isShort ? (
            <ShortDraftPanel
              project={project}
              isDark={isDark}
              autoSave={autoSave}
              gateReasons={gateReasons ?? checkReport.blocking}
              onGotoStage={onGotoStage}
              onSendToEditor={() => void handleCreateNovel()}
              sendingToEditor={creating}
              linkedNovelId={project.status === 'completed_linked' ? (project.linked_novel_id ?? undefined) : undefined}
            />
          ) : (
          <div
            style={{
              borderRadius: 12,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-accent-soft)',
              padding: '14px 18px',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
              <FileDoneOutlined style={{ color: 'var(--ds-primary)' }} />
              <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>
                创建正式作品
              </span>
              {project.status === 'completed_linked' && project.linked_novel_id && (
                <Tag color="green" style={{ margin: 0, fontSize: 11 }}>已关联正式作品</Tag>
              )}
            </div>
            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.7, marginBottom: 12 }}>
              书名、简介、分类标签、世界观、金手指、核心人设、主线大纲与创作规范将一次性写入正式作品
              （人物 / 世界观 / 大纲 / 创作规范可直接在创作中心查看），并创建空白第一章作为写作入口；
              孵化项目保留，可随时返回修改后重新创建。
              <div data-testid="convert-consequence" style={{ marginTop: 6 }}>{CONVERT_TO_NOVEL_CONSEQUENCE}。</div>
            </div>
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
              {(() => {
                const linked = project.status === 'completed_linked' && Boolean(project.linked_novel_id);
                return (
                  <Button
                    type="primary"
                    icon={<RocketOutlined />}
                    loading={creating}
                    disabled={!linked && (gateReasons ?? checkReport.blocking).length > 0}
                    title={!linked && (gateReasons ?? checkReport.blocking).length > 0 ? `检查没过：${(gateReasons ?? checkReport.blocking).map((r) => r.message).join('；')}` : undefined}
                    onClick={() => void handleCreateNovel()}
                    style={{ background: 'var(--ds-primary)', borderColor: 'var(--ds-primary)' }}
                  >
                    {linked ? '进入创作中心' : (gateReasons ?? checkReport.blocking).length > 0 ? `创建正式作品（${(gateReasons ?? checkReport.blocking).length} 项检查没过）` : '创建正式作品并进入创作中心'}
                  </Button>
                );
              })()}
              {project.status === 'completed_linked' && project.linked_novel_id && (
                <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                  已关联正式作品：再次创建会复用同一作品（幂等），不会生成第二本；孵化内容改动请到正式作品中同步。
                </span>
              )}
              {onCancelComplete && state === 'completed' && (
                <Button onClick={onCancelComplete}>取消孵化完成</Button>
              )}
            </div>
          </div>
          )}
        </>
      ) : (
        <>
          {/* 创作来源 + 书名与简介（整合在同一屏，书名/简介/封面紧接在来源下方） */}
          {(stage === 'source' || stage === 'category' || stage === 'title' || stage === 'intro') && (
            <>
              {/* 第 1 步五面板锚点导航：不用一路滚找面板，门禁问题也直达这里 */}
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', position: 'sticky', top: -20, zIndex: 5, background: 'var(--ds-canvas)', padding: '6px 0' }}>
                {[
                  ['inc-anchor-classification', isShort ? '定位与题材' : '分类与标签'],
                  ['inc-anchor-source', '创作来源'],
                  ['inc-anchor-title', isShort ? '标题' : '书名'],
                  ['inc-anchor-intro', isShort ? '导语' : '简介'],
                  ...(!isShort ? [['inc-anchor-cover', '封面']] : []),
                ].map(([anchor, label]) => (
                  <Button
                    key={anchor}
                    size="small"
                    onClick={() => document.getElementById(anchor)?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
                    style={{ borderRadius: 999, fontSize: 12 }}
                  >
                    {label}
                  </Button>
                ))}
              </div>
              <div id="inc-anchor-classification"><ClassificationPanel project={project} isDark={isDark} autoSave={autoSave} /></div>
              <div id="inc-anchor-source">
                <SourceStagePanel
                  project={project}
                  isDark={isDark}
                  autoSave={autoSave}
                  onNavigate={onGotoStage}
                  activeSourceKey={activeSourceKey}
                  onSourceCountChange={setSourceCount}
                />
              </div>
              <div id="inc-anchor-title"><TitlePanel project={project} isDark={isDark} autoSave={autoSave} /></div>
              <div id="inc-anchor-intro"><IntroPanel project={project} isDark={isDark} autoSave={autoSave} /></div>
              {!isShort && <div id="inc-anchor-cover"><CoverPanel project={project} isDark={isDark} autoSave={autoSave} /></div>}
            </>
          )}
          {/* 世界观：九项结构框架（世界认知与叙事系统设计） */}
          {stage === 'world' && <WorldViewPanel project={project} isDark={isDark} autoSave={autoSave} />}
          {/* 金手指 / 核心人设 / 主线大纲：模块框架（分区字段） */}
          {stage === 'gold_finger' && <GoldFingerPanel project={project} isDark={isDark} autoSave={autoSave} />}
          {stage === 'characters' && <CharactersPanel project={project} isDark={isDark} autoSave={autoSave} />}
          {stage === 'outline' && <OutlinePanel project={project} isDark={isDark} autoSave={autoSave} />}
          {/* 统一 AI 助手写回的阶段草稿必须看得见：此前写 draft 但 fields 面板不渲染，等于写进黑洞 */}
          {draft.trim() && (
            <div style={{ borderRadius: 10, border: '1px dashed var(--ds-border)', padding: '10px 12px', background: 'var(--ds-surface)' }}>
              <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6, color: 'var(--ds-text-primary)' }}>
                阶段草稿（AI 助手写回 / 备忘，可直接改，自动保存）
              </div>
              <Input.TextArea
                value={draft}
                onChange={(e) => handleDraftChange(e.target.value)}
                autoSize={{ minRows: 3, maxRows: 12 }}
                style={{ fontSize: 13, lineHeight: 1.8 }}
              />
            </div>
          )}
          {/* 通用草稿编辑区（创作来源 / 世界观容器；具体字段后续阶段定义） */}
          {!isFieldsStage && stage !== 'category' && stage !== 'title' && stage !== 'intro' && stage !== 'source' && (
            <Input.TextArea
              value={draft}
              onChange={(e) => handleDraftChange(e.target.value)}
              placeholder={
                stage === 'source'
                  ? '记录本次创作的整体构思与备忘…\n内容自动保存，可随时返回修改。'
                  : `在此填写「${meta.label}」的内容…\n内容自动保存，可随时返回修改。`
              }
              autoSize={{ minRows: 9, maxRows: 22 }}
              style={{
                borderRadius: 10,
                fontSize: 13.5,
                lineHeight: 1.8,
                background: 'var(--ds-surface)',
                color: 'var(--ds-text-primary)',
                borderColor: 'var(--ds-border)',
              }}
            />
          )}
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Button
              type="primary"
              icon={state === 'completed' ? <UndoOutlined /> : <CheckOutlined />}
              onClick={handleToggleComplete}
              style={{ background: 'var(--ds-primary)', borderColor: 'var(--ds-primary)' }}
            >
              {state === 'completed' ? '重新打开（取消确认）'
                : checkStatus === 'content_only' ? '确认本阶段完成' : '标记本阶段完成'}
            </Button>
            {blueprintField && draft.trim().length > 0 && (
              <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                {synced ? '已自动同步到作品设定' : '改动会自动同步到作品设定'}
              </span>
            )}
            {synced && <CheckCircleFilled style={{ color: 'var(--ds-success)', fontSize: 14 }} />}
          </div>
        </>
      )}

      <Divider style={{ margin: '6px 0 0', borderColor: 'var(--ds-border)' }} />
      <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
        切换阶段、来源或离开页面时，当前内容都会自动保存。AI 分析/检查/生成/优化能力贯穿全部模块。
      </div>
    </section>
  );
};

export default CurrentStageWorkspace;

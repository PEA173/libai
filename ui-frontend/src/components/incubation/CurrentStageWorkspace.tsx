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
  SyncOutlined,
  CheckCircleFilled,
  RocketOutlined,
  LinkOutlined,
  SafetyCertificateOutlined,
  FileDoneOutlined,
} from '@ant-design/icons';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import { INCUBATION_STAGE_MAP, stageLabel, stageState } from '@/constants/incubationStages';
import { LINKAGE_CHECK_MAP, moduleLayerName } from '@/constants/incubationRelations';
import { checkIncubationCompleteness } from '@/utils/incubationCheck';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { novelApi } from '@/api/novel';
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
import SourceStagePanel from '@/components/incubation/SourceStagePanel';
import AICheckPanel, { type AiCheckUiState } from '@/components/incubation/AICheckPanel';
import ProseQualityPanel from '@/components/incubation/ProseQualityPanel';
import { channelName } from '@/constants/creationLexicon';

interface CurrentStageWorkspaceProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
  /** 跳转指定阶段（孵化检查报告「前往修复」入口） */
  onGotoStage?: (stage: IncubationStageKey) => void;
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
}) => {
  const stage = project.current_stage;
  const meta = INCUBATION_STAGE_MAP[stage];
  const state = stageState(project.stage_progress, stage);
  const navigate = useNavigate();
  const updateProject = useIncubationStore((s) => s.updateProject);
  // 使用根部全局 <App> 的 message 上下文，避免页面被 <KeepAlive> 冻结后本地 contextHolder 定时器停摆导致提示条永久挂死
  const { message: messageApi } = AntdApp.useApp();

  // 本地草稿（受控输入，落库由自动保存接管；fields 型面板不在此渲染）
  const [draft, setDraft] = useState(project.stage_contents[stage]?.draft ?? '');
  useEffect(() => {
    setDraft(project.stage_contents[stage]?.draft ?? '');
  }, [project, stage]);

  /** 孵化完成 → 创建正式作品（携带全部孵化成果，后端事务写入各领域表） */
  const [creating, setCreating] = useState(false);
  /** 短篇一键生成全稿状态 */
  const [generatingShortDraft, setGeneratingShortDraft] = useState(false);
  const [shortDraftStatus, setShortDraftStatus] = useState<{ percent: number; message: string } | null>(null);
  const shortDraftAbortRef = React.useRef<AbortController | null>(null);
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
    if (!checkReport.passed || aiBlocked) {
      messageApi.info({ key: toastKey, content: '正在携带现有孵化资产直接创建正式作品...' });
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

  /** 短篇一键生成全稿：自动创建/关联短篇作品 → 逐节流式生成完整正文并落库 → 直接进入编辑器 */
  const handleGenerateFullShortDraft = async () => {
    if (!project || generatingShortDraft) return;
    setGeneratingShortDraft(true);
    setShortDraftStatus({ percent: 3, message: '正在创建短篇作品并初始化写作上下文...' });
    const controller = new AbortController();
    shortDraftAbortRef.current = controller;
    try {
      const novelId = await ensureFormalNovel(false);
      const bp = project.blueprint || ({} as any);
      const resp = await fetch('/api/incubate/generate-short-draft', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          novel_id: novelId,
          title: bp.title || project.project_name || '未命名短篇',
          genre: bp.genre || `短篇-${bp.category || '短篇'}`,
          word_count_tier: bp.word_count_tier || '1w_3w',
          intro: bp.intro || stageContentText(project, 'intro') || '',
          characters: stageContentText(project, 'characters') || bp.character_direction || '',
          outline: stageContentText(project, 'outline') || bp.plot_direction || '',
        }),
      });
      if (!resp.ok || !resp.body) {
        throw new Error(`服务响应异常 (${resp.status})`);
      }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buf = '';
      let finalWords = 0;
      let finalChapters = 0;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const blocks = buf.split('\n\n');
        buf = blocks.pop() || '';
        for (const blk of blocks) {
          const lines = blk.split('\n');
          let ev = 'message';
          const dataLines: string[] = [];
          for (const ln of lines) {
            if (ln.startsWith('event:')) ev = ln.slice(6).trim();
            else if (ln.startsWith('data:')) dataLines.push(ln.slice(5).trim());
          }
          if (!dataLines.length) continue;
          let payload: any;
          try {
            payload = JSON.parse(dataLines.join('\n'));
          } catch {
            continue;
          }
          if (ev === 'progress') {
            setShortDraftStatus({
              percent: Number(payload.percent || 10),
              message: String(payload.message || '正在生成短篇正文...'),
            });
          } else if (ev === 'done') {
            finalWords = Number(payload.word_count || 0);
            finalChapters = Number(payload.chapters || 0);
            setShortDraftStatus({ percent: 100, message: String(payload.message || '短篇全稿生成完成') });
          } else if (ev === 'error') {
            throw new Error(String(payload.message || '生成失败，请稍后重试'));
          }
        }
      }
      // 刷新书架作品字数与章节数
      const curNovels = useNovelStore.getState().novels;
      useNovelStore.getState().setNovels(
        curNovels.map((n) =>
          String(n.id) === novelId
            ? { ...n, wordCount: finalWords || n.wordCount, chapterCount: finalChapters || n.chapterCount }
            : n,
        ),
      );
      messageApi.success(`短篇全稿已生成（${finalChapters} 节，约 ${finalWords} 字），正在进入创作中心`);
      navigate(`/chapters/${novelId}`);
    } catch (err: any) {
      if (err?.name === 'AbortError') {
        messageApi.info('已停止生成短篇全稿（已生成章节已自动保存）');
      } else {
        console.error('一键生成短篇全稿失败:', err);
        messageApi.error(err instanceof Error ? err.message : '短篇全稿生成失败，请稍后重试');
      }
    } finally {
      setGeneratingShortDraft(false);
      shortDraftAbortRef.current = null;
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
    // 首次编辑自动标记「进行中」（三态自动推进）
    if (state === 'not_started') {
      autoSave.schedule({ stage_progress: { ...project.stage_progress, [stage]: 'in_progress' } });
    }
  };

  const handleToggleComplete = () => {
    autoSave.schedule(
      {
        stage_progress: {
          ...project.stage_progress,
          [stage]: state === 'completed' ? 'in_progress' : 'completed',
        },
      },
      { flush: true }
    );
  };

  const handleSyncBlueprint = () => {
    if (!blueprintField || !draft.trim()) return;
    // 仅携带被修改的蓝图字段（store 嵌套合并），不触碰其他字段
    const patch = { [blueprintField]: draft.trim() } as unknown as IncubationProject['blueprint'];
    autoSave.schedule({ blueprint: patch }, { flush: true });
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
  const linkage = LINKAGE_CHECK_MAP[stage];
  const linkageText =
    linkage &&
    [
      // 受影响模块 label 去重（'intro' 已并入「书名与简介」，经 stageLabel 统一显示名）
      ...new Set(linkage.affected.map((s) => stageLabel(s))),
      ...linkage.notes,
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
              state === 'completed' ? 'green' : state === 'in_progress' ? 'orange' : 'default'
            }
            style={{ margin: 0, fontSize: 11 }}
          >
            {state === 'completed' ? '已完成' : state === 'in_progress' ? '进行中' : '未开始'}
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
            type="success"
            showIcon
            description="各阶段内容已汇总为完整创作蓝图。完成下方质量检查后，可一键创建正式作品并直接进入创作中心。"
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
                孵化结果总览（作品创作蓝图）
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
                    <Button size="small" onClick={() => onGotoStage?.(it.stage)} style={{ fontSize: 12 }}>
                      前往修复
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
          {/* AI 质量检查（完成质量门第二道门：跨模块一致性/商业潜力/创新度/冲突检测） */}
          <AICheckPanel project={project} isDark={isDark} onStateChange={onAiCheckChange} />
          {/* 第三道门：质感黄牌。前两道门查"填没填"和"自不自洽"，这一条查"新不新、实不实"，
              只提示不阻断（0 token 本地算，所以随时可以重跑） */}
          <ProseQualityPanel project={project} isDark={isDark} title="成品质感检查" />
          {/* 孵化完成 → 创建正式作品（闭环出口：孵化成果一次性落地为正式作品） */}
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
            </div>
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
              {project.blueprint?.story_length === 'short' && (
                <Button
                  type="primary"
                  icon={<RocketOutlined />}
                  loading={generatingShortDraft}
                  disabled={creating}
                  onClick={() => void handleGenerateFullShortDraft()}
                  style={{ background: 'var(--ds-primary)', borderColor: 'var(--ds-primary)' }}
                >
                  {generatingShortDraft ? '正在生成短篇全稿...' : '一键生成短篇全稿'}
                </Button>
              )}
              {generatingShortDraft && (
                <Button size="small" onClick={() => shortDraftAbortRef.current?.abort()}>
                  停止生成
                </Button>
              )}
              {(() => {
                const linked = project.status === 'completed_linked' && Boolean(project.linked_novel_id);
                const isShort = project.blueprint?.story_length === 'short';
                return (
                  <Button
                    type={isShort ? 'default' : 'primary'}
                    icon={<RocketOutlined />}
                    loading={creating}
                    disabled={generatingShortDraft}
                    onClick={() => void handleCreateNovel()}
                    style={isShort ? undefined : { background: 'var(--ds-primary)', borderColor: 'var(--ds-primary)' }}
                  >
                    {linked ? '进入创作中心' : (isShort ? '仅创建空白短篇作品' : '创建正式作品并进入创作中心')}
                  </Button>
                );
              })()}
              {project.status === 'completed_linked' && project.linked_novel_id && (
                <Button loading={creating} disabled={generatingShortDraft} onClick={() => void handleCreateNovel(true)}>
                  以最新孵化内容重新创建作品
                </Button>
              )}
            </div>
            {shortDraftStatus && (
              <div style={{ marginTop: 10, fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                <div style={{ marginBottom: 4 }}>{shortDraftStatus.message}（{shortDraftStatus.percent}%）</div>
                <div style={{ height: 6, borderRadius: 99, background: 'var(--ds-border)', overflow: 'hidden' }}>
                  <div
                    style={{
                      width: `${shortDraftStatus.percent}%`,
                      height: '100%',
                      background: 'var(--ds-primary)',
                      transition: 'width 0.3s ease',
                    }}
                  />
                </div>
              </div>
            )}
          </div>
        </>
      ) : (
        <>
          {/* 创作来源：分类与标签（置顶，含选题探索）+ 百书熔炉/我的灵感 + 全自动孵化 */}
          {(stage === 'source' || stage === 'category') && (
            <>
              <ClassificationPanel project={project} isDark={isDark} autoSave={autoSave} />
              <SourceStagePanel
                project={project}
                isDark={isDark}
                autoSave={autoSave}
                onNavigate={onGotoStage}
                activeSourceKey={activeSourceKey}
                onSourceCountChange={setSourceCount}
              />
            </>
          )}
          {/* 书名与简介（合并阶段）：两个面板同屏，商业承诺一起定；封面制作挂尾部（前置：书名+作者名） */}
          {stage === 'title' && (
            <>
              <TitlePanel project={project} isDark={isDark} autoSave={autoSave} />
              <IntroPanel project={project} isDark={isDark} autoSave={autoSave} />
              <CoverPanel project={project} isDark={isDark} autoSave={autoSave} />
            </>
          )}
          {/* 世界观：九项结构框架（世界认知与叙事系统设计） */}
          {stage === 'world' && <WorldViewPanel project={project} isDark={isDark} autoSave={autoSave} />}
          {/* 金手指 / 核心人设 / 主线大纲：模块框架（分区字段） */}
          {stage === 'gold_finger' && <GoldFingerPanel project={project} isDark={isDark} autoSave={autoSave} />}
          {stage === 'characters' && <CharactersPanel project={project} isDark={isDark} autoSave={autoSave} />}
          {stage === 'outline' && <OutlinePanel project={project} isDark={isDark} autoSave={autoSave} />}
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
              {state === 'completed' ? '重新打开（取消完成）' : '标记本阶段完成'}
            </Button>
            {blueprintField && draft.trim().length > 0 && (
              <Button icon={<SyncOutlined />} onClick={handleSyncBlueprint}>
                {synced ? '已同步至作品蓝图' : '同步至作品蓝图'}
              </Button>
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

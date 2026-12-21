/**
 * IncubationWorkspace - 作品孵化中心（spec 一/二）
 *
 * 长期工作区布局（spec 三）：
 *   顶部项目栏 → 阶段进度导航 → 三栏（来源资料 | 当前阶段工作区 | AI助手）
 *   → 作品当前蓝图 → 底部操作栏（上一步 / 保存状态 / 下一步）
 *
 * 状态规则：
 * - 自动保存：唯一 autoSave 实例贯穿全局，所有编辑统一防抖落库；
 * - 恢复（spec 十三）：按 project.current_stage 打开上次有效位置，
 *   所有阶段内容 / 来源 / AI 内容 / 蓝图均随项目持久化；
 * - 入口归一化：未确认来源 → 回来源选择；来源处理中直入 → 提升为工作区。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { App as AntdApp, Spin, Result, Button, Modal, Input } from 'antd';
import { Link } from 'react-router-dom';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { projectDisplayName } from '@/components/incubation/projectDelete';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { useIncubationProject } from '@/hooks/useIncubationProject';
import { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import type { AiCheckUiState } from '@/components/incubation/AICheckPanel';
import { stageState, stagesForProject, stageMetaForProject } from '@/constants/incubationStages';
import { useScreenRegistration } from '@/stores/useScreenRegistryStore';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import IncubationHeader from '@/components/incubation/IncubationHeader';
import { PageCrumbBar, ToolbarActions } from '@/components/layout/WorkbenchToolbar';
import ProjectActionMenu from '@/components/incubation/ProjectActionMenu';
import IncubationProgress from '@/components/incubation/IncubationProgress';
import CurrentStageWorkspace from '@/components/incubation/CurrentStageWorkspace';
import { useIncubationAIAdapter } from './hooks/useIncubationAIAdapter';
import { IncubationStageActions } from '@/components/incubation/IncubationFooter';
import { checkIncubationCompleteness } from '@/utils/incubationCheck';
import { aiGateStateOf, gateDecision, stageBlockingIssues } from '@/utils/incubationGate';
import { shouldAutoCompleteStage } from '@/utils/incubationAdaptive';
import { stageCheckStatus } from '@/utils/stageFlow';
import SourcePositioningCard, { isPositioningComplete } from '@/components/incubation/SourcePositioningCard';
import { channelName } from '@/constants/creationLexicon';
import type { ChannelKey } from '@/constants/creationLexicon';
// 注意：ProjectBlueprint 是底部蓝图条组件，蓝图数据类型用别名引入避免重名
import type { ProjectBlueprint as BlueprintData } from '@/types/incubation';
import { KeepAlive } from 'react-activation';
import SafeErrorBoundary from '@/components/SafeErrorBoundary';
import { IncubationPluginWidgets } from '@/components/plugins/IncubationPluginWidgets';

function IncubationWorkspaceInner() {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const { project, loading } = useIncubationProject(projectId);
  const { theme } = useSettingsStore();
  const isDark = theme === 'dark';
  const { status, schedule, flushNow, retry } = useAutoSaveIncubation(projectId ?? '');
  const { message: messageApi } = AntdApp.useApp();

  const renameProject = useIncubationStore((s) => s.renameProject);
  const duplicateProject = useIncubationStore((s) => s.duplicateProject);
  const archiveProject = useIncubationStore((s) => s.archiveProject);
  const deleteProject = useIncubationStore((s) => s.deleteProject);
  const updateProject = useIncubationStore((s) => s.updateProject);
  // 阶段 3（合三为一）：注册孵化工作区上下文适配器到唯一统一 AI 助手
  useIncubationAIAdapter({ project, updateProject });
  // Aris 画面登记：当前孵化到哪一步（只记阶段，不记内容）
  useScreenRegistration('incubation-stage', project ? {
    label: '孵化阶段',
    /* 项目名只在 Aris 合并胶囊出现一次，登记里不再重复（2026-12-21 头部去重） */
    detail: stageMetaForProject(project.current_stage, project).label,
  } : null);
  const loadError = useIncubationStore((s) => s.loadError);
  const loadProjects = useIncubationStore((s) => s.loadProjects);
  const projectCount = useIncubationStore((s) => s.projects.length);

  const [renameOpen, setRenameOpen] = useState(false);
  const [renameDraft, setRenameDraft] = useState('');

  /** 补全过程中的本地草稿（落库异步，界面需即时响应） */
  const [positionDraft, setPositionDraft] = useState<{
    story_length?: 'long' | 'short';
    word_count_tier?: 'under_1w' | '1w_3w' | '3w_8w';
    short_target_words?: number;
    short_section_count?: number;
    channel: ChannelKey | '';
    category: string;
  }>(() => ({
    story_length: project?.blueprint?.story_length || 'long',
    word_count_tier: project?.blueprint?.word_count_tier || '1w_3w',
    short_target_words: project?.blueprint?.short_target_words || 12000,
    short_section_count: project?.blueprint?.short_section_count || 8,
    channel: project?.blueprint?.channel || '',
    category: project?.blueprint?.category || '',
  }));

  // 切换孵化项目时重置定位草稿
  useEffect(() => {
    setPositionDraft({
      story_length: project?.blueprint?.story_length || 'long',
      word_count_tier: project?.blueprint?.word_count_tier || '1w_3w',
      short_target_words: project?.blueprint?.short_target_words || 12000,
      short_section_count: project?.blueprint?.short_section_count || 8,
      channel: project?.blueprint?.channel || '',
      category: project?.blueprint?.category || '',
    });
  }, [
    project?.project_id,
    project?.blueprint?.story_length,
    project?.blueprint?.word_count_tier,
    project?.blueprint?.short_target_words,
    project?.blueprint?.short_section_count,
    project?.blueprint?.channel,
    project?.blueprint?.category,
  ]);

  /**
   * 孵化定位（频道+分类）是工作区的前置条件：缺失时阻断，先补全。
   * 旧项目（创建于前置条件上线之前）在此强制补全，保证后续
   * AI 锚点 / 抽卡 / 扫榜 / 质量检查都有明确的市场定位基准。
   */
  const positioningMissing =
    Boolean(project) &&
    !isPositioningComplete(project?.blueprint) &&
    !isPositioningComplete(positionDraft);
  /* 嵌入式 AI 面板让位安全阀：定位缺失分支不挂载嵌入式 AI 面板，若用户之前开了面板，
     embeddedOpen 残留会让壳体让位却没有面板（右侧大片空白）——此处强制收起。
     组件卸载同样复位，避免跨页残留（进页面默认收起，由悬浮按钮展开）。 */
  const setEmbeddedOpen = useGlobalAIAssistantStore((s) => s.setEmbeddedOpen);
  useEffect(() => {
    if (positioningMissing) setEmbeddedOpen(false);
  }, [positioningMissing, setEmbeddedOpen]);
  useEffect(() => () => setEmbeddedOpen(false), [setEmbeddedOpen]);
  const handlePositioningChange = async (patch: {
    story_length?: 'long' | 'short';
    word_count_tier?: 'under_1w' | '1w_3w' | '3w_8w';
    short_target_words?: number;
    short_section_count?: number;
    channel: ChannelKey | '';
    category: string;
  }) => {
    if (!project) return;
    const nextLength = patch.story_length || 'long';
    const nextTier = nextLength === 'short' ? (patch.word_count_tier || '1w_3w') : undefined;
    const nextShortWords = nextLength === 'short' ? (patch.short_target_words || positionDraft.short_target_words || 12000) : undefined;
    const nextShortSections = nextLength === 'short' ? (patch.short_section_count || positionDraft.short_section_count || 8) : undefined;
    setPositionDraft({
      ...patch,
      story_length: nextLength,
      word_count_tier: nextTier,
      short_target_words: nextShortWords,
      short_section_count: nextShortSections,
    });
    await updateProject(project.project_id, {
      // 定位也是保存：不带 last_saved_at 顶栏会一直显示「尚未保存」，与实际已落库不符
      last_saved_at: new Date().toISOString(),
      // 只提交定位键：spread 整份蓝图会在同一防抖窗口里盖掉别的面板刚写入的字段
      blueprint: {
        story_length: nextLength,
        word_count_tier: nextTier,
        short_target_words: nextShortWords,
        short_section_count: nextShortSections,
        channel: patch.channel,
        category: patch.category,
        genre:
          nextLength === 'short'
            ? (patch.category ? `短篇-${patch.category}` : '')
            : (patch.channel && patch.category
                ? `${channelName(patch.channel as ChannelKey)}-${patch.category}`
                : ''),
      },
    });
  };

  /** 入口归一化：来源与定位在左侧面板内直接管理（来源选择页已删除），工作区始终可停留 */
  useEffect(() => {
    if (loading || !project) return;
    if (project.current_step !== 'workspace' && project.current_step !== 'incubation_complete') {
      // 打开项目不等于开始创作：只归一化 current_step，不把 not_started 刷成 in_progress
      schedule({ current_step: 'workspace' }, { flush: true });
    }
    // 短篇旧数据停在 world/gold_finger（短篇无此步）：归一化到人设步，下一步不再无反应
    if (
      project.blueprint?.story_length === 'short' &&
      (project.current_stage === 'world' || project.current_stage === 'gold_finger')
    ) {
      schedule({ current_stage: 'characters' }, { flush: true });
    }
  }, [loading, project, navigate, schedule]);

  /** 切换阶段：先保存当前编辑，再记录新位置；未开始阶段自动转为进行中 */
  const [focusAnchor, setFocusAnchor] = useState<string | null>(null);
  const handleNavigate = useCallback(
    (stage: IncubationStageKey, anchor?: string) => {
      if (!project) return;
      const targetStage: IncubationStageKey =
        stage === 'category' || stage === 'title' || stage === 'intro' ? 'source' : stage;
      // 定位门不可绕：定位未齐时顶栏/步骤条/菜单都不能跳去别的步
      if (positioningMissing && targetStage !== 'source') {
        messageApi.warning('先补全定位（长篇频道+分类 / 短篇题材），再进入后续步骤');
        return;
      }
      if (anchor) setFocusAnchor(anchor);
      const patch: Partial<IncubationProject> = { current_stage: targetStage };
      const progress = { ...project.stage_progress };
      if (stageState(project.stage_progress, targetStage) === 'not_started') {
        progress[targetStage] = 'in_progress';
      }
      // 批4C 自适应：向前推进且本阶段有内容、检查无阻断时自动确认完成，
      // 不再要求先点「确认本阶段完成」再点「下一步」；有阻断绝不自动（blocking 不回退）。
      const order = stagesForProject(project).map((s) => s.key);
      const cur = project.current_stage;
      const movingForward = order.indexOf(targetStage) > order.indexOf(cur);
      const curStatus = stageCheckStatus(project, cur);
      if (shouldAutoCompleteStage({
        hasContent: curStatus === 'content_only' || curStatus === 'confirmed',
        blockingCount: stageBlockingIssues(project, cur).length,
        alreadyCompleted: stageState(project.stage_progress, cur) === 'completed',
        movingForward,
      })) {
        progress[cur] = 'completed';
        if ((cur === 'source' || cur === 'category') && project.selected_sources?.length) {
          const nextStatus = { ...(project.source_processing_status ?? {}) };
          for (const sk of project.selected_sources) nextStatus[sk] = 'completed';
          patch.source_processing_status = nextStatus;
        }
      }
      if (JSON.stringify(progress) !== JSON.stringify(project.stage_progress)) {
        patch.stage_progress = progress;
      }
      schedule(patch, { flush: true });
    },
    [project, schedule, positioningMissing, messageApi]
  );

  /** 「孵化完成」阶段：标记完成 → 先过质量门（机械检查 + AI 检查），阻断则不执行 */
  const checkReport = useMemo(
    () => (project ? checkIncubationCompleteness(project) : null),
    [project]
  );

  /** AI 质量检查状态（Phase 7：机械 + AI + 用户确认 = 完成孵化；AI 未执行/不可用不阻断） */
  const [aiCheckState, setAiCheckState] = useState<AiCheckUiState>('idle');
  // AI 结论以落盘记录 + 内容指纹为准：刷新恢复，改过内容旧结论失效（stale 不阻断也不冒充）
  const persistedAiState = project ? aiGateStateOf(project) : 'idle';
  const effectiveAiState: AiCheckUiState =
    aiCheckState === 'pending' ? 'pending' : persistedAiState === 'stale' ? 'idle' : persistedAiState;
  const aiBlocked = effectiveAiState === 'failed';
  const gate = project ? gateDecision(project, effectiveAiState) : null;
  const canComplete = Boolean(gate?.allowed);

  const handleMarkComplete = useCallback(() => {
    if (!project) return;
    // 门禁硬阻断：blocking / AI 质检 failed 时禁止标记完成，逐项明示
    const decision = gateDecision(project, effectiveAiState);
    if (!decision.allowed) {
      messageApi.error(
        `还有 ${decision.reasons.length} 项检查没过，不能标记完成：${decision.reasons.map((r) => `${r.module}：${r.message}`).join('；')}`,
      );
      return;
    }
    schedule(
      {
        stage_progress: { ...project.stage_progress, complete: 'completed' },
        status: project.status === 'completed_linked' ? 'completed_linked' : 'completed_pending',
        current_step: 'incubation_complete',
      },
      { flush: true }
    );
    messageApi.success(project.status === 'completed_linked' ? '已标记孵化完成，关联作品不变' : '已标记孵化完成。还没建正式作品——点「立项开写/转为正式作品」才会建书');
  }, [project, effectiveAiState, schedule, messageApi]);

  const handleCancelComplete = useCallback(() => {
    if (!project) return;
    schedule(
      {
        stage_progress: { ...project.stage_progress, complete: 'in_progress' },
        // 取消完成就回到进行中；已关联作品的关联不解绑，但徽章不再报已完成
        status: 'in_progress',
        current_step: 'workspace',
      },
      { flush: true }
    );
    messageApi.info(project.linked_novel_id ? '已取消完成标记（已关联的作品保留），改完需重新标记完成' : '已取消孵化完成标记，可继续修改');
  }, [project, schedule, messageApi]);

  const handleRename = useCallback(() => {
    setRenameDraft(project?.project_name ?? '');
    setRenameOpen(true);
  }, [project]);

  const confirmRename = useCallback(async () => {
    if (project && renameDraft.trim()) {
      await renameProject(project.project_id, renameDraft.trim());
      messageApi.success('项目已重命名');
    }
    setRenameOpen(false);
  }, [project, renameDraft, renameProject, messageApi]);

  const handleDuplicate = useCallback(async () => {
    if (!project) return;
    const copy = await duplicateProject(project.project_id);
    if (copy) messageApi.success(`已复制为「${projectDisplayName(copy)}」`);
  }, [project, duplicateProject, messageApi]);

  const handleToggleArchive = useCallback(async () => {
    if (!project) return;
    await archiveProject(project.project_id, !project.archived);
    messageApi.success(project.archived ? '已取消归档' : '已归档');
  }, [project, archiveProject, messageApi]);

  const handleDelete = useCallback(async () => {
    if (!project) return;
    await deleteProject(project.project_id);
    messageApi.success(`已删除孵化项目「${projectDisplayName(project)}」`);
    navigate('/');
  }, [project, deleteProject, messageApi, navigate]);

  // 同上：加载态也不该按视口算高度，否则它自己就把内容区撑高、壳开始滚
  if (loading) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, alignItems: 'center', justifyContent: 'center', height: '100%' }}>
        <Spin size="large" />
        <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>正在打开孵化项目…</div>
      </div>
    );
  }

  if (!project) {
    // 三种情况分开说清楚：读取失败（可重试）/ 库为空（数据可能被浏览器清除）/ 库里有数据但没有这个项目
    const notFoundTitle = loadError
      ? '孵化项目读取失败'
      : projectCount === 0
        ? '本地项目库为空'
        : '孵化项目不存在';
    const notFoundSub = loadError
      ? `${loadError}（本次加载到 ${projectCount} 个项目）。多为浏览器回收了本地数据库连接，点击重试即可恢复。`
      : projectCount === 0
        ? '本地数据库中没有读到任何孵化项目——数据可能已被浏览器清除，请勿清理浏览器站点数据，并到书架页确认'
        : `本地库中有 ${projectCount} 个项目，但没有当前这个（可能已被删除），请返回书架确认`;
    return (
      <div style={{ maxWidth: 720, margin: '0 auto', padding: '48px 16px' }}>
        <Result
          status="404"
          title={notFoundTitle}
          subTitle={notFoundSub}
          extra={
            <>
              {loadError && (
                <Button type="primary" onClick={() => loadProjects()}>
                  重试读取
                </Button>
              )}
              <Link to="/">
                <Button>返回书架</Button>
              </Link>
            </>
          }
        />
      </div>
    );
  }

  return (
    <KeepAlive id={`incubation-${project.project_id}`} when saveScrollPosition>
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        // 高度交给壳的内容区给：这里原来写死 calc(100vh - 88px)（顶栏56 + 底栏32），
        // 壳的尺寸一改（顶栏 35 + 标签行 32 + 面包屑行 32 + 底栏 32 = 131）它就高出 43px，
        // 于是壳的 main 自己滚起来 → 整页上下滚，而不是只有中间栏滚。
        // 页面不该知道壳的几何；100% 就是"占满内容区，不多不少"。
        height: '100%',
        background: 'var(--ds-canvas)',
        overflow: 'hidden',
      }}
    >
      {/* 这条 32px 行分两端（与书架页同一套壳语义）：
          左 = 身份段（返回 / 书名 / 频道·分类 / 状态），桥进面包屑文字那段；
          右 = 动作段，走壳的右侧工具槽 .ds-toolbar-host。
          以前两段都塞在左组里：左组是内容宽（实测 968/1128），
          所以 rightSlot 上的 marginLeft:auto 只在 968 内部生效，
          动作簇停在 x=427、右端空着 148px 却全挤在左边——这就是"看着难受"的根因。 */}
      <PageCrumbBar>
        <IncubationHeader project={project} isDark={isDark} />
      </PageCrumbBar>
      <ToolbarActions>
        <IncubationStageActions project={project} isDark={isDark} autoSave={{ status, schedule, flushNow, retry }} onNavigate={handleNavigate} onMarkComplete={handleMarkComplete} onCancelComplete={handleCancelComplete} canComplete={canComplete} report={checkReport} gateReasons={gate?.reasons ?? []} positioningLocked={positioningMissing} />
        <ProjectActionMenu
          project={project}
          isDark={isDark}
          variant="workspace"
          onResume={() => handleNavigate(project.current_stage)}
          onOpenNovel={() => project.linked_novel_id && navigate(`/chapters/${project.linked_novel_id}`)}
          onViewMaterial={() => handleNavigate('source')}
          onRename={handleRename}
          onDuplicate={handleDuplicate}
          onToggleArchive={handleToggleArchive}
          onDelete={handleDelete}
        />
      </ToolbarActions>
      <IncubationProgress
        project={project}
        isDark={isDark}
        currentStage={project.current_stage}
        onSelect={handleNavigate}
        locked={positioningMissing}
      />
      <div style={{ flex: 1, minHeight: 0, display: 'flex' }}>
        {/* 孵化定位缺失（旧项目）：阻断工作区，先补全频道与分类 */}
        {positioningMissing ? (
          <div
            style={{
              flex: 1,
              minWidth: 0,
              overflowY: 'auto',
              padding: '28px 24px',
              display: 'flex',
              flexDirection: 'column',
              gap: 14,
            }}
          >
            <SourcePositioningCard
              isDark={isDark}
              blueprint={
                {
                  ...(project.blueprint || {}),
                  story_length: positionDraft.story_length,
                  word_count_tier: positionDraft.word_count_tier,
                  short_target_words: positionDraft.short_target_words,
                  short_section_count: positionDraft.short_section_count,
                  channel: positionDraft.channel,
                  category: positionDraft.category,
                } as BlueprintData
              }
              onChange={handlePositioningChange}
              showValidation
            />
          </div>
        ) : (
          <div style={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
            <div style={{ flex: 1, minHeight: 0, display: 'flex' }}>
              <CurrentStageWorkspace
                project={project}
                isDark={isDark}
                autoSave={{ status, schedule, flushNow, retry }}
                onGotoStage={handleNavigate}
                onAiCheckChange={setAiCheckState}
                canComplete={canComplete}
                aiBlocked={aiBlocked}
                gateReasons={gate?.reasons ?? []}
                focusAnchor={focusAnchor}
                onCancelComplete={handleCancelComplete}
              />
            </div>
            {/* 微插件孵化槽位：无此类插件时组件返回 null，不占高度 */}
            <div style={{ maxHeight: '46%', overflowY: 'auto', flexShrink: 0 }}>
              <IncubationPluginWidgets
                projectId={project.project_id}
                projectName={projectDisplayName(project)}
                currentStage={project.current_stage}
                blueprintSummary={{
                  title: project.blueprint?.title || '',
                  genre: project.blueprint?.genre || '',
                  channel: project.blueprint?.channel || '',
                  category: project.blueprint?.category || '',
                  storyLength: project.blueprint?.story_length || '',
                }}
              />
            </div>
          </div>
        )}
      </div>

      <Modal
        title="重命名孵化项目"
        open={renameOpen}
        onOk={confirmRename}
        onCancel={() => setRenameOpen(false)}
        okText="保存"
        cancelText="取消"
        destroyOnClose
      >
        <Input
          value={renameDraft}
          onChange={(e) => setRenameDraft(e.target.value)}
          placeholder="输入新的项目名称"
          maxLength={40}
          onPressEnter={confirmRename}
        />
      </Modal>
    </div>
    </KeepAlive>
  );
}

export default function IncubationWorkspace() {
  return (
    <SafeErrorBoundary title="作品孵化中心工作区保护">
      <IncubationWorkspaceInner />
    </SafeErrorBoundary>
  );
}
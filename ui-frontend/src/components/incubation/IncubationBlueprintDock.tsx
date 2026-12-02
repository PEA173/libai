import React, { useState } from 'react';
import { Tag, Button, Progress, Modal, Tooltip, Alert, message as antdMessage } from 'antd';
import {
  RocketFilled,
  CheckCircleFilled,
  CheckCircleOutlined,
  SyncOutlined,
} from '@ant-design/icons';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import { projectStageFlowSummary } from '@/utils/stageFlow';
import { useNovelStore } from '@/stores/useNovelStore';
import { useNavigate } from 'react-router-dom';
import { projectDisplayName } from './projectDelete';
import { incubationToNovelPayload } from '@/utils/incubationToNovel';
import { novelApi } from '@/api/novel';
import { useIncubationStore } from '@/stores/useIncubationStore';
import {
  CONVERT_TO_NOVEL_CONSEQUENCE,
  NOVEL_LINKED_TAG,
  OPEN_PRODUCT_FROM_INCUBATION,
  STAGE_CHECK_CONFIRMED_LABEL,
  STAGE_CHECK_CONTENT_LABEL,
} from '@/design-system/copy/plainCopy';

/** 粗略统计某阶段字数：fields 型累加各字段，其余取 draft/content。仅用于进度展示。 */
function stageWordCount(project: IncubationProject, stage: IncubationStageKey): number {
  const c = (project.stage_contents as Record<string, any>)?.[stage] ?? {};
  const fields = c.fields;
  if (fields && typeof fields === 'object') {
    return Object.values(fields as Record<string, unknown>)
      .map((v) => (typeof v === 'string' ? v : JSON.stringify(v ?? '')))
      .join('')
      .length;
  }
  const raw = (c.draft ?? c.content ?? '') as string;
  return typeof raw === 'string' ? raw.length : 0;
}

export interface IncubationBlueprintDockProps {
  project: IncubationProject;
  isDark?: boolean;
  onSelectStage?: (stage: IncubationStageKey) => void;
}

/**
 * 现代 Agent 孵化推进行动蓝图 (Incubation Pipeline Blueprint Dock)
 * 对标顶尖 Agent 引导工作流：
 * 清晰可视化从题材构思到正式成书的 8 大全流程推进指标，
 * 并支持将孵化成熟的全套设定一键沉淀、新建正式小说实体。
 */
export const IncubationBlueprintDock: React.FC<IncubationBlueprintDockProps> = ({
  project,
  isDark: _isDark = false,
  onSelectStage,
}) => {
  const [previewOpen, setPreviewOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const navigate = useNavigate();

  // 唯一真源：与左侧 8 步流程条读同一份（项数 / 顺序 / 状态逐一相等）。
  // 以前这里自己 filter 掉「孵化完成」并按 stageHasContent 另译一套「已录入」，
  // 于是同一屏出现「左侧 8 步 / 本卡 7 个胶囊」——用户不知道该信哪个。
  const flow = React.useMemo(() => projectStageFlowSummary(project), [project]);
  const stageStats = React.useMemo(
    () => ({
      stages: flow.items.map((s) => ({
        key: s.key,
        label: s.label,
        isCurrent: s.isCurrent,
        state: s.state,
        // 勾的种类同样来自唯一真源，本卡不许自己再判一次
        checkStatus: s.checkStatus,
        isDone: s.state === 'completed',
        // 字数只用于悬停提示；状态不从这里推导
        wordCount: stageWordCount(project, s.key),
      })),
      completedCount: flow.completed,
      total: flow.total,
      percent: flow.percent,
    }),
    [flow, project]
  );

  /** 已经生成过正式作品（有 id 就算：status 可能因老数据没同步而滞后） */
  const linkedNovelId = project.linked_novel_id ? String(project.linked_novel_id) : '';

  // 一键将当前孵化资产转为正式作品
  //
  // 这里**必须**走 /api/novel/from-incubation（后端事务写入 novels / world_settings /
  // characters / outlines / chapters + world_model 实体化）。此前这里只调 addNovel({title,
  // description, category}) —— 结果是"🎉 成功"提示之后，用户得到一本只有书名简介的空书，
  // 世界观/人设/大纲全部留在孵化项目里丢掉。这是整条流程里唯一会静默丢成果的路径。
  const handleConvertToNovel = async () => {
    setSubmitting(true);
    try {
      if (!useNovelStore.getState().isInitialized) await useNovelStore.getState().loadNovels();
      const takenTitles = useNovelStore.getState().novels.map((n) => n.title);
      const payload = incubationToNovelPayload(project, takenTitles);
      const res: any = await novelApi.fromIncubation(payload);
      const newNovel = res?.data ?? res;
      if (!newNovel?.id) throw new Error('未返回小说 ID');

      const novelId = String((newNovel as any).id);
      const nowIso = new Date().toISOString();
      const createdNovel = {
        id: novelId,
        title: (newNovel as any)?.title || payload?.title || '未命名作品',
        author: (newNovel as any)?.author || '',
        genre: (newNovel as any)?.genre
          ? String((newNovel as any).genre).split(',').filter(Boolean)
          : (payload?.genre ? [payload.genre] : []),
        tags: Array.isArray((newNovel as any)?.tags) ? (newNovel as any).tags : (payload?.tags || []),
        status: ((newNovel as any)?.status || 'draft') as any,
        wordCount: Number((newNovel as any)?.word_count ?? 0),
        chapterCount: 1,
        createdAt: (newNovel as any)?.created_at || nowIso,
        updatedAt: (newNovel as any)?.updated_at || nowIso,
        description: (newNovel as any)?.description ?? payload?.description ?? '',
      };
      const curNovels = useNovelStore.getState().novels;
      useNovelStore.getState().setNovels([
        createdNovel,
        ...curNovels.filter((n) => String(n.id) !== novelId),
      ]);
      useNovelStore.getState().setCurrentNovel(createdNovel);

      const updated = await useIncubationStore
        .getState()
        .updateProject(project.project_id, { linked_novel_id: novelId, status: 'completed_linked' });
      if (!updated) {
        antdMessage.warning('作品已创建，但没能记到孵化项目上：下次可从书架里找到这本作品');
      }

      antdMessage.success('正式作品已创建：孵化成果已写入人物 / 世界观 / 大纲');
      setPreviewOpen(false);

      navigate(`/chapters/${encodeURIComponent(novelId)}`);
    } catch (err: any) {
      antdMessage.error(`转为正式作品失败: ${err?.message || '未知错误'}`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      style={{
        background: 'var(--ds-surface)',
        border: '1px solid var(--ds-border)',
        borderRadius: 8,
        padding: '10px 12px',
        display: 'flex',
        flexDirection: 'column',
        gap: 8,
      }}
    >
      {/* 蓝图头部 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <RocketFilled style={{ color: 'var(--ds-accent)', fontSize: 13 }} />
          <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
            孵化全生态行动蓝图
          </span>
          <Tag color="indigo" style={{ fontSize: 10, padding: '0 4px', margin: 0, borderRadius: 4 }}>
            {stageStats.percent}% 已就绪
          </Tag>
        </div>

        {linkedNovelId ? (
          // 已生成过：这里换成"直达作品"，而不是再给一个"一键转"（那会悄悄建出第二本）
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Tag color="green" style={{ fontSize: 10, padding: '0 4px', margin: 0, borderRadius: 4 }} data-testid="novel-linked-tag">
              {NOVEL_LINKED_TAG}
            </Tag>
            <Button
              size="small"
              type="primary"
              icon={<CheckCircleFilled />}
              data-testid="open-linked-novel"
              onClick={() => navigate(`/chapters/${encodeURIComponent(linkedNovelId)}`)}
              style={{ fontSize: 11, height: 22, background: 'var(--ds-status-success-fg)', borderRadius: 4, border: 'none' }}
            >
              {OPEN_PRODUCT_FROM_INCUBATION}
            </Button>
          </div>
        ) : (
          <Tooltip placement="bottomRight" title={CONVERT_TO_NOVEL_CONSEQUENCE}>
            <Button
              size="small"
              type="primary"
              icon={<RocketFilled />}
              onClick={() => setPreviewOpen(true)}
              aria-describedby="blueprint-convert-consequence"
              style={{
                fontSize: 11,
                height: 22,
                background: stageStats.percent >= 50 ? 'var(--ds-success)' : 'var(--ds-accent)',
                borderRadius: 4,
                border: 'none',
              }}
            >
              一键转正式书架
            </Button>
          </Tooltip>
        )}
      </div>

      {/* 蓝图紧凑步骤胶囊条 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 4,
          overflowX: 'auto',
          paddingBottom: 2,
        }}
      >
        {stageStats.stages.map((s) => (
          <button
            key={s.key}
            onClick={() => onSelectStage?.(s.key)}
            data-flow="stage"
            data-stage-key={s.key}
            data-stage-state={s.state}
            data-stage-check={s.checkStatus}
            aria-label={`阶段 ${s.label}（${
              s.checkStatus === 'confirmed'
                ? STAGE_CHECK_CONFIRMED_LABEL
                : s.checkStatus === 'content_only'
                  ? STAGE_CHECK_CONTENT_LABEL
                  : s.state === 'in_progress'
                    ? '进行中'
                    : '未开始'
            }）`}
            title={`${s.label} · ${
              s.checkStatus === 'confirmed'
                ? STAGE_CHECK_CONFIRMED_LABEL
                : s.checkStatus === 'content_only'
                  ? STAGE_CHECK_CONTENT_LABEL
                  : s.state === 'in_progress'
                    ? '进行中'
                    : '未开始'
            }${s.isDone ? `（已录入 ${s.wordCount} 字）` : ''}`}
            style={{
              border: `1px solid ${
                s.isCurrent
                  ? 'var(--ds-accent)'
                  : s.isDone
                  ? 'var(--ds-color-success-border)'
                  : 'var(--ds-border)'
              }`,
              background: s.isCurrent
                ? 'var(--ds-color-primary-bg)'
                : s.isDone
                ? 'var(--ds-color-success-bg)'
                : 'var(--ds-surface-secondary)',
              color: s.isCurrent
                ? 'var(--ds-accent)'
                : s.isDone
                ? s.checkStatus === 'content_only' ? 'var(--ds-status-info-fg)' : 'var(--ds-success)'
                : 'var(--ds-text-secondary)',
              borderRadius: 4,
              padding: '2px 6px',
              fontSize: 10,
              cursor: 'pointer',
              whiteSpace: 'nowrap',
              display: 'flex',
              alignItems: 'center',
              gap: 3,
            }}
          >
            {/* 两种勾两枚图标：实心 = 你确认完成，空心 = 已录入内容（自动判断） */}
            {s.checkStatus === 'confirmed' ? (
              <CheckCircleFilled data-check-icon="confirmed" style={{ fontSize: 10, color: 'var(--ds-status-success-fg)' }} />
            ) : s.checkStatus === 'content_only' ? (
              <CheckCircleOutlined data-check-icon="content_only" style={{ fontSize: 10, color: 'var(--ds-status-info-fg)' }} />
            ) : s.isCurrent ? (
              <SyncOutlined spin style={{ fontSize: 9 }} />
            ) : null}
            <span>{s.label}</span>
          </button>
        ))}
      </div>

      {/* 后果说明常驻可见（T-212 起）：不能只放在悬停提示里——点之前就得知道
          会不会公开、之后能不能改。T-220 改口径：说清「之后怎么改 / 怎么重做」，
          而不是丢一句「不能一键撤回」让用户以为转出去就没救了。已生成作品时
          这条换成回流路径说明（这里不再重复"能不能撤回"）。 */}
      <div data-testid="convert-consequence" style={{ fontSize: 10.5, lineHeight: 1.5, color: 'var(--ds-text-secondary)' }}>
        {linkedNovelId
          ? '已生成正式作品：设定和正文都可以在作品里随时改；想从头再孵一版，可在「作品设置 → 回到孵化项目」里另存一份新项目（原作品不受影响）。'
          : `点「一键转正式书架」：${CONVERT_TO_NOVEL_CONSEQUENCE}。`}
      </div>

      {/* 进度条 */}
      <Progress
        percent={stageStats.percent}
        size="small"
        strokeColor={{ '0%': 'var(--ds-accent)', '100%': 'var(--ds-success)' }}
        showInfo={false}
      />

      {/* 一键建书预览 Modal */}
      <Modal
        open={previewOpen}
        onCancel={() => setPreviewOpen(false)}
        onOk={handleConvertToNovel}
        confirmLoading={submitting}
        okText="确认立即建书并导入设定"
        cancelText="取消"
        title="🚀 孵化成果沉淀 · 建立正式作品"
        width={480}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '10px 0' }}>
          <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>
            系统将提取当前孵化项目的全套设定资产（书名、简介、核心人设、世界观规则、分卷大纲），自动注册并沉淀到正式作品数据库中。
          </div>
          {/* 后果必须在点「确认建书」之前说清：会不会公开 / 能不能撤回 */}
          <Alert
            id="blueprint-convert-consequence"
            type="info"
            showIcon
            style={{ fontSize: 12 }}
            description={CONVERT_TO_NOVEL_CONSEQUENCE}
          />

          <div style={{ padding: 10, background: 'var(--ds-surface-elevated)', borderRadius: 6, fontSize: 12 }}>
            <div><strong>作品预定书名：</strong> {(project.stage_contents as any)?.title?.draft || projectDisplayName(project)}</div>
            <div style={{ marginTop: 4 }}><strong>题材分类：</strong> {project.blueprint?.genre || '网文'}</div>
            <div style={{ marginTop: 4 }}><strong>就绪资产：</strong> 已录入 {stageStats.completedCount} / {stageStats.total} 项全案阶段</div>
          </div>
        </div>
      </Modal>
    </div>
  );
};
import React, { useEffect, useState, useCallback } from 'react';
import {
  Drawer,
  Button,
  Tag,
  Space,
  Spin,
  Collapse,
  Input,
  message,
  Progress,
  Radio,
  Tabs,
  Timeline,
  Modal,
  Popconfirm,
  Empty,
} from 'antd';
import {
  ApartmentOutlined,
  ThunderboltOutlined,
  ReloadOutlined,
  SaveOutlined,
  CompassOutlined,
  BookOutlined,
  BranchesOutlined,
  DeploymentUnitOutlined,
  RadarChartOutlined,
  ProjectOutlined,
  HistoryOutlined,
  UnorderedListOutlined,
  FileAddOutlined,
  SwapOutlined,
  DiffOutlined,
  RollbackOutlined,
  PlusOutlined,
  CheckCircleOutlined,
  ClockCircleOutlined,
} from '@ant-design/icons';
import { client } from '@/api/client';
import { DS_Z } from '@/design-system/tokens/layers';

export interface ChapterCausalSentence {
  chapterIndex: number;
  chapterTitle: string;
  initialState: string;
  incident: string;
  confrontation: string;
  result: string;
  hook: string;
  causalStatement: string;
  targetWords: number;
  povCharacter: string;
  actualChapterId?: string;
  actualWords?: number;
  isCompleted?: boolean;
}

export interface StoryChunk {
  chunkId: string;
  chunkIndex: number;
  chunkName: string;
  stageDesire: string;
  realmAnchor: string;
  chunkCausalStory: string;
  closureCliffhanger: string;
  chapters: ChapterCausalSentence[];
}

export interface VolumePlan {
  volumeIndex: number;
  volumeTitle: string;
  volumeTheme: string;
  volumeGoal: string;
  chunks: StoryChunk[];
}

export interface ThreeTierOutlineData {
  novelId: string;
  bookTitle: string;
  coreConflict: string;
  narrativeArc: string;
  masterCausalStatement: string;
  volumes: VolumePlan[];
  totalTargetWords?: number;
  totalActualWords?: number;
  completionRate?: number;
  updatedAt: string;
}

interface Props {
  open: boolean;
  onClose: () => void;
  novelId: string | number;
  onOpenCausalityHealing?: () => void;
  onOpenBattleChoreographer?: () => void;
  onOpenDormantRadar?: () => void;
  onJumpToChapter?: (chapterNumber: number, keyword?: string) => void;
  /** 将本章因果大纲提纲一键插入至编辑器开头，作为码字脚手架 */
  onInsertOutlinePrompt?: (promptText: string) => void;
}

export const ThreeTierOutlineDrawer: React.FC<Props> = ({
  open,
  onClose,
  novelId,
  onOpenCausalityHealing,
  onOpenBattleChoreographer,
  onOpenDormantRadar,
  onJumpToChapter,
  onInsertOutlinePrompt,
}) => {
  const [loading, setLoading] = useState(false);
  const [plan, setPlan] = useState<ThreeTierOutlineData | null>(null);
  const [verifyReport, setVerifyReport] = useState<any>(null);
  const [generatingChunkId, setGeneratingChunkId] = useState<string | null>(null);

  // 视图模式：tree (层级大纲) | kanban (拖拽看板) | timeline (时序轴) | branches (推演分支树)
  const [viewMode, setViewMode] = useState<'tree' | 'kanban' | 'timeline' | 'branches'>('tree');
  const [activeVolumeIdx, setActiveVolumeIdx] = useState<number>(1);
  const [draggedChapter, setDraggedChapter] = useState<{
    sourceVolumeIdx: number;
    sourceChunkId: string;
    chapter: ChapterCausalSentence;
  } | null>(null);

  // 4. 多分支大纲推演树状态与方法 (Task 13.3)
  const [outlineVersions, setOutlineVersions] = useState<any[]>([]);
  const [currentOutlineId, setCurrentOutlineId] = useState<string | null>(null);
  const [loadingBranches, setLoadingBranches] = useState(false);
  const [createBranchModalOpen, setCreateBranchModalOpen] = useState(false);
  const [branchForm, setBranchForm] = useState({
    title: '',
    content: '',
    genre: '',
    style: '',
    tags: '',
  });
  const [diffModalOpen, setDiffModalOpen] = useState(false);
  const [diffData, setDiffData] = useState<{
    version1?: any;
    version2?: any;
    diff?: any;
  } | null>(null);

  const loadOutlineBranches = useCallback(async () => {
    if (!novelId) return;
    setLoadingBranches(true);
    try {
      const [listRes, curRes]: any = await Promise.all([
        client.get(`/creative/outline-versions/list/${novelId}`),
        client.get(`/creative/outline-versions/current/${novelId}`),
      ]);
      const list = listRes?.data?.data;
      if (Array.isArray(list)) {
        setOutlineVersions(list);
      } else if (list && typeof list === 'object') {
        setOutlineVersions(Object.values(list));
      }
      if (curRes?.data?.data?.outline_id) {
        setCurrentOutlineId(curRes.data.data.outline_id);
      } else if (curRes?.data?.data?.id) {
        setCurrentOutlineId(curRes.data.data.id);
      }
    } catch {
      // 容错降级
    } finally {
      setLoadingBranches(false);
    }
  }, [novelId]);

  useEffect(() => {
    if (open && viewMode === 'branches') {
      loadOutlineBranches();
    }
  }, [open, viewMode, loadOutlineBranches]);

  const handleCreateBranch = async () => {
    if (!branchForm.title.trim()) {
      message.warning('请填写分支剧情标题');
      return;
    }
    try {
      await client.post('/creative/outline-versions/add', {
        novel_id: Number(novelId),
        title: branchForm.title,
        content: branchForm.content || plan?.masterCausalStatement || '',
        genre: branchForm.genre || '',
        style: branchForm.style || '',
        tags: branchForm.tags ? branchForm.tags.split(/[,，\s]+/).filter(Boolean) : [],
      });
      message.success(`成功创建平行剧情分支【${branchForm.title}】！`);
      setCreateBranchModalOpen(false);
      setBranchForm({ title: '', content: '', genre: '', style: '', tags: '' });
      loadOutlineBranches();
    } catch {
      message.error('创建大纲分支失败，请稍后重试');
    }
  };

  const handleSwitchBranch = async (outlineId: string, branchTitle: string) => {
    try {
      await client.post('/creative/outline-versions/switch', {
        novel_id: Number(novelId),
        outline_id: outlineId,
      });
      message.success(`已切换至剧情分支【${branchTitle}】，正文版本快照已同步！`);
      setCurrentOutlineId(outlineId);
      loadOutlineBranches();
      loadData();
    } catch {
      message.error('切换分支失败');
    }
  };

  const handleRollbackBranch = async (outlineId: string, branchTitle: string) => {
    try {
      await client.post('/creative/outline-versions/rollback', {
        novel_id: Number(novelId),
        outline_id: outlineId,
      });
      message.success(`已回滚分支【${branchTitle}】至上一历史版本！`);
      loadOutlineBranches();
      loadData();
    } catch {
      message.error('回滚版本失败');
    }
  };

  const handleCompareDiff = async (v1: any, v2: any) => {
    try {
      const res: any = await client.post('/creative/outline-versions/diff', {
        novel_id: Number(novelId),
        outline_id_1: v1.outline_id || v1.id,
        outline_id_2: v2.outline_id || v2.id,
      });
      setDiffData({
        version1: v1,
        version2: v2,
        diff: res?.data?.data || res?.data,
      });
      setDiffModalOpen(true);
    } catch {
      message.warning('两分支对比生成失败');
    }
  };

  // 看板拖拽开始
  const handleDragStart = (
    e: React.DragEvent,
    volumeIdx: number,
    chunkId: string,
    chapter: ChapterCausalSentence
  ) => {
    e.dataTransfer.setData('text/plain', String(chapter.chapterIndex));
    e.dataTransfer.effectAllowed = 'move';
    setDraggedChapter({ sourceVolumeIdx: volumeIdx, sourceChunkId: chunkId, chapter });
  };

  // 释放至目标剧情块
  const handleDropOnChunk = (e: React.DragEvent, targetVolumeIdx: number, targetChunkId: string) => {
    e.preventDefault();
    if (!draggedChapter || !plan) return;
    const { sourceVolumeIdx, sourceChunkId, chapter } = draggedChapter;

    if (sourceVolumeIdx === targetVolumeIdx && sourceChunkId === targetChunkId) {
      setDraggedChapter(null);
      return;
    }

    const nextVolumes = plan.volumes.map((vol) => {
      if (vol.volumeIndex === sourceVolumeIdx || vol.volumeIndex === targetVolumeIdx) {
        const nextChunks = vol.chunks.map((chk) => {
          // 从源块移除
          if (vol.volumeIndex === sourceVolumeIdx && chk.chunkId === sourceChunkId) {
            return {
              ...chk,
              chapters: chk.chapters.filter((c) => c.chapterIndex !== chapter.chapterIndex),
            };
          }
          // 加入目标块
          if (vol.volumeIndex === targetVolumeIdx && chk.chunkId === targetChunkId) {
            return {
              ...chk,
              chapters: [...chk.chapters, chapter],
            };
          }
          return chk;
        });
        return { ...vol, chunks: nextChunks };
      }
      return vol;
    });

    setPlan({ ...plan, volumes: nextVolumes });
    message.success(`已将「${chapter.chapterTitle}」调至目标剧情块，点击右上角保存即可落盘`);
    setDraggedChapter(null);
  };

  const loadData = async () => {
    if (!novelId) return;
    setLoading(true);
    try {
      const res: any = await client.get(`/creative/three-tier-outline/${novelId}`);
      if (res?.data?.data) {
        setPlan(res.data.data);
      }
      const rep: any = await client.get(`/creative/three-tier-outline/verify/${novelId}`);
      if (rep?.data?.data) {
        setVerifyReport(rep.data.data);
      }
    } catch {
      // 降级兜底
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      loadData();
    }
  }, [open, novelId]);

  const handleBreakdownChunk = async (chunk: StoryChunk, volumeIndex: number) => {
    setGeneratingChunkId(chunk.chunkId);
    try {
      const startIdx = chunk.chapters.length > 0
        ? chunk.chapters[0].chapterIndex
        : (volumeIndex - 1) * 30 + (chunk.chunkIndex - 1) * 8 + 1;

      const res: any = await client.post('/creative/three-tier-outline/breakdown-chunk', {
        novel_id: novelId,
        chunk_id: chunk.chunkId,
        chunk_causal_story: chunk.chunkCausalStory,
        start_chapter: startIdx,
        chapter_count: 8,
      });

      if (res?.data?.data?.chapters) {
        message.success(`成功为剧情块【${chunk.chunkName}】生成 8 个章节因果句！`);
        loadData();
      }
    } catch {
      message.warning('细化章节因果句失败，请稍后重试');
    } finally {
      setGeneratingChunkId(null);
    }
  };

  const handleSave = async () => {
    if (!plan) return;
    try {
      await client.post('/creative/three-tier-outline/save', plan);
      message.success('三层因果大纲已成功保存！');
      loadData();
    } catch {
      message.error('保存大纲失败');
    }
  };

  return (
    <Drawer
      destroyOnClose={true}
      open={open}
      onClose={onClose}
      size="large"
      style={{ zIndex: DS_Z.drawer }}
      title={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%' }}>
          <Space>
            <ApartmentOutlined style={{ color: 'var(--ds-accent)' }} />
            <span style={{ fontWeight: 700, fontSize: 15 }}>三层因果大纲工业链路</span>
            <Tag color="cyan">不足 1 闭环</Tag>
          </Space>
          <Space size={8}>
            {onOpenCausalityHealing && (
              <Button
                size="small"
                icon={<BranchesOutlined />}
                onClick={onOpenCausalityHealing}
                style={{ color: 'var(--ds-accent)' }}
              >
                暗线自愈
              </Button>
            )}
            {onOpenBattleChoreographer && (
              <Button
                size="small"
                icon={<DeploymentUnitOutlined />}
                onClick={onOpenBattleChoreographer}
                style={{ color: 'var(--ds-accent)' }}
              >
                决战多线
              </Button>
            )}
            {onOpenDormantRadar && (
              <Button
                size="small"
                icon={<RadarChartOutlined />}
                onClick={onOpenDormantRadar}
                style={{ color: 'var(--ds-accent)' }}
              >
                休眠雷达
              </Button>
            )}
            <Button size="small" icon={<ReloadOutlined />} onClick={loadData}>
              刷新
            </Button>
            <Button size="small" type="primary" icon={<SaveOutlined />} onClick={handleSave}>
              保存全案
            </Button>
          </Space>
        </div>
      }
    >
      <Spin spinning={loading}>
        {plan && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            {/* 顶层健康度与因果闭环看板 */}
            <div style={{
              padding: '12px 16px',
              background: 'var(--ds-bg-subtle)',
              borderRadius: 8,
              border: '1px solid var(--ds-border)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
            }}>
              <div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <strong style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>层级因果健康度：</strong>
                  <Tag color={verifyReport?.is_healthy ? 'success' : 'warning'}>
                    {verifyReport?.integrity_score ?? 80} / 100 分
                  </Tag>
                  <span style={{ fontSize: 11, color: 'var(--ds-text-muted)' }}>
                    {verifyReport?.advice}
                  </span>
                </div>
                <div style={{ fontSize: 11, color: 'var(--ds-text-secondary)', marginTop: 4 }}>
                  分卷: {plan.volumes.length} | 剧情块: {verifyReport?.total_chunks ?? 0} | 章节因果句: {verifyReport?.valid_causal_chapters ?? 0}/{verifyReport?.total_chapters ?? 0}
                  {plan.totalTargetWords !== undefined && (
                    <span style={{ marginLeft: 8 }}>
                      | 规划目标: <strong>{plan.totalTargetWords}</strong> 字 | 实写正文: <strong style={{ color: 'var(--ds-success)' }}>{plan.totalActualWords || 0}</strong> 字 (达成率: <strong>{plan.completionRate ?? 0}%</strong>)
                    </span>
                  )}
                </div>
                {plan.totalTargetWords !== undefined && (
                  <div style={{ marginTop: 6, maxWidth: 360 }}>
                    <Progress percent={Math.min(100, plan.completionRate ?? 0)} size="small" strokeColor="var(--ds-success)" />
                  </div>
                )}
              </div>
              <Progress
                type="circle"
                percent={verifyReport?.integrity_score ?? 80}
                size={42}
                strokeColor="var(--ds-accent)"
              />
            </div>

            {/* 视图模式切换：大纲 | 看板 | 时序轴 */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <Radio.Group
                value={viewMode}
                onChange={(e) => setViewMode(e.target.value)}
                buttonStyle="solid"
                size="small"
              >
                <Radio.Button value="tree">
                  <UnorderedListOutlined style={{ marginRight: 4 }} />
                  层级大纲
                </Radio.Button>
                <Radio.Button value="kanban">
                  <ProjectOutlined style={{ marginRight: 4 }} />
                  情节拖拽看板
                </Radio.Button>
                <Radio.Button value="timeline">
                  <HistoryOutlined style={{ marginRight: 4 }} />
                  故事时序轴
                </Radio.Button>
                <Radio.Button value="branches">
                  <BranchesOutlined style={{ marginRight: 4 }} />
                  平行推演分支树
                </Radio.Button>
              </Radio.Group>
              <span style={{ fontSize: 11, color: 'var(--ds-text-muted)' }}>
                {viewMode === 'kanban'
                  ? '按剧情块泳道排列，拖拽卡片调整因果归属'
                  : viewMode === 'timeline'
                  ? '长篇章节起承转合与伏笔时序流水线'
                  : viewMode === 'branches'
                  ? '平行世界多线推演，正文快照无损切换'
                  : '全书三层因果嵌套总览'}
              </span>
            </div>

            {/* ================= 模式 1：层级大纲视图 (Tree View) ================= */}
            {viewMode === 'tree' && (
              <>
                {/* 第 1 层：全书大纲层 (Book Story Layer) */}
                <div style={{
                  padding: '12px 16px',
                  background: 'var(--ds-card-bg)',
                  borderRadius: 8,
                  border: '1px solid var(--ds-border)',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
                    <BookOutlined style={{ color: 'var(--ds-accent)' }} />
                    <strong style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>
                      【第 1 层 · 全书大纲层】全局核心因果
                    </strong>
                    <Tag color="blue">唯一顶层输入</Tag>
                  </div>

                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: 12 }}>
                    <div>
                      <span style={{ color: 'var(--ds-text-muted)' }}>全书主线句：</span>
                      <Input.TextArea
                        value={plan.masterCausalStatement}
                        rows={2}
                        onChange={(e) => setPlan({ ...plan, masterCausalStatement: e.target.value })}
                        style={{ marginTop: 4 }}
                      />
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                      <div>
                        <span style={{ color: 'var(--ds-text-muted)' }}>核心不可调和冲突：</span>
                        <Input
                          value={plan.coreConflict}
                          onChange={(e) => setPlan({ ...plan, coreConflict: e.target.value })}
                          style={{ marginTop: 4 }}
                        />
                      </div>
                      <div>
                        <span style={{ color: 'var(--ds-text-muted)' }}>叙事骨架：</span>
                        <Input
                          value={plan.narrativeArc}
                          onChange={(e) => setPlan({ ...plan, narrativeArc: e.target.value })}
                          style={{ marginTop: 4 }}
                        />
                      </div>
                    </div>
                  </div>
                </div>

                {/* 第 2 层 & 第 3 层：分卷 ➔ 剧情块 ➔ 章节因果句 */}
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 10 }}>
                    <CompassOutlined style={{ color: 'var(--ds-info)' }} />
                    <strong style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>
                      【第 2 层 · 卷纲块故事】与【第 3 层 · 章级因果句】
                    </strong>
                  </div>

                  <Collapse
                    defaultActiveKey={['vol_1']}
                    items={plan.volumes.map((vol) => ({
                      key: `vol_${vol.volumeIndex}`,
                      label: (
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%' }}>
                          <Space>
                            <span style={{ fontWeight: 700, color: 'var(--ds-text-primary)' }}>{vol.volumeTitle}</span>
                            <Tag color="purple">{vol.volumeTheme}</Tag>
                          </Space>
                          <span style={{ fontSize: 11, color: 'var(--ds-text-muted)' }}>
                            {vol.chunks.length} 个剧情块
                          </span>
                        </div>
                      ),
                      children: (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                          {vol.chunks.map((chunk) => (
                            <div
                              key={chunk.chunkId}
                              style={{
                                padding: '12px 14px',
                                background: 'var(--ds-bg-subtle)',
                                borderRadius: 6,
                                border: '1px solid var(--ds-border-subtle)',
                              }}
                            >
                              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                                <Space>
                                  <Tag color="geekblue">块 {chunk.chunkIndex}</Tag>
                                  <strong style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>{chunk.chunkName}</strong>
                                </Space>
                                <Button
                                  size="small"
                                  type="dashed"
                                  icon={<ThunderboltOutlined />}
                                  loading={generatingChunkId === chunk.chunkId}
                                  onClick={() => handleBreakdownChunk(chunk, vol.volumeIndex)}
                                >
                                  细化 8 章因果句
                                </Button>
                              </div>

                              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 6, lineHeight: 1.5 }}>
                                <strong>块因果句：</strong>{chunk.chunkCausalStory}
                              </div>

                              <div style={{ display: 'flex', gap: 12, fontSize: 11, color: 'var(--ds-text-muted)', marginBottom: 8 }}>
                                <span>🎯 阶段欲望: {chunk.stageDesire}</span>
                                <span>⚡ 修为锚点: {chunk.realmAnchor}</span>
                              </div>

                              {/* 块内章节因果句列表 (第 3 层) */}
                              {chunk.chapters && chunk.chapters.length > 0 && (
                                <div style={{
                                  display: 'flex',
                                  flexDirection: 'column',
                                  gap: 6,
                                  marginTop: 8,
                                  paddingLeft: 8,
                                  borderLeft: '2px solid var(--ds-border)',
                                }}>
                                  {chunk.chapters.map((ch) => (
                                    <div
                                      key={ch.chapterIndex}
                                      style={{
                                        padding: '8px 10px',
                                        background: 'var(--ds-card-bg)',
                                        borderRadius: 6,
                                        border: '1px solid var(--ds-border-subtle)',
                                        fontSize: 11.5,
                                      }}
                                    >
                                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                                        <Space size={6}>
                                          <strong style={{ color: 'var(--ds-text-primary)' }}>{ch.chapterTitle}</strong>
                                          {ch.actualWords !== undefined && ch.actualWords > 0 ? (
                                            <Tag color={ch.isCompleted ? 'success' : 'warning'} style={{ margin: 0, fontSize: 10 }}>
                                              {ch.isCompleted ? `已完成: ${ch.actualWords}字` : `正文: ${ch.actualWords}/${ch.targetWords}字`}
                                            </Tag>
                                          ) : (
                                            <Tag style={{ margin: 0, fontSize: 10 }}>规划: {ch.targetWords}字</Tag>
                                          )}
                                          <Tag style={{ margin: 0, fontSize: 10 }}>留钩率: 100%</Tag>
                                        </Space>
                                        <Space size={6}>
                                          {onInsertOutlinePrompt && (
                                            <Button
                                              size="small"
                                              icon={<FileAddOutlined />}
                                              onClick={() => {
                                                const text = [
                                                  `【第${ch.chapterIndex}章 ${ch.chapterTitle} · 提纲脚手架】`,
                                                  ch.causalStatement ? `因果目标：${ch.causalStatement}` : '',
                                                  ch.incident ? `起因：${ch.incident}` : '',
                                                  ch.confrontation ? `对抗：${ch.confrontation}` : '',
                                                  ch.result ? `结果：${ch.result}` : '',
                                                  ch.hook ? `留钩：${ch.hook}` : '',
                                                  ch.povCharacter ? `视角：${ch.povCharacter}` : '',
                                                ].filter(Boolean).join('\n');
                                                onInsertOutlinePrompt(text);
                                                message.success('已将本章大纲提纲插入正文');
                                              }}
                                            >
                                              插入提纲
                                            </Button>
                                          )}
                                          {onJumpToChapter && (
                                            <Button
                                              size="small"
                                              icon={<CompassOutlined />}
                                              onClick={() => onJumpToChapter(ch.chapterIndex, ch.chapterTitle)}
                                            >
                                              定位正文
                                            </Button>
                                          )}
                                        </Space>
                                      </div>
                                      <div style={{ color: 'var(--ds-success)', fontWeight: 600, marginBottom: 3 }}>
                                        ⚡ 结果导向因果句: {ch.causalStatement}
                                      </div>
                                      <div style={{ color: 'var(--ds-text-muted)', fontSize: 11 }}>
                                        <span>🎣 章末悬念留钩: {ch.hook}</span>
                                      </div>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          ))}
                        </div>
                      ),
                    }))}
                  />
                </div>
              </>
            )}

            {/* ================= 模式 2：情节拖拽看板 (Kanban View) ================= */}
            {viewMode === 'kanban' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <Tabs
                  activeKey={String(activeVolumeIdx)}
                  onChange={(k) => setActiveVolumeIdx(Number(k))}
                  items={plan.volumes.map((v) => ({
                    key: String(v.volumeIndex),
                    label: `${v.volumeTitle} (${v.chunks.length}块)`,
                  }))}
                />

                {(() => {
                  const currentVol = plan.volumes.find((v) => v.volumeIndex === activeVolumeIdx) || plan.volumes[0];
                  if (!currentVol) return null;

                  return (
                    <div
                      style={{
                        display: 'flex',
                        gap: 14,
                        overflowX: 'auto',
                        paddingBottom: 14,
                        minHeight: 460,
                      }}
                    >
                      {currentVol.chunks.map((chk) => (
                        <div
                          key={chk.chunkId}
                          onDragOver={(e) => e.preventDefault()}
                          onDrop={(e) => handleDropOnChunk(e, currentVol.volumeIndex, chk.chunkId)}
                          style={{
                            minWidth: 280,
                            maxWidth: 320,
                            background: 'var(--ds-bg-subtle)',
                            borderRadius: 10,
                            border: '1px solid var(--ds-border)',
                            display: 'flex',
                            flexDirection: 'column',
                            padding: '10px 12px',
                            flexShrink: 0,
                          }}
                        >
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                            <strong style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>
                              {chk.chunkName}
                            </strong>
                            <Tag color="geekblue" style={{ margin: 0 }}>
                              {chk.chapters?.length || 0} 章
                            </Tag>
                          </div>

                          <div style={{ fontSize: 11, color: 'var(--ds-text-muted)', marginBottom: 8 }}>
                            {chk.chunkCausalStory || '（未设定块因果）'}
                          </div>

                          {/* 泳道内章节卡片列表 */}
                          <div
                            style={{
                              display: 'flex',
                              flexDirection: 'column',
                              gap: 8,
                              flex: 1,
                              minHeight: 120,
                            }}
                          >
                            {chk.chapters?.map((ch) => (
                              <div
                                key={ch.chapterIndex}
                                draggable
                                onDragStart={(e) => handleDragStart(e, currentVol.volumeIndex, chk.chunkId, ch)}
                                style={{
                                  padding: '10px 12px',
                                  background: 'var(--ds-card-bg)',
                                  borderRadius: 8,
                                  border: '1px solid var(--ds-border)',
                                  cursor: 'grab',
                                  boxShadow: 'var(--ds-shadow-sm, none)',
                                  display: 'flex',
                                  flexDirection: 'column',
                                  gap: 4,
                                }}
                              >
                                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                                  <strong style={{ fontSize: 12, color: 'var(--ds-text-primary)' }}>
                                    {ch.chapterTitle}
                                  </strong>
                                  <Space size={2}>
                                    {onInsertOutlinePrompt && (
                                      <Button
                                        size="small"
                                        type="text"
                                        title="插入本章大纲提纲"
                                        icon={<FileAddOutlined />}
                                        onClick={() => {
                                          const text = [
                                            `【第${ch.chapterIndex}章 ${ch.chapterTitle} · 提纲脚手架】`,
                                            ch.causalStatement ? `因果目标：${ch.causalStatement}` : '',
                                            ch.incident ? `起因：${ch.incident}` : '',
                                            ch.confrontation ? `对抗：${ch.confrontation}` : '',
                                            ch.result ? `结果：${ch.result}` : '',
                                            ch.hook ? `留钩：${ch.hook}` : '',
                                            ch.povCharacter ? `视角：${ch.povCharacter}` : '',
                                          ].filter(Boolean).join('\n');
                                          onInsertOutlinePrompt(text);
                                          message.success('已将本章大纲提纲插入正文');
                                        }}
                                      />
                                    )}
                                    {onJumpToChapter && (
                                      <Button
                                        size="small"
                                        type="text"
                                        title="定位正文"
                                        icon={<CompassOutlined />}
                                        onClick={() => onJumpToChapter(ch.chapterIndex, ch.chapterTitle)}
                                      />
                                    )}
                                  </Space>
                                </div>

                                <div style={{ fontSize: 11, color: 'var(--ds-success)', fontWeight: 500 }}>
                                  因果：{ch.causalStatement || '暂无因果句'}
                                </div>

                                {ch.hook && (
                                  <div style={{ fontSize: 10.5, color: 'var(--ds-text-muted)' }}>
                                    🎣 留钩：{ch.hook}
                                  </div>
                                )}
                              </div>
                            ))}

                            {(!chk.chapters || chk.chapters.length === 0) && (
                              <div
                                style={{
                                  padding: 16,
                                  textAlign: 'center',
                                  color: 'var(--ds-text-muted)',
                                  border: '1px dashed var(--ds-border)',
                                  borderRadius: 6,
                                  fontSize: 11,
                                }}
                              >
                                拖拽卡片至此剧情块
                              </div>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  );
                })()}
              </div>
            )}

            {/* ================= 模式 3：故事因果时序轴 (Timeline View) ================= */}
            {viewMode === 'timeline' && (
              <div style={{ padding: '8px 12px' }}>
                {(() => {
                  const allTimelineChapters: Array<{
                    volTitle: string;
                    chunkName: string;
                    chapter: ChapterCausalSentence;
                  }> = [];

                  plan.volumes.forEach((v) => {
                    v.chunks.forEach((c) => {
                      c.chapters?.forEach((ch) => {
                        allTimelineChapters.push({
                          volTitle: v.volumeTitle,
                          chunkName: c.chunkName,
                          chapter: ch,
                        });
                      });
                    });
                  });

                  if (allTimelineChapters.length === 0) {
                    return (
                      <div style={{ textAlign: 'center', color: 'var(--ds-text-muted)', padding: 32 }}>
                        暂无章节因果时序数据
                      </div>
                    );
                  }

                  return (
                    <Timeline
                      mode="start"
                      items={allTimelineChapters.map((item) => ({
                        color: item.chapter.isCompleted ? 'green' : 'blue',
                        content: (
                          <div
                            key={`tl_${item.chapter.chapterIndex}`}
                            style={{
                              padding: '10px 14px',
                              background: 'var(--ds-card-bg)',
                              borderRadius: 8,
                              border: '1px solid var(--ds-border)',
                              marginBottom: 8,
                            }}
                          >
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                              <Space>
                                <strong style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>
                                  {item.chapter.chapterTitle}
                                </strong>
                                <Tag color="purple" style={{ fontSize: 10 }}>
                                  {item.volTitle}
                                </Tag>
                                <Tag color="geekblue" style={{ fontSize: 10 }}>
                                  {item.chunkName}
                                </Tag>
                              </Space>
                              <Space size={6}>
                                {onInsertOutlinePrompt && (
                                  <Button
                                    size="small"
                                    icon={<FileAddOutlined />}
                                    onClick={() => {
                                      const text = [
                                        `【第${item.chapter.chapterIndex}章 ${item.chapter.chapterTitle} · 提纲脚手架】`,
                                        item.chapter.causalStatement ? `因果目标：${item.chapter.causalStatement}` : '',
                                        item.chapter.incident ? `起因：${item.chapter.incident}` : '',
                                        item.chapter.confrontation ? `对抗：${item.chapter.confrontation}` : '',
                                        item.chapter.result ? `结果：${item.chapter.result}` : '',
                                        item.chapter.hook ? `留钩：${item.chapter.hook}` : '',
                                        item.chapter.povCharacter ? `视角：${item.chapter.povCharacter}` : '',
                                      ].filter(Boolean).join('\n');
                                      onInsertOutlinePrompt(text);
                                      message.success('已将本章大纲提纲插入正文');
                                    }}
                                  >
                                    插入提纲
                                  </Button>
                                )}
                                {onJumpToChapter && (
                                  <Button
                                    size="small"
                                    icon={<CompassOutlined />}
                                    onClick={() => onJumpToChapter(item.chapter.chapterIndex, item.chapter.chapterTitle)}
                                  >
                                    定位正文
                                  </Button>
                                )}
                              </Space>
                            </div>

                            <div style={{ fontSize: 12, color: 'var(--ds-success)', fontWeight: 600, marginTop: 4 }}>
                              ⚡ 因果结果：{item.chapter.causalStatement}
                            </div>

                            {item.chapter.incident && (
                              <div style={{ fontSize: 11, color: 'var(--ds-text-secondary)', marginTop: 2 }}>
                                🔹 起因触机：{item.chapter.incident}
                              </div>
                            )}

                            {item.chapter.confrontation && (
                              <div style={{ fontSize: 11, color: 'var(--ds-text-secondary)', marginTop: 2 }}>
                                ⚔️ 冲突交锋：{item.chapter.confrontation}
                              </div>
                            )}

                            {item.chapter.hook && (
                              <div style={{ fontSize: 11, color: 'var(--ds-text-muted)', marginTop: 2 }}>
                                🎣 章末留钩：{item.chapter.hook}
                              </div>
                            )}
                          </div>
                        ),
                      }))}
                    />
                  );
                })()}
              </div>
            )}

            {/* ================= 模式 4：平行剧情推演分支树 (Branches View) ================= */}
            {viewMode === 'branches' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                <div
                  style={{
                    padding: '12px 16px',
                    borderRadius: 8,
                    background: 'var(--ds-bg-subtle)',
                    border: '1px solid var(--ds-border)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 13, color: 'var(--ds-text-primary)' }}>
                      平行剧情推演树（Story Branch Tree）
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--ds-text-muted)', marginTop: 2 }}>
                      支持在任意大纲节点自由繁衍平行故事线。切换分支自动挂接对应正文版本快照，无损安全回滚。
                    </div>
                  </div>
                  <Button
                    type="primary"
                    size="small"
                    icon={<PlusOutlined />}
                    onClick={() => setCreateBranchModalOpen(true)}
                  >
                    创建推演分支
                  </Button>
                </div>

                <Spin spinning={loadingBranches}>
                  {outlineVersions.length === 0 ? (
                    <div style={{ padding: '40px 0', textAlign: 'center' }}>
                      <Empty description="暂无平行分支，点击右上角「创建推演分支」开始衍生剧情" />
                    </div>
                  ) : (
                    <Timeline
                      mode="left"
                      items={outlineVersions.map((v: any, idx: number) => {
                        const id = v.outline_id || v.id || String(idx);
                        const isCurrent = currentOutlineId ? String(currentOutlineId) === String(id) : idx === 0;
                        const title = v.title || `推演分支 ${idx + 1}`;
                        const createdAt = v.created_at || v.timestamp || '刚刚';
                        const genre = v.genre;
                        const tags = Array.isArray(v.tags) ? v.tags : [];

                        return {
                          color: isCurrent ? 'var(--ds-accent)' : 'gray',
                          dot: isCurrent ? (
                            <CheckCircleOutlined style={{ fontSize: 16, color: 'var(--ds-accent)' }} />
                          ) : (
                            <ClockCircleOutlined style={{ fontSize: 14 }} />
                          ),
                          children: (
                            <div
                              style={{
                                padding: '12px 14px',
                                borderRadius: 8,
                                background: isCurrent ? 'var(--ds-bg-card)' : 'var(--ds-bg-subtle)',
                                border: `1px solid ${isCurrent ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                                marginBottom: 12,
                              }}
                            >
                              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                                <Space>
                                  <span style={{ fontWeight: 700, fontSize: 14, color: 'var(--ds-text-primary)' }}>
                                    {title}
                                  </span>
                                  {isCurrent && <Tag color="success">当前生效</Tag>}
                                  {genre && <Tag color="blue">{genre}</Tag>}
                                  {tags.map((t: string) => (
                                    <Tag key={t}>{t}</Tag>
                                  ))}
                                </Space>

                                <Space size={6}>
                                  {!isCurrent && (
                                    <Button
                                      size="small"
                                      type="primary"
                                      ghost
                                      icon={<SwapOutlined />}
                                      onClick={() => handleSwitchBranch(id, title)}
                                    >
                                      切换生效
                                    </Button>
                                  )}
                                  {outlineVersions.length > 1 && (
                                    <Button
                                      size="small"
                                      icon={<DiffOutlined />}
                                      onClick={() => {
                                        const other = outlineVersions.find((o) => (o.outline_id || o.id) !== id) || outlineVersions[0];
                                        handleCompareDiff(v, other);
                                      }}
                                    >
                                      比对差异
                                    </Button>
                                  )}
                                  <Popconfirm
                                    title="确认回滚"
                                    description="将该分支回滚到上一历史版本？"
                                    onConfirm={() => handleRollbackBranch(id, title)}
                                    okText="回滚"
                                    cancelText="取消"
                                  >
                                    <Button size="small" icon={<RollbackOutlined />}>
                                      回滚
                                    </Button>
                                  </Popconfirm>
                                </Space>
                              </div>

                              <div style={{ fontSize: 11, color: 'var(--ds-text-muted)', marginTop: 4 }}>
                                版本 ID: {id} | 记录时间: {createdAt}
                              </div>

                              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 8, lineHeight: 1.6 }}>
                                {v.content || v.summary || '暂无详细大纲梗概'}
                              </div>
                            </div>
                          ),
                        };
                      })}
                    />
                  )}
                </Spin>
              </div>
            )}
          </div>
        )}

        {/* 创建分支推演弹窗 */}
        <Modal
          title="创建平行剧情推演分支"
          open={createBranchModalOpen}
          onOk={handleCreateBranch}
          onCancel={() => setCreateBranchModalOpen(false)}
          okText="创建分支"
          cancelText="取消"
          destroyOnClose
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12, marginTop: 12 }}>
            <div>
              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 4 }}>分支标题 *</div>
              <Input
                placeholder="例如：分支 B：主角堕入魔道反噬宗门"
                value={branchForm.title}
                onChange={(e) => setBranchForm({ ...branchForm, title: e.target.value })}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 4 }}>剧情题材 / 偏向风格</div>
              <Input
                placeholder="例如：暗黑流 / 逆袭 / 悬疑"
                value={branchForm.genre}
                onChange={(e) => setBranchForm({ ...branchForm, genre: e.target.value })}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 4 }}>分支标签（逗号分隔）</div>
              <Input
                placeholder="例如：反转, 牺牲, 伏笔揭晓"
                value={branchForm.tags}
                onChange={(e) => setBranchForm({ ...branchForm, tags: e.target.value })}
              />
            </div>
            <div>
              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 4 }}>分支因果大纲核心走向</div>
              <Input.TextArea
                rows={4}
                placeholder="描述该平行世界的核心冲突、主干事件与不同结局..."
                value={branchForm.content}
                onChange={(e) => setBranchForm({ ...branchForm, content: e.target.value })}
              />
            </div>
          </div>
        </Modal>

        {/* 分支差异对比弹窗 */}
        <Modal
          title="平行分支大纲版本对比 (Diff)"
          open={diffModalOpen}
          onCancel={() => setDiffModalOpen(false)}
          footer={<Button onClick={() => setDiffModalOpen(false)}>关闭</Button>}
          width={700}
        >
          {diffData && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                <div style={{ padding: 10, background: 'var(--ds-bg-subtle)', borderRadius: 6, border: '1px solid var(--ds-border)' }}>
                  <div style={{ fontWeight: 700, color: 'var(--ds-text-primary)' }}>
                    基准：{diffData.version1?.title || '版本 A'}
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--ds-text-muted)', marginTop: 2 }}>
                    ID: {diffData.version1?.outline_id || diffData.version1?.id}
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 6 }}>
                    {diffData.version1?.content || '暂无内容'}
                  </div>
                </div>

                <div style={{ padding: 10, background: 'var(--ds-bg-subtle)', borderRadius: 6, border: '1px solid var(--ds-border)' }}>
                  <div style={{ fontWeight: 700, color: 'var(--ds-accent)' }}>
                    比对：{diffData.version2?.title || '版本 B'}
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--ds-text-muted)', marginTop: 2 }}>
                    ID: {diffData.version2?.outline_id || diffData.version2?.id}
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 6 }}>
                    {diffData.version2?.content || '暂无内容'}
                  </div>
                </div>
              </div>

              {diffData.diff && (
                <div style={{ padding: 12, background: 'var(--ds-bg-card)', borderRadius: 6, border: '1px solid var(--ds-border)' }}>
                  <div style={{ fontWeight: 600, fontSize: 12, color: 'var(--ds-text-primary)', marginBottom: 6 }}>
                    差异分析解读：
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>
                    {typeof diffData.diff === 'string'
                      ? diffData.diff
                      : JSON.stringify(diffData.diff, null, 2)}
                  </div>
                </div>
              )}
            </div>
          )}
        </Modal>
      </Spin>
    </Drawer>
  );
};

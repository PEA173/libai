/**
 * Guard 检测面板 - 从 Novel-Forge 移植
 * 在编辑器中显示文本质量检测结果
 * + Canonical Store 冲突检测（Reader 分析）
 */

import { pinyinFilterOption } from '@/utils/pinyinSearch';
import React, { useState, useCallback, useEffect, useMemo } from 'react';
import {
  Card,
  Button,
  Tag,
  Progress,
  Collapse,
  List,
  Typography,
  Space,
  Badge,
  Spin,
  Empty,
  Alert,
  App,
  Select,
  InputNumber,
  Checkbox,
} from 'antd';
import {
  CheckCircleOutlined,
  WarningOutlined,
  CloseCircleOutlined,
  BugOutlined,
  FontSizeOutlined,
  FileTextOutlined,
  ThunderboltOutlined,
  ReloadOutlined,
  LinkOutlined,
  ExclamationCircleOutlined,
  BranchesOutlined,
  TeamOutlined,
  EyeOutlined,
} from '@ant-design/icons';
import client, { aiClient } from '../../api/client';
import { useNovelStore } from '../../stores/useNovelStore';
import {
  getCanonicalConflicts,
  getCanonicalRelationships,
  type CanonicalConflict,
  type CanonicalRelationship,
} from '../../api/canonical';
import { storyHealthApi, type StoryHealthResult } from '../../api/proseforgeApi';
import {
  foreshadowingsApi,
  causalityApi,
  analyticsApi,
  charactersApi,
} from '../../api/creative';
import {
  scanLocalConsistency,
  type LocalCharacterBrief,
} from '../../utils/localConsistencyScan';

const { Text } = Typography;
const { Panel } = Collapse;

interface GuardFinding {
  level: 'error' | 'warning' | 'info';
  category: string;
  subtype?: string;
  message: string;
  evidence?: string[];
  suggestion?: string;
}

interface GuardResult {
  status: 'pass' | 'warning' | 'fail';
  mode: string;
  score: number;
  guards_run: number;
  findings: GuardFinding[];
  findings_count: {
    error: number;
    warning: number;
    info: number;
  };
  summary: string;
}

interface GuardPanelProps {
  text: string;
  chapterNo?: number;
  novelId?: string;
}

interface CrossReviewFix {
  chapter_no: number;
  chapter_id: string;
  title: string;
  status: 'fixed' | 'rejected' | 'failed' | string;
  reason?: string;
  pre_version?: number | null;
  old_words?: number;
  new_words?: number;
  content?: string;
}

interface CrossReviewModelInfo {
  label?: string;
  provider?: string;
  model_id?: string;
}

// Guard 类型图标映射
const GUARD_ICONS: Record<string, React.ReactNode> = {
  anti_ai: <FontSizeOutlined />,
  hallucination: <BugOutlined />,
  padding: <FileTextOutlined />,
  meme_overuse: <ThunderboltOutlined />,
};

// 状态颜色映射
const STATUS_COLORS: Record<string, string> = {
  pass: 'var(--ds-success)',
  warning: 'var(--ds-warning-500)',
  fail: 'var(--ds-error)',
};

// 状态中文映射
const STATUS_TEXT: Record<string, string> = {
  pass: '通过',
  warning: '警告',
  fail: '未通过',
};

/**
 * Guard 检测面板组件
 */
const GuardPanel: React.FC<GuardPanelProps> = ({
  text,
  chapterNo = 1,
  novelId,
}) => {
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<GuardResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<string>('standard');

  // Canonical Store 冲突检测状态
  const [conflicts, setConflicts] = useState<CanonicalConflict[]>([]);
  const [conflictsLoading, setConflictsLoading] = useState(false);
  const [conflictsError, setConflictsError] = useState<string | null>(null);

  // 全书故事健康评估状态
  const [healthResult, setHealthResult] = useState<StoryHealthResult | null>(null);
  const [healthLoading, setHealthLoading] = useState(false);
  const [healthError, setHealthError] = useState<string | null>(null);

  const { arcResult, arcLoading, runArcCheck, chapters: storeChapters } = useNovelStore();
  const [localChars, setLocalChars] = useState<LocalCharacterBrief[]>([]);

  // Phase 4.2: 双模型交叉终审状态
  const { message } = App.useApp();
  const [crossStartCh, setCrossStartCh] = useState<number>(1);
  const [crossEndCh, setCrossEndCh] = useState<number>(3);
  const [crossFlagshipFirst3, setCrossFlagshipFirst3] = useState<boolean>(true);
  const [crossEvery20, setCrossEvery20] = useState<boolean>(false);
  const [crossLoading, setCrossLoading] = useState<boolean>(false);
  const [crossModelA, setCrossModelA] = useState<string>('');
  const [crossModelB, setCrossModelB] = useState<string>('');
  const [crossAutoFix, setCrossAutoFix] = useState<boolean>(false);
  const [crossModels, setCrossModels] = useState<Array<{ value: string; label: string; provider: string }>>([]);
  const [crossApplying, setCrossApplying] = useState<string>('');
  const [crossResult, setCrossResult] = useState<{
    initial_count: number;
    confirmed_count: number;
    dismissed_count: number;
    unverified_count?: number;
    confirmed: Array<{ id: string; chapter_no: number; category: string; issue: string; reason: string; fix?: string }>;
    dismissed: Array<{ id: string; chapter_no: number; category: string; issue: string; reason: string }>;
    unverified?: Array<{ id: string; chapter_no: number; category: string; issue: string; reason?: string }>;
    models?: { a?: CrossReviewModelInfo; b?: CrossReviewModelInfo; same_model?: boolean; note?: string };
    fixes?: CrossReviewFix[];
    warnings?: string[];
    session_id?: string;
  } | null>(null);

  // 双模型选择：只列可用文本模型；默认 A=当前模型、B=另一个 provider
  useEffect(() => {
    if (!novelId) return;
    let cancelled = false;
    void (async () => {
      try {
        const res: any = await aiClient.get('/ai/model-config');
        const d = res?.data ?? res;
        const list = Array.isArray(d?.models) ? d.models : [];
        const options = list
          .filter((m: any) => m && m.enabled !== false)
          .filter((m: any) => {
            const mid = String(m.modelId || '').toLowerCase();
            return !(mid.includes('vision') || mid.includes('视觉') || String(m.provider || '') === 'local-engine');
          })
          .map((m: any) => ({
            value: String(m.id || m.modelId || ''),
            label: String(m.name || m.modelId || m.id || ''),
            provider: String(m.provider || ''),
          }))
          .filter((o: { value: string }) => Boolean(o.value));
        if (cancelled) return;
        setCrossModels(options);
        const activeId = String(d?.activeModelId || d?.defaultModelId || '');
        const a = options.find((o: any) => o.value === activeId) || options[0];
        const b = options.find((o: any) => o.provider !== a?.provider) || options.find((o: any) => o.value !== a?.value);
        setCrossModelA(a?.value || '');
        setCrossModelB(b?.value || '');
      } catch (err) {
        console.warn('[GuardPanel] 读取模型列表失败:', err);
      }
    })();
    return () => { cancelled = true; };
  }, [novelId]);

  const runCrossReview = useCallback(async () => {
    if (!novelId) return;
    setCrossLoading(true);
    try {
      const res: any = await aiClient.post('/creative/pipeline/cross-review', {
        novel_id: novelId,
        start_chapter: crossStartCh,
        end_chapter: crossEndCh,
        flagship_first3: crossFlagshipFirst3,
        every_20_transition: crossEvery20,
        model_a: crossModelA || undefined,
        model_b: crossModelB || undefined,
        auto_fix: crossAutoFix,
      });
      const data = res?.data ?? res;
      setCrossResult(data);
      const fixes: CrossReviewFix[] = Array.isArray(data?.fixes) ? data.fixes : [];
      const applied = fixes.filter((f) => f.status === 'fixed' && f.content);
      for (const fix of applied) {
        const content = fix.content;
        if (!content) continue;
        const st = useNovelStore.getState();
        await st.updateChapter(fix.chapter_id, { content });
        if (st.currentChapter?.id === fix.chapter_id) {
          st.setCurrentChapter({ ...st.currentChapter, content });
        }
      }
      if (applied.length > 0) message.success(`终审完成，已精修 ${applied.length} 章`);
    } catch (err) {
      console.error('[GuardPanel] 双模型交叉终审失败:', err);
      message.error('终审没跑成：模型超时或不可用，请重试；一直失败就换快模型或缩小章范围');
    } finally {
      setCrossLoading(false);
    }
  }, [
    novelId, crossStartCh, crossEndCh, crossFlagshipFirst3, crossEvery20,
    crossModelA, crossModelB, crossAutoFix, message,
  ]);

  const rollbackCrossFix = useCallback(async (fix: CrossReviewFix) => {
    if (!novelId || !fix?.pre_version) return;
    setCrossApplying(fix.chapter_id);
    try {
      const res: any = await aiClient.post('/creative/pipeline/cross-review/rollback', {
        novel_id: novelId,
        chapter_id: fix.chapter_id,
        version: fix.pre_version,
      });
      const d = res?.data ?? res;
      if (typeof d?.content === 'string') {
        const st = useNovelStore.getState();
        await st.updateChapter(fix.chapter_id, { content: d.content });
        if (st.currentChapter?.id === fix.chapter_id) {
          st.setCurrentChapter({ ...st.currentChapter, content: d.content });
        }
      }
      message.success(`第${fix.chapter_no}章已还原到精修前`);
    } catch (err) {
      console.error('[GuardPanel] 还原原稿失败:', err);
      message.error('还原失败，请稍后再试');
    } finally {
      setCrossApplying('');
    }
  }, [novelId, message]);

  useEffect(() => {
    if (!novelId) {
      setLocalChars([]);
      return;
    }
    let cancelled = false;
    void charactersApi
      .list(novelId)
      .then((res: any) => {
        if (cancelled) return;
        const rawList = Array.isArray(res?.data?.characters)
          ? res.data.characters
          : Array.isArray(res?.data)
            ? res.data
            : Array.isArray(res)
              ? res
              : [];
        setLocalChars(
          rawList
            .filter((c: any) => c && typeof c.name === 'string')
            .map((c: any) => ({
              name: String(c.name),
              gender: c.gender ? String(c.gender) : undefined,
              status: c.status ? String(c.status) : undefined,
              description: c.description ? String(c.description) : undefined,
            })),
        );
      })
      .catch((err) => {
        console.warn('[GuardPanel] 加载角色档案用于本地防吃书初筛失败:', err);
      });
    return () => {
      cancelled = true;
    };
  }, [novelId]);

  const localReport = useMemo(
    () =>
      scanLocalConsistency({
        currentText: text,
        currentChapterNo: chapterNo,
        chapters: (storeChapters || [])
          .filter((c: any) => !novelId || String(c.novelId) === String(novelId))
          .map((c: any) => ({
            id: String(c.id),
            title: String(c.title || ''),
            chapterNum:
              typeof c.chapterNum === 'number'
                ? c.chapterNum
                : typeof c.chapterNumber === 'number'
                  ? c.chapterNumber
                  : undefined,
          })),
        characters: localChars,
      }),
    [text, chapterNo, storeChapters, novelId, localChars],
  );

  // 加载全书故事健康评估
  const loadStoryHealth = useCallback(async () => {
    const targetNovelId = novelId || '1';
    setHealthLoading(true);
    setHealthError(null);
    try {
      const res: any = await storyHealthApi.get(targetNovelId);
      const payload = (res?.data?.data || res?.data || res) as StoryHealthResult;
      setHealthResult(payload);
    } catch (err: any) {
      setHealthError(err?.message || '获取故事健康评估失败');
    } finally {
      setHealthLoading(false);
    }
  }, [novelId]);

  // 加载 Canonical 冲突数据
  const loadConflicts = useCallback(async () => {
    if (!novelId) return;
    setConflictsLoading(true);
    setConflictsError(null);
    try {
      const data = await getCanonicalConflicts(novelId);
      setConflicts(data);
    } catch (err: any) {
      setConflictsError(err?.message || '冲突检测数据加载失败');
    } finally {
      setConflictsLoading(false);
    }
  }, [novelId]);

  // 伏笔与因果链状态
  const [foreshadowings, setForeshadowings] = useState<any[]>([]);
  const [causalities, setCausalities] = useState<any[]>([]);
  const [plotLoading, setPlotLoading] = useState(false);
  const [plotError, setPlotError] = useState<string | null>(null);
  const [lifecycleResult, setLifecycleResult] = useState<any | null>(null);

  // 角色关系拓扑矩阵状态
  const [relationships, setRelationships] = useState<CanonicalRelationship[]>([]);
  const [relationshipsLoading, setRelationshipsLoading] = useState(false);
  const [relationshipsError, setRelationshipsError] = useState<string | null>(null);

  // 多角色知情差沙盘状态（阶段 M.1）
  const [infoGapResult, setInfoGapResult] = useState<any | null>(null);
  const [infoGapLoading, setInfoGapLoading] = useState(false);
  const [infoGapError, setInfoGapError] = useState<string | null>(null);


  // 弧线检查维度
  const [arcDimension, setArcDimension] = useState<string>('all');
  const [activeSnippet, setActiveSnippet] = useState<string>('');

  useEffect(() => {
    const handleParaActive = (e: any) => {
      if (e?.detail?.text) {
        setActiveSnippet(e.detail.text);
      }
    };
    window.addEventListener('editor-paragraph-active', handleParaActive);
    return () => window.removeEventListener('editor-paragraph-active', handleParaActive);
  }, []);

  const handleJumpToSnippet = useCallback((snippet: string) => {
    if (!snippet || typeof window === 'undefined') return;
    window.dispatchEvent(new CustomEvent('editor-jump-citation', { detail: { snippet } }));
  }, []);

  // 加载角色关系拓扑数据
  const loadRelationships = useCallback(async () => {
    if (!novelId) return;
    setRelationshipsLoading(true);
    setRelationshipsError(null);
    try {
      const data = await getCanonicalRelationships(novelId);
      setRelationships(Array.isArray(data) ? data : []);
    } catch (err: any) {
      setRelationshipsError(err?.message || '角色关系矩阵加载失败');
    } finally {
      setRelationshipsLoading(false);
    }
  }, [novelId]);

  const handleRunArcCheck = useCallback(() => {
    const checkTypes = arcDimension === 'all' ? undefined : [arcDimension];
    void runArcCheck(novelId || 1, checkTypes);
  }, [arcDimension, novelId, runArcCheck]);

  // 加载伏笔与因果拓扑及生命周期闭环
  const loadPlotTracking = useCallback(async () => {
    if (!novelId) return;
    setPlotLoading(true);
    setPlotError(null);
    try {
      const [fRes, cRes, lRes] = await Promise.all([
        foreshadowingsApi.list(novelId),
        causalityApi.list(novelId),
        foreshadowingsApi.checkLifecycle(novelId).catch((err) => {
          console.warn('[GuardPanel] 伏笔生命周期检查降级:', err);
          return null;
        }),
      ]);
      setForeshadowings(Array.isArray(fRes?.data) ? fRes.data : []);
      setCausalities(Array.isArray(cRes?.data) ? cRes.data : []);
      if (lRes) {
        const lData = (lRes as any)?.data?.data || (lRes as any)?.data || lRes;
        setLifecycleResult(lData);
      }
    } catch (err: any) {
      setPlotError(err?.message || '伏笔与因果数据加载失败');
    } finally {
      setPlotLoading(false);
    }
  }, [novelId]);

  // 加载多角色知情差沙盘数据
  const loadInfoGap = useCallback(async () => {
    if (!novelId) return;
    setInfoGapLoading(true);
    setInfoGapError(null);
    try {
      const res: any = await analyticsApi.getInformationGap(novelId);
      const data = res?.data?.data || res?.data || res;
      setInfoGapResult(data);
    } catch (err: any) {
      setInfoGapError(err?.message || '知情差推演沙盘加载失败');
    } finally {
      setInfoGapLoading(false);
    }
  }, [novelId]);

  // 运行世界观公理冲突检测（阶段 N.1）
  // 初始加载冲突、伏笔因果、角色关系与知情差数据
  useEffect(() => {
    if (novelId) {
      loadConflicts();
      loadPlotTracking();
      loadRelationships();
      loadInfoGap();
    }
  }, [novelId, loadConflicts, loadPlotTracking, loadRelationships, loadInfoGap]);

  // 运行 Guard 检测
  const runGuardCheck = useCallback(async () => {
    if (!text || text.trim().length === 0) {
      setError('文本内容为空，无法检测');
      return;
    }

    setLoading(true);
    setError(null);

    try {
      const response = await client.post('/guard/check', {
        text,
        chapter_no: chapterNo,
        mode,
      });

      setResult(response as unknown as GuardResult);
    } catch (err: any) {
      setError(err?.response?.data?.detail || '本地体检没跑成，请重试');
    } finally {
      setLoading(false);
    }
  }, [text, chapterNo, mode]);

  // 获取状态图标
  const getStatusIcon = (status: string) => {
    switch (status) {
      case 'pass':
        return <CheckCircleOutlined style={{ color: STATUS_COLORS.pass }} />;
      case 'warning':
        return <WarningOutlined style={{ color: STATUS_COLORS.warning }} />;
      case 'fail':
        return <CloseCircleOutlined style={{ color: STATUS_COLORS.fail }} />;
      default:
        return null;
    }
  };

  // 获取发现级别颜色
  const getFindingLevelColor = (level: string) => {
    switch (level) {
      case 'error':
        return 'red';
      case 'warning':
        return 'orange';
      case 'info':
        return 'blue';
      default:
        return 'default';
    }
  };

  // 获取发现级别文本
  const getFindingLevelText = (level: string) => {
    switch (level) {
      case 'error':
        return '错误';
      case 'warning':
        return '警告';
      case 'info':
        return '提示';
      default:
        return level;
    }
  };

  return (
    <Card
      title={
        <Space>
          <ThunderboltOutlined />
          <span>章节质量体检</span>
        </Space>
      }
      extra={
        <Space>
          <select
            value={mode}
            onChange={(e) => setMode(e.target.value)}
            style={{ padding: '4px 8px', borderRadius: 4 }}
          >
            <option value="draft">初稿检查</option>
            <option value="standard">标准检查</option>
            <option value="submission">发布检查</option>
          </select>
          <Button
            type="primary"
            icon={<ReloadOutlined />}
            onClick={runGuardCheck}
            loading={loading}
            size="small"
          >
            检测
          </Button>
        </Space>
      }
      size="small"
      style={{ marginBottom: 16 }}
    >
      {/* Phase 1.2: 本地秒查（0 消耗）：高频词透镜 + 防吃书初筛 */}
      <Collapse
        size="small"
        defaultActiveKey={
          localReport.issues.length > 0 || localReport.highFreqWords.length > 0
            ? ['local-fast-scan']
            : []
        }
        style={{ marginBottom: 14 }}
        items={[
          {
            key: 'local-fast-scan',
            label: (
              <Space size={6} data-testid="local-consistency-panel">
                <EyeOutlined style={{ color: 'var(--ds-accent)' }} />
                <Text strong style={{ fontSize: 12.5 }}>
                  本地秒查（0 消耗）
                </Text>
                <Tag color={localReport.issues.length > 0 ? 'error' : 'success'} style={{ marginInlineEnd: 0, fontSize: 11 }}>
                  防吃书 {localReport.issues.length}
                </Tag>
                <Tag color={localReport.highFreqWords.length > 0 ? 'warning' : 'default'} style={{ marginInlineEnd: 0, fontSize: 11 }}>
                  高频词 {localReport.highFreqWords.length}
                </Tag>
              </Space>
            ),
            children: (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div>
                  <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
                    本章高频词透镜（重复 ≥4 次）
                  </div>
                  {localReport.highFreqWords.length === 0 ? (
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      未发现明显重复口癖词，用词节奏良好。
                    </Text>
                  ) : (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                      {localReport.highFreqWords.map((hit) => (
                        <Tag
                          key={hit.word}
                          color={hit.count >= 8 ? 'error' : 'warning'}
                          title={hit.snippet}
                          style={{ marginInlineEnd: 0, fontSize: 11.5 }}
                        >
                          {hit.word} ×{hit.count}
                        </Tag>
                      ))}
                    </div>
                  )}
                </div>

                <div>
                  <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>
                    本地防吃书初筛（编号断层 / 重名 / 错名 / 性别 / 已故）
                  </div>
                  {localReport.issues.length === 0 ? (
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      本章与目录未发现明显吃书隐患。
                    </Text>
                  ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      {localReport.issues.map((issue) => (
                        <div
                          key={issue.id}
                          style={{
                            padding: '6px 8px',
                            borderRadius: 6,
                            border: '1px solid var(--ds-border)',
                            background: 'var(--ds-surface-elevated)',
                            fontSize: 12,
                          }}
                        >
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 2 }}>
                            <Tag
                              color={issue.severity === 'error' ? 'error' : 'warning'}
                              style={{ marginInlineEnd: 0, fontSize: 10.5 }}
                            >
                              {issue.severity === 'error' ? '硬伤' : '提示'}
                            </Tag>
                            <Text strong style={{ fontSize: 12 }}>{issue.title}</Text>
                          </div>
                          <div style={{ color: 'var(--ds-text-secondary)', fontSize: 11.5 }}>
                            {issue.detail}
                          </div>
                          {issue.snippet && (
                            <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 11, marginTop: 2 }}>
                              片段：{issue.snippet}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            ),
          },
        ]}
      />

      {/* Phase 4.2: 双模型交叉终审折叠区 */}
      <Collapse
        size="small"
        style={{ marginBottom: 14 }}
        items={[
          {
            key: 'dual-model-cross-review',
            label: (
              <Space size={6} data-testid="dual-model-cross-review-panel">
                <BranchesOutlined style={{ color: 'var(--ds-accent)' }} />
                <Text strong style={{ fontSize: 12.5 }}>
                  双模型交叉终审（耗两个模型：初审 + 复核驳回误报）
                </Text>
                {crossResult && (
                  <Tag color="blue" style={{ marginInlineEnd: 0, fontSize: 11 }}>
                    确认 {crossResult.confirmed_count} / 驳回 {crossResult.dismissed_count}
                  </Tag>
                )}
              </Space>
            ),
            children: (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <Space wrap size={8}>
                  <Text style={{ fontSize: 12 }}>起止章：</Text>
                  <InputNumber size="small" min={1} max={2000} value={crossStartCh} onChange={(v) => setCrossStartCh(Number(v) || 1)} style={{ width: 66 }} />
                  <Text style={{ fontSize: 12 }}>至</Text>
                  <InputNumber size="small" min={1} max={2000} value={crossEndCh} onChange={(v) => setCrossEndCh(Number(v) || 3)} style={{ width: 66 }} />
                  <Button size="small" type="primary" loading={crossLoading} onClick={() => void runCrossReview()}>
                    启动双模型终审
                  </Button>
                </Space>
                <Space wrap size={8}>
                  <Text style={{ fontSize: 12 }}>初审模型：</Text>
                  <Select
                    size="small"
                    style={{ width: 210 }}
                    value={crossModelA || undefined}
                    onChange={(v) => setCrossModelA(String(v || ''))}
                    options={crossModels.map((m) => ({ value: m.value, label: `${m.label}（${m.provider}）` }))}
                    placeholder="默认当前模型"
                    showSearch
                    filterOption={pinyinFilterOption}
                  />
                  <Text style={{ fontSize: 12 }}>复核模型：</Text>
                  <Select
                    size="small"
                    style={{ width: 210 }}
                    value={crossModelB || undefined}
                    onChange={(v) => setCrossModelB(String(v || ''))}
                    options={crossModels.map((m) => ({ value: m.value, label: `${m.label}（${m.provider}）` }))}
                    placeholder="默认另一个模型"
                    showSearch
                    filterOption={pinyinFilterOption}
                  />
                  <Checkbox checked={crossAutoFix} onChange={(e) => setCrossAutoFix(e.target.checked)} style={{ fontSize: 12 }}>
                    确认项自动精修（改前存快照）
                  </Checkbox>
                </Space>
                <Space wrap size={12}>
                  <Checkbox checked={crossFlagshipFirst3} onChange={(e) => setCrossFlagshipFirst3(e.target.checked)} style={{ fontSize: 12 }}>
                    黄金前三章强化
                  </Checkbox>
                  <Checkbox checked={crossEvery20} onChange={(e) => setCrossEvery20(e.target.checked)} style={{ fontSize: 12 }}>
                    每 20 章过渡专检
                  </Checkbox>
                </Space>
                {crossResult?.models?.same_model && (
                  <Alert
                    type="warning"
                    showIcon
                    description={crossResult.models.note || '当前只配置了一个模型，初审与复核为同一模型'}
                  />
                )}
                {crossResult && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    <Space size={8}>
                      <Tag>初审 {crossResult.initial_count} 条</Tag>
                      <Tag color="error">复核确认 {crossResult.confirmed_count} 条</Tag>
                      <Tag color="success">已驳回误报 {crossResult.dismissed_count} 条</Tag>
                      {(crossResult.unverified_count || 0) > 0 && (
                        <Tag color="warning">未复核 {crossResult.unverified_count} 条</Tag>
                      )}
                    </Space>
                    {crossResult.models?.a && (
                      <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>
                        本次模型：{crossResult.models.a.label || crossResult.models.a.model_id} ×{' '}
                        {crossResult.models.b?.label || crossResult.models.b?.model_id}
                      </div>
                    )}
                    {crossResult.fixes && crossResult.fixes.length > 0 && (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                        <Text strong style={{ fontSize: 12 }}>精修结果</Text>
                        {crossResult.fixes.map((fix) => (
                          <div
                            key={`${fix.chapter_id}-${fix.status}`}
                            style={{ padding: '6px 8px', borderRadius: 6, border: '1px solid var(--ds-border)' }}
                          >
                            <Space size={6} wrap>
                              <Tag
                                color={fix.status === 'fixed' ? 'success' : fix.status === 'rejected' ? 'warning' : 'error'}
                                style={{ fontSize: 10.5 }}
                              >
                                第{fix.chapter_no}章 {fix.status === 'fixed' ? '已精修' : fix.status === 'rejected' ? '已拒绝' : '失败'}
                              </Tag>
                              {fix.status === 'fixed' ? (
                                <Text style={{ fontSize: 11.5 }}>{fix.old_words} → {fix.new_words} 字</Text>
                              ) : (
                                <Text style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>{fix.reason}</Text>
                              )}
                              {fix.status === 'fixed' && fix.pre_version ? (
                                <Button
                                  size="small"
                                  loading={crossApplying === fix.chapter_id}
                                  onClick={() => void rollbackCrossFix(fix)}
                                >
                                  还原原稿
                                </Button>
                              ) : null}
                            </Space>
                          </div>
                        ))}
                      </div>
                    )}
                    {crossResult.confirmed.map((item) => (
                      <div key={item.id} style={{ padding: '6px 8px', borderRadius: 6, border: '1px solid var(--ds-border)', fontSize: 12 }}>
                        <div>
                          <Tag color="error" style={{ fontSize: 10.5 }}>第{item.chapter_no}章 · {item.category}</Tag>
                          <Text strong>{item.issue}</Text>
                        </div>
                        <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', marginTop: 2 }}>
                          复核依据：{item.reason}{item.fix ? ` ｜ 改法：${item.fix}` : ''}
                        </div>
                      </div>
                    ))}
                    {crossResult.dismissed.length > 0 && (
                      <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                        已驳回误报：{crossResult.dismissed.map((d) => `「${d.issue}」(${d.reason})`).join('；')}
                      </div>
                    )}
                    {crossResult.warnings && crossResult.warnings.length > 0 && (
                      <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                        提示：{crossResult.warnings.slice(0, 4).join('；')}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ),
          },
        ]}
      />

      {/* 错误提示 */}
      {error && (
        <Alert
          description={error}
          type="error"
          showIcon
          closable
          onClose={() => setError(null)}
          style={{ marginBottom: 16 }}
        />
      )}

      {/* 加载状态 */}
      {loading && (
        <div style={{ textAlign: 'center', padding: '20px 0' }}>
          <Space direction="vertical" align="center">
            <Spin size="large" />
            <Text type="secondary">正在检测...</Text>
          </Space>
        </div>
      )}

      {/* 检测结果 */}
      {!loading && result && (
        <>
          {/* 总体状态 */}
          <div style={{ marginBottom: 16, textAlign: 'center' }}>
            <div style={{ marginBottom: 8 }}>
              {getStatusIcon(result.status)}
              <Text strong style={{ marginLeft: 8, fontSize: 16 }}>
                {STATUS_TEXT[result.status]}
              </Text>
            </div>
            <Progress
              percent={result.score}
              status={
                result.status === 'pass'
                  ? 'success'
                  : result.status === 'warning'
                  ? 'active'
                  : 'exception'
              }
              strokeColor={STATUS_COLORS[result.status]}
              style={{ marginBottom: 8 }}
            />
            <Text type="secondary">
              已运行 {result.guards_run} 项检查 | 平均分 {result.score}/100
            </Text>
          </div>

          {/* 发现统计 */}
          <div style={{ marginBottom: 16 }}>
            <Space size="large">
              <Badge
                count={result.findings_count.error}
                showZero
                overflowCount={99}
                style={{ backgroundColor: 'var(--ds-error)' }}
              >
                <Tag color="red">错误</Tag>
              </Badge>
              <Badge
                count={result.findings_count.warning}
                showZero
                overflowCount={99}
                style={{ backgroundColor: 'var(--ds-warning-500)' }}
              >
                <Tag color="orange">警告</Tag>
              </Badge>
              <Badge
                count={result.findings_count.info}
                showZero
                overflowCount={99}
                style={{ backgroundColor: 'var(--ds-accent)' }}
              >
                <Tag color="blue">提示</Tag>
              </Badge>
            </Space>
          </div>

          {/* 发现详情 */}
          {result.findings.length > 0 ? (
            <Collapse size="small">
              <Panel
                header={`检测发现 (${result.findings.length})`}
                key="findings"
              >
                <List
                  dataSource={result.findings}
                  renderItem={(finding: GuardFinding) => (
                    <List.Item>
                      <List.Item.Meta
                        avatar={
                          GUARD_ICONS[finding.category] || (
                            <BugOutlined />
                          )
                        }
                        title={
                          <Space>
                            <Tag color={getFindingLevelColor(finding.level)}>
                              {getFindingLevelText(finding.level)}
                            </Tag>
                            <Text>{finding.message}</Text>
                          </Space>
                        }
                        description={
                          <div>
                            {finding.evidence && finding.evidence.length > 0 && (
                              <div style={{ marginBottom: 8 }}>
                                <Text type="secondary">证据：</Text>
                                {finding.evidence.map((e, i) => (
                                  <Tag key={i} style={{ marginTop: 4 }}>
                                    {e}
                                  </Tag>
                                ))}
                              </div>
                            )}
                            {finding.suggestion && (
                              <div>
                                <Text type="secondary">建议：</Text>
                                <Text>{finding.suggestion}</Text>
                              </div>
                            )}
                          </div>
                        }
                      />
                    </List.Item>
                  )}
                />
              </Panel>
            </Collapse>
          ) : (
            <Empty description="暂无检测发现" />
          )}

          {/* 摘要 */}
          <div style={{ marginTop: 16 }}>
            <Text type="secondary">{result.summary}</Text>
          </div>
        </>
      )}

      {/* 空状态 */}
      {!loading && !result && !error && (
        <Empty description="点击检测按钮开始文本质量检测" />
      )}

      {/* 进阶全书与跨章精查（折叠收纳，主屏聚焦本地秒查 + 双模型终审 + 本章体检） */}
      <Collapse
        size="small"
        style={{ marginTop: 16 }}
        items={[
          {
            key: 'advanced-book-audit',
            label: (
              <Text strong style={{ fontSize: 12.5 }}>
                进阶全书与跨章精查（全书体检 / 跨章连贯 / 设定冲突 / 伏笔）
              </Text>
            ),
            children: (
              <div>
      {/* 全书故事健康评估 */}
      <div style={{ paddingTop: 4 }}>
        <Space style={{ marginBottom: 8 }}>
          <FileTextOutlined />
          <Text strong>全书整体体检</Text>
          <Button size="small" onClick={loadStoryHealth} loading={healthLoading}>
            评估全书健康
          </Button>
        </Space>
        {healthLoading && <Spin size="small" />}
        {healthError && (
          <Alert
            description={healthError}
            type="warning"
            showIcon
            closable
            onClose={() => setHealthError(null)}
            style={{ marginBottom: 8 }}
          />
        )}
        {!healthLoading && healthResult && (
          <div style={{ marginBottom: 8, padding: 8, background: 'var(--ds-bg-container-secondary)', borderRadius: 6 }}>
            <Space style={{ marginBottom: 6 }}>
              <Tag color={healthResult.status === 'OK' ? 'green' : 'orange'}>
                {healthResult.status === 'OK' ? '健康状态良好' : healthResult.status}
              </Tag>
              <Text type="secondary" style={{ fontSize: 12 }}>
                已建合同: {healthResult.contract_count} · 提交记录: {healthResult.commit_count}
              </Text>
            </Space>
            {healthResult.empty_hints && healthResult.empty_hints.length > 0 && (
              <div style={{ marginTop: 4 }}>
                {healthResult.empty_hints.map((hint, idx) => (
                  <Text key={idx} type="secondary" style={{ display: 'block', fontSize: 12 }}>
                    · {hint}
                  </Text>
                ))}
              </div>
            )}
            {healthResult.warnings && healthResult.warnings.length > 0 && (
              <List
                size="small"
                dataSource={healthResult.warnings}
                renderItem={(w: string) => (
                  <List.Item style={{ padding: '2px 0' }}>
                    <Text type="warning" style={{ fontSize: 12 }}>⚠ {w}</Text>
                  </List.Item>
                )}
              />
            )}
          </div>
        )}
      </div>

      {/* 高阶故事一致性检测 */}
      <div style={{ marginTop: 16, borderTop: '1px solid var(--ds-border)', paddingTop: 16 }}>
        <Space style={{ marginBottom: 8 }} wrap>
          <LinkOutlined />
          <Text strong>跨章连贯性检查</Text>
          <Select
            size="small"
            value={arcDimension}
            onChange={setArcDimension}
            style={{ width: 130 }}
            options={[
              { value: 'all', label: '全维度检查' },
              { value: 'physical', label: '物理连续性' },
              { value: 'emotional', label: '情感连续性' },
              { value: 'item', label: '物品道具轨迹' },
              { value: 'promise', label: '伏笔与读者承诺' },
              { value: 'thread', label: '剧情主线休眠' },
            ]}
          />
          <Button size="small" onClick={handleRunArcCheck} loading={arcLoading}>
            运行检查
          </Button>
        </Space>
        {arcLoading && <Spin size="small" />}
        {!arcLoading && arcResult && (
          <>
            <Space style={{ marginBottom: 8 }}>
              <Tag color={arcResult.status === 'OK' ? 'green' : arcResult.status === 'WARN' ? 'orange' : 'red'}>
                {arcResult.status || 'N/A'}
              </Tag>
              <Text type="secondary">问题: {arcResult.total_findings}</Text>
            </Space>
            {arcResult.findings && arcResult.findings.length > 0 && (
              <List
                size="small"
                dataSource={arcResult.findings.slice(0, 8)}
                renderItem={(item: any) => (
                  <List.Item>
                    <Space>
                      <Tag color={item.severity === 'critical' ? 'red' : 'orange'}>{item.severity}</Tag>
                      <Text style={{ fontSize: 12 }}>{item.message}</Text>
                    </Space>
                  </List.Item>
                )}
              />
            )}
          </>
        )}
        {!arcLoading && !arcResult && (
          <Text type="secondary" style={{ fontSize: 12 }}>选择维度并点击按钮检测跨章一致性</Text>
        )}
      </div>

      {/* Canonical Store 冲突检测（Reader 分析） */}
      <div style={{ marginTop: 16, borderTop: '1px solid var(--ds-border)', paddingTop: 16 }}>
        <Space style={{ marginBottom: 8 }}>
          <ExclamationCircleOutlined />
          <Text strong>设定冲突检测</Text>
          <Button size="small" onClick={loadConflicts} loading={conflictsLoading}>
            刷新冲突
          </Button>
        </Space>

        {/* 冲突加载中 */}
        {conflictsLoading && <Spin size="small" />}

        {/* 冲突加载失败 */}
        {!conflictsLoading && conflictsError && (
          <Alert
            description={conflictsError}
            type="warning"
            showIcon
            closable
            onClose={() => setConflictsError(null)}
            style={{ marginBottom: 8 }}
          />
        )}

        {/* 冲突列表 */}
        {!conflictsLoading && !conflictsError && (
          <>
            {conflicts.length > 0 ? (
              <>
                <Space style={{ marginBottom: 8 }}>
                  <Badge
                    count={conflicts.length}
                    showZero
                    overflowCount={99}
                    style={{ backgroundColor: 'var(--ds-error)' }}
                  >
                    <Tag color="red">冲突</Tag>
                  </Badge>
                </Space>
                <List
                  size="small"
                  dataSource={conflicts.slice(0, 10)}
                  renderItem={(conflict: CanonicalConflict) => (
                    <List.Item>
                      <List.Item.Meta
                        avatar={
                          <ExclamationCircleOutlined
                            style={{
                              color: conflict.severity === 'critical' ? 'var(--ds-error)' :
                                     conflict.severity === 'high' ? 'var(--ds-warning-500)' : 'var(--ds-accent)',
                              fontSize: 16,
                            }}
                          />
                        }
                        title={
                          <Space>
                            <Tag color={
                              conflict.severity === 'critical' ? 'red' :
                              conflict.severity === 'high' ? 'orange' : 'blue'
                            }>
                              {conflict.type}
                            </Tag>
                            <Text style={{ fontSize: 12 }}>{conflict.description}</Text>
                          </Space>
                        }
                        description={
                          conflict.entities && conflict.entities.length > 0 && (
                            <Space size={4}>
                              <Text type="secondary" style={{ fontSize: 11 }}>相关实体：</Text>
                              {conflict.entities.map((entity, i) => (
                                <Tag
                                  key={i}
                                  style={{ fontSize: 11, cursor: 'pointer' }}
                                  onClick={() => handleJumpToSnippet(entity)}
                                >
                                  {entity}
                                </Tag>
                              ))}
                            </Space>
                          )
                        }
                      />
                    </List.Item>
                  )}
                />
              </>
            ) : (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description="无设定冲突"
              />
            )}
          </>
        )}

        {/* 无 novelId 时的提示 */}
        {!novelId && !conflictsLoading && (
          <Text type="secondary" style={{ fontSize: 12 }}>
            未指定小说，无法加载冲突数据
          </Text>
        )}
      </div>

      {/* 伏笔与因果拓扑检测 */}
      <div style={{ marginTop: 16, borderTop: '1px solid var(--ds-border)', paddingTop: 16 }}>
        <Space style={{ marginBottom: 8 }}>
          <BranchesOutlined />
          <Text strong>伏笔与因果拓扑检测</Text>
          <Button size="small" onClick={loadPlotTracking} loading={plotLoading}>
            刷新数据
          </Button>
        </Space>

        {plotLoading && <Spin size="small" />}

        {!plotLoading && plotError && (
          <Alert
            description={plotError}
            type="warning"
            showIcon
            closable
            onClose={() => setPlotError(null)}
            style={{ marginBottom: 8 }}
          />
        )}

        {!plotLoading && !plotError && (
          <>
            <Space style={{ marginBottom: 8 }} wrap>
              <Tag color="cyan">伏笔: {foreshadowings.length}</Tag>
              <Tag color="purple">因果链: {causalities.length}</Tag>
              {lifecycleResult?.score !== undefined && (
                <Tag color={lifecycleResult.score >= 80 ? 'green' : lifecycleResult.score >= 60 ? 'orange' : 'red'}>
                  闭环分: {lifecycleResult.score}/100
                </Tag>
              )}
              {Boolean(lifecycleResult?.dormant_count && lifecycleResult.dormant_count > 0) && (
                <Tag color="gold">
                  休眠线索: {lifecycleResult.dormant_count}
                </Tag>
              )}
              {foreshadowings.filter(f => f.status !== 'resolved').length > 0 && (
                <Tag color="volcano">
                  待收束: {foreshadowings.filter(f => f.status !== 'resolved').length}
                </Tag>
              )}
            </Space>

            {foreshadowings.length > 0 || causalities.length > 0 ? (
              <List
                size="small"
                dataSource={[
                  ...foreshadowings.map(f => ({ ...f, _kind: 'foreshadowing' })),
                  ...causalities.map(c => ({ ...c, _kind: 'causality' })),
                ].slice(0, 8)}
                renderItem={(item: any) => {
                  const title = item.title || item.name || '';
                  const isRelated = Boolean(activeSnippet && title && activeSnippet.includes(title));
                  return (
                    <List.Item
                      style={{
                        padding: '4px 6px',
                        borderRadius: 4,
                        marginBottom: 4,
                        background: isRelated ? 'var(--ds-info-50)' : 'transparent',
                        border: isRelated ? '1px solid var(--ds-info-500)' : '1px solid transparent',
                        transition: 'all 0.2s ease',
                      }}
                    >
                      <Space size={6} style={{ width: '100%', justifyContent: 'space-between' }}>
                        <Space size={4}>
                          <Tag color={item._kind === 'foreshadowing' ? 'blue' : 'purple'}>
                            {item._kind === 'foreshadowing' ? '伏笔' : '因果'}
                          </Tag>
                          <Text style={{ fontSize: 12 }}>{title || '未命名'}</Text>
                          {isRelated && (
                            <Tag color="processing" style={{ fontSize: 10 }}>当前段落</Tag>
                          )}
                          {item.status && (
                            <Tag color={item.status === 'resolved' ? 'green' : 'gold'} style={{ fontSize: 10 }}>
                              {item.status === 'resolved' ? '已回收' : '待回收'}
                            </Tag>
                          )}
                        </Space>
                        {title && (
                          <Button
                            type="link"
                            size="small"
                            style={{ fontSize: 11, padding: 0 }}
                            onClick={() => handleJumpToSnippet(title)}
                          >
                            定位
                          </Button>
                        )}
                      </Space>
                    </List.Item>
                  );
                }}
              />
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无伏笔或因果记录" />
            )}
          </>
        )}
      </div>

      {/* 角色关系拓扑矩阵 */}
      <div style={{ marginTop: 16, borderTop: '1px solid var(--ds-border)', paddingTop: 16 }}>
        <Space style={{ marginBottom: 8 }}>
          <TeamOutlined />
          <Text strong>角色关系拓扑矩阵</Text>
          <Button size="small" onClick={loadRelationships} loading={relationshipsLoading}>
            刷新矩阵
          </Button>
        </Space>

        {relationshipsLoading && <Spin size="small" />}

        {!relationshipsLoading && relationshipsError && (
          <Alert
            description={relationshipsError}
            type="warning"
            showIcon
            closable
            onClose={() => setRelationshipsError(null)}
            style={{ marginBottom: 8 }}
          />
        )}

        {!relationshipsLoading && !relationshipsError && (
          <>
            <Space style={{ marginBottom: 8 }}>
              <Tag color="geekblue">关系数: {relationships.length}</Tag>
            </Space>

            {relationships.length > 0 ? (
              <List
                size="small"
                dataSource={relationships.slice(0, 10)}
                renderItem={(rel: CanonicalRelationship) => {
                  const sName = rel.source_name || `角色#${rel.source_character_id}`;
                  const tName = rel.target_name || `角色#${rel.target_character_id}`;
                  return (
                    <List.Item style={{ padding: '4px 6px' }}>
                      <Space size={6} style={{ width: '100%', justifyContent: 'space-between' }} wrap>
                        <Space size={4} wrap>
                          <Tag
                            color="cyan"
                            style={{ cursor: 'pointer' }}
                            onClick={() => handleJumpToSnippet(sName)}
                          >
                            {sName}
                          </Tag>
                          <Text type="secondary" style={{ fontSize: 11 }}>
                            {rel.relation_type || '关联'}
                          </Text>
                          <Tag
                            color="geekblue"
                            style={{ cursor: 'pointer' }}
                            onClick={() => handleJumpToSnippet(tName)}
                          >
                            {tName}
                          </Tag>
                          {rel.affinity_score !== null && rel.affinity_score !== undefined && (
                            <Tag color={rel.affinity_score >= 0 ? 'green' : 'volcano'} style={{ fontSize: 10 }}>
                              好感 {rel.affinity_score}
                            </Tag>
                          )}
                          {rel.description && (
                            <Text type="secondary" style={{ fontSize: 11 }}>
                              ({rel.description})
                            </Text>
                          )}
                        </Space>
                        <Button
                          type="link"
                          size="small"
                          style={{ fontSize: 11, padding: 0 }}
                          onClick={() => handleJumpToSnippet(sName)}
                        >
                          定位
                        </Button>
                      </Space>
                    </List.Item>
                  );
                }}
              />
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无角色关系记录" />
            )}
          </>
        )}
      </div>

      {/* 多角色知情差沙盘（阶段 M.1） */}
      <div style={{ marginTop: 16, borderTop: '1px solid var(--ds-border)', paddingTop: 16 }}>
        <Space style={{ marginBottom: 8 }}>
          <EyeOutlined />
          <Text strong>多角色知情差沙盘 (认知透视)</Text>
          <Button size="small" onClick={loadInfoGap} loading={infoGapLoading}>
            推演沙盘
          </Button>
        </Space>

        {infoGapLoading && <Spin size="small" />}

        {!infoGapLoading && infoGapError && (
          <Alert
            description={infoGapError}
            type="warning"
            showIcon
            closable
            onClose={() => setInfoGapError(null)}
            style={{ marginBottom: 8 }}
          />
        )}

        {!infoGapLoading && !infoGapError && infoGapResult && (
          <>
            <Space style={{ marginBottom: 8 }} wrap>
              <Tag color="purple">张力节点: {infoGapResult.conflict_points ?? 0}</Tag>
              <Tag color="blue">核心事实: {infoGapResult.secrets_count ?? 0}</Tag>
              <Tag color="cyan">登场角色: {infoGapResult.characters?.length ?? 0}</Tag>
            </Space>

            {infoGapResult.summary && (
              <div style={{ marginBottom: 8 }}>
                <Text type="secondary" style={{ fontSize: 11 }}>
                  {infoGapResult.summary}
                </Text>
              </div>
            )}

            {Array.isArray(infoGapResult.matrix) && infoGapResult.matrix.length > 0 ? (
              <List
                size="small"
                dataSource={infoGapResult.matrix}
                renderItem={(item: any) => {
                  const title = item.secret_title || '未知事实';
                  return (
                    <List.Item style={{ padding: '6px 8px', flexDirection: 'column', alignItems: 'flex-start' }}>
                      <div style={{ width: '100%', display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                        <Space size={4} wrap>
                          <Tag
                            color="volcano"
                            style={{ cursor: 'pointer', margin: 0 }}
                            onClick={() => handleJumpToSnippet(title)}
                          >
                            {title}
                          </Tag>
                          {item.planted_chapter && (
                            <Tag style={{ fontSize: 10 }}>第{item.planted_chapter}章</Tag>
                          )}
                        </Space>
                        <Button
                          type="link"
                          size="small"
                          style={{ fontSize: 11, padding: 0 }}
                          onClick={() => handleJumpToSnippet(title)}
                        >
                          定位
                        </Button>
                      </div>

                      {item.secret_detail && (
                        <Text type="secondary" style={{ fontSize: 11, marginBottom: 4 }}>
                          {item.secret_detail}
                        </Text>
                      )}

                      {/* 各角色认知状态分布 */}
                      <Space size={4} wrap style={{ marginTop: 2 }}>
                        {Array.isArray(infoGapResult.characters) &&
                          infoGapResult.characters.map((char: any) => {
                            const cId = String(char.id);
                            const st = item.states?.[cId] || 'blind';
                            let tagColor = 'default';
                            let tagText = '盲区';
                            if (st === 'known') {
                              tagColor = 'success';
                              tagText = '已知';
                            } else if (st === 'misinformed') {
                              tagColor = 'warning';
                              tagText = '误解';
                            }
                            return (
                              <Tag
                                key={cId}
                                color={tagColor}
                                style={{ fontSize: 10, cursor: 'pointer' }}
                                onClick={() => handleJumpToSnippet(char.name)}
                              >
                                {char.name}: {tagText}
                              </Tag>
                            );
                          })}
                      </Space>
                    </List.Item>
                  );
                }}
              />
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无知情差推演记录" />
            )}
          </>
        )}
      </div>
              </div>
            ),
          },
        ]}
      />
    </Card>
  );
};

export default GuardPanel;

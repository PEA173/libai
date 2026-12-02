/**
 * 创作方法论面板（P4 前端接入）
 *
 * 四套结构化创作分析：矛盾结构 / 立场画像 / 认知轨迹 / 社会切片。
 * 数据与契约见 docs/architecture/创作方法论引擎_落地方案.md；
 * 方法卡的 Prompt 侧硬性约束（AI 不主动引入政治表述、不引用原文；
 * 用户作品照常分析不审查）已在后端服务层落实。
 *
 * 上下文默认取 buildStageDiagnosisText（全项目诊断文本），可编辑；
 * persist=true 落库 story_contradictions 等表，供升级链/图数据复用。
 */

import { useEffect, useMemo, useState, type ReactElement } from 'react';
import {
  Alert,
  App,
  Badge,
  Button,
  Descriptions,
  Empty,
  Input,
  Segmented,
  Space,
  Spin,
  Tag,
  Timeline,
  Typography,
} from 'antd';
import {
  AimOutlined,
  ApartmentOutlined,
  CheckOutlined,
  ForkOutlined,
  ReloadOutlined,
  TeamOutlined,
  UserOutlined,
} from '@ant-design/icons';

import {
  methodologyApi,
  type CognitionAnalysis,
  type CognitionEventCandidate,
  type ContradictionAnalysis,
  type ContradictionGraphLink,
  type MethodKind,
  type StakeProfile,
  type StrataAnalysis,
} from '@/api/methodology';
import type { IncubationProject } from '@/types/incubation';
import { buildStageDiagnosisText } from '@/utils/incubationContext';

const { Text, Title } = Typography;

const METHOD_OPTIONS: { label: string; value: MethodKind; icon: ReactElement }[] = [
  { label: '矛盾结构', value: 'contradiction', icon: <ForkOutlined /> },
  { label: '立场画像', value: 'stakeholder', icon: <UserOutlined /> },
  { label: '认知轨迹', value: 'cognition', icon: <AimOutlined /> },
  { label: '社会切片', value: 'strata', icon: <TeamOutlined /> },
];

const DELTA_LABELS: Record<string, string> = {
  power: '力量对比',
  relation: '人物关系',
  cognition: '人物认知',
  information: '信息差',
  conflict_shape: '矛盾形态',
};

const VERDICT_COLOR: Record<string, string> = {
  推进: 'green',
  弱推进: 'orange',
  空转: 'red',
};

/** SVG 端点用的 verdict 实色（antd 语义色名不能直接给 stroke） */
const VERDICT_HEX: Record<string, string> = {
  推进: 'var(--ds-success)',
  弱推进: 'var(--ds-warning)',
  空转: 'var(--ds-error)',
};

interface MethodologyPanelProps {
  project: IncubationProject;
  isDark: boolean;
}

/** 四类 analyze 响应的联合（避免 unknown 直接进 JSX） */
type AnalysisResponse =
  | Awaited<ReturnType<typeof methodologyApi.analyzeContradiction>>
  | Awaited<ReturnType<typeof methodologyApi.analyzeStakeholder>>
  | Awaited<ReturnType<typeof methodologyApi.analyzeCognition>>
  | Awaited<ReturnType<typeof methodologyApi.analyzeStrata>>;

/** 从分析结果提取可复制的纯文本摘要 */
function summarize(kind: MethodKind, result: unknown): string {
  const lines: string[] = [];
  if (kind === 'contradiction') {
    const a = (result as { analysis: ContradictionAnalysis }).analysis;
    const primary = a.conflicts[a.primary_conflict_index];
    lines.push(`【主要矛盾】${primary?.side_a} VS ${primary?.side_b}（${a.dominant_side || '均势'}占优：${a.dominant_evidence}）`);
    lines.push(`不可共存原因：${primary?.incompatible_reason}`);
    a.conflicts.forEach((c, i) => {
      if (i !== a.primary_conflict_index) lines.push(`【次要】${c.side_a} VS ${c.side_b}｜${c.relation}`);
    });
    lines.push(`转化条件：${a.transformation_conditions.join('；')}`);
    lines.push(`本章判定：${a.verdict}`);
    if (a.minimal_fixes.length) lines.push(`最小改法：\n- ${a.minimal_fixes.join('\n- ')}`);
  } else if (kind === 'stakeholder') {
    const p = (result as { profile: StakeProfile }).profile;
    lines.push(`【${p.character}】${p.identity}`);
    lines.push(`资源：${p.resources.join('、')}`);
    lines.push(`依赖：${p.dependencies.join('、')}`);
    lines.push(`核心利益：${p.core_interest}｜恐惧失去：${p.fear_losing}｜渴望：${p.desire}`);
    lines.push(`他知道：${p.info_knows.join('、')}｜他不知：${p.info_unknown.join('、')}`);
    lines.push(`约束：${p.constraints.map((c) => `${c.cannot}（${c.reason}）`).join('；')}`);
    lines.push(`立场：${p.stance}`);
    lines.push(`推导链：${p.derivation_chain}`);
    lines.push(`立场翻转点：${p.flip_trigger}`);
    lines.push(`与主角分歧：${p.conflict_with_protagonist}`);
  } else if (kind === 'cognition') {
    const a = (result as { analysis: CognitionAnalysis }).analysis;
    lines.push(`【${a.character}】初始信条：${a.initial_belief} → 当前：${a.current_belief}`);
    a.nodes.forEach((n) => {
      lines.push(`第${n.chapter ?? '?'}章 ${n.event}：${n.old_belief} → ${n.new_belief}（行为：${n.behavior_change}）`);
    });
  } else {
    const a = (result as { analysis: StrataAnalysis }).analysis;
    lines.push(`【${a.organization}】`);
    a.layers.forEach((l) => {
      lines.push(`${l.name}：有 ${l.resources.join('、')}；想 ${l.wants}；怕 ${l.fears}；摩擦 ${l.friction}`);
    });
    lines.push(`运行逻辑：${a.org_meta.operating_logic}`);
    lines.push(`最紧摩擦：${a.org_meta.tightest_friction}`);
  }
  return lines.filter(Boolean).join('\n');
}

export default function MethodologyPanel({ project, isDark }: MethodologyPanelProps) {
  const { message, modal } = App.useApp();
  const [kind, setKind] = useState<MethodKind>('contradiction');
  const [contextText, setContextText] = useState<string>('');
  const [focused, setFocused] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<AnalysisResponse | null>(null);
  const [chainLoading, setChainLoading] = useState(false);
  const [chain, setChain] = useState<Awaited<ReturnType<typeof methodologyApi.contradictionChain>> | null>(null);
  const [view, setView] = useState<'analysis' | 'graph'>('analysis');
  const [graphData, setGraphData] = useState<Awaited<ReturnType<typeof methodologyApi.contradictionGraph>> | null>(null);
  const [graphLoading, setGraphLoading] = useState(false);
  const [selectedLink, setSelectedLink] = useState<ContradictionGraphLink | null>(null);
  const [selectedNode, setSelectedNode] = useState<string | null>(null);
  // P6-E 认知事件候选（章末自动检测 → 用户确认才入轨迹）
  const [candidates, setCandidates] = useState<CognitionEventCandidate[]>([]);
  const [candidatesLoading, setCandidatesLoading] = useState(false);
  const [candidateBeliefs, setCandidateBeliefs] = useState<Record<number, string>>({});
  const [resolvingId, setResolvingId] = useState<number | null>(null);
  // 候选卡的证据链默认折叠（一次保存可能出多条，四条自由文本铺开就找不到按钮了）。
  // 折叠只藏证据，不藏"拒绝"——被 gate 的永远是写入那一侧。
  const [expandedCandidates, setExpandedCandidates] = useState<number[]>([]);
  const allCandidatesExpanded = candidates.length > 0
    && candidates.every((c) => expandedCandidates.includes(c.id));

  const novelId = project.linked_novel_id ? String(project.linked_novel_id) : '';

  async function loadCandidates() {
    if (!novelId) return;
    setCandidatesLoading(true);
    try {
      const r = await methodologyApi.listCognitionEvents(novelId, 'pending');
      setCandidates(r.items);
      setCandidateBeliefs(
        Object.fromEntries(r.items.map((c) => [c.id, c.suggested_new_belief])),
      );
    } catch {
      // 候选查询失败静默降级（面板主功能不受影响）
      setCandidates([]);
    } finally {
      setCandidatesLoading(false);
    }
  }

  useEffect(() => {
    loadCandidates();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [novelId]);

  const defaultContext = useMemo(() => {
    try {
      return buildStageDiagnosisText(project, project.current_stage) || '';
    } catch {
      return '';
    }
  }, [project]);

  const effectiveContext = focused ? contextText : (contextText || defaultContext);

  const cardStyle = { borderRadius: 10, marginBottom: 12 };
  const bg = 'var(--ds-surface)';

  async function runAnalyze() {
    if (!effectiveContext.trim() || effectiveContext.trim().length < 50) {
      message.warning('分析文本至少需要 50 字');
      return;
    }
    // GPT 校准 7.6②：手动重跑不受指纹幂等保护（明确意图优先），
    // 但必须让用户明确知道会产生新的模型消耗；loading 期间按钮已禁用防连点
    modal.confirm({
      title: '开始分析？',
      content: '将重新调用模型并产生 token 消耗（约 10-60 秒）。同一内容重复分析会重复计费。',
      okText: '开始分析',
      cancelText: '取消',
      onOk: () => doAnalyze(),
    });
  }

  async function doAnalyze() {
    setLoading(true);
    setResult(null);
    try {
      const body = {
        context_text: effectiveContext,
        novel_id: project.linked_novel_id ? String(project.linked_novel_id) : '',
        project_id: project.project_id || '',
        persist: true,
      };
      if (kind === 'contradiction') {
        const r = await methodologyApi.analyzeContradiction(body);
        setResult(r);
      } else if (kind === 'stakeholder') {
        const r = await methodologyApi.analyzeStakeholder(body);
        setResult(r);
      } else if (kind === 'cognition') {
        const r = await methodologyApi.analyzeCognition(body);
        setResult(r);
      } else {
        const r = await methodologyApi.analyzeStrata(body);
        setResult(r);
      }
      message.success('分析完成');
    } catch (e) {
      message.error((e as Error).message || '分析失败');
    } finally {
      setLoading(false);
    }
  }

  // ---------- P6-E 认知事件候选裁决 ----------

  function confirmCandidate(c: CognitionEventCandidate) {
    const belief = (candidateBeliefs[c.id] || '').trim();
    if (!belief) {
      message.warning('新信条不能为空——可直接使用检测建议值或改写');
      return;
    }
    modal.confirm({
      title: `确认写入 ${c.character_name} 的认知轨迹？`,
      content: (
        <div>
          <div>第 {c.chapter ?? '?'} 章新信条：<Text strong>「{belief}」</Text></div>
          <div style={{ marginTop: 4 }}>
            <Text type="secondary">
              写入后立即成为正文生成的信条依据（0 模型消耗）；此操作会按 id 留痕，可在候选历史中追溯。
            </Text>
          </div>
        </div>
      ),
      okText: '写入轨迹',
      cancelText: '再想想',
      onOk: async () => {
        setResolvingId(c.id);
        try {
          const r = await methodologyApi.resolveCognitionEvent(c.id, 'confirmed', belief);
          message.success(`已写入 ${c.character_name} 的认知轨迹（节点 #${r.node_id}）`);
          await loadCandidates();
        } catch (e) {
          message.error((e as Error).message || '写入失败');
        } finally {
          setResolvingId(null);
        }
      },
    });
  }

  function rejectCandidate(c: CognitionEventCandidate) {
    modal.confirm({
      title: `驳回该候选？`,
      content: (
        <Text type="secondary">
          驳回后不写入认知轨迹，该候选仅保留 rejected 标记供追溯；同章内容重新分析可再生成新候选。
        </Text>
      ),
      okText: '驳回',
      cancelText: '取消',
      onOk: async () => {
        setResolvingId(c.id);
        try {
          await methodologyApi.resolveCognitionEvent(c.id, 'rejected');
          message.success('已驳回');
          await loadCandidates();
        } catch (e) {
          message.error((e as Error).message || '操作失败');
        } finally {
          setResolvingId(null);
        }
      },
    });
  }

  async function loadChain() {
    if (!novelId) {
      message.warning('升级链按小说（linked_novel_id）追溯，该项目尚未关联作品');
      return;
    }
    setChainLoading(true);
    try {
      const r = await methodologyApi.contradictionChain(novelId);
      setChain(r);
    } catch (e) {
      message.error((e as Error).message || '升级链查询失败');
    } finally {
      setChainLoading(false);
    }
  }

  async function loadGraph() {
    if (!novelId) {
      message.warning('矛盾图谱按小说（linked_novel_id）聚合，该项目尚未关联作品');
      return;
    }
    setGraphLoading(true);
    try {
      const g = await methodologyApi.contradictionGraph(novelId);
      setGraphData(g);
      setSelectedLink(null);
      setSelectedNode(null);
    } catch (e) {
      message.error((e as Error).message || '矛盾图谱加载失败');
    } finally {
      setGraphLoading(false);
    }
  }

  // ---------- 矛盾动力图（SVG 圆环布局，零依赖自绘） ----------

  const graphLayout = useMemo(() => {
    if (!graphData || graphData.links.length === 0) return null;
    const nodes = graphData.nodes;
    const links = graphData.links;
    const CX = 280;
    const CY = 215;
    const R = 165;
    const pos = new Map<string, { x: number; y: number; r: number }>();
    const laidNodes = nodes.map((n, i) => {
      const ang = -Math.PI / 2 + (i / Math.max(nodes.length, 1)) * Math.PI * 2;
      const r = 9 + Math.min(n.contradiction_count, 6);
      const x = CX + R * Math.cos(ang);
      const y = CY + R * Math.sin(ang);
      pos.set(n.id, { x, y, r });
      const c = Math.cos(ang);
      const labelR = R + r + 18;
      return {
        ...n,
        x,
        y,
        r,
        lx: CX + labelR * Math.cos(ang),
        ly: CY + labelR * Math.sin(ang) + 4,
        anchor: (Math.abs(c) < 0.35 ? 'middle' : c > 0 ? 'start' : 'end') as 'start' | 'middle' | 'end',
      };
    });
    // 同一节点对的多条边用曲率错开，避免完全重叠
    const pairCount = new Map<string, number>();
    const pairSeen = new Map<string, number>();
    for (const l of links) {
      const key = [l.source, l.target].sort().join('\u0001');
      pairCount.set(key, (pairCount.get(key) || 0) + 1);
    }
    const laidLinks = links.map((l) => {
      const key = [l.source, l.target].sort().join('\u0001');
      const k = pairSeen.get(key) ?? 0;
      pairSeen.set(key, k + 1);
      const a = pos.get(l.source);
      const b = pos.get(l.target);
      const color = VERDICT_HEX[l.verdict] || 'var(--ds-text-tertiary)';
      const primary = l.relation_type === '主要矛盾';
      const width = primary ? 2.5 : 1.5;
      if (!a || !b) {
        return { ...l, d: '', mx: 0, my: 0, color, primary, width };
      }
      const m = pairCount.get(key) || 1;
      const offset = m > 1 ? (k - (m - 1) / 2) * 36 : 0;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const len = Math.hypot(dx, dy) || 1;
      const cxp = (a.x + b.x) / 2 + (-dy / len) * offset;
      const cyp = (a.y + b.y) / 2 + (dx / len) * offset;
      const mx = 0.25 * a.x + 0.5 * cxp + 0.25 * b.x;
      const my = 0.25 * a.y + 0.5 * cyp + 0.25 * b.y;
      return {
        ...l,
        d: `M ${a.x} ${a.y} Q ${cxp} ${cyp} ${b.x} ${b.y}`,
        mx,
        my,
        color,
        primary,
        width,
      };
    });
    return { nodes: laidNodes, links: laidLinks };
  }, [graphData, isDark]);

  function renderGraph() {
    if (!novelId) {
      return (
        <Empty
          description="该项目未关联小说作品，矛盾图谱按作品（linked_novel_id）聚合"
          style={{ marginTop: 60 }}
        />
      );
    }
    if (graphLoading) {
      return <div style={{ display: 'flex', justifyContent: 'center', padding: 80 }}><Spin /></div>;
    }
    if (!graphData || graphData.links.length === 0 || !graphLayout) {
      return (
        <Empty
          description="还没有已保存的矛盾记录——先在「矛盾结构」完成一次分析（自动落库），再点刷新"
          style={{ marginTop: 60 }}
        />
      );
    }
    const fgText = 'var(--ds-text-primary)';
    const dimNode = (id: string) => {
      if (selectedLink) return selectedLink.source !== id && selectedLink.target !== id;
      if (selectedNode) {
        if (selectedNode === id) return false;
        return !graphLayout.links.some(
          (l) => (l.source === selectedNode && l.target === id) || (l.target === selectedNode && l.source === id),
        );
      }
      return false;
    };
    const dimLink = (l: { source: string; target: string; record_id: number }) => {
      if (selectedLink) return selectedLink.record_id !== l.record_id;
      if (selectedNode) return l.source !== selectedNode && l.target !== selectedNode;
      return false;
    };
    return (
      <>
        <div
          style={{
            border: '1px solid var(--ds-border-light)',
            borderRadius: 10,
            background: bg,
            overflow: 'hidden',
          }}
        >
          <svg viewBox="0 0 560 430" style={{ width: '100%', display: 'block' }}>
            {graphLayout.links.map((l) => {
              const dim = dimLink(l);
              return (
                <g
                  key={`link-${l.record_id}`}
                  opacity={dim ? 0.22 : 1}
                  style={{ cursor: 'pointer' }}
                  onClick={() => { setSelectedLink(l); setSelectedNode(null); }}
                >
                  <title>{`${l.source} × ${l.target}（${l.relation_type}${l.verdict ? ` · ${l.verdict}` : ''}）${l.incompatible_reason}`}</title>
                  {/* 透明粗线扩大点击命中区 */}
                  <path d={l.d} fill="none" stroke="transparent" strokeWidth={14} />
                  <path
                    d={l.d}
                    fill="none"
                    stroke={l.color}
                    strokeWidth={selectedLink?.record_id === l.record_id ? l.width + 1.5 : l.width}
                    strokeDasharray={l.primary ? undefined : '7 5'}
                  />
                </g>
              );
            })}
            {graphLayout.links
              .filter((l) => l.dominant_side && l.relation_type === '主要矛盾')
              .map((l) => (
                <text
                  key={`dom-${l.record_id}`}
                  x={l.mx}
                  y={l.my}
                  textAnchor="middle"
                  dominantBaseline="middle"
                  fontSize={10}
                  fill={l.color}
                  stroke={bg}
                  strokeWidth={3}
                  paintOrder="stroke"
                  style={{ pointerEvents: 'none' }}
                >
                  {`${l.dominant_side} 占优`}
                </text>
              ))}
            {graphLayout.nodes.map((n) => {
              const dim = dimNode(n.id);
              return (
                <g
                  key={`node-${n.id}`}
                  opacity={dim ? 0.4 : 1}
                  style={{ cursor: 'pointer' }}
                  onClick={() => { setSelectedNode(selectedNode === n.id ? null : n.id); setSelectedLink(null); }}
                >
                  <title>{`${n.name} · 参与 ${n.contradiction_count} 条矛盾`}</title>
                  <circle
                    cx={n.x}
                    cy={n.y}
                    r={n.r}
                    fill={selectedNode === n.id ? 'var(--ds-primary)' : 'var(--ds-primary-bg)'}
                    stroke="var(--ds-primary)"
                    strokeWidth={selectedNode === n.id ? 2.5 : 1.6}
                  />
                  <text
                    x={n.lx}
                    y={n.ly}
                    textAnchor={n.anchor}
                    fontSize={12}
                    fontWeight={600}
                    fill={fgText}
                    stroke={bg}
                    strokeWidth={3.5}
                    paintOrder="stroke"
                    style={{ pointerEvents: 'none' }}
                  >
                    {n.name}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', display: 'flex', gap: 14, flexWrap: 'wrap' }}>
          <span><span style={{ color: 'var(--ds-success)' }}>━</span> 推进</span>
          <span><span style={{ color: 'var(--ds-warning)' }}>━</span> 弱推进</span>
          <span><span style={{ color: 'var(--ds-error)' }}>━</span> 空转</span>
          <span>实线＝主要矛盾，虚线＝次要矛盾，边上文字＝当前占优方；点边看详情，点节点聚焦</span>
        </div>
        {selectedLink && (
          <div
            style={{
              border: '1px solid var(--ds-border-light)',
              borderRadius: 10,
              padding: '10px 12px',
              background: bg,
            }}
          >
            <Space size={6} wrap style={{ marginBottom: 6 }}>
              <Text strong>{selectedLink.source} × {selectedLink.target}</Text>
              <Tag color={selectedLink.relation_type === '主要矛盾' ? 'blue' : 'default'}>{selectedLink.relation_type}</Tag>
              {selectedLink.verdict && (
                <Tag color={VERDICT_COLOR[selectedLink.verdict] || 'default'}>{selectedLink.verdict}</Tag>
              )}
            </Space>
            {selectedLink.incompatible_reason && (
              <div><Text type="secondary">不可共存：</Text><Text>{selectedLink.incompatible_reason}</Text></div>
            )}
            {selectedLink.dominant_side && (
              <div>
                <Text type="secondary">当前占优：</Text>
                <Text>{selectedLink.dominant_side}{selectedLink.dominant_evidence ? `（${selectedLink.dominant_evidence}）` : ''}</Text>
              </div>
            )}
            {(selectedLink.transform_conditions?.length ?? 0) > 0 && (
              <div style={{ marginTop: 2 }}>
                <Text type="secondary">转化条件：</Text>
                {selectedLink.transform_conditions.map((c, i) => (
                  <div key={i} style={{ marginLeft: 8 }}><Text>· {c}</Text></div>
                ))}
              </div>
            )}
          </div>
        )}
      </>
    );
  }

  // ---------- P6-E 认知事件候选区（cognition 视图顶部） ----------

  const CONFIDENCE_COLOR: Record<string, string> = { high: 'green', mid: 'orange', low: 'default' };

  function renderCandidates() {
    if (!novelId) {
      return (
        <Text type="secondary" style={{ fontSize: 12 }}>
          项目关联作品后，保存章节时会自动检测「认知事件候选」，在此确认后才会写入认知轨迹。
        </Text>
      );
    }
    if (candidatesLoading) {
      return <div style={{ display: 'flex', justifyContent: 'center', padding: 12 }}><Spin size="small" /></div>;
    }
    if (candidates.length === 0) {
      return (
        <Text type="secondary" style={{ fontSize: 12 }}>
          暂无待确认的认知事件候选——保存章节后系统自动检测「现实反馈打碎旧信条」的转折，出现在这里等你裁决，不会自动写入轨迹。
        </Text>
      );
    }
    return (
      <>
        <Alert
          style={cardStyle}
          type="warning"
          showIcon
          description={`检测到 ${candidates.length} 条可能的认知转折（未确认不入轨迹）。请核对证据链后裁决。`}
        />
        <div
          style={{
            display: 'flex', justifyContent: 'space-between', alignItems: 'center',
            margin: '0 2px 8px',
          }}
        >
          <Text type="secondary" style={{ fontSize: 12 }}>
            {allCandidatesExpanded ? '证据链已全部展开' : '证据链默认折叠，点「展开证据」核对后再裁决'}
          </Text>
          <Button
            size="small"
            type="link"
            style={{ padding: 0 }}
            onClick={() => setExpandedCandidates(allCandidatesExpanded ? [] : candidates.map((c) => c.id))}
          >
            {allCandidatesExpanded ? '全部收起' : '全部展开'}
          </Button>
        </div>
        {candidates.map((c) => {
          const expanded = expandedCandidates.includes(c.id);
          // 折叠时旧信条只留一行：整卡高度可预期，多条候选也认得出谁是谁
          const clampOne: React.CSSProperties = expanded
            ? {}
            : { display: '-webkit-box', WebkitLineClamp: 1, WebkitBoxOrient: 'vertical', overflow: 'hidden' };
          return (
          <div key={c.id} style={{ ...cardStyle, background: bg, padding: '10px 14px' }}>
            <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8, marginBottom: 4 }}>
              <Space wrap size={6} style={{ flex: 1 }}>
                <Text strong>{c.character_name}</Text>
                {c.chapter != null && <Tag>第 {c.chapter} 章</Tag>}
                <Tag color={CONFIDENCE_COLOR[c.confidence] || 'default'}>置信 {c.confidence}</Tag>
              </Space>
              <Button
                size="small"
                type="link"
                style={{ padding: 0, flexShrink: 0 }}
                onClick={() => setExpandedCandidates((prev) => (
                  prev.includes(c.id) ? prev.filter((x) => x !== c.id) : [...prev, c.id]
                ))}
              >
                {expanded ? '收起' : '展开证据'}
              </Button>
            </div>
            <div><Text type="secondary">旧信条：</Text><Text style={clampOne}>{c.belief_before}</Text></div>
            {expanded && (
              <>
                <div><Text type="secondary">行动：</Text><Text>{c.action}</Text></div>
                <div><Text type="secondary">结果：</Text><Text>{c.consequence}</Text></div>
                <div><Text type="secondary">转变证据：</Text><Text>{c.belief_change_evidence}</Text></div>
                <div style={{ marginTop: 6 }}>
                  <Text strong>新信条（可改写）</Text>
                  <Input
                    size="small"
                    value={candidateBeliefs[c.id] ?? ''}
                    onChange={(e) => setCandidateBeliefs((m) => ({ ...m, [c.id]: e.target.value }))}
                    placeholder="检测建议的新信条"
                    style={{ marginTop: 4 }}
                    maxLength={200}
                  />
                </div>
              </>
            )}
            <Space size={8} style={{ marginTop: 8 }}>
              <Button
                size="small"
                type="primary"
                icon={<CheckOutlined />}
                loading={resolvingId === c.id}
                onClick={() => {
                  // 折叠态下第一下点击是"展开"，不是"写入"：确认入轨迹前必须看到证据链
                  if (!expanded) setExpandedCandidates((prev) => [...prev, c.id]);
                  else confirmCandidate(c);
                }}
              >
                确认入轨迹
              </Button>
              {/* 驳回永远可点：被 gate 的只能是写入那一侧，拒绝不需要先看证据 */}
              <Button
                size="small"
                loading={resolvingId === c.id}
                onClick={() => rejectCandidate(c)}
              >
                驳回
              </Button>
            </Space>
          </div>
          );
        })}
      </>
    );
  }

  // ---------- 结果渲染（按方法分型） ----------

  function renderResult() {
    if (!result) return null;

    if (kind === 'contradiction') {
      const { analysis: a } = result as { analysis: ContradictionAnalysis };
      const primary = a.conflicts[a.primary_conflict_index];
      const changed = Object.entries(a.delta).filter(([, v]) => v).map(([k]) => DELTA_LABELS[k] || k);
      return (
        <>
          <Alert
            style={cardStyle}
            type={a.verdict === '空转' ? 'error' : a.verdict === '弱推进' ? 'warning' : 'success'}
            showIcon
              description={(
              <Space wrap size={4}>
                <Tag color={VERDICT_COLOR[a.verdict] || 'default'}>本章判定：{a.verdict || '未判定'}</Tag>
                <Text type="secondary">变化维度：{changed.length ? changed.join('、') : '无'}</Text>
              </Space>
            )}
          />
          {primary && (
            <div style={{ ...cardStyle, background: bg, padding: '10px 14px' }}>
              <Title level={5} style={{ marginTop: 0 }}>
                主要矛盾 <Tag color="purple">{primary.side_a} VS {primary.side_b}</Tag>
              </Title>
              <Text>不可共存：{primary.incompatible_reason || '待补'}</Text>
              <div style={{ marginTop: 6 }}>
                <Text type="secondary">
                  {a.dominant_side || '均势'}占优——{a.dominant_evidence || '依据待补'}
                </Text>
              </div>
              {a.transformation_conditions.length > 0 && (
                <div style={{ marginTop: 6 }}>
                  <Text strong>转化条件：</Text>
                  {a.transformation_conditions.map((t, i) => (
                    <div key={i}><Text>· {t}</Text></div>
                  ))}
                </div>
              )}
            </div>
          )}
          {a.conflicts.filter((_, i) => i !== a.primary_conflict_index).map((c, i) => (
            <div key={i} style={{ ...cardStyle, background: bg, padding: '8px 14px' }}>
              <Space wrap size={6}>
                <Text>{c.side_a} VS {c.side_b}</Text>
                <Tag>{c.relation || '次要矛盾'}</Tag>
              </Space>
              {c.incompatible_reason && (
                <div><Text type="secondary">{c.incompatible_reason}</Text></div>
              )}
            </div>
          ))}
          {a.minimal_fixes.length > 0 && (
            <Alert
              style={cardStyle}
              type="info"
              showIcon
                  description={(
                <div>
                  <Text strong>最小改法</Text>
                  {a.minimal_fixes.map((f, i) => <div key={i}><Text>· {f}</Text></div>)}
                </div>
              )}
            />
          )}
          <Button
            size="small"
            icon={<ReloadOutlined />}
            loading={chainLoading}
            onClick={loadChain}
            style={{ marginBottom: 12 }}
          >
            查看主要矛盾升级链（按关联作品追溯）
          </Button>
          {chain && (
            chain.chain.length === 0 ? (
              <Text type="secondary">该作品暂无已落库的主要矛盾记录（先完成一次 persist=true 的分析）</Text>
            ) : (
              <>
                {chain.stagnation.detected && (
                  <Alert
                    style={cardStyle}
                    type="warning"
                    showIcon
                              description={`主要矛盾自第 ${chain.stagnation.since_chapter ?? '?'} 章后已 ${chain.stagnation.gap} 章未升级——这是长篇发散/反复打脸的病根`}
                  />
                )}
                <Timeline
                  items={chain.chain.map((c, i) => ({
                    color: i === chain.chain.length - 1 ? 'green' : 'gray',
                    children: (
                      <div>
                        <Text strong>{c.side_a} VS {c.side_b}</Text>
                        <Tag style={{ marginLeft: 8 }}>{c.chapter_to != null ? `至第 ${c.chapter_to} 章` : '章节未标'}</Tag>
                        <div><Text type="secondary">{c.incompatible_reason || c.dominant_evidence}</Text></div>
                      </div>
                    ),
                  }))}
                />
              </>
            )
          )}
        </>
      );
    }

    if (kind === 'stakeholder') {
      const { profile: p } = result as { profile: StakeProfile };
      return (
        <>
          <div style={{ ...cardStyle, background: bg, padding: '10px 14px' }}>
            <Title level={5} style={{ marginTop: 0 }}>{p.character}</Title>
            <Descriptions
              size="small"
              column={1}
              items={[
                { key: 'identity', label: '结构位置', children: p.identity || '待补' },
                { key: 'res', label: '掌握资源', children: p.resources.join('、') || '待补' },
                { key: 'dep', label: '依赖（软肋）', children: p.dependencies.join('、') || '待补' },
                { key: 'interest', label: '核心利益', children: p.core_interest || '待补' },
                { key: 'fear', label: '恐惧失去', children: p.fear_losing || '待补' },
                { key: 'desire', label: '渴望获得', children: p.desire || '待补' },
                { key: 'knows', label: '他知道', children: p.info_knows.join('、') || '待补' },
                { key: 'unknown', label: '他不知道', children: p.info_unknown.join('、') || '待补' },
                { key: 'stance', label: '当前立场', children: p.stance || '待补' },
                { key: 'flip', label: '立场翻转点', children: p.flip_trigger || '待补' },
                { key: 'conflict', label: '与主角分歧', children: p.conflict_with_protagonist || '待补' },
              ]}
            />
          </div>
          {p.constraints.length > 0 && (
            <div style={{ ...cardStyle, background: bg, padding: '8px 14px' }}>
              <Text strong>约束</Text>
              {p.constraints.map((c, i) => (
                <div key={i}><Text>· 不能：{c.cannot}{c.reason ? `（${c.reason}）` : ''}</Text></div>
              ))}
            </div>
          )}
          <div style={{ ...cardStyle, background: bg, padding: '8px 14px' }}>
            <Text strong>处境推导链</Text>
            <div><Text type="secondary">{p.derivation_chain || '待补'}</Text></div>
          </div>
          {p.anti_patterns.length > 0 && (
            <Alert
              style={cardStyle}
              type="warning"
              showIcon
                  description={(
                <div>
                  <Text strong>反模式警告</Text>
                  {p.anti_patterns.map((a, i) => <div key={i}><Text>· {a}</Text></div>)}
                </div>
              )}
            />
          )}
        </>
      );
    }

    if (kind === 'cognition') {
      const { analysis: a } = result as { analysis: CognitionAnalysis };
      return (
        <>
          <div style={{ ...cardStyle, background: bg, padding: '10px 14px' }}>
            <Title level={5} style={{ marginTop: 0 }}>{a.character} 的认知轨迹</Title>
            <Text>初始信条：{a.initial_belief || '待补'}</Text>
            <div><Text>当前信条：{a.current_belief || '待补'}</Text></div>
          </div>
          {a.stagnation.detected && (
            <Alert
              style={cardStyle}
              type="warning"
              showIcon
                  description={`成长停滞：相邻认知节点最大间隔 ${a.stagnation.max_gap_chapters} 章（阈值 ${a.stagnation.threshold}），人物「经历很多事但没变化」`}
            />
          )}
          {a.pseudo_growth.length > 0 && (
            <Alert
              style={cardStyle}
              type="warning"
              showIcon
                  description={(
                <div>
                  <Text strong>伪成长（不算数的变化）</Text>
                  {a.pseudo_growth.map((s, i) => <div key={i}><Text>· {s}</Text></div>)}
                </div>
              )}
            />
          )}
          <Timeline
            items={a.nodes.map((n) => ({
              children: (
                <div>
                  <Space wrap size={4}>
                    {n.chapter != null && <Tag>第 {n.chapter} 章</Tag>}
                    <Tag>L{n.level}</Tag>
                  </Space>
                  <div><Text>{n.event}</Text></div>
                  <div>
                    <Text type="secondary">{n.old_belief}</Text>
                    <Text> → </Text>
                    <Text strong>{n.new_belief}</Text>
                  </div>
                  {n.behavior_change && <div><Text type="secondary">行为：{n.behavior_change}</Text></div>}
                </div>
              ),
            }))}
          />
        </>
      );
    }

    // strata
    const { analysis: a } = result as { analysis: StrataAnalysis };
    return (
      <>
        <Title level={5} style={{ marginTop: 0 }}>{a.organization}</Title>
        {a.layers.map((l, i) => (
          <div key={i} style={{ ...cardStyle, background: bg, padding: '8px 14px' }}>
            <Space wrap size={6}>
              <Tag color="blue">{i + 1}. {l.name}</Tag>
            </Space>
            <div><Text>资源：{l.resources.join('、') || '待补'}｜想要：{l.wants || '待补'}</Text></div>
            <div><Text type="secondary">怕：{l.fears || '待补'}｜约束：{l.constraints || '待补'}</Text></div>
            <div><Text type="secondary">摩擦：{l.friction || '待补'}｜会行动：{l.behavior || '待补'}</Text></div>
          </div>
        ))}
        <div style={{ ...cardStyle, background: bg, padding: '8px 14px' }}>
          <Text strong>运行逻辑（自下而上归纳）</Text>
          <div><Text type="secondary">{a.org_meta.operating_logic || '待补'}</Text></div>
          <div style={{ marginTop: 6 }}>
            <Text strong>最紧摩擦：</Text><Text>{a.org_meta.tightest_friction || '待补'}</Text>
          </div>
          <div style={{ marginTop: 6 }}>
            <Text strong>失灵条件：</Text><Text>{a.org_meta.failure_condition || '待补'}</Text>
          </div>
          {a.org_meta.protagonist_ascension_resistance.length > 0 && (
            <div style={{ marginTop: 6 }}>
              <Text strong>主角上升阻力</Text>
              {a.org_meta.protagonist_ascension_resistance.map((r, i) => <div key={i}><Text>· {r}</Text></div>)}
            </div>
          )}
        </div>
        {a.event_impact.length > 0 && (
          <Alert
            style={cardStyle}
            type="info"
            showIcon
              description={(
              <div>
                <Text strong>大事件落地（具体的人的具体生活）</Text>
                {a.event_impact.map((it, i) => (
                  <div key={i} style={{ marginTop: 4 }}>
                    <Text strong>{it.layer}：</Text>
                    {it.changes.map((c, j) => <div key={j} style={{ marginLeft: 8 }}><Text>· {c}</Text></div>)}
                  </div>
                ))}
              </div>
            )}
          />
        )}
      </>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', gap: 12, padding: 4 }}>
      <Segmented
        block
        value={view}
        onChange={(v) => { setView(v as 'analysis' | 'graph'); if (v === 'graph') loadGraph(); }}
        options={[
          { label: '文本分析', value: 'analysis', icon: <CheckOutlined /> },
          { label: '矛盾动力图', value: 'graph', icon: <ApartmentOutlined /> },
        ]}
      />
      {view === 'graph' ? (
        renderGraph()
      ) : (
        <>
          <Segmented
            block
            options={METHOD_OPTIONS.map((m) => ({
              // T5：认知轨迹 tab 挂 pending 候选数角标（count=0 时 antd 自动隐藏）
              label: m.value === 'cognition' ? (
                <Badge count={candidates.length} size="small" style={{ marginInlineStart: 4 }}>
                  {m.label}
                </Badge>
              ) : m.label,
              value: m.value,
              icon: m.icon,
            }))}
            value={kind}
            onChange={(v) => { setKind(v as MethodKind); setResult(null); setChain(null); }}
          />
          {kind === 'cognition' && renderCandidates()}
          <Text type="secondary" style={{ fontSize: 12 }}>
            默认带入当前孵化阶段的诊断上下文，可自行修改；也可直接粘贴章节正文。AI 只做结构分析，不会改写你的正文。
          </Text>
          <Input.TextArea
            value={focused ? contextText : (contextText || defaultContext)}
            onFocus={(e) => {
              setFocused(true);
              if (!contextText) setContextText(defaultContext);
              requestAnimationFrame(() => e.target.setSelectionRange(e.target.value.length, e.target.value.length));
            }}
            onChange={(e) => setContextText(e.target.value)}
            placeholder="剧情文本 / 大纲 / 章节正文（至少 50 字，上限 6 万字符）"
            autoSize={{ minRows: 5, maxRows: 10 }}
            showCount
            maxLength={60000}
          />
          <Button
            type="primary"
            icon={<CheckOutlined />}
            loading={loading}
            onClick={runAnalyze}
            block
          >
            开始{METHOD_OPTIONS.find((m) => m.value === kind)?.label}分析（约 10-60 秒）
          </Button>
          {result && (
            <Button
              size="small"
              block
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(summarize(kind, result));
                  message.success('摘要已复制，可粘贴到你的草稿或大纲中');
                } catch {
                  message.error('复制失败（浏览器剪贴板不可用）');
                }
              }}
            >
              复制分析摘要
            </Button>
          )}
          <Spin spinning={loading} tip="分析中…">
            <div style={{ overflowY: 'auto', flex: 1, minHeight: 0 }}>
              {renderResult()}
            </div>
          </Spin>
        </>
      )}
    </div>
  );
}

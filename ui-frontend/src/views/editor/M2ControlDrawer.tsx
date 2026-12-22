/**
 * M2ControlDrawer.tsx — 剧情沙盘抽屉（重构实战版）
 *
 * 三个真正服务网文码字闭环的核心模块：
 * 1. 多线剧情推演（What-If 分支沙盘）：基于当前章节正文与假设，一键推演 3 条差异化走向，支持一键送入 AI 续写；
 * 2. 角色碰撞涌现（世界涌现沙盘）：设定在场角色的目标与信息差，让角色自然博弈碰撞涌现真实事件与转折；
 * 3. 逻辑一致性体检：AI 深度审校本章人物 OOC / 时间空间穿帮 / 战力物品矛盾，并附一键修复入口（保留全书规则快扫）。
 */
import { searchMatch } from '@/utils/pinyinSearch';
import { useState, useEffect, useRef } from 'react';
import {
  Tabs,
  Button,
  Input,
  Space,
  Tag,
  Empty,
  Spin,
  Select,
  AutoComplete,
  Typography,
  Collapse,
  App as AntdApp,
} from 'antd';
import {
  BranchesOutlined,
  TeamOutlined,
  SafetyCertificateOutlined,
  ThunderboltOutlined,
  CopyOutlined,
  SendOutlined,
  PlusOutlined,
  DeleteOutlined,
  CheckCircleOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import { DS_Z } from '@/design-system/tokens/layers';
import EditorBottomDock from './components/EditorBottomDock';
import {
  storySandboxApi,
  m2ControlApi,
  characterGraph3DApi,
  type SandboxBranchOption,
  type SandboxEmergeResult,
  type SandboxConsistencyResult,
} from '../../api/creative';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

const SANDBOX_DRAWER_WIDTH_KEY = 'lizui_sandbox_drawer_width_v1';
/** 与此前 EditorBottomDock 对 m2-control 的固定宽一致，调宽真生效后默认观感不变 */
const DEFAULT_SANDBOX_WIDTH = 900;

const QUICK_HYPOTHESES = [
  '主角在绝境中利用对手信息差完成高燃反杀',
  '反派提前出手奇袭，打乱主角原本部署',
  '身边的关键配角突然倒戈或暴露隐藏身份',
  '前文埋下的旧伏笔在此刻突然引爆并改写局势',
];

interface EmergeCharDraft {
  id: number;
  name: string;
  goal: string;
  secret: string;
}

interface M2ControlDrawerProps {
  open: boolean;
  onClose: () => void;
  /** 创作端小说 ID */
  novelId: string | number;
  /** 当前章节序号 */
  currentChapterNo?: number;
  /** 获取当前章节实时正文 */
  getChapterText?: () => string;
  /** 初始页签（deduce / emerge / consistency；旧键 versions/branches/simulation 一律落推演页） */
  activeTab?: string;
  /** 只露逻辑一致性页（审稿菜单「检查剧情漏洞」入口；推演/模拟菜单项已下线，不再从抽屉页签绕回） */
  onlyConsistency?: boolean;
}

function normalizeTab(raw?: string): 'deduce' | 'emerge' | 'consistency' {
  if (raw === 'emerge') return 'emerge';
  if (raw === 'consistency') return 'consistency';
  return 'deduce';
}

export default function M2ControlDrawer({
  open,
  onClose,
  novelId,
  currentChapterNo = 1,
  getChapterText,
  activeTab,
  onlyConsistency = false,
}: M2ControlDrawerProps) {
  const { message } = AntdApp.useApp();
  const [tab, setTab] = useState<'deduce' | 'emerge' | 'consistency'>(() => normalizeTab(activeTab));

  // 可拖拽调宽（默认 900px，持久化；经 width 传给 EditorBottomDock 真生效）
  const [drawerWidth, setDrawerWidth] = useState<number>(() => {
    if (typeof window === 'undefined') return DEFAULT_SANDBOX_WIDTH;
    try {
      const n = Number(localStorage.getItem(SANDBOX_DRAWER_WIDTH_KEY));
      if (Number.isFinite(n) && n >= 540 && n <= 1600) return Math.round(n);
    } catch {
      // ignore storage error
    }
    return DEFAULT_SANDBOX_WIDTH;
  });
  const [resizing, setResizing] = useState(false);
  const dragRef = useRef({ startX: 0, startW: DEFAULT_SANDBOX_WIDTH });

  useEffect(() => {
    if (open) setTab(onlyConsistency ? 'consistency' : normalizeTab(activeTab));
  }, [open, activeTab, onlyConsistency]);

  useEffect(() => {
    if (!resizing) return;
    const prevCursor = document.body.style.cursor;
    const prevSelect = document.body.style.userSelect;
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    const onMove = (e: MouseEvent) => {
      const maxW = Math.max(580, Math.floor(window.innerWidth * 0.92));
      // 弹窗居中：左边缘移动量 = 宽度变化量的一半，乘 2 才让手柄跟住光标
      const next = Math.max(540, Math.min(maxW, Math.round(dragRef.current.startW + (dragRef.current.startX - e.clientX) * 2)));
      setDrawerWidth(next);
    };
    const onUp = () => setResizing(false);
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    return () => {
      document.body.style.cursor = prevCursor;
      document.body.style.userSelect = prevSelect;
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
  }, [resizing]);

  useEffect(() => {
    if (resizing) return;
    try {
      localStorage.setItem(SANDBOX_DRAWER_WIDTH_KEY, String(drawerWidth));
    } catch {
      // ignore storage error
    }
  }, [drawerWidth, resizing]);

  /**
   * 把沙盘方案送入统一 AI 助手输入框（闭环联动）。
   * 真通道是 store.setPendingPrompt（GlobalAIAssistant 消费后填入输入框），
   * 与选区问 AI / 大纲讨论同一口径；送达后关抽屉，让作者直接看到输入框里的提示词。
   * 只预填、不自动发送；确认 pendingPrompt 真写入后才报成功，失败走剪贴板兜底并明说。
   */
  const sendToAssistant = (promptText: string, toastMsg: string) => {
    try {
      const store = useGlobalAIAssistantStore.getState();
      store.setPendingPrompt(promptText);
      if (useGlobalAIAssistantStore.getState().pendingPrompt !== promptText) {
        throw new Error('pendingPrompt 未写入');
      }
      store.setOpen(true);
      onClose();
      message.success(toastMsg);
    } catch {
      void navigator.clipboard?.writeText(promptText);
      message.warning('未能送入 AI 助手，提示词已复制到剪贴板，请手动粘贴');
    }
  };

  const copyPlain = (text: string) => {
    void navigator.clipboard?.writeText(text).then(
      () => message.success('已复制到剪贴板'),
      () => message.warning('复制失败，请手动划选复制'),
    );
  };

  /* ========== 1. 多线剧情推演状态 ========== */
  const [hypothesis, setHypothesis] = useState('');
  const [styleHint, setStyleHint] = useState('强爽点快节奏');
  const [deducing, setDeducing] = useState(false);
  const [branches, setBranches] = useState<SandboxBranchOption[]>([]);

  const handleDeduce = async () => {
    const content = (getChapterText?.() || '').trim();
    if (!content && !hypothesis.trim()) {
      message.warning('请先在编辑器写入正文，或输入一句推演假设');
      return;
    }
    setDeducing(true);
    try {
      const res = await storySandboxApi.deduce({
        novel_id: String(novelId),
        chapter_no: currentChapterNo,
        chapter_content: content,
        hypothesis: hypothesis.trim(),
        style_hint: styleHint,
      });
      setBranches(res.branches);
      if (res.branches.length === 0) message.info('未生成有效分支，请重试');
    } catch (err: any) {
      message.error(err?.response?.data?.detail || err?.message || '剧情推演失败，请检查模型连接');
    } finally {
      setDeducing(false);
    }
  };

  /* ========== 2. 角色碰撞涌现状态 ========== */
  const charIdRef = useRef(3);
  const [knownCharNames, setKnownCharNames] = useState<string[]>([]);
  const [emergeScene, setEmergeScene] = useState('');
  const [emergeRounds, setEmergeRounds] = useState<number>(3);
  const [emergeChars, setEmergeChars] = useState<EmergeCharDraft[]>([
    { id: 1, name: '主角', goal: '试探真相并保住底牌', secret: '已经察觉局中有内鬼' },
    { id: 2, name: '对手', goal: '当众施压逼迫主角就范', secret: '其实手里的筹码是假的' },
  ]);

  // 自动加载本作真实角色列表，并将默认占位角色自动替换为本章/本作真实角色
  useEffect(() => {
    if (!open || !novelId) return;
    let cancelled = false;
    (async () => {
      try {
        const res: any = await characterGraph3DApi.getGraph(String(novelId));
        if (cancelled) return;
        const nodes = res?.data?.nodes || res?.nodes || res?.data?.entities || [];
        const names: string[] = Array.isArray(nodes)
          ? Array.from(
              new Set(
                nodes
                  .map((n: any) => String(n?.name || n?.label || '').trim())
                  .filter(Boolean),
              ),
            )
          : [];
        setKnownCharNames(names);
        if (names.length > 0) {
          const body = getChapterText?.() || '';
          const inChapter = names.filter((n) => body.includes(n));
          const preferred = (inChapter.length >= 2 ? inChapter : [...inChapter, ...names.filter((n) => !inChapter.includes(n))]).slice(0, 2);
          setEmergeChars((prev) => {
            const isDefaultPlaceholder =
              prev.length === 2 && prev[0]?.name === '主角' && prev[1]?.name === '对手';
            if (!isDefaultPlaceholder) return prev;
            return [
              { ...prev[0], name: preferred[0] || prev[0].name },
              { ...prev[1], name: preferred[1] || prev[1].name },
            ];
          });
        }
      } catch (e) {
        console.warn('[M2ControlDrawer] 加载本作角色列表失败:', e);
      }
    })();
    return () => { cancelled = true; };
  }, [open, novelId, getChapterText]);
  const [emerging, setEmerging] = useState(false);
  const [emergeResult, setEmergeResult] = useState<SandboxEmergeResult | null>(null);

  const handleEmerge = async () => {
    const valid = emergeChars.filter((c) => c.name.trim());
    if (valid.length < 2) {
      message.warning('请至少填写 2 位在场角色');
      return;
    }
    setEmerging(true);
    try {
      const res = await storySandboxApi.emerge({
        novel_id: String(novelId),
        chapter_no: currentChapterNo,
        chapter_content: (getChapterText?.() || '').trim(),
        scene: emergeScene.trim(),
        characters: valid.map(({ name, goal, secret }) => ({ name, goal, secret })),
        rounds: emergeRounds,
      });
      setEmergeResult(res);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || err?.message || '角色碰撞推演失败，请检查模型连接');
    } finally {
      setEmerging(false);
    }
  };

  /* ========== 3. 逻辑一致性体检状态 ========== */
  const [checking, setChecking] = useState(false);
  const [checkElapsed, setCheckElapsed] = useState(0);
  const checkAbortRef = useRef<AbortController | null>(null);
  useEffect(() => {
    if (!checking) { setCheckElapsed(0); return; }
    const start = Date.now();
    const t = window.setInterval(() => setCheckElapsed(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => window.clearInterval(t);
  }, [checking]);
  const [consistencyResult, setConsistencyResult] = useState<SandboxConsistencyResult | null>(null);
  const [batchRunning, setBatchRunning] = useState(false);
  const [batchSummary, setBatchSummary] = useState<{ checked: number; issueCount: number } | null>(null);

  const handleConsistencyCheck = async () => {
    const content = (getChapterText?.() || '').trim();
    if (content.length < 40) {
      message.warning('当前章节正文少于 40 字，请先写一段正文再体检');
      return;
    }
    setChecking(true);
    const abort = new AbortController();
    checkAbortRef.current = abort;
    try {
      const res = await storySandboxApi.consistency({
        novel_id: String(novelId || ''),
        chapter_no: currentChapterNo,
        chapter_content: content,
      }, abort.signal);
      setConsistencyResult(res);
    } catch (err: any) {
      if (abort.signal.aborted) message.info('已取消检查，可重新发起');
      else message.error(err?.response?.data?.detail || '一致性体检没跑成，请重试；一直失败就换个快模型');
    } finally {
      checkAbortRef.current = null;
      setChecking(false);
    }
  };

  const handleBatchRuleScan = async () => {
    setBatchRunning(true);
    try {
      const res: any = await m2ControlApi.detectContradictionsBatch({
        novel_id: novelId,
        max_chapters: 50,
        branch_id: 'main',
      });
      setBatchSummary({
        checked: Number(res?.checked ?? 0),
        issueCount: Number(res?.issue_count ?? res?.issueCount ?? 0),
      });
      message.success(`全书规则快扫完成：共检 ${res?.checked ?? 0} 章`);
    } catch {
      message.warning('全书规则快扫暂不可用');
    } finally {
      setBatchRunning(false);
    }
  };

  const renderDeduceTab = () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div
        style={{
          padding: '12px 14px',
          borderRadius: 10,
          background: 'var(--ds-surface-elevated)',
          border: '1px solid var(--ds-border)',
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
          <Text strong style={{ fontSize: 13 }}>如果接下来……（What-If 推演假设）</Text>
          <Select
            size="small"
            value={styleHint}
            onChange={setStyleHint}
            style={{ width: 136 }}
            options={[
              { value: '强爽点快节奏', label: '强爽点 · 快节奏' },
              { value: '悬疑智斗反转', label: '悬疑 · 智斗反转' },
              { value: '情感拉扯压抑爆发', label: '情感 · 压抑爆发' },
              { value: '暗黑现实冷峻', label: '暗黑 · 冷峻写实' },
            ]}
          />
        </div>
        <TextArea
          rows={2}
          value={hypothesis}
          onChange={(e) => setHypothesis(e.target.value)}
          placeholder={`留空则直接紧接当前第 ${currentChapterNo} 章末尾推演 3 条走向；也可输入具体假设，如：主角故意露出破绽引蛇出洞…`}
        />
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
          {QUICK_HYPOTHESES.map((q) => (
            <Tag
              key={q}
              style={{ cursor: 'pointer', margin: 0, fontSize: 11.5 }}
              onClick={() => setHypothesis(q)}
            >
              + {q}
            </Tag>
          ))}
        </div>
        <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
          <Button
            type="primary"
            icon={<ThunderboltOutlined />}
            loading={deducing}
            onClick={handleDeduce}
          >
            推演 3 条剧情走向
          </Button>
        </div>
      </div>

      {deducing ? (
        <div style={{ textAlign: 'center', padding: '48px 0' }}>
          <Spin description="正在结合本章正文推演 3 条平行剧情线…" />
        </div>
      ) : branches.length === 0 ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="输入推演假设（或直接点击上方按钮），一次对比 3 条截然不同的后续走向"
        />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {branches.map((b, idx) => {
            const rawScore = b.hookScore ?? b.hook_score;
            const score = typeof rawScore === 'number' && Number.isFinite(rawScore) ? rawScore : null;
            const dialogue = b.keyDialogue ?? b.key_dialogue ?? '';
            const ripple = b.rippleEffects ?? b.ripple_effects ?? '';
            const risk = b.riskNote ?? b.risk_note ?? '';
            const outlineText = [
              `【采纳沙盘分支：${b.title}（${b.tone}）】`,
              `核心走向：${b.summary}`,
              ...(Array.isArray(b.beats) ? b.beats.map((bt, i) => `${i + 1}. ${bt}`) : []),
              dialogue ? `名场面台词参考：「${dialogue}」` : '',
            ].filter(Boolean).join('\n');

            return (
              <div
                key={b.id || idx}
                style={{
                  padding: '14px 16px',
                  borderRadius: 10,
                  border: '1px solid var(--ds-border)',
                  background: 'var(--ds-surface)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                  <Space size={6} wrap>
                    <Tag color={idx === 0 ? 'blue' : idx === 1 ? 'volcano' : 'purple'} style={{ margin: 0 }}>
                      {b.tone || `方案 ${idx + 1}`}
                    </Tag>
                    <Text strong style={{ fontSize: 14 }}>{b.title}</Text>
                    {score != null ? (
                      <Tag color="green" style={{ margin: 0 }}>张力 {score}</Tag>
                    ) : (
                      <Tag style={{ margin: 0 }}>张力 未评分</Tag>
                    )}
                  </Space>
                  <Space size={6}>
                    <Button size="small" icon={<CopyOutlined />} onClick={() => copyPlain(outlineText)}>
                      复制细纲
                    </Button>
                    <Button
                      size="small"
                      type="primary"
                      icon={<SendOutlined />}
                      onClick={() =>
                        sendToAssistant(
                          `请严格按以下剧情沙盘分支，紧接第 ${currentChapterNo} 章末尾直接续写 1200 字正文（保留画面感与冲突节奏）：\n\n${outlineText}`,
                          '已将该分支送入 AI 助手，点击发送即可按此线续写',
                        )
                      }
                    >
                      送入 AI 续写
                    </Button>
                  </Space>
                </div>

                <Text style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>{b.summary}</Text>

                {Array.isArray(b.beats) && b.beats.length > 0 && (
                  <div
                    style={{
                      padding: '8px 12px',
                      borderRadius: 8,
                      background: 'var(--ds-canvas)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 4,
                      fontSize: 12.5,
                      color: 'var(--ds-text-secondary)',
                    }}
                  >
                    {b.beats.map((bt, bi) => (
                      <div key={bi}>• {bt}</div>
                    ))}
                  </div>
                )}

                {dialogue && (
                  <div style={{ fontSize: 12.5, color: 'var(--ds-accent)', fontStyle: 'italic' }}>
                    名场面台词：「{dialogue}」
                  </div>
                )}
                {(ripple || risk) && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 2, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                    {ripple && <span>连锁影响：{ripple}</span>}
                    {risk && <span>风险提醒：{risk}</span>}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );

  const renderEmergeTab = () => {
    const sceneSummary = emergeResult?.sceneSummary ?? emergeResult?.scene_summary ?? '';
    const twist = emergeResult?.emergedTwist ?? emergeResult?.emerged_twist ?? '';
    const shifts = emergeResult?.relationShifts ?? emergeResult?.relation_shifts ?? [];
    const hooks = emergeResult?.newHooks ?? emergeResult?.new_hooks ?? [];
    const draftOutline = emergeResult?.draftOutline ?? emergeResult?.draft_outline ?? '';

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <div
          style={{
            padding: '12px 14px',
            borderRadius: 10,
            background: 'var(--ds-surface-elevated)',
            border: '1px solid var(--ds-border)',
            display: 'flex',
            flexDirection: 'column',
            gap: 10,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <Text strong style={{ fontSize: 13 }}>在场角色与信息差（世界涌现推演）</Text>
            <Space size={6}>
              <Select
                size="small"
                value={emergeRounds}
                onChange={setEmergeRounds}
                style={{ width: 92 }}
                options={[
                  { value: 2, label: '2 轮碰撞' },
                  { value: 3, label: '3 轮碰撞' },
                  { value: 4, label: '4 轮碰撞' },
                ]}
              />
              <Button
                size="small"
                icon={<PlusOutlined />}
                disabled={emergeChars.length >= 5}
                onClick={() => {
                  const nextId = ++charIdRef.current;
                  setEmergeChars((prev) => [...prev, { id: nextId, name: '', goal: '', secret: '' }]);
                }}
              >
                加角色
              </Button>
            </Space>
          </div>

          <Input
            size="small"
            value={emergeScene}
            onChange={(e) => setEmergeScene(e.target.value)}
            placeholder="冲突场景（留空则紧接当前章节末尾场景，如：密室审讯桌前、宗门议事大殿…）"
          />

          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {emergeChars.map((ch) => (
              <div
                key={ch.id}
                style={{
                  display: 'grid',
                  gridTemplateColumns: '100px 1fr 1fr 28px',
                  gap: 6,
                  alignItems: 'center',
                }}
              >
                <AutoComplete
                  size="small"
                  placeholder="选择或输入角色名"
                  value={ch.name}
                  options={knownCharNames.map((n) => ({ value: n, label: n }))}
                  filterOption={(inputValue, option) =>
                    searchMatch(String(option?.label ?? option?.value ?? ''), inputValue)
                  }
                  onChange={(val) =>
                    setEmergeChars((prev) => prev.map((it) => (it.id === ch.id ? { ...it, name: val } : it)))
                  }
                />
                <Input
                  size="small"
                  placeholder="明面目标（想要什么）"
                  value={ch.goal}
                  onChange={(e) =>
                    setEmergeChars((prev) => prev.map((it) => (it.id === ch.id ? { ...it, goal: e.target.value } : it)))
                  }
                />
                <Input
                  size="small"
                  placeholder="隐藏秘密 / 信息差"
                  value={ch.secret}
                  onChange={(e) =>
                    setEmergeChars((prev) => prev.map((it) => (it.id === ch.id ? { ...it, secret: e.target.value } : it)))
                  }
                />
                <Button
                  type="text"
                  size="small"
                  danger
                  icon={<DeleteOutlined />}
                  disabled={emergeChars.length <= 2}
                  onClick={() => setEmergeChars((prev) => prev.filter((it) => it.id !== ch.id))}
                />
              </div>
            ))}
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <Button type="primary" icon={<TeamOutlined />} loading={emerging} onClick={handleEmerge}>
              开始角色碰撞推演
            </Button>
          </div>
        </div>

        {emerging ? (
          <div style={{ textAlign: 'center', padding: '48px 0' }}>
            <Spin description="正在按角色欲望与信息差推演真实碰撞…" />
          </div>
        ) : !emergeResult ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="设定 2~4 位在场角色的目标与信息差，让角色自由博弈涌现非套路剧情"
          />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {sceneSummary && (
              <div
                style={{
                  padding: '10px 14px',
                  borderRadius: 8,
                  background: 'var(--ds-accent-soft)',
                  color: 'var(--ds-text-primary)',
                  fontSize: 13,
                  fontWeight: 500,
                }}
              >
                局面概述：{sceneSummary}
              </div>
            )}

            {(emergeResult.turns || []).map((t, idx) => {
              const inner = t.innerThought ?? t.inner_thought ?? '';
              return (
                <div
                  key={idx}
                  style={{
                    padding: '10px 14px',
                    borderRadius: 8,
                    border: '1px solid var(--ds-border)',
                    background: 'var(--ds-surface)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 4,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <Tag color="blue" style={{ margin: 0 }}>第 {t.round || idx + 1} 轮</Tag>
                    <Text strong>{t.actor}</Text>
                  </div>
                  {t.action && <Text style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>{t.action}</Text>}
                  {t.dialogue && <Text style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>「{t.dialogue}」</Text>}
                  {inner && <Text style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>内心盘算：{inner}</Text>}
                </div>
              );
            })}

            {(twist || shifts.length > 0 || hooks.length > 0 || draftOutline) && (
              <div
                style={{
                  padding: '12px 14px',
                  borderRadius: 10,
                  border: '1px solid var(--ds-border)',
                  background: 'var(--ds-canvas)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                  fontSize: 12.5,
                }}
              >
                {twist && <div><strong>涌现转折：</strong>{twist}</div>}
                {shifts.length > 0 && <div><strong>关系变化：</strong>{shifts.join('；')}</div>}
                {hooks.length > 0 && <div><strong>新埋伏笔：</strong>{hooks.join('；')}</div>}
                {draftOutline && (
                  <Paragraph style={{ margin: '4px 0 0', fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
                    <strong>场景细纲：</strong>{draftOutline}
                  </Paragraph>
                )}
                <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 6 }}>
                  <Button size="small" icon={<CopyOutlined />} onClick={() => copyPlain(draftOutline || twist)}>
                    复制细纲
                  </Button>
                  <Button
                    size="small"
                    type="primary"
                    icon={<SendOutlined />}
                    onClick={() =>
                      sendToAssistant(
                        `请基于以下「角色碰撞涌现」事件流，将其改写为第 ${currentChapterNo} 章的高张力小说正文：\n\n局面：${sceneSummary}\n核心转折：${twist}\n场景细纲：${draftOutline}`,
                        '已将涌现事件流送入 AI 助手，点击发送即可转写为正文',
                      )
                    }
                  >
                    送入 AI 转写正文
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  const renderConsistencyTab = () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div
        style={{
          padding: '12px 14px',
          borderRadius: 10,
          background: 'var(--ds-surface-elevated)',
          border: '1px solid var(--ds-border)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 10,
          flexWrap: 'wrap',
        }}
      >
        <div>
          <Text strong style={{ fontSize: 13 }}>第 {currentChapterNo} 章 · AI 深度逻辑体检</Text>
          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 2 }}>
            耗一次模型：审校人物 OOC、时间/空间穿帮、战力与物品矛盾；本地体检已先查过机械项
          </div>
        </div>
        <Button
          type="primary"
          icon={<SafetyCertificateOutlined />}
          loading={checking}
          onClick={handleConsistencyCheck}
        >
          开始本章体检
        </Button>
      </div>

      {checking ? (
        <div style={{ textAlign: 'center', padding: '48px 0' }}>
          <Spin description={`正在扫描本章逻辑与一致性…已等 ${checkElapsed} 秒，前面有任务占模型会排队`} />
          <div style={{ marginTop: 16 }}>
            <Button danger onClick={() => checkAbortRef.current?.abort()}>取消检查</Button>
          </div>
        </div>
      ) : !consistencyResult ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="点击上方「开始本章体检」，即时排查当前章节正文的穿帮与逻辑硬伤"
        />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div
            style={{
              padding: '12px 14px',
              borderRadius: 10,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-surface)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 12,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              {consistencyResult.issues.length === 0 ? (
                <CheckCircleOutlined style={{ fontSize: 22, color: 'var(--ds-success)' }} />
              ) : (
                <WarningOutlined style={{ fontSize: 22, color: 'var(--ds-warning)' }} />
              )}
              <div>
                <div style={{ fontWeight: 600, fontSize: 14 }}>
                  {consistencyResult.score != null
                    ? `逻辑健康分：${consistencyResult.score} 分（发现 ${consistencyResult.issues.length} 处问题）`
                    : `逻辑健康分：未评分（模型未给出分数；发现 ${consistencyResult.issues.length} 处问题）`}
                </div>
                <div style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>{consistencyResult.summary}</div>
              </div>
            </div>
          </div>

          {consistencyResult.issues.map((item, idx) => (
            <div
              key={idx}
              style={{
                padding: '12px 14px',
                borderRadius: 10,
                border: '1px solid var(--ds-border)',
                background: 'var(--ds-surface)',
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <Space size={6}>
                  <Tag
                    color={item.severity === 'high' ? 'red' : item.severity === 'medium' ? 'orange' : 'blue'}
                    style={{ margin: 0 }}
                  >
                    {item.severity === 'high' ? '致命穿帮' : item.severity === 'medium' ? '逻辑瑕疵' : '优化建议'}
                  </Tag>
                  <Tag style={{ margin: 0 }}>{item.category}</Tag>
                </Space>
                <Button
                  size="small"
                  type="link"
                  icon={<SendOutlined />}
                  onClick={() =>
                    sendToAssistant(
                      `请修复第 ${currentChapterNo} 章的以下逻辑问题：\n原句：「${item.quote || ''}」\n问题：${item.problem}\n修改方向：${item.suggestion}\n请直接给出修改后的段落。`,
                      '已将该问题送入 AI 助手，点击发送即可生成修复段落',
                    )
                  }
                >
                  让 AI 修复
                </Button>
              </div>
              {item.quote && (
                <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', background: 'var(--ds-canvas)', padding: '4px 8px', borderRadius: 6 }}>
                  原句：「{item.quote}」
                </div>
              )}
              <div style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>{item.problem}</div>
              <div style={{ fontSize: 12.5, color: 'var(--ds-accent)' }}>建议：{item.suggestion}</div>
            </div>
          ))}
        </div>
      )}

      <Collapse
        size="small"
        items={[
          {
            key: 'batch',
            label: '高级：全书规则零成本快扫（最多前 50 章）',
            children: (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {batchSummary
                    ? `最近扫描 ${batchSummary.checked} 章，规则检出 ${batchSummary.issueCount} 处疑似冲突`
                    : '不消耗模型 Token，基于本地规则快速扫描跨章时空/角色硬冲突'}
                </Text>
                <Button size="small" loading={batchRunning} onClick={handleBatchRuleScan}>
                  开始快扫
                </Button>
              </div>
            ),
          },
        ]}
      />
    </div>
  );

  return (
    <EditorBottomDock
      dockId="m2-control"
      title={
        <Space size={8}>
          <BranchesOutlined style={{ color: 'var(--ds-accent)' }} />
          <span>{onlyConsistency ? '检查剧情漏洞' : '剧情沙盘'} · 第 {currentChapterNo} 章</span>
        </Space>
      }
      open={open}
      onClose={onClose}
      width={drawerWidth}
      defaultHeight={400}
      bodyPadding="12px 18px"
    >
      {/* 左边缘拖拽调宽手柄 */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="拖拽调整剧情沙盘宽度"
        title="左右拖拽调整面板宽度（双击恢复默认）"
        onMouseDown={(e) => {
          e.preventDefault();
          dragRef.current = { startX: e.clientX, startW: drawerWidth };
          setResizing(true);
        }}
        onDoubleClick={() => setDrawerWidth(DEFAULT_SANDBOX_WIDTH)}
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          bottom: 0,
          width: 6,
          cursor: 'col-resize',
          zIndex: DS_Z.control,
          background: resizing ? 'var(--ds-accent)' : 'transparent',
          transition: 'background 0.15s ease',
        }}
        onMouseEnter={(e) => {
          if (!resizing) e.currentTarget.style.background = 'var(--ds-accent-soft)';
        }}
        onMouseLeave={(e) => {
          if (!resizing) e.currentTarget.style.background = 'transparent';
        }}
      />

      <Tabs
        activeKey={onlyConsistency ? 'consistency' : tab}
        onChange={(k) => setTab(normalizeTab(k))}
        items={(onlyConsistency ? [
          {
            key: 'consistency',
            label: (
              <Space size={5}>
                <SafetyCertificateOutlined />
                <span>逻辑一致性体检</span>
              </Space>
            ),
            children: renderConsistencyTab(),
          },
        ] : [
          {
            key: 'deduce',
            label: (
              <Space size={5}>
                <BranchesOutlined />
                <span>多线剧情推演</span>
              </Space>
            ),
            children: renderDeduceTab(),
          },
          {
            key: 'emerge',
            label: (
              <Space size={5}>
                <TeamOutlined />
                <span>角色碰撞涌现</span>
              </Space>
            ),
            children: renderEmergeTab(),
          },
          {
            key: 'consistency',
            label: (
              <Space size={5}>
                <SafetyCertificateOutlined />
                <span>逻辑一致性体检</span>
              </Space>
            ),
            children: renderConsistencyTab(),
          },
        ])}
      />
    </EditorBottomDock>
  );
}

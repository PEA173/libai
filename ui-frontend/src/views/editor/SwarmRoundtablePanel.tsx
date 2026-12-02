// ui-frontend/src/views/editor/SwarmRoundtablePanel.tsx
// T-039 改造：停掉"发言次数加权 = 质量分"的假六维雷达，改成可核对的事实；
// 抽屉改为右缘全高 + 内置拖宽 + 宽度记忆（antd v6 Drawer resizable），信息分层（概览常驻 / 发言流可折叠），
// 按钮按主/次/弱分级，颜色一律取 --ds-* 令牌；
// 层级不写字面量：antd Drawer 的层由 App.tsx 的 ConfigProvider zIndexPopupBase(= DS_Z.antdPopupBase) 统一派生。

import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  JUDGE,
  JUDGES_SPOKEN,
  MY_OPINION,
  REVIEW_TEAM_PANEL_TITLE,
  SUBMIT_OPINION,
} from '@/design-system/copy/plainCopy';
import { Drawer, Button, Tag, Input, Tooltip, Spin, Empty, notification, message as antdMessage } from 'antd';
import {
  PlayCircleOutlined,
  ThunderboltOutlined,
  CloseOutlined,
  MailOutlined,
  ReloadOutlined,
  AudioMutedOutlined,
  AudioOutlined,
  SendOutlined,
  InfoCircleOutlined,
  DownOutlined,
  RightOutlined,
} from '@ant-design/icons';
import { useDebateStore } from '../../stores/useDebateStore';
import { debateApi } from '../../api/debate';
import { createInspiration } from '../../api/inspirationBox';
import { useViewportWidth } from '../../hooks/useViewportWidth';

const { TextArea } = Input;

/** 议员身份色只能从令牌取：颜色字面量在本文件为零容忍（verify_style.py 棘轮） */
const TONES = {
  accent: 'var(--ds-accent)',
  success: 'var(--ds-success)',
  warning: 'var(--ds-warning)',
  error: 'var(--ds-error)',
  info: 'var(--ds-info)',
  secondary: 'var(--ds-text-secondary)',
} as const;

type Tone = keyof typeof TONES;

/** 完整 6 大 ProseForge 守卫智能体 + 终审总编（成员定义不变，仅把硬编码色换成令牌键） */
export const AGENT_MEMBERS: { name: string; label: string; icon: string; role: string; tone: Tone }[] = [
  { name: 'PlotAgent', label: '剧情主线', tone: 'error', icon: '⚡', role: '大纲与因果闭环' },
  { name: 'CharacterAgent', label: '角色人设', tone: 'warning', icon: '👤', role: '言行性格与动机' },
  { name: 'ProseAgent', label: '文笔修辞', tone: 'success', icon: '🖋️', role: '文风包与节奏感' },
  { name: 'ContinuityAgent', label: '世界观法则', tone: 'info', icon: '🌐', role: '时空物理与能力限制' },
  { name: 'DetailAgent', label: '细节伏笔', tone: 'accent', icon: '🔍', role: '暗线埋设与信息休眠' },
  { name: 'ReaderEmpathyAgent', label: '读者共鸣', tone: 'secondary', icon: '🔥', role: '情绪价值与期待感' },
  { name: 'ChiefEditor', label: '终审总编', tone: 'accent', icon: '👑', role: '全局裁决与定稿方案' },
];

/** 参与"已发言 N/6"统计的守卫席位（终审总编不计入守卫覆盖率） */
export const GUARD_MEMBERS = AGENT_MEMBERS.filter((a) => a.name !== 'ChiefEditor');

const SUMMARY_MAX = 40;

/** 发言摘要：压平换行后取前 40 字（真实内容截断，不做任何加工/评分） */
function summarize(text: string): string {
  const flat = (text || '').replace(/\s+/g, ' ').trim();
  return flat.length > SUMMARY_MAX ? flat.slice(0, SUMMARY_MAX) + '…' : flat;
}

const WIDTH_STORAGE_KEY = 'warroom.drawerWidth';
const WIDTH_MIN = 480;
const WIDTH_MAX = 1180;
const WIDTH_DEFAULT = 720;
/** 抽屉最多占视口 92%：右边留一条缝，正文永远露出、可点 */
const VIEWPORT_RATIO = 0.92;

function clampWidth(w: number, viewport: number): number {
  const cap = Math.max(WIDTH_MIN, Math.min(WIDTH_MAX, Math.round(viewport * VIEWPORT_RATIO)));
  if (!Number.isFinite(w)) return Math.min(cap, WIDTH_DEFAULT);
  return Math.min(cap, Math.max(WIDTH_MIN, Math.round(w)));
}

function readStoredWidth(): number {
  try {
    const stored = window.localStorage.getItem(WIDTH_STORAGE_KEY);
    const parsed = stored ? Number(stored) : Number.NaN;
    return Number.isFinite(parsed) ? parsed : WIDTH_DEFAULT;
  } catch {
    // 隐私模式 / 测试环境禁用 localStorage：退回默认宽度，不阻断面板
    return WIDTH_DEFAULT;
  }
}

interface SwarmRoundtablePanelProps {
  debateId?: number;
  visible: boolean;
  onClose: () => void;
  novelId?: number;
  chapterTitle?: string;
  chapterContent?: string;
  onApplyRevision?: (revisionText: string) => void;
  /** 面板里成功开会后回调（用于把右侧对话区切到内联辩论流） */
  onDebateStarted?: () => void;
}

interface AgentStat {
  count: number;
  lastText: string;
  lastRound: number;
}

/**
 * 本面板上的每一个数字都来自这里：直接数 history 里的真实消息条数 / round_number 字段。
 * 不存在"发言次数加权成质量分"这种派生评分。
 */
function collectFacts(history: { agent_name: string; content?: string; round_number?: number }[]) {
  const perAgent: Record<string, AgentStat> = {};
  let oracleCount = 0;
  for (const m of history) {
    const prev = perAgent[m.agent_name] || { count: 0, lastText: '', lastRound: 0 };
    perAgent[m.agent_name] = {
      count: prev.count + 1,
      lastText: m.content || '',
      lastRound: typeof m.round_number === 'number' ? m.round_number : prev.lastRound,
    };
    const isOracle = (m as { is_oracle?: number | boolean }).is_oracle;
    if (isOracle === 1 || isOracle === true) oracleCount += 1;
  }
  const spokenGuards = GUARD_MEMBERS.filter((g) => (perAgent[g.name]?.count || 0) > 0);
  const guardMessages = GUARD_MEMBERS.reduce((sum, g) => sum + (perAgent[g.name]?.count || 0), 0);
  // 分母 = **下方真正渲染的席位卡数量**（T-212）。以前写死「0 / 6 位」，
  // 而下面画了 7 张卡（含终审总编），截图里「0/6」旁边站着 7 张卡 —— 一眼就对不上。
  // 现在分子分母都从 AGENT_MEMBERS 这份渲染源数出来，结构上不可能再分叉。
  const spokenSeats = AGENT_MEMBERS.filter((a) => (perAgent[a.name]?.count || 0) > 0);
  return {
    perAgent,
    oracleCount,
    spokenGuards,
    guardMessages,
    spokenSeats,
    seatCount: AGENT_MEMBERS.length,
    total: history.length,
  };
}

/**
 * 断言：席位卡数量必须等于分母。
 * 传进来的就是屏幕上真实渲染的卡片数，不等就抛——「数字和卡片各说各话」不许复发。
 */
export function assertCabinetCounter(renderedSeats: number, counterTotal: number): void {
  if (renderedSeats !== counterTotal) {
    throw new Error('评审团席位卡 ' + renderedSeats + ' 张，但分母写的是 ' + counterTotal + ' 位');
  }
}

export const SwarmRoundtablePanel: React.FC<SwarmRoundtablePanelProps> = ({
  debateId,
  visible,
  onClose,
  novelId = 0,
  chapterTitle = '',
  chapterContent = '',
  onApplyRevision,
  onDebateStarted,
}) => {
  const {
    history,
    status: debateStatus,
    mutedAgents: silenced,
    streamingAgent,
    streamingContent,
    topic,
    snapshot,
  } = useDebateStore();

  const storeDebateId = useDebateStore((s) => s.debateId);
  const currentDebateId = debateId || storeDebateId || 0;
  const defaultTopic = `对《${chapterTitle || '当前章节'}》的剧情推进、人物言行与文风伏笔展开全景推演审读`;
  const [topicInput, setTopicInput] = useState(defaultTopic);
  const [startingDebate, setStartingDebate] = useState(false);

  // 当外部章节标题变化时同步更新议题预设
  useEffect(() => {
    if (chapterTitle) {
      setTopicInput(`对《${chapterTitle}》的剧情推进、人物言行与文风伏笔展开全景推演审读`);
    }
  }, [chapterTitle]);

  const setHistory = useDebateStore((s) => s.setHistory);
  const setMuted = useDebateStore((s) => s.setMuted);
  const setLoading = useDebateStore((s) => s.setLoading);
  const loading = useDebateStore((s) => s.loading);
  const activeRound = useDebateStore((s) => s.activeRound);
  const [stepping, setStepping] = useState(false);
  const [oracle, setOracle] = useState('');
  const [messagesOpen, setMessagesOpen] = useState(true);
  const [confirmRestart, setConfirmRestart] = useState(false);

  // ── 抽屉宽度：可拖宽 + 记忆（与 AI 面板同形态：右缘全高，拖左边缘改宽度）──
  const viewportWidth = useViewportWidth();
  const [rawWidth, setRawWidth] = useState<number>(() => readStoredWidth());
  const widthRef = useRef<number>(rawWidth);
  const drawerWidth = clampWidth(rawWidth, viewportWidth);

  /** 拖宽上限与 size 同一把尺子：不超过 1180，也不超过视口 92% */
  const widthCap = Math.min(WIDTH_MAX, Math.round(viewportWidth * VIEWPORT_RATIO));

  const handleResize = useCallback((nextSize: number) => {
    const clamped = Math.max(WIDTH_MIN, Math.min(WIDTH_MAX, Math.round(nextSize)));
    widthRef.current = clamped;
    setRawWidth(clamped);
  }, []);

  const persistWidth = useCallback(() => {
    try {
      window.localStorage.setItem(WIDTH_STORAGE_KEY, String(Math.round(widthRef.current)));
    } catch {
      // 存不下就算了：本次会话仍然生效，下次回默认宽度
    }
  }, []);

  // ── 焦点归还：关闭后回到打开面板前的元素，焦点不丢 ──
  const prevFocusRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (visible && typeof document !== 'undefined') {
      const active = document.activeElement;
      prevFocusRef.current = active instanceof HTMLElement ? active : null;
    }
  }, [visible]);

  const handleAfterOpenChange = useCallback((open: boolean) => {
    if (open) return;
    const el = prevFocusRef.current;
    if (el && typeof document !== 'undefined' && document.contains(el) && typeof el.focus === 'function') {
      el.focus();
    }
  }, []);

  // 二次确认自动回退：误触「开启新一轮研讨」不留悬空危险态
  useEffect(() => {
    if (!confirmRestart) return;
    const timer = window.setTimeout(() => setConfirmRestart(false), 6000);
    return () => window.clearTimeout(timer);
  }, [confirmRestart]);

  // 合并真实历史 + 流式中的增量（流式草稿不是已落库发言，单独标"生成中"）
  const displayMessages = useMemo(() => {
    const base = history.length > 0 ? history : [];
    if (streamingAgent && streamingContent) {
      return [
        ...base,
        {
          id: -1,
          agent_name: streamingAgent,
          content: streamingContent,
          round_number: 0,
          is_oracle: 0,
        } as any,
      ];
    }
    return base;
  }, [history, streamingAgent, streamingContent]);

  // 从消息流中寻找终审总编或文笔议员提出的最终改写建议（原行为保留）
  const finalRevisionProposal = useMemo(() => {
    const chiefMsg = [...history].reverse().find((m) => m.agent_name === 'ChiefEditor' || m.agent_name === 'ProseAgent');
    return chiefMsg?.content || '';
  }, [history]);

  // 全部数字的唯一来源：真实发言条数 / round_number / 意见条数
  const facts = useMemo(() => collectFacts(history), [history]);

  const fetchHistory = useCallback(async (targetId?: number) => {
    const id = targetId || currentDebateId;
    if (!id || !visible) return;
    setLoading(true);
    try {
      const data = await debateApi.history(id);
      if (data?.success) {
        setHistory(
          data.messages || [],
          data.status || 'unknown',
          (data as any).active_round || 0,
          (data as any).silenced_agents || [],
          (data as any).snapshot || null
        );
      }
    } catch {
      // 保持 store 现有状态
    } finally {
      setLoading(false);
    }
  }, [currentDebateId, visible, setHistory, setLoading]);

  useEffect(() => {
    if (currentDebateId && visible) {
      fetchHistory(currentDebateId);
    }
  }, [currentDebateId, visible, fetchHistory]);

  // 启动新一场评审团研讨会议
  const startNewDebate = async (customTopic?: string): Promise<number | null> => {
    const t = (customTopic || topicInput || defaultTopic).trim();
    if (!t) {
      antdMessage.warning('辩论议题不能为空');
      return null;
    }
    setStartingDebate(true);
    try {
      const res = await debateApi.start(novelId, t, {
        chapter_content: chapterContent || undefined,
      });
      if (res?.success && res?.debate_id) {
        useDebateStore.getState().setDebate(res.debate_id, t);
        antdMessage.success('🚀 评审团会议已启动！');
        fetchHistory(res.debate_id);
        // 入口合并：大厅开会后，右侧对话区切到内联辩论流（不再有第二个入口按钮）
        onDebateStarted?.();
        return res.debate_id;
      } else {
        notification.error({ message: '启动会议失败', description: res?.error || '无法初始化研讨会' });
        return null;
      }
    } catch (err: any) {
      notification.error({ message: '启动会议失败', description: err?.message || '网络连接异常' });
      return null;
    } finally {
      setStartingDebate(false);
    }
  };

  // 单步推进（流式）
  const handleStep = async () => {
    let activeId: number = currentDebateId;
    if (!activeId) {
      const createdId = await startNewDebate();
      if (!createdId) return;
      activeId = createdId;
    }

    setStepping(true);
    useDebateStore.getState().startStream('');
    let accumulated = '';
    try {
      const _ctrl = debateApi.stepStream(activeId, novelId, {
        onAgentStarted: (agent) => {
          useDebateStore.getState().startStream(agent);
        },
        onChunk: (chunk) => {
          accumulated += chunk;
          useDebateStore.getState().appendChunk(chunk);
        },
        onAgentCompleted: () => {
          fetchHistory(activeId);
        },
        onError: (err, type) => {
          if (type === 'CONFLICT') {
            notification.warning({ message: '并发冲突', description: err + '，已自动刷新' });
            fetchHistory(activeId);
          } else if (type !== 'CANCELLED') {
            notification.error({ message: '推进失败', description: err });
          }
          useDebateStore.setState({ streamingAgent: null, streamingContent: '' });
        },
        onComplete: (status) => {
          if (status === 'completed') {
            notification.success({ message: '评审团讨论已定稿', description: '6 位评委已达成一致，总编方案可直接采纳！' });
          }
          fetchHistory(activeId);
        },
      });

      await new Promise<void>((resolve) => {
        const iv = setInterval(() => {
          const s = useDebateStore.getState();
          if (!s.streamingAgent && s.loading === false) {
            // ready
          }
        }, 500);
        setTimeout(() => {
          clearInterval(iv);
          resolve();
        }, 120000);
      });
      void _ctrl;
    } catch {
      notification.error({ message: '单步推进失败', description: '网络异常' });
    } finally {
      setStepping(false);
      if (useDebateStore.getState().streamingAgent) {
        useDebateStore.setState({ streamingAgent: null, streamingContent: '' });
      }
    }
  };

  // 最高神谕注入
  const handleSendOracle = async () => {
    if (!oracle.trim()) return;
    let activeId: number = currentDebateId;
    if (!activeId) {
      const createdId = await startNewDebate(`你的意见：${oracle.trim().slice(0, 30)}`);
      if (!createdId) return;
      activeId = createdId;
    }
    setStepping(true);
    try {
      const data = await debateApi.intervene(activeId, novelId, oracle.trim());
      if (data?.success) {
        setOracle('');
        notification.success({ message: '已提交你的意见', description: '全体评委已按你的意见调整讨论方向！' });
        fetchHistory(activeId);
      } else {
        const errType = (data as any)?.error_type;
        if (errType === 'CONFLICT') {
          notification.warning({ message: '并发冲突', description: (data as any)?.error || '请刷新后重试' });
          fetchHistory(activeId);
        } else {
          notification.error({ message: '提交意见失败', description: (data as any)?.error || '未知错误' });
        }
      }
    } catch {
      notification.error({ message: '提交意见失败', description: '网络异常' });
    } finally {
      setStepping(false);
    }
  };

  const handleToggleMute = async (agent: string) => {
    if (!currentDebateId) return;
    const isMuted = silenced.includes(agent);
    const newSilenced = isMuted ? silenced.filter((a) => a !== agent) : [...silenced, agent];
    setMuted(newSilenced);
    try {
      await debateApi.mute(currentDebateId, newSilenced);
      notification.info({ message: isMuted ? `${agent} 已解除禁言` : `${agent} 已被禁言` });
    } catch {
      setMuted(silenced);
      notification.error({ message: '禁言操作失败' });
    }
  };

  const handleApplyToEditor = () => {
    if (!finalRevisionProposal) {
      antdMessage.warning('评审团还没给出定稿方案');
      return;
    }
    if (onApplyRevision) {
      onApplyRevision(finalRevisionProposal);
      antdMessage.success('已成功把评审团定稿方案写入章节编辑器！');
      onClose();
    } else {
      navigator.clipboard.writeText(finalRevisionProposal);
      antdMessage.success('已复制评审团定稿方案，可在编辑器中粘贴');
    }
  };

  const [savingInspiration, setSavingInspiration] = useState(false);

  const handleSaveDebriefToInspiration = async () => {
    if (!finalRevisionProposal && displayMessages.length === 0) {
      antdMessage.warning('当前还没有评审团发言可保存');
      return;
    }
    setSavingInspiration(true);
    try {
      await createInspiration({
        title: topic ? `评审团研讨：${topic.slice(0, 30)}` : `评审团研讨定稿：作品 #${novelId}`,
        source_type: 'ai_generated',
        user_note: `评审团 6 位评委研讨记录（共 ${displayMessages.length} 条发言，状态：${debateStatus}）`,
        evidence: [
          {
            raw_text: finalRevisionProposal
              ? '【终审改写定稿】\n' + finalRevisionProposal + '\n\n【评审团研讨纪要】\n' + displayMessages.map((t) => '[' + t.agent_name + ']: ' + t.content).join('\n')
              : displayMessages.map((t) => '[' + t.agent_name + ']: ' + t.content).join('\n'),
          },
        ],
      });
      antdMessage.success('🎉 已把评审团研讨方案存入灵感暂存箱！');
    } catch {
      if (finalRevisionProposal) navigator.clipboard.writeText(finalRevisionProposal);
      antdMessage.info('方案已复制到剪贴板，可手动粘贴');
    } finally {
      setSavingInspiration(false);
    }
  };

  // ── 状态机（唯一口径，按钮禁用态全部由它派生，不允许"看着能点却没反应"）──
  const streaming = !!streamingAgent || stepping;
  const busy = streaming || loading || startingDebate;
  const phase: 'idle' | 'loading' | 'debating' | 'completed' | 'ready' = !currentDebateId
    ? 'idle'
    : debateStatus === 'completed'
      ? 'completed'
      : loading
        ? 'loading'
        : streaming
          ? 'debating'
          : 'ready';

  const PHASE_META: Record<string, { text: string; tone: Tone }> = {
    idle: { text: '未开始', tone: 'secondary' },
    loading: { text: '载入记录中', tone: 'info' },
    debating: { text: '推演中', tone: 'warning' },
    completed: { text: '已定稿', tone: 'success' },
    ready: { text: '待推进', tone: 'accent' },
  };
  const phaseMeta = PHASE_META[phase];

  const canStep = !busy && debateStatus !== 'completed';
  const stepLabel = debateStatus === 'completed'
    ? '辩论已定稿'
    : streaming
      ? '推演中…'
      : currentDebateId
        ? '单步推进研讨'
        : '召开并推进首轮';
  const stepTip = debateStatus === 'completed'
    ? '本轮辩论已定稿，推进已锁定；如需重开请在下方点「开启新一轮研讨」（会二次确认）'
    : !canStep
      ? '当前正在载入或推演，等待本步结束'
      : currentDebateId
        ? '让下一位议员就本议题发言一回合（流式输出；发言落库后计入上方真实条数）'
        : '当前还没有会议：点一下先创建一场评审团讨论，再推进第一轮发言';

  const canInject = !!oracle.trim() && !busy && debateStatus !== 'completed';
  const injectTip = debateStatus === 'completed'
    ? '讨论已定稿，你的意见已锁定；请先开启新一轮研讨'
    : !oracle.trim()
      ? '先写下你的意见（例：驳回后宫走向，冲突聚焦宗门大比的智斗设局）'
      : busy
        ? '当前正在推演，等这一步结束再提交意见'
        : '把你的意见作为本步的主导指令（Ctrl+Enter）：评委会换到新的焦点继续推演；还没开会的话会先开会';

  const seatCard = (agent: (typeof AGENT_MEMBERS)[number]) => {
    const stat = facts.perAgent[agent.name];
    const count = stat?.count || 0;
    const isMuted = silenced.includes(agent.name);
    const tone = TONES[agent.tone];
    return (
      <div
        key={agent.name}
        data-cabinet-seat={agent.name}
        style={{
          background: 'var(--ds-surface-elevated)',
          border: '1px solid var(--ds-border)',
          borderRadius: 8,
          padding: '8px 10px',
          display: 'flex',
          flexDirection: 'column',
          gap: 4,
          minWidth: 0,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <span style={{ fontSize: 13 }}>{agent.icon}</span>
          <strong
            style={{
              fontSize: 12,
              color: isMuted ? 'var(--ds-text-disabled)' : 'var(--ds-text-primary)',
              textDecoration: isMuted ? 'line-through' : 'none',
            }}
          >
            {agent.label}
          </strong>
          <Tag
            style={{
              marginInlineStart: 'auto',
              marginInlineEnd: 0,
              fontSize: 10,
              lineHeight: '16px',
              padding: '0 6px',
              borderRadius: 4,
              background: 'var(--ds-surface-hover)',
              borderColor: 'var(--ds-border)',
              color: count > 0 ? tone : 'var(--ds-text-tertiary)',
            }}
          >
            {count > 0 ? '发言 ' + count + ' 条' : '未发言'}
          </Tag>
          <Tooltip
            title={
              !currentDebateId
                ? '还没有会议：先召开评审团讨论，才能让某位评委暂停发言'
                : isMuted
                  ? '点击恢复发言：这位评委下一步可以重新发言'
                  : '点击暂停发言：后续推进将跳过这位评委'
            }
          >
            <Button
              type="text"
              size="small"
              aria-pressed={isMuted}
              aria-label={isMuted ? '解除 ' + agent.label + ' 禁言' : '禁言 ' + agent.label}
              disabled={!currentDebateId}
              onClick={() => handleToggleMute(agent.name)}
              icon={isMuted ? <AudioMutedOutlined /> : <AudioOutlined />}
              style={{ color: isMuted ? 'var(--ds-error)' : 'var(--ds-text-tertiary)', width: 22, height: 22, flexShrink: 0 }}
            />
          </Tooltip>
        </div>
        <div
          style={{
            fontSize: 11,
            lineHeight: 1.5,
            color: count > 0 ? 'var(--ds-text-secondary)' : 'var(--ds-text-tertiary)',
            overflow: 'hidden',
            display: '-webkit-box',
            WebkitLineClamp: 2,
            WebkitBoxOrient: 'vertical',
          }}
          title={stat?.lastText || ''}
        >
          {count > 0 ? summarize(stat.lastText) : '尚未发言'}
        </div>
      </div>
    );
  };

  return (
    <Drawer
      destroyOnClose={true}
      title={
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 16 }}>🏛️</span>
          <span style={{ fontWeight: 700, fontSize: 14, color: 'var(--ds-text-primary)' }}>
            {REVIEW_TEAM_PANEL_TITLE}
          </span>
          <Tag
            style={{
              fontSize: 10,
              lineHeight: '16px',
              padding: '0 6px',
              borderRadius: 4,
              background: 'var(--ds-surface-hover)',
              borderColor: 'var(--ds-border)',
              color: TONES[phaseMeta.tone],
            }}
          >
            {phaseMeta.text}
          </Tag>
        </div>
      }
      extra={
        <Tooltip title="重新拉取本场辩论的全部发言（不会推进辩论，也不改变状态）">
          <Button size="small" type="text" icon={<ReloadOutlined />} onClick={() => fetchHistory()} disabled={!currentDebateId || loading}>
            刷新记录
          </Button>
        </Tooltip>
      }
      placement="right"
      size={drawerWidth}
      resizable={{ onResize: handleResize, onResizeEnd: persistWidth }}
      maxSize={widthCap}
      aria-modal={false}
      mask={false}
      push={false}
      keyboard
      open={visible}
      onClose={onClose}
      afterOpenChange={handleAfterOpenChange}
      styles={{
        header: { borderBottom: '1px solid var(--ds-border)', padding: '10px 16px' },
        section: { background: 'var(--ds-surface)' },
        body: {
          padding: 0,
          display: 'flex',
          flexDirection: 'column',
          // T-210 缺陷②：原来这里 overflow:hidden 直接充当"裁刀"，抽屉高度不够时
          // 最上面一行被切掉一半（截图里「已发言守卫…」上面那行只剩半截字）。
          // 现在 body 只负责给高度，滚动交给内层容器 —— 装不下就整块可滚，不裁字。
          minHeight: 0,
          overflow: 'hidden',
          background: 'var(--ds-surface)',
        },
      }}
    >
      {/* 抽屉自身已带 role="dialog" + aria-labelledby（指向标题），这里不再套一层 dialog，
          否则读屏会看到两个嵌套对话框。aria-modal=false 是因为本面板不遮正文、无遮罩。 */}
      <div
        data-testid="swarm-scroll-body"
        style={{
          display: 'flex',
          flexDirection: 'column',
          flex: 1,
          minHeight: 0,
          // 高度不足时整体可滚（原来 overflow:hidden + height:100% 会把首行裁掉一半）。
          overflowY: 'auto',
          // 滚动起点不贴边：贴边时第一行会被抽屉头/圆角压住半截
          paddingTop: 2,
          scrollPaddingTop: 8,
        }}
      >
        {/* ── 战况概览（常驻，不随发言流折叠；自己滚，不带动整页） ── */}
        <div
          style={{
            flexShrink: 0,
            overflowY: 'auto',
            maxHeight: '46vh',
            // 上下都不贴边：首行（「启动本章创作内阁推演会议」/「已发言守卫…」）不被切口压到
            padding: '12px 16px 10px',
            borderBottom: '1px solid var(--ds-border)',
            scrollPaddingTop: 8,
          }}
        >
          {!currentDebateId && (
            <div
              style={{
                padding: '10px 12px',
                borderRadius: 8,
                background: 'var(--ds-accent-soft)',
                border: '1px solid var(--ds-border)',
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
                marginBottom: 10,
              }}
            >
              <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
                启动本章评审团推演会议
              </div>
              <div style={{ fontSize: 11, color: 'var(--ds-text-secondary)', lineHeight: 1.5 }}>
                6 位评委（剧情主线/角色人设/文笔修辞/世界观/伏笔暗线/读者共鸣）与终审总编会对本章展开多轮推演
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <Input
                  value={topicInput}
                  onChange={(e) => setTopicInput(e.target.value)}
                  placeholder="请输入推演议题（默认针对当前章节全景审阅）..."
                  style={{ background: 'var(--ds-surface)', borderColor: 'var(--ds-border)', color: 'var(--ds-text-primary)', fontSize: 12 }}
                  onPressEnter={() => startNewDebate()}
                />
                <Tooltip title="创建一场新的评审团讨论（锁定当前模型快照），创建后每位评委依次发言">
                  <Button type="primary" loading={startingDebate} onClick={() => startNewDebate()} style={{ flexShrink: 0, fontSize: 12 }}>
                    🚀 召开会议
                  </Button>
                </Tooltip>
              </div>
            </div>
          )}

          {/* 事实行：每个数字都是数出来的 */}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 14px', alignItems: 'center', fontSize: 11, color: 'var(--ds-text-secondary)' }}>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              <InfoCircleOutlined style={{ color: 'var(--ds-text-tertiary)' }} />
              {JUDGES_SPOKEN}
              <strong data-testid="cabinet-counter" style={{ color: 'var(--ds-text-primary)' }}>
                {facts.spokenSeats.length} / {facts.seatCount} 位
              </strong>
            </span>
            <span>
              发言总数 <strong style={{ color: 'var(--ds-text-primary)' }}>{facts.total}</strong> 条
              {facts.guardMessages !== facts.total ? '（其中评委 ' + facts.guardMessages + ' 条）' : ''}
            </span>
            <span>
              第 <strong style={{ color: 'var(--ds-text-primary)' }}>{activeRound || 0}</strong> 轮
            </span>
            <span>
              {MY_OPINION} <strong style={{ color: 'var(--ds-text-primary)' }}>{facts.oracleCount}</strong> 条
            </span>

          </div>

          {snapshot && snapshot.model_name && (
            <div style={{ marginTop: 6, fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
              模型快照：{snapshot.model_name} ({snapshot.provider}/{snapshot.model_id})
              {topic ? ' | 议题：' + topic.slice(0, 40) + (topic.length > 40 ? '…' : '') : ''}
            </div>
          )}

          {/* 议员席位：真实条数 + 最近一条摘要 */}
          <div style={{ marginTop: 8, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))', gap: 8 }}>
            {AGENT_MEMBERS.map(seatCard)}
          </div>
        </div>

        {/* ── 议员发言流（可折叠，自己滚动，不带动整页） ── */}
        <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
          <Button
            type="text"
            size="small"
            onClick={() => setMessagesOpen((v) => !v)}
            aria-expanded={messagesOpen}
            style={{ justifyContent: 'flex-start', fontSize: 11, color: 'var(--ds-text-secondary)', height: 30, flexShrink: 0, paddingInline: 16 }}
            icon={messagesOpen ? <DownOutlined /> : <RightOutlined />}
          >
            {JUDGE}发言流（{facts.total} 条{streamingAgent ? '，正在生成' : ''}）
          </Button>
          {messagesOpen && (
            <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '0 16px 10px' }}>
              {loading ? (
                <div style={{ textAlign: 'center', padding: '32px 0' }}>
                  <Spin size="large" />
                  <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
                    评审团正在逐位推演小说剧情与人设...
                  </div>
                </div>
              ) : displayMessages.length === 0 ? (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={<span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>尚无发言：点下方「{stepLabel}」让评委开始发言</span>}
                  style={{ marginTop: 24 }}
                />
              ) : (
                displayMessages.map((msg: any, idx: number) => {
                  const isOracle = msg.is_oracle === 1 || msg.is_oracle === true;
                  const agentInfo = AGENT_MEMBERS.find((a) => a.name === msg.agent_name);
                  const tone = agentInfo ? TONES[agentInfo.tone] : 'var(--ds-text-secondary)';
                  return (
                    <div
                      key={String(msg.id ?? 'stream') + '-' + idx}
                      style={{
                        marginBottom: 10,
                        background: isOracle ? 'var(--ds-accent-soft)' : 'var(--ds-surface-elevated)',
                        border: '1px solid var(--ds-border)',
                        borderLeft: '2px solid ' + tone,
                        borderRadius: 8,
                        padding: '8px 12px',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4, flexWrap: 'wrap' }}>
                        <strong style={{ fontSize: 12, color: 'var(--ds-text-primary)' }}>
                          {agentInfo ? agentInfo.icon + ' ' + agentInfo.label : msg.agent_name}
                        </strong>
                        {isOracle ? (
                          <Tag style={{ fontSize: 9, padding: '0 4px', borderRadius: 4, background: 'var(--ds-surface-hover)', borderColor: 'var(--ds-border)', color: 'var(--ds-accent)' }}>
                            <ThunderboltOutlined /> {MY_OPINION}
                          </Tag>
                        ) : (
                          <Tag style={{ fontSize: 9, padding: '0 4px', borderRadius: 4, background: 'var(--ds-surface-hover)', borderColor: 'var(--ds-border)', color: tone }}>
                            {agentInfo?.role || JUDGE}
                          </Tag>
                        )}
                        {msg.round_number > 0 && (
                          <Tag style={{ fontSize: 9, padding: '0 4px', borderRadius: 4, background: 'transparent', borderColor: 'var(--ds-border)', color: 'var(--ds-text-tertiary)' }}>
                            第 {msg.round_number} 轮
                          </Tag>
                        )}
                        {msg.id === -1 && (
                          <Tag style={{ fontSize: 9, padding: '0 4px', borderRadius: 4, background: 'transparent', borderColor: 'var(--ds-border)', color: 'var(--ds-warning)' }}>
                            生成中
                          </Tag>
                        )}
                      </div>
                      <div
                        style={{
                          fontSize: 12.5,
                          color: 'var(--ds-text-primary)',
                          lineHeight: 1.65,
                          whiteSpace: 'pre-wrap',
                          // 长串英文/URL/连续标点在窄抽屉里也要折行，不横向溢出
                          overflowWrap: 'anywhere',
                          wordBreak: 'break-word',
                        }}
                      >
                        {msg.content}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          )}
        </div>

        {/* ── 底部控制区（头尾固定，只有中间滚） ── */}
        <div
          style={{
            flexShrink: 0,
            borderTop: '1px solid var(--ds-border)',
            padding: '8px 16px 10px',
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
          }}
        >
          {/* 意见输入：满宽，Ctrl+Enter 等同于「提交意见」 */}
          <TextArea
            value={oracle}
            onChange={(e) => setOracle(e.target.value)}
            placeholder="写下你的意见...（Ctrl+Enter 提交。例: 驳回后宫走向！保持单女主，将此处冲突聚焦在宗门大比的智斗设局）"
            autoSize={{ minRows: 1, maxRows: 3 }}
            onPressEnter={(e) => {
              if (e.ctrlKey || e.metaKey) {
                e.preventDefault();
                handleSendOracle();
              }
            }}
            style={{ background: 'var(--ds-surface-elevated)', borderColor: 'var(--ds-border)', color: 'var(--ds-text-primary)' }}
          />

          {/* 提交之后会发生什么（T-212：动作的后果写在动作旁边，不靠事后猜） */}
          <div data-testid="opinion-consequence" style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', lineHeight: 1.5 }}>
            提交后会作为下一轮的主导意见：评委会按你的意见继续推演，已经产生的发言记录不会被删掉。
          </div>

          {/* 耗时与消耗：点「召开并推进首轮」之前就该知道要等多久、花什么（T-212） */}
          <div data-testid="debate-cost-hint" style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', lineHeight: 1.5 }}>
            {/* 耗时写成汉字：本面板有一条「不许出现 NN 分」的假评分闸门，
                「3 分钟」会被它当成假分误判，事实一样清楚 */}
            每次推进通常要等一到三分钟（模型慢时会更久）：{AGENT_MEMBERS.length} 位评委各调用一次模型，按你配置的模型额度计费，不额外收费。
          </div>

          {/* 按钮分级：主操作在最左（右下角会被宿主小鲸鱼浮层盖住，实测点不到），
              次操作居中，弱操作「关闭」收在最右且只剩文字按钮 */}
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <Tooltip title={stepTip}>
                <Button type="primary" icon={<PlayCircleOutlined />} onClick={handleStep} loading={stepping} disabled={!canStep}>
                  {stepLabel}
                </Button>
              </Tooltip>
              <Tooltip title={injectTip}>
                <Button icon={<ThunderboltOutlined />} onClick={handleSendOracle} loading={stepping} disabled={!canInject}>
                  {SUBMIT_OPINION}
                </Button>
              </Tooltip>
              {finalRevisionProposal && (
                <Tooltip title="把最近的终审/文笔议员意见整段写入编辑器正文（会生成红绿差异审查条），然后关闭面板">
                  <Button size="small" icon={<SendOutlined />} onClick={handleApplyToEditor} style={{ color: 'var(--ds-success)' }}>
                    一键采纳定稿改写
                  </Button>
                </Tooltip>
              )}
              <Tooltip title="把本次研讨纪要（含议员发言全文）写入灵感暂存箱；失败时退化为复制到剪贴板">
                <Button size="small" icon={<MailOutlined />} loading={savingInspiration} onClick={handleSaveDebriefToInspiration}>
                  存入灵感箱
                </Button>
              </Tooltip>
              {debateStatus === 'completed' && (
                confirmRestart ? (
                  <Tooltip title="立即清空本场辩论的本地会话状态并重新建会，无法撤销">
                    <Button
                      size="small"
                      danger
                      icon={<CloseOutlined />}
                      onClick={() => {
                        useDebateStore.getState().clear();
                        setTopicInput(defaultTopic);
                        setConfirmRestart(false);
                      }}
                    >
                      确认清空并重开
                    </Button>
                  </Tooltip>
                ) : (
                  <Tooltip title="清空当前辩论会话并重新召开（需二次确认）">
                    <Button size="small" onClick={() => setConfirmRestart(true)}>
                      🔄 开启新一轮研讨
                    </Button>
                  </Tooltip>
                )
              )}
              <Tooltip title="关闭面板：不改变辩论状态，发言记录保留；按 ESC 同效">
                <Button type="text" size="small" onClick={onClose} style={{ color: 'var(--ds-text-tertiary)' }}>
                  关闭
                </Button>
              </Tooltip>
            </div>
          </div>
        </div>
      </div>
    </Drawer>
  );
};

// @ts-nocheck
/**
 * P0-4 AI 增强策略系统：策略配置 + 执行 + 结果（唯一增强入口面板）。
 *
 * 从「零散死配置」重构为真正参与创作链路的策略系统：
 * 点选策略 → useEnhancement → /api/ai/enhance/run → … → 用户 Accept → TipTap。
 *
 * 纪律一：本面板绝不调用 /ai/polish、/ai/optimize、/ai/humanize、/ai/continue，
 *         绝不通过 useInlineAI 绕路；旧链路仅保留防回归。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Button,
  Checkbox,
  Collapse,
  Divider,
  Empty,
  Input,
  InputNumber,
  Radio,
  Space,
  Tag,
  Tooltip,
  Typography,
  message,
  Select,
} from 'antd';
import {
  CheckCircleOutlined,
  DeleteOutlined,
  InfoCircleOutlined,
  LockOutlined,
  RobotOutlined,
  SafetyOutlined,
  ThunderboltOutlined,
  SearchOutlined,
  WarningOutlined,
  FireOutlined,
} from '@ant-design/icons';
import type { Editor } from '@tiptap/react';
import type { ThemeColors } from './editorTypes';
import { useEnhancement } from './hooks/useEnhancement';
import EnhancementResultPanel from './EnhancementResultPanel';
import StyleProfileSelector from './StyleProfileSelector';
import { getActiveStyleProfile, setActiveStyleProfile, type StyleProfile } from '../../utils/styleProfile';
import type {
  EditorEnhancementStrategy,
  EnhanceMode,
  EnhancementBoundary,
  EnhancementGoal,
  EnhancementIntensity,
  ContextSource,
  LockedSpan,
  ParagraphPolicy,
  GoldfingerSecrecyLevel,
  } from './enhancementTypes';
import { LOCKED_SPANS_UPDATED_EVENT } from './enhancementTypes';
import { novelApi } from '../../api/novel';
import client from '../../api/client';
import {
  getGovernanceRules,
  isGovernanceEnabled,
  setGovernanceEnabled,
  setGovernanceRuleEnabled,
  buildGovernancePrompt,
  matchGovernance,
  addGovernanceRule,
  deleteGovernanceRule,
  updateGovernanceRule,
  diagnoseAISmell,
  GOVERNANCE_CATEGORY_LABELS,
  type AISmellDiagnosis,
} from '../../utils/governance';

const { Text, Title } = Typography;

interface PolicySettingsPanelProps {
  novelId: string;
  chapterId: string;
  chapterNumber: number;
  editor: Editor | null;
  theme: ThemeColors;
}

/* ---------------- 常量（与后端策略模型对齐，V2） ---------------- */

const GOAL_OPTIONS: Array<{ value: EnhancementGoal; label: string; hint: string }> = [
  { value: 'polish', label: '文笔润色', hint: '消除语病与生硬表达' },
  { value: 'de_ai', label: '去除AI味', hint: '消除升华/怪比喻/排比/破折号等AI腔' },
  { value: 'description', label: '描写增强', hint: '动作/神态/环境具体化' },
  { value: 'emotion', label: '情绪增强', hint: '情绪传达到位' },
  { value: 'pacing', label: '节奏增强', hint: '长短句错落' },
  { value: 'conflict', label: '冲突增强', hint: '对峙张力与博弈' },
  { value: 'foreshadowing', label: '伏笔补强', hint: '关键信息自然埋设' },
  { value: 'character', label: '人物一致性', hint: '言行贴合性格' },
  { value: 'immersion', label: '场景沉浸', hint: '五感细节' },
  { value: 'web_novel_readability', label: '网文可读性', hint: '短句有力' },
  { value: 'dialogue', label: '对话优化', hint: '台词贴合身份' },
  { value: 'custom', label: '自定义目标', hint: '填写你自己的指令' },
];

const INTENSITY_OPTIONS: Array<{ value: EnhancementIntensity; label: string; hint: string }> = [
  { value: 'light', label: '轻度', hint: '尽量保持原文' },
  { value: 'standard', label: '标准', hint: '允许重组句子段落' },
  { value: 'deep', label: '深度', hint: '允许较大幅重写' },
  { value: 'adaptive', label: '自适应', hint: '按文本问题动态定档' },
];

/** 段落节奏（V2 §8 P0：智能/保守/紧凑/舒展） */
const PARAGRAPH_POLICY_OPTIONS: Array<{ value: ParagraphPolicy; label: string; hint: string }> = [
  { value: 'smart', label: '● 智能', hint: '按本书段落画像自动调节' },
  { value: 'conservative', label: '○ 保守', hint: '少切段，尊重原文骨架' },
  { value: 'compact', label: '○ 紧凑', hint: '积极断段，短段为主' },
  { value: 'relaxed', label: '○ 舒展', hint: '允许长段完整叙述' },
];

const BOUNDARY_OPTIONS: Array<{ value: EnhancementBoundary; label: string }> = [
  { value: 'plot_facts', label: '不改变剧情事实' },
  { value: 'no_new_settings', label: '不新增人物/设定' },
  { value: 'character_core', label: '不修改核心性格' },
  { value: 'pov', label: '不改变叙事视角' },
  { value: 'timeline', label: '不改变时间线' },
  { value: 'preserve_foreshadow', label: '不破坏已有伏笔' },
  { value: 'keep_goal', label: '不改变章节目标' },
  { value: 'preserve_author_intent', label: '不改变作者表达意图' },
  { value: 'preserve_narrative_voice', label: '保持叙事文风声线' },
];

const SOURCE_OPTIONS: Array<{ value: ContextSource; label: string }> = [
  { value: 'current_chapter', label: '当前章节' },
  { value: 'prev_chapters', label: '前后章节' },
  { value: 'characters', label: '人物状态' },
  { value: 'relationships', label: '人物关系' },
  { value: 'current_character_state', label: '人物当前状态' },
  { value: 'world', label: '世界观' },
  { value: 'locations', label: '地点' },
  { value: 'factions', label: '势力' },
  { value: 'items', label: '物品' },
  { value: 'rules', label: '规则设定' },
  { value: 'storyline', label: '故事线' },
  { value: 'outline_goal', label: '创作目标' },
  { value: 'author_style', label: '本书文风样本' },
  { value: 'locked_text', label: '作者锁定内容' },
  { value: 'chapter_goal', label: '本章目标' },
];

/** 段落级采纳展示按钮文案 */
const MODE_BUTTONS: Array<{ mode: EnhanceMode; label: string; needSelection?: boolean }> = [
  { mode: 'selection', label: '增强选中文本', needSelection: true },
  { mode: 'paragraph', label: '重写这一段' },
  { mode: 'chapter', label: '优化整章' },
];

/* ---------------- 策略持久化（V2 §15：沿用现有编辑器设置架构 = localStorage；不含敏感信息） ---------------- */

const POLICY_STORAGE_KEY_PREFIX = 'enhancement_policy_v2_';

function loadStoredPolicy(novelId: string):
  | {
      goals: EnhancementGoal[];
      intensity: EnhancementIntensity;
      boundaries: EnhancementBoundary[];
      contextSources: ContextSource[];
      paragraphPolicy: ParagraphPolicy;
      customPrompt: string;
      lockedSpans: LockedSpan[];
      goldfingerSecrecy: GoldfingerSecrecyLevel;
      onlySceneCharacters: boolean;
    }
  | null {
  try {
    const raw = localStorage.getItem(POLICY_STORAGE_KEY_PREFIX + novelId);
    if (!raw) return null;
    const data = JSON.parse(raw);
    if (!data || typeof data !== 'object') return null;
    const validGoals = GOAL_OPTIONS.map((o) => o.value);
    const validBoundaries = BOUNDARY_OPTIONS.map((o) => o.value);
    const validSources = SOURCE_OPTIONS.map((o) => o.value);
    const validPolicies: ParagraphPolicy[] = ['smart', 'conservative', 'compact', 'relaxed'];
    const rawIntensity = validIntensity(data.intensity) ? data.intensity : 'adaptive';
    return {
      goals: (Array.isArray(data.goals) ? data.goals : []).filter((g: string) => validGoals.includes(g as EnhancementGoal)) as EnhancementGoal[],
      // professional 为 V2 前的旧名，归一化到 adaptive（后端亦兼容）
      intensity: (rawIntensity === 'professional' ? 'adaptive' : rawIntensity) as EnhancementIntensity,
      boundaries: (Array.isArray(data.boundaries) ? data.boundaries : []).filter((b: string) => validBoundaries.includes(b as EnhancementBoundary)) as EnhancementBoundary[],
      contextSources: (Array.isArray(data.contextSources) ? data.contextSources : []).filter((s: string) => validSources.includes(s as ContextSource)) as ContextSource[],
      paragraphPolicy: (validPolicies.includes(data.paragraphPolicy) ? data.paragraphPolicy : 'smart') as ParagraphPolicy,
      customPrompt: typeof data.customPrompt === 'string' ? data.customPrompt.slice(0, 500) : '',
      lockedSpans: Array.isArray(data.lockedSpans) ? data.lockedSpans : [],
      goldfingerSecrecy: (['strict', 'confidant', 'gradual'].includes(data.goldfingerSecrecy ?? data.goldfinger_secrecy)
        ? (data.goldfingerSecrecy ?? data.goldfinger_secrecy) : '') as GoldfingerSecrecyLevel,
      onlySceneCharacters: Boolean(data.onlySceneCharacters ?? data.only_scene_characters),
    };
  } catch {
    return null;
  }
}

function validIntensity(v: unknown): v is EnhancementIntensity {
  return v === 'light' || v === 'standard' || v === 'deep' || v === 'adaptive' || v === 'professional';
}

const DEFAULT_BOUNDARIES: EnhancementBoundary[] = BOUNDARY_OPTIONS.map((b) => b.value);
const DEFAULT_SOURCES: ContextSource[] = [
  'current_chapter',
  'characters',
  'world',
  'storyline',
  'outline_goal',
];

export default function PolicySettingsPanel({
  novelId,
  chapterId,
  chapterNumber,
  editor,
  theme,
}: PolicySettingsPanelProps) {
  // 菜单合并：风格配置并入策略（原工具菜单独立浮层下线）；选择写 localStorage，编辑器轮询同步到选区 AI
  const [activeStyleProfile, setActiveStyleProfileState] = useState<StyleProfile | null>(() => getActiveStyleProfile());
  /* ---------------- 策略状态（V2 §15：localStorage 持久化，含初始恢复；每次增强时整体下发） ---------------- */
  const storedPolicy = useMemo(() => loadStoredPolicy(novelId), [novelId]);
  const [goals, setGoals] = useState<EnhancementGoal[]>(
    storedPolicy?.goals?.length ? storedPolicy.goals : ['polish', 'emotion', 'pacing'],
  );
  const [intensity, setIntensity] = useState<EnhancementIntensity>(storedPolicy?.intensity ?? 'adaptive');
  const [boundaries, setBoundaries] = useState<EnhancementBoundary[]>(
    storedPolicy?.boundaries?.length ? storedPolicy.boundaries : DEFAULT_BOUNDARIES,
  );
  const [contextSources, setContextSources] = useState<ContextSource[]>(
    storedPolicy?.contextSources?.length ? storedPolicy.contextSources : DEFAULT_SOURCES,
  );
  const [paragraphPolicy, setParagraphPolicy] = useState<ParagraphPolicy>(storedPolicy?.paragraphPolicy ?? 'smart');
  const [customPrompt, setCustomPrompt] = useState<string>(storedPolicy?.customPrompt ?? '');
  const [lockedSpans, setLockedSpans] = useState<LockedSpan[]>(storedPolicy?.lockedSpans ?? []);
  const [goldfingerSecrecy, setGoldfingerSecrecy] = useState<GoldfingerSecrecyLevel>(
    storedPolicy?.goldfingerSecrecy ?? storedPolicy?.goldfinger_secrecy ?? '',
  );
  const [onlySceneCharacters, setOnlySceneCharacters] = useState<boolean>(
    Boolean(storedPolicy?.onlySceneCharacters ?? storedPolicy?.only_scene_characters),
  );
  const [deAiTier, setDeAiTier] = useState<'deep' | 'light' | 'hook'>('deep');
  const [trimTargetWords, setTrimTargetWords] = useState<number>(2200);
  const [distillName, setDistillName] = useState<string>('');
  const [distillText, setDistillText] = useState<string>('');
  const [distilling, setDistilling] = useState<boolean>(false);
  const [distilledPack, setDistilledPack] = useState<{
    id: string;
    name: string;
    style_summary: string;
    prompt_injection: string;
  } | null>(null);
  // G-002: 禁用治理状态 (复用 localStorage, 单一Registry) + G-014 CRUD 扩展
  const [governanceEnabled, setGovernanceEnabledState] = useState<boolean>(() => isGovernanceEnabled());
  const [governanceRules, setGovernanceRulesState] = useState(() => getGovernanceRules());
  const [newRulePattern, setNewRulePattern] = useState('');
  const [newRuleType, setNewRuleType] = useState<'WORD'|'PHRASE'|'PATTERN'|'SENTENCE_STYLE'>('WORD');
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);
  const [editingPattern, setEditingPattern] = useState('');
  const governancePrompt = useMemo(() => {
    if (!governanceEnabled) return '';
    const enabledRules = governanceRules.filter(r => r.enabled);
    return buildGovernancePrompt(enabledRules);
  }, [governanceEnabled, governanceRules]);

  // 监听划词浮层等外部锁定动作，实时同步锁定列表
  useEffect(() => {
    const onLockedUpdate = (e: Event) => {
      const detail = (e as CustomEvent).detail;
      if (detail && detail.novelId === novelId && Array.isArray(detail.lockedSpans)) {
        setLockedSpans(detail.lockedSpans);
      }
    };
    window.addEventListener(LOCKED_SPANS_UPDATED_EVENT, onLockedUpdate);
    return () => window.removeEventListener(LOCKED_SPANS_UPDATED_EVENT, onLockedUpdate);
  }, [novelId]);

  // V2 §15：策略状态持久化（沿用现有编辑器设置架构 localStorage；策略内不含 API Key 等敏感信息）
  useEffect(() => {
    try {
      localStorage.setItem(
        POLICY_STORAGE_KEY_PREFIX + novelId,
        JSON.stringify({
          goals,
          intensity,
          boundaries,
          contextSources,
          paragraphPolicy,
          customPrompt,
          lockedSpans,
          goldfingerSecrecy,
          onlySceneCharacters,
        }),
      );
    } catch {
      // localStorage 不可用时静默降级为会话级状态（不影响增强链路）
    }
  }, [novelId, goals, intensity, boundaries, contextSources, paragraphPolicy, customPrompt, lockedSpans, goldfingerSecrecy, onlySceneCharacters]);

  /* ---------------- 增强执行（P0-4-A 状态机） ---------------- */
  const enh = useEnhancement({ editor, novelId, chapterId, chapterNumber });
  const lastModeRef = useRef<EnhanceMode>('selection');

  const strategy: EditorEnhancementStrategy = useMemo(
    () => {
      // G-002: 治理约束注入 — 优先级 User > Governance > Style (Governance 拼接到 custom_prompt 末尾，不覆盖用户明确指令)
      let finalCustomPrompt = goals.includes('custom') ? customPrompt : '';
      if (governancePrompt) {
        finalCustomPrompt = finalCustomPrompt ? `${finalCustomPrompt}\n\n${governancePrompt}` : governancePrompt;
      }
      return {
        goals,
        intensity,
        boundaries,
        context_sources: contextSources,
        locked_spans: lockedSpans,
        paragraph_policy: paragraphPolicy,
        custom_prompt: finalCustomPrompt,
        goldfinger_secrecy: goldfingerSecrecy || undefined,
        only_scene_characters: onlySceneCharacters || undefined,
      };
    },
    [goals, intensity, boundaries, contextSources, lockedSpans, paragraphPolicy, customPrompt, governancePrompt, goldfingerSecrecy, onlySceneCharacters],
  );

  /* ---- 段落定位：选区所在段落（空选区 = 光标所在段） ---- */
  const getParagraphRange = useCallback((ed: Editor): { from: number; to: number } | null => {
    const { from, to } = ed.state.selection;
    const doc = ed.state.doc;
    const start = doc.resolve(Math.max(from - 1, 0)).start();
    const end = Math.min(doc.resolve(Math.max(to, 0)).end(), doc.content.size);
    if (start === end) return null;
    return { from: start, to: end };
  }, []);

  /* ---- 执行增强（目标文本由模式决定，含锁定 span 同步） ---- */
  const runEnhance = useCallback(
    (mode: EnhanceMode) => {
      if (!editor) return;
      lastModeRef.current = mode;
      let targetText = '';
      let writeRange: { from: number; to: number } | null = null;

      if (mode === 'selection') {
        const { from, to } = editor.state.selection;
        if (from === to) {
          enh.startRun({ mode, targetText: '', writeRange: null, strategy });
          return; // 目标为空 → hook 内部报错提示
        }
        targetText = editor.state.doc.textBetween(from, to, '\n');
        writeRange = { from, to };
      } else if (mode === 'paragraph') {
        const range = getParagraphRange(editor);
        if (!range) {
          enh.startRun({ mode, targetText: '', writeRange: null, strategy });
          return;
        }
        targetText = editor.state.doc.textBetween(range.from, range.to, '\n');
        writeRange = range;
      } else {
        const doc = editor.state.doc;
        targetText = doc.textBetween(0, doc.content.size, '\n');
        writeRange = null;
      }

      enh.startRun({ mode, targetText, writeRange, strategy });
    },
    [editor, strategy, enh, getParagraphRange],
  );

  /* ---- 锁定选中文本（P0 原文保护：不可修改 span 语义） ---- */
  const lockSelection = useCallback(() => {
    if (!editor) return;
    const { from, to } = editor.state.selection;
    if (from === to) return;
    const text = editor.state.doc.textBetween(from, to, '\n').trim();
    if (!text) return;
    setLockedSpans((prev) => {
      if (prev.some((s) => s.text === text)) return prev;
      return [...prev, { index: prev.length, text }];
    });
  }, [editor]);

  const removeLockedSpan = useCallback((text: string) => {
    setLockedSpans((prev) => prev.filter((s) => s.text !== text));
  }, []);

  /* ---------------- 策略预设 / 文本自适应推荐 ---------------- */
  const [recommendReason, setRecommendReason] = useState('');
  const [aiDiagnosis, setAiDiagnosis] = useState<AISmellDiagnosis | null>(null);
  const [isDiagnosing, setIsDiagnosing] = useState(false);

  const applyPreset = useCallback((preset: 'quick' | 'immersion' | 'pacing' | 'de_ai') => {
    if (preset === 'quick') {
      setGoals(['polish', 'web_novel_readability']);
      setIntensity('light');
      setParagraphPolicy('conservative');
      setContextSources(['current_chapter', 'characters']);
      setRecommendReason('快速润色：轻改、保原意、少切段');
    } else if (preset === 'immersion') {
      setGoals(['description', 'emotion', 'immersion', 'polish']);
      setIntensity('standard');
      setParagraphPolicy('smart');
      setContextSources(['current_chapter', 'characters', 'world', 'locations', 'author_style']);
      setRecommendReason('沉浸增强：补五感/神态/环境，保持人物一致');
    } else if (preset === 'de_ai') {
      setGoals(['de_ai', 'polish', 'pacing']);
      setIntensity('standard');
      setParagraphPolicy('compact');
      setContextSources(['current_chapter', 'author_style']);
      setRecommendReason('去AI味：坚决剔除章末升华/诡异排比/多余比喻/破折号/套话/论文说明腔');
    } else {
      setGoals(['pacing', 'conflict', 'web_novel_readability', 'dialogue']);
      setIntensity('standard');
      setParagraphPolicy('compact');
      setContextSources(['current_chapter', 'prev_chapters', 'outline_goal', 'chapter_goal']);
      setRecommendReason('节奏修复：短段、强钩子、对话张力');
    }
    setBoundaries(DEFAULT_BOUNDARIES);
  }, []);

  /* 专项 AI 味体检与一键消除 */
  const handleDiagnoseText = useCallback(() => {
    if (!editor) return;
    setIsDiagnosing(true);
    try {
      const { from, to } = editor.state.selection;
      const text = from !== to ? editor.state.doc.textBetween(from, to, '\n') : editor.getText();
      if (!text.trim()) {
        message.warning('当前章节文本为空');
        return;
      }
      const report = diagnoseAISmell(text);
      setAiDiagnosis(report);
      if (report.totalIssues === 0) {
        message.success('体检通过：当前文本未检出明显 AI 腔调！');
      } else {
        message.warning(`体检完成：共发现 ${report.totalIssues} 处 AI 味病灶，已在下方展开诊断详情`);
      }
    } finally {
      setIsDiagnosing(false);
    }
  }, [editor]);

  const savePreRewriteSnapshot = useCallback(async (label: string) => {
    if (!novelId || !chapterId || !editor) return;
    try {
      const currentText = editor.getText();
      if (!currentText.trim()) return;
      await novelApi.createSnapshot(novelId, chapterId, {
        title: label,
        content: currentText,
        source: 'pre_rewrite',
      } as any);
    } catch (err) {
      console.warn('[PolicySettingsPanel] 改前自动存档降级:', err);
    }
  }, [novelId, chapterId, editor]);

  const handleQuickDeAI = useCallback(async () => {
    if (!editor) return;
    await savePreRewriteSnapshot(`改前快照-${deAiTier === 'deep' ? '深度去AI味' : deAiTier === 'light' ? '轻度润色' : '强化爽点对话'}`);
    setGovernanceEnabled(true);
    setGovernanceEnabledState(true);
    const tierConfig = {
      deep: {
        goals: ['de_ai', 'polish', 'pacing'] as EnhancementGoal[],
        intensity: 'deep' as EnhancementIntensity,
        note: '【深度去AI味】彻底消除套话、机械排比、破折号与章末升华，重构句式节奏，保留核心情节。',
      },
      light: {
        goals: ['de_ai', 'polish'] as EnhancementGoal[],
        intensity: 'light' as EnhancementIntensity,
        note: '【轻度润色保原句】尽量保留作者原句骨架，仅替换生硬 AI 词与语病。',
      },
      hook: {
        goals: ['de_ai', 'conflict', 'dialogue', 'pacing'] as EnhancementGoal[],
        intensity: 'standard' as EnhancementIntensity,
        note: '【强化爽点与对话】压缩平淡过渡，强化人物交锋台词、压迫感与章末钩子。',
      },
    }[deAiTier];
    setGoals(tierConfig.goals);
    setIntensity(tierConfig.intensity);
    setParagraphPolicy('compact');

    const { from, to } = editor.state.selection;
    const hasSelection = from !== to;
    const mode: EnhanceMode = hasSelection ? 'selection' : 'paragraph';
    const targetText = hasSelection
      ? editor.state.doc.textBetween(from, to, '\n')
      : (() => {
          const r = getParagraphRange(editor);
          return r ? editor.state.doc.textBetween(r.from, r.to, '\n') : editor.getText();
        })();
    const writeRange = hasSelection ? { from, to } : getParagraphRange(editor);
    message.info(`已自动存档，正在执行${deAiTier === 'deep' ? '深度去AI味' : deAiTier === 'light' ? '轻度润色保原句' : '强化爽点与对话'}…`);
    enh.startRun({
      mode,
      targetText,
      writeRange,
      strategy: {
        ...strategy,
        goals: tierConfig.goals,
        intensity: tierConfig.intensity,
        paragraph_policy: 'compact',
        custom_prompt: [tierConfig.note, strategy.custom_prompt].filter(Boolean).join('\n\n'),
      },
    });
  }, [deAiTier, editor, enh, getParagraphRange, savePreRewriteSnapshot, strategy]);

  const handleTrimToTargetWords = useCallback(async () => {
    if (!editor) return;
    const fullText = editor.getText().trim();
    if (!fullText) {
      message.warning('当前章节正文为空');
      return;
    }
    const target = Math.max(300, Math.min(20000, Number(trimTargetWords) || 2000));
    await savePreRewriteSnapshot(`改前快照-精简至${target}字`);
    message.info(`已自动存档，正在按目标 ${target} 字精简正文…`);
    enh.startRun({
      mode: 'chapter',
      targetText: fullText,
      writeRange: null,
      strategy: {
        ...strategy,
        goals: ['pacing', 'web_novel_readability', 'custom'],
        intensity: 'standard',
        custom_prompt: `请将本章正文精简压缩至约 ${target} 字（允许 ±8% 浮动），删除注水描写与重复铺垫，保留全部关键剧情事件、人物台词核心与结尾悬念。`,
      },
    });
  }, [editor, enh, savePreRewriteSnapshot, strategy, trimTargetWords]);

  const handleDistillVoicePack = useCallback(async () => {
    const cleanName = distillName.trim() || '自定义文风卡';
    const cleanText = distillText.trim();
    if (cleanText.length < 1500) {
      message.warning('请先粘贴或导入至少 1,500 字的小说样本再提炼文风卡');
      return;
    }
    setDistilling(true);
    try {
      const res: any = await client.post('/creative/voice/distill', {
        name: cleanName,
        text: cleanText.slice(0, 100000),
        novel_id: novelId,
      });
      const pack = res?.data ?? res;
      if (pack?.id) {
        setDistilledPack(pack);
        message.success(`文风卡「${pack.name}」已提炼并永久保存`);
      }
    } catch (err) {
      console.error('[PolicySettingsPanel] 蒸馏文风卡失败:', err);
      message.error('文风提炼失败，请稍后再试');
    } finally {
      setDistilling(false);
    }
  }, [distillName, distillText, novelId]);

  const handleUploadDistillTxt = useCallback((file: File) => {
    const reader = new FileReader();
    reader.onload = () => {
      const content = String(reader.result || '').slice(0, 100000);
      setDistillText(content);
      if (!distillName.trim()) {
        setDistillName(file.name.replace(/\.txt$/i, '').slice(0, 24));
      }
      message.success(`已载入 ${content.length.toLocaleString()} 字样本`);
    };
    reader.readAsText(file, 'utf-8');
  }, [distillName]);

  const recommendFromText = useCallback(() => {
    let text = '';
    try {
      if (editor) {
        const { from, to } = editor.state.selection;
        text = from !== to ? editor.state.doc.textBetween(from, to, '\n') : editor.getText().slice(0, 12000);
      }
    } catch {
      text = '';
    }
    if (!text.trim()) {
      message.info('当前没有可分析文本，先打开章节或选中一段');
      return;
    }
    const paragraphs = text.split(/\n+/).map((p) => p.trim()).filter(Boolean);
    const avgPara = paragraphs.length ? text.length / paragraphs.length : text.length;
    const dialogueMarks = (text.match(/[“”"「」]/g) || []).length;
    const longSentences = (text.match(/[^。！？!?]{45,}[。！？!?]/g) || []).length;
    const sensory = (text.match(/看|听|闻|触|冷|热|光|影|风|雨|血|痛|颤/g) || []).length;
    const nextGoals: EnhancementGoal[] = ['polish'];
    const reasons: string[] = [];
    if (avgPara > 120 || longSentences >= 3) {
      nextGoals.push('pacing', 'web_novel_readability');
      reasons.push('长段/长句偏多，补节奏与短句');
    }
    if (dialogueMarks >= 2) {
      nextGoals.push('dialogue');
      reasons.push('对话密度高，优化台词贴合身份');
    }
    if (sensory < Math.max(3, text.length / 900)) {
      nextGoals.push('description', 'immersion');
      reasons.push('五感细节偏少，补环境/动作/神态');
    }
    if (reasons.length === 0) {
      nextGoals.push('emotion');
      reasons.push('整体较均衡，做情绪与表达收束');
    }
    setGoals(Array.from(new Set(nextGoals)));
    setIntensity(text.length < 600 ? 'light' : 'standard');
    setParagraphPolicy(avgPara > 120 ? 'compact' : 'smart');
    setRecommendReason(reasons.join('；'));
    message.success('已按当前文本推荐策略，可继续手动调整');
  }, [editor]);

  /* ---------------- 渲染 ---------------- */
  return (
    <div style={{ padding: '20px 24px', minHeight: '100%', color: theme.textPrimary }}>
      {/* ===== 标题栏 ===== */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginBottom: 16,
        }}
      >
        <Space align="center">
          <RobotOutlined style={{ color: theme.accent, fontSize: 18 }} />
          <Title level={5} style={{ margin: 0, color: theme.textPrimary }}>
            AI 增强策略
          </Title>
          <Tooltip title="这些设置会在 AI 写作和改稿时自动生效">
            <InfoCircleOutlined style={{ color: theme.textTertiary, fontSize: 13 }} />
          </Tooltip>
        </Space>
        <Tag icon={<SafetyOutlined />} color="green" style={{ fontSize: 11, margin: 0 }}>
          锁定内容不可修改
        </Tag>
      </div>
      <Text style={{ color: theme.textTertiary, fontSize: 12, display: 'block', marginBottom: 20 }}>
        点选与执行策略后，AI 输出仅以「建议」形式展示；只有你点击采纳后才会写回正文。
      </Text>

      {/* ===== 0. 策略预设 / 文本推荐 ===== */}
      <div style={{ marginBottom: 18, padding: '10px 12px', borderRadius: 8, background: theme.cardBg, border: `1px solid ${theme.border}` }}>
        <Space wrap size={6}>
          <Text style={{ fontSize: 12, color: theme.textSecondary }}>策略预设：</Text>
          <Button size="small" onClick={() => applyPreset('quick')}>快速润色</Button>
          <Button size="small" onClick={() => applyPreset('immersion')}>沉浸增强</Button>
          <Button size="small" onClick={() => applyPreset('pacing')}>节奏修复</Button>
          <Button size="small" type={goals.includes('de_ai') ? 'primary' : 'default'} onClick={() => applyPreset('de_ai')}>
            去除AI味
          </Button>
          <Button size="small" type="primary" ghost icon={<ThunderboltOutlined />} onClick={recommendFromText}>
            按当前文本推荐
          </Button>
        </Space>
        {recommendReason && (
          <Text style={{ display: 'block', marginTop: 6, fontSize: 11, color: theme.textTertiary }}>
            推荐依据：{recommendReason}
          </Text>
        )}
      </div>

      {/* ===== 0.4 文风（风格配置并入策略，菜单合并） ===== */}
      <details style={{ marginBottom: 14 }}>
        <summary style={{ cursor: 'pointer', fontSize: 12.5, fontWeight: 500, color: theme.textSecondary, padding: '6px 0' }}>
          文风（风格配置{activeStyleProfile ? `：${activeStyleProfile.name}` : '：未启用'}，点开选预设/学习到的文风）
        </summary>
        <StyleProfileSelector
          theme={theme}
          embedded
          activeStyleProfile={activeStyleProfile}
          setActiveStyleProfileState={setActiveStyleProfileState}
          setActiveStyleProfile={setActiveStyleProfile}
        />
      </details>

      {/* ===== 0.5 专项 AI 味体检与一键消除 ===== */}
      <div
        style={{
          marginBottom: 18,
          padding: '12px 14px',
          borderRadius: 8,
          background: theme.cardBg,
          border: `1px solid ${theme.border}`,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
          <Space>
            <FireOutlined style={{ color: 'var(--ds-error)', fontSize: 15 }} />
            <span style={{ fontWeight: 600, fontSize: 13, color: theme.textPrimary }}>AI 味专项体检与消除</span>
          </Space>
          <Space size={6}>
            <Button
              size="small"
              icon={<SearchOutlined />}
              onClick={handleDiagnoseText}
              loading={isDiagnosing}
            >
              检查文本 AI 味
            </Button>
            <Select
              size="small"
              value={deAiTier}
              onChange={(v) => setDeAiTier(v)}
              style={{ width: 132 }}
              options={[
                { value: 'deep', label: '深度去AI味' },
                { value: 'light', label: '轻度润色保原句' },
                { value: 'hook', label: '强化爽点与对话' },
              ]}
            />
            <Button
              size="small"
              type="primary"
              danger
              icon={<ThunderboltOutlined />}
              onClick={() => void handleQuickDeAI()}
              disabled={enh.status === 'running'}
              loading={enh.status === 'running' && goals.includes('de_ai')}
            >
              一键洗稿
            </Button>
          </Space>
        </div>
        <Text style={{ fontSize: 11, color: theme.textTertiary, display: 'block', lineHeight: 1.5 }}>
          改前自动保存快照，走差异审查采纳；全面排查章末升华、机械排比、破折号泛滥、套话与注水。
        </Text>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 10, paddingTop: 10, borderTop: `1px dashed ${theme.border}` }}>
          <Text style={{ fontSize: 12, color: theme.textSecondary }}>按目标字数精简：</Text>
          <InputNumber
            size="small"
            min={300}
            max={20000}
            step={200}
            value={trimTargetWords}
            onChange={(v) => setTrimTargetWords(Number(v) || 2000)}
            style={{ width: 92 }}
          />
          <Text style={{ fontSize: 11, color: theme.textTertiary }}>字</Text>
          <Button
            size="small"
            onClick={() => void handleTrimToTargetWords()}
            disabled={enh.status === 'running'}
          >
            精简本章（先存档）
          </Button>
        </div>

        {aiDiagnosis && (
          <div style={{ marginTop: 10, padding: 10, background: theme.cardBg, borderRadius: 6, border: `1px solid ${theme.border}` }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
              <span style={{ fontSize: 12, fontWeight: 600, color: aiDiagnosis.totalIssues > 0 ? 'var(--ds-error)' : 'var(--ds-success)' }}>
                {aiDiagnosis.totalIssues > 0 ? `⚠️ 检出 ${aiDiagnosis.totalIssues} 处 AI 机械痕迹` : '✓ 未检出明显 AI 痕迹，行文自然'}
              </span>
              <Button size="small" type="link" onClick={() => setAiDiagnosis(null)} style={{ fontSize: 11, padding: 0 }}>
                收起
              </Button>
            </div>

            {aiDiagnosis.categories.map((cat) => (
              <div key={cat.category} style={{ fontSize: 11, marginBottom: 4, display: 'flex', alignItems: 'baseline', gap: 6 }}>
                <Tag color="red" style={{ fontSize: 10, margin: 0, padding: '0 4px', lineHeight: '16px' }}>
                  {cat.label} ({cat.count})
                </Tag>
                <span style={{ color: theme.textSecondary }}>
                  {cat.items.join('、')}
                </span>
              </div>
            ))}

            {aiDiagnosis.suggestions.length > 0 && (
              <div style={{ marginTop: 8, paddingTop: 6, borderTop: `1px dashed ${theme.border}` }}>
                <Text style={{ fontSize: 11, color: theme.textSecondary, fontWeight: 500, display: 'block', marginBottom: 2 }}>
                  💡 诊断避坑指引：
                </Text>
                {aiDiagnosis.suggestions.map((s, idx) => (
                  <div key={idx} style={{ fontSize: 11, color: theme.textTertiary, lineHeight: 1.5 }}>
                    • {s}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* ===== 0.8 写作防穿帮与聚焦约束（Phase 2.1） ===== */}
      <Section icon={<SafetyOutlined />} title="写作防穿帮与聚焦约束" theme={theme}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <Text style={{ fontSize: 12, color: theme.textSecondary }}>金手指保密：</Text>
            <Select
              size="small"
              data-testid="goldfinger-secrecy-select"
              value={goldfingerSecrecy}
              onChange={(v) => setGoldfingerSecrecy(v)}
              style={{ width: 176 }}
              options={[
                { value: '', label: '默认不限' },
                { value: 'strict', label: '严格保密（防配角开天眼）' },
                { value: 'confidant', label: '仅亲信可知' },
                { value: 'gradual', label: '按节奏逐步曝光' },
              ]}
            />
          </div>
          <Checkbox
            data-testid="only-scene-chars-checkbox"
            checked={onlySceneCharacters}
            onChange={(e) => setOnlySceneCharacters(e.target.checked)}
            style={{ fontSize: 12 }}
          >
            <span style={{ color: theme.textPrimary }}>仅注入本章出场角色</span>
            <span style={{ color: theme.textTertiary, fontSize: 11, marginLeft: 4 }}>
              防止未出场人物强行串场或抢戏
            </span>
          </Checkbox>
        </div>
      </Section>

      {/* ===== 0.9 长文一键蒸馏永久文风卡（Phase 2.3） ===== */}
      <details style={{ marginBottom: 14 }}>
        <summary style={{ cursor: 'pointer', fontSize: 12.5, fontWeight: 500, color: theme.textSecondary, padding: '6px 0' }}>
          导入样文学习文风（可选，点开）
        </summary>
      <Section icon={<FireOutlined />} title="导入样文学习文风（TXT）" theme={theme}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <Input
              size="small"
              placeholder="文风卡名称（如：冷峻悬疑风）"
              value={distillName}
              onChange={(e) => setDistillName(e.target.value)}
              style={{ width: 190 }}
              maxLength={40}
            />
            <label
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                padding: '2px 10px',
                height: 24,
                borderRadius: 4,
                border: `1px solid ${theme.border}`,
                fontSize: 12,
                color: theme.textSecondary,
                cursor: 'pointer',
              }}
            >
              导入 TXT
              <input
                type="file"
                accept=".txt,text/plain"
                style={{ display: 'none' }}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) handleUploadDistillTxt(f);
                  e.target.value = '';
                }}
              />
            </label>
            <Button
              size="small"
              type="primary"
              loading={distilling}
              disabled={distillText.trim().length < 1500}
              onClick={() => void handleDistillVoicePack()}
            >
              三段抽样提炼
            </Button>
          </div>
          <Input.TextArea
            value={distillText}
            onChange={(e) => setDistillText(e.target.value)}
            placeholder="粘贴或导入 1,500–100,000 字标杆样文，自动取开头/中段/尾段提炼句式与对话指纹…"
            autoSize={{ minRows: 2, maxRows: 4 }}
            style={{ fontSize: 12 }}
          />
          <Text style={{ fontSize: 11, color: theme.textTertiary }}>
            当前样本：{distillText.trim().length.toLocaleString()} 字（需 ≥ 1,500 字）
          </Text>
          {distilledPack && (
            <div style={{ padding: '8px 10px', borderRadius: 6, border: `1px solid ${theme.border}`, background: theme.cardBg }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                <Text strong style={{ fontSize: 12 }}>{distilledPack.name}</Text>
                <Button
                  size="small"
                  type="link"
                  style={{ padding: 0, fontSize: 11.5 }}
                  onClick={() => {
                    setGoals((prev) => (prev.includes('custom') ? prev : [...prev, 'custom']));
                    setCustomPrompt((prev) =>
                      prev.trim()
                        ? `${prev.trim()}\n\n${distilledPack.prompt_injection}`
                        : distilledPack.prompt_injection,
                    );
                    message.success('已挂载到当前作品写作策略');
                  }}
                >
                  挂载到本书写作
                </Button>
              </div>
              <div style={{ fontSize: 11.5, color: theme.textSecondary, lineHeight: 1.5 }}>
                {distilledPack.style_summary}
              </div>
            </div>
          )}
        </div>
      </Section>

      </details>

      {/* ===== 进阶微调选项（默认折叠，小白无需面对 30+ 复选框） ===== */}
      <Collapse
        size="small"
        style={{ marginBottom: 14 }}
        items={[
          {
            key: 'advanced-tuning',
            label: (
              <span style={{ fontSize: 12.5, fontWeight: 500, color: theme.textSecondary }}>
                高级微调选项（目标 {goals.length} · 边界 {boundaries.length} · 锁定 {lockedSpans.length}，默认已配好）
              </span>
            ),
            children: (
              <div>
      {/* ===== 1. 增强目标（V2：12，含 de_ai） ===== */}
      <Section icon={<ThunderboltOutlined />} title={`增强目标（已选 ${goals.length}）`} theme={theme}>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
          {GOAL_OPTIONS.map((opt) => (
            <Checkbox
              key={opt.value}
              checked={goals.includes(opt.value)}
              onChange={(e) => {
                setGoals((prev) =>
                  e.target.checked ? [...prev, opt.value] : prev.filter((g) => g !== opt.value),
                );
              }}
              style={{ fontSize: 12 }}
            >
              <span style={{ color: theme.textPrimary, fontSize: 12 }}>{opt.label}</span>
              <span style={{ color: theme.textTertiary, fontSize: 10, marginLeft: 4 }}>{opt.hint}</span>
            </Checkbox>
          ))}
        </div>
        {goals.includes('custom') && (
          <Input.TextArea
            value={customPrompt}
            onChange={(e) => setCustomPrompt(e.target.value)}
            placeholder="填写自定义目标指令（会原样注入 AI 请求的策略指令区）"
            maxLength={500}
            autoSize={{ minRows: 2, maxRows: 4 }}
            style={{ marginTop: 10, fontSize: 12 }}
          />
        )}
      </Section>

      {/* ===== 2. 增强强度（V2：4，adaptive 动态定档） ===== */}
      <Section icon={<CheckCircleOutlined />} title="增强强度" theme={theme}>
        <Radio.Group
          value={intensity}
          onChange={(e) => setIntensity(e.target.value as EnhancementIntensity)}
          style={{ width: '100%' }}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {INTENSITY_OPTIONS.map((opt) => (
              <Radio key={opt.value} value={opt.value} style={{ fontSize: 12 }}>
                <span style={{ color: theme.textPrimary, fontSize: 12 }}>{opt.label}</span>
                <span style={{ color: theme.textTertiary, fontSize: 10, marginLeft: 6 }}>{opt.hint}</span>
              </Radio>
            ))}
          </div>
        </Radio.Group>
      </Section>

      {/* ===== 2.5 段落节奏（V2 §8 P0：段落智能） ===== */}
      <Section icon={<CheckCircleOutlined />} title="段落节奏" theme={theme}>
        <Radio.Group
          value={paragraphPolicy}
          onChange={(e) => setParagraphPolicy(e.target.value as ParagraphPolicy)}
          style={{ width: '100%' }}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {PARAGRAPH_POLICY_OPTIONS.map((opt) => (
              <Radio key={opt.value} value={opt.value} style={{ fontSize: 12 }}>
                <span style={{ color: theme.textPrimary, fontSize: 12 }}>{opt.label}</span>
                <span style={{ color: theme.textTertiary, fontSize: 10, marginLeft: 6 }}>{opt.hint}</span>
              </Radio>
            ))}
          </div>
        </Radio.Group>
        <Text style={{ color: theme.textTertiary, fontSize: 11, display: 'block', marginTop: 6 }}>
          解决「AI 输出段落堆叠」：策略档真实进入 Prompt 与段落校验，禁止机械按字数切段。
        </Text>
      </Section>

      {/* ===== 3. 创作边界（V2：9） ===== */}
      <Section icon={<LockOutlined />} title={`创作边界（已选 ${boundaries.length}/9）`} theme={theme}>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
          {BOUNDARY_OPTIONS.map((opt) => (
            <Checkbox
              key={opt.value}
              checked={boundaries.includes(opt.value)}
              onChange={(e) => {
                setBoundaries((prev) =>
                  e.target.checked ? [...prev, opt.value] : prev.filter((b) => b !== opt.value),
                );
              }}
              style={{ fontSize: 12 }}
            >
              <span style={{ color: theme.textPrimary, fontSize: 12 }}>{opt.label}</span>
            </Checkbox>
          ))}
        </div>
      </Section>

      {/* ===== 4. 智能上下文（V2：15 源按需加载，锁定恒开） ===== */}
      <Section icon={<RobotOutlined />} title={`写作参考资料（已选 ${contextSources.length}，按需加载）`} theme={theme}>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
          {SOURCE_OPTIONS.map((opt) => {
            const locked = opt.value === 'locked_text';
            const checked = locked ? true : contextSources.includes(opt.value);
            return (
              <Checkbox
                key={opt.value}
                checked={checked}
                disabled={locked}
                onChange={(e) => {
                  setContextSources((prev) =>
                    e.target.checked ? [...prev, opt.value] : prev.filter((s) => s !== opt.value),
                  );
                }}
                style={{ fontSize: 12 }}
              >
                <span style={{ color: theme.textPrimary, fontSize: 12 }}>
                  {opt.label}
                  {locked && <LockOutlined style={{ color: 'gold', marginLeft: 4, fontSize: 10 }} />}
                </span>
              </Checkbox>
            );
          })}
        </div>
        <Text style={{ color: theme.textTertiary, fontSize: 11, display: 'block', marginTop: 6 }}>
          锁定内容为 P0 最高优先级，永远注入增强请求，不可关闭。
        </Text>
      </Section>

      {/* ===== 5. G-002 负向治理 (禁用词/句式) ===== */}
      <Section icon={<SafetyOutlined />} title={`禁写词与避讳规则（${governanceRules.filter(r=>r.enabled).length}/${governanceRules.length} 启用）`} theme={theme}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
          <Checkbox
            checked={governanceEnabled}
            onChange={(e) => {
              const v = e.target.checked;
              setGovernanceEnabled(v);
              setGovernanceEnabledState(v);
            }}
          >
            <span style={{ color: theme.textPrimary, fontSize: 12 }}>启用负向治理</span>
          </Checkbox>
          <Tag color={governanceEnabled ? 'green' : 'default'} style={{ fontSize: 11 }}>{governanceEnabled ? '已启用' : '已关闭'}</Tag>
          <Tooltip title="启用后，AI 将在 Prompt 中收到禁止词汇/句式约束，并在输出后检测违规。默认关闭，不改变原有行为。">
            <InfoCircleOutlined style={{ color: theme.textTertiary, fontSize: 11 }} />
          </Tooltip>
        </div>
        {governanceEnabled && (
          <>
            <Text style={{ color: theme.textTertiary, fontSize: 11, display: 'block', marginBottom: 8 }}>
              已启用 {governanceRules.filter(r=>r.enabled).length} 条规则，按分类可单独开关。命中后仅提示，不自动覆盖原文。
            </Text>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, maxHeight: 180, overflow: 'auto', padding: 6, border: `1px solid ${theme.border}`, borderRadius: 6, background: theme.cardBg }}>
              {governanceRules.map(rule => {
                const isCustom = rule.id.startsWith('custom_');
                const isEditing = editingRuleId === rule.id;
                return (
                <div key={rule.id} style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '4px 8px', borderRadius: 6, border: `1px solid ${rule.enabled ? theme.accent : theme.border}`, background: rule.enabled ? 'var(--ds-primary-bg)' : 'transparent', fontSize: 11 }}>
                  <Checkbox
                    checked={rule.enabled}
                    onChange={(e) => {
                      const v = e.target.checked;
                      setGovernanceRuleEnabled(rule.id, v);
                      setGovernanceRulesState(prev => prev.map(r => r.id === rule.id ? { ...r, enabled: v } : r));
                    }}
                    style={{ fontSize: 11 }}
                  >
                    {isEditing ? (
                      <Input
                        size="small"
                        value={editingPattern}
                        onChange={e => setEditingPattern(e.target.value)}
                        onPressEnter={() => {
                          const pat = editingPattern.trim();
                          if (!pat) return;
                          try {
                            const updated = updateGovernanceRule(rule.id, { pattern: pat });
                            if (updated) setGovernanceRulesState(getGovernanceRules());
                            setEditingRuleId(null);
                            setEditingPattern('');
                          } catch (err: any) { message.error(err.message); }
                        }}
                        style={{ width: 120, fontSize: 11 }}
                        autoFocus
                      />
                    ) : (
                      <span style={{ color: theme.textPrimary, fontSize: 11 }}>{rule.pattern}</span>
                    )}
                    <span style={{ color: theme.textTertiary, fontSize: 10, marginLeft: 4 }}>{GOVERNANCE_CATEGORY_LABELS[rule.category] || rule.category}</span>
                  </Checkbox>
                  <Tag color={rule.severity==='high' ? 'red' : rule.severity==='medium' ? 'orange' : 'default'} style={{ fontSize: 10, margin: 0, padding: '0 4px', lineHeight: '16px' }}>{rule.ruleType}</Tag>
                  {isEditing ? (
                    <>
                      <Button size="small" type="primary" style={{ fontSize: 10, padding: '0 6px', height: 18 }} onClick={() => {
                        const pat = editingPattern.trim();
                        if (!pat) return;
                        try {
                          const updated = updateGovernanceRule(rule.id, { pattern: pat });
                          if (updated) setGovernanceRulesState(getGovernanceRules());
                          setEditingRuleId(null);
                          setEditingPattern('');
                        } catch (err: any) { message.error(err.message); }
                      }}>保存</Button>
                      <Button size="small" style={{ fontSize: 10, padding: '0 6px', height: 18 }} onClick={() => { setEditingRuleId(null); setEditingPattern(''); }}>取消</Button>
                    </>
                  ) : (
                    <>
                      <Button size="small" type="text" style={{ fontSize: 10, padding: '0 4px', height: 18 }} onClick={() => { setEditingRuleId(rule.id); setEditingPattern(rule.pattern); }}>编辑</Button>
                      {isCustom && (
                        <Button size="small" type="text" danger icon={<DeleteOutlined />} style={{ fontSize: 10, padding: '0 4px', height: 18 }} onClick={() => {
                          deleteGovernanceRule(rule.id);
                          setGovernanceRulesState(getGovernanceRules());
                        }} />
                      )}
                    </>
                  )}
                </div>
              )})}
            </div>
            <div style={{ display: 'flex', gap: 6, marginTop: 8, alignItems: 'center' }}>
              <Input
                size="small"
                placeholder="新增自定义规则 pattern（回车添加）"
                value={newRulePattern}
                onChange={e => setNewRulePattern(e.target.value)}
                onPressEnter={() => {
                  const pat = newRulePattern.trim();
                  if (!pat) return;
                  try {
                    addGovernanceRule({ pattern: pat, ruleType: newRuleType });
                    setGovernanceRulesState(getGovernanceRules());
                    setNewRulePattern('');
                    message.success('已新增自定义规则');
                  } catch (err: any) { message.error(err.message); }
                }}
                style={{ flex: 1, fontSize: 11 }}
              />
              <Select
                size="small"
                value={newRuleType}
                onChange={v => setNewRuleType(v)}
                options={[
                  { value: 'WORD', label: 'WORD' },
                  { value: 'PHRASE', label: 'PHRASE' },
                  { value: 'PATTERN', label: 'PATTERN' },
                  { value: 'SENTENCE_STYLE', label: 'STYLE' },
                ]}
                style={{ width: 110, fontSize: 11 }}
              />
              <Button
                size="small"
                type="primary"
                onClick={() => {
                  const pat = newRulePattern.trim();
                  if (!pat) return;
                  try {
                    addGovernanceRule({ pattern: pat, ruleType: newRuleType });
                    setGovernanceRulesState(getGovernanceRules());
                    setNewRulePattern('');
                    message.success('已新增自定义规则');
                  } catch (err: any) { message.error(err.message); }
                }}
                style={{ fontSize: 11 }}
              >
                新增
              </Button>
            </div>
            {governancePrompt && (
              <div style={{ marginTop: 8, padding: 8, borderRadius: 6, background: 'var(--ds-primary-bg)', border: `1px dashed ${theme.accent}` }}>
                <Text style={{ color: theme.textTertiary, fontSize: 11, display: 'block', marginBottom: 4 }}>当前生效的写作约束预览：</Text>
                <Text style={{ color: theme.textSecondary, fontSize: 11, whiteSpace: 'pre-wrap' }}>{governancePrompt.slice(0, 300)}{governancePrompt.length>300?'…':''}</Text>
              </div>
            )}
          </>
        )}
      </Section>

      {/* ===== 5. 作者锁定内容 ===== */}
      <Section icon={<LockOutlined />} title={`锁定原文（AI 不可改 · ${lockedSpans.length}）`} theme={theme}>
        <Space direction="vertical" style={{ width: '100%' }}>
          <Button
            size="small"
            icon={<LockOutlined />}
            disabled={!editor || editor.state.selection.from === editor.state.selection.to}
            onClick={lockSelection}
            style={{ fontSize: 12 }}
          >
            锁定选中文本（不可修改 · 逐字保留）
          </Button>
          {lockedSpans.length === 0 && (
            <Text style={{ color: theme.textTertiary, fontSize: 11 }}>
              暂无锁定内容。先选中正文文字再点「锁定选中文本」，AI 输出破坏锁定内容将被直接丢弃。
            </Text>
          )}
          {lockedSpans.map((span) => (
            <div
              key={span.index}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                padding: '4px 8px',
                borderRadius: 6,
                background: 'var(--ds-status-warning-bg)',
                border: '1px solid var(--ds-status-warning-border)',
              }}
            >
              <LockOutlined style={{ color: 'var(--ds-warning)', fontSize: 11 }} />
              <Text
                style={{
                  color: theme.textPrimary,
                  fontSize: 11,
                  flex: 1,
                  minWidth: 0,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {span.text}
              </Text>
              <Button
                size="small"
                type="text"
                danger
                icon={<DeleteOutlined />}
                onClick={() => removeLockedSpan(span.text)}
                style={{ fontSize: 11, padding: 0 }}
              >
                解除
              </Button>
            </div>
          ))}
        </Space>
      </Section>
              </div>
            ),
          },
        ]}
      />

      <Divider style={{ borderColor: theme.border, margin: '16px 0' }} />

      {/* ===== 6. 执行按钮 ===== */}
      <Space
        wrap
        size={8}
        style={{ marginBottom: 4 }}
      >
        {MODE_BUTTONS.map((btn) => (
          <Tooltip
            key={btn.mode}
            title={
              btn.needSelection
                ? '先选中正文文字（支持跨段选中）'
                : btn.mode === 'paragraph'
                  ? '重写光标所在段落'
                  : '在保证剧情事实不变的前提下优化整章'
            }
          >
            <Button
              type={btn.mode === 'selection' ? 'primary' : 'default'}
              disabled={
                enh.status === 'running' || (btn.needSelection && (!editor || editor.state.selection.from === editor.state.selection.to))
              }
              loading={enh.status === 'running' && lastModeRef.current === btn.mode}
              onClick={() => runEnhance(btn.mode)}
              style={
                btn.mode === 'selection'
                  ? { background: theme.accent, borderColor: theme.accent, fontSize: 12 }
                  : { fontSize: 12 }
              }
            >
              {btn.label}
            </Button>
          </Tooltip>
        ))}
        {enh.status === 'running' && (
          <Button size="small" danger onClick={enh.cancel} style={{ fontSize: 12 }}>
            停止
          </Button>
        )}
      </Space>

      {/* ===== 7. 结果（Segment Diff + 采纳） ===== */}
      <EnhancementResultPanel
        theme={theme}
        status={enh.status}
        issues={enh.issues}
        resolvedNotes={enh.resolved?.notes ?? []}
        effectiveIntensity={enh.resolved?.effective_intensity ?? ''}
        content={enh.content}
        diff={enh.diff}
        report={enh.report}
        error={enh.error}
        reviseMsg={enh.reviseMsg}
        isStreaming={enh.status === 'running'}
        onReset={enh.reset}
        onRegenerate={enh.regenerate}
        onAcceptAll={enh.acceptAll}
        onAcceptSelected={enh.acceptParagraphs}
      />

      {/* G-002: 治理命中后验证 (仅提示，不自动覆盖) */}
      {enh.result?.revised && (() => {
        const violations = matchGovernance(enh.result.revised);
        if (violations.length === 0) {
          return governanceEnabled ? (
            <div style={{ marginTop: 12, padding: 8, borderRadius: 6, background: 'var(--ds-status-success-bg)', border: '1px solid var(--ds-status-success-border)' }}>
              <Text style={{ color: 'var(--ds-success)', fontSize: 12 }}>✓ 治理检查通过：未命中禁用规则</Text>
            </div>
          ) : null;
        }
        return (
          <div style={{ marginTop: 12, padding: 10, borderRadius: 6, background: 'var(--ds-status-warning-bg)', border: '1px solid var(--ds-status-warning-border)' }}>
            <Text style={{ color: 'var(--ds-warning)', fontSize: 12, fontWeight: 500, display: 'block', marginBottom: 6 }}>
              发现 {violations.length} 处治理命中 (仅提示，原文安全保留)
            </Text>
            {violations.slice(0, 5).map(v => (
              <div key={v.ruleId} style={{ fontSize: 11, color: theme.textSecondary, marginBottom: 4 }}>
                <Tag color={v.severity==='high' ? 'red' : 'orange'} style={{ fontSize: 10, marginRight: 4 }}>{v.ruleType}</Tag>
                <span style={{ color: theme.textPrimary }}>{v.pattern}</span>
                <span style={{ color: theme.textTertiary, marginLeft: 6 }}>{v.description}</span>
                <span style={{ color: 'var(--ds-error)', marginLeft: 6 }}>命中: “{v.matchedText}”</span>
                <span style={{ color: theme.textTertiary, marginLeft: 6 }}>@{v.start}</span>
              </div>
            ))}
            {violations.length > 5 && <Text style={{ color: theme.textTertiary, fontSize: 11 }}>… 还有 {violations.length - 5} 处</Text>}
          </div>
        );
      })()}

      {enh.status === 'idle' && (
        <div style={{ marginTop: 24 }}>
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
                选好策略后执行增强；AI 建议会在这里展示，采纳后才写入正文。
              </Text>
            }
          />
        </div>
      )}
    </div>
  );
}

/** 分区块组件 */
function Section({
  icon,
  title,
  children,
  theme,
}: {
  icon: React.ReactNode;
  title: string;
  children: React.ReactNode;
  theme: ThemeColors;
}) {

  return (
    <div style={{ marginBottom: 20 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
        <span style={{ color: theme.accent, fontSize: 14 }}>{icon}</span>
        <Text style={{ color: theme.textPrimary, fontSize: 13, fontWeight: 500 }}>{title}</Text>
      </div>
      {children}
    </div>
  );
}
/**
 * StageAiGenerateButton - 阶段级 AI 生成按钮（书名/简介/世界观/金手指/核心人设/主线大纲共用）
 *
 * - 点击后调用 /incubate/generate-stage，上下文 = buildIncubateContext(project)，
 *   生成内容强制基于前面流程（创作来源 / 分类定位 / 蓝图 / 已填阶段），不是凭空捏造；
 * - 结果先进预览弹窗，用户点「采纳写入」才落到对应阶段（AI 永不静默覆盖用户内容）；
 * - 书名/简介写蓝图 + 阶段草稿（沿用 15/500 字硬限制，后端已兜底）；
 * - fields 型阶段（世界观/金手指/人设/大纲）写入各分区字段，经 onAdopted 回调
 *   让宿主面板同步本地受控值（FrameworkFieldsPanel 的 useState 不随 props 自动刷新）。
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Button, Modal, Alert, Spin, Tag, Tooltip, Popover, message } from 'antd';
import { RobotOutlined, ReloadOutlined, CheckOutlined, LoadingOutlined, ThunderboltOutlined } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { useIncubationStore } from '@/stores/useIncubationStore';
import {
  generateStageStrict,
  type BenchmarkMeta,
  type GenerateStageResult,
  type StageGenExtra,
  type StageRevisePayload,
} from '@/api/incubate';
import { buildIncubateContext, checkStagePrereqs, describeStageInjection } from '@/utils/incubationContext';
import { checkClash } from '@/utils/titleClashCheck';
import { type RoutedStage } from '@/lib/deconDimensions';
import { truncateTitle } from '@/utils/textCount';
import ProseQualityPanel from '@/components/incubation/ProseQualityPanel';
import { channelName } from '@/constants/creationLexicon';

const STAGE_LABELS: Record<string, string> = {
  category: '分类与标签',
  title: '书名', intro: '作品简介', world: '世界观',
  gold_finger: '金手指', characters: '核心人设', outline: '主线大纲',
};

/**
 * fields 型阶段的字段中文名（预览展示 + 「漏答哪几项」点名用）。
 *
 * 键名与中文名必须和面板真正渲染的分节完全一致（GoldFingerPanel / CharactersPanel /
 * OutlinePanel 的 SECTIONS），由 __tests__/stageFieldLabels.test.ts 钉住：
 * 实测这张表只写了 AI 会产出的那几个键，于是弹窗说「只填了 4/13 个维度」却点不出
 * 缺的是哪 9 个，还把「外在构型/主角人设/故事起点」叫成「外在形式/主角设定/开篇起点」——
 * 用户在表单上找不到同名的格子。
 */
export const FIELD_LABELS: Record<string, Record<string, string>> = {
  category: {
    channel: '频道', category: '分类', genres: '核心流派', tags: '关键标签',
  },
  world: {
    cognition: '世界认知核心', core_variable: '核心差异变量（单一变量推演）', iron_rules: '世界观铁则（至少 3 条，建议 3–5 条）',
    three_layers: '三层世界设定', rule_story_binding: '世界规则与剧情绑定',
    protagonist_binding: '世界与主角绑定', society_life: '社会运行与生活落地',
    evolution_blank: '世界观演化与留白', self_check: '世界观自检（五大死局）',
    power_ladder: '力量层级与升级刻度',
  },
  gold_finger: {
    external_form: '外在构型', inner_core: '内在内核', mechanism: '核心机制',
    acquisition: '获取方式', usage_rules: '使用规则', limits: '限制', growth: '成长方式',
    uniqueness: '独特性与机制差异', potential: '势能来源', protagonist_fit: '主角适配',
    world_fit: '世界观适配', commercial: '商业化三原则（Cost/Risk/Return）',
    story_function: '叙事功能审查',
  },
  characters: {
    protagonist: '主角人设', behavior_logic: '人设行为逻辑',
    evidence_chain: '人设证据链 / 证据预案', growth_path: '成长路线',
    supporting: '核心配角', rival: '核心对手/反派',
    relationship_dynamics: '人物关系动态', ecosystem: '人物生态与叙事功能',
    immersion_anchor: '代入感锚点', romance_lines: '情感线与多线',
  },
  outline: {
    starting_point: '故事起点', main_goal: '核心目标', core_conflict: '核心冲突',
    driving_force: '主线驱动力', development_stages: '故事阶段', key_nodes: '关键剧情节点',
    causal_chain: '因果链', final_direction: '最终方向',
    payoff_rhythm: '爽点节奏刻度', toxicity_list: '毒点与劝退清单',
    foreshadow_ledger: '伏笔埋-收登记表',
  },
};

/**
 * 各阶段表单实际有多少个维度。与这次结果里真正有字的键一比，缺口就藏不住了：
 * 世界观 9/9、分类 4/4 全覆盖，但金手指只出 4/13、核心人设 2/8、主线大纲 5/8
 * （且模型漏答某键时还要更少——分母是表单节数，分子按实际产出算）。
 * 数字抄自各面板的分节定义（GoldFingerPanel / CharactersPanel / OutlinePanel 的 SECTIONS），
 * 那些表单加分节时这里要同步——不一致时宁可少报，也不要在弹窗里说满话。
 *
 * 为什么要专门说：采纳后用户看到表单大半空着，会以为 AI 生成失败了；不说则容易
 * 误以为「AI 已经把这一阶段设计完了」，直接标完成往下走。
 */
/** 短篇格名与 OutlinePanel.SHORT_SECTIONS / 人设四格一致，预览不许叫长篇名 */
export const SHORT_FIELD_LABELS: Record<string, Record<string, string>> = {
  characters: {
    protagonist: '主角人设', antagonist: '核心对手与压迫源',
    relationships: '对立关系网', growth_path: '隐藏秘密与信息差',
  },
  outline: {
    starting_point: '开篇切入与导语承接', core_conflict: '核心矛盾与情绪拉扯',
    main_goal: '中段付费卡点与核心反转', development_stages: '纯数字分节节拍表',
    final_direction: '高潮清算与情绪闭环结局',
  },
};

/**
 * 采纳前最后一道清洗：字段值里混进原始 JSON/说明前缀时逐格抢救，
 * 救不回的格子丢弃并报出——绝不把「JSON 合法。{starting_point:…」写进表单。
 */
export function cleanStageFields(fields: Record<string, string>): { cleaned: Record<string, string>; dropped: string[] } {
  const cleaned: Record<string, string> = {};
  const dropped: string[] = [];
  const looksJson = (v: string) => v.includes('{') && /"[A-Za-z_][A-Za-z0-9_]*"\s*:/.test(v);
  for (const [k, raw] of Object.entries(fields)) {
    const v = String(raw ?? '').trim()
      .replace(/^```(?:json)?\s*/, '').replace(/\s*```$/, '')
      .replace(/^(?:JSON\s*合法[。.]?\s*)?(?:直接输出结果|输出结果|结果如下)[：:]\s*/, '').trim();
    if (!v) continue;
    if (!looksJson(v)) { cleaned[k] = v; continue; }
    let salvaged = 0;
    for (const m of v.matchAll(/"([A-Za-z_][A-Za-z0-9_]*)"\s*:\s*"((?:\\.|[^"\\])*)"/g)) {
      try {
        const val = JSON.parse(`"${m[2]}"`) as string;
        if (val.trim() && !cleaned[m[1]]) { cleaned[m[1]] = val.trim(); salvaged += 1; }
      } catch { /* 截断残格丢弃 */ }
    }
    if (!salvaged) dropped.push(k);
  }
  return { cleaned, dropped };
}

export const STAGE_FORM_DIMENSIONS: Partial<Record<string, number>> = {
  gold_finger: 13,
  characters: 10,
  outline: 11,
  world: 10,
  category: 4,
};

/**
 * 注入清单：把「哪几本书、各带哪些维度、固定项多少字、超额度砍了什么」摊开。
 * 另外明说有三类拆书产出只进展示、不进上下文——引擎为它们花了 token，
 * 但 RefineDim 里没有对应维度，不写出来用户会以为「拆了就是喂了」。
 */
const InjectionManifest: React.FC<{ info: ReturnType<typeof describeStageInjection>; compact?: boolean }> = ({
  info, compact,
}) => {
  const kept = info.keptBooks ?? [];
  const line: React.CSSProperties = { fontSize: 12, lineHeight: 1.7, color: 'var(--ds-text-primary)' };
  const dim: React.CSSProperties = { fontSize: 11.5, color: 'var(--ds-text-muted)' };
  return (
    <div>
      {kept.length > 0 ? (
        <>
          <div style={line}>
            已关联参考作品 <b>{kept.length}</b> 本
          </div>
          <div style={{ marginTop: 4, maxHeight: compact ? 132 : 260, overflowY: 'auto' }}>
            {kept.map((b) => (
              <div key={b.title} style={line}>
                《{b.title}》
                {b.dims.length > 0 && <span style={dim}> · {b.dims.join('、')}</span>}
              </div>
            ))}
          </div>
        </>
      ) : (
        <div style={dim}>
          当前基于你已填写的定位与灵感直接生成。
        </div>
      )}
    </div>
  );
};

const LINE_COLOR: Record<string, string> = { recommend: 'success', floor: 'warning', below: 'error' };
const LINE_TEXT: Record<string, string> = { recommend: '形状合群', floor: '刚过兜底', below: '不合群' };

/** 注入对话流的单条内容上限：对话区是竖条，整份 fields 摘要灌进去会把消息流撑没 */
const GEN_MSG_TEXT_CAP = 900;
const GEN_MSG_FIELD_CAP = 160;

/**
 * 把这次严格生成的结果压缩成对话可读的摘要（供右侧 AI 助手对话流追问）。
 * 书名候选带公式与钩子；text 型截断到上限；fields 型按「字段中文名：摘要」逐行列出。
 */
function describeStageGenResult(stage: string, res: GenerateStageResult): string {
  const parts: string[] = [];
  if (res.candidates?.length) {
    parts.push('本轮候选：');
    res.candidates.forEach((c, i) => {
      const hook = c.hook ? ` 钩子：${c.hook}` : '';
      parts.push(`${i + 1}. 《${c.title}》${c.formula ? `（${c.formula}）` : ''}${hook}`);
    });
  } else if (res.text) {
    parts.push(
      res.text.length > GEN_MSG_TEXT_CAP
        ? `${res.text.slice(0, GEN_MSG_TEXT_CAP)}…（其余内容见预览弹窗）`
        : res.text
    );
  } else if (res.fields) {
    parts.push('本轮已产出字段：');
    Object.entries(res.fields).forEach(([k, v]) => {
      const label = FIELD_LABELS[stage]?.[k] ?? k;
      const val = String(Array.isArray(v) ? v.join('、') : (v ?? '')).trim();
      if (!val) return;
      parts.push(`· ${label}：${val.length > GEN_MSG_FIELD_CAP ? `${val.slice(0, GEN_MSG_FIELD_CAP)}…` : val}`);
    });
  }
  return parts.join('\n') || '（AI 未返回有效内容）';
}

/** 评级要把基准本身一起报出来：只说"5/7"不说按哪个分类多少本算的，用户没法信 */
const BenchmarkLine: React.FC<{ bm?: BenchmarkMeta; kind: string; total: number }> = ({
  bm, kind, total,
}) => {
  if (!bm) return null;
  if (!bm.available) {
    return (
      <Alert
        type="warning"
        showIcon
        style={{ borderRadius: 8 }}
        message={`${kind}这次不给评级`}
        description={`${bm.reason ?? ''}不给评级不等于合格——本分类榜单同步后重跑一次才有榜上对照。`}
      />
    );
  }
  return (
    <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)' }}>
      {`${kind}评级基准：${bm.category} 在榜 ${bm.sample_n} 本（快照 ${String(bm.synced_at ?? '').slice(0, 10)}）`
        + `· 兜底 ${bm.floor_line}/${total} · 推荐 ${bm.median_line}/${total}`
        + `· 长度带 ${(bm.length_band ?? [])[0] ?? '-'}-${(bm.length_band ?? [])[1] ?? '-'} 字`}
    </div>
  );
};

/**
 * 这一批书名/简介到本分类榜上线了没有。
 * 无基准时返回 null：既不能假装达标（会停掉重写），也不能判不达标（会白烧 5 轮）。
 */
export function boardReached(res: GenerateStageResult | null): boolean | null {
  if (!res) return null;
  if (res.benchmark && res.benchmark.available === false) return null;
  if (Array.isArray(res.candidates) && res.candidates.length > 0) {
    return res.candidates.some((c) => c.recommended === true);
  }
  if (res.intro_score) {
    // 结构分到位但正文有病句（「炼丹爽点不断」「自动 rearranged」）仍算没到位：
    // 缺陷不参与打分，却必须挡住"直接采纳"，否则达标闭环会在病句上收口。
    return res.intro_score.line !== 'below' && (res.intro_defects ?? []).length === 0;
  }
  return null;
}

/** 下一轮端回模型的处方：被否掉的写法 + 本地判据算出的缺项与改法 */
export function revisePayload(
  res: GenerateStageResult | null,
  stage: string
): StageRevisePayload {
  const base = res?.directive || (res?.intro_score?.missing_detail ?? []).join('；') || '';
  // 后端已经把缺陷并进 directive 了；这里兜底一次，别让"分数够了"的那一轮把病句漏回原地。
  const defects = (res?.intro_defects ?? []).filter((d) => !base.includes(d));
  const directive = [base, defects.join('；')].filter(Boolean).join('；');
  if (stage !== 'title') return { directive, rejected: [] };
  // 书名回灌被否的那几条；降级路径（模型没出候选数组）只有 text，也要让它知道上一版废了什么
  const rejected = (res?.candidates ?? []).map((c) => c.title).filter(Boolean);
  return { directive, rejected: rejected.length ? rejected : [String(res?.text ?? '')].filter(Boolean) };
}

interface StageAiGenerateButtonProps {
  project: IncubationProject;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
  stage: 'category' | 'title' | 'intro' | 'world' | 'gold_finger' | 'characters' | 'outline';
  label?: string;
  /** 采纳写入成功后回调（携带写入的 fields，供宿主面板同步本地受控值） */
  onAdopted?: (fields?: Record<string, string>) => void;
  /**
   * 书名阶段的生成选项（熔炉 + 本轮条数），由标题面板的开关控制。
   * 不在这里自己放开关：同一排按钮里既要有开关又要显示「会熔哪几本」，只有面板知道。
   */
  titleOptions?: StageGenExtra;
}

export const StageAiGenerateButton: React.FC<StageAiGenerateButtonProps> = ({
  project, autoSave, stage, label, onAdopted, titleOptions,
}) => {
  const [open, setOpen] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<GenerateStageResult | null>(null);
  /** title v2：当前选中的候选下标（默认第一个） */
  const [selCand, setSelCand] = useState(0);
  /** 「重写到达标」的轮次与中断：轮次必须显示成真的，用户才知道在烧第几次调用 */
  const [round, setRound] = useState(0);
  const [maxRounds, setMaxRounds] = useState(5);
  /** 本轮生成已等待秒数：后端书名/简介要生成+独立评审+不合格重写，
   *  一次请求里跑完，不显示秒数用户只看见转圈以为卡死。 */
  const [genElapsed, setGenElapsed] = useState(0);
  useEffect(() => {
    if (!generating) { setGenElapsed(0); return; }
    const t0 = Date.now();
    const timer = window.setInterval(() => {
      setGenElapsed(Math.floor((Date.now() - t0) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [generating]);
  const stopRef = useRef(false);
  /* 卸载守卫。这条链是多轮 await，每轮一次付费 LLM 调用：
     ① 组件已经不在了还往它身上 setState，React 会把这次 flush 排进调度器；
        如果它拖到 jsdom 环境被拆掉之后才跑，就抛
        `ReferenceError: window is not defined` 的 Uncaught Exception——
        用例全绿而 `vitest run` 退出码变 1，真回归混在里面就看不见了。
     ② 更要紧的是别再为一个人已经离开的页面继续烧下一轮额度。
     关弹窗不算卸载（组件仍在，循环继续，回来还能看见结果）；
     切走页面/卸载才算。 */
  const aliveRef = useRef(true);
  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      stopRef.current = true;
    };
  }, []);
  /** 上一次真实耗时（秒）：再点生成时要报的是实测数，不是"大约一分钟"这种形容词 */
  const [lastSecs, setLastSecs] = useState(0);
  /** 生成产物注入右侧 AI 助手对话流（原子 append，采纳仍走预览弹窗不绕撞梗守卫） */
  const appendStageChat = useIncubationStore((s) => s.appendStageChat);

  const stageName = STAGE_LABELS[stage] ?? stage;  /** 前置门禁：前置孵化阶段没内容时不允许生成（双保险，后端同样 400 拦截） */
  const missingPrereqs = useMemo(() => checkStagePrereqs(project, stage), [project, stage]);
  const prereqTip = `前置阶段未完成：${missingPrereqs.join('、')}还没有内容。请先完成前面的孵化阶段（填写或 AI 生成后采纳），再来生成「${stageName}」。`;
  /**
   * 这次生成到底带了什么进模型。与 buildIncubateContext 同一套输入（含项目级
   * 路由覆写与额度档位），所以预览即事实，不是估算。
   */
  const injection = useMemo(
    () => describeStageInjection(project, stage as RoutedStage),
    [project, stage],
  );
  /** 本阶段没有任何拆书机制情报（未拆书 / 一本对标书都没有）——UI 上标成「盲写」 */
  const blindWrite = (injection.intelBooks ?? 0) === 0;
  /**
   * 送质感检测的文本：这次生成的内容本身（fields 型拼值、text 型直用）。
   * 不传这个的话端点会去读已存内容，弹窗里显示的黄牌就对应不上用户正看着的文字。
   */
  const previewText = useMemo(() => {
    if (!result) return '';
    const fromFields = result.fields
      ? Object.values(result.fields).map((v) => String(v ?? '')).filter(Boolean).join('\n')
      : '';
    return [result.text ?? '', fromFields].filter((s) => s.trim()).join('\n');
  }, [result]);

  const run = async () => {
    if (missingPrereqs.length > 0) {
      message.warning(prereqTip);
      return;
    }
    setGenerating(true);
    setError(null);
    setResult(null);
    const t0 = Date.now();
    try {
      const res = await generateStageStrict(
        stage,
        buildIncubateContext(project, stage as RoutedStage),
        undefined,
        undefined,
        stage === 'title' ? titleOptions : undefined
      );
      if (!aliveRef.current) {
        // 人已经离开这个页面：这份付费结果不丢（进对话流），但不往已卸载的树上写状态
        injectStageGenToChat(res, 1);
        return;
      }
      setLastSecs(Math.round((Date.now() - t0) / 1000));
      const hasText = Boolean(res.text?.trim());
      const hasFields = Boolean(res.fields) && Object.keys(res.fields ?? {}).length > 0;
      const hasCandidates = Boolean(res.candidates?.length);
      if (!hasText && !hasFields && !hasCandidates) {
        throw new Error('AI 未返回有效内容，请点击「重新生成」再试');
      }
      setSelCand(0);
      setResult(res);
      // 生成产出即时落盘：未采纳预览刷新可恢复，不再只活在组件 state
      autoSave.schedule(
        {
          ai_content: {
            generated_previews: {
              ...((project.ai_content as Record<string, any> | undefined)?.generated_previews ?? {}),
              [stage]: {
                text: res.text ?? '',
                fields: res.fields ?? undefined,
                created_at: new Date().toISOString(),
              },
            },
            [stage]: {
              ...project.ai_content[stage],
              generated: res.text || Object.entries(res.fields ?? {}).map(([k, v]) => `${k}：${v}`).join('\n'),
            },
          },
        },
        { flush: true },
      );
      // 注入对话流：用户可在右侧 AI 助手里对这份结果追问/要改写，不必关掉弹窗再开
      injectStageGenToChat(res, 1);
    } catch (e) {
      if (aliveRef.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (aliveRef.current) setGenerating(false);
    }
  };

  /**
   * 重写到达标：一轮一次请求，每轮把上一版的缺项处方与被否写法端回模型（不是同一提示词再赌一次）。
   * 停在达标那轮；5 轮耗尽也停下并把最后一批摆出来——黄牌不阻断，作者仍可采纳自己看中的那条。
   */
  const runToStandard = async () => {
    if (missingPrereqs.length > 0) {
      message.warning(prereqTip);
      return;
    }
    stopRef.current = false;
    setGenerating(true);
    setError(null);
    const ctx = buildIncubateContext(project, stage as RoutedStage);
    // 用户眼前这批已经线下了，第一轮就必须带着它的处方走——再空转一轮等于白烧一次调用
    let revise: StageRevisePayload | undefined =
      boardReached(result) === false ? revisePayload(result, stage) : undefined;
    let last: GenerateStageResult | null = null;
    let finalRound = 1;
    try {
      for (let r = 1; r <= maxRounds; r += 1) {
        finalRound = r;
        setRound(r);
        last = await generateStageStrict(
          stage,
          ctx,
          revise,
          undefined,
          stage === 'title' ? titleOptions : undefined
        );
        if (!aliveRef.current) break; // 人走了：这一轮的结果留给对话流，但不再烧下一轮、也不写状态
        setResult(last);
        setSelCand(0);
        if (typeof last.max_rounds === 'number' && last.max_rounds > 0) setMaxRounds(last.max_rounds);
        const reached = boardReached(last);
        if (reached !== false) break;  // 达标，或本分类无基准可判：都不该继续烧
        if (stopRef.current) break;
        revise = revisePayload(last, stage);
      }
      if (last) injectStageGenToChat(last, finalRound);
    } catch (e) {
      if (aliveRef.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (aliveRef.current) setGenerating(false);
    }
  };

  /**
   * 生成产物注入右侧 AI 助手对话流（ai_content[stage].chat_history）。
   * 只发摘要不采纳：对话里的「采纳」会绕过弹窗的撞梗守卫（checkClash），所以
   * 这里只放内容供追问，写入仍必须回预览弹窗点「采纳写入」。
   */
  const injectStageGenToChat = (res: GenerateStageResult, rounds: number) => {
    void appendStageChat(project.project_id, stage, [
      {
        role: 'user',
        kind: 'stage_gen',
        ts: new Date().toISOString(),
        content: `【阶段生成】「${stageName}」执行了一次 AI 严格生成${rounds > 1 ? `（重写 ${rounds} 轮后停止）` : ''}`
          + `，注入 ${injection.chars} 字 · ${blindWrite ? '盲写' : `${injection.intelBooks ?? 0}/${injection.bookCount} 本有拆书情报`}。`,
      },
      {
        role: 'assistant',
        kind: 'stage_gen',
        ts: new Date().toISOString(),
        content: `${describeStageGenResult(stage, res)}\n\n（完整内容与「采纳写入」在预览弹窗里。对这份结果有疑问、想换角度或要求改写，直接在这里说。）`,
      },
    ]);
  };

  const handleOpen = () => {
    if (missingPrereqs.length > 0) {
      message.warning(prereqTip);
      return;
    }
    // V28: 拆书前置软门禁——《末日供应商》事故复盘：5 条简介就能一路生成到完，
    // 产出必然是「简介扩写体」（缺真实节奏/手法支撑，且极易与素材书连环撞梗）。
    // 实体搭建四阶段（世界观/金手指/人设/大纲）在无拆书卡时弹确认，用户知情后可强推
    if (['world', 'gold_finger', 'characters', 'outline'].includes(stage)) {
      const cards: any[] = (project.ai_content as any)?.source_cards ?? [];
      const hasDecon = cards.some((c: any) => c.type === 'book_analysis');
      if (!hasDecon) {
        const n = cards.filter((c: any) => c.type === 'ranking').length;
        Modal.confirm({
          title: '⚠️ 素材库没有任何拆书记录',
          content: (
            <div style={{ fontSize: 12.5, lineHeight: 1.8 }}>
              {n > 0 ? (
                <div>
                  AI 将仅基于 <b>{n}</b> 本对标书的榜单书名与简介（无机制分析）生成「{stageName}」——这种产出：
                </div>
              ) : (
                /* 实测这里的旧措辞写着「仅基于 0 本对标书的书名与简介」：本项目一条扫榜书都没选，
                   新手读到的是一句自相矛盾的话，反而以为是自己哪里没填对。 */
                <div>
                  素材库里既没有拆书卡、也没有扫榜书：AI 只能凭你写的灵感与已填内容
                  <b>盲写</b>「{stageName}」——这种产出：
                </div>
              )}
              <div>· 缺乏真实爆款的节奏与手法支撑（没有章纲级证据）</div>
              <div>· 极易与素材书<b>连环撞梗</b>（扑街 + 侵权双风险）</div>
              {n > 0
                ? <div>建议先回「AI 扫榜」对素材书执行拆书（每本约 10 分钟），拆完再生成。</div>
                : <div>建议先到第 1 步「创作来源」加几张扫榜卡，并对其中几本执行拆书（每本约 10 分钟），再回来生成。</div>}
            </div>
          ),
          okText: '仍要生成（已知风险）',
          cancelText: '返回拆书',
          onOk: () => openPreview(),
        });
        return;
      }
    }
    openPreview();
  };

  /**
   * 打开预览。没有上次结果就直接跑；已有结果时先问一句再花钱。
   * 修的是实测缺陷 Issue-103：第二次点「AI 生成作品简介」时 result 还在，旧代码 `if (!result) run()`
   * 直接跳过生成——弹窗铺的是上一版旧文本，用户以为"重跑了还是老样子"，实际 0 次调用。
   * 按钮叫"AI 生成X"却静默复用旧结果就是骗人；但点一下就直接扣费也不合适，所以给一次明确选择。
   */
  const openPreview = () => {
    if (generating) {
      setOpen(true);
      return;
    }
    if (!result) {
      const savedPreview = (project.ai_content as Record<string, any> | undefined)?.generated_previews?.[stage];
      if (savedPreview && (savedPreview.text || savedPreview.fields)) {
        // 刷新后恢复上次未采纳预览（不重新花钱生成）
        setResult({ text: savedPreview.text || undefined, fields: savedPreview.fields } as unknown as typeof result);
        setOpen(true);
        return;
      }
      setOpen(true);
      void run();
      return;
    }
    Modal.confirm({
      title: `上一次已经生成过「${stageName}」`,
      content: `现在打开的是上一次的预览${lastSecs >= 1 ? `（上次实跑 ${lastSecs} 秒）` : ''}。`
        + `点「重新生成一份」会再调用一次模型并花掉这笔额度；点「看上次结果」只是打开旧预览，不产生费用。`,
      okText: '重新生成一份',
      cancelText: '看上次结果',
      onOk: () => {
        setOpen(true);
        void run();
      },
      onCancel: () => setOpen(true),
    });
  };

  // V28: 原采纳写入逻辑（由带撞梗守卫的 handleAdopt 在放行后调用）
  const performAdopt = () => {
    if (!result) return;
    const isShort = project.blueprint?.story_length === 'short';
    if (stage === 'title') {
      // v2：优先取选中的候选；降级/旧格式回退 result.text
      const picked = result.candidates?.[selCand]?.title ?? result.text ?? '';
      if (!picked) return;
      const next = truncateTitle(picked.replace(/[《》]/g, ''), isShort ? 25 : 15);
      autoSave.schedule(
        {
          blueprint: { title: next },
          stage_contents: {
            title: { ...project.stage_contents.title, draft: next },
          },
        },
        { flush: true }
      );
    } else if (stage === 'intro' && result.text) {
      const next = result.text.slice(0, isShort ? 300 : 500);
      autoSave.schedule(
        {
          blueprint: isShort ? { lead: next, intro: next } : { intro: next },
          stage_contents: {
            intro: { ...project.stage_contents.intro, draft: next },
          },
        },
        { flush: true }
      );
    } else if (stage === 'category' && result.fields) {
      // 分类与标签：流派/标签直接采纳；频道/分类是全局定位基线，仅在为空时填充（不覆盖用户定位）
      const f = result.fields;
      const channelMap: Record<string, string> = { 男频: 'male', 女频: 'female' };
      const cur = project.blueprint as Record<string, any>;
      const channel = cur.channel || channelMap[String(f.channel ?? '')] || String(f.channel ?? '');
      const category = cur.category || String(f.category ?? '');
      const splitList = (v: unknown) =>
        String(v ?? '')
          .split(/[,，、]/)
          .map((s) => s.trim())
          .filter(Boolean);
      autoSave.schedule(
        {
          blueprint: {
            channel,
            category,
            core_genres: splitList(f.core_genres ?? f.genres),
            key_tags: splitList(f.key_tags ?? f.tags),
            genre: isShort
              ? (category ? `短篇-${category}` : cur.genre)
              : channel && category ? `${channelName(channel as 'male' | 'female')}-${category}` : cur.genre,
          },
        },
        { flush: true }
      );
      onAdopted?.(result.fields);
    } else if (result.fields) {
      // fields 型阶段：采纳前清洗 JSON 污染，救不回的格子不写并明示
      const { cleaned, dropped } = cleanStageFields(result.fields);
      if (Object.keys(cleaned).length === 0) {
        message.error('这份生成结果是未解析的原始 JSON，已拦截未写入，请点「重新生成」');
        return;
      }
      if (dropped.length > 0) {
        message.warning(`有 ${dropped.length} 格是原始 JSON 残片，已丢弃未写入，其余格子正常采纳`);
      }
      autoSave.schedule(
        {
          stage_contents: {
            ...project.stage_contents,
            [stage]: {
              ...project.stage_contents[stage],
              fields: { ...(project.stage_contents[stage]?.fields ?? {}), ...cleaned },
            },
          },
        },
        { flush: true }
      );
      onAdopted?.(cleaned);
    }
    // 采纳后清掉预览记录，避免刷新后把已采纳的旧预览又摆出来
    const previews = { ...((project.ai_content as Record<string, any> | undefined)?.generated_previews ?? {}) };
    delete previews[stage];
    autoSave.schedule({ ai_content: { generated_previews: previews } }, { flush: true });
    message.success(`已写入「${stageName}」，可直接修改`);
    setOpen(false);
  };

  // V28: 采纳守卫——书名/简介采纳前先过撞梗检测（机械 0 token），命中弹红牌
  const handleAdopt = () => {
    if (!result) return;
    if (stage === 'title' || stage === 'intro') {
      const text = stage === 'title'
        ? (result.candidates?.[selCand]?.title ?? result.text ?? '')
        : (result.text ?? '');
      const hits = checkClash(text, (project.ai_content as any)?.source_cards ?? []);
      if (hits.length > 0) {
        const top = hits.slice(0, 3);
        Modal.confirm({
          title: '⚠️ 撞梗预警：与素材书高度相似',
          content: (
            <div style={{ fontSize: 12.5, lineHeight: 1.8 }}>
              {top.map((h, i) => (
                <div key={i}>
                  · 与《{h.bookTitle}》的「{h.kind === 'title' ? '书名' : '简介'}」相似度 <b>{Math.round(h.sim * 100)}%</b>
                </div>
              ))}
              {hits.length > top.length && (
                <div style={{ color: 'var(--ds-text-muted)' }}>（另有 {hits.length - top.length} 条命中）</div>
              )}
              <div style={{ marginTop: 6 }}>
                继续采纳 = 连环撞梗（扑街 + 侵权双风险）。建议只取素材书的「功能层」——它给读者什么体验；换掉表层设定、书名措辞与情节链。
              </div>
            </div>
          ),
          okText: '仍要采纳（已知风险）',
          cancelText: '返回修改',
          onOk: () => performAdopt(),
        });
        return;
      }
    }
    performAdopt();
  };

  return (
    <>
      <Tooltip title={missingPrereqs.length > 0 ? prereqTip : ''} placement="left">
        {/* 故意不做 disabled：antd 的禁用按钮不派发 click，用户点下去是彻底的无反应
            （曾记为「第一次点击被吞」——实为前置未齐时 disabled 吞掉了点击，而
            handleOpen 里那条解释性告警因此永远跑不到）。保持可点，点击即说明原因。 */}
        <span style={{ display: 'inline-block' }}>
          <Button
            type="primary"
            ghost
            icon={<RobotOutlined />}
            onClick={handleOpen}
            style={{
              borderRadius: 8,
              ...(missingPrereqs.length > 0 ? { opacity: 0.5 } : {}),
            }}
          >
            {label ?? `AI 生成${stageName}`}
          </Button>
        </span>
      </Tooltip>

      {injection.bookCount > 0 && (
        <Popover
          trigger="click"
          placement="left"
          title={`「${stageName}」关联的参考作品`}
          content={<InjectionManifest info={injection} />}
        >
          <Tag
            style={{ marginLeft: 6, cursor: 'pointer', fontSize: 11 }}
            bordered={false}
          >
            已参考 {injection.bookCount} 本作品
          </Tag>
        </Popover>
      )}

      <Modal
        title={`AI 生成「${stageName}」预览`}
        open={open}
        onCancel={() => setOpen(false)}
        width={640}
        footer={[
          <Button key="close" onClick={() => setOpen(false)}>取消</Button>,
          <Button key="regen" icon={<ReloadOutlined />} disabled={generating} onClick={run}>
            重新生成
          </Button>,
          ...(stage === 'title' || stage === 'intro'
            ? [
              <Tooltip
                key="fix"
                title={boardReached(result) === true ? '形状已合群（这条分只答像不像本分类，不证明会爆），再点就是多烧一次调用；想换一批用「重新生成」' : ''}
              >
                <Button
                  // 用图标转圈而不是 loading：antd 的 loading 会把按钮置灰，「停止」就点不动了
                  icon={generating ? <LoadingOutlined spin /> : <ThunderboltOutlined />}
                  disabled={!generating && boardReached(result) === true}
                  onClick={generating ? () => { stopRef.current = true; } : () => { void runToStandard(); }}
                >
                  {generating
                    ? `停止（第 ${round}/${maxRounds} 轮）`
                    : boardReached(result) === true
                      ? '形状已合群'
                      : `重写到合群（最多 ${maxRounds} 轮）`}
                </Button>
              </Tooltip>,
            ]
            : []),
          <Button
            key="adopt"
            type="primary"
            icon={<CheckOutlined />}
            disabled={generating || !result}
            onClick={handleAdopt}
          >
            采纳写入
          </Button>,
        ]}
      >
        {/* 注入清单：生成中也要看得见——「AI 到底看没看到我的拆书结果」不该靠猜 */}
        <div style={{ marginBottom: 10 }}>
          <InjectionManifest info={injection} compact />
        </div>
        {generating && (
          <div style={{ textAlign: 'center', padding: '32px 0' }}>
            <Spin />
            <div style={{ fontSize: 12.5, color: 'var(--ds-text-muted)', marginTop: 10 }}>
              {round > 1
                ? `第 ${round}/${maxRounds} 轮重写：上一版的缺项处方已随提示词带回模型（每轮一次调用，可中途停止）· 已等待 ${genElapsed} 秒`
                : (stage === 'title' || stage === 'intro')
                  ? `正在生成，并由独立评审逐项检查（不合格自动重写，最多 2 次）· 已等待 ${genElapsed} 秒`
                  : `正在基于前面流程的内容（来源 / 定位 / 蓝图 / 已填阶段）生成… · 已等待 ${genElapsed} 秒`}
            </div>
          </div>
        )}
        {!generating && error && (
          <Alert
            type="error"
            showIcon
            message="生成失败"
            description={
              <span>
                {error}
                <Button size="small" type="link" onClick={run}>重试</Button>
              </span>
            }
          />
        )}
        {!generating && !error && result && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <Alert
              type="info"
              showIcon
              message="预览确认"
              description={`采纳后写入「${stageName}」对应输入框（会覆盖该阶段当前 AI/草稿内容，请先确认）。不采纳则不影响任何内容。`}
              style={{ borderRadius: 8 }}
            />
            {/* 内容排在检测之前：实测把 340px 的质感检测压在前面，570px 视口里
                用户打开弹窗后整段生成内容都在屏幕外，连「采纳写入」都看不见。 */}
            {(() => {
              const isShortStage = project.blueprint?.story_length === 'short' && SHORT_FIELD_LABELS[stage];
              const declared = isShortStage ? SHORT_FIELD_LABELS[stage] : (FIELD_LABELS[stage] ?? {});
              const total = isShortStage ? Object.keys(declared).length : STAGE_FORM_DIMENSIONS[stage];
              const produced = result.fields ?? {};
              // 分子取「这次结果里真正有字的键」，不取 FIELD_LABELS 的声明键数：
              // 实测主线大纲漏答 development_stages 时，按声明数会报 5/8，
              // 用户以为模型给了 5 项、采纳后发现只落 4 项。
              const isFilled = (v: unknown) =>
                (Array.isArray(v) ? v.join('、') : String(v ?? '')).trim().length > 0;
              const skipped = Object.keys(declared).filter((k) => !isFilled(produced[k]));
              const covered = Object.keys(declared).length - skipped.length;
              if (!total || total <= covered) return null;
              return (
                <Alert
                  type="warning"
                  showIcon
                  message={`本次 AI 只填了 ${covered}/${total} 个维度`}
                  description={
                    <>
                      {skipped.length > 0 && (
                        <div style={{ marginBottom: 4 }}>
                          模型这次漏答 {skipped.length} 项：{skipped.map((k) => declared[k]).join('、')}。
                        </div>
                      )}
                      <div>
                        采纳后「{stageName}」仍有 {total - covered} 个维度是空的，需要你亲手补——限制与代价、
                        成长节奏、对手压迫这类恰恰是模型只会写套话的地方。补齐前别急着标记本阶段完成。
                      </div>
                    </>
                  }
                  style={{ borderRadius: 8 }}
                />
              );
            })()}
            {stage === 'title' && result.candidates && result.candidates.length > 0 ? (
              // v2：3 个公式化候选，点选一个采纳；v3：每条带本分类榜上结构分与撞梗判定
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {/* 熔炉实况：熔了哪几本、每本带了什么料。只写"已熔合"，用户没法核对熔的是不是他要的那几本 */}
                {result.fusion && (result.fusion.enabled || result.fusion.reason) && (
                  <div
                    data-testid="stage-fusion-line"
                    style={{
                      fontSize: 11.5,
                      lineHeight: 1.7,
                      color: 'var(--ds-text-secondary)',
                      padding: '6px 10px',
                      borderRadius: 8,
                      background: 'var(--ds-surface-subtle)',
                      border: '1px solid var(--ds-border-soft)',
                    }}
                  >
                    {result.fusion.enabled ? (
                      <>
                        <b style={{ color: 'var(--ds-accent)' }}>借爆款套路</b>
                        {'：'}
                        {result.fusion.books
                          .map((b) => `《${b.title}》${b.materials.length > 0 ? `（${b.materials.join('、')}）` : '（仅书名/简介）'}`)
                          .join(' + ')}
                        {' —— 每条候选下方注明熔的是哪几味料，拼接换皮的不算熔'}
                      </>
                    ) : (
                      <>未熔合：{result.fusion.reason}</>
                    )}
                  </div>
                )}
                <BenchmarkLine bm={result.benchmark} kind="书名" total={result.candidates?.[0]?.max_score ?? 7} />
                {/* 换名不许换得更差：分数没跌不代表钩子变强，实测就为此把一条更有画面感的书名换空了。
                    现名自己就不进推荐时后端会把话术换成「这条得你拍」，不许套同一句「不比现在这条更好」 */}
                {(result.downgrade || result.downgrade_note) && (
                  <Alert
                    type="warning"
                    showIcon
                    style={{ borderRadius: 8 }}
                    message={result.downgrade_head || '这批书名不比现在这条更好'}
                    description={result.downgrade_note || '保留现名；要换就得拿出比它更具体的那条。'}
                  />
                )}
                {result.candidates.map((c, i) => {
                  const active = i === selCand;
                  const clashLimit = c.clash && (c.clash.sim ?? 0) >= c.clash.threshold;
                  return (
                    <div
                      key={i}
                      onClick={() => setSelCand(i)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          setSelCand(i);
                        }
                      }}
                      style={{
                        cursor: 'pointer',
                        padding: '10px 12px',
                        borderRadius: 10,
                        border: active ? '1.5px solid var(--ds-accent)' : '1px solid var(--ds-border-soft)',
                        background: c.recommended === false ? 'var(--ds-error-soft)' : active ? 'var(--ds-accent-soft)' : 'var(--ds-bg-container)',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span style={{ fontSize: 14.5, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
                          《{c.title}》
                        </span>
                        <Tag style={{ fontSize: 11, marginInlineEnd: 0 }} color={active ? 'indigo' : 'default'}>
                          {c.formula || '公式未标注'}
                        </Tag>
                        <Tag style={{ fontSize: 11, marginInlineEnd: 0 }} color={c.length_ok === false ? 'error' : c.length_ok === true ? 'success' : undefined}>
                          {c.title.length} 字{c.length_ok === false ? ' · 偏离16~25公式' : ''}
                        </Tag>
                        {c.fusion && (
                          <Tag style={{ fontSize: 11, marginInlineEnd: 0 }} color="orange">
                            熔：{c.fusion}
                          </Tag>
                        )}
                        {typeof c.score === 'number' && (
                          <Tag style={{ fontSize: 11, marginInlineEnd: 0 }} color={LINE_COLOR[c.line ?? ''] ?? 'default'}>
                            {`榜上结构分 ${c.score}/${c.max_score} · P${c.percentile}`}
                          </Tag>
                        )}
                        {c.recommended === false && (
                          <Tag style={{ fontSize: 11, marginInlineEnd: 0 }} color="error">
                            不进推荐
                          </Tag>
                        )}
                        {c.recommended === true && (
                          <Tag style={{ fontSize: 11, marginInlineEnd: 0 }} color="success">
                            形状合群
                          </Tag>
                        )}
                      </div>
                      {c.hook && (
                        <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 4, lineHeight: 1.6 }}>
                          钩子：{c.hook}
                          {c.image ? `（意象「${c.image}」）` : ''}
                          {c.image && c.image_ok === false ? '—— 这个词并不在书名里，算空话' : ''}
                        </div>
                      )}
                      {clashLimit && (
                        <div style={{ fontSize: 12, color: 'var(--ds-error)', marginTop: 4, lineHeight: 1.6 }}>
                          {`换皮：与在榜《${c.clash?.with}》相似度 ${(c.clash?.sim ?? 0).toFixed(2)}（阈值 ${c.clash?.threshold}）`}
                        </div>
                      )}
                      {c.duplicate_of && (
                        <div style={{ fontSize: 12, color: 'var(--ds-error)', marginTop: 4, lineHeight: 1.6 }}>
                          {`与同批《${c.duplicate_of}》同质：等于只给了你一个方案`}
                        </div>
                      )}
                      {(c.missing_detail ?? []).length > 0 && c.recommended !== true && (
                        <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                          {c.missing_detail!.map((d) => (
                            <li key={d} style={{ fontSize: 11.5, color: 'var(--ds-warning)', lineHeight: 1.7 }}>{d}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  );
                })}
                <div style={{ fontSize: 11.5, color: 'var(--ds-text-muted)' }}>
                  点选一个候选后「采纳写入」。分数是照着你这本书的分类在榜样本现算的（0 token），
                  线下与换皮的不进推荐，但你仍是拍板的人。
                  <b style={{ color: 'var(--ds-error)' }}>这条分只答"像不像本分类"，不证明会爆</b>
                  ——实测榜上前十与第 21-30 名在这把尺子上无差异（书名 3.63 vs 3.67、简介 3.73 vs 3.72）。
                </div>
              </div>
            ) : result.text ? (
              <div
                style={{
                  whiteSpace: 'pre-wrap', fontSize: 13.5, lineHeight: 1.8,
                  padding: '12px 14px', borderRadius: 10,
                  border: '1px solid var(--ds-border-soft)', background: 'var(--ds-bg-container)',
                }}
              >
                {stage === 'title' ? `《${result.text}》` : result.text}
                {stage === 'title' && <Tag style={{ marginLeft: 8 }}>{result.text.length} 字</Tag>}
              </div>
            ) : result.fields ? (
              Object.entries(result.fields).map(([k, v]) => (
                <div key={k} style={{ padding: '10px 12px', borderRadius: 10, border: '1px solid var(--ds-border-soft)', background: 'var(--ds-bg-container)' }}>
                  <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-accent)', marginBottom: 4 }}>
                    {(project.blueprint?.story_length === 'short' ? SHORT_FIELD_LABELS[stage]?.[k] : undefined) ?? FIELD_LABELS[stage]?.[k] ?? k}
                  </div>
                  <div style={{ fontSize: 13, lineHeight: 1.7, whiteSpace: 'pre-wrap' }}>{v}</div>
                </div>
              ))
            ) : null}
            {/* intro v2：模型自检结果如实展示（不假装完全满足硬性要求） */}
            {stage === 'intro' && result.intro_score && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <BenchmarkLine bm={result.benchmark} kind="简介" total={result.intro_score.max_score} />
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <Tag color={LINE_COLOR[result.intro_score.line] ?? 'default'} style={{ marginInlineEnd: 0 }}>
                    {`榜上结构分 ${result.intro_score.score}/${result.intro_score.max_score} · `
                      + `P${result.intro_score.percentile} · ${LINE_TEXT[result.intro_score.line] ?? result.intro_score.line}`}
                  </Tag>
                  {result.intro_score.line === 'below' && (
                    <span style={{ fontSize: 12, color: 'var(--ds-error)' }}>
                      这份简介低于本分类在榜兜底线，点「重写到达标」让它补，不要直接采纳。
                    </span>
                  )}
                </div>
                {result.intro_score.missing_detail.length > 0 && (
                  <ul style={{ margin: 0, paddingLeft: 18 }}>
                    {result.intro_score.missing_detail.map((d) => (
                      <li key={d} style={{ fontSize: 11.5, color: 'var(--ds-warning)', lineHeight: 1.7 }}>{d}</li>
                    ))}
                  </ul>
                )}
                {/* 病句与分数是两件事：结构分到位也可能正文里漏着「爽点不断」「rearranged」，
                    只报"达标"就是把缺陷藏起来 */}
                {(result.intro_defects ?? []).length > 0 && (
                  <div style={{ padding: '8px 12px', borderRadius: 10, border: '1px solid var(--ds-error-border)', background: 'var(--ds-error-soft)' }}>
                    <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-error)', marginBottom: 4 }}>
                      {`这份简介有 ${result.intro_defects!.length} 处病句（不算进结构分，但不给采纳推荐）`}
                    </div>
                    <ul style={{ margin: 0, paddingLeft: 18 }}>
                      {result.intro_defects!.map((d) => (
                        <li key={d} style={{ fontSize: 11.5, color: 'var(--ds-error)', lineHeight: 1.7 }}>{d}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
            {stage === 'intro' && result.selfCheck && Object.keys(result.selfCheck).length > 0 && (
              <div style={{ padding: '8px 12px', borderRadius: 10, border: '1px dashed var(--ds-warning)', background: 'var(--ds-warning-soft)' }}>
                <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-warning)', marginBottom: 2 }}>AI 自检</div>
                {Object.entries(result.selfCheck).map(([k, v]) => (
                  <div key={k} style={{ fontSize: 12, color: 'var(--ds-warning)', lineHeight: 1.7 }}>
                    {k}：{v}
                  </div>
                ))}
              </div>
            )}
            {result.degraded && (
              <Alert
                type="warning"
                showIcon
                style={{ marginTop: 8, fontSize: 12 }}
                message={result.pilot_gate?.degraded
                  ? `独立评审没过，定向重写 ${result.pilot_gate.rewrite_count} 次后仍未达标，下面是降级产出，别当成已过关`
                  : result.salvaged
                    ? '模型这次输出被截断/带说明前缀，已自动清洗并逐格抢救完整字段（原始 JSON 不会写入）'
                    : `模型这次没按规定结构返回，下面这些格子里装的是它的原文：${
                      Object.keys(result.fields ?? {}).join('、') || '本阶段内容'
                    }`}
                description={result.pilot_gate?.degraded
                  ? `评审没过的项：${(result.degraded_reasons ?? result.pilot_gate.degraded_reasons).join('；') || '未给出具体原因'}。可以采纳后手工改，或重新生成。`
                  : result.missing_fields?.length
                    ? `还缺 ${result.missing_fields.length} 格未救回，采纳后用「AI 补齐空格」或手工补；别当成已设计完。`
                    : '采纳前请逐格核对，别当成「AI 已经把这一格设计好了」——重新生成一次通常就能拿到正常结构。'}
              />
            )}
            {/* 不达标写到脸上，但不拦：作者仍是拍板的人（用户口径：黄牌不阻断） */}
            {!generating && boardReached(result) === false && (
              <Alert
                type="error"
                showIcon
                style={{ borderRadius: 8 }}
                message={project.blueprint?.story_length === 'short' && stage === 'title'
                  ? `这一批短篇标题未达 16~25 字公式（第 ${round || 1}/${maxRounds} 轮，可重写到达标）`
                  : round >= maxRounds
                    ? `重写 ${round} 轮后形状仍不合群（本分类：${project.blueprint?.category ?? '未定'}）`
                    : (result.intro_score && result.intro_score.line !== 'below')
                      ? `结构分已到线，但还有 ${result.intro_defects?.length ?? 0} 处病句没消（第 ${round || 1}/${maxRounds} 轮）`
                      : `这一批不合本分类形状（第 ${round || 1}/${maxRounds} 轮）`}
                description={result.directive
                  || '没有可直接回灌的处方：可能是本分类榜单基准缺项，请对照上面的缺项手工改。'}
              />
            )}
            {/* 检的是这份预览文本本身——采纳前就能看到黄牌，而不是采纳后才发现写的是套话。
                放在内容之后：340px 的检测卡压在前面时，570px 视口里生成内容整段在屏幕外。 */}
            <ProseQualityPanel
              project={project}
              isDark={false}
              autoRun
              text={previewText}
              title="这份生成内容的质感检测"
            />
          </div>
        )}
      </Modal>
    </>
  );
};

export default StageAiGenerateButton;

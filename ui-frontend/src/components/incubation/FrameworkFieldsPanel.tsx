/**
 * FrameworkFieldsPanel - 模块框架分区字段编辑（世界观/金手指/核心人设/主线大纲共用）
 *
 * 每个分区一个 TextArea，内容存入 stage_contents[stage].fields[key]，
 * 自动保存（防抖），切换阶段/离开页面不丢失。
 *
 * 每一格都有自己的「AI 写这格」：四阶段共 38 个格子，原先整模块只有 1 个批量生成
 * 按钮，而提示词只要 4/2/5 个键——补一空格子的唯一路径是重跑整阶段（实测一次 3 分钟、
 * 一次 6.5 分钟，结果仍是同样那几个键）。单格请求会把「同模块已填维度」一起送上去，
 * 免得补出来的那一格和整模块自相矛盾。
 */
import React, { useEffect, useRef, useState } from 'react';
import { App, Alert, Button, Divider, Input, Modal, Tooltip } from 'antd';
import { LoadingOutlined, ReloadOutlined, ThunderboltOutlined } from '@ant-design/icons';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import StageAiGenerateButton from './StageAiGenerateButton';
import { buildIncubateContext, checkStagePrereqs } from '@/utils/incubationContext';
import { checkStageShapes, generateStageField, generateStageModule, type FieldShape } from '@/api/incubate';
import { zhErr } from '@/api/client';
import type { RoutedStage } from '@/lib/deconDimensions';

export interface FieldSection {
  /** fields key（写入 stage_contents[stage].fields[key]） */
  key: string;
  label: string;
  /** 分区提示（写什么、怎么思考） */
  hint: string;
  placeholder: string;
}

interface FrameworkFieldsPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
  stage: IncubationStageKey;
  /** 模块说明（面板头部展示） */
  note: string;
  sections: FieldSection[];
  /** 显示「AI 生成」按钮（基于前面流程内容生成各分区字段，预览确认后写入） */
  aiGenerate?: boolean;
}

/**
 * 送给模型的兄弟维度长度上限：只给"这一格定了什么"的一句话摘要。
 * 实测给到 160 字时，模型把邻居原文照抄进本格（重复从 26 字涨到 39 字）——
 * 参考信息给成长段原文，等于递抄本。
 */
const SIBLING_SNIPPET = 24;

export const FrameworkFieldsPanel: React.FC<FrameworkFieldsPanelProps> = ({
  project,
  isDark: _isDark,
  autoSave,
  stage,
  note,
  sections,
  aiGenerate = false,
}) => {
  const { message } = App.useApp();
  const fields = project.stage_contents[stage]?.fields ?? {};
  // 本地受控值（避免每个分区独立 useState 的重复样板）
  const [values, setValues] = useState<Record<string, string>>(fields);
  const valuesRef = useRef<Record<string, string>>(fields);
  valuesRef.current = values;
  const [filling, setFilling] = useState(false);

  // 当项目切换、阶段切换或外部操作（如金手指标签点击、顶栏「让 AI 补齐这一阶段」、AI 采纳）
  // 更新了 project.stage_contents[stage].fields 时，同步进本地受控状态，避免本地旧快照覆盖外部写入
  const prevProjectStageRef = useRef(`${project.project_id}:${stage}`);
  useEffect(() => {
    const incoming = project.stage_contents[stage]?.fields ?? {};
    const projectStageKey = `${project.project_id}:${stage}`;
    if (prevProjectStageRef.current !== projectStageKey) {
      prevProjectStageRef.current = projectStageKey;
      valuesRef.current = incoming;
      setValues(incoming);
      return;
    }
    // 同项目同阶段下，合并外部新增或变更的字段（如 GoldFingerPanel 点击推荐标签 / QualityCheckPanel 补齐）
    const cur = valuesRef.current;
    let changed = false;
    const merged: Record<string, string> = { ...cur };
    for (const [k, v] of Object.entries(incoming)) {
      if (v !== undefined && v !== cur[k]) {
        merged[k] = v;
        changed = true;
      }
    }
    if (changed) {
      valuesRef.current = merged;
      setValues(merged);
    }
  }, [project.project_id, stage, project.stage_contents]);
  const [fillConfirm, setFillConfirm] = useState(false);
  /** 工单 104 换线：推翻整模块重写的确认态 */
  const [pivotConfirm, setPivotConfirm] = useState(false);
  /** 设计基准说明默认折叠为单行，避免长段指南把操作按钮挤成左右两栏并占满首屏 */
  const [noteExpanded, setNoteExpanded] = useState(false);
  // 弹窗要重写的那几格：补空格与「重写未过的」走同一条整模块通道，只差在名单
  const [batchTargets, setBatchTargets] = useState<FieldSection[]>([]);
  // 每格的形状验收结果：passed=false 必须显示出来，不许"生成了就算成功"
  const [shapes, setShapes] = useState<Record<string, FieldShape | null>>({});
  const cancelFill = useRef(false);
  const fillAbort = useRef<AbortController | null>(null);
  // 单格重写有自己的中断通道：与批量共用一个 flag/controller 时，停掉一格会把
  // 正在跑的整篇一起打断（反之亦然）
  const cancelField = useRef(false);
  const fieldAbort = useRef<AbortController | null>(null);
  // 第几轮重写：轮次在前端驱动，界面上就必须看得见第几轮（否则和后端藏着 5 轮没区别）
  const [fillRound, setFillRound] = useState(0);
  const [fieldRound, setFieldRound] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  // 前置阶段缺内容：常驻写在面板上，不能只弹 3 秒 toast（否则用户只看到"点了没反应"）
  const [prereqMissing, setPrereqMissing] = useState<string[]>([]);
  const [fillError, setFillError] = useState('');
  // 用受控 Modal 而不是命令式 Modal.confirm：后者挂在 React 根之外，
  // 卸载组件带不走它（antd 要等离开动画结束才移除，动画在测试环境里根本不会跑完）。
  const [pending, setPending] = useState<FieldSection | null>(null);
  // 预览采纳（与整阶段生成同一口径）：AI 单格/批量产出先进预览，点采纳才写格子；
  // 中间重写轮次只在内存里迭代，不落库覆盖用户内容。
  const [preview, setPreview] = useState<{
    fields: Record<string, string>;
    shapes: Record<string, FieldShape | null>;
    note: string;
  } | null>(null);
  const savedPreview = (project.ai_content as Record<string, any> | undefined)?.generated_previews?.[stage];
  const [savedPreviewDismissed, setSavedPreviewDismissed] = useState(false);

  const openPreview = (fields: Record<string, string>, shapesMap: Record<string, FieldShape | null>, note: string) => {
    setPreview({ fields, shapes: shapesMap, note });
    // 预览即时落盘，刷新可恢复
    autoSave.schedule(
      {
        ai_content: {
          generated_previews: {
            ...((project.ai_content as Record<string, any> | undefined)?.generated_previews ?? {}),
            [stage]: { text: '', fields, created_at: new Date().toISOString() },
          },
        },
      },
      { flush: true },
    );
  };
  const adoptPreview = () => {
    if (!preview) return;
    // 一次 patch 写全部格子 + 清预览：逐格 flush 会并发 updateProject 互相回盖
    const nextValues = { ...valuesRef.current, ...preview.fields };
    valuesRef.current = nextValues;
    setValues(nextValues);
    setShapes((prev) => ({ ...prev, ...preview.shapes }));
    const previews = { ...((project.ai_content as Record<string, any> | undefined)?.generated_previews ?? {}) };
    delete previews[stage];
    autoSave.schedule(
      {
        stage_contents: {
          ...project.stage_contents,
          [stage]: { ...project.stage_contents[stage], fields: nextValues },
        },
        ai_content: { generated_previews: previews },
      },
      { flush: true },
    );
    setPreview(null);
    message.success('已采纳写入，可直接修改');
  };
  const discardPreview = () => {
    const previews = { ...((project.ai_content as Record<string, any> | undefined)?.generated_previews ?? {}) };
    delete previews[stage];
    autoSave.schedule({ ai_content: { generated_previews: previews } }, { flush: true });
    setPreview(null);
    message.info('已放弃这份 AI 预览，格子保持原样');
  };

  // 重进阶段也要看得见缺陷：验收态用 0-token 接口算回来。
  // 它原先只活在点击那一次的 useState 里，刷新后橙牌与「只补缺项」全部消失，
  // 用户会以为这些格子过了——缺陷从脸上消失比不报更糟。
  const restoredStage = useRef<string | null>(null);
  useEffect(() => {
    if (restoredStage.current === stage) return;
    restoredStage.current = stage;
    const filled: Record<string, string> = {};
    for (const s of sections) {
      const v = String(s.key && fields[s.key] ? fields[s.key] : '').trim();
      if (v) filled[s.key] = v;
    }
    if (Object.keys(filled).length === 0) return;
    void checkStageShapes(stage, filled)
      .then((got) => {
        setShapes((prev) => {
          const next = { ...prev };
          for (const [k, v] of Object.entries(got)) if (next[k] === undefined) next[k] = v;
          return next;
        });
      })
      .catch((e) => console.error('形状验收结果恢复失败:', e));
  }, [stage, sections, fields]);

  /** 写一格：ref 保证逐格补齐时后一格看得见前一格的值 */

  /**
   * 带最新格子内容的 project：补齐是几分钟的批量过程，组件 props 期间不刷新。
   * 若继续用点击那一刻的 project 快照，后一格看不见前一格（siblings/context 恒为空），
   * 而且那份旧快照会在整批防抖结束后把已写内容回盖（实测把刚采纳的简介擦成空）。
   */
  const liveProject = (): IncubationProject => ({
    ...project,
    stage_contents: {
      ...project.stage_contents,
      [stage]: { ...project.stage_contents[stage], fields: valuesRef.current },
    },
  });

  /** 同模块已填的其它维度：单格补写必须看得见邻居，否则写出来会打架 */
  const siblingsOf = (key: string) =>
    sections
      .filter((s) => s.key !== key && (valuesRef.current[s.key] ?? '').trim())
      .map((s) => `${s.label}：${(valuesRef.current[s.key] ?? '').trim().slice(0, SIBLING_SNIPPET)}`)
      .join('\n');

  /** 停止这一格的重写：掐掉在途请求，并挡住下一轮 */
  const stopField = () => {
    cancelField.current = true;
    fieldAbort.current?.abort();
  };

  /**
   * 「AI 写这格 / 只补缺项」：一次请求只出一轮，轮次由这里驱动。
   *
   * 为什么不在后端循环（2026-09-26 实测）：一个请求里最多打 5 次模型，
   * agnes 429 落到 nvidia 一档要 100s 上下 → 必超前端 aiClient 的 300s，
   * 界面上既没有"第几轮"、取消也按不动。
   */
  const runField = async (s: FieldSection, opts?: { revise?: boolean }) => {
    setBusy(s.key);
    setErrors((prev) => ({ ...prev, [s.key]: '' }));
    cancelField.current = false;
    const controller = new AbortController();
    fieldAbort.current = controller;
    let maxRounds = 1;
    let revise = opts?.revise === true;
    let candidate = '';
    try {
      for (let round = 1; round <= maxRounds; round += 1) {
        setFieldRound(round);
        const out = await generateStageField(
          stage,
          {
            key: s.key,
            label: s.label,
            hint: s.hint,
            placeholder: s.placeholder,
            // 回传这一版正文 + 意图：revise 时后端只补缺的那几件，不推翻已写对的
            current: candidate || (valuesRef.current[s.key] ?? '').trim(),
            revise,
            siblings: siblingsOf(s.key),
          },
          buildIncubateContext(liveProject(), stage as RoutedStage),
          controller.signal
        );
        if (cancelField.current) {
          message.info(`已停止：第 ${round} 轮的结果没有写入，这一格保持原样`);
          return;
        }
        maxRounds = Math.max(1, Number(out.max_rounds) || 1);
        candidate = out.text;
        const shapeWithRounds = { ...out.shape, rounds: round };
        if (out.shape.passed !== false) {
          openPreview({ [s.key]: candidate }, { [s.key]: shapeWithRounds },
            out.shape.criteria === false
              ? `「${s.label}」${out.text.length} 字。这格还没有可机械检查的判据，只查了字数与套话——采纳前请亲自看。`
              : `「${s.label}」${out.text.length} 字，形状检查通过。采纳后才写入格子。`);
          return;
        }
        if (round >= maxRounds) {
          openPreview({ [s.key]: candidate }, { [s.key]: shapeWithRounds },
            `「${s.label}」写了 ${round} 轮仍缺 ${out.shape.missing.length} 件：${out.shape.missing.join('、')}。可采纳后手改，或放弃。`);
          return;
        }
        revise = true;   // 下一轮只补缺的那几件，别把这一轮写对的推翻
      }
    } catch (err) {
      if (cancelField.current) {
        message.info('已停止：这一轮的结果没有写入，这一格保持原样');
        return;
      }
      console.error(`单格生成失败 stage=${stage} key=${s.key}:`, err);
      setErrors((prev) => ({ ...prev, [s.key]: zhErr(err instanceof Error ? err.message : err) }));
    } finally {
      setBusy(null);
      setFieldRound(0);
      fieldAbort.current = null;
    }
  };

  const emptySections = sections.filter((s) => !(values[s.key] ?? '').trim());
  /**
   * 已填但形状验收没过的格子。这批格子过去没有批量出口，只能一格一格点「只补缺项」，
   * 而它们最典型的缺陷恰恰是跨格逐字重复——逐格补时模型看不见别格写过什么，越改越重复。
   */
  const failedSections = sections.filter((s) => {
    const sh = shapes[s.key];
    return !!sh && sh.criteria === true && sh.passed === false && !!(values[s.key] ?? '').trim();
  });

  /**
   * 补齐空格：整模块一篇生成，重写轮次由这里一轮一轮驱动。
   *
   * 不逐格调模型（2026-09-26 两轮重写实测）：44 格问的本来就是同一批世界事实，逐格生成
   * 每格都会自己重述一遍，把邻居原文从 160 字压到 24 字反而让最大跨格重复从 26 字涨到
   * 125 字。同一篇里模型才看得见"这句前面说过"，验收反馈也是整篇一起给。
   *
   * 轮次为什么在前端而不在后端（同日实测）：5 轮塞进一个请求 = 2 节 189.8s、
   * 10 节 287.9s 后被回退链掐死（502），前端 300s 上限内根本跑不完，
   * 而且界面上既没有"第几轮"、点停止也要等整批跑完才生效。
   */
  const runBatch = async (picked: FieldSection[], opts?: { pivot?: boolean }) => {
    const pivot = Boolean(opts?.pivot);
    const targets = picked.filter((s) => sections.some((x) => x.key === s.key));
    setFillConfirm(false);
    if (targets.length === 0) return;
    // 前置没内容时后端会在调模型之前回 400：一票都不许发，
    // 否则整批 N 发死请求 0.4 秒跑完，看起来就像"按钮点了没反应"
    const missing = checkStagePrereqs(liveProject(), stage as IncubationStageKey);
    if (missing.length > 0) {
      setPrereqMissing(missing);
      return;
    }
    setPrereqMissing([]);
    setFilling(true);
    cancelFill.current = false;
    const controller = new AbortController();
    fillAbort.current = controller;
    // 不碰 busy：那是"某一格正在单格生成"的标记。批量期间借用它，
    // 会让第一格的单格按钮亮起假的「停止（第 0 轮）」（2026-09-26 浏览器实测）。
    setFillError('');
    // 轮次上限由后端随响应给出（判据同源），第一轮之前谁也不知道它是几
    let maxRounds = 1;
    const wanted = new Set(targets.map((s) => s.key));
    const candidateFields: Record<string, string> = {};
    try {
      for (let round = 1; round <= maxRounds; round += 1) {
        setFillRound(round);
        const out = await generateStageModule(
          stage,
          targets.map((s) => ({
            key: s.key,
            label: s.label,
            hint: s.hint,
            placeholder: s.placeholder,
            // 回传上一版正文：后端据此进修订模式，只改没过形状的那几节。
            // 推翻重写（pivot）时必须清空——实测带着旧稿生成，模型会逐字复读旧句，
            // "严禁照抄"这类指令压不住锚定（简介两次输出完全相同）。
            current: pivot && !candidateFields[s.key] ? '' : (candidateFields[s.key] ?? valuesRef.current[s.key] ?? '').trim(),
            revise: pivot && !candidateFields[s.key] ? false : (candidateFields[s.key] ?? valuesRef.current[s.key] ?? '').trim() !== '',
            siblings: siblingsOf(s.key),
          })),
          buildIncubateContext(liveProject(), stage as RoutedStage),
          controller.signal
        );
        if (cancelFill.current) {
          message.info(`已停止：第 ${round} 轮的结果没有写入，格子保持原样`);
          return;
        }
        maxRounds = Math.max(1, Number(out.max_rounds) || 1);
        // 只收点名的格子进候选：模型顺手重写已有格子时不许盖掉用户写的字
        const written = Object.entries(out.fields).filter(([k, v]) => wanted.has(k) && v.trim());
        for (const [k, v] of written) candidateFields[k] = v;
        const stillBad = Object.entries(out.shapes).filter(([, sh]) => sh.passed === false);
        if (out.unfilled.length === 0 && stillBad.length === 0) {
          openPreview({ ...candidateFields }, { ...out.shapes },
            `已整篇生成 ${Object.keys(candidateFields).length} 格，形状检查全部通过。采纳后才写入格子。`);
          return;
        }
        if (round >= maxRounds) {
          openPreview({ ...candidateFields }, { ...out.shapes },
            out.unfilled.length > 0
              ? `重写 ${round} 轮后仍漏 ${out.unfilled.length} 节：${out.unfilled.join('、')}（${stillBad.length} 格未过形状）。可采纳已生成的部分，或放弃。`
              : `重写 ${round} 轮后仍有 ${stillBad.length} 格未过形状。可采纳后手改，或放弃。`);
          return;
        }
      }
    } catch (err) {
      if (cancelFill.current) {
        message.info('已停止：这一篇整模块结果没有写入，格子保持原样');
        return;
      }
      console.error(`整模块生成失败 stage=${stage}:`, err);
      setFillError(zhErr(err instanceof Error ? err.message : String(err)));
    } finally {
      setFilling(false);
      setFillRound(0);
      fillAbort.current = null;
    }
  };

  const askField = (s: FieldSection) => {
    if (!(values[s.key] ?? '').trim()) {
      void runField(s);
      return;
    }
    setPending(s);
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {fillError && (
        <Alert
          type="error"
          showIcon
          closable
          onClose={() => setFillError('')}
          style={{ borderRadius: 8, fontSize: 12.5 }}
          description={`整模块生成失败：${fillError}（已写入的格子保留，未写入的仍为空）`}
        />
      )}
      {prereqMissing.length > 0 && (
        <Alert
          type="warning"
          showIcon
          closable
          onClose={() => setPrereqMissing([])}
          style={{ borderRadius: 8, fontSize: 12.5 }}
          description={
            <>
              <div>
                还没法补齐「{sections.length} 格」：前置阶段 <b>{prereqMissing.join('、')}</b> 还没有内容。
              </div>
              <div style={{ marginTop: 4, color: 'var(--ds-warning)' }}>
                这一步不会发出任何请求（后端在调模型之前就会拒），所以不会出现"点了没反应"——
                请先回到上面那个阶段填写或用 AI 生成并采纳，再回来补齐。
              </div>
            </>
          }
        />
      )}
      <div
        style={{
          borderRadius: 10,
          border: '1px solid var(--ds-border)',
          background: 'var(--ds-surface)',
          padding: '10px 14px',
          display: 'flex',
          flexDirection: 'column',
          gap: 8,
        }}
      >
        {aiGenerate && (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <StageAiGenerateButton
                project={project}
                autoSave={autoSave}
                stage={stage as 'world' | 'gold_finger' | 'characters' | 'outline'}
                onAdopted={(adopted) => {
                  // 同步本地受控值（useState 不随 props 自动刷新）
                  if (adopted) setValues((prev) => ({ ...prev, ...adopted }));
                }}
              />
              {filling ? (
                <Button
                  size="small"
                  danger
                  onClick={() => {
                    cancelFill.current = true;
                    fillAbort.current?.abort();
                  }}
                  style={{ fontSize: 12, borderRadius: 6 }}
                >
                  {/* 一轮只有一次请求：轮次是真的，没跑完就不许报进度 */}
                  {`停止（第 ${fillRound} 轮 · ${batchTargets.length} 格整篇生成中）`}
                </Button>
              ) : (
                <>
                  {emptySections.length > 0 && (
                    <Tooltip title={`只补空着的 ${emptySections.length} 格，已有字的格子不动；这 ${emptySections.length} 格由一次整篇生成写回`}>
                      <Button
                        size="small"
                        icon={<ThunderboltOutlined />}
                        onClick={() => { setBatchTargets(emptySections); setFillConfirm(true); }}
                        style={{ fontSize: 12, borderRadius: 6 }}
                      >
                        {`AI 补齐空格（${emptySections.length}）`}
                      </Button>
                    </Tooltip>
                  )}
                  {failedSections.length > 0 && (
                    <Tooltip
                      title={`这 ${failedSections.length} 格有字但没过形状检查（多为跨格逐字重复）。`
                        + '整篇一起重写才改得动：一格一格补时模型看不见别格写过什么。'}
                    >
                      <Button
                        size="small"
                        danger
                        icon={<ThunderboltOutlined />}
                        onClick={() => { setBatchTargets(failedSections); setFillConfirm(true); }}
                        style={{ fontSize: 12, borderRadius: 6 }}
                      >
                        {`AI 重写未过的格子（${failedSections.length}）`}
                      </Button>
                    </Tooltip>
                  )}
                  {/* 工单 104 换线入口：书名/卖点改了，整模块要推倒重来。
                      与"重写未过的格子"的区别在 payload：这一路把旧稿全部清空——
                      实测旧稿一进上下文就会被逐字复读，形状过了不代表内容跟得上新定位。 */}
                  <Tooltip
                    title={`把本模块 ${sections.length} 格整篇重写一遍（换线用）。旧内容不送进模型，只按书名/简介/上游设定重新写`}
                  >
                    <Button
                      size="small"
                      icon={<ThunderboltOutlined />}
                      onClick={() => { setBatchTargets(sections); setPivotConfirm(true); }}
                      style={{ fontSize: 12, borderRadius: 6 }}
                    >
                      {`推翻整模块重写（${sections.length}）`}
                    </Button>
                  </Tooltip>
                </>
              )}
            </div>
          </div>
        )}
        {note && (
          <div
            style={{
              display: 'flex',
              alignItems: noteExpanded ? 'flex-start' : 'center',
              justifyContent: 'space-between',
              gap: 10,
              paddingTop: aiGenerate ? 6 : 0,
              borderTop: aiGenerate ? '1px solid var(--ds-separator)' : 'none',
              fontSize: 12,
              lineHeight: 1.6,
              color: 'var(--ds-text-secondary)',
            }}
          >
            <span
              style={
                noteExpanded
                  ? { flex: 1, minWidth: 0 }
                  : {
                      flex: 1,
                      minWidth: 0,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }
              }
              title={note}
            >
              {note}
            </span>
            <button
              type="button"
              onClick={() => setNoteExpanded((v) => !v)}
              style={{
                flexShrink: 0,
                border: 'none',
                background: 'transparent',
                padding: 0,
                cursor: 'pointer',
                fontSize: 12,
                color: 'var(--ds-accent)',
              }}
            >
              {noteExpanded ? '收起' : '展开基准'}
            </button>
          </div>
        )}
      </div>
      {sections.map((s, i) => {
        const count = (values[s.key] ?? '').length;
        const running = busy === s.key;
        const why = errors[s.key];
        return (
          <div
            key={s.key}
            style={{
              borderRadius: 12,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-surface-card)',
              padding: '14px 16px',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6, gap: 8 }}>
              <span style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                {i + 1}. {s.label}
              </span>
              <span style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                {count > 0 && (
                  <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>{count} 字</span>
                )}
                <Tooltip
                  title={
                    count > 0
                      ? '只重写这一格，其它格子不动；写之前会先问你'
                      : '只补这一格：会带上作品上下文和本模块已填的其它维度'
                  }
                >
                  <Button
                    size="small"
                    danger={running}
                    // 进行中不能用 loading：antd 会把它变成 disabled 按钮，「停止」点了没反应
                    //（正是 #58 报的那个毛病），所以改用会转的图标，按钮仍可点。
                    icon={running ? <LoadingOutlined spin /> : count > 0 ? <ReloadOutlined /> : <ThunderboltOutlined />}
                    disabled={busy !== null && !running}
                    onClick={() => {
                      if (running) {
                        stopField();
                        return;
                      }
                      askField(s);
                    }}
                    style={{ fontSize: 12, borderRadius: 6 }}
                  >
                    {running ? `停止（第 ${fieldRound} 轮）` : count > 0 ? 'AI 重写这格' : 'AI 写这格'}
                  </Button>
                </Tooltip>
              </span>
            </div>
            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 8, lineHeight: 1.6 }}>
              {s.hint}
            </div>
            <Input.TextArea
              value={values[s.key] ?? ''}
              onChange={(e) => {
                const nextValues = { ...values, [s.key]: e.target.value };
                setValues(nextValues);
                autoSave.schedule({
                  stage_contents: {
                    ...project.stage_contents,
                    [stage]: { ...project.stage_contents[stage], fields: nextValues },
                  },
                });
              }}
              placeholder={s.placeholder}
              autoSize={{ minRows: 2, maxRows: 8 }}
              style={{
                borderRadius: 8,
                fontSize: 13,
                lineHeight: 1.7,
                background: 'var(--ds-surface-card)',
                color: 'var(--ds-text-primary)',
                borderColor: 'var(--ds-border)',
              }}
            />
            {shapes[s.key] && shapes[s.key]!.passed === false && (
              <div
                style={{
                  marginTop: 6,
                  fontSize: 12,
                  lineHeight: 1.7,
                  color: 'var(--ds-warning)',
                  background: 'var(--ds-warning-bg)',
                  border: '1px dashed var(--ds-warning-border)',
                  borderRadius: 8,
                  padding: '6px 10px',
                }}
              >
                {shapes[s.key]!.rounds >= 2
                  ? `AI 重写 ${shapes[s.key]!.rounds} 遍后仍缺 ${shapes[s.key]!.missing.length} 件：${shapes[s.key]!.missing.join('、')}`
                  : `没过形状检查，缺 ${shapes[s.key]!.missing.length} 件：${shapes[s.key]!.missing.join('、')}（这一版还没重写过）`}
                <Button size="small" type="link" style={{ fontSize: 12, padding: '0 4px' }} onClick={() => void runField(s, { revise: true })}>
                  只补缺项
                </Button>
              </div>
            )}
            {shapes[s.key] && shapes[s.key]!.passed === true && (
              <div style={{ marginTop: 6, fontSize: 11.5, color: 'var(--ds-success)' }}>形状检查通过：这件写齐了</div>
            )}
            {shapes[s.key] && shapes[s.key]!.criteria === false && (
              <div style={{ marginTop: 6, fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                这格还没有可机械检查的判据，只查了字数与套话——写得对不对仍要你亲自看。
              </div>
            )}
            {why && (
              <div
                style={{
                  marginTop: 6,
                  fontSize: 12,
                  lineHeight: 1.7,
                  color: 'var(--ds-error)',
                  background: 'var(--ds-error-bg)',
                  border: '1px solid var(--ds-error-border)',
                  borderRadius: 8,
                  padding: '6px 10px',
                }}
              >
                <span>{`AI 没写成：${why}`}</span>
                <Button size="small" type="link" style={{ fontSize: 12, padding: '0 4px' }} onClick={() => askField(s)}>
                  重试
                </Button>
              </div>
            )}
          </div>
        );
      })}
      <Divider style={{ margin: '2px 0 0', borderColor: 'var(--ds-border)' }} />
      <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
        输入自动保存，切换阶段或离开页面不丢失。每格右侧的「AI 写这格」只动这一格，不会重跑整阶段。
      </div>
      {/* 两种批量是两种意图：一个填空、一个改没过形状的老稿，文案不能共用一套 */}
      <Modal
        open={fillConfirm}
        title={
          batchTargets.some((x) => (values[x.key] ?? '').trim())
            ? `整篇重写这 ${batchTargets.length} 个没过形状的格子？`
            : `补齐这 ${batchTargets.length} 个空格子？`
        }
        okText={batchTargets.some((x) => (values[x.key] ?? '').trim()) ? '开始重写' : '开始补齐'}
        cancelText="先不动"
        onCancel={() => setFillConfirm(false)}
        onOk={() => { void runBatch(batchTargets); }}
      >
        <div style={{ fontSize: 12.5, lineHeight: 1.8 }}>
          {`这一批要整篇重写 ${batchTargets.length} 格：${batchTargets.map((x) => x.label).join('、')}。`}
          名单外的格子原样不动；写成一篇而不是逐格，是因为同一次调用里模型看得见别格写过什么，
          跨格重复才压得下来。一轮没过的格子会自动再来一轮，每轮之间都能停。
        </div>
      </Modal>
      {/* 工单 104 换线：这一路的关键不是"再点一次"，而是旧稿不送进模型 */}
      <Modal
        open={pivotConfirm}
        title={`推翻整模块重写这 ${batchTargets.length} 格？`}
        okText="开始重写"
        cancelText="先不动"
        onCancel={() => setPivotConfirm(false)}
        onOk={() => { setPivotConfirm(false); void runBatch(batchTargets, { pivot: true }); }}
      >
        <div style={{ fontSize: 12.5, lineHeight: 1.8 }}>
          {`这会覆盖 ${batchTargets.length} 格的现有内容：${batchTargets.map((x) => x.label).join('、')}。`}
          <b>旧内容不送进模型</b>——实测带着旧稿重生成，即使提示词写了"严禁照抄"，
          模型仍会逐字复读旧句（同一请求两次输出完全相同）。这一轮只按书名、简介和上游设定重新写。
          一轮一次调用，没过形状会自动再来一轮，每轮之间都能停。
        </div>
      </Modal>
      {savedPreview?.fields && !preview && !savedPreviewDismissed && (
        <Alert
          type="info"
          showIcon
          style={{ borderRadius: 8, fontSize: 12.5 }}
          message="有一份上次未采纳的 AI 预览（刷新恢复）"
          action={
            <span style={{ display: 'inline-flex', gap: 6 }}>
              <Button size="small" type="primary" onClick={() => setPreview({ fields: savedPreview.fields, shapes: {}, note: '上次未采纳的 AI 预览，采纳后才写入格子。' })}>
                查看预览
              </Button>
              <Button size="small" onClick={() => { setSavedPreviewDismissed(true); discardPreview(); }}>
                放弃
              </Button>
            </span>
          }
        />
      )}
      <Modal
        open={preview !== null}
        title="AI 生成预览（采纳后才写入）"
        okText="采纳写入"
        cancelText="放弃这份"
        onOk={adoptPreview}
        onCancel={discardPreview}
        width={640}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, maxHeight: '60vh', overflowY: 'auto' }}>
          {preview?.note && <div style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>{preview.note}</div>}
          {Object.entries(preview?.fields ?? {}).map(([k, v]) => (
            <div key={k} style={{ border: '1px solid var(--ds-border)', borderRadius: 8, padding: '8px 10px' }}>
              <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 4 }}>
                {sections.find((x) => x.key === k)?.label ?? k}
                {preview?.shapes[k]?.passed === false && (
                  <span style={{ color: 'var(--ds-warning)', fontWeight: 400 }}>（未过形状：缺 {preview.shapes[k]!.missing.join('、')}）</span>
                )}
              </div>
              {(values[k] ?? '').trim() && (
                <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginBottom: 4, whiteSpace: 'pre-wrap' }}>
                  现有：{(values[k] ?? '').slice(0, 200)}
                </div>
              )}
              <div style={{ fontSize: 13, lineHeight: 1.7, whiteSpace: 'pre-wrap' }}>{v}</div>
            </div>
          ))}
        </div>
      </Modal>
      <Modal
        open={pending !== null}
        title={`覆盖这一格「${pending?.label ?? ''}」？`}
        okText="确认覆盖"
        cancelText="保留我写的"
        onCancel={() => setPending(null)}
        onOk={() => {
          const s = pending;
          setPending(null);
          if (s) void runField(s);
        }}
      >
        <div style={{ fontSize: 12.5, lineHeight: 1.8 }}>
          {`里面已经有 ${pending ? (values[pending.key] ?? '').trim().length : 0} 字你写的内容。AI 只重写这一格，其它格子不动；写完仍可继续改。`}
        </div>
      </Modal>
    </div>
  );
};

export default FrameworkFieldsPanel;

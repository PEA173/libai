/**
 * WorldViewPanel - 世界观模块（世界认知与叙事系统设计，确认版设计基准）
 *
 * 九项结构（方案文档一~十九）：
 *   1 世界认知核心 / 2 核心差异变量 / 3 世界观铁则 / 4 三层世界设定 /
 *   5 世界规则与剧情绑定 / 6 世界与主角绑定 / 7 社会运行与生活落地 /
 *   8 世界观演化与留白 / 9 世界观自检
 * 内容存入 stage_contents.world.fields[key]（fields 型阶段，自动保存）。
 *
 * V22.19 深化（Phase 5）：
 * - 铁则关联接口：展示铁则需要过检的关联模块（联动重检表派生，不自动改写）；
 * - AI 自检入口：一键调用统一 AI 助手做世界观自检（分析/建议/候选）；
 * - L0-L3 检测接口：机械可判部分（铁则缺失/过少）立即展示；语义冲突待 AI 授权（规则 168）。
 */
import React, { useCallback, useState } from 'react';
import { App as AntdApp, Button, Spin, Tag, Divider } from 'antd';
import { SafetyCertificateOutlined, LinkOutlined, RobotOutlined } from '@ant-design/icons';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { FrameworkFieldsPanel } from './FrameworkFieldsPanel';
import type { FieldSection } from './FrameworkFieldsPanel';
import { runAssistant, type AssistantResult } from '@/api/incubate';
import { checkIronRuleConflicts, ironRuleLinkages, splitIronRules } from '@/utils/conflictCheck';

const NOTE =
  '设计基准：世界观 = 人对世界的根本认知、解释方式与价值秩序。允许使用成熟世界模板（武侠→金庸/古龙/梁羽生，同模板≠故事相同），真正需要创新的是：核心认知、差异变量、推演结果，以及它与人物、金手指、剧情的绑定方式。不要求一次完成、不要求绝对自洽——核心逻辑必须稳定，边缘细节允许留白。设定必须服务故事：世界规则要能制造冲突、机会、限制与爽点，并渗透进社会与生活。';

export const SECTIONS: FieldSection[] = [
  {
    key: 'cognition',
    label: '世界认知核心',
    hint: '作者认为这个世界「到底是什么」：不是世界里有几个国家，而是这个世界的人如何理解自己所处的现实。提炼：核心世界观命题 / 核心认知 / 价值判断 / 世界解释方式。例：「君权神授」是权力合法性的解释方式；「所有超凡力量都必须付出生命代价」背后是「力量从来不是免费的」。',
    placeholder: '这个世界的人如何理解现实？核心命题、价值判断是什么？',
  },
  {
    key: 'core_variable',
    label: '核心差异变量（单一变量推演）',
    hint: '单一变量推演法：成熟模板 → 找到一个核心变量 → 植入反常识变化 → 向社会/人物/剧情全面推演。例：传统修仙 + 灵气有毒 → 修炼越快死得越快 → 社会压制修炼速度 → 宗门评价体系改变 → 延缓侵蚀的资源成为核心财富 → 主角免疫毒性 → 巨大不对称优势 → 世界真实矛盾出现。｜必须三件齐：①成熟模板名 ②一句反常识改动（写「如果…就与常识相反」）③至少两步推演后果（A→B→C）。缺一按未填完处理。',
    placeholder: '基础模板是什么？核心变量是什么？推演链条走到哪一步？',
  },
  {
    key: 'iron_rules',
    label: '世界观铁则（至少 3 条，建议 3–5 条）',
    hint: '世界观的「宪法」。之后每一个新设定、新剧情、新能力都必须经过「是否违反铁则？」检查。例：灵气总量守恒 / 穿越者身份暴露会被世界意志抹杀 / 任何高阶力量都会产生对应代价。',
    placeholder: '铁则1、铁则2、铁则3…（每条一行）',
  },
  {
    key: 'three_layers',
    label: '三层世界设定',
    hint: '核心层（开书前必须确定：核心铁则 / 核心力量与运行规则 / 主线直接相关的核心势力 / 主角初始活动区域 / 主线必需设定）；扩展层（剧情走到哪里，设定补到哪里：门派、风俗、资源、制度、地方规则）；留白层（故意不写死：海外大陆、上古秘境、未知文明、顶级势力底牌、远期历史、最终世界真相）。',
    placeholder: '核心层（必须）/ 扩展层（随剧情生长）/ 留白层（保持未知）',
  },
  {
    key: 'rule_story_binding',
    label: '世界规则与剧情绑定',
    hint: '世界观必须制造剧情，而不是只提供背景。每条重要规则判断：能不能制造冲突/机会？能不能改变利益关系、推动人物选择、形成爽点？黄金判断标准：删掉这个设定，主线与核心爽点完全不受影响 → 很可能是无效世界设定。',
    placeholder: '每条规则制造什么冲突？带来什么机会？',
  },
  {
    key: 'protagonist_binding',
    label: '世界与主角绑定',
    hint: '世界规则 → 主角困境 → 金手指 → 主角优势 → 剧情推进。世界规则既是主角最大的限制环境，也是最大的优势来源，每次升级都在强化这一矛盾。例：所有人只能修炼一种属性 ↔ 主角金手指可多属性同修。与金手指、核心人设、主线大纲形成真正闭环。｜必须同时给出：这条规则压在主角身上的限制 + 只有他能用的例外 + 由此产生的第一个具体困境事件（有时间地点物件）。',
    placeholder: '世界规则如何成为主角的困境与优势来源？',
  },
  {
    key: 'society_life',
    label: '社会运行与生活落地',
    hint: '回答「普通人怎么生活」：衣/食/住/行/商业/货币/法律/教育/职业/阶层/民俗/宗教/节日/娱乐/交通。世界规则在日常生活中的可见投影（高武世界普通人用妖兽拉车；修仙世界客栈存在禁飞区），让世界有生活呼吸感——即使主角不在场，世界也仍在运行。｜必须落到一个普通人的日常：他做什么谋生、什么东西贵或稀缺、守什么规矩、违反了会怎样，并给一个可观察物件或数字。只写「社会动荡」视为空。',
    placeholder: '规则如何重塑社会与普通人生活？',
  },
  {
    key: 'evolution_blank',
    label: '世界观演化与留白',
    hint: '核心层/扩展层/留白层三层推进，不逼作者全部填满（避免设定过度生产）。例：主角还在新手村时，当前区域设定完成即可，海外大陆/远古文明/终极势力 = 留白。留白给后期剧情、爽点、反转留空间。｜必须三段：①已确定不可改的 1-2 条 ②明确留白的区域≥2 处 ③每处留白写何时回收（到第几阶段才揭）。',
    placeholder: '当前剧情走到哪？哪些区域保持留白？',
  },
  {
    key: 'power_ladder',
    label: '力量层级与升级刻度',
    hint: '把升级写成可数的刻度：5-9 个核心层级，相邻高阶的落差要能说清（常见约十倍），越级必须付代价。检验标准：读者不翻原文能否说出前三级的名称与差别。每级给一个可见标志（服饰/纹章/称谓/数据）。',
    placeholder: '层级名称 + 落差 + 越级代价 + 可见标志',
  },
  {
    key: 'self_check',
    label: '世界观自检（五大死局）',
    hint: '① 设定混乱/前后矛盾 → 核心铁则 + 三层体系；② 自嗨设定/剧情无用 → 删除测试 + 剧情绑定；③ 开篇设定过载 → 最小必要信息 + 剧情解锁；④ 模板化/缺少核心差异 → 核心差异变量 + 单一变量推演；⑤ 世界空洞/可替代 → 生活化落地 + 社会规则渗透。｜必须逐条回答五个死局（设定同质化 / 变强无代价 / 规则可随意改 / 世界不压迫主角 / 设定与剧情无关），每条写「通过或不通过 + 一句依据」。',
    placeholder: '对照五大死局自查：当前设定是否全部通过？',
  },
];

interface WorldViewPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

export const WorldViewPanel: React.FC<WorldViewPanelProps> = ({ project, isDark, autoSave }) => {
  const { message: messageApi } = AntdApp.useApp();
  const [checking, setChecking] = useState(false);
  const [selfCheck, setSelfCheck] = useState<AssistantResult | null>(null);

  const fields = project.stage_contents.world?.fields ?? {};
  const ironRules = fields.iron_rules ?? '';
  const ruleCount = splitIronRules(ironRules).length;

  /** 关联模块内容（供 L0-L3 待检登记与 AI 自检上下文） */
  const moduleText = useCallback(() => {
    const parts: string[] = [];
    for (const stage of ['gold_finger', 'characters', 'outline'] as const) {
      const f = project.stage_contents[stage]?.fields ?? {};
      const joined = Object.values(f)
        .filter((v) => v && v.trim())
        .join('；');
      if (joined) parts.push(`${stage}：${joined}`);
    }
    return parts.join('\n');
  }, [project.stage_contents]);

  /** AI 世界观自检（统一助手，输出分析/建议/候选） */
  const handleSelfCheck = useCallback(async () => {
    const content = [
      `世界观：${Object.values(fields)
        .filter((v) => v && v.trim())
        .join('\n')}`,
      moduleText(),
    ].join('\n\n');
    if (!content.trim()) {
      messageApi.warning('世界观内容为空，请先填写九项结构');
      return;
    }
    setChecking(true);
    setSelfCheck(null);
    const res = await runAssistant('world', content, 'analyze');
    setSelfCheck(res);
    setChecking(false);
  }, [fields, moduleText, messageApi]);

  const l0Items = checkIronRuleConflicts({ ironRules, modules: {} }).filter((i) => i.status !== 'pending');
  const linkages = ironRuleLinkages();

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <FrameworkFieldsPanel
        project={project}
        isDark={isDark}
        autoSave={autoSave}
        stage="world"
        note={NOTE}
        sections={SECTIONS}
        aiGenerate
      />

      {/* 铁则关联接口 + AI 自检入口 */}
      <section
        style={{
          borderRadius: 12,
          border: '1px solid var(--ds-border-light)',
          background: 'var(--ds-surface)',
          padding: '14px 16px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
          <SafetyCertificateOutlined style={{ color: 'var(--ds-primary)' }} />
          <span style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--ds-text-primary)' }}>
            铁则冲突检测与 AI 自检
          </span>
          <Tag color={ruleCount >= 3 ? 'green' : 'red'} style={{ margin: 0, fontSize: 11 }}>
            铁则 {ruleCount} 条{ruleCount >= 3 ? ' ✓' : '（<3 条）'}
          </Tag>
          <span style={{ flex: 1 }} />
          <Button
            size="small"
            icon={<RobotOutlined />}
            loading={checking}
            onClick={handleSelfCheck}
            style={{ fontSize: 12 }}
          >
            AI 世界观自检
          </Button>
        </div>

        {/* L0 机械检测结果 */}
        {l0Items.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 8 }}>
            {l0Items.map((it, i) => (
              <div
                key={i}
                style={{
                  fontSize: 12,
                  color: 'var(--ds-error)',
                  background: 'var(--ds-error-bg, var(--ds-fill-quaternary))',
                  borderRadius: 8,
                  padding: '6px 10px',
                }}
              >
                [L0] {it.message}
              </div>
            ))}
          </div>
        )}

        {/* 铁则关联模块 */}
        {linkages.length > 0 && (
          <div style={{ display: 'flex', alignItems: 'flex-start', gap: 7, fontSize: 12, color: 'var(--ds-primary)', marginBottom: 8 }}>
            <LinkOutlined style={{ fontSize: 11, marginTop: 3 }} />
            <span>
              铁则关联（过检范围）：{linkages.map((l) => l.label).join('、')}
              <span style={{ opacity: 0.65 }}> · {linkages[0]?.note}</span>
              <span style={{ opacity: 0.6, display: 'block', marginTop: 2 }}>
                L1-L3 语义冲突判定规则冻结中，后续接入 AI 判定（不自动改写任何模块）
              </span>
            </span>
          </div>
        )}

        {/* AI 自检结果（分析/建议/候选 分区） */}
        {checking ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
            <Spin size="small" /> AI 正在自检世界观…
          </div>
        ) : selfCheck ? (
          <div style={{ fontSize: 12, lineHeight: 1.7, color: 'var(--ds-text-primary)', whiteSpace: 'pre-line', background: 'var(--ds-card-bg, var(--ds-fill-quaternary))', borderRadius: 8, padding: '8px 10px' }}>
            {selfCheck.analysis && <div>【AI分析】{selfCheck.analysis}</div>}
            {selfCheck.advice && <div style={{ marginTop: 4 }}>【AI建议】{selfCheck.advice}</div>}
            {selfCheck.candidates.length > 0 && (
              <div style={{ marginTop: 4 }}>【AI候选】{selfCheck.candidates.map((c, i) => `${i + 1}. ${c}`).join('\n')}</div>
            )}
            {selfCheck.degraded && (
              <div style={{ marginTop: 4, fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                （AI 服务暂不可用，以上为降级输出）
              </div>
            )}
          </div>
        ) : null}

        <Divider style={{ margin: '8px 0 0', borderColor: 'var(--ds-separator)' }} />
        <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 6 }}>
          铁则冲突判定规则 v1.0（L0-L3）为冻结契约：当前仅机械判定铁则缺失/过少；语义冲突检测接口已保留，等授权后接入。
        </div>
      </section>
    </div>
  );
};

export default WorldViewPanel;

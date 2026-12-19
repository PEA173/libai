/**
 * OutlinePanel - 主线大纲模块（确认版完整定义）
 *
 * 主线大纲不是「剧情简介」，它回答：这个故事如何持续向前发展？
 * 8 项结构（确认版文档十二~十九）：
 * 故事起点 / 核心目标 / 核心冲突 / 主线驱动力 / 故事阶段 /
 * 关键剧情节点 / 因果链 / 最终方向。
 * 最重要原则：因果推动，而非作者推动。后续正式创作阶段再逐级拆：
 * 主线 → 卷 → 篇章 → 事件 → 章节 → 正文。
 */
import React from 'react';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import FrameworkFieldsPanel, { type FieldSection } from './FrameworkFieldsPanel';

interface OutlinePanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

export const SECTIONS: FieldSection[] = [
  {
    key: 'starting_point',
    label: '故事起点',
    hint: '明确：主角是谁 / 处于什么位置 / 遇到什么问题 / 为什么必须行动。必须与世界观、金手指、核心人设同时成立。',
    placeholder: '开篇三章内读者看到什么？',
  },
  {
    key: 'main_goal',
    label: '核心目标',
    hint: '至少区分：短期目标 / 中期目标 / 长期目标 / 最终目标。不能一开始只有「我要成神」，必须能不断转换成具体行动目标。',
    placeholder: '短期到最终的目标分层，以及各自的行动化表达…',
  },
  {
    key: 'core_conflict',
    label: '核心冲突',
    hint: '包括：主角想要什么 / 什么东西阻止他 / 为什么阻止 / 双方为什么无法妥协。如果核心冲突可以轻易通过一句话解决，主线通常不够强。｜必须四件齐：主角要什么 / 什么在阻止 / 为什么阻止 / 双方为什么不能各退一步；并说明为什么不能一句话解决。',
    placeholder: '全书最根本的冲突来源…',
  },
  {
    key: 'driving_force',
    label: '主线驱动力',
    hint: '为什么下一章还要继续？为什么下一卷还要继续？为什么主角不能停下来？来源可以是：目标 / 危机 / 秘密 / 复仇 / 利益 / 责任 / 时间限制 / 世界危机 / 关系 / 未知真相。｜必须各写一句：主角为什么停不下来 + 读者为什么要点开下一章；且落到 目标/危机/秘密/复仇/责任/时限/世界危机/未知真相 中的具体一种并给事件。',
    placeholder: '读者追下去、主角停不下来的原因是什么？',
  },
  {
    key: 'development_stages',
    label: '故事阶段',
    hint: '先不直接进入几十卷几十章，先设计：开局 → 第一次成长 → 第一次重大转折 → 中期扩大 → 核心真相 → 最终冲突。每个阶段需要：目标 / 主要冲突 / 关键事件 / 阶段结果 / 下一阶段动力。｜必须按档写：开局→第一次成长→第一次重大转折→中期扩大→核心真相→最终冲突；每档四件：目标 / 主要冲突 / 阶段结果 / 进入下一档的动力。',
    placeholder: '阶段划分与每阶段的递进动力…',
  },
  {
    key: 'key_nodes',
    label: '关键剧情节点',
    hint: '每个节点至少回答：发生什么？谁参与？为什么发生？主角做了什么？造成什么后果？改变了什么？尤其要求：后果必须真实存在——重大事件不能下一章恢复原状，剧情要有累计效应。',
    placeholder: '哪些节点是读者非看不可的？后果是什么？',
  },
  {
    key: 'causal_chain',
    label: '因果链',
    hint: '主线检查：事件A 因为 → 事件B 导致 → 事件C 迫使 → 事件D。而不是「作者想写A → 突然B → 突然C」。主线最重要的就是：因果推动，而非作者推动。｜必须用「A 因为…导致 B…迫使 C…」句式连起≥4 个事件；任何一环写成「然后/接着/后来」即判为作者推动而非因果推动。',
    placeholder: '从起点到终点，事件之间的因果链条…',
  },
  {
    key: 'payoff_rhythm',
    label: '爽点节奏刻度',
    hint: '「节奏」是平台审核明写的判断项。按刻度写：每章至少一个可感知的小爽点（信息差兑现 / 小打脸 / 新筹码），3-5 章一次中等冲突结算，卷末一次大高潮。写清前三章各给什么，以及读者「决定要不要看下一章」的那一行落在哪。｜必须三档各一例：每章小爽点属于哪类（信息差兑现/小打脸/新筹码）+ 3-5 章一次的中等冲突结算 + 卷末大高潮；并写明前三章各自给读者什么。',
    placeholder: '每章小爽点 / 3-5 章中结算 / 卷末大高潮，各举一例…',
  },
  {
    key: 'toxicity_list',
    label: '毒点与劝退清单',
    hint: '把已知会掉读者的写法逐条列出并写明规避动作：慢热几章、注水点、无底线原谅敌人、主角双商掉线、设定大段倾倒、感情线悬空。每条必须回答「在哪一段会发生 + 怎么避免」，只写「避免毒点」等于没写。',
    placeholder: '毒点 → 会出现在哪一段 → 规避写法…',
  },
  {
    key: 'foreshadow_ledger',
    label: '伏笔埋-收登记表',
    hint: '必须：每条伏笔三段齐（出现位置/计划回收位置/状态）；孵化期不要求填满，但每条写 出现位置 / 计划回收位置 / 当前状态（未埋·已埋未收·已收）。至少登记主线级 3 条与卷级 3 条，正式写作时这张表会换成伏笔台账。',
    placeholder: '伏笔｜埋在哪｜收在哪｜状态…',
  },
  {
    key: 'final_direction',
    label: '最终方向',
    hint: '故事最终走向何方？结局基调（圆满/开放/悬念）与主线收束方式。｜必须三件：结局基调（圆满/开放/悲剧/悬念）+ 主线矛盾以什么方式收束 + 最后一个大爽点落在哪个事件上。',
    placeholder: '故事如何收束、最终方向是什么…',
  },
];

export const SHORT_SECTIONS: FieldSection[] = [
  {
    key: 'starting_point',
    label: '开篇切入与导语承接',
    hint: '第 1 节紧接开篇导语：如何用 600~1000 字把极端冲突落地成具体对话与现场动作，绝不水背景介绍。',
    placeholder: '承接导语后的第一个现场画面与正面交锋…',
  },
  {
    key: 'core_conflict',
    label: '核心矛盾与情绪拉扯',
    hint: '整篇短篇围绕的单一主冲突：主角被逼到什么绝境、准备怎么反制或脱身。',
    placeholder: '写清核心矛盾与每 2~3 节递进一次的情绪张力…',
  },
  {
    key: 'main_goal',
    label: '中段付费卡点与核心反转',
    hint: '知乎盐选/番茄短篇的黄金卡点在全文 35%~45%：这里必须有一次颠覆认知的揭秘或初次反杀，把读者死死勾住。',
    placeholder: '第 1 次大反转（付费卡点）+ 第 2 次终局底牌反转…',
  },
  {
    key: 'development_stages',
    label: '纯数字分节节拍表（1 / 2 / 3…）',
    hint: '按目标字数档位列出每节推进要点（无章节标题，纯数字节号 1、2、3…，每节 600~1000 字，高密度对话 + 短句节奏）。',
    placeholder: '1：现场矛盾爆发\n2：对手步步紧逼\n3：主角暗中取证/设局\n4：初次反杀与反转…',
  },
  {
    key: 'final_direction',
    label: '高潮清算与情绪闭环结局',
    hint: '短篇结局必须干脆利落：反派自食恶果/当众社死，主角彻底抽身或完成情感闭环，拒绝圣母原谅与仓促烂尾。',
    placeholder: '终局清算场面 + 收尾余韵一句…',
  },
];

export const OutlinePanel: React.FC<OutlinePanelProps> = ({ project, isDark, autoSave }) => {
  const isShort = project.blueprint?.story_length === 'short';
  return (
    <FrameworkFieldsPanel
      project={project}
      isDark={isDark}
      autoSave={autoSave}
      stage="outline"
      note={
        isShort
          ? '短篇节拍大纲 = 直接服务于第 4 步完整短篇成稿（不拆卷、不拆长篇章节）。按纯数字节号 1、2、3… 排清每节的事件推进、信息差反转与情绪落点。'
          : '主线大纲 = 这个故事如何持续向前发展：起点、目标、冲突、驱动力、阶段、节点、因果链与最终方向。最重要的原则是因果推动而非作者推动。后续正式创作时再逐级拆解：主线 → 卷 → 篇章 → 事件 → 章节 → 正文。'
      }
      sections={isShort ? SHORT_SECTIONS : SECTIONS}
      aiGenerate
    />
  );
};

export default OutlinePanel;

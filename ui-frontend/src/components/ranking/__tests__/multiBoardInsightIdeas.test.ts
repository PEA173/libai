// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import { extractFirstTopicFromReport, extractInsightIdeas } from '../MultiBoardInsightModal';

const NEW_REPORT = `## 核心结论

- 都市脑洞仍是供给最稳的题材。[A1]

## 可切入的选题

### 脑洞一｜类型：都市脑洞
- 暂定书名：《规则之外》
- 一句话梗概：社畜获得每天改写一条公司规则的能力，却发现规则会反噬执行者。
- 核心冲突：用规则对抗规则，越接近权力中心反噬越重。
- 开篇钩子：主角第一天改掉打卡规则，全公司的人却忘了自己上过班。
- 世界观方向：近未来都市，所有公司规则由一套隐形系统维护。
- 金手指/核心爽点：每天改写一条规则，但必须自己先遵守一次。
- 核心人设方向：胆小怕事的社畜，被迫成为规则漏洞的利用者。
- 主线走向：从自保到掀桌，最终查出规则系统的真正维护者。
- 目标读者/平台适配：番茄男频，25-35 岁职场读者。
- 关键标签：都市脑洞、规则怪谈、职场逆袭
- 差异化理由：把职场爽点写成规则博弈，不靠无脑打脸。

### 脑洞二｜类型：悬疑推理
- 暂定书名：《第七位证人》
- 一句话梗概：每次庭审都会多出一位不存在的证人。
- 核心冲突：相信证据还是相信记忆。
- 开篇钩子：主角在监控里看到自己站在证人席，但他从未去过法院。
- 世界观方向：现代都市，司法系统被一套记忆修正技术渗透。
- 金手指/核心爽点：能看见被删改的记忆碎片。
- 核心人设方向：有记忆缺陷的年轻律师。
- 主线走向：翻案与自证交织，最终揭开记忆修正计划。
- 目标读者/平台适配：番茄女频悬疑，20-30 岁。
- 关键标签：悬疑推理、记忆反转、律政
- 差异化理由：律政程序与记忆诡计结合，反转有证据链。

## 短剧改编分析

- 略
`;

describe('AI 解读脑洞解析', () => {
  it('解析 3~5 个结构化脑洞的字段', () => {
    const ideas = extractInsightIdeas(NEW_REPORT);
    expect(ideas).toHaveLength(2);
    expect(ideas[0]).toMatchObject({
      index: 1,
      type: '都市脑洞',
      title: '规则之外',
      goldenFinger: '每天改写一条规则，但必须自己先遵守一次。',
    });
    expect(ideas[0].keyTags).toEqual(['都市脑洞', '规则怪谈', '职场逆袭']);
    expect(ideas[1].type).toBe('悬疑推理');
    expect(ideas[1].title).toBe('第七位证人');
  });

  it('第一条选题优先取结构化脑洞', () => {
    expect(extractFirstTopicFromReport(NEW_REPORT)).toEqual({
      title: '规则之外',
      intro: '社畜获得每天改写一条公司规则的能力，却发现规则会反噬执行者。',
    });
  });

  it('老报告没有 ### 脑洞时回退旧解析，不破坏创建流程', () => {
    const oldReport = '## 可切入的选题\n\n**选题一：《旧书》**\n\n核心卖点是情绪钩子足够直给，开篇就有强冲突。\n\n## 提醒\n';
    expect(extractInsightIdeas(oldReport)).toEqual([]);
    expect(extractFirstTopicFromReport(oldReport).title).toBe('旧书');
  });
});

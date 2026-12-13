# 技能正文质量 A/B 验证报告（2026-12-13 04:28 ~ 05:00）

> 用户授权「全开，62 次调用，qoder 盲标一起授权」。主 62 次已全部执行、0 失败；**qoder 本机不可用，未执行 qoder 盲标**，详见第六节。
> **要讲清"这测的到底是什么"，先看 `技能正文AB测试说明-20261213.md`**（同目录，大白话版：测什么/不测什么/22 道题/怎么判/结论/局限/复现命令）。本文件是逐轮明细与证据。
> 方案：`docs/技能正文质量AB方案-20261213.md`。脚本：`scripts/run_ab.py`、`scripts/make_blind.py`。原始输出：`raw/`（62 份）、`blind/`（62 份匿名）、`blind_scores.json`、`mapping.json`、`metrics.csv`、`errors.jsonl`、`logs/run-ab.log`。

## 一、结论（先给判定）

| 假设 | 门槛（方案预先写死） | 实测 | 判定 |
|---|---|---|---|
| H1：新六要素正文优于旧空壳 | 主 18 case 中 B 胜或平 ≥14；无硬失败 | **14/18**（12 胜 2 平 4 负）；22 case 合计 18/22 | **勉强 PASS**（刚好压线，且 4 个负例集中在 3 个技能） |
| H2：执行指令版 B' 不降质且省 token | B' 盲评不低于 B，且 prompt token 中位数降 ≥30% | 盲评 8 胜 7 平 7 负（优于 B 但不满足「全面不低于」）；token 降幅中位数 **28.2%**，仅 3/18 达 30% | **FAIL**（两项门槛都差一点） |

**落地决定**：保持当前 B（六要素正文）不动，不做全量精简改造；但 H1 的 4 个负例必须单独处理（第五节）。H2 的 B' 只在收益明确的技能上局部采用，不整体切换。

## 二、执行事实

- 调用 62 次：`gate1` 36（18 主 case × A/B）+ `gate1b` 8（4 审稿 case × A/B）+ `gate2` 18（18 主 case × B'），`errors.jsonl` 为空。
- 模型：`nvidia/nemotron-3.5-lightning-30b-a3b`（provider=nvidia，显式指定，避免跨商回退）；temperature=0.7、top_p=0.9、seed=20261213、`use_cache=False`、`skip_auto_injection=True`、`no_fallback=True`。
- 消耗：prompt 28,918 + completion 22,392 = **51,310 token**，与方案预算（105k–160k）相比显著更低（NVIDIA 每次输出较短）。
- 中途一次中断：Gate1b 的 A 版备份文件缺失（`review_de_ai` / `review_chief_editor` 不在当批 29 份备份里）。已从 `git show HEAD:skills/...` 恢复这两份旧正文；加 `--resume` 后续跑 26 次，**Gate1 的 36 份输出未重跑、未重复计费**。
- 盲评：62 份输出匿名为 1/2/3（`mapping.json` 在评分完成后才打开），四维各 1–3 分（事实契约 / 可执行 / 不啰嗦 / 格式合规），逐条理由在 `blind_scores.json`。

## 三、机器指标（自动）

| 指标 | 结果 |
|---|---|
| `META_LEAK`（输出含"何时用/开始前读什么/模板脚本"等维护字样） | **0** |
| `PLACEHOLDER_LEFT`（残留 `{directive}` / `{focus}`） | **0** |
| `INVALID_JSON` | 3：`review_de_ai__c2/A`、`review_chief_editor__c2/A`、`review_chief_editor__c2/B` |
| `FIELD_DRIFT` | 8，**全部发生在 A 版**（旧空壳没有字段定义，模型的输出字段全靠猜）：recall/understanding/translator/evaluator 四技能各 2 个 case；B 版 0 漂移 |
| 审稿凑数 | `review_de_ai__c2`（干净正文）：A 有 1 条 finding、B 0 条 → **B 未凑问题**，判据生效 |
| prompt token 中位数 | A 122–256、B 554–834、B' 392–620；B/A ≈ 3–5 倍，B' 比 B 降 25–34%（中位 28.2%） |

**最关键的一条**：8 处字段漂移全在 A 版、B 版为 0。这是 H1 勉强 PASS 的主要支撑——旧空壳确实让模型猜输出契约，新正文把字段写进 system 后稳定了。

## 四、盲评揭盲结果

主 18 case：B 胜 12、平 2、负 4。审稿 4 case：B 胜 1、平 3。按技能看：

| 技能 | A → B → B' | 判断 |
|---|---|---|
| `inspiration_recall_ranker` | 6 → 12 → 11 | B 稳定输出 `results`；A 猜成 id→序号 |
| `inspiration_understanding` | 5 → 10 → 11 | B 保持八字段；无证据时给空数组与 0 置信 |
| `inspiration_translator` | 4/5 → 12 → 12/9 | B 字段合规；A 漂移成 `system/mode` |
| `narrative_chapter_evaluator` | 4 → 12 → 12 | B 稳定七字段；A 漂移成 `assessment/strengths` |
| `ai_polish_editor` | 5/5 → 9/6 → 12/12 | **B' 明显优于 B**：B 仍有"照抄原文+说明"，B' 直接给修后正文 |
| `ai_optimize_editor` | 5/6 → 8/4 → 8/7 | **B 在 c2 输给 A**：输出出现错字"甃钥匙"和重复句 |
| `agent_plan_expert_persona` | 8/12 → 7/9 → 11/9 | **B 两例都输给 A**：B 混入"作为专家级智能体…我将为您交付"客套 |
| `group_chat_summary` | 12/8 → 9/9 → 11/12 | c1 B 输给 A（A 三条结构更清楚） |
| `novel_creation_output_only` | 12/9 → 12/9 → 12/12 | 三版都只给内容本身，B' 略好 |

## 五、H1 的 4 个负例（必须处理）

1. `ai_optimize_editor__c2`：B 输出错字与重复句。属模型采样波动，**不是正文缺陷**；但正文字数（604）没防住，建议在正文「完成后怎么检查」加一条「交付前复读，发现错别字或重复短语先改正」。
2. `agent_plan_expert_persona__c1/c2`：B 输出开场客套。这**是正文缺陷**——我写的正文里有「专注交付高水准实际产物」这类身份描述，模型把它演成客套。建议把角色句改成祈使句「直接交付成果物，不写开场说明」。
3. `group_chat_summary__c1`：B 输在三条结构被压成一段。A 的旧正文恰好写了「2-3 句」，B 的六要素版把这条藏在步骤里、被长文稀释。建议把「2–3 句 / ≤150 字」提到正文首句。

## 六、qoder 盲标：未执行（UNVERIFIED）

- 本机没有 qoder CLI、安装目录或连接器；项目文档里 qoder 只是外部 IDE 的提法，不是可调用接口。
- 替代交叉模型也不可用：Gemini 3.8 Flash 502、Agnes 401、77625 custom 401、NVIDIA super 已被回收、本地 Ollama 未运行。
- 因此**没有交叉模型评分**。盲评只有我一人（匿名、逐条理由），全部结果标 `UNVERIFIED-交叉验证缺失`，等你裁定是否接受，或提供可用的 qoder 通道后补跑。
- 我没有把任何模型冒充 qoder。

## 七、证据质量与限制

- 单次采样（seed 固定但 NVIDIA 不保证完全确定性），4 个负例里至少 1 个是采样波动；**不能把 14/18 当统计显著结论**。
- 机器指标的「解释性输出」检测只覆盖了明确要求纯正文的 case；盲读时发现的 `ai_polish_editor` 三方案问题已在盲评里扣分，但未自动化为指标。
- 所有原始输出、usage、匿名映射、盲评表都落盘，可复核；`scripts/run_ab.py --resume` 可重跑任一 gate 而不重复已完成的调用。

## 八、下一步（等你决定）

1. 按第五节修 3 个技能的正文（局部改动，不动其他 6 份）。
2. H2 暂不整体切换；若要追 token 降幅，只对 `ai_polish_editor` / `agent_plan_expert_persona` 采用 B' 式精简，再跑小样本确认。
3. qoder 盲标通道由你提供后再补；在此之前质量结论只能算「单评 + 机器指标」。

## 九、H1 负例复测（2026-12-13 05:05 ~ 05:35，追加 14 次调用）

按第五节改正文后逐条复测，**每次只跑受影响的 case 的 B 版**（`--only ... --versions B --tag retestN`，新增参数，原 62 份输出未被覆盖）。

### 9.1 改了什么

| 文件 | 改动 | 版本 |
|---|---|---|
| `skills/agent_plan_expert_persona/SKILL.md` | description 去「工业级人设」；何时用加「第一行直接进交付物、禁开场/自夸、产物类型必须与步骤标题一致」；步骤 1 去「复述任务、自我介绍」；检查加「中文不夹英文、json_action 写完补」 | 1.0.1 |
| `skills/group_chat_summary/SKILL.md` | 「2–3 句 / ≤150 字 / 三句句序」上提到何时用首句；步骤去重复；禁区加「被否决方案只进分歧句」 | 1.0.0 |
| `skills/ai_optimize_editor/SKILL.md` | 检查加「先改错别字/重复句」；禁区加「台词原话不改写、不新增原文没有的动作地点」；步骤 4 改「第一行即正文、说明 1–2 句不用列表加粗」；**最终版去掉编号步骤**（见 9.3） | 1.0.0 |

### 9.2 逐 case 结果（5 轮，同一 seed 与模型）

| case | retest1 | retest2 | retest3 | retest4/5 | 判定 |
|---|---|---|---|---|---|
| `group_chat_summary__c1` | 50 字，1 句，**把被否的 B 提议写成结论** | 48 字，同上问题 | 52 字，C 方案 + 保留一镜头，事实正确 | — | **PASS**（3 轮收敛） |
| `agent_plan_expert_persona__c2` | 无客套、纯正文，但丢结构化字段 | 有正文有细节，夹英文 `stubble` | 509 字，无客套无夹英，首行即小传 | — | **PASS** |
| `agent_plan_expert_persona__c1` | **跑偏成章节正文**，无 json_action | 分卷纲，结构对，但被预算截断无 json_action | **又跑偏成「第一章：觉醒」** | — | **不稳定（未闭环）** |
| `ai_optimize_editor__c2` | 错字/重复句已消失，但加「以下是针对…」前言 + 3 条说明 | 说明跑到正文前、全去说话人标签、删引号 | 保留说话人，但**把台词「不知道」改成「回来了再说吧」** | r4 台词保住但加加粗标题+新增「转着钥匙/三楼」；r5 零前言零列表但丢说明、新增「她坐下」 | **FAIL（未闭环）** |

### 9.3 关键发现：编号步骤会让小模型复述成输出结构

`ai_optimize_editor` 四轮各失一项，第五轮把「1./2./3./4.」改成自然语言后，**前言、加粗标题、编号列表同时消失**（`raw/gate1-retest5/.../B.txt` 第一行即正文）。而 `agent_plan_expert_persona` 里带编号的步骤 1–4 也出现过同样的「按步骤表演」（retest1 输出「# 步骤【…】/## 目标/## 成果物正文」三级标题）。可复现的机制：**编号步骤 + 小模型 → 把步骤标题当成输出骨架**。这条应写进技能正文写作规范，不只是这两个技能的问题。

### 9.4 诚实结论（与第一节判定的差异）

- 第一节说「4 个负例必须处理」；现在**2 个已收敛、2 个未闭环**，不能再说 3 个技能的正文改完就好了。
- `ai_optimize_editor` 的失败**不是正文缺某条规则**：每条约束单独加都生效过一次，但从未同时生效——这是 `nemotron-3.5-lightning-30b-a3b` 在多重形式约束下的容量边界，单次采样不可靠。
- `agent_plan_expert_persona__c1` 同理：同一正文两次跑出「分卷纲」和「第一章正文」，属采样波动，正文只能降低概率、不能保证。
- 因此本轮**没有**把 H1 从「勉强 PASS」上调；反而应记一笔：H1 的 18 个 case 是单次采样，边沿结论（14/18）本身的置信度就低。
- 建议：真实产品用的是 DeepSeek-V4，这两个技能应在 DeepSeek-V4 上各跑 2 次确认；不要用 30B 模型的复测结果去否定正文，也不要用它去宣称正文已修好。

### 9.5 复测产物

`raw/gate1-retest1..5/`（14 份输出 + usage）、`metrics-retest1..5.csv`、`errors-retest*.jsonl`（全空）、`run-log-retest*.md`。`scripts/run_ab.py` 新增 `--only / --versions / --tag`，默认行为不变（`--gate all` 仍是原 62 次配方）。


/**
 * G-002 禁用治理 — 预设规则 (数据驱动)
 * 覆盖 AI 味全谱系病灶：
 * 1. 章末刻意升华与宿命哲理
 * 2. 诡异机械排比句
 * 3. 多此一举的比喻与俗套喻体
 * 4. 破折号滥用（——）
 * 5. 过度严谨/论文说明腔
 * 6. 套路版反派/嘲讽对话
 * 7. AI常用转折句式（不是而是变体）
 * 8. 声音与气味公式化堆砌
 * 9. AI虚浮内心戏与心理拉扯
 * 10. AI常用万能开头与生硬断句
 * 11. AI高频烂俗起名与宗门命名
 * 12. 反复描写/无关细节堆砌
 * 13. 水文充数/无实质剧情推进
 * 14. 逻辑漏洞/前言不搭后语/细节矛盾
 * 15. AI高频套词与神态动作
 */
export type GovernanceRuleType = 'WORD' | 'PHRASE' | 'PATTERN' | 'SENTENCE_STYLE';
export type GovernanceSeverity = 'low' | 'medium' | 'high';
export type GovernanceAction = 'WARN' | 'FLAG';

export interface GovernanceRule {
  id: string;
  category: string;
  pattern: string;
  ruleType: GovernanceRuleType;
  severity: GovernanceSeverity;
  enabled: boolean;
  action: GovernanceAction;
  description: string;
  replacement?: string;
}

export const GOVERNANCE_PRESETS: GovernanceRule[] = [
  // ─── 1. 章末刻意升华 / 虚浮宿命哲理 ─────────────────────────
  { id: 'sub-001', category: 'ai_sublimation', pattern: '这一刻.*终于明白', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '章末强行顿悟哲理' },
  { id: 'sub-002', category: 'ai_sublimation', pattern: '命运的齿轮', ruleType: 'WORD', severity: 'high', enabled: true, action: 'WARN', description: '宿命感老套用词' },
  { id: 'sub-003', category: 'ai_sublimation', pattern: '未来的路还很长', ruleType: 'PHRASE', severity: 'high', enabled: true, action: 'WARN', description: '章末陈词滥调' },
  { id: 'sub-004', category: 'ai_sublimation', pattern: '仿佛在预示着', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '刻意预言拔高' },
  { id: 'sub-005', category: 'ai_sublimation', pattern: '不仅是.*更是心灵', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '强行精神升华' },
  { id: 'sub-006', category: 'ai_sublimation', pattern: '悄然埋下了.*种子', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '生硬伏笔说明' },
  { id: 'sub-007', category: 'ai_sublimation', pattern: '生命的真谛', ruleType: 'WORD', severity: 'high', enabled: true, action: 'WARN', description: '大而无当的说教词' },
  { id: 'sub-008', category: 'ai_sublimation', pattern: '这一刻.*才真正懂得', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '章末强行领悟' },

  // ─── 2. 诡异机械排比句 ────────────────────────────────────
  { id: 'par-001', category: 'ai_parallelism', pattern: '有的.*有的.*还有的', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '机械三连排比' },
  { id: 'par-002', category: 'ai_parallelism', pattern: '是.*是.*更是', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '公文式递进排比' },
  { id: 'par-003', category: 'ai_parallelism', pattern: '既有.*又有.*更有', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '堆砌式虚空排比' },
  { id: 'par-004', category: 'ai_parallelism', pattern: '每一次.*每一次.*每一次', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '强行抒情排比' },

  // ─── 3. 多此一举的比喻 / 俗套喻体 ───────────────────────────
  { id: 'met-001', category: 'ai_metaphor', pattern: '宛如断线的风筝', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '俗烂多余比喻' },
  { id: 'met-002', category: 'ai_metaphor', pattern: '如同一头暴怒的', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '模板化猛兽比喻' },
  { id: 'met-003', category: 'ai_metaphor', pattern: '仿佛风中残烛', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '虚浮夸张比喻' },
  { id: 'met-004', category: 'ai_metaphor', pattern: '宛如离弦之箭', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '俗套速度比喻' },
  { id: 'met-005', category: 'ai_metaphor', pattern: '如同一道闪电', ruleType: 'PHRASE', severity: 'low', enabled: true, action: 'FLAG', description: '俗套速度比喻' },

  // ─── 4. 破折号滥用（——） ──────────────────────────────────
  { id: 'punc-001', category: 'ai_punctuation', pattern: '——.*——', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '多重破折号插话滥用' },
  { id: 'punc-002', category: 'ai_punctuation', pattern: '……', ruleType: 'PATTERN', severity: 'low', enabled: false, action: 'FLAG', description: '省略号拖沓' },

  // ─── 5. 过度严谨 / 论文式说明腔 ───────────────────────────
  { id: 'rig-001', category: 'ai_over_rigorous', pattern: '显而易见', ruleType: 'WORD', severity: 'medium', enabled: true, action: 'WARN', description: '论文说明腔' },
  { id: 'rig-002', category: 'ai_over_rigorous', pattern: '客观而言', ruleType: 'WORD', severity: 'high', enabled: true, action: 'WARN', description: '学术论述词' },
  { id: 'rig-003', category: 'ai_over_rigorous', pattern: '从某种意义上', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '过度严谨限定语' },
  { id: 'rig-004', category: 'ai_over_rigorous', pattern: '毋庸置疑', ruleType: 'WORD', severity: 'medium', enabled: true, action: 'WARN', description: '公文议论文套词' },
  { id: 'rig-005', category: 'ai_over_rigorous', pattern: '不得不承认', ruleType: 'PHRASE', severity: 'low', enabled: true, action: 'FLAG', description: '说教口吻' },
  { id: 'rig-006', category: 'ai_over_rigorous', pattern: '根据常理推断', ruleType: 'PHRASE', severity: 'high', enabled: true, action: 'WARN', description: '理智汇报腔' },

  // ─── 6. 套路版对话 ────────────────────────────────────────
  { id: 'dia-001', category: 'ai_cliche_dialogue', pattern: '你.*究竟是谁', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '反派复读机质问' },
  { id: 'dia-002', category: 'ai_cliche_dialogue', pattern: '呵，有点意思', ruleType: 'PHRASE', severity: 'high', enabled: true, action: 'WARN', description: '流水线反派嘲讽' },
  { id: 'dia-003', category: 'ai_cliche_dialogue', pattern: '既然你找死', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '模板化反派放狠话' },
  { id: 'dia-004', category: 'ai_cliche_dialogue', pattern: '给过你机会了', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '模板化冷酷台词' },
  { id: 'dia-005', category: 'ai_cliche_dialogue', pattern: '真是不自量力', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '模板嘲讽台词' },

  // ─── 7. AI 常用转折句式（不是而是变体） ───────────────────
  { id: 'tra-001', category: 'ai_transition', pattern: '不是.*而是', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '翻转对立机械句式' },
  { id: 'tra-002', category: 'ai_transition', pattern: '与其说是.*倒不如说是', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '机器说书人辩证句式' },
  { id: 'tra-003', category: 'ai_transition', pattern: '与其说是.*不如说是', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '机器说书人辩证变体' },
  { id: 'tra-004', category: 'ai_transition', pattern: '并非.*仅仅是', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '解释说明性转折' },
  { id: 'tra-005', category: 'ai_transition', pattern: '并非.*而是', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '典型辩证变体' },
  { id: 'tra-006', category: 'ai_transition', pattern: '非但没有.*反而', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '戏剧化机械反差' },
  { id: 'tra-007', category: 'ai_transition', pattern: '不在于.*而在于', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '议论文论点句式' },
  { id: 'tra-008', category: 'ai_transition', pattern: '这不是.*这分明是', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '戏剧化强辩对立句式' },

  // ─── 8. 声音、气味公式化描写 ─────────────────────────────
  { id: 'sen-001', category: 'ai_sensory', pattern: '空气中弥漫着.*香', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '公式化气味描写' },
  { id: 'sen-002', category: 'ai_sensory', pattern: '空气中弥漫着.*味道', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '公式化气味描写' },
  { id: 'sen-003', category: 'ai_sensory', pattern: '刺鼻的.*气味', ruleType: 'PATTERN', severity: 'low', enabled: true, action: 'FLAG', description: '俗套气味描写' },
  { id: 'sen-004', category: 'ai_sensory', pattern: '淡淡的草木清香', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '公式化植物香气' },
  { id: 'sen-005', category: 'ai_sensory', pattern: '隐隐传来.*声音', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '公式化声音切入' },
  { id: 'sen-006', category: 'ai_sensory', pattern: '微弱的虫鸣', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '公式化夜景音效' },
  { id: 'sen-007', category: 'ai_sensory', pattern: '夹杂着一丝若有若无的', ruleType: 'PHRASE', severity: 'high', enabled: true, action: 'WARN', description: 'AI高频通感套话' },

  // ─── 9. AI 常用内心戏 / 虚浮心理拉扯 ──────────────────────
  { id: 'in-001', category: 'ai_inner_drama', pattern: '无数念头.*脑海中闪过', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '高频空洞内心戏' },
  { id: 'in-002', category: 'ai_inner_drama', pattern: '心底深处.*声音', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '分裂式心理独白' },
  { id: 'in-003', category: 'ai_inner_drama', pattern: '一股莫名的.*涌上心头', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '机械情绪生成' },
  { id: 'in-004', category: 'ai_inner_drama', pattern: '权衡着利弊', ruleType: 'WORD', severity: 'low', enabled: true, action: 'FLAG', description: '出戏式理智算计' },
  { id: 'in-005', category: 'ai_inner_drama', pattern: '不知为何，心中竟泛起', ruleType: 'PHRASE', severity: 'high', enabled: true, action: 'WARN', description: '无因果情绪转折' },
  { id: 'in-006', category: 'ai_inner_drama', pattern: '心中微沉', ruleType: 'WORD', severity: 'low', enabled: true, action: 'FLAG', description: '高频程式化心绪' },

  // ─── 10. AI 常用万能句型与开头 ───────────────────────────
  { id: 'sta-001', category: 'ai_sentence_starter', pattern: '下一刻，', ruleType: 'WORD', severity: 'medium', enabled: true, action: 'WARN', description: 'AI万能流水线时间状语' },
  { id: 'sta-002', category: 'ai_sentence_starter', pattern: '与此同时，', ruleType: 'WORD', severity: 'medium', enabled: true, action: 'WARN', description: '机械多线切入' },
  { id: 'sta-003', category: 'ai_sentence_starter', pattern: '不知过了多久，', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '生硬跨时间跳跃' },
  { id: 'sta-004', category: 'ai_sentence_starter', pattern: '就在这时，', ruleType: 'WORD', severity: 'medium', enabled: true, action: 'WARN', description: '生硬转折切入' },
  { id: 'sta-005', category: 'ai_sentence_starter', pattern: '伴随着一声', ruleType: 'PHRASE', severity: 'low', enabled: true, action: 'FLAG', description: '公式化声效开头' },
  { id: 'sta-006', category: 'ai_sentence_starter', pattern: '刹那间，', ruleType: 'WORD', severity: 'low', enabled: true, action: 'FLAG', description: '生硬戏剧化切入' },

  // ─── 11. AI 滥俗起名与宗门命名 ───────────────────────────
  { id: 'nam-001', category: 'ai_naming', pattern: '青云宗|天玄门|暗影殿|幽冥阁|太虚门|九幽阁|万剑阁|合欢宗|落霞宗|焚天谷', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: 'AI高频滥俗宗门命名' },
  { id: 'nam-002', category: 'ai_naming', pattern: '叶天|楚凡|陆轩|苏清歌|冷无双|夜无极|林峰|萧炎|顾长歌|沈清秋', ruleType: 'PATTERN', severity: 'low', enabled: true, action: 'FLAG', description: 'AI高频模板主角名' },

  // ─── 12. 反复描写 / 无关细节堆砌 / 莫名其妙的特写 ─────────
  { id: 'rep-001', category: 'ai_meaningless_repeat', pattern: '静静地躺在.*泛着.*光泽', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '无关静物特写堆砌' },
  { id: 'rep-002', category: 'ai_meaningless_repeat', pattern: '阳光透过.*斑驳的', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '陈腐光影填充物' },
  { id: 'rep-003', category: 'ai_meaningless_repeat', pattern: '微风拂过.*衣角', ruleType: 'PATTERN', severity: 'low', enabled: true, action: 'FLAG', description: '公式化衣角特写' },

  // ─── 13. 水文充数 / 无实质剧情推进 ─────────────────────────
  { id: 'fil-001', category: 'ai_filler_content', pattern: '不知过了多久.*时间仿佛在此刻停滞', ruleType: 'PATTERN', severity: 'high', enabled: true, action: 'WARN', description: '时间停滞水文套话' },
  { id: 'fil-002', category: 'ai_filler_content', pattern: '天地间仿佛只剩下', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '虚空水文夸张' },
  { id: 'fil-003', category: 'ai_filler_content', pattern: '气氛一时间有些微妙', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '水文字数填充语' },
  { id: 'fil-004', category: 'ai_filler_content', pattern: '陷入了深深的沉思', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '原地踏步发呆' },
  { id: 'fil-005', category: 'ai_filler_content', pattern: '思绪渐渐飘远', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '脱离剧情虚空神游' },

  // ─── 14. 逻辑漏洞 / 前言不搭后语 / 细节矛盾 ───────────────
  { id: 'log-001', category: 'ai_logic_flaw', pattern: '然而与此同时', ruleType: 'PHRASE', severity: 'high', enabled: true, action: 'WARN', description: '转折与并列混乱连词' },
  { id: 'log-002', category: 'ai_logic_flaw', pattern: '面无表情.*冷冷一笑', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '瞬时神态矛盾' },

  // ─── 15. AI 常见句式 / 词汇 / 描写 ────────────────────────
  { id: 'cli-001', category: 'ai_cliche', pattern: '殊不知', ruleType: 'WORD', severity: 'high', enabled: true, action: 'WARN', description: 'AI说书人生硬转折' },
  { id: 'cli-002', category: 'ai_cliche', pattern: '不仅.*更.*', ruleType: 'PATTERN', severity: 'medium', enabled: true, action: 'WARN', description: '机械递进句式' },
  { id: 'cli-003', category: 'ai_cliche', pattern: '微微一窒', ruleType: 'WORD', severity: 'high', enabled: true, action: 'WARN', description: 'AI高频生理反应套词' },
  { id: 'cli-004', category: 'ai_cliche', pattern: '倒吸一口凉气', ruleType: 'WORD', severity: 'medium', enabled: true, action: 'WARN', description: '俗套震惊描写' },
  { id: 'cli-005', category: 'ai_cliche', pattern: '瞳孔骤缩', ruleType: 'WORD', severity: 'medium', enabled: true, action: 'WARN', description: '高频神态套话' },
  { id: 'cli-006', category: 'ai_cliche', pattern: '嘴角勾起一抹', ruleType: 'PHRASE', severity: 'high', enabled: true, action: 'WARN', description: 'AI高频微笑描写' },
  { id: 'cli-007', category: 'ai_cliche', pattern: '空气仿佛凝固', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '氛围套话' },
  { id: 'cli-008', category: 'ai_cliche', pattern: '不知不觉间', ruleType: 'WORD', severity: 'low', enabled: true, action: 'FLAG', description: '时间过渡套话' },
  { id: 'cli-009', category: 'ai_cliche', pattern: '眼中闪过一丝', ruleType: 'PHRASE', severity: 'high', enabled: true, action: 'WARN', description: '眼神微表情套话' },
  { id: 'cli-010', category: 'ai_cliche', pattern: '心中掀起惊涛骇浪', ruleType: 'PHRASE', severity: 'medium', enabled: true, action: 'WARN', description: '心理夸张套话' },
  { id: 'cli-011', category: 'ai_cliche', pattern: '虎躯一震', ruleType: 'WORD', severity: 'medium', enabled: true, action: 'WARN', description: '古早网文夸张反应' },
  { id: 'cli-012', category: 'ai_cliche', pattern: '微不可察地', ruleType: 'WORD', severity: 'low', enabled: true, action: 'FLAG', description: '高频副词修饰' },
];

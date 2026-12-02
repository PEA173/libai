/**
 * G-002 禁用治理 — 引擎 (数据驱动)
 * 单一 Rule Registry + Matcher，无第二套 Validator
 */
import { GOVERNANCE_PRESETS, type GovernanceRule } from '../data/governancePresets';

const STORAGE_KEY = 'governance-rules-v1';

export interface GovernanceViolation {
  ruleId: string;
  ruleType: string;
  pattern: string;
  category: string;
  severity: string;
  action: string;
  matchedText: string;
  start: number;
  end: number;
  description: string;
}

function normalizeText(text: string): string {
  // 轻量归一：全半角/大小写/首尾空格
  return text.replace(/\s+/g, ' ').trim();
}

function escapeRegex(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/**
 * 单一 Registry：预设 + 本地覆盖 + 自定义规则
 * G-014 扩展：支持新增/删除/编辑 pattern，复用同一 STORAGE_KEY，不新增 Store
 * 存储结构：{globalEnabled, rules:[{id,enabled}], customRules:[GovernanceRule]}
 * per-project 语义：当前为 per-browser（与 WriterHelper per-project Hive 介质差异已在 G-014 报告中说明，行为等价：热更新 + 下一次生效）
 */
export function getGovernanceRules(): GovernanceRule[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return GOVERNANCE_PRESETS;
    const data = JSON.parse(raw);
    // 1. 预设基线
    const map = new Map<string, GovernanceRule>();
    for (const r of GOVERNANCE_PRESETS) map.set(r.id, { ...r });
    // 2. 本地 enabled 覆盖（仅对预设）
    if (Array.isArray(data.rules)) {
      for (const r of data.rules) {
        if (map.has(r.id)) {
          const base = map.get(r.id)!;
          // 若本地存储了完整自定义覆盖（含 pattern），则整体覆盖，否则仅覆盖 enabled
          if (r.pattern && r.pattern !== base.pattern) {
            map.set(r.id, { ...base, ...r, enabled: r.enabled ?? base.enabled });
          } else {
            map.set(r.id, { ...base, enabled: !!r.enabled });
          }
        }
      }
    }
    // 3. 自定义规则（id 以 custom_ 开头，不在预设中）
    if (Array.isArray(data.customRules)) {
      for (const cr of data.customRules) {
        if (cr && cr.id && cr.pattern) {
          // 防止与预设 id 冲突
          if (!map.has(cr.id)) {
            map.set(cr.id, {
              id: cr.id,
              category: cr.category || '自定义',
              pattern: cr.pattern,
              ruleType: cr.ruleType || 'WORD',
              severity: cr.severity || 'medium',
              enabled: cr.enabled ?? true,
              action: cr.action || 'block',
              description: cr.description || '自定义规则',
            } as GovernanceRule);
          }
        }
      }
    }
    return Array.from(map.values());
  } catch {
    return GOVERNANCE_PRESETS;
  }
}

export function setGovernanceRuleEnabled(ruleId: string, enabled: boolean): void {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const data = raw ? JSON.parse(raw) : {};
    // 预设规则：持久化 enabled 覆盖
    if (!data.rules) data.rules = [];
    const existingIdx = data.rules.findIndex((r: any) => r.id === ruleId);
    if (existingIdx >= 0) {
      data.rules[existingIdx].enabled = enabled;
    } else {
      // 若为自定义规则，更新 customRules 中的 enabled
      if (Array.isArray(data.customRules)) {
        const cIdx = data.customRules.findIndex((r: any) => r.id === ruleId);
        if (cIdx >= 0) {
          data.customRules[cIdx].enabled = enabled;
          localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
          return;
        }
      }
      data.rules.push({ id: ruleId, enabled });
    }
    // 同步 customRules 中的 enabled（若存在）
    if (Array.isArray(data.customRules)) {
      const cIdx = data.customRules.findIndex((r: any) => r.id === ruleId);
      if (cIdx >= 0) data.customRules[cIdx].enabled = enabled;
    }
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch { /* ignore */ }
}

// G-014 CRUD 扩展：新增/删除/编辑 pattern（复用同一 STORAGE_KEY，不新增 Store）
export function addGovernanceRule(rule: Partial<GovernanceRule> & { pattern: string }): GovernanceRule {
  const id = rule.id || `custom_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
  const newRule: GovernanceRule = {
    id,
    category: rule.category || '自定义',
    pattern: rule.pattern.trim(),
    ruleType: rule.ruleType || 'WORD',
    severity: rule.severity || 'medium',
    enabled: rule.enabled ?? true,
    action: rule.action || 'FLAG',
    description: rule.description || '自定义规则',
    replacement: rule.replacement,
  } as GovernanceRule;
  if (!newRule.pattern) throw new Error('pattern 不能为空');
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const data = raw ? JSON.parse(raw) : {};
    if (!Array.isArray(data.customRules)) data.customRules = [];
    // 防止重复 pattern
    if (data.customRules.some((r: any) => r.pattern === newRule.pattern)) {
      throw new Error('已存在相同 pattern 的规则');
    }
    data.customRules.push(newRule);
    // 确保 rules 覆盖正确
    if (!Array.isArray(data.rules)) data.rules = [];
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch (e) {
    if ((e as Error).message.includes('已存在')) throw e;
    // ignore
  }
  return newRule;
}

export function deleteGovernanceRule(ruleId: string): boolean {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return false;
    const data = JSON.parse(raw);
    let changed = false;
    if (Array.isArray(data.customRules)) {
      const before = data.customRules.length;
      data.customRules = data.customRules.filter((r: any) => r.id !== ruleId);
      if (data.customRules.length !== before) changed = true;
    }
    // 同时清理 rules 覆盖（若为预设的 enabled 覆盖，保留；若为自定义的 enabled 残留，清理）
    if (Array.isArray(data.rules)) {
      const before = data.rules.length;
      // 仅当 custom 已删，才清理对应 rules 条目中非预设 id 的残留
      const isPreset = GOVERNANCE_PRESETS.some(p => p.id === ruleId);
      if (!isPreset) {
        data.rules = data.rules.filter((r: any) => r.id !== ruleId);
        if (data.rules.length !== before) changed = true;
      }
    }
    if (changed) localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
    return changed;
  } catch { return false; }
}

export function updateGovernanceRule(ruleId: string, updates: Partial<GovernanceRule>): GovernanceRule | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const data = raw ? JSON.parse(raw) : {};
    let target: GovernanceRule | null = null;
    // 1) 自定义规则：直接更新 customRules 中的完整字段
    if (Array.isArray(data.customRules)) {
      const idx = data.customRules.findIndex((r: any) => r.id === ruleId);
      if (idx >= 0) {
        const base = data.customRules[idx];
        const next = { ...base, ...updates, id: ruleId };
        if (next.pattern) next.pattern = String(next.pattern).trim();
        if (!next.pattern) throw new Error('pattern 不能为空');
        data.customRules[idx] = next;
        target = next as GovernanceRule;
        localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
        return target;
      }
    }
    // 2) 预设规则：允许编辑 pattern（视为 custom override，持久化完整覆盖）
    const preset = GOVERNANCE_PRESETS.find(p => p.id === ruleId);
    if (preset) {
      if (updates.pattern !== undefined) {
        const newPat = String(updates.pattern).trim();
        if (!newPat) throw new Error('pattern 不能为空');
        if (!Array.isArray(data.customRules)) data.customRules = [];
        // 将预设转为自定义覆盖：保留原 id 但存储完整 pattern 覆盖
        // 为避免与预设冲突，改为在 customRules 中新增一条以原 id 为引用的覆盖（getGovernanceRules 会优先取 custom 的 pattern）
        // 简化：直接在 rules 数组中存储完整覆盖（getGovernanceRules 已支持 r.pattern 覆盖）
        if (!Array.isArray(data.rules)) data.rules = [];
        const rIdx = data.rules.findIndex((r: any) => r.id === ruleId);
        const payload: any = { id: ruleId, pattern: newPat };
        if (updates.category) payload.category = updates.category;
        if (updates.ruleType) payload.ruleType = updates.ruleType;
        if (updates.severity) payload.severity = updates.severity;
        if (updates.description) payload.description = updates.description;
        if (updates.enabled !== undefined) payload.enabled = updates.enabled;
        if (rIdx >= 0) data.rules[rIdx] = { ...data.rules[rIdx], ...payload };
        else data.rules.push(payload);
        localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
        target = { ...preset, ...payload } as GovernanceRule;
        return target;
      }
      // 仅 enabled 已由 setGovernanceRuleEnabled 处理，此处仅处理其他字段
      return null;
    }
    return null;
  } catch (e) {
    if ((e as Error).message.includes('pattern')) throw e;
    return null;
  }
}

export function isGovernanceEnabled(): boolean {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return true; // 默认启用
    const data = JSON.parse(raw);
    if (typeof data.globalEnabled === 'boolean') return data.globalEnabled;
    return true;
  } catch { return true; }
}

export function setGovernanceEnabled(enabled: boolean): void {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const data = raw ? JSON.parse(raw) : {};
    data.globalEnabled = enabled;
    // 保留 rules
    if (!data.rules) {
      data.rules = GOVERNANCE_PRESETS.map(r => ({ id: r.id, enabled: r.enabled }));
    }
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch { /* ignore */ }
}

/**
 * 规则匹配 — 支持 WORD/PHRASE exact, PATTERN regex, SENTENCE_STYLE 含“……”通配
 */
export function matchGovernance(text: string, rules?: GovernanceRule[]): GovernanceViolation[] {
  const normalized = normalizeText(text);
  const activeRules = (rules || getGovernanceRules()).filter(r => r.enabled);
  if (!isGovernanceEnabled() || activeRules.length === 0 || !normalized) return [];

  const violations: GovernanceViolation[] = [];

  for (const rule of activeRules) {
    const pat = rule.pattern.trim();
    if (!pat) continue;

    let regex: RegExp | null = null;
    let matched: RegExpExecArray | null = null;

    try {
      if (rule.ruleType === 'WORD') {
        // WORD 精确包含，大小写不敏感
        const idx = normalized.toLowerCase().indexOf(pat.toLowerCase());
        if (idx !== -1) {
          violations.push({
            ruleId: rule.id,
            ruleType: rule.ruleType,
            pattern: pat,
            category: rule.category,
            severity: rule.severity,
            action: rule.action,
            matchedText: normalized.slice(idx, idx + pat.length),
            start: idx,
            end: idx + pat.length,
            description: rule.description,
          });
        }
        continue;
      }
      if (rule.ruleType === 'PHRASE') {
        // PHRASE: 若含 "……" 则作通配，否则精确
        if (pat.includes('……')) {
          const converted = pat.split('……').map(s => escapeRegex(s)).join('.*');
          regex = new RegExp(converted, 'i');
          matched = regex.exec(normalized);
        } else {
          const idx = normalized.toLowerCase().indexOf(pat.toLowerCase());
          if (idx !== -1) {
            violations.push({
              ruleId: rule.id,
              ruleType: rule.ruleType,
              pattern: pat,
              category: rule.category,
              severity: rule.severity,
              action: rule.action,
              matchedText: normalized.slice(idx, idx + pat.length),
              start: idx,
              end: idx + pat.length,
              description: rule.description,
            });
          }
          continue;
        }
      }

      if (rule.ruleType === 'PATTERN') {
        // 正则，允许用户写 "血液.*倒流" 这类
        regex = new RegExp(pat, 'i');
        matched = regex.exec(normalized);
      } else if (rule.ruleType === 'SENTENCE_STYLE') {
        // 将 "虽然……但是……" 转为 "虽然.*但是.*"
        const converted = pat.split('……').map(s => escapeRegex(s)).join('.*');
        // 也支持 "……" 单独
        const finalPat = converted || escapeRegex(pat);
        regex = new RegExp(finalPat, 'i');
        matched = regex.exec(normalized);
      }

      if (regex && matched) {
        violations.push({
          ruleId: rule.id,
          ruleType: rule.ruleType,
          pattern: pat,
          category: rule.category,
          severity: rule.severity,
          action: rule.action,
          matchedText: matched[0],
          start: matched.index ?? 0,
          end: (matched.index ?? 0) + matched[0].length,
          description: rule.description,
        });
      }
    } catch {
      // 正则错误忽略
      continue;
    }
  }

  return violations;
}

/**
 * 构建负向 Prompt 约束块 (注入 System Prompt)
 * User Instruction > Governance > Style 优先级由调用方保证
 */
export function buildGovernancePrompt(rules?: GovernanceRule[]): string {
  const active = (rules || getGovernanceRules()).filter(r => r.enabled);
  if (!isGovernanceEnabled() || active.length === 0) return '';
  const wordList = active.filter(r => r.ruleType === 'WORD').map(r => r.pattern);
  const phraseList = active.filter(r => r.ruleType !== 'WORD').map(r => r.pattern);
  const parts: string[] = [];
  parts.push('【负向治理约束 - 必须遵守】');
  if (wordList.length) {
    parts.push(`禁止使用以下词汇/短语: ${wordList.join('、')}。`);
  }
  if (phraseList.length) {
    parts.push(`禁止使用以下句式/模式: ${phraseList.join('、')}。`);
  }
  parts.push('如检测到上述内容，请自动改写为更自然的表达，保持原意。');
  return parts.join('\n');
}

/**
 * 辅助：统计命中
 */
export function countGovernanceViolations(text: string): number {
  return matchGovernance(text).length;
}

export const GOVERNANCE_CATEGORY_LABELS: Record<string, string> = {
  ai_sublimation: '章末刻意升华',
  ai_parallelism: '诡异机械排比',
  ai_metaphor: '多此一举比喻',
  ai_punctuation: '破折号滥用',
  ai_over_rigorous: '论文说明腔/过度严谨',
  ai_cliche_dialogue: '套路版对话',
  ai_cliche: 'AI高频套词',
  ai_transition: '常用转折句式（不是而是变体）',
  ai_sensory: '声音/气味公式化堆砌',
  ai_inner_drama: '虚浮内心戏/情绪拉扯',
  ai_sentence_starter: '万能开头与生硬断句',
  ai_naming: 'AI高频滥俗命名',
  ai_meaningless_repeat: '反复描写/无关细节堆砌',
  ai_filler_content: '水文充数/无剧情推进',
  ai_logic_flaw: '逻辑漏洞/前后细节矛盾',
  description: '脸谱化外貌/描写',
  sentence: '万能句式/套路开头',
  transition: '生硬过渡套话',
  marketing: '空洞大词',
  自定义: '自定义规则',
};

export interface AISmellDiagnosis {
  totalIssues: number;
  dashCount: number;
  hasSublimation: boolean;
  categories: Array<{
    category: string;
    label: string;
    count: number;
    items: string[];
  }>;
  suggestions: string[];
}

/**
 * 专项检测文本中的 AI 味病灶
 */
export function diagnoseAISmell(text: string): AISmellDiagnosis {
  if (!text || !text.trim()) {
    return { totalIssues: 0, dashCount: 0, hasSublimation: false, categories: [], suggestions: [] };
  }

  const violations = matchGovernance(text);
  const byCat = new Map<string, GovernanceViolation[]>();

  for (const v of violations) {
    const list = byCat.get(v.category) || [];
    list.push(v);
    byCat.set(v.category, list);
  }

  // 独立检查破折号字面量
  const dashMatches = text.match(/——/g);
  const dashCount = dashMatches ? dashMatches.length : 0;

  // 独立检查末尾 300 字是否有章末升华特征
  const tail = text.slice(-300);
  const hasSublimation = /这一刻.*(终于明白|终于懂得)|命运的齿轮|未来的路还很长|不仅是.*更是心灵|生命的真谛|悄然埋下了.*种子/.test(tail);

  const categories: AISmellDiagnosis['categories'] = [];
  for (const [cat, list] of byCat.entries()) {
    categories.push({
      category: cat,
      label: GOVERNANCE_CATEGORY_LABELS[cat] || cat,
      count: list.length,
      items: Array.from(new Set(list.map(i => i.matchedText))).slice(0, 5),
    });
  }

  if (dashCount >= 3 && !categories.some(c => c.category === 'ai_punctuation')) {
    categories.push({
      category: 'ai_punctuation',
      label: '破折号滥用',
      count: dashCount,
      items: ['破折号「——」共出现 ' + dashCount + ' 次'],
    });
  }

  const suggestions: string[] = [];
  if (hasSublimation) {
    suggestions.push('章末疑似存在强行顿悟/哲理升华，建议去掉说教抒情，让情节停留在具体动作或悬念处。');
  }
  if (dashCount >= 3) {
    suggestions.push(`破折号使用过多（共 ${dashCount} 处），建议把插入语独立成句或融入叙述。`);
  }
  if (byCat.has('ai_parallelism')) {
    suggestions.push('检出形式化对称排比句，建议打破机械对仗，改用长短错落叙事。');
  }
  if (byCat.has('ai_metaphor')) {
    suggestions.push('包含多余的比喻（宛如/仿佛等），删去比喻直接白描更利落。');
  }
  if (byCat.has('ai_over_rigorous')) {
    suggestions.push('带有学术论文式严谨说明词（显而易见/客观而言等），建议改为角色主观感知。');
  }
  if (byCat.has('ai_cliche_dialogue')) {
    suggestions.push('出现反派/配角模板套话（“你究竟是谁/有点意思”），建议按人物性格赋予特色口语。');
  }
  if (byCat.has('ai_cliche')) {
    suggestions.push('包含高频 AI 套词（微微一窒/瞳孔骤缩/空气凝固），建议替换为差异化生动神态。');
  }
  if (byCat.has('ai_transition')) {
    suggestions.push('包含频繁的辩证转折（“不是...而是...”变体），建议删去对比直接陈述核心事实。');
  }
  if (byCat.has('ai_sensory')) {
    suggestions.push('出现公式化的声音或气味描写（弥漫清香/微弱虫鸣），无功能性环境描写建议精简。');
  }
  if (byCat.has('ai_inner_drama')) {
    suggestions.push('包含虚浮内心戏（无数念头闪过/莫名的情绪），建议改换为具象动作或即时反应。');
  }
  if (byCat.has('ai_sentence_starter')) {
    suggestions.push('连续使用 AI 常用切入词（下一刻/与此同时/不知过了多久），段落衔接建议更自然。');
  }
  if (byCat.has('ai_naming')) {
    suggestions.push('命中典型 AI 模板命名（叶天/楚凡/青云宗等），建议使用更具辨识度的人物与势力名称。');
  }
  if (byCat.has('ai_meaningless_repeat')) {
    suggestions.push('检出无关道具或光影反复描写（车轱辘特写），建议聚焦核心事件推进。');
  }
  if (byCat.has('ai_filler_content')) {
    suggestions.push('检出水文填充句式（时间停滞/天地间只剩/陷入沉思），没有推动剧情或提供新信息，建议大刀阔斧删减。');
  }
  if (byCat.has('ai_logic_flaw')) {
    suggestions.push('检出疑似逻辑或神态矛盾（如“然而与此同时”或瞬时表情冲突），请复核上下文事实是否对得上。');
  }

  const total = violations.length + (dashCount >= 3 ? dashCount : 0) + (hasSublimation ? 1 : 0);

  return {
    totalIssues: total,
    dashCount,
    hasSublimation,
    categories,
    suggestions,
  };
}


/**
 * G-003 ContextAssembly — 前端轻量组装 (UI 请求前辅助)
 * 职责仅 Assembly，不调用 LLM，不修改业务数据
 * 复用现有 style/governance 能力，无第二套 State/Config
 *
 * 重要: 本前端 Assembly 仅为 UI 展示/预检辅助，**非权威**。
 * 最终 AI Request 的权威 Context Assembly 为：
 *   `backend/app/services/context_assembly_service.py` (G-003 后端)
 * 前端的 Priority/Budget/Truncation/Dedup 规则均与后端单一真源对齐 (0>10>20>30>40, 8000 tokens/32000 chars)，
 * 不独立决策，Backend 为唯一权威。
 */
import { getActiveStyleProfile } from './styleProfile';
import { isGovernanceEnabled, buildGovernancePrompt } from './governance';

export type ContextSection = {
  sectionId: string;
  type: string;
  priority: number;
  content: string;
  source: string;
  required?: boolean;
};

export type ContextAssemblyRequest = {
  userInstruction: string;
  chapterContent?: string;
  extraContext?: Record<string, string>;
};

export type ContextAssemblyResult = {
  sections: ContextSection[];
  totalChars: number;
  truncated: boolean;
};

/**
 * 统一组装 — 优先级: User(0) > Chapter(10) > Style/Governance(20) > Character/World(30) > History(40)
 */
export function assembleContext(req: ContextAssemblyRequest): ContextAssemblyResult {
  const sections: ContextSection[] = [];

  // 0. 用户指令 required
  if (req.userInstruction?.trim()) {
    sections.push({
      sectionId: 'user_instruction',
      type: 'user_instruction',
      priority: 0,
      content: req.userInstruction.trim(),
      source: 'request.userInstruction',
      required: true,
    });
  }

  // 10. 当前章节
  if (req.chapterContent?.trim()) {
    sections.push({
      sectionId: 'chapter',
      type: 'chapter',
      priority: 10,
      content: `【当前章节】\n${req.chapterContent.trim().slice(0, 4000)}`,
      source: 'ChapterEditor',
      required: true,
    });
  }

  // 20. 风格 (G-001)
  const style = getActiveStyleProfile();
  if (style) {
    const styleContent = `【风格要求】请按照以下整体风格进行创作：${style.overallStyleSummary}\n【风格特征】\n${style.styleFeatures.map(f => `- ${f.name}：${f.description}`).join('\n')}`;
    sections.push({
      sectionId: 'style',
      type: 'style',
      priority: 20,
      content: styleContent,
      source: 'G-001 StylePacks',
    });
  }

  // 20. 治理 (G-002)
  if (isGovernanceEnabled()) {
    const govPrompt = buildGovernancePrompt();
    if (govPrompt) {
      sections.push({
        sectionId: 'governance',
        type: 'governance',
        priority: 20,
        content: govPrompt,
        source: 'G-002 Governance',
      });
    }
  }

  // 30. 额外上下文 (角色/世界观等，由调用方按需传入)
  if (req.extraContext) {
    for (const [key, val] of Object.entries(req.extraContext)) {
      if (val?.trim()) {
        sections.push({
          sectionId: key,
          type: key,
          priority: 30,
          content: `【${key}】\n${val.slice(0, 2000)}`,
          source: 'extraContext',
        });
      }
    }
  }

  // 去重
  const seen = new Set<string>();
  const deduped: ContextSection[] = [];
  for (const s of sections.sort((a, b) => a.priority - b.priority)) {
    if (seen.has(s.sectionId)) continue;
    seen.add(s.sectionId);
    deduped.push(s);
  }

  // 截断预算 8000 tokens ~ 32000 chars
  const BUDGET_CHARS = 32000;
  let total = deduped.reduce((sum, s) => sum + s.content.length, 0);
  let truncated = false;
  if (total > BUDGET_CHARS) {
    const kept: ContextSection[] = [];
    let cur = 0;
    for (const s of deduped) {
      if (s.required) {
        kept.push(s);
        cur += s.content.length;
      } else if (cur + s.content.length <= BUDGET_CHARS) {
        kept.push(s);
        cur += s.content.length;
      } else {
        truncated = true;
        const remaining = BUDGET_CHARS - cur;
        if (remaining > 200) {
          kept.push({ ...s, content: s.content.slice(0, remaining) + '\n...(已截断)' });
          cur += remaining;
        }
        break;
      }
    }
    return { sections: kept, totalChars: cur, truncated };
  }

  return { sections: deduped, totalChars: total, truncated: false };
}

export function sectionsToPromptBlocks(result: ContextAssemblyResult): string[] {
  return result.sections
    .sort((a, b) => a.priority - b.priority)
    .map(s => s.content);
}

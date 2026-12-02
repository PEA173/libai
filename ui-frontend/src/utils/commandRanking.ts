/* ========================================
 * commandRanking — 三个入口到 rankByName 的三层薄适配
 *
 * T-474：命令面板、斜杠菜单、全局助手的 / 菜单此前各有一套过滤：
 *   CommandPalette.tsx   includes() 子串包含 + 原序
 *   GlobalAIAssistant    startsWith() + 常量序
 * 于是同一份候选在三处排出三种顺序。现在三处都只调本文件，本文件只调 rankByName，
 * 所以「同一份候选集 ⇒ 同一个顺序」是结构保证，不是三份实现凑巧一致。
 *
 * 每个适配器只做一件事：把该入口的字段名翻译成 RankCandidate（name / label / path / aliases）。
 * 排序规则一律不在这里写——写第二份就等于把 T-474 重新做坏。
 *
 * 约定：主键（name）永远放**界面上真正显示的那串字**。高亮区间是主键上的下标，
 * 主键若不是显示文本，命中就高亮不到任何可见字符。
 * ======================================== */
import { rankByName, type RankCandidate, type RankedMatch } from './rankByName';

export type { MatchField, MatchTier, RankedMatch, TextRange } from './rankByName';

/** 命令面板条目：标题是主键，分组说明与路径只兜底。 */
export interface PaletteCandidate {
  readonly title: string;
  readonly path: string;
  readonly hint: string;
}

/** 内置 / 指令：命令名是主键，说明只兜底。 */
export interface SlashCandidate {
  readonly name: string;
  readonly description?: string;
}

/** 用户自定义 / 指令：界面显示的是 label，所以 label 是主键；key 与说明只兜底。 */
export interface CustomSlashCandidate {
  readonly key: string;
  readonly label: string;
  readonly desc?: string;
}

function reattach<T>(rows: Array<RankedMatch<RankCandidate>>, source: readonly T[]): Array<RankedMatch<T>> {
  return rows.map((row) => ({ ...row, item: source[row.index] as T }));
}

/** 命令面板（Ctrl+Shift+P）。空查询 ⇒ 原序，即分区策展序不变。 */
export function rankPaletteEntries<T extends PaletteCandidate>(entries: readonly T[], query: string): Array<RankedMatch<T>> {
  const rows = rankByName(
    entries.map((entry) => ({
      name: entry.title,
      path: entry.path || undefined,
      aliases: [entry.hint],
    })),
    query,
  );
  return reattach(rows, entries);
}

/** 内置 / 指令。空查询 ⇒ 原序，即 SLASH_COMMANDS 的常量序不变。 */
export function rankSlashCommands<T extends SlashCandidate>(commands: readonly T[], query: string): Array<RankedMatch<T>> {
  const rows = rankByName(
    commands.map((command) => ({
      name: command.name,
      aliases: [command.description ?? ''],
    })),
    query,
  );
  return reattach(rows, commands);
}

/** 用户自定义 / 指令。空查询 ⇒ 原序，即设置里存下来的顺序不变。 */
export function rankCustomSlashCommands<T extends CustomSlashCandidate>(commands: readonly T[], query: string): Array<RankedMatch<T>> {
  const rows = rankByName(
    commands.map((command) => ({
      name: command.label,
      aliases: [command.key, command.desc ?? ''],
    })),
    query,
  );
  return reattach(rows, commands);
}

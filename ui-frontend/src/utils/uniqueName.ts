/**
 * 系统代生成的名字必须唯一。
 *
 * 六个都叫「新建孵化项目」的条目，用户在任何确认框里都只能靠编号猜自己点的是哪一条——
 * 确认框只能补救，源头就该分叉。
 * **用户手输的重名不算**：那是他自己的选择，只有系统默认值要加序号。
 *
 * 放在叶模块里是因为孵化的项目名与转成正式作品时的书名走的是同一条规则，
 * 谁都不许再抄一份。
 */
export function uniqueName(base: string, taken: Iterable<string>): string {
  const used = new Set(taken);
  if (!used.has(base)) return base;
  let n = 2;
  while (used.has(`${base} ${n}`)) n += 1;
  return `${base} ${n}`;
}

/** 系统代生成的默认名（只有这些才带序号，用户自己起的名字一个都不许动） */
export const AUTO_NAME_BASES = ['新建孵化项目', '未命名孵化项目', '未命名作品'] as const;

/**
 * 序号是**内部去重**用的，不是给用户看的名字。
 *
 * 实测截图：「新建孵化项目 4」出现在标题 / 面包屑上，用户第一反应是
 * 「我什么时候建了 4 个」——序号只回答"库里还有谁同名"，不回答"这是哪一个"。
 * 所以凡是**显示给人看**的地方（标题 / 面包屑 / 列表 / 侧栏）都过一遍这里；
 * 落库的项目名字段与作品 title 仍保留序号，去重规则不受影响。
 *
 * 只剥系统默认名的序号：用户真起名「第一章 2」这种一个字符都不动。
 */
export function stripAutoSuffix(name: string): string {
  const t = (name ?? '').trim();
  for (const base of AUTO_NAME_BASES) {
    if (t === base || t.startsWith(base + ' ')) {
      const rest = t.slice(base.length).trim();
      if (rest === '' || /^\d+$/.test(rest)) return base;
    }
  }
  return t;
}

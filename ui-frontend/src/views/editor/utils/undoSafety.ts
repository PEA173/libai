/**
 * undoSafety — 撤销毁章防护（编辑器 P0-1）。
 *
 * 根因：TipTap `setContent(content, false)` 的第二参只是 emitUpdate=false，
 * 事务照样进 ProseMirror history 撤销栈。章节载入后点一次撤销（例如智能
 * 排版提示「无需整理」后误点撤销），撤销的不是排版而是「载入整章」，
 * 正文 296→0，随后 onUpdate 触发自动保存落库。
 *
 * 本模块三件套：
 *  1. replaceEditorContentWithoutHistory：载入/切章类整篇替换不入撤销栈，
 *     且清空上一章遗留的撤销/重做栈（上一章的编辑步骤绝不能作用到本章）。
 *  2. isDrasticHistoryShrink：撤销/重做把正文撤到空或大幅删减的判定，
 *     供 ChapterEditor 的 filterTransaction 拦截后弹确认。
 *  3. plainTextLength / isEmptyChapterContent：空章判定（定稿/保存守卫共用）。
 */
import { EditorState } from '@tiptap/pm/state';
import { isHistoryTransaction, undo as pmUndo, redo as pmRedo } from '@tiptap/pm/history';
import { Extension } from '@tiptap/core';

/** 去标签/实体/空白后的正文长度（HTML 或纯文本都可）。 */
export function plainTextLength(raw: string | null | undefined): number {
  return String(raw || '')
    .replace(/<[^>]*>/g, '')
    .replace(/&nbsp;|&#160;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/\s/g, '').length;
}

export function isEmptyChapterContent(raw: string | null | undefined): boolean {
  return plainTextLength(raw) === 0;
}

/**
 * 撤销/重做是否会把正文撤到空或大幅删减（须确认才放行）。
 * - 撤到空：原文 >= 20 字且结果为空；
 * - 大幅删减：删掉 >= 200 字且结果不足原文 20%（如撤销一次 AI 整段插入
 *   回到短章——可能是有意的，但值得作者点头，而不是误点即没）。
 * 小步撤销（改几个字、删一句）不打扰。
 */
export function isDrasticHistoryShrink(prevLen: number, nextLen: number): boolean {
  if (prevLen < 20 || nextLen >= prevLen) return false;
  if (nextLen === 0) return true;
  return prevLen - nextLen >= 200 && nextLen < prevLen * 0.2;
}

/**
 * 整篇替换正文且不进撤销栈，并清空既有撤销/重做栈。
 * 用于：章节载入（含本地草稿恢复）、新建/插入/复制/恢复删除章节后切入、
 * 删除后无章清空。AI 改写采纳、快照回滚等「作者可撤销的改动」不要用它。
 *
 * 清栈做法：setContent 事务带 addToHistory=false（载入本身不可撤销）；
 * 再以同一 doc/plugins 重建 EditorState（history 插件状态回到初始空栈），
 * 其余插件状态（实体/避讳词高亮装饰等）从替换后的旧 state 原样搬过来，
 * 避免高亮闪没。任何一步在假 editor / 未挂载时失败都降级为普通 setContent，
 * 绝不因清栈失败把载入本身弄丢。
 */
export function replaceEditorContentWithoutHistory(editor: any, content: string): boolean {
  if (!editor) return false;
  let applied = false;
  try {
    const chain = typeof editor.chain === 'function' ? editor.chain() : null;
    if (chain && typeof chain.setContent === 'function' && typeof chain.command === 'function') {
      applied = chain
        .setContent(content, false)
        .command(({ tr }: any) => {
          tr.setMeta('addToHistory', false);
          return true;
        })
        .run();
    }
  } catch {
    applied = false;
  }
  if (!applied) {
    try {
      applied = editor.commands?.setContent?.(content, false) ?? false;
    } catch {
      return false;
    }
    if (!applied) return false;
  }
  // 清空撤销/重做栈（上一章的步骤不能作用到本章）
  try {
    const state = editor.state;
    const view = editor.view;
    if (!state?.doc || !Array.isArray(state.plugins) || typeof view?.updateState !== 'function') {
      return true;
    }
    const fresh = EditorState.create({
      doc: state.doc,
      plugins: state.plugins,
      selection: state.selection,
    });
    for (const plugin of state.plugins) {
      const key = (plugin as any)?.key;
      if (typeof key === 'string' && !key.startsWith('history$')) {
        (fresh as any)[key] = (state as any)[key];
      }
    }
    view.updateState(fresh);
  } catch {
    /* 清栈失败不回滚已载入正文；addToHistory=false 已挡住载入本身被撤销 */
  }
  return true;
}

export interface BlockedHistoryShrink {
  /** 被拦下的撤销/重做事务（确认后原样重放） */
  tr: any;
  prevLen: number;
  nextLen: number;
}

/**
 * 撤销/重做大幅删减守卫。两层拦截，缺一不可：
 *  1. extension 覆盖 undo/redo 命令——工具栏撤销钮、Ctrl+Z、排版提示撤销
 *     都走 editor.commands.undo()；TipTap chain 会把 history 事务的 meta
 *     丢掉（只拷 steps），单靠 filterTransaction 认不出 chain 撤销。
 *     命令层先干跑一遍拿到撤销后的文档，大幅删减就拦下弹确认。
 *  2. filterTransaction 兜底直接 dispatch 的 history 事务。
 * 确认后 replay 原样重放被拦事务；取消则正文与撤销栈都不动。
 */
export function createHistoryShrinkGuard(onBlocked: (blocked: BlockedHistoryShrink) => void) {
  let bypass = false;

  const checkDrastic = (state: any, editor: any, run: (state: any, dispatch?: any) => boolean) => {
    // 干跑必须在探针 state 上做：TipTap chain 的 state.tr 就是链事务本身，
    // 直接在它上面干跑撤销会把删除步骤写进链事务，拦了也照样落盘。
    let probe = state;
    try {
      const src = editor?.state ?? state;
      probe = EditorState.create({ doc: state.doc, plugins: src.plugins, selection: state.selection });
      for (const plugin of src.plugins) {
        const key = (plugin as any)?.key;
        if (typeof key === 'string') (probe as any)[key] = (src as any)[key];
      }
    } catch { probe = state; }
    let captured: any = null;
    const can = run(probe, (tr: any) => { captured = tr; });
    if (!can || !captured) return null;
    const prevLen = plainTextLength(state.doc.textContent);
    const nextLen = plainTextLength(captured.doc.textContent);
    return isDrasticHistoryShrink(prevLen, nextLen) ? { tr: captured, prevLen, nextLen } : null;
  };

  const guarded = (run: (state: any, dispatch?: any) => boolean) =>
    () => ({ state, dispatch, editor }: any) => {
      if (bypass) return run(state, dispatch);
      const blocked = checkDrastic(state, editor, run);
      if (!blocked) return run(state, dispatch);
      if (!dispatch) return true; // can().undo() 探活：能撤，但不弹窗
      onBlocked(blocked);
      return true; // 已拦截，等作者确认后 replay
    };

  const extension = Extension.create({
    name: 'drasticUndoGuard',
    // TipTap 命令合并是后写覆盖先写、扩展按 priority 降序排：低 priority 才盖得住 history 的 undo/redo
    priority: 1,
    addCommands() {
      return {
        undo: guarded(pmUndo as any),
        redo: guarded(pmRedo as any),
      } as any;
    },
  });

  return {
    extension,
    filterTransaction(tr: any, state: any): boolean {
      if (bypass) return true;
      try {
        if (!isHistoryTransaction(tr)) return true;
        const prevLen = plainTextLength(state.doc.textContent);
        const nextLen = plainTextLength(tr.doc.textContent);
        if (!isDrasticHistoryShrink(prevLen, nextLen)) return true;
        onBlocked({ tr, prevLen, nextLen });
        return false;
      } catch {
        return true; // 守卫自身异常不许把正常编辑锁死
      }
    },
    /** 确认后重放被拦事务；期间正文已变则放弃（步骤不再对位，防串改）。 */
    replay(editor: any, blocked: BlockedHistoryShrink): boolean {
      if (!editor?.state?.doc?.eq?.(blocked.tr.before)) return false;
      bypass = true;
      try {
        editor.view.dispatch(blocked.tr);
        return true;
      } finally {
        bypass = false;
      }
    },
  };
}

/**
 * 已落库基线比对（长篇残留线C：刷新后假报未保存）。
 * 载入/保存成功时记下编辑器 HTML 基线；之后任何事务（插件装饰、高亮
 * 重算、载入竞态的防抖标记）只要正文与基线等价，就不是作者改动，
 * 不许把状态打回 unsaved。归一化只抹平空段/实体/标签间空白这类
 * 序列化差异，不抹文字本身。
 */
export function normalizeEditorHtml(raw: string | null | undefined): string {
  return String(raw || '')
    .replace(/&nbsp;|&#160;/gi, ' ')
    .replace(/<p>(?:\s|<br\s*\/?>)*<\/p>/gi, '')
    .replace(/>\s+</g, '><')
    .trim();
}

export function isAtSavedBaseline(
  baselineHtml: string | null | undefined,
  currentHtml: string | null | undefined,
): boolean {
  if (baselineHtml === null || baselineHtml === undefined) return false;
  return normalizeEditorHtml(baselineHtml) === normalizeEditorHtml(currentHtml);
}

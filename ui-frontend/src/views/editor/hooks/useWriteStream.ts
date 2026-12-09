/**
 * useWriteStream — P2 复活 /ai/write/stream：编辑器流式直写
 *
 * 后端通道（已冻结验收）：服务端自动装配完整 Chapter-Context（上一章衔接/大纲/
 * 人物/关系/世界观/冲突/时间线/长记忆 RAG），三层反重复 + 偏离检测干预 +
 * 章末叙事密度审计。干预轮对客户端是**纯增量**（后端把本轮文本作为 assistant
 * 消息接续引导，accumulated 从不重置），前端只需按序追加 delta。
 *
 * 原文保护（P0-4-A 纪律）：
 * - 只在正文末尾追加，绝不触碰已有内容；
 * - 写期间 editor.setEditable(false)，防止并发手改打乱插入点；
 * - 开始前快照整篇 HTML，「撤销本次续写」一键恢复。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { Editor } from '@tiptap/core';
import { message } from 'antd';
import { aiWriteStream } from '../../../api/ai';
import { readStoredGenerationStrategy } from '../enhancementTypes';

export interface WriteStreamState {
  /** 正在流式写入 */
  active: boolean;
  /** 已插入字数（实时） */
  words: number;
  /** 结束态描述（完成/已停止/失败 + 报告摘要），非空时展示撤销入口 */
  finishedLabel: string;
  /** 是否可撤销（本次会话插入过内容且未撤销过） */
  canUndo: boolean;
  /** 是否可从断点继续续写（中断但产生了有效内容） */
  canResume: boolean;
}

const _esc = (s: string) =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

export function useWriteStream(params: {
  editor: Editor | null;
  novelId: string;
  chapterId: string;
  chapterNumber: number;
  title: string;
  modelId?: string;
  contextEnabled?: boolean;
  contextCharCount?: number;
  contextChapterCount?: number | null;
}) {
  const {
    editor, novelId, chapterId, chapterNumber, title, modelId,
    contextEnabled, contextCharCount, contextChapterCount,
  } = params;

  const [state, setState] = useState<WriteStreamState>({
    active: false, words: 0, finishedLabel: '', canUndo: false, canResume: false,
  });

  const abortRef = useRef<AbortController | null>(null);
  const snapshotHtmlRef = useRef<string>('');
  const pendingRef = useRef<string>('');
  const insertedRef = useRef(0);
  const stoppedRef = useRef(false);
  const lastInstructionRef = useRef<string>('');
  const lastTargetWordsRef = useRef<number>(0);
  // flush 定时器句柄（按 200ms 批量落盘，避免每 token 一次事务）
  const flushTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  /** 把缓冲里所有完整段落插入正文末尾；支持 \n\n 与网文标准单 \n，HTML 转义 */
  const flushParagraphs = useCallback(() => {
    const ed = editor;
    if (!ed || !pendingRef.current) return;
    const parts: string[] = [];
    let idx: number;
    while ((idx = pendingRef.current.indexOf('\n')) !== -1) {
      let nextIdx = idx + 1;
      if (pendingRef.current[nextIdx] === '\n') {
        nextIdx += 1;
      }
      const para = pendingRef.current.slice(0, idx).trim();
      pendingRef.current = pendingRef.current.slice(nextIdx);
      if (para) parts.push(para);
    }
    // 若暂无换行但已生成超30字且有标点，先按整句成段插出，提供真实打字机流动感
    if (!parts.length && pendingRef.current.length >= 30) {
      const match = pendingRef.current.match(/^(.*?[。！？!?])(.*)$/s);
      if (match && match[1].trim()) {
        parts.push(match[1].trim());
        pendingRef.current = match[2];
      }
    }
    if (!parts.length) return;
    const html = parts
      .map(p => `<p>${_esc(p).replace(/\n/g, '<br/>')}</p>`)
      .join('');
    ed.commands.insertContentAt(ed.state.doc.content.size, html);
    insertedRef.current += parts.join('').length;
    setState(s => ({ ...s, words: insertedRef.current + pendingRef.current.length }));
  }, [editor]);

  const scheduleFlush = useCallback(() => {
    if (flushTimerRef.current) return;
    flushTimerRef.current = setTimeout(() => {
      flushTimerRef.current = null;
      flushParagraphs();
      setState(s => ({
        ...s,
        words: insertedRef.current + pendingRef.current.length,
      }));
    }, 150);
  }, [flushParagraphs]);

  /** 收尾用：把缓冲里剩余的尾段（无尾随空行的最后一段）全部插入 */
  const flushRemainder = useCallback(() => {
    const ed = editor;
    if (!ed || !pendingRef.current.trim()) return;
    const para = pendingRef.current.trim();
    pendingRef.current = '';
    const html = `<p>${_esc(para).replace(/\n/g, '<br/>')}</p>`;
    ed.commands.insertContentAt(ed.state.doc.content.size, html);
    insertedRef.current += para.length;
    setState(s => ({ ...s, words: insertedRef.current }));
  }, [editor]);

  const finalize = useCallback((label: string, canResume: boolean = false) => {
    if (flushTimerRef.current) { clearTimeout(flushTimerRef.current); flushTimerRef.current = null; }
    flushParagraphs();
    // 尾段必须补插：流结束时最后一段必然没有尾随空行，
    // 只按段落边界刷新会让它永远留在缓冲里（单测抓出来的真 bug）
    flushRemainder();
    editor?.setEditable(true);
    setState(s => ({
      ...s,
      active: false,
      finishedLabel: label,
      canUndo: insertedRef.current > 0,
      canResume: Boolean(canResume && insertedRef.current > 0),
    }));
  }, [editor, flushParagraphs, flushRemainder]);

  const startWrite = useCallback((instruction: string, targetWordCount: number, isResume: boolean = false): boolean => {
    const ed = editor;
    if (!ed) { message.warning('编辑器尚未就绪'); return false; }
    if (state.active) return false;
    const existingText = ed.getText();
    // 空正文也允许（后端转 NEW_CHAPTER 创作模式）
    if (!isResume) {
      snapshotHtmlRef.current = ed.getHTML();
      insertedRef.current = 0;
      lastInstructionRef.current = instruction;
      lastTargetWordsRef.current = targetWordCount;
    }
    pendingRef.current = '';
    stoppedRef.current = false;
    ed.setEditable(false);
    setState(s => ({ ...s, active: true, finishedLabel: '', canResume: false }));

    // aiWriteStream 自建并返回 AbortController——必须接住它，自建的 abort 不到流
    abortRef.current = aiWriteStream(
      {
        novelId,
        chapterId,
        chapterNumber: chapterNumber || 0,
        title: title || '',
        existingText,
        instruction: instruction || undefined,
        targetWordCount: targetWordCount || 0,
        contextEnabled,
        contextCharCount,
        contextChapterCount,
        // 批次 G：把作者策略（锁定内容/边界/去AI味/补充要求）带进直写链路；
        // 每次开始/继续都重新读，确保刚在策略面板里的修改立刻生效。
        strategy: readStoredGenerationStrategy(novelId),
      },
      { modelId: modelId || undefined, temperature: 0.7 },
      {
        onDelta: (delta) => {
          if (stoppedRef.current) return;
          pendingRef.current += delta;
          setState(s => ({
            ...s,
            words: insertedRef.current + pendingRef.current.length,
          }));
          scheduleFlush();
        },
        onDone: (report) => {
          const wc = report?.total_words ?? insertedRef.current;
          const defects = Array.isArray(report?.defects) && report.defects.length
            ? `；未过关门禁：${report.defects.join('、')}`
            : '';
          finalize(`续写完成，约 ${wc} 字${defects}`);
          abortRef.current = null;
        },
        onError: (err) => {
          if (stoppedRef.current) return;
          const insertedSoFar = insertedRef.current + pendingRef.current.length;
          // 暂存草稿记录至 sessionStorage 防页面意外丢失
          try {
            sessionStorage.setItem(
              `ai_write_draft_${novelId}_${chapterId}`,
              JSON.stringify({
                time: Date.now(),
                instruction: lastInstructionRef.current,
                targetWordCount: lastTargetWordsRef.current,
                insertedWords: insertedSoFar,
              })
            );
          } catch (e) {
            console.warn('[useWriteStream] 暂存续写草稿失败:', e);
          }
          finalize(`续写中断：${err}`, insertedSoFar > 0);
          abortRef.current = null;
        },
      },
    );
    return true;
  }, [editor, state.active, novelId, chapterId, chapterNumber, title, modelId, scheduleFlush, finalize]);

  /** 停止：abort 后已生成内容保留（后端干预轮纯增量，客户端无需回退） */
  const stopWrite = useCallback(() => {
    if (!state.active) return;
    stoppedRef.current = true;
    abortRef.current?.abort();
    abortRef.current = null;
    finalize(`已停止，已插入约 ${insertedRef.current} 字（可撤销或继续手写）`);
  }, [state.active, finalize]);

  /** 从断点继续续写：计算剩余字数并无缝继续 */
  const resumeWrite = useCallback((): boolean => {
    const ed = editor;
    if (!ed || state.active) return false;
    const remainingWords = Math.max(200, (lastTargetWordsRef.current || 800) - insertedRef.current);
    const resumeInstruction = `${lastInstructionRef.current || '续写情节'}（接续上一句继续写，严禁重复前文，保持剧情自然顺畅衔接）`;
    return startWrite(resumeInstruction, remainingWords, true);
  }, [editor, state.active, startWrite]);

  /** 撤销：恢复快照（写期间编辑器锁定，快照即精确的改动前状态） */
  const undoWrite = useCallback(() => {
    const ed = editor;
    if (!ed || !snapshotHtmlRef.current) return;
    ed.commands.setContent(snapshotHtmlRef.current);
    snapshotHtmlRef.current = '';
    insertedRef.current = 0;
    setState(s => ({ ...s, canUndo: false, canResume: false, finishedLabel: '' }));
    message.success('已撤销本次 AI 续写，正文恢复原样');
  }, [editor]);

  // 组件卸载或切换章节时主动中止进行中的续写流并解锁编辑器，防止跨章串文或编辑器永久只读
  useEffect(() => {
    return () => {
      if (abortRef.current) {
        stoppedRef.current = true;
        abortRef.current.abort();
        abortRef.current = null;
      }
      if (flushTimerRef.current !== null) {
        window.clearTimeout(flushTimerRef.current);
        flushTimerRef.current = null;
      }
      pendingRef.current = '';
      try {
        editor?.setEditable(true);
      } catch (err) {
        console.warn('[useWriteStream] 清理恢复编辑器可编辑态异常:', err);
      }
    };
  }, [editor, chapterId]);

  return {
    writeState: state,
    startWrite,
    stopWrite,
    undoWrite,
    resumeWrite,
  };
}

/**
 * useWriteStream — AI 续写流式生成 + 门禁隔离落稿（编辑器 P0-2）
 *
 * 时序：后端 /ai/write/stream 边生成边发 content 帧，narrative_engine 的
 * hook/state 门禁报告只随最后的 done 帧到达。旧实现边收边插入正文并触发
 * 自动保存，done 时才在横幅里说「未过关门禁」——未过门禁的重复拼接/半截句
 * 已经落稿（真跑复现：目标 500 字出 1108 字，296→1449 字自动保存）。
 *
 * 现口径（隔离待采纳）：
 * - 流式文本只进隔离缓冲 + 预览区，**不插入正文、不触发自动保存**；
 * - done 时过 writeStreamGate（后端 defects / 无报告 fail-closed /
 *   重复拼接 / 半截句 / 字数偏差超 ±50%）：全过才一次性插入正文；
 * - 未过 → 待采纳区明示原因，作者点「采纳」才写入、「丢弃」正文不动；
 * - 停止/中断的已生成部分同样隔离待采纳（未经门禁审计），可采纳/丢弃/
 *   从断点续写（缓冲保留，续完对整段重新过门禁）；
 * - 待采纳文本存 sessionStorage，刷新/切章回来仍可采纳，不丢稿；
 * - 原文保护不变：只在正文末尾追加、写期间锁定、快照可撤销本次续写。
 * - 平台准则：请求带 novelId，后端按落库真源读本书平台预设准则注入
 *   system prompt（非正文上下文；前端不传预设 id，免 localStorage 串书）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { Editor } from '@tiptap/core';
import { message } from 'antd';
import { aiWriteStream } from '../../../api/ai';
import { fetchModelQueue, formatQueueAhead } from '../../../api/modelQueue';
import { readStoredGenerationStrategy } from '../enhancementTypes';
import { evaluateWriteGate } from './writeStreamGate';

export interface PendingWrite {
  /** 隔离中的生成文本（未插入正文） */
  text: string;
  /** 拦截/待确认原因（中文，明示给作者） */
  reasons: string[];
  actualWords: number;
  targetWords: number;
  /** 待采纳文本所属章节（防切章后误采纳进别的章节） */
  chapterId?: string;
}

export interface WriteStreamState {
  /** 正在流式生成（隔离预览中，尚未写入正文） */
  active: boolean;
  /** 已生成字数（实时，隔离缓冲口径） */
  words: number;
  /** 隔离预览文本（流式期间与待采纳时展示） */
  previewText: string;
  /** 待采纳的未过门禁/未审计文本，非空时正文未被改动 */
  pending: PendingWrite | null;
  /** 结束态描述（完成/已停止/失败 + 门禁摘要） */
  finishedLabel: string;
  /** 是否可撤销（本次续写已写入正文且未撤销过） */
  canUndo: boolean;
  /** 是否可从断点继续续写（中断/停止但缓冲里有有效内容） */
  canResume: boolean;
  /** 本次已等待秒数（点了立刻开始计时，不许干等没反应） */
  elapsedSeconds: number;
  /** 前面有任务占用同一模型时的明示（空 = 没排队） */
  queueNote: string;
}

/** 首字超时：120 秒一个字都没回来就明示失败，不许干等四分钟 */
export const WRITE_FIRST_TOKEN_TIMEOUT_S = 120;

const _esc = (s: string) =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

const countWords = (s: string) => s.replace(/\s/g, '').length;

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
    active: false, words: 0, previewText: '', pending: null,
    finishedLabel: '', canUndo: false, canResume: false,
    elapsedSeconds: 0, queueNote: '',
  });

  const abortRef = useRef<AbortController | null>(null);
  const snapshotHtmlRef = useRef<string>('');
  /** 隔离缓冲：生成文本全量，只在过门禁/作者采纳时才插入正文 */
  const bufferRef = useRef<string>('');
  /** 本次续写开始时的已有正文（重复拼接比对基线） */
  const baseTextRef = useRef<string>('');
  const insertedRef = useRef(0);
  const stoppedRef = useRef(false);
  const lastInstructionRef = useRef<string>('');
  const lastTargetWordsRef = useRef<number>(0);
  const previewTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingRef = useRef<PendingWrite | null>(null);
  pendingRef.current = state.pending;
  const startedAtRef = useRef(0);
  const firstDeltaRef = useRef(false);
  const lastActivityRef = useRef(0);
  const timedOutRef = useRef(false);

  // 等待明示：每秒更新已等秒数；没出字时每 3 秒查前面有什么在占用模型；
  // 首字 120 秒不来 → 主动中止并明示失败原因（可能被前面任务占用）。
  useEffect(() => {
    if (!state.active) return;
    const tick = () => {
      const elapsed = Math.floor((Date.now() - startedAtRef.current) / 1000);
      setState((st) => (st.active ? { ...st, elapsedSeconds: elapsed } : st));
      const idle = Math.floor((Date.now() - lastActivityRef.current) / 1000);
      if (idle >= WRITE_FIRST_TOKEN_TIMEOUT_S && !timedOutRef.current) {
        timedOutRef.current = true;
        stoppedRef.current = true;
        abortRef.current?.abort();
        abortRef.current = null;
        editor?.setEditable(true);
        const kept = bufferRef.current;
        setState((st) => ({
          ...st,
          active: false,
          words: countWords(kept),
          previewText: kept,
          pending: kept.trim()
            ? {
                text: kept,
                reasons: ['续写超时中断，未经门禁审计'],
                actualWords: countWords(kept),
                targetWords: lastTargetWordsRef.current,
                chapterId,
              }
            : null,
          canResume: Boolean(kept.trim()),
          finishedLabel:
            `续写超时：${WRITE_FIRST_TOKEN_TIMEOUT_S} 秒模型没有任何返回（思考和正文都没有），已自动取消。已生成部分隔离待采纳，未插入正文。` +
            '常见原因是导入识别等后台任务正占用同一模型，或模型服务无响应；等前面任务跑完再重试。',
        }));
      }
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    let queueTimer: number | null = null;
    const pollQueue = () => {
      if (firstDeltaRef.current) return;
      void fetchModelQueue().then((items) => {
        const note = formatQueueAhead(items, 'AI 续写');
        setState((st) => (st.active && st.queueNote !== note ? { ...st, queueNote: note } : st));
      });
    };
    pollQueue();
    queueTimer = window.setInterval(pollQueue, 3000);
    return () => {
      window.clearInterval(timer);
      if (queueTimer !== null) window.clearInterval(queueTimer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.active]);

  const draftKey = `ai_write_pending_${novelId}_${chapterId}`;

  const persistPending = useCallback((pending: PendingWrite | null) => {
    try {
      if (pending) {
        sessionStorage.setItem(draftKey, JSON.stringify({
          time: Date.now(),
          text: pending.text,
          reasons: pending.reasons,
          targetWords: pending.targetWords,
          instruction: lastInstructionRef.current,
        }));
      } else {
        sessionStorage.removeItem(draftKey);
      }
    } catch (e) {
      console.warn('[useWriteStream] 暂存待采纳续写失败:', e);
    }
  }, [draftKey]);

  /** 把隔离缓冲一次性插入正文末尾（过门禁或作者采纳后才调用） */
  const insertBuffer = useCallback((): number => {
    const ed = editor;
    const text = bufferRef.current;
    if (!ed || !text.trim()) return 0;
    const paras = text.split(/\n+/).map(p => p.trim()).filter(Boolean);
    if (!paras.length) return 0;
    const html = paras.map(p => `<p>${_esc(p)}</p>`).join('');
    ed.commands.insertContentAt(ed.state.doc.content.size, html);
    insertedRef.current = countWords(text);
    return insertedRef.current;
  }, [editor]);

  const syncPreview = useCallback(() => {
    setState(s => ({
      ...s,
      words: countWords(bufferRef.current),
      previewText: bufferRef.current,
    }));
  }, []);

  const schedulePreview = useCallback(() => {
    if (previewTimerRef.current) return;
    previewTimerRef.current = setTimeout(() => {
      previewTimerRef.current = null;
      syncPreview();
    }, 150);
  }, [syncPreview]);

  /** 收尾为待采纳：正文分毫不动，明示原因，可采纳/丢弃/续写 */
  const finalizePending = useCallback((label: string, reasons: string[], canResume: boolean) => {
    if (previewTimerRef.current) { clearTimeout(previewTimerRef.current); previewTimerRef.current = null; }
    editor?.setEditable(true);
    const pending: PendingWrite = {
      text: bufferRef.current,
      reasons,
      actualWords: countWords(bufferRef.current),
      targetWords: lastTargetWordsRef.current,
      chapterId,
    };
    persistPending(pending);
    setState(s => ({
      ...s,
      active: false,
      words: pending.actualWords,
      previewText: pending.text,
      pending,
      finishedLabel: label,
      canUndo: false,
      canResume: Boolean(canResume && pending.text.trim()),
    }));
  }, [editor, persistPending, chapterId]);

  const startWrite = useCallback((instruction: string, targetWordCount: number, isResume: boolean = false): boolean => {
    const ed = editor;
    if (!ed) { message.warning('编辑器尚未就绪'); return false; }
    if (state.active) return false;
    if (!isResume && pendingRef.current) {
      message.warning('有待采纳的续写未处理，请先采纳或丢弃再开新续写');
      return false;
    }
    const editorText = ed.getText();
    // 断点续写：后端上下文 = 已有正文 + 隔离缓冲里的已生成部分，
    // 保证接续点正确且不重复；新文本继续累进同一缓冲，整段重新过门禁。
    const existingText = isResume && bufferRef.current.trim()
      ? `${editorText}\n${bufferRef.current}`
      : editorText;
    if (!isResume) {
      snapshotHtmlRef.current = ed.getHTML();
      baseTextRef.current = editorText;
      bufferRef.current = '';
      insertedRef.current = 0;
      lastInstructionRef.current = instruction;
      lastTargetWordsRef.current = targetWordCount;
    }
    stoppedRef.current = false;
    startedAtRef.current = Date.now();
    lastActivityRef.current = Date.now();
    firstDeltaRef.current = false;
    timedOutRef.current = false;
    ed.setEditable(false);
    setState(s => ({
      ...s, active: true, finishedLabel: '', pending: null, canResume: false,
      elapsedSeconds: 0, queueNote: '',
      words: countWords(bufferRef.current), previewText: bufferRef.current,
    }));

    // aiWriteStream 自建并返回 AbortController——必须接住它，自建的 abort 不到流
    abortRef.current = aiWriteStream(
      {
        novelId,
        chapterId,
        chapterNumber: chapterNumber || 0,
        title: title || '',
        // 后端只用末尾 3000 字作续写起点；整章发送既慢又扩大正文暴露面
        existingText: existingText.slice(-3500),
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
        onThinking: () => {
          if (stoppedRef.current) return;
          lastActivityRef.current = Date.now();
          setState((st) => (st.active && !firstDeltaRef.current && st.queueNote !== '模型思考中，思考内容不会进正文…'
            ? { ...st, queueNote: '模型思考中，思考内容不会进正文…' } : st));
        },
        onDelta: (delta) => {
          if (stoppedRef.current) return;
          lastActivityRef.current = Date.now();
          const isFirst = !firstDeltaRef.current;
          firstDeltaRef.current = true;
          bufferRef.current += delta;
          // 首字立刻上屏（点了马上看得见动静），后续再节流
          if (isFirst) syncPreview();
          else schedulePreview();
        },
        onDone: (report) => {
          abortRef.current = null;
          if (previewTimerRef.current) { clearTimeout(previewTimerRef.current); previewTimerRef.current = null; }
          const gate = evaluateWriteGate({
            text: bufferRef.current,
            existingText: baseTextRef.current,
            targetWords: lastTargetWordsRef.current,
            report,
          });
          if (gate.blocked) {
            finalizePending(
              `续写未过门禁，已隔离待采纳，未插入正文、未自动保存：${gate.reasons.join('；')}`,
              gate.reasons,
              false,
            );
            return;
          }
          const inserted = insertBuffer();
          editor?.setEditable(true);
          persistPending(null);
          setState(s => ({
            ...s,
            active: false,
            words: inserted,
            previewText: '',
            pending: null,
            finishedLabel: `续写完成，约 ${inserted} 字（已过门禁，已写入正文）`,
            canUndo: inserted > 0,
            canResume: false,
          }));
        },
        onError: (err) => {
          if (stoppedRef.current) return;
          abortRef.current = null;
          const gate = evaluateWriteGate({
            text: bufferRef.current,
            existingText: baseTextRef.current,
            targetWords: 0,
            report: { defects: [] },
          });
          const reasons = ['续写中断，未经门禁审计', ...gate.reasons];
          finalizePending(
            `续写中断：${err}。已生成约 ${countWords(bufferRef.current)} 字已隔离待采纳，未插入正文（可采纳、丢弃或从断点继续）`,
            reasons,
            true,
          );
        },
      },
    );
    return true;
  }, [editor, state.active, novelId, chapterId, chapterNumber, title, modelId, contextEnabled, contextCharCount, contextChapterCount, schedulePreview, syncPreview, finalizePending, insertBuffer, persistPending]);

  /** 停止：已生成部分隔离待采纳（未经门禁审计），不直接插入正文 */
  const stopWrite = useCallback(() => {
    if (!state.active) return;
    stoppedRef.current = true;
    abortRef.current?.abort();
    abortRef.current = null;
    const gate = evaluateWriteGate({
      text: bufferRef.current,
      existingText: baseTextRef.current,
      targetWords: 0,
      report: { defects: [] },
    });
    const reasons = ['已停止生成，未经门禁审计', ...gate.reasons];
    if (!bufferRef.current.trim()) {
      editor?.setEditable(true);
      setState(s => ({
        ...s, active: false, words: 0, previewText: '', pending: null,
        finishedLabel: '已停止，未生成内容，正文未改动', canUndo: false, canResume: false,
      }));
      return;
    }
    finalizePending(
      `已停止，已生成约 ${countWords(bufferRef.current)} 字已隔离待采纳，未插入正文（可采纳、丢弃或从断点继续）`,
      reasons,
      true,
    );
  }, [state.active, editor, finalizePending]);

  /** 从断点继续续写：缓冲保留，剩余字数按原目标计算 */
  const resumeWrite = useCallback((): boolean => {
    const ed = editor;
    if (!ed || state.active) return false;
    const remainingWords = Math.max(
      200,
      (lastTargetWordsRef.current || 800) - countWords(bufferRef.current),
    );
    const resumeInstruction = `${lastInstructionRef.current || '续写情节'}（接续上一句继续写，严禁重复前文，保持剧情自然顺畅衔接）`;
    return startWrite(resumeInstruction, remainingWords, true);
  }, [editor, state.active, startWrite]);

  /** 采纳待采纳文本：作者确认后才写入正文（此时才触发自动保存） */
  const adoptPending = useCallback(() => {
    const ed = editor;
    const pending = pendingRef.current;
    if (!ed || !pending) return;
    if (pending.chapterId && pending.chapterId !== chapterId) {
      message.warning('待采纳续写属于其他章节，已保留在原章节，未写入当前章');
      return;
    }
    bufferRef.current = pending.text;
    // 快照取采纳前一刻的正文：撤销只撤这次采纳，不误撤作者期间的手改
    snapshotHtmlRef.current = ed.getHTML();
    const inserted = insertBuffer();
    persistPending(null);
    setState(s => ({
      ...s,
      pending: null,
      previewText: '',
      words: inserted,
      finishedLabel: `已采纳续写，约 ${inserted} 字已写入正文（可撤销本次续写）`,
      canUndo: inserted > 0,
      canResume: false,
    }));
    message.success('已采纳续写并写入正文');
  }, [editor, insertBuffer, persistPending, chapterId]);

  /** 丢弃待采纳文本：正文分毫不动 */
  const discardPending = useCallback(() => {
    if (!pendingRef.current) return;
    bufferRef.current = '';
    snapshotHtmlRef.current = '';
    persistPending(null);
    setState(s => ({
      ...s,
      pending: null,
      previewText: '',
      words: 0,
      finishedLabel: '已丢弃待采纳续写，正文未改动',
      canUndo: false,
      canResume: false,
    }));
  }, [persistPending]);

  /** 撤销：恢复快照（只对已写入正文的续写有效） */
  const undoWrite = useCallback(() => {
    const ed = editor;
    if (!ed || !snapshotHtmlRef.current) return;
    ed.commands.setContent(snapshotHtmlRef.current);
    snapshotHtmlRef.current = '';
    bufferRef.current = '';
    insertedRef.current = 0;
    persistPending(null);
    setState(s => ({
      ...s, canUndo: false, canResume: false, finishedLabel: '',
      pending: null, previewText: '', words: 0,
    }));
    message.success('已撤销本次 AI 续写，正文恢复原样');
  }, [editor, persistPending]);

  // 刷新/切章回来恢复待采纳（sessionStorage），不丢稿；正文仍未被改动
  useEffect(() => {
    // 切章：别章的待采纳先收起（sessionStorage 里保留，回原章再恢复），
    // 绝不把待采纳文本采纳进当前章
    if (pendingRef.current && pendingRef.current.chapterId
      && pendingRef.current.chapterId !== chapterId) {
      bufferRef.current = '';
      setState(s => ({
        ...s, pending: null, previewText: '', words: 0,
        finishedLabel: '', canResume: false,
      }));
    }
    if (state.active || (state.pending && state.pending.chapterId === chapterId)) return;
    try {
      const raw = sessionStorage.getItem(draftKey);
      if (!raw) return;
      const saved = JSON.parse(raw);
      if (!saved?.text?.trim()) return;
      bufferRef.current = String(saved.text);
      baseTextRef.current = editor?.getText() ?? '';
      lastInstructionRef.current = String(saved.instruction || '');
      lastTargetWordsRef.current = Number(saved.targetWords) || 0;
      const reasons: string[] = Array.isArray(saved.reasons) && saved.reasons.length
        ? saved.reasons.map(String)
        : ['未过门禁，待确认'];
      setState(s => (s.active || s.pending ? s : {
        ...s,
        words: countWords(bufferRef.current),
        previewText: bufferRef.current,
        pending: {
          text: bufferRef.current,
          reasons,
          actualWords: countWords(bufferRef.current),
          targetWords: lastTargetWordsRef.current,
          chapterId,
        },
        finishedLabel: `有待采纳的续写（未插入正文）：${reasons.join('；')}`,
        canResume: true,
      }));
    } catch (e) {
      console.warn('[useWriteStream] 恢复待采纳续写失败:', e);
    }
    // 只在章节变化时尝试恢复一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftKey]);

  // 组件卸载或切换章节时主动中止进行中的续写流并解锁编辑器，防止跨章串文或编辑器永久只读
  useEffect(() => {
    return () => {
      if (abortRef.current) {
        stoppedRef.current = true;
        abortRef.current.abort();
        abortRef.current = null;
      }
      if (previewTimerRef.current !== null) {
        window.clearTimeout(previewTimerRef.current);
        previewTimerRef.current = null;
      }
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
    adoptPending,
    discardPending,
  };
}

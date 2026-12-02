/**
 * P0-4 AI 增强策略系统：useEnhancement 状态机（P0-4-A 最高安全门）。
 *
 * 唯一链路：ChapterEditor → useEnhancement → /api/ai/enhance/run → … → 用户 Accept → TipTap。
 *
 * P0-4-A 保证（v2 冻结 #2/#5）：
 * - run / regenerate / cancel 绝对不触碰 editor 文档；
 * - 本 Hook 中唯一写 TipTap 正文的路径是 acceptAll / acceptParagraphs（纯用户动作）；
 * - 任何失败路径（AI 失败 / Validator FAIL / 流中断 / 重新生成失败 / 局部采纳失败）
 *   只影响展示状态，正文保持原文。
 */
import { useCallback, useRef, useState } from 'react';
import type { Editor } from '@tiptap/react';
import { enhanceRunStream } from '../../../api/enhancement';
import {
  acceptAllText,
  computeDiff,
  rebuildText,
} from '../utils/enhancementDiff';
import { plainTextToHtml } from '../utils/plainTextToHtml';
import type {
  EditorEnhancementStrategy,
  EnhanceMode,
  EnhancementIssue,
  LockedSpan,
  ParagraphDiffOp,
  ResolvedStrategyInfo,
  ValidatorReport,
} from '../enhancementTypes';

export type EnhanceStatus = 'idle' | 'running' | 'done' | 'error';

export interface EnhanceRunOptions {
  mode: EnhanceMode;
  targetText: string;
  /** 写回定位（selection/paragraph 模式），chapter 模式为 null */
  writeRange: { from: number; to: number } | null;
  strategy: EditorEnhancementStrategy;
}

export interface UseEnhancementOptions {
  editor: Editor | null;
  novelId: string;
  chapterId: string;
  chapterNumber: number;
}

export interface EnhanceResultData {
  original: string;
  revised: string;
  report: ValidatorReport | undefined;
  usage: Record<string, number>;
}

export function useEnhancement({ editor, novelId, chapterId, chapterNumber }: UseEnhancementOptions) {
  const [status, setStatus] = useState<EnhanceStatus>('idle');
  const [issues, setIssues] = useState<EnhancementIssue[]>([]);
  const [resolved, setResolved] = useState<ResolvedStrategyInfo | null>(null);
  const [content, setContent] = useState(''); // 流式正文预览（永不写回编辑器）
  const [report, setReport] = useState<ValidatorReport | null>(null);
  const [result, setResult] = useState<EnhanceResultData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reviseMsg, setReviseMsg] = useState<string | null>(null);
  const [diff, setDiff] = useState<{ ops: ParagraphDiffOp[]; unchanged: boolean } | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const pendingRef = useRef<EnhanceRunOptions | null>(null);

  const reset = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setStatus('idle');
    setIssues([]);
    setResolved(null);
    setContent('');
    setReport(null);
    setResult(null);
    setError(null);
    setReviseMsg(null);
    setDiff(null);
  }, []);

  const startRun = useCallback(
    (options: EnhanceRunOptions) => {
      if (!options.targetText.trim()) {
        setError('目标文本为空（请先选中文本）');
        return;
      }
      // 新任务：放弃旧流，重置展示状态（不触碰编辑器）
      abortRef.current?.abort();
      pendingRef.current = options;
      setStatus('running');
      setError(null);
      setIssues([]);
      setResolved(null);
      setContent('');
      setReport(null);
      setResult(null);
      setReviseMsg(null);
      setDiff(null);

      const lockedTexts = (options.strategy.locked_spans || []).map((s: LockedSpan) => s.text);

      abortRef.current = enhanceRunStream(
        {
          novel_id: novelId,
          chapter_id: chapterId,
          chapter_number: chapterNumber,
          mode: options.mode,
          target_text: options.targetText,
          strategy: options.strategy,
        },
        {
          onPlan: (planIssues, planResolved) => {
            setIssues(planIssues || []);
            setResolved(planResolved);
          },
          onContent: (chunk) => setContent(chunk),
          onRevise: (msg) => setReviseMsg(msg),
          onValidator: (vr) => setReport(vr),
          onDone: (done) => {
            setResult(done);
            if (done.revised) {
              setDiff(computeDiff(done.original, done.revised, lockedTexts));
            }
            setStatus('done');
          },
          onError: (msg) => {
            setError(msg);
            setStatus('error');
            // P0-4-A：失败路径不提供任何可采纳结果
            setResult(null);
            setDiff(null);
          },
        },
      );
    },
    [novelId, chapterId, chapterNumber],
  );

  const cancel = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  /* ---------- P0-4-A：以下两个函数是唯一写 TipTap 正文的入口 ---------- */

  const writeToEditor = useCallback(
    (text: string, range: { from: number; to: number } | null, mode: EnhanceMode) => {
      if (!editor) return false;
      const html = plainTextToHtml(text);
      if (mode === 'chapter') {
        editor.commands.setContent(html);
      } else if (range) {
        editor.chain().focus().insertContentAt(range, html).run();
      } else if (mode === 'selection' || mode === 'paragraph') {
        // 无选区快照兜底：写入文档末尾（理论上不会发生）
        editor.chain().focus('end').insertContent(html).run();
      } else {
        return false;
      }
      return true;
    },
    [editor],
  );

  /** 全部采纳：整段/整章替换为修订文本（锁定段保持原段，P0-4-A） */
  const acceptAll = useCallback(() => {
    const pending = pendingRef.current;
    const ops = diff?.ops;
    if (!pending || !ops || !result?.revised) return false;
    const text = acceptAllText(ops);
    const ok = writeToEditor(text, pending.writeRange, pending.mode);
    if (ok) reset();
    return ok;
  }, [diff, result, writeToEditor, reset]);

  /** 局部采纳：按段落勾选合成后写回（采纳单位 = 语义段，防半截句） */
  const acceptParagraphs = useCallback(
    (adopted: Map<number, boolean>) => {
      const pending = pendingRef.current;
      const ops = diff?.ops;
      if (!pending || !ops) return false;
      const text = rebuildText(ops, adopted);
      const ok = writeToEditor(text, pending.writeRange, pending.mode);
      if (ok) reset();
      return ok;
    },
    [diff, writeToEditor, reset],
  );

  /** 重新生成：沿用上一轮策略与目标重新发起（失败也不影响正文） */
  const regenerate = useCallback(() => {
    const pending = pendingRef.current;
    if (!pending) return;
    startRun(pending);
  }, [startRun]);

  return {
    status,
    issues,
    resolved,
    content,
    report,
    result,
    error,
    reviseMsg,
    diff,
    /** 最近一次运行的目标文本快照（结果面板展示原文用） */
    originalText: result?.original ?? '',
    startRun,
    cancel,
    regenerate,
    acceptAll,
    acceptParagraphs,
    reset,
  };
}
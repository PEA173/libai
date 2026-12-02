import { useCallback, useEffect, useRef, useState } from "react"
import { CheckCircle2, CircleAlert, Loader2, Sparkles } from "lucide-react"
import {
  checkEnvironment,
  fetchCostEstimate,
  getLatestAnalysisTask,
  patchAnalysisTask,
  startAnalysis,
} from "@/reader/api/client"
import type { CostEstimate } from "@/reader/api/types"
import { useSettingsStore } from "@/stores/useSettingsStore"
import { emitAnalysisDone } from "@/reader/lib/analysisBus"
import { CostPreviewDialog } from "@/reader/components/shared/CostPreviewDialog"
import { InlineLlmSetup } from "@/reader/components/shared/InlineLlmSetup"
import { Button } from "@/reader/components/ui/button"
import { Badge } from "@/reader/components/ui/badge"
import { Progress } from "@/reader/components/ui/progress"
import { Input } from "@/reader/components/ui/input"
import { Label } from "@/reader/components/ui/label"
import { PURPOSE_DESC, PURPOSE_LABEL } from "@/reader/api/bridge"

/**
 * 分析门控面板（V23）
 *
 * 工作台内容区三级判定的第二级：作品已导入分析引擎但尚无分析数据时，
 * 展示分析引导（LLM 检测 / 章节范围选择 / 费用预估 / 进度 + 暂停取消）。
 * 分析完成经 analysisBus 广播，6 个工具页自动刷新。
 *
 * - 创作作品（creative）：可按策略自动/手动分析
 * - 参考作品（reference）：永不自动分析，仅手动开启深度分析（费用预估确认）
 */
export default function AnalysisGatePanel({
  novelId,
  novelTitle,
  totalChapters,
  purpose = "creative",
  onAnalyzed,
}: {
  novelId: string
  novelTitle: string
  totalChapters: number
  purpose?: "creative" | "reference"
  onAnalyzed?: () => void
}) {
  const autoAnalyzeCloud = useSettingsStore((s) => s.autoAnalyzeCloud)

  const [llmAvailable, setLlmAvailable] = useState<boolean | null>(null)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // 范围分析
  const [rangeStart, setRangeStart] = useState(1)
  const [rangeEnd, setRangeEnd] = useState(totalChapters)
  const [showRangeMode, setShowRangeMode] = useState(false)

  // 费用预估（云端）
  const [showCostPreview, setShowCostPreview] = useState(false)
  const [costEstimate, setCostEstimate] = useState<CostEstimate | null>(null)
  const [costLoading, setCostLoading] = useState(false)

  // 进度轮询
  const [task, setTask] = useState<{ id: string; status: string; current: number; end: number } | null>(null)
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const isRunning = task?.status === "running" || task?.status === "pending"
  const isPaused = task?.status === "paused"

  // 检测 LLM 可用性
  useEffect(() => {
    checkEnvironment()
      .then((env) => {
        if (env.llm_provider === "ollama") {
          setLlmAvailable(env.ollama_running === true && env.model_available === true)
        } else {
          setLlmAvailable(env.api_available !== false)
        }
      })
      .catch(() => setLlmAvailable(false))
  }, [])

  // 已有进行中任务 → 进入进度轮询（页面刷新恢复）
  useEffect(() => {
    getLatestAnalysisTask(novelId)
      .then(({ task: t }) => {
        if (t && (t.status === "running" || t.status === "paused")) {
          setTask({ id: t.id, status: t.status, current: t.current_chapter, end: t.chapter_end })
        }
      })
      .catch(() => {})
  }, [novelId])

  // 进度轮询：running → 完成后广播 analysisBus
  useEffect(() => {
    if (!isRunning && !isPaused) return
    pollRef.current = setInterval(async () => {
      try {
        const { task: t } = await getLatestAnalysisTask(novelId)
        if (!t) {
          stopPoll()
          setTask(null)
          return
        }
        setTask({ id: t.id, status: t.status, current: t.current_chapter, end: t.chapter_end })
        if (t.status === "completed" || t.status === "completed_with_errors") {
          stopPoll()
          emitAnalysisDone({ readerNovelId: novelId, allDone: true })
          onAnalyzed?.()
          setTask(null)
        } else if (t.status === "cancelled") {
          stopPoll()
          setTask(null)
        }
      } catch {
        // 轮询失败保持现状
      }
    }, 2500)
    return stopPoll
  }, [isRunning, isPaused, novelId, onAnalyzed])

  function stopPoll() {
    if (pollRef.current) {
      clearInterval(pollRef.current)
      pollRef.current = null
    }
  }

  const doStart = useCallback(
    async (force = false) => {
      setStarting(true)
      setError(null)
      try {
        const req = showRangeMode ? { chapter_start: rangeStart, chapter_end: rangeEnd, force } : { force }
        const { task_id } = await startAnalysis(novelId, req)
        setTask({
          id: task_id,
          status: "running",
          current: showRangeMode ? rangeStart : 1,
          end: showRangeMode ? rangeEnd : totalChapters,
        })
      } catch (e) {
        setError(String(e))
      } finally {
        setStarting(false)
      }
    },
    [novelId, showRangeMode, rangeStart, rangeEnd, totalChapters],
  )

  const handleStart = useCallback(async () => {
    // 云端模型：先弹费用预估
    setCostLoading(true)
    setCostEstimate(null)
    try {
      const est = await fetchCostEstimate(novelId, showRangeMode ? rangeStart : undefined, showRangeMode ? rangeEnd : undefined)
      if (est.is_cloud) {
        setCostEstimate(est)
        setShowCostPreview(true)
        return
      }
    } catch {
      // 预估失败按本地继续
    } finally {
      setCostLoading(false)
    }
    await doStart(false)
  }, [novelId, showRangeMode, rangeStart, rangeEnd, doStart])

  const handlePause = useCallback(async () => {
    if (!task) return
    try {
      await patchAnalysisTask(task.id, "paused")
      setTask((t) => (t ? { ...t, status: "paused" } : t))
    } catch {
      // 暂停失败保持现状
    }
  }, [task])

  const handleResume = useCallback(async () => {
    if (!task) return
    try {
      await patchAnalysisTask(task.id, "running")
      setTask((t) => (t ? { ...t, status: "running" } : t))
    } catch {
      // 继续失败保持现状
    }
  }, [task])

  const progressPct =
    task && task.end > 0 && task.status !== "cancelled"
      ? Math.min(100, Math.round(((task.current - 1) / task.end) * 100))
      : 0

  const isReference = purpose === "reference"

  return (
    <div className="flex flex-1 items-start justify-center overflow-auto bg-background p-6">
      <div className="w-full max-w-xl space-y-4 py-4">
        {/* 用途标签 */}
        <div className="flex items-center gap-2">
          <Badge variant={isReference ? "secondary" : "default"}>
            {PURPOSE_LABEL[purpose]}
          </Badge>
          <span className="text-sm text-muted-foreground">{PURPOSE_DESC[purpose]}</span>
        </div>

        {/* 参考作品提示 */}
        {isReference && (
          <div className="flex items-start gap-2.5 rounded-lg border border-amber-300/40 bg-amber-50 p-4 text-sm text-amber-800 dark:border-amber-800/40 dark:bg-amber-950/30 dark:text-amber-300">
            <CircleAlert className="mt-0.5 size-4 shrink-0" />
            <div className="space-y-1">
              <p className="font-medium">参考作品：不会自动分析，不消耗 AI 额度</p>
              <p className="text-xs opacity-90">
                该作品导入为「参考作品」，章节全文可直接检索引用，但不会自动触发 AI 分析
                （避免浪费云端模型用量）。如需深度分析人物/图谱等数据，请手动开始分析。
              </p>
            </div>
          </div>
        )}

        {llmAvailable === false && !isRunning && (
          <InlineLlmSetup onReady={() => setLlmAvailable(true)} />
        )}

        {error && (
          <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
            {error}
          </div>
        )}

        {/* 进度态 */}
        {(isRunning || isPaused) && (
          <div className="rounded-xl border border-border bg-card p-5 shadow-sm">
            <div className="mb-2 flex items-center justify-between text-sm">
              <span className="flex items-center gap-2 font-medium">
                {isRunning && <span className="inline-block size-2 animate-pulse rounded-full bg-green-500" />}
                {isRunning ? `正在分析第 ${task?.current ?? 0} / ${task?.end ?? 0} 章…` : "已暂停"}
              </span>
              <span>{progressPct}%</span>
            </div>
            <Progress value={progressPct} />
            <div className="mt-3 flex gap-2">
              {isRunning && (
                <Button variant="outline" size="sm" onClick={handlePause}>
                  暂停
                </Button>
              )}
              {isPaused && <Button size="sm" onClick={handleResume}>继续</Button>}
              <Button variant="ghost" size="sm" onClick={() => { stopPoll(); setTask(null) }}>
                隐藏进度
              </Button>
            </div>
          </div>
        )}

        {/* 未分析引导 */}
        {!isRunning && !isPaused && (
          <div className="rounded-xl border border-border bg-card p-5 shadow-sm">
            <div className="mb-1 flex items-center gap-2 text-base font-semibold">
              <Sparkles className="size-4 text-primary" />
              {isReference ? "手动深度分析（可选）" : "分析这本小说"}
            </div>
            <p className="mb-4 text-sm text-muted-foreground leading-relaxed">
              {isReference
                ? "开启 AI 逐章分析后，人物图谱 / 世界地图 / 时间线等 6 个工具页才会展示数据。参考作品每次分析都需要消耗模型用量，请确认后开始。"
                : "使用 AI 逐章分析小说，提取人物、关系、地点、事件、物品、组织等结构化信息。完成后面向 6 个核心工具展示。"}
            </p>

            <div className="mb-3 flex items-center gap-2">
              <label className="flex items-center gap-1.5 text-sm">
                <input
                  type="checkbox"
                  checked={showRangeMode}
                  onChange={(e) => setShowRangeMode(e.target.checked)}
                  className="size-3.5"
                />
                指定章节范围
              </label>
            </div>

            {showRangeMode && (
              <div className="mb-4 flex items-end gap-3">
                <div className="space-y-1">
                  <Label htmlFor="gate-range-start">起始章</Label>
                  <Input
                    id="gate-range-start"
                    type="number"
                    min={1}
                    max={totalChapters}
                    value={rangeStart}
                    onChange={(e) => setRangeStart(Number(e.target.value))}
                    className="w-24"
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="gate-range-end">结束章</Label>
                  <Input
                    id="gate-range-end"
                    type="number"
                    min={1}
                    max={totalChapters}
                    value={rangeEnd}
                    onChange={(e) => setRangeEnd(Number(e.target.value))}
                    className="w-24"
                  />
                </div>
                <span className="text-sm text-muted-foreground">/ 共 {totalChapters} 章</span>
              </div>
            )}

            {!isReference && !autoAnalyzeCloud && (
              <div className="mb-3 flex items-center gap-2 rounded-md border border-blue-300/40 bg-blue-50 px-3 py-2 text-xs text-blue-700 dark:border-blue-800/40 dark:bg-blue-950/30 dark:text-blue-300">
                <CheckCircle2 className="size-3.5 shrink-0" />
                分析策略已关闭「云端模型自动分析」，将使用本地模型执行分析。
              </div>
            )}

            <div className="flex items-center gap-3">
              <Button onClick={handleStart} disabled={starting || llmAvailable === false}>
                {starting ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
                {starting ? "启动中…" : isReference ? "手动开始分析" : "开始分析"}
              </Button>
              <span className="text-xs text-muted-foreground">
                {novelTitle} · {totalChapters} 章
              </span>
            </div>
          </div>
        )}

        {/* 云端费用预估确认 */}
        <CostPreviewDialog
          open={showCostPreview}
          onOpenChange={setShowCostPreview}
          estimate={costEstimate}
          loading={costLoading}
          onConfirm={() => {
            setShowCostPreview(false)
            doStart(false)
          }}
        />
      </div>
    </div>
  )
}

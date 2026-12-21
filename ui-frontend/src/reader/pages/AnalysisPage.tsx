import { DS_Z } from "@/design-system/tokens/layers"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useNavigate, useParams } from "react-router-dom"
import { creativeIdFor, importFromNovel } from "@/reader/api/bridge"
import {
  checkEnvironment,
  clearAnalysisData,
  fetchReaderModels,
  selectReaderModel,
  type AvailableModelItem,
  fetchCostEstimate,
  fetchEntityDictionary,
  fetchNovel,
  fetchPrescanStatus,
  getLatestAnalysisTask,
  patchAnalysisTask,
  retryFailedChapters,
  startAnalysis,
  triggerPrescan,
} from "@/reader/api/client"
import type { CostEstimate, EntityDictItem, Novel, PrescanStatus } from "@/reader/api/types"
import { CostPreviewDialog } from "@/reader/components/shared/CostPreviewDialog"
import { useAnalysisStore } from "@/reader/stores/analysisStore"
import { useLlmInfoStore, formatLlmLabel } from "@/reader/stores/llmInfoStore"
import { Button } from "@/reader/components/ui/button"
import { Badge } from "@/reader/components/ui/badge"
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/reader/components/ui/card"
import { Progress } from "@/reader/components/ui/progress"
import { Input } from "@/reader/components/ui/input"
import { Label } from "@/reader/components/ui/label"
import { cn } from "@/reader/lib/utils"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/reader/components/ui/alert-dialog"
import {
  Network,
  Map,
  Clock,
  BookOpen,
  Shield,
  BarChart3,
  Sparkles,
  Play,
  Pause,
  RotateCcw,
  ChevronDown,
  ChevronRight,
  Layers,
  ArrowRight,
  XCircle,
  RefreshCw,
  SlidersHorizontal,
  ArrowLeft,
} from "lucide-react"

const TYPE_LABELS: Record<string, string> = {
  person: "人物",
  location: "地点",
  item: "物品",
  org: "组织",
  concept: "概念",
  unknown: "未知",
}

const TYPE_BADGE_COLORS: Record<string, string> = {
  person: "bg-[var(--ds-accent-soft)] text-[color:var(--ds-brand-600)] dark:bg-blue-900/40 dark:text-blue-300",
  location: "bg-[var(--ds-success-bg)] text-[color:var(--ds-success-500)] dark:bg-green-900/40 dark:text-green-300",
  item: "bg-[var(--ds-warning-bg)] text-[color:var(--ds-warning-500)] dark:bg-orange-900/40 dark:text-orange-300",
  org: "bg-[var(--ds-surface-subtle)] text-[color:var(--ds-text-secondary)] dark:bg-purple-900/40 dark:text-purple-300",
  concept: "bg-[var(--ds-surface-subtle)] text-[color:var(--ds-text-tertiary)] dark:bg-gray-800 dark:text-gray-300",
  unknown: "bg-[var(--ds-surface-subtle)] text-[color:var(--ds-text-tertiary)] dark:bg-gray-800 dark:text-gray-400",
}

/**
 * 将底层英文堆栈转换为中文中性友好文案
 */
function formatChapterError(rawError?: string, errorType?: string | null): string {
  if (!rawError) return "章节分析失败，请重试"
  const lower = rawError.toLowerCase()
  if (errorType === "timeout" || lower.includes("timeout") || lower.includes("timed out")) {
    return "模型响应超时（服务商响应耗时过长或网络波动，建议单章重试）"
  }
  if (lower.includes("429") || lower.includes("rate limit") || lower.includes("quota")) {
    return "模型调用频次或配额超限（请稍候片刻再试）"
  }
  if (
    lower.includes("content_filter") ||
    lower.includes("content_policy") ||
    lower.includes("sensitive") ||
    lower.includes("blocked")
  ) {
    return "章节正文触发模型合规安全审核策略拦截"
  }
  if (
    lower.includes("validation error") ||
    lower.includes("model_type") ||
    lower.includes("expected dict") ||
    errorType === "parse_error"
  ) {
    if (lower.includes("world_declarations")) {
      return "模型返回的世界观声明格式不规范（系统已自动优化适配，可点击重新分析）"
    }
    if (lower.includes("characters")) {
      return "模型返回的角色档案格式不规范（字段校验异常）"
    }
    if (lower.includes("relationships")) {
      return "模型返回的人物关系格式不规范（拓扑校验异常）"
    }
    if (lower.includes("locations")) {
      return "模型返回的地理空间格式不规范"
    }
    return "模型输出未通过格式校验（系统已优化适配，可点击重新分析）"
  }
  if (lower.includes("500") || lower.includes("502") || lower.includes("503")) {
    return "上游模型服务出现暂时性故障（HTTP 50x 服务端错误）"
  }
  if (lower.includes("network") || lower.includes("connection")) {
    return "与模型服务的网络通信异常"
  }
  if (/[\u4e00-\u9fa5]/.test(rawError)) {
    return rawError
  }
  return `模型解析异常（${rawError.slice(0, 80)}）`
}

export default function AnalysisPage() {
  const { novelId } = useParams<{ novelId: string }>()
  const navigate = useNavigate()
  const [novel, setNovel] = useState<Novel | null>(null)
  const [loading, setLoading] = useState(true)
  const [, setError] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)

  // Model selector states
  const [modelList, setModelList] = useState<AvailableModelItem[]>([])
  const [globalModel, setGlobalModel] = useState<AvailableModelItem | null>(null)
  const [currentMode, setCurrentMode] = useState<string>("global")
  const [selectedModelId, setSelectedModelId] = useState<string>("")
  const [switchingModel, setSwitchingModel] = useState<boolean>(false)
  const [modelPopoverOpen, setModelPopoverOpen] = useState<boolean>(false)

  const reloadModels = useCallback(() => {
    fetchReaderModels()
      .then((res) => {
        setModelList(res.models || [])
        setGlobalModel(res.global_model)
        setCurrentMode(res.current_mode || "global")
        setSelectedModelId(res.selected_model_id || "")
      })
      .catch((err) => console.warn("获取分析可用模型失败:", err))
  }, [])

  useEffect(() => {
    reloadModels()
  }, [reloadModels])

  // LLM availability check
  const [llmAvailable, setLlmAvailable] = useState<boolean | null>(null)

  // Range analysis
  const [rangeStart, setRangeStart] = useState(1)
  const [rangeEnd, setRangeEnd] = useState(1)
  const [showRangeMode, setShowRangeMode] = useState(false)

  // Cost preview dialog (cloud mode)
  const [showCostPreview, setShowCostPreview] = useState(false)
  const [costEstimate, setCostEstimate] = useState<CostEstimate | null>(null)
  const [costLoading, setCostLoading] = useState(false)
  const [pendingForce, setPendingForce] = useState(false)
  const [pendingRange, setPendingRange] = useState<{ start?: number; end?: number }>({})

  // Re-analysis confirmation
  const [showReanalyzeConfirm, setShowReanalyzeConfirm] = useState(false)

  // Clear data confirmation
  const [showClearConfirm, setShowClearConfirm] = useState(false)
  const [clearing, setClearing] = useState(false)

  // Selected chapter in matrix for inspector
  const [inspectChapter, setInspectChapter] = useState<number | null>(null)
  const [retryingChapter, setRetryingChapter] = useState<number | null>(null)

  // Real DB chapter statuses and counts
  const [chapterStatuses, setChapterStatuses] = useState<Record<number, string>>({})
  const [statusCounts, setStatusCounts] = useState<{
    completed: number
    failed: number
    pending: number
    running: number
  } | null>(null)

  // Retry state
  const [retrying, setRetrying] = useState(false)
  const prevRetryProgressRef = useRef<typeof retryProgress>(null)

  // Budget alert state
  const [budgetToast, setBudgetToast] = useState<string | null>(null)
  const [showBudgetExceeded, setShowBudgetExceeded] = useState(false)
  const budgetWarning80Ref = useRef(false)
  const budgetWarning100Ref = useRef(false)

  // Prescan state
  const [prescanStatus, setPrescanStatus] = useState<PrescanStatus>("pending")
  const [prescanEntityCount, setPrescanEntityCount] = useState(0)
  const [prescanEntities, setPrescanEntities] = useState<EntityDictItem[]>([])
  const [prescanLoading, setPrescanLoading] = useState(false)
  const [prescanExpanded, setPrescanExpanded] = useState(false)
  const prescanPollRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const {
    task,
    progress,
    currentChapter,
    totalChapters,
    stats,
    costStats,
    stageLabel,
    llmModel: wsLlmModel,
    llmProvider: wsLlmProvider,
    failedChapters,
    retryProgress,
    setTask,
    setQualitySummary,
    resetProgress,
    connectWs,
    disconnectWs,
  } = useAnalysisStore()

  // LLM info: prefer real-time WS data, fallback to cached health-check
  const llmInfo = useLlmInfoStore()
  useEffect(() => {
    llmInfo.fetch(true)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const llmLabel = formatLlmLabel(
    wsLlmModel || llmInfo.model,
    wsLlmProvider || llmInfo.provider,
  )

  const isRunning = task?.status === "running"
  const isPaused = task?.status === "paused"
  const isCompleted = task?.status === "completed" || task?.status === "completed_with_errors"
  const isCancelled = task?.status === "cancelled"
  const isActive = isRunning || isPaused

  // Budget threshold checks during analysis
  useEffect(() => {
    if (!costStats?.is_cloud || costStats.monthly_budget_cny <= 0) return
    const pct = costStats.monthly_used_cny / costStats.monthly_budget_cny
    if (pct >= 1 && !budgetWarning100Ref.current) {
      budgetWarning100Ref.current = true
      setShowBudgetExceeded(true)
    } else if (pct >= 0.8 && !budgetWarning80Ref.current) {
      budgetWarning80Ref.current = true
      const remaining = costStats.monthly_budget_cny - costStats.monthly_used_cny
      setBudgetToast(`本月云端预算已用 ${Math.round(pct * 100)}%，剩余 ¥${Math.max(0, remaining).toFixed(2)}`)
      setTimeout(() => setBudgetToast(null), 5000)
    }
  }, [costStats])

  // Reload data when retry completes
  useEffect(() => {
    const wasRetrying = prevRetryProgressRef.current !== null
    prevRetryProgressRef.current = retryProgress
    if (wasRetrying && retryProgress === null && novelId) {
      getLatestAnalysisTask(novelId)
        .then(({ task: t, stats: s, quality: q, failed_chapters: fc, chapter_statuses: cs, status_counts: sc }) => {
          if (t) {
            setTask(t)
            setQualitySummary(q ?? null)
            if (s) useAnalysisStore.setState({ stats: s })
          }
          if (cs) setChapterStatuses(cs)
          if (sc) setStatusCounts(sc)
          useAnalysisStore.setState({
            failedChapters: (fc ?? []).map((f) => ({
              chapter: f.chapter_num,
              title: f.title,
              error: f.analysis_error ?? "Unknown error",
              error_type: f.error_type,
            })),
          })
        })
        .catch((err) => {
          console.warn("刷新重试数据失败", err)
        })
    }
  }, [retryProgress, novelId, setTask, setQualitySummary])

  // Reset budget warning refs when starting new analysis
  useEffect(() => {
    if (isRunning) {
      budgetWarning80Ref.current = false
      budgetWarning100Ref.current = false
    }
  }, [isRunning])

  // Load prescan data
  const loadPrescanData = useCallback(async (nId: string) => {
    try {
      const res = await fetchPrescanStatus(nId)
      setPrescanStatus(res.status)
      setPrescanEntityCount(res.entity_count)
      if (res.status === "completed" && res.entity_count > 0) {
        const dict = await fetchEntityDictionary(nId, undefined, 50)
        setPrescanEntities(dict.data)
      }
    } catch (err) {
      console.warn("预扫描数据暂未就绪", err)
    }
  }, [])

  const handleTriggerPrescan = useCallback(async (force = false) => {
    if (!novelId) return
    setPrescanLoading(true)
    try {
      await triggerPrescan(novelId, force)
      setPrescanStatus("running")
      setPrescanEntities([])
      setPrescanEntityCount(0)
      setPrescanExpanded(false)
    } catch (err) {
      if (String(err).includes("409")) {
        setPrescanStatus("running")
      } else {
        setError(`预扫描触发失败: ${String(err)}`)
      }
    } finally {
      setPrescanLoading(false)
    }
  }, [novelId])

  const prevNovelIdRef = useRef<string | null>(null)

  // Load novel and latest task
  useEffect(() => {
    if (!novelId) return
    let cancelled = false

    const novelChanged = prevNovelIdRef.current !== novelId
    prevNovelIdRef.current = novelId

    if (novelChanged) {
      resetProgress()
      setTask(null)
      setPrescanStatus("pending")
      setPrescanEntityCount(0)
      setPrescanEntities([])
      setPrescanExpanded(false)
    }
    setLoading(true)
    setError(null)

    async function load() {
      try {
        const creativeId = creativeIdFor(novelId!)
        if (creativeId) {
          try {
            await importFromNovel(creativeId) // 批2B：自动同步不带用途，不覆盖已标的参考作品
          } catch (err) {
            console.warn("进入分析页自动校准章节数据失败:", err)
          }
        }

        const [
          n,
          {
            task: latestTask,
            stats: latestStats,
            quality: latestQuality,
            timing: latestTiming,
            failed_chapters: latestFailed,
            retry_progress: latestRetry,
            chapter_statuses: latestChapterStatuses,
            status_counts: latestStatusCounts,
          },
          envCheck,
        ] = await Promise.all([
          fetchNovel(novelId!),
          getLatestAnalysisTask(novelId!),
          checkEnvironment().catch((err) => {
            console.warn("环境检测回退", err)
            return null
          }),
        ])
        if (!cancelled && envCheck) {
          if (envCheck.llm_provider === "ollama") {
            setLlmAvailable(envCheck.ollama_running === true && envCheck.model_available === true)
          } else {
            setLlmAvailable(envCheck.api_available !== false)
          }
          useLlmInfoStore.getState().fetch(true)
        }
        if (cancelled) return
        setNovel(n)
        setRangeEnd(n.total_chapters)
        if (latestChapterStatuses) setChapterStatuses(latestChapterStatuses)
        if (latestStatusCounts) setStatusCounts(latestStatusCounts)

        if (latestTask) {
          setTask(latestTask)
          setQualitySummary(latestQuality ?? null)
          if (latestFailed && latestFailed.length > 0) {
            useAnalysisStore.setState({
              failedChapters: latestFailed.map((fc) => ({
                chapter: fc.chapter_num,
                title: fc.title,
                error: fc.analysis_error ?? "Unknown error",
                error_type: fc.error_type,
              })),
            })
          }
          if (latestTask.status === "running" || latestTask.status === "paused") {
            const total = latestTask.chapter_end - latestTask.chapter_start + 1
            const done = latestTask.current_chapter - latestTask.chapter_start
            const currentStats = useAnalysisStore.getState().stats
            const restHasMore =
              latestStats &&
              latestStats.entities + latestStats.relations + latestStats.events >
                currentStats.entities + currentStats.relations + currentStats.events
            useAnalysisStore.setState({
              currentChapter: latestTask.current_chapter,
              totalChapters: total,
              progress: total > 0 ? Math.round((done / total) * 100) : 0,
              ...(restHasMore ? { stats: latestStats } : {}),
              ...(latestTiming ? { timingStats: latestTiming } : {}),
            })
            connectWs(novelId!)
          } else if (
            (latestTask.status === "completed" || latestTask.status === "completed_with_errors") &&
            latestStats
          ) {
            const total = latestTask.chapter_end - latestTask.chapter_start + 1
            useAnalysisStore.setState({
              currentChapter: latestTask.chapter_end,
              totalChapters: total,
              progress: 100,
              stats: latestStats,
            })
            if (latestRetry) {
              useAnalysisStore.setState({
                retryProgress: {
                  total: latestRetry.total,
                  done: latestRetry.done,
                  currentChapter: latestRetry.current_chapter,
                },
              })
              connectWs(novelId!)
            }
          }
        } else if (novelChanged) {
          resetProgress()
          setTask(null)
        }
        loadPrescanData(novelId!)
      } catch (err) {
        if (!cancelled) setError(String(err))
      } finally {
        if (!cancelled) setLoading(false)
      }
    }

    load()
    return () => {
      cancelled = true
      disconnectWs()
    }
  }, [novelId, setTask, connectWs, disconnectWs, resetProgress, loadPrescanData])

  // Poll prescan status when running
  useEffect(() => {
    if (prescanStatus !== "running" || !novelId) {
      if (prescanPollRef.current) {
        clearInterval(prescanPollRef.current)
        prescanPollRef.current = null
      }
      return
    }

    prescanPollRef.current = setInterval(async () => {
      try {
        const res = await fetchPrescanStatus(novelId)
        setPrescanStatus(res.status)
        setPrescanEntityCount(res.entity_count)
        if (res.status === "completed" || res.status === "failed") {
          if (prescanPollRef.current) {
            clearInterval(prescanPollRef.current)
            prescanPollRef.current = null
          }
          if (res.status === "completed" && res.entity_count > 0) {
            const dict = await fetchEntityDictionary(novelId, undefined, 50)
            setPrescanEntities(dict.data)
          }
        }
      } catch (err) {
        console.warn("轮询预扫描状态失败:", err)
      }
    }, 3000)

    return () => {
      if (prescanPollRef.current) {
        clearInterval(prescanPollRef.current)
        prescanPollRef.current = null
      }
    }
  }, [prescanStatus, novelId])

  const doStartAnalysis = useCallback(
    async (force = false, startCh?: number, endCh?: number) => {
      if (!novelId || !novel) return
      setStarting(true)
      setError(null)
      resetProgress()
      try {
        const cStart = startCh ?? (showRangeMode ? rangeStart : 1)
        const cEnd = endCh ?? (showRangeMode ? rangeEnd : novel.total_chapters)
        const req = {
          chapter_start: cStart,
          chapter_end: cEnd,
          force,
        }
        const { task_id } = await startAnalysis(novelId, req)
        setTask({
          id: task_id,
          novel_id: novelId,
          status: "running",
          chapter_start: cStart,
          chapter_end: cEnd,
          current_chapter: cStart,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        })
        connectWs(novelId)
      } catch (err) {
        setError(String(err))
      } finally {
        setStarting(false)
      }
    },
    [novelId, novel, showRangeMode, rangeStart, rangeEnd, setTask, connectWs, resetProgress],
  )

  const handleStartAnalysis = useCallback(
    async (force = false, startCh?: number, endCh?: number) => {
      if (!novelId || !novel) return
      setPendingForce(force)
      setPendingRange({ start: startCh, end: endCh })
      setCostLoading(true)
      setCostEstimate(null)
      try {
        const est = await fetchCostEstimate(
          novelId,
          startCh ?? (showRangeMode ? rangeStart : undefined),
          endCh ?? (showRangeMode ? rangeEnd : undefined),
        )
        if (est.is_cloud) {
          setCostEstimate(est)
          setShowCostPreview(true)
          return
        }
      } catch {
        // 费用预估失败时绝不绕过确认直接开跑（可能正是云端计费）
        setError('费用预估失败，未开始分析。请检查模型/网络后重试。')
        setCostLoading(false)
        return
      } finally {
        setCostLoading(false)
      }
      doStartAnalysis(force, startCh, endCh)
    },
    [novelId, novel, showRangeMode, rangeStart, rangeEnd, doStartAnalysis],
  )

  const handleCostConfirm = useCallback(() => {
    setShowCostPreview(false)
    doStartAnalysis(pendingForce, pendingRange.start, pendingRange.end)
  }, [pendingForce, pendingRange, doStartAnalysis])

  const handlePause = useCallback(async () => {
    if (!task) return
    try {
      await patchAnalysisTask(task.id, "paused")
      setTask({ ...task, status: "paused" })
    } catch (err) {
      setError(String(err))
    }
  }, [task, setTask])

  const handleResume = useCallback(async () => {
    if (!task || !novelId) return
    try {
      await patchAnalysisTask(task.id, "running")
      setTask({ ...task, status: "running" })
      connectWs(novelId)
    } catch (err) {
      setError(String(err))
    }
  }, [task, novelId, setTask, connectWs])

  const handleCancel = useCallback(async () => {
    if (!task) return
    try {
      await patchAnalysisTask(task.id, "cancelled")
      setTask({ ...task, status: "cancelled" })
    } catch (err) {
      setError(String(err))
    }
  }, [task, setTask])

  const handleReanalyze = useCallback(() => {
    setShowReanalyzeConfirm(true)
  }, [])

  const confirmReanalyze = useCallback(() => {
    setShowReanalyzeConfirm(false)
    handleStartAnalysis(true)
  }, [handleStartAnalysis])

  const handleClearData = useCallback(async () => {
    if (!novelId) return
    setClearing(true)
    setError(null)
    try {
      await clearAnalysisData(novelId)
      setTask(null)
      setChapterStatuses({})
      setStatusCounts({ completed: 0, failed: 0, pending: novel?.total_chapters || 0, running: 0 })
      resetProgress()
      setShowClearConfirm(false)
    } catch (err) {
      setError(String(err))
    } finally {
      setClearing(false)
    }
  }, [novelId, novel, setTask, resetProgress])

  const handleRetrySingleChapter = useCallback(
    async (ch: number) => {
      if (!novelId) return
      // 单章重试同样走费用确认，不许绕过
      setRetryingChapter(ch)
      try { await handleStartAnalysis(true, ch, ch) } finally { setRetryingChapter(null) }
    },
    [novelId, handleStartAnalysis],
  )

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center">
        <p className="text-muted-foreground">正在加载推演分析数据…</p>
      </div>
    )
  }

  if (!novel) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4">
        <p className="text-muted-foreground">未找到该作品分析数据</p>
        <Button variant="outline" onClick={() => navigate("/")}>
          返回作品列表
        </Button>
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-6xl overflow-auto p-6 md:p-8 space-y-6 h-full select-text">
      {/* 顶部面包屑与快捷跳转 */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              const cId = creativeIdFor(novelId!)
              if (cId) {
                // 测试债收尾：编辑器路由是 /chapters/:novelId（与孵化/侧栏先例一致），
                // 原 /editor/${cId} 是死链（路由表里不存在，点了 404）
                navigate(`/chapters/${cId}`)
              } else {
                navigate(-1)
              }
            }}
            className="gap-1.5 text-xs"
          >
            <ArrowLeft className="size-3.5" />
            返回编辑器
          </Button>
          <span className="font-bold text-lg truncate max-w-xs">{novel.title}</span>
          <Badge variant="secondary" className="text-xs">
            创作作品
          </Badge>
        </div>

        {/* 模型切换器 */}
        <div className="relative inline-block">
          <button
            type="button"
            disabled={switchingModel}
            onClick={() => setModelPopoverOpen(!modelPopoverOpen)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border/80 bg-muted/40 hover:bg-muted/80 px-2.5 py-1 text-xs font-mono transition"
            title="点击切换用于全书分析的 AI 模型"
          >
            <Sparkles className="size-3 text-primary" />
            <span>
              模型: {currentMode === "global"
                ? `跟随全局 (${globalModel ? globalModel.name : "云端"})`
                : currentMode === "ollama"
                ? `Ollama: ${selectedModelId || "本地"}`
                : (modelList.find((m) => m.id === selectedModelId)?.name || llmLabel || "已选模型")}
            </span>
            <ChevronDown className="size-3 text-muted-foreground ml-0.5" />
          </button>

          {modelPopoverOpen && (
            <div
              style={{ zIndex: DS_Z.panel }}
              className="absolute right-0 top-full mt-1.5 w-72 rounded-xl border border-border bg-card p-2 shadow-lg space-y-1"
            >
              <div className="px-2 py-1 text-[11px] font-semibold text-muted-foreground">
                选择推演分析使用的 AI 模型
              </div>

              {/* 选项 1：跟随全局 */}
              <button
                type="button"
                onClick={async () => {
                  setSwitchingModel(true)
                  try {
                    await selectReaderModel("global")
                    setCurrentMode("global")
                    setSelectedModelId("")
                    await llmInfo.fetch(true)
                    reloadModels()
                    setModelPopoverOpen(false)
                  } catch (err) {
                    console.warn("切换全局模型失败:", err)
                  } finally {
                    setSwitchingModel(false)
                  }
                }}
                className={cn(
                  "w-full flex items-center justify-between rounded-lg px-2.5 py-2 text-xs text-left transition",
                  currentMode === "global" ? "bg-primary/10 text-primary font-medium" : "hover:bg-muted"
                )}
              >
                <div className="flex items-center gap-2 truncate">
                  <span>🌐</span>
                  <div className="truncate">
                    <div className="font-medium truncate">跟随系统全局激活模型</div>
                    <div className="text-[10px] text-muted-foreground truncate">
                      {globalModel ? `${globalModel.name} (${globalModel.provider})` : "正在读取…"}
                    </div>
                  </div>
                </div>
                {currentMode === "global" && <span className="text-primary font-bold">✓</span>}
              </button>

              {/* 选项 2：配置的具体模型 */}
              {modelList.length > 0 && (
                <div className="pt-1 border-t border-border/40">
                  <div className="px-2 py-0.5 text-[10px] text-muted-foreground">已配置模型库</div>
                  {modelList.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      onClick={async () => {
                        setSwitchingModel(true)
                        try {
                          await selectReaderModel("custom", m.id)
                          setCurrentMode("custom")
                          setSelectedModelId(m.id)
                          await llmInfo.fetch(true)
                          reloadModels()
                          setModelPopoverOpen(false)
                        } catch (err) {
                          console.warn("切换模型失败:", err)
                        } finally {
                          setSwitchingModel(false)
                        }
                      }}
                      className={cn(
                        "w-full flex items-center justify-between rounded-lg px-2.5 py-1.5 text-xs text-left transition",
                        currentMode === "custom" && selectedModelId === m.id
                          ? "bg-primary/10 text-primary font-medium"
                          : "hover:bg-muted"
                      )}
                    >
                      <span className="truncate">{m.name}</span>
                      {currentMode === "custom" && selectedModelId === m.id && (
                        <span className="text-primary font-bold">✓</span>
                      )}
                    </button>
                  ))}
                </div>
              )}

              {/* 选项 3：本地 Ollama */}
              <button
                type="button"
                onClick={async () => {
                  setSwitchingModel(true)
                  try {
                    await selectReaderModel("ollama", "qwen3:8b")
                    setCurrentMode("ollama")
                    setSelectedModelId("qwen3:8b")
                    await llmInfo.fetch(true)
                    reloadModels()
                    setModelPopoverOpen(false)
                  } catch (err) {
                    console.warn("切换模型失败:", err)
                  } finally {
                    setSwitchingModel(false)
                  }
                }}
                className={cn(
                  "w-full flex items-center justify-between rounded-lg px-2.5 py-2 text-xs text-left transition border-t border-border/40 mt-1",
                  currentMode === "ollama" ? "bg-primary/10 text-primary font-medium" : "hover:bg-muted"
                )}
              >
                <div className="flex items-center gap-2">
                  <span>💻</span>
                  <div>
                    <div className="font-medium">本地 Ollama</div>
                    <div className="text-[10px] text-muted-foreground">qwen3:8b（完全本地离线）</div>
                  </div>
                </div>
                {currentMode === "ollama" && <span className="text-primary font-bold">✓</span>}
              </button>
            </div>
          )}
        </div>
      </div>

      {/* 核心统计卡片三连 */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <Card className="shadow-none border-border/80">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <span className="text-xs text-muted-foreground">提取实体总数</span>
              <Layers className="size-4 text-[color:var(--ds-info-500)] dark:text-sky-500" />
            </div>
            <CardTitle className="text-2xl font-bold">{stats.entities}</CardTitle>
          </CardHeader>
          <CardContent className="pt-0 text-xs text-muted-foreground">
            覆盖人物角色、宗门派系、秘境据点与规则概念
          </CardContent>
        </Card>

        <Card className="shadow-none border-border/80">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <span className="text-xs text-muted-foreground">关系互动网络</span>
              <Network className="size-4 text-[color:var(--ds-brand-600)] dark:text-indigo-500" />
            </div>
            <CardTitle className="text-2xl font-bold">{stats.relations}</CardTitle>
          </CardHeader>
          <CardContent className="pt-0 text-xs text-muted-foreground">
            社交图谱、敌友对立、师徒传承与阵营归属
          </CardContent>
        </Card>

        <Card className="shadow-none border-border/80">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <span className="text-xs text-muted-foreground">剧情核心事件</span>
              <Sparkles className="size-4 text-[color:var(--ds-warning-500)] dark:text-amber-500" />
            </div>
            <CardTitle className="text-2xl font-bold">{stats.events}</CardTitle>
          </CardHeader>
          <CardContent className="pt-0 text-xs text-muted-foreground">
            大事件时间线、伏笔因果链与核心矛盾爆发点
          </CardContent>
        </Card>
      </div>

      {/* 运行中 / 暂停状态卡片 */}
      {isActive && (
        <Card className="border-[var(--ds-info-500)]/30 bg-[var(--ds-info)]/5 dark:border-sky-500/30 dark:bg-sky-500/5">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <span className="relative flex size-2.5">
                  <span className={cn("absolute inline-flex size-full rounded-full bg-[var(--ds-info)] opacity-75 dark:bg-sky-400", isRunning && "animate-ping")} />
                  <span className="relative inline-flex size-2.5 rounded-full bg-[var(--ds-info)] dark:bg-sky-500" />
                </span>
                <CardTitle className="text-sm font-semibold">
                  {isRunning ? "全书结构化推演中…" : "分析任务已暂停"}
                </CardTitle>
              </div>
              <div className="flex items-center gap-2">
                {isRunning ? (
                  <Button size="sm" variant="outline" onClick={handlePause} className="h-7 text-xs">
                    <Pause className="mr-1 size-3" /> 暂停
                  </Button>
                ) : (
                  <Button size="sm" variant="default" onClick={handleResume} className="h-7 text-xs">
                    <Play className="mr-1 size-3" /> 继续分析
                  </Button>
                )}
                <Button size="sm" variant="ghost" onClick={handleCancel} className="h-7 text-xs text-[color:var(--ds-error-500)] hover:text-[color:var(--ds-error-500)] dark:text-rose-500 dark:hover:text-rose-600">
                  取消分析
                </Button>
              </div>
            </div>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>正在分析第 {currentChapter} 章 / 共 {totalChapters} 章</span>
              <span>当前进度 {progress}%</span>
            </div>
            <Progress value={progress} className="h-2" />
            {stageLabel && <div className="text-xs text-muted-foreground font-mono">{stageLabel}</div>}
          </CardContent>
        </Card>
      )}

      {/* 章节状态阵列 */}
      <ChapterMatrixView
        totalChapters={novel.total_chapters}
        currentChapter={currentChapter}
        task={task}
        failedChapters={failedChapters}
        isRunning={isRunning}
        isPaused={isPaused}
        isCompleted={isCompleted}
        chapterStatuses={chapterStatuses}
        statusCounts={statusCounts}
        onSelectChapter={(ch) => setInspectChapter(ch)}
      />

      {/* 分析成果直达卡片 */}
      {(isCompleted || stats.entities > 0) && (
        <AnalysisResultCards
          novelId={novelId!}
          stats={stats}
          totalChapters={novel.total_chapters}
          navigate={navigate}
        />
      )}

      {/* 分析任务与范围控制卡片 */}
      {!isActive && (
        <Card className="shadow-none border-border/80">
          <CardHeader className="pb-3">
            <CardTitle className="text-base flex items-center gap-2">
              <SlidersHorizontal className="size-4 text-primary" />
              分析任务与章节范围控制
            </CardTitle>
            <CardDescription className="text-xs">
              选择分析范围开始全书结构化推演。已完成章节将智能复用缓存，跳过重复计算。
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant={!showRangeMode ? "default" : "outline"}
                size="sm"
                onClick={() => {
                  setShowRangeMode(false)
                  setRangeStart(1)
                  setRangeEnd(novel.total_chapters)
                }}
              >
                全书分析（第 1 ~ {novel.total_chapters} 章）
              </Button>
              {novel.total_chapters >= 50 && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setShowRangeMode(true)
                    setRangeStart(1)
                    setRangeEnd(50)
                  }}
                >
                  前 50 章试跑
                </Button>
              )}
              {novel.total_chapters >= 100 && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setShowRangeMode(true)
                    setRangeStart(1)
                    setRangeEnd(100)
                  }}
                >
                  前 100 章分析
                </Button>
              )}
              <Button
                variant={showRangeMode ? "secondary" : "ghost"}
                size="sm"
                onClick={() => setShowRangeMode((v) => !v)}
              >
                自定义范围…
              </Button>
            </div>

            {showRangeMode && (
              <div className="flex items-center gap-3 p-3 rounded-lg bg-muted/30 border border-border/50 text-xs">
                <div className="flex items-center gap-2">
                  <Label htmlFor="range-start">起始章:</Label>
                  <Input
                    id="range-start"
                    type="number"
                    min={1}
                    max={rangeEnd}
                    value={rangeStart}
                    onChange={(e) => setRangeStart(Math.max(1, Number(e.target.value)))}
                    className="w-20 h-8 text-xs font-mono"
                  />
                </div>
                <span>至</span>
                <div className="flex items-center gap-2">
                  <Label htmlFor="range-end">结束章:</Label>
                  <Input
                    id="range-end"
                    type="number"
                    min={rangeStart}
                    max={novel.total_chapters}
                    value={rangeEnd}
                    onChange={(e) => setRangeEnd(Math.min(novel.total_chapters, Number(e.target.value)))}
                    className="w-20 h-8 text-xs font-mono"
                  />
                </div>
                <span className="text-muted-foreground">（共 {Math.max(0, rangeEnd - rangeStart + 1)} 章）</span>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <Button
                onClick={() => handleStartAnalysis(false)}
                disabled={starting || isActive || llmAvailable === false}
                className="gap-1.5"
              >
                {starting ? <RefreshCw className="size-4 animate-spin" /> : <Play className="size-4" />}
                {starting ? "启动中…" : isCompleted ? "追加/继续分析" : "开始全书分析"}
              </Button>

              {(isCompleted || isCancelled) && (
                <Button variant="outline" onClick={handleReanalyze}>
                  <RotateCcw className="mr-1.5 size-4" />
                  强制重新分析
                </Button>
              )}

              {failedChapters.length > 0 && (
                <Button
                  variant="outline"
                  onClick={async () => {
                    setRetrying(true)
                    connectWs(novelId!)
                    try {
                      await retryFailedChapters(novelId!)
                    } catch (err) {
                      setError(`重试失败: ${String(err)}`)
                      setRetrying(false)
                    }
                  }}
                  disabled={retrying || retryProgress !== null}
                >
                  <RefreshCw className={cn("mr-1.5 size-4", retrying && "animate-spin")} />
                  {retryProgress
                    ? `重试中 ${retryProgress.done}/${retryProgress.total}`
                    : `一键重试全部失败章节 (${failedChapters.length})`}
                </Button>
              )}

              {novel && llmAvailable !== false && (
                <span className="text-xs text-muted-foreground">
                  预计单章耗时 ~2.5s (本地/云端) · 资源就绪
                </span>
              )}
            </div>
          </CardContent>
        </Card>
      )}

      {/* 前置辅助：实体词典预扫描折叠卡片 */}
      <PrescanCard
        status={prescanStatus}
        entityCount={prescanEntityCount}
        entities={prescanEntities}
        loading={prescanLoading}
        expanded={prescanExpanded}
        llmLabel={llmLabel}
        onToggleExpand={() => setPrescanExpanded((v) => !v)}
        onTrigger={handleTriggerPrescan}
      />

      {/* 失败章节明细卡片 */}
      {failedChapters.length > 0 && (
        <Card className="border-[var(--ds-error-500)]/30 bg-[var(--ds-error)]/5 dark:border-rose-500/30 dark:bg-rose-500/5">
          <CardHeader className="pb-3">
            <CardTitle className="text-base text-[color:var(--ds-error-500)] dark:text-rose-400 flex items-center justify-between">
              <span className="flex items-center gap-2">
                <XCircle className="size-4" />
                失败章节明细 ({failedChapters.length})
              </span>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="space-y-2 max-h-60 overflow-y-auto">
              {failedChapters.map((fc) => (
                <li
                  key={fc.chapter}
                  className="flex items-center justify-between rounded-lg border border-border/60 bg-card p-2.5 text-xs"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <Badge variant="outline" className="font-mono text-xs">
                      第 {fc.chapter} 章
                    </Badge>
                    {fc.title && <span className="font-medium truncate">{fc.title}</span>}
                    <span className="text-muted-foreground truncate" title={fc.error}>
                      {formatChapterError(fc.error, fc.error_type)}
                    </span>
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-7 text-xs text-primary"
                    disabled={retryingChapter === fc.chapter}
                    onClick={() => handleRetrySingleChapter(fc.chapter)}
                  >
                    {retryingChapter === fc.chapter ? "重试中…" : "重试该章"}
                  </Button>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}

      {/* 数据维护 */}
      <div className="flex items-center justify-between pt-4 border-t border-border/60 text-xs text-muted-foreground">
        <span>数据维护与管理</span>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => setShowClearConfirm(true)}
          className="text-xs text-[color:var(--ds-error-500)] hover:text-[color:var(--ds-error-500)] hover:bg-[var(--ds-error)]/10 dark:text-rose-600 dark:hover:text-rose-700 dark:hover:bg-rose-500/10"
        >
          清除此作品分析数据
        </Button>
      </div>

      {/* 单章状态明细弹窗 */}
      {inspectChapter !== null && (
        <AlertDialog open={inspectChapter !== null} onOpenChange={() => setInspectChapter(null)}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>第 {inspectChapter} 章 状态明细</AlertDialogTitle>
              <AlertDialogDescription>
                {(() => {
                  const failed = failedChapters.find((f) => f.chapter === inspectChapter)
                  if (failed) {
                    const chineseErr = formatChapterError(failed.error, failed.error_type)
                    return (
                      <div className="space-y-2 text-left">
                        <div className="text-sm font-medium text-destructive">
                          该章节分析失败：{chineseErr}
                        </div>
                        {failed.error && (
                          <details className="mt-2 rounded bg-muted/40 p-2 text-xs text-muted-foreground">
                            <summary className="cursor-pointer font-medium">技术明细与错误原文</summary>
                            <pre className="mt-1 font-mono text-[10px] whitespace-pre-wrap break-all opacity-85">
                              {failed.error}
                            </pre>
                          </details>
                        )}
                      </div>
                    )
                  }
                  if (chapterStatuses[inspectChapter] === "completed" || inspectChapter < currentChapter || isCompleted) {
                    return "该章节已成功完成分析提取，实体与关系已并入图谱。"
                  }
                  if (inspectChapter === currentChapter && isActive) {
                    return "该章节正在由 AI 引擎分析中…"
                  }
                  return "该章节处于待分析队列中。"
                })()}
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>关闭</AlertDialogCancel>
              <AlertDialogAction
                onClick={() => {
                  const ch = inspectChapter
                  setInspectChapter(null)
                  handleRetrySingleChapter(ch)
                }}
              >
                单独重新分析此章
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}

      {/* 确认重新分析弹窗 */}
      <AlertDialog open={showReanalyzeConfirm} onOpenChange={setShowReanalyzeConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确认重新分析全书</AlertDialogTitle>
            <AlertDialogDescription>
              将重新分析所选范围内的所有章节（包括已完成章节），现有分析图谱将被更新覆盖。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={confirmReanalyze}>确认重新分析</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* 清除数据确认弹窗 */}
      <AlertDialog open={showClearConfirm} onOpenChange={setShowClearConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确认清除所有分析数据</AlertDialogTitle>
            <AlertDialogDescription>
              此操作将删除该小说的所有分析结果（人物图谱、世界地图缓存、时间线记录）。正文文本不会被删除。此操作不可逆。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={clearing}>取消</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleClearData}
              disabled={clearing}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {clearing ? "清除中…" : "确认清除"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* 费用预览 */}
      <CostPreviewDialog
        open={showCostPreview}
        onOpenChange={setShowCostPreview}
        estimate={costEstimate}
        loading={costLoading}
        onConfirm={handleCostConfirm}
      />

      {/* 预算超额提示 */}
      <AlertDialog open={showBudgetExceeded} onOpenChange={setShowBudgetExceeded}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>已达月度预算上限</AlertDialogTitle>
            <AlertDialogDescription>
              本月云端 AI 消费已达预算上限 ¥{costStats?.monthly_budget_cny?.toFixed(0)}。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <Button
              variant="outline"
              onClick={() => {
                setShowBudgetExceeded(false)
                handlePause()
              }}
            >
              暂停分析
            </Button>
            <Button variant="outline" onClick={() => setShowBudgetExceeded(false)}>
              继续分析
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {budgetToast && (
        <div className="fixed bottom-6 left-1/2 -translate-x-1/2 z-50 bg-[var(--ds-warning)]/15 text-[color:var(--ds-warning-500)] dark:text-amber-200 border border-[var(--ds-warning-500)]/30 rounded-lg px-4 py-2 text-sm shadow-lg dark:bg-amber-500/15 dark:border-amber-500/30">
          {budgetToast}
        </div>
      )}
    </div>
  )
}

/**
 * 章节状态可视化阵列 (Chapter Matrix View)
 */
function ChapterMatrixView({
  totalChapters,
  currentChapter,
  task,
  failedChapters,
  isRunning,
  isPaused,
  isCompleted,
  chapterStatuses,
  statusCounts,
  onSelectChapter,
}: {
  totalChapters: number
  currentChapter: number
  task: import("@/reader/api/types").AnalysisTask | null
  failedChapters: Array<{ chapter: number; error: string }>
  isRunning: boolean
  isPaused: boolean
  isCompleted: boolean
  chapterStatuses?: Record<number, string>
  statusCounts?: { completed: number; failed: number; pending: number; running: number } | null
  onSelectChapter: (chapter: number) => void
}) {
  const [activeTab, setActiveTab] = useState(0)
  const pageSize = 80
  const tabCount = Math.ceil(totalChapters / pageSize)

  const failedSet = useMemo(() => new Set(failedChapters.map((f) => f.chapter)), [failedChapters])

  // Count states: prefer real DB counts if available
  const { completedCount, failedCount, runningCount, pendingCount } = useMemo(() => {
    if (statusCounts) {
      return {
        completedCount: statusCounts.completed,
        failedCount: Math.max(failedSet.size, statusCounts.failed),
        runningCount: isRunning || isPaused ? Math.max(1, statusCounts.running) : statusCounts.running,
        pendingCount: statusCounts.pending,
      }
    }
    let completed = 0
    let failed = failedSet.size
    let running = isRunning || isPaused ? 1 : 0
    if (isCompleted) {
      completed = Math.max(0, totalChapters - failed)
    } else if (currentChapter > 0) {
      completed = Math.max(0, currentChapter - 1 - failed)
    }
    const pending = Math.max(0, totalChapters - completed - failed - running)
    return {
      completedCount: completed,
      failedCount: failed,
      runningCount: running,
      pendingCount: pending,
    }
  }, [totalChapters, currentChapter, failedSet, isRunning, isPaused, isCompleted, statusCounts])

  const displayedChapters = useMemo(() => {
    if (tabCount <= 1) {
      return Array.from({ length: totalChapters }, (_, i) => i + 1)
    }
    const start = activeTab * pageSize + 1
    const end = Math.min(totalChapters, (activeTab + 1) * pageSize)
    return Array.from({ length: end - start + 1 }, (_, i) => start + i)
  }, [totalChapters, tabCount, activeTab])

  const getChapterStatus = useCallback(
    (ch: number) => {
      if (failedSet.has(ch)) return "failed"
      if (isRunning && ch === currentChapter) return "running"
      if (isPaused && ch === currentChapter) return "paused"
      if (chapterStatuses && chapterStatuses[ch]) {
        const s = chapterStatuses[ch]
        if (s === "completed") return "completed"
        if (s === "failed") return "failed"
        if (s === "running" && isRunning) return "running"
        return "pending"
      }
      if (isCompleted) {
        if (task && (ch < task.chapter_start || ch > task.chapter_end)) return "unselected"
        return "completed"
      }
      if (currentChapter > 0 && ch < currentChapter) return "completed"
      return "pending"
    },
    [failedSet, isRunning, isPaused, isCompleted, currentChapter, task, chapterStatuses],
  )

  return (
    <Card className="shadow-none border-border/80">
      <CardHeader className="pb-3">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <CardTitle className="text-base flex items-center gap-2">
            <BarChart3 className="size-4 text-primary" />
            章节分析阵列
          </CardTitle>

          <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground font-mono">
            <span className="flex items-center gap-1.5">
              <span className="size-2 rounded-full bg-[var(--ds-success)] dark:bg-emerald-500" />
              已完成 {completedCount}
            </span>
            <span className="flex items-center gap-1.5">
              <span className="size-2 rounded-full bg-[var(--ds-info)] animate-pulse dark:bg-sky-500" />
              分析中 {runningCount}
            </span>
            <span className="flex items-center gap-1.5">
              <span className="size-2 rounded-full bg-[var(--ds-error)] dark:bg-rose-500" />
              失败 {failedCount}
            </span>
            <span className="flex items-center gap-1.5">
              <span className="size-2 rounded-full bg-muted-foreground/30" />
              待跑 {pendingCount}
            </span>
          </div>
        </div>

        {tabCount > 1 && (
          <div className="flex flex-wrap gap-1.5 pt-2">
            {Array.from({ length: tabCount }, (_, idx) => {
              const start = idx * pageSize + 1
              const end = Math.min(totalChapters, (idx + 1) * pageSize)
              return (
                <Button
                  key={idx}
                  size="sm"
                  variant={activeTab === idx ? "secondary" : "ghost"}
                  className="h-7 px-2.5 text-xs font-mono"
                  onClick={() => setActiveTab(idx)}
                >
                  {start}~{end}章
                </Button>
              )
            })}
          </div>
        )}
      </CardHeader>

      <CardContent>
        <div className="grid grid-cols-6 sm:grid-cols-10 md:grid-cols-12 lg:grid-cols-16 xl:grid-cols-20 gap-1.5 max-h-72 overflow-y-auto p-1">
          {displayedChapters.map((ch) => {
            const status = getChapterStatus(ch)
            return (
              <button
                key={ch}
                type="button"
                onClick={() => onSelectChapter(ch)}
                title={`第 ${ch} 章 (${status}) - 点击查看/重析`}
                className={cn(
                  "h-8 rounded text-xs font-mono flex items-center justify-center transition border select-none",
                  status === "completed" &&
                    "bg-[var(--ds-success)]/15 border-[var(--ds-success-500)]/30 text-[color:var(--ds-success-500)] dark:text-emerald-300 hover:bg-[var(--ds-success)]/25 dark:bg-emerald-500/15 dark:border-emerald-500/30 dark:hover:bg-emerald-500/25",
                  status === "running" &&
                    "bg-[var(--ds-info)]/20 border-[color:var(--ds-info-500)] text-[color:var(--ds-info-500)] dark:text-sky-300 animate-pulse font-bold dark:bg-sky-500/20 dark:border-sky-500",
                  status === "paused" &&
                    "bg-[var(--ds-warning)]/20 border-[color:var(--ds-warning-500)] text-[color:var(--ds-warning-500)] dark:text-amber-300 dark:bg-amber-500/20 dark:border-amber-500",
                  status === "failed" &&
                    "bg-[var(--ds-error)]/20 border-[var(--ds-error-500)]/50 text-[color:var(--ds-error-500)] dark:text-rose-300 hover:bg-[var(--ds-error)]/30 dark:bg-rose-500/20 dark:border-rose-500/50 dark:hover:bg-rose-500/30",
                  status === "pending" &&
                    "bg-muted/40 border-border/50 text-muted-foreground hover:bg-muted/80",
                  status === "unselected" && "bg-transparent border-border/30 text-muted-foreground/40",
                )}
              >
                {ch}
                {status === "completed" && <span className="text-[9px] ml-0.5 opacity-70">✓</span>}
              </button>
            )
          })}
        </div>
      </CardContent>
    </Card>
  )
}

/**
 * 分析成果转化直通车 (Action Cards)
 */
function AnalysisResultCards({
  novelId,
  stats,
  totalChapters,
  navigate,
}: {
  novelId: string
  stats: import("@/reader/api/types").AnalysisStats
  totalChapters: number
  navigate: (path: string) => void
}) {
  const tools = [
    {
      key: "graph",
      tab: "character",
      title: "人物关系图谱",
      icon: Network,
      color: "text-[color:var(--ds-info-500)] dark:text-sky-500",
      tag: `${stats.entities} 位关键实体`,
      desc: "透视登场人物亲疏、师徒敌友与阵营归属关系网。",
    },
    {
      key: "map",
      tab: "geography",
      title: "世界地理格局",
      icon: Map,
      color: "text-[color:var(--ds-success-500)] dark:text-emerald-500",
      tag: "空间地理版图",
      desc: "纵览宗门秘境、帝国城池与地理版图空间分布。",
    },
    {
      key: "timeline",
      tab: "timeline",
      title: "故事脉络时间线",
      icon: Clock,
      color: "text-[color:var(--ds-warning-500)] dark:text-amber-500",
      tag: `${stats.events} 场关键剧情事件`,
      desc: "按时序编年排布大事件，防止剧情与人物时间线冲突。",
    },
    {
      key: "bible",
      tab: "world",
      title: "小说百科设定集",
      icon: BookOpen,
      color: "text-[color:var(--ds-brand-600)] dark:text-indigo-500",
      tag: "世界观词条库",
      desc: "结构化归纳功法境界、法宝神兵、组织规约与世界法则。",
    },
    {
      key: "factions",
      tab: "factions",
      title: "各方势力格局",
      icon: Shield,
      color: "text-[color:var(--ds-text-secondary)] dark:text-purple-500",
      tag: "门派世家同盟",
      desc: "分析正邪阵营对峙、宗门底蕴与势力等级阶梯。",
    },
    // 批2B：原「剧情冲突网络」卡在大纲设定总览里没有对应页签，
    // 点击只落默认页（假入口），已删；有冲突页签再加回。
  ]

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="text-base font-bold flex items-center gap-2">
          <Sparkles className="size-4 text-primary" />
          推演成果直达（数据已沉淀，一键探索）
        </h2>
        <span className="text-xs text-muted-foreground">
          基于 {totalChapters} 章小说自动提炼
        </span>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        {tools.map((t) => {
          const Icon = t.icon
          return (
            <Card
              key={t.key}
              onClick={() => navigate(t.tab === "timeline" ? `/chapters/${creativeIdFor(novelId)}?open=timeline` : `/chapters/${creativeIdFor(novelId)}?outlineTab=${t.tab}`)}
              className="group cursor-pointer hover:border-primary/50 hover:shadow-md transition-all border-border/80"
            >
              <CardHeader className="p-4 pb-2">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <div className="p-2 rounded-lg bg-muted/60 group-hover:bg-primary/10 transition-colors">
                      <Icon className={cn("size-4", t.color)} />
                    </div>
                    <CardTitle className="text-sm font-semibold">{t.title}</CardTitle>
                  </div>
                  <Badge variant="secondary" className="font-mono text-[11px]">
                    {t.tag}
                  </Badge>
                </div>
              </CardHeader>
              <CardContent className="p-4 pt-1">
                <p className="text-xs text-muted-foreground leading-relaxed line-clamp-2">
                  {t.desc}
                </p>
                <div className="mt-3 flex items-center gap-1 text-xs font-medium text-primary group-hover:translate-x-0.5 transition-transform">
                  <span>立即探索</span>
                  <ArrowRight className="size-3" />
                </div>
              </CardContent>
            </Card>
          )
        })}
      </div>
    </div>
  )
}

/**
 * 预扫描折叠卡片
 */
function PrescanCard({
  status,
  entityCount,
  entities,
  loading,
  expanded,
  llmLabel,
  onToggleExpand,
  onTrigger,
}: {
  status: PrescanStatus
  entityCount: number
  entities: EntityDictItem[]
  loading: boolean
  expanded: boolean
  llmLabel: string
  onToggleExpand: () => void
  onTrigger: (force?: boolean) => void
}) {
  const typeCounts = useMemo(() => {
    const counts: Record<string, number> = {}
    for (const e of entities) {
      counts[e.entity_type] = (counts[e.entity_type] || 0) + 1
    }
    return counts
  }, [entities])

  const visibleEntities = expanded ? entities : entities.slice(0, 6)

  return (
    <Card className="shadow-none border-border/80">
      <CardHeader className="py-3 px-4">
        <div className="flex items-center justify-between">
          <button
            type="button"
            onClick={onToggleExpand}
            className="flex items-center gap-2 text-sm font-medium hover:text-primary transition-colors text-left"
          >
            {expanded ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
            <span>前置辅助：实体词典预扫描</span>
            {status === "completed" && (
              <Badge variant="secondary" className="text-xs font-normal">
                已索引 {entityCount} 个实体
              </Badge>
            )}
            {status === "running" && (
              <Badge className="bg-[var(--ds-info)]/15 text-[color:var(--ds-info-500)] dark:text-sky-300 border-[var(--ds-info-500)]/30 text-xs font-normal dark:bg-sky-500/15 dark:border-sky-500/30">
                扫描中…{llmLabel ? ` (${llmLabel})` : ""}
              </Badge>
            )}
          </button>

          <div className="flex items-center gap-1.5">
            <Button
              size="sm"
              variant="ghost"
              onClick={() => onTrigger(false)}
              disabled={loading || status === "running"}
              className="h-7 text-xs"
            >
              {loading ? <RefreshCw className="size-3 animate-spin mr-1" /> : null}
              {status === "running" ? "扫描中…" : status === "completed" ? "重新预扫" : "开始预扫"}
            </Button>
            {status === "running" && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => onTrigger(true)}
                disabled={loading}
                className="h-7 text-xs text-muted-foreground hover:text-[color:var(--ds-error-500)] dark:hover:text-rose-600"
                title="若扫描异常卡住，可点击强制重置并重新扫描"
              >
                重置
              </Button>
            )}
          </div>
        </div>
      </CardHeader>

      {expanded && (
        <CardContent className="pt-0 px-4 pb-4 border-t border-border/40 mt-1 space-y-3">
          <p className="text-xs text-muted-foreground pt-2">
            预扫描通过轻量模型快速提取高频词与专有名词建立词典，提升后续逐章分析时的实体对齐准确率。
          </p>

          {entities.length > 0 && (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(typeCounts).map(([type, count]) => (
                  <Badge
                    key={type}
                    variant="secondary"
                    className={cn("text-xs font-normal", TYPE_BADGE_COLORS[type] || TYPE_BADGE_COLORS.unknown)}
                  >
                    {TYPE_LABELS[type] || type} ({count})
                  </Badge>
                ))}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-2 max-h-56 overflow-y-auto p-1">
                {visibleEntities.map((e) => (
                  <div
                    key={`${e.entity_type}-${e.name}`}
                    className="flex items-center justify-between rounded border border-border/50 px-2 py-1 text-xs bg-muted/20"
                  >
                    <span className="font-medium truncate">{e.name}</span>
                    <span className="text-muted-foreground font-mono text-[11px] ml-2 shrink-0">
                      &times;{e.frequency}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </CardContent>
      )}
    </Card>
  )
}

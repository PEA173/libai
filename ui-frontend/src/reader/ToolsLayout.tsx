import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react"
import { Navigate, useNavigate, useParams, useSearchParams } from "react-router-dom"
import {
  ArrowLeft,
  BarChart3,
  BookOpen,
  Loader2,
} from "lucide-react"
import { LEGACY_TOOL_LABELS, TOOL_LABELS } from "@/reader/toolLabels"
import { fetchNovel, getLatestAnalysisTask, startAnalysis } from "@/reader/api/client"
import {
  creativeIdFor,
  getImportStatus,
  importFromNovel,
  PURPOSE_DESC,
  PURPOSE_LABEL,
  readerIdFor,
} from "@/reader/api/bridge"
import type { Novel } from "@/reader/api/types"
import { useSettingsStore } from "@/stores/useSettingsStore"

const AnalysisPage = lazy(() => import("@/reader/pages/AnalysisPage"))
const OutlinePage = lazy(() => import("@/reader/pages/OutlinePage"))

interface ToolDef {
  key: string
  label: string
  icon: React.ComponentType<{ className?: string }>
  page: React.LazyExoticComponent<React.ComponentType>
}

export const TOOLS: ToolDef[] = [
  { key: "analysis", label: TOOL_LABELS.analysis, icon: BarChart3, page: AnalysisPage },
  { key: "outline", label: TOOL_LABELS.outline, icon: BookOpen, page: OutlinePage },
]

/** 兼容旧链接：所有六大维度旧链接均平滑合流映射至大纲设定总览 */
const TOOL_ALIASES: Record<string, string> = {
  graph: "outline",
  map: "outline",
  timeline: "outline",
  bible: "outline",
  factions: "outline",
  conflicts: "outline",
  encyclopedia: "outline",
  read: "outline",
}

type Purpose = "creative" | "reference"

/**
 * 创作数据桥接：当前小说未同步到 reader 库时的引导面板（含用途选择）
 */
function ImportPanel({
  readerNovelId,
  onImported,
}: {
  readerNovelId: string
  onImported: (purpose: Purpose) => void
}) {
  const [importing, setImporting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [purpose, setPurpose] = useState<Purpose>("creative")

  async function handleImport() {
    setImporting(true)
    setError(null)
    try {
      await importFromNovel(creativeIdFor(readerNovelId), purpose)
      onImported(purpose)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setImporting(false)
    }
  }

  return (
    <div className="flex flex-1 items-center justify-center bg-background p-6">
      <div className="w-full max-w-md rounded-xl border border-border bg-card p-6 shadow-sm">
        <div className="mb-2 text-lg font-semibold text-foreground">导入当前小说到分析引擎</div>
        <p className="mb-4 text-sm text-muted-foreground leading-relaxed">
          小说章节尚未同步到 AI-Reader 分析库。点击下方按钮将书架中的章节内容自动桥接导入，
          无需重新上传文件；已分析过的章节会跳过，后续章节内容变化会在重新分析时自动更新。
        </p>

        {/* 作品用途选择（中文注释） */}
        <div className="mb-4 space-y-2">
          <div className="text-sm font-medium text-foreground">作品用途</div>
          {(["creative", "reference"] as Purpose[]).map((p) => (
            <label
              key={p}
              className={`flex cursor-pointer items-start gap-2 rounded-lg border p-3 text-sm transition ${
                purpose === p
                  ? "border-primary bg-primary/5"
                  : "border-border hover:border-muted-foreground/40"
              }`}
            >
              <input
                type="radio"
                name="purpose"
                checked={purpose === p}
                onChange={() => setPurpose(p)}
                className="mt-0.5 size-3.5"
              />
              <span>
                <span className="block font-medium">{PURPOSE_LABEL[p]}</span>
                <span className="block text-xs text-muted-foreground">{PURPOSE_DESC[p]}</span>
              </span>
            </label>
          ))}
        </div>

        {error && <p className="mb-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">{error}</p>}
        <button
          onClick={handleImport}
          disabled={importing}
          className="inline-flex w-full items-center justify-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition hover:bg-primary/90 disabled:opacity-60"
        >
          {importing && <Loader2 className="h-4 w-4 animate-spin" />}
          {importing ? "正在同步章节…" : "一键导入当前小说"}
        </button>
      </div>
    </div>
  )
}

/**
 * 创作中心核心工作台（AI-Reader 分析工具容器）
 *
 * 路由 /chapters/:novelId/tools/:tool，novelId 为 reader 库小说 id。
 * - 顶部：返回编辑器 + 小说标题（工具切换不在这页——入口只有活动栏「创作工具」侧视图）
 * - 首次进入未同步 → 创作数据桥接一键导入
 */
export default function ToolsLayout() {
  const { novelId = "", tool: rawTool = "" } = useParams<{ novelId: string; tool: string }>()
  const navigate = useNavigate()

  const readerNovelId = novelId.startsWith("bridge-") ? novelId : readerIdFor(novelId)
  const tool = TOOL_ALIASES[rawTool] ?? rawTool
  const toolDef = useMemo(() => TOOLS.find((t) => t.key === tool), [tool])

  const [meta, setMeta] = useState<Novel | null>(null)
  const [missing, setMissing] = useState(false)
  const [loading, setLoading] = useState(true)

  // 作品用途标签 + 分析状态（只报真值，不做门控）
  const [purpose, setPurpose] = useState<Purpose | null>(null)
  const [analysisStatus, setAnalysisStatus] = useState<
    "checking" | "none" | "running" | "paused" | "done" | "unknown"
  >("checking")

  const autoAnalyzeUpTo = useSettingsStore((s) => s.autoAnalyzeUpTo)

  const loadMeta = useCallback(() => {
    setLoading(true)
    setMissing(false)
    fetchNovel(readerNovelId)
      .then((n) => setMeta(n))
      .catch(() => {
        setMeta(null)
        setMissing(true)
      })
      .finally(() => setLoading(false))
  }, [readerNovelId])

  useEffect(() => {
    loadMeta()
  }, [loadMeta])

  // 分析状态真值：用途 + 最近任务/已有分析数据（读不到就明说未知，不谎报未分析）
  useEffect(() => {
    if (missing || !readerNovelId) return
    let cancelled = false
    setAnalysisStatus("checking")
    async function check() {
      try {
        const status = await getImportStatus(creativeIdFor(readerNovelId))
        if (cancelled) return
        if (status?.purpose) setPurpose(status.purpose)
        const { task, stats } = await getLatestAnalysisTask(readerNovelId)
        if (cancelled) return
        const hasData = (stats && (stats.entities > 0 || stats.relations > 0 || stats.events > 0)) ||
          task?.status === "completed" || task?.status === "completed_with_errors"
        setAnalysisStatus(
          task?.status === "running" ? "running"
            : task?.status === "paused" ? "paused"
              : hasData ? "done" : "none",
        )
      } catch {
        if (!cancelled) setAnalysisStatus("unknown")
      }
    }
    check()
    return () => { cancelled = true }
  }, [readerNovelId, missing])

  // 导入完成回调：creative 且总章数 ≤ 阈值 → 自动开始分析；reference 永不自动分析
  const handleImported = useCallback(
    async (importedPurpose: Purpose) => {
      setPurpose(importedPurpose)
      setMissing(false)
      setAnalysisStatus("none")
      loadMeta()
      if (importedPurpose !== "creative") return
      // V26.8: 云端自动分析开关真实化（此前为摆设）——
      // 关闭时仅本地模型（ollama/local）自动分析；当前默认模型为云端则跳过并提示
      const { autoAnalyzeCloud, currentModelId, models } = useSettingsStore.getState()
      const cur = models.find((m) => m.id === currentModelId)
      const isLocalModel = cur?.provider === "ollama" || cur?.provider === "local"
      if (!autoAnalyzeCloud && !isLocalModel) {
        // 云端自动分析已关闭且当前为云端模型：跳过自动分析（工具页手动入口不受影响）
        console.info("[reader-bridge] 云端自动分析已关闭且当前为云端模型，跳过自动分析")
        return
      }
      // 自动分析判定：重新拉取小说元信息获取总章数
      const n = await fetchNovel(readerNovelId).catch(() => null)
      if (n && n.total_chapters <= autoAnalyzeUpTo) {
        startAnalysis(readerNovelId, {}).catch((e) => {
          console.warn("[reader-bridge] 自动分析启动失败:", e)
        })
      }
    },
    [autoAnalyzeUpTo, readerNovelId, loadMeta],
  )

  const creativeId = creativeIdFor(novelId)
  const [searchParams] = useSearchParams()
  const mergedFrom = searchParams.get("from") || ""

  if (!novelId) return <Navigate to="/" replace />
  // 六个旧维度（人物关系/地图/时间线/百科/势力/冲突）已合并为大纲设定总览：
  // 旧链接重定向到真落点并带上来源，页面顶部明示合并，不再静默换页（批2D）
  if (TOOL_ALIASES[rawTool]) {
    return <Navigate to={`/chapters/${novelId}/tools/outline?from=${rawTool}`} replace />
  }

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-background text-foreground">
      {/* 顶部栏 */}
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-border bg-card px-3">
        <button
          onClick={() => navigate(`/chapters/${creativeId}`)}
          className="inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-sm text-muted-foreground transition hover:bg-muted hover:text-foreground"
          title="返回编辑器"
        >
          <ArrowLeft className="h-4 w-4" />
          <span className="hidden sm:inline">返回编辑器</span>
        </button>

        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="truncate text-sm font-semibold">{meta?.title ?? (loading ? "加载中…" : "未知小说")}</span>
            {purpose && (
              <span
                className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${
                  purpose === "reference"
                    ? "bg-muted text-muted-foreground"
                    : "bg-primary/10 text-primary"
                }`}
                title={PURPOSE_DESC[purpose]}
              >
                {PURPOSE_LABEL[purpose]}
              </span>
            )}
            {!missing && (
              <span
                className="rounded bg-muted px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground"
                title="阅读分析的真实状态：未分析时大纲总览照常可用，分析在「阅读分析」页启动"
              >
                {analysisStatus === "checking" ? "分析状态确认中…"
                  : analysisStatus === "running" ? "分析进行中"
                    : analysisStatus === "paused" ? "分析已暂停"
                      : analysisStatus === "done" ? "已分析"
                        : analysisStatus === "none" ? "尚未分析"
                          : "分析状态未知"}
              </span>
            )}
          </div>
        </div>

        <div className="flex-1" />

        {/* 这里原来是一条 8 个工具的横向切换条，与活动栏「创作工具」侧视图是同一批目的地，
            已删：工具切换的唯一入口在左侧侧视图（名字单一来源 reader/toolLabels.ts）。
            侧栏折叠时点活动栏的「创作工具」图标就会把列表带回来，不需要在页面里再养一份。 */}
      </header>

      {mergedFrom && LEGACY_TOOL_LABELS[mergedFrom] && (
        <div className="shrink-0 border-b border-border bg-muted/60 px-3 py-1.5 text-xs text-muted-foreground">
          「{LEGACY_TOOL_LABELS[mergedFrom]}」已合并到大纲设定总览，这一页就是合并后的落点。
        </div>
      )}

      {/* 内容区：未导入先引导导入（大纲总览不依赖分析库，照常打开） */}
      <div className="relative min-h-0 flex-1">
        {loading ? (
          <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            加载中…
          </div>
        ) : missing && tool !== "outline" ? (
          <ImportPanel readerNovelId={readerNovelId} onImported={handleImported} />
        ) : toolDef ? (
          <Suspense
            fallback={
              <div className="flex h-full items-center justify-center text-sm text-muted-foreground">加载中…</div>
            }
          >
            <toolDef.page />
          </Suspense>
        ) : (
          <Navigate to={`/chapters/${novelId}/tools/analysis`} replace />
        )}
      </div>
    </div>
  )
}
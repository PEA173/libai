import { useCallback, useEffect, useState } from "react"
import { useNavigate } from "react-router-dom"
import { fetchEntityProfile, fetchChapterContent } from "@/reader/api/client"
import type { EntityProfile, EntityType, PersonProfile, LocationProfile, ItemProfile, OrgProfile } from "@/reader/api/types"
import { useEntityCardStore } from "@/reader/stores/entityCardStore"
import { useReadingStore } from "@/reader/stores/readingStore"
import { novelPath } from "@/reader/lib/novelPaths"
import { Button } from "@/reader/components/ui/button"
import { PersonCard } from "./PersonCard"
import { LocationCard } from "./LocationCard"
import { ItemCard } from "./ItemCard"
import { OrgCard } from "./OrgCard"
import { AliasEditControls } from "./AliasEditControls"
import CollectInspirationModal from "@/reader/components/CollectInspirationModal"
import type { CollectDefaults } from "@/reader/components/CollectInspirationModal"

interface EntityCardDrawerProps {
  novelId: string
}

export function EntityCardDrawer({ novelId }: EntityCardDrawerProps) {
  const {
    open,
    loading,
    profile,
    error: cardError,
    breadcrumbs,
    conceptPopup,
    setProfile,
    setLoading,
    setError,
    navigateTo,
    goBack,
    close,
    closeConceptPopup,
    getCachedProfile,
    setCachedProfile,
    reloadNonce,
  } = useEntityCardStore()

  const navigate = useNavigate()
  const aliasMap = useReadingStore((s) => s.aliasMap)
  const currentCrumb = breadcrumbs[breadcrumbs.length - 1]

  // Fetch profile when breadcrumbs change (resolve alias to canonical name)
  useEffect(() => {
    if (!open || !currentCrumb) return
    let cancelled = false

    const resolvedName = aliasMap[currentCrumb.name] ?? currentCrumb.name
    // Check cache first
    const cached = getCachedProfile(currentCrumb.type, resolvedName)
    if (cached) {
      setProfile(cached)
      return
    }

    async function load() {
      try {
        const data = await fetchEntityProfile(
          novelId,
          resolvedName,
          currentCrumb.type,
        )
        if (!cancelled) {
          const p = data as unknown as EntityProfile
          setProfile(p)
          setCachedProfile(currentCrumb.type, resolvedName, p)
        }
      } catch {
        if (!cancelled) setError("加载失败，请重试")
      }
    }

    load()
    return () => {
      cancelled = true
    }
  }, [novelId, open, currentCrumb?.name, currentCrumb?.type, aliasMap, reloadNonce, setProfile, setLoading, setError, getCachedProfile, setCachedProfile])

  const handleEntityClick = useCallback(
    (name: string, type: string) => {
      if (type === "concept") {
        // Concepts don't have full profiles, skip for now
        return
      }
      navigateTo(name, type as EntityType)
    },
    [navigateTo],
  )

  const handleChapterClick = useCallback(
    (ch: number) => {
      close()
      navigate(`${novelPath(novelId, "read")}?chapter=${ch}`)
    },
    [close, navigate, novelId],
  )

  // ── 分析卡片收藏为灵感（B 入口：分析结果作为理解，原文证据来自真实章节） ──
  const [collectOpen, setCollectOpen] = useState(false)
  const [collectDefaults, setCollectDefaults] = useState<CollectDefaults>({ text: "" })
  const [collectLoading, setCollectLoading] = useState(false)

  /** 从 profile 提取分析结论摘要（作为灵感内容），原文证据从真实章节拉取 */
  const handleCollectFromProfile = useCallback(async () => {
    if (!profile) return
    const name = profile.name
    // 1. 找到该实体首次出现的章节（优先从 profile 各字段提取章节号）
    const firstChapter = pickFirstChapter(profile)
    // 2. 从真实章节正文中截取包含实体名的段落作为原始证据
    let rawText = ""
    let chapterId: string | undefined
    let startOffset: number | undefined
    let endOffset: number | undefined
    let contextBefore = ""
    let contextAfter = ""
    setCollectLoading(true)
    try {
      if (firstChapter) {
        const ch = await fetchChapterContent(novelId, firstChapter).catch(() => null)
        if (ch?.content) {
          const idx = ch.content.indexOf(name)
          if (idx >= 0) {
            const s = Math.max(0, idx - 60)
            const e = Math.min(ch.content.length, idx + name.length + 120)
            rawText = ch.content.slice(s, e)
            startOffset = s
            endOffset = e
            contextBefore = ch.content.slice(Math.max(0, idx - 200), idx)
            contextAfter = ch.content.slice(idx + name.length, Math.min(ch.content.length, idx + name.length + 200))
            chapterId = String(firstChapter)
          }
        }
      }
    } catch {
      /* 原文获取失败时退回分析摘要 */
    }
    if (!rawText) {
      // 退回：用分析产物作为证据（标注为 analysis_result）
      rawText = buildProfileSummary(profile)
      chapterId = firstChapter ? String(firstChapter) : undefined
    }
    setCollectLoading(false)
    setCollectDefaults({
      title: `分析卡片：${name}`,
      text: rawText,
      source_type: "analysis_result",
      source_work_id: novelId,
      chapter_id: chapterId,
      start_offset: startOffset,
      end_offset: endOffset,
      context_before: contextBefore,
      context_after: contextAfter,
    })
    setCollectOpen(true)
  }, [novelId, profile])

  // Close on Escape
  useEffect(() => {
    if (!open) return
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") close()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [open, close])

  if (!open) return null

  return (
    <>
      {/* Backdrop */}
      <div
        className="fixed inset-0 z-40 bg-black/20"
        onClick={close}
      />

      {/* Drawer */}
      <div className="fixed top-0 right-0 z-50 flex h-screen w-full flex-col border-l bg-background shadow-lg sm:w-[420px]">
        {/* Header with breadcrumbs */}
        <div className="flex items-center gap-2 border-b px-4 py-3">
          <div className="flex-1 overflow-hidden">
            <div className="flex items-center gap-1 text-sm">
              {breadcrumbs.map((crumb, i) => (
                <span key={i} className="flex items-center gap-1">
                  {i > 0 && <span className="text-muted-foreground">&gt;</span>}
                  {i < breadcrumbs.length - 1 ? (
                    <button
                      className="text-primary truncate hover:underline"
                      onClick={() => goBack(i)}
                    >
                      {crumb.name}
                    </button>
                  ) : (
                    <span className="truncate font-medium">{crumb.name}</span>
                  )}
                </span>
              ))}
            </div>
          </div>
          {!loading && !cardError && profile && (
            <AliasEditControls novelId={novelId} profile={profile} />
          )}
          <Button
            variant="outline"
            size="xs"
            onClick={() => void handleCollectFromProfile()}
            disabled={collectLoading}
            title="把该实体的设定与分析结果收藏为灵感（原文证据来自真实章节）"
          >
            {collectLoading ? "读取原文…" : "💡 收藏为灵感"}
          </Button>
          <Button variant="ghost" size="icon-xs" onClick={close}>
            <XIcon className="size-4" />
          </Button>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto px-4">
          {loading && (
            <div className="flex h-32 items-center justify-center">
              <p className="text-muted-foreground text-sm">Loading...</p>
            </div>
          )}

          {!loading && cardError && (
            <div className="flex h-32 flex-col items-center justify-center gap-2">
              <p className="text-sm text-destructive">{cardError}</p>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setError(null)
                  setLoading(true)
                }}
              >
                重试
              </Button>
            </div>
          )}

          {!loading && !cardError && profile && (
            <>
              {profile.type === "person" && (
                <PersonCard profile={profile} onEntityClick={handleEntityClick} onChapterClick={handleChapterClick} novelId={novelId} />
              )}
              {profile.type === "location" && (
                <LocationCard profile={profile} onEntityClick={handleEntityClick} onChapterClick={handleChapterClick} novelId={novelId} />
              )}
              {profile.type === "item" && (
                <ItemCard profile={profile} onEntityClick={handleEntityClick} onChapterClick={handleChapterClick} novelId={novelId} />
              )}
              {profile.type === "org" && (
                <OrgCard profile={profile} onEntityClick={handleEntityClick} onChapterClick={handleChapterClick} novelId={novelId} />
              )}

              {/* Cross-page navigation */}
              <div className="border-t py-3 flex flex-wrap gap-2">
                {profile.type === "location" && (
                  <>
                    <Button variant="outline" size="xs" onClick={() => { close(); navigate(novelPath(novelId, "map")) }}>
                      地图
                    </Button>
                    <Button variant="outline" size="xs" onClick={() => { close(); navigate(novelPath(novelId, "encyclopedia")) }}>
                      百科
                    </Button>
                  </>
                )}
                {profile.type === "person" && (
                  <>
                    <Button variant="outline" size="xs" onClick={() => { close(); navigate(novelPath(novelId, "timeline")) }}>
                      时间线
                    </Button>
                    <Button variant="outline" size="xs" onClick={() => { close(); navigate(novelPath(novelId, "graph")) }}>
                      关系图
                    </Button>
                    <Button variant="outline" size="xs" onClick={() => { close(); navigate(novelPath(novelId, "encyclopedia")) }}>
                      百科
                    </Button>
                  </>
                )}
                {profile.type === "org" && (
                  <>
                    <Button variant="outline" size="xs" onClick={() => { close(); navigate(novelPath(novelId, "factions")) }}>
                      组织
                    </Button>
                    <Button variant="outline" size="xs" onClick={() => { close(); navigate(novelPath(novelId, "encyclopedia")) }}>
                      百科
                    </Button>
                  </>
                )}
                {profile.type === "item" && (
                  <Button variant="outline" size="xs" onClick={() => { close(); navigate(novelPath(novelId, "encyclopedia")) }}>
                    百科
                  </Button>
                )}
              </div>
            </>
          )}
        </div>
      </div>

      {/* Concept Popup */}
      {conceptPopup && (
        <ConceptPopup
          data={conceptPopup}
          onClose={closeConceptPopup}
        />
      )}

      {/* 分析卡片收藏为灵感（B 入口） */}
      <CollectInspirationModal
        open={collectOpen}
        defaults={collectDefaults}
        onClose={() => setCollectOpen(false)}
      />
    </>
  )
}

/** 从实体画像中提取首次出现章节号 */
function pickFirstChapter(profile: EntityProfile): number | null {
  if (profile.type === "person") {
    const p = profile as PersonProfile
    const chapters = p.appearances.flatMap((a) => a.chapters ?? ((a as any).chapter != null ? [(a as any).chapter] : []))
    if (chapters.length) return Math.min(...chapters)
    if (p.experiences.length) return p.experiences[0].chapter
    const relChs = p.relations.flatMap((r) => r.stages.flatMap((s) => s.chapters ?? []))
    if (relChs.length) return Math.min(...relChs)
  }
  if (profile.type === "location") {
    const l = profile as LocationProfile
    const chs = l.descriptions.flatMap((d) => [d.chapter])
    if (chs.length) return Math.min(...chs)
  }
  if (profile.type === "item") {
    const it = profile as ItemProfile
    const chs = it.flow.map((f) => f.chapter)
    if (chs.length) return Math.min(...chs)
  }
  if (profile.type === "org") {
    const o = profile as OrgProfile
    const chs = o.member_events.map((e) => e.chapter)
    if (chs.length) return Math.min(...chs)
  }
  const anyP = profile as any
  if (anyP.first_chapter) return anyP.first_chapter
  return null
}

/** 分析产物摘要（原文不可用时的证据降级，标注 analysis_result） */
function buildProfileSummary(profile: EntityProfile): string {
  const parts: string[] = []
  if (profile.type === "person") {
    const p = profile as PersonProfile
    if (p.aliases.length) parts.push(`别名：${p.aliases.map((a) => a.name).join("、")}`)
    if (p.appearances.length) parts.push(`外貌：${p.appearances[p.appearances.length - 1].description}`)
    if (p.experiences.length) {
      const latest = [...p.experiences].reverse()[0]
      parts.push(`经历：${latest.summary}（第${latest.chapter}章）`)
    }
    if (p.relations.length) {
      const relDesc = p.relations.slice(0, 5).map((r) => {
        const latest = r.stages[r.stages.length - 1]
        return `${r.other_person}（${latest?.relation_type ?? "未知关系"}）`
      })
      parts.push(`关系：${relDesc.join("、")}`)
    }
  } else if (profile.type === "location") {
    const l = profile as LocationProfile
    if (l.descriptions.length) parts.push(`描述：${l.descriptions[l.descriptions.length - 1].description}`)
    if (l.visitors.length) parts.push(`登场人物：${l.visitors.slice(0, 5).map((v) => v.name).join("、")}`)
  } else if (profile.type === "item") {
    const it = profile as ItemProfile
    if (it.flow.length) {
      const f = it.flow[0]
      parts.push(`${f.action}${f.description ? `：${f.description}` : ""}（第${f.chapter}章）`)
    }
  } else if (profile.type === "org") {
    const o = profile as OrgProfile
    if (o.member_events.length) {
      const e = o.member_events[0]
      parts.push(`${e.member} ${e.role ?? ""} ${e.action}${e.description ? `：${e.description}` : ""}`)
    }
  }
  return parts.join("\n") || `${profile.name}（分析结果）`
}

function ConceptPopup({
  data,
  onClose,
}: {
  data: { name: string; definition: string; category: string; related: string[] }
  onClose: () => void
}) {
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center" onClick={onClose}>
      <div
        className="w-80 rounded-lg border bg-background p-4 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-2 flex items-center justify-between">
          <h4 className="font-bold">{data.name}</h4>
          <span className="text-muted-foreground rounded bg-muted px-1.5 py-0.5 text-[10px]">
            {data.category}
          </span>
        </div>
        <p className="mb-3 text-sm">{data.definition}</p>
        {data.related.length > 0 && (
          <div className="text-muted-foreground text-xs">
            <span>相关：</span>
            {data.related.join("、")}
          </div>
        )}
      </div>
    </div>
  )
}

function XIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
    >
      <path d="M18 6 6 18" />
      <path d="m6 6 12 12" />
    </svg>
  )
}

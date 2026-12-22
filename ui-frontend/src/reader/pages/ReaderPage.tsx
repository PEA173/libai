/**
 * 阅读页（AI-Reader-V2 真实「阅读导入作品」界面）
 *
 * - 章节列表 + 正文渲染（保留换行）
 * - 选中文字 → 收藏为灵感（入口 A）
 * - 章节实体高亮 → 点击实体收藏（人物/物品/设定）
 * - 上一章/下一章 + 阅读进度记忆（user-state）
 * - 支持 ?chapter=N 直达章节
 */
import { pinyinFilterOption } from '@/utils/pinyinSearch';
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { Button, Select, Spin, Tag, message } from "antd";
import { LeftOutlined, RightOutlined, BookOutlined } from "@ant-design/icons";
import {
  fetchChapters,
  fetchChapterContent,
  fetchChapterEntities,
  fetchUserState,
  saveUserState,
} from "@/reader/api/client";
import type { Chapter, ChapterContent, ChapterEntity } from "@/reader/api/types";
import CollectInspirationModal from "@/reader/components/CollectInspirationModal";
import type { CollectDefaults } from "@/reader/components/CollectInspirationModal";
import { creativeIdFor } from "@/reader/api/bridge";
import { DS_Z } from "@/design-system/tokens/layers";

/** 计算选中文本在正文中的字符偏移（码点级，与后端对齐） */
function computeOffsets(container: HTMLElement, sel: Selection): { start: number; end: number } | null {
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  const nodeOffsets = new Map<number, number>();
  let offset = 0;
  let node: Node | null;
  while ((node = walker.nextNode())) {
    nodeOffsets.set((node as Text).length, offset);
    offset += (node as Text).length;
  }
  let start = -1;
  let end = -1;
  // 从容器全文本累计（简化：直接按容器 textContent 与选中文本对齐）
  const full = container.textContent || "";
  const text = sel.toString();
  if (!text) return null;
  const idx = full.indexOf(text);
  if (idx < 0) return null;
  start = idx;
  end = idx + text.length;
  return { start, end };
}

/** 实体名转义为正则安全字面量 */
function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export default function ReaderPage() {
  const { novelId = "" } = useParams<{ novelId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();

  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [chapterNum, setChapterNum] = useState<number | null>(null);
  const [content, setContent] = useState<ChapterContent | null>(null);
  const [entities, setEntities] = useState<ChapterEntity[]>([]);
  const [loadingChapter, setLoadingChapter] = useState(false);

  // 收藏弹窗
  const [collectOpen, setCollectOpen] = useState(false);
  const [collectDefaults, setCollectDefaults] = useState<CollectDefaults>({ text: "" });
  // 选中收藏浮层
  const [selPos, setSelPos] = useState<{ x: number; y: number } | null>(null);
  const contentRef = useRef<HTMLDivElement>(null);

  // 章节列表加载
  useEffect(() => {
    if (!novelId) return;
    fetchChapters(novelId)
      .then((res) => {
        const list = Array.isArray(res.chapters) ? res.chapters : [];
        setChapters(list);
        // 优先 ?chapter=N 直达；否则读取上次阅读进度
        const qChapter = Number(searchParams.get("chapter"));
        if (qChapter > 0 && list.some((c) => c.chapter_num === qChapter)) {
          setChapterNum(qChapter);
          return;
        }
        fetchUserState(novelId)
          .then((state) => {
            const last = state?.last_chapter;
            const fallback = list.length > 0 ? list[0].chapter_num : null;
            setChapterNum(last && list.some((c) => c.chapter_num === last) ? last : fallback);
          })
          .catch(() => {
            setChapterNum(list.length > 0 ? list[0].chapter_num : null);
          });
      })
      .catch(() => {
        setChapters([]);
        message.error("加载章节列表失败");
      });
  }, [novelId]);

  // 章节正文 + 实体加载
  useEffect(() => {
    if (!novelId || chapterNum == null) return;
    let cancelled = false;
    setLoadingChapter(true);
    setSelPos(null);
    Promise.all([fetchChapterContent(novelId, chapterNum), fetchChapterEntities(novelId, chapterNum)])
      .then(([ch, ent]) => {
        if (cancelled) return;
        setContent(ch);
        setEntities(Array.isArray(ent.entities) ? ent.entities : []);
      })
      .catch(() => {
        if (!cancelled) {
          message.error(`第${chapterNum}章加载失败`);
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingChapter(false);
      });
    return () => {
      cancelled = true;
    };
  }, [novelId, chapterNum]);

  // 切换章节时保存阅读进度（防抖）
  useEffect(() => {
    if (!novelId || chapterNum == null) return;
    const timer = window.setTimeout(() => {
      saveUserState(novelId, { last_chapter: chapterNum }).catch(() => {
        /* 进度保存失败不影响阅读 */
      });
    }, 500);
    return () => window.clearTimeout(timer);
  }, [novelId, chapterNum]);

  // 正文渲染：转义 HTML + 实体高亮（点击实体收藏）
  const renderedHtml = useMemo(() => {
    if (!content?.content) return "";
    let html = content.content.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    const names = entities.map((e) => e.name).filter((n) => n && n.length >= 2);
    for (const name of names) {
      const re = new RegExp(escapeRegExp(name), "g");
      html = html.replace(re, (m) => `<mark class="reader-entity" data-name="${m.replace(/"/g, "&quot;")}">${m}</mark>`);
    }
    return html.replace(/\n/g, "<br/>");
  }, [content, entities]);

  /** 选中文字浮层：收藏入口 A */
  const handleMouseUp = useCallback(() => {
    const sel = window.getSelection();
    const text = sel?.toString()?.trim();
    const container = contentRef.current;
    if (!text || !sel || !container) {
      setSelPos(null);
      return;
    }
    if (!sel.rangeCount) return;
    const range = sel.getRangeAt(0);
    // 仅当选区在当前章节容器内才弹出
    if (!container.contains(range.commonAncestorContainer)) {
      setSelPos(null);
      return;
    }
    const rect = range.getBoundingClientRect();
    const offsets = computeOffsets(container, sel);
    setCollectDefaults({
      text: text.slice(0, 800),
      source_type: "reading",
      source_work_id: creativeIdFor(novelId),
      chapter_id: chapterNum != null ? String(chapterNum) : undefined,
      start_offset: offsets?.start,
      end_offset: offsets?.end,
    });
    setSelPos({
      x: Math.min(rect.left + rect.width / 2, window.innerWidth - 140),
      y: rect.top - 12,
    });
  }, [novelId, chapterNum]);

  /** 点击实体：收藏该实体（人物/物品/设定） */
  const handleEntityClick = useCallback(
    (name: string) => {
      if (!content?.content) return;
      // 定位包含实体的句子作为原文证据
      const full = content.content;
      const idx = full.indexOf(name);
      const start = Math.max(0, idx - 60);
      const end = Math.min(full.length, idx + name.length + 60);
      const raw = full.slice(start, end);
      setCollectDefaults({
        title: `设定灵感：${name}`,
        text: raw.trim(),
        source_type: "reading",
        source_work_id: creativeIdFor(novelId),
        chapter_id: chapterNum != null ? String(chapterNum) : undefined,
        start_offset: start,
        end_offset: end,
        context_before: full.slice(Math.max(0, idx - 120), idx),
        context_after: full.slice(idx + name.length, Math.min(full.length, idx + name.length + 120)),
      });
      setCollectOpen(true);
    },
    [content, novelId, chapterNum],
  );

  // 点击实体 mark（事件委托）
  useEffect(() => {
    const container = contentRef.current;
    if (!container) return;
    const onClick = (e: MouseEvent) => {
      const target = (e.target as HTMLElement).closest?.(".reader-entity");
      if (target) {
        e.preventDefault();
        e.stopPropagation();
        handleEntityClick((target as HTMLElement).dataset.name || "");
      }
    };
    container.addEventListener("click", onClick);
    return () => container.removeEventListener("click", onClick);
  }, [content, handleEntityClick]);

  const gotoChapter = (num: number) => {
    setChapterNum(num);
    setSearchParams(num != null ? { chapter: String(num) } : {});
    contentRef.current?.scrollTo?.({ top: 0 });
  };

  const total = chapters.length;
  const currentIndex = chapters.findIndex((c) => c.chapter_num === chapterNum);

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* 章节控制条 */}
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-border bg-card px-3">
        <Button
          size="small"
          icon={<LeftOutlined />}
          disabled={currentIndex <= 0}
          onClick={() => currentIndex > 0 && gotoChapter(chapters[currentIndex - 1].chapter_num)}
          title="上一章"
        />
        <Select
          size="small"
          style={{ width: 220 }}
          showSearch
          value={chapterNum}
          onChange={(v) => gotoChapter(v)}
          options={chapters.map((c) => ({
            value: c.chapter_num,
            label: `第${c.chapter_num}章 ${c.title || ""}`,
          }))}
          filterOption={pinyinFilterOption}
          placeholder="选择章节"
        />
        <Button
          size="small"
          icon={<RightOutlined />}
          disabled={currentIndex < 0 || currentIndex >= total - 1}
          onClick={() => currentIndex >= 0 && currentIndex < total - 1 && gotoChapter(chapters[currentIndex + 1].chapter_num)}
          title="下一章"
        />
        <div className="ml-1 flex-1" />
        <span className="text-xs text-muted-foreground">
          {chapterNum != null ? `第${chapterNum}章` : ""} · {total} 章
        </span>
        <Tag color="blue" style={{ marginRight: 0 }} icon={<BookOutlined />}>
          阅读模式
        </Tag>
        <span className="ml-1 text-xs text-muted-foreground hidden md:inline">
          选中文字或点击高亮实体可收藏为灵感
        </span>
      </div>

      {/* 正文区 */}
      <div className="relative min-h-0 flex-1 overflow-y-auto bg-background" ref={contentRef} onMouseUp={handleMouseUp}>
        {loadingChapter ? (
          <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
            <Spin size="small" /> 加载章节…
          </div>
        ) : content ? (
          <div className="mx-auto max-w-3xl px-6 py-8">
            <h1 className="mb-1 text-xl font-semibold">{content.title || `第${content.chapter_num}章`}</h1>
            {content.volume_title && <div className="mb-3 text-xs text-muted-foreground">{content.volume_title}</div>}
            <div
              className="text-[15px] leading-[1.9] text-foreground"
              style={{ whiteSpace: "normal", wordBreak: "break-word" }}
              dangerouslySetInnerHTML={{ __html: renderedHtml }}
            />
            <style>{`.reader-entity{background:var(--ds-brand-50);color:var(--ds-brand-600);border-radius:3px;padding:0 2px;cursor:pointer} .reader-entity:hover{background:var(--ds-brand-100)}`}</style>
          </div>
        ) : (
          <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
            {chapters.length === 0 ? "暂无章节，请先导入作品" : "选择章节开始阅读"}
          </div>
        )}

        {/* 选中收藏浮层 */}
        {selPos && (
          <div
            style={{
              position: "absolute",
              left: selPos.x,
              top: selPos.y,
              transform: "translate(-50%, -100%)",
              zIndex: DS_Z.panel,
            }}
          >
            <Button
              type="primary"
              size="small"
              icon={<BookOutlined />}
              onClick={() => {
                setCollectOpen(true);
                setSelPos(null);
              }}
            >
              收藏为灵感
            </Button>
          </div>
        )}
      </div>

      {/* 统一收藏弹窗 */}
      <CollectInspirationModal
        open={collectOpen}
        defaults={collectDefaults}
        onClose={() => setCollectOpen(false)}
      />
    </div>
  );
}

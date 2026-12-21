# -*- coding: utf-8 -*-
"""连写多章自动驾驶 + 多书并行 + 任务落库断点 + 真 AI 摘要/追踪。

相对旧版的三处硬升级（对齐竞品 v6.86/6.88/6.91/6.112/6.113）：
1. **任务落库**：任务与进度写 ``batch_write_tasks``，进程重启后仍可看到并「继续连写」；
   进程被杀时残留的 running 任务在下次列表时自动标为 interrupted。
2. **失败重试**：单章 LLM 调用最多 4 次，429 限流 12/25/45s 退避、网络 4/10/20s 退避，
   不再一章失败就把整场连写打成 failed。
3. **真 AI 摘要/追踪**：每章写完调一次低温摘要，产出「摘要 + 人物状态 + 新设定 +
   新/已回收伏笔 + 硬事实」写入 ``batch_write_memory`` 并注入下一章；
   摘要失败自动降级为字符串记忆（不断档）。

边界：只读写 chapters / batch_write_tasks / batch_write_memory，不碰其他业务表。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.services.prose_quality_gate import (
    instruction_missing_clauses,
    validate_prose,
)

logger = logging.getLogger(__name__)

MAX_PARALLEL_BOOKS = 4
MAX_RETRIES = 4
TASK_TABLE = "batch_write_tasks"
MEMORY_TABLE = "batch_write_memory"

# 模型把“前情梳理/构思/分析/字数统计”写进正文时的识别标记
_META_LINE_RE = re.compile(
    r"^(?:前情梳理|前情提要|前情回顾|让我|我需要|我来|分析|思考|构思|设计|好的[，,]|"
    r"根据|上章结尾|本章需要|第\s*\d+\s*章需要|以下是|总结|字数|输出)"
)
_TITLE_LINE_RE = re.compile(r"^第\s*\d+\s*章(?:\s|：|:|　|$)")


class BatchWriterService:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._runners: Dict[str, asyncio.Task] = {}

    # ───────────────────────── 持久化 ─────────────────────────

    async def _db(self):
        from app.core.database import get_standalone_db

        return await get_standalone_db("app")

    async def _ensure_schema(self, db) -> None:
        await db.execute(
            f"""CREATE TABLE IF NOT EXISTS {TASK_TABLE} (
                task_id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                novel_title TEXT,
                status TEXT,
                payload TEXT NOT NULL,
                created_at TEXT,
                updated_at TEXT
            )"""
        )
        await db.execute(
            f"""CREATE TABLE IF NOT EXISTS {MEMORY_TABLE} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT,
                novel_id TEXT,
                chapter_no INTEGER,
                payload TEXT NOT NULL,
                created_at TEXT
            )"""
        )

    async def _persist(self, state: Dict[str, Any]) -> None:
        db = await self._db()
        try:
            await self._ensure_schema(db)
            now = datetime.now().isoformat()
            state["updated_at"] = now
            state["logs"] = list(state.get("logs") or [])[-60:]
            state["memories"] = list(state.get("memories") or [])[-60:]
            await db.execute(
                f"INSERT OR REPLACE INTO {TASK_TABLE} "
                "(task_id, novel_id, novel_title, status, payload, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    state["task_id"],
                    state["novel_id"],
                    state.get("novel_title") or "",
                    state.get("status") or "running",
                    json.dumps(state, ensure_ascii=False),
                    state.get("created_at") or now,
                    now,
                ),
            )
            await db.commit()
        except Exception as exc:
            logger.warning("[BatchWriter] 任务落库失败 task=%s: %s", state.get("task_id"), exc)
        finally:
            await db.close()

    async def _load_state(self, task_id: str) -> Optional[Dict[str, Any]]:
        db = await self._db()
        try:
            await self._ensure_schema(db)
            cur = await db.execute(
                f"SELECT payload FROM {TASK_TABLE} WHERE task_id = ? LIMIT 1", (task_id,)
            )
            row = await cur.fetchone()
            return json.loads(row[0] or "{}") if row else None
        finally:
            await db.close()

    async def _persist_memory(self, state: Dict[str, Any], memory: Dict[str, Any]) -> None:
        db = await self._db()
        try:
            await self._ensure_schema(db)
            await db.execute(
                f"INSERT INTO {MEMORY_TABLE} (task_id, novel_id, chapter_no, payload, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    state["task_id"], state["novel_id"], int(memory.get("chapter_no") or 0),
                    json.dumps(memory, ensure_ascii=False), datetime.now().isoformat(),
                ),
            )
            await db.commit()
        except Exception as exc:
            logger.warning("[BatchWriter] 记忆落库失败 task=%s: %s", state.get("task_id"), exc)
        finally:
            await db.close()

    async def list_memory(self, novel_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        db = await self._db()
        try:
            await self._ensure_schema(db)
            cur = await db.execute(
                f"SELECT chapter_no, payload, created_at FROM {MEMORY_TABLE} "
                "WHERE novel_id = ? ORDER BY chapter_no ASC, id ASC LIMIT ?",
                (str(novel_id), max(1, min(200, int(limit)))),
            )
            rows = await cur.fetchall()
        finally:
            await db.close()
        out: List[Dict[str, Any]] = []
        for row in rows:
            try:
                item = json.loads(row[1] or "{}")
            except Exception:
                continue
            item["chapter_no"] = int(row[0] or item.get("chapter_no") or 0)
            item["created_at"] = row[2] or ""
            out.append(item)
        return out

    # ───────────────────────── 查询 / 暂停 / 恢复 ─────────────────────────

    @staticmethod
    def _public_view(t: Dict[str, Any]) -> Dict[str, Any]:
        memories = list(t.get("memories") or [])
        return {
            "task_id": t["task_id"],
            "novel_id": t["novel_id"],
            "novel_title": t.get("novel_title", ""),
            "status": t["status"],
            "total_chapters": t["total_chapters"],
            "completed_chapters": t["completed_chapters"],
            "written_chapters": t.get(
                "written_chapters",
                int(t.get("completed_chapters") or 0) + len(t.get("degraded_chapters") or []),
            ),
            "degraded_chapters": list(t.get("degraded_chapters") or []),
            "degraded_count": len(t.get("degraded_chapters") or []),
            "quality_issues": [
                {"chapter_no": d.get("chapter_no"), "issues": d.get("issues") or []}
                for d in (t.get("degraded_chapters") or [])
            ],
            "degraded_reason": t.get("degraded_reason"),
            "target_words": t.get("target_words"),
            "skipped_chapters": t.get("skipped_chapters", 0),
            "current_chapter_no": t.get("current_chapter_no"),
            "current_model_tier": t.get("current_model_tier", ""),
            "flagship_first3": t.get("flagship_first3", True),
            "skip_written_over_500": t.get("skip_written_over_500", False),
            "created_chapter_ids": list(t.get("created_chapter_ids", [])),
            "logs": list(t.get("logs", []))[-20:],
            "error": t.get("error"),
            "memory_count": len(memories),
            "memories": memories[-6:],
            "last_summary": str((memories[-1] or {}).get("summary") or "") if memories else "",
            "can_resume": t.get("status") in ("interrupted", "paused", "failed"),
            "created_at": t["created_at"],
            "updated_at": t["updated_at"],
        }

    async def _reconcile_interrupted(self) -> None:
        """进程重启后，库里仍是 running/pausing 但没有活 runner 的任务标记为 interrupted。"""
        db = await self._db()
        try:
            await self._ensure_schema(db)
            cur = await db.execute(
                f"SELECT payload FROM {TASK_TABLE} WHERE status IN ('running','pausing','cancelling')"
            )
            rows = await cur.fetchall()
        finally:
            await db.close()
        for row in rows:
            try:
                state = json.loads(row[0] or "{}")
            except Exception:
                continue
            task_id = state.get("task_id")
            if not task_id or task_id in self._runners:
                continue
            if state.get("status") == "cancelling" or state.get("cancel_requested"):
                state["status"] = "cancelled"
                state["cancel_requested"] = False
                state["pause_requested"] = False
                state["logs"] = list(state.get("logs") or []) + [
                    f"[{datetime.now().strftime('%H:%M:%S')}] 进程重启，取消请求已生效"
                ]
                await self._persist(state)
                continue
            state["status"] = "interrupted"
            state["pause_requested"] = False
            state["logs"] = list(state.get("logs") or []) + [
                f"[{datetime.now().strftime('%H:%M:%S')}] 进程重启，任务已标记为可继续"
            ]
            await self._persist(state)

    async def list_tasks(self, novel_id: Optional[str] = None) -> List[Dict[str, Any]]:
        await self._reconcile_interrupted()
        db = await self._db()
        try:
            await self._ensure_schema(db)
            if novel_id:
                cur = await db.execute(
                    f"SELECT payload FROM {TASK_TABLE} WHERE novel_id = ? "
                    "ORDER BY updated_at DESC LIMIT 30",
                    (str(novel_id),),
                )
            else:
                cur = await db.execute(
                    f"SELECT payload FROM {TASK_TABLE} ORDER BY updated_at DESC LIMIT 30"
                )
            rows = await cur.fetchall()
        finally:
            await db.close()
        out: List[Dict[str, Any]] = []
        for row in rows:
            try:
                state = json.loads(row[0] or "{}")
            except Exception:
                continue
            self._tasks[state["task_id"]] = state
            out.append(self._public_view(state))
        return out

    async def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        state = self._tasks.get(task_id) or await self._load_state(task_id)
        if not state:
            return None
        self._tasks[task_id] = state
        return self._public_view(state)

    async def pause_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        state = self._tasks.get(task_id) or await self._load_state(task_id)
        if not state:
            return None
        state["pause_requested"] = True
        if state.get("status") == "running":
            state["status"] = "pausing"
        state["updated_at"] = datetime.now().isoformat()
        await self._persist(state)
        self._tasks[task_id] = state
        return self._public_view(state)

    async def cancel_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        """取消连写：运行中在当前章写完后停（不丢已写章节），
        未运行（暂停/中断/失败）立即置 cancelled；已完成/已取消原样返回。
        取消后不可 resume（要继续请新建任务）。"""
        state = self._tasks.get(task_id) or await self._load_state(task_id)
        if not state:
            return None
        status = str(state.get("status") or "")
        if status in ("completed", "cancelled", "degraded"):
            return self._public_view(state)
        state["cancel_requested"] = True
        state["pause_requested"] = False
        if status == "running":
            state["status"] = "cancelling"
            state["logs"] = list(state.get("logs") or []) + [
                f"[{datetime.now().strftime('%H:%M:%S')}] 已请求取消，当前章写完后停止"
            ]
        else:
            state["status"] = "cancelled"
            state["logs"] = list(state.get("logs") or []) + [
                f"[{datetime.now().strftime('%H:%M:%S')}] 任务已取消（已写章节保留）"
            ]
        state["updated_at"] = datetime.now().isoformat()
        await self._persist(state)
        self._tasks[task_id] = state
        return self._public_view(state)

    async def resume_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        state = self._tasks.get(task_id) or await self._load_state(task_id)
        if not state:
            return None
        runner = self._runners.get(task_id)
        if runner and not runner.done():
            return self._public_view(state)
        if state.get("status") in ("completed", "cancelled", "cancelling", "degraded"):
            return self._public_view(state)
        state["status"] = "running"
        state["pause_requested"] = False
        state["cancel_requested"] = False
        state["error"] = None
        state["logs"] = list(state.get("logs") or []) + [
            f"[{datetime.now().strftime('%H:%M:%S')}] 从断点继续连写（已完成 {state.get('completed_chapters', 0)} 章）"
        ]
        await self._persist(state)
        self._tasks[task_id] = state
        self._launch(task_id, state)
        return self._public_view(state)

    # ───────────────────────── 启动 ─────────────────────────

    def _launch(self, task_id: str, state: Dict[str, Any]) -> None:
        async def _runner() -> None:
            try:
                await self._run_loop(state)
            finally:
                self._runners.pop(task_id, None)

        self._runners[task_id] = asyncio.create_task(_runner())

    def start_batch_write(
        self,
        *,
        novel_id: str,
        novel_title: str = "",
        chapter_count: int = 3,
        target_words: int = 2200,
        flagship_first3: bool = True,
        flagship_model: Optional[str] = None,
        fast_model: Optional[str] = None,
        skip_written_over_500: bool = False,
        instruction: str = "",
        strategy: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        task_id = f"bw_{uuid.uuid4().hex[:10]}"
        now = datetime.now().isoformat()
        state: Dict[str, Any] = {
            "task_id": task_id,
            "novel_id": str(novel_id),
            "novel_title": novel_title or str(novel_id),
            "status": "running",
            "total_chapters": max(1, min(50, int(chapter_count))),
            "completed_chapters": 0,
            "written_chapters": 0,
            "degraded_chapters": [],
            "degraded_reason": None,
            "skipped_chapters": 0,
            "current_chapter_no": None,
            "current_model_tier": "",
            "target_words": max(500, min(8000, int(target_words))),
            "flagship_first3": bool(flagship_first3),
            "flagship_model": flagship_model,
            "fast_model": fast_model,
            "skip_written_over_500": bool(skip_written_over_500),
            "instruction": (instruction or "").strip(),
            "strategy": strategy or {},
            "pause_requested": False,
            "created_chapter_ids": [],
            "memory_summaries": [],
            "memories": [],
            "logs": [f"[{datetime.now().strftime('%H:%M:%S')}] 已启动连写任务（目标 {chapter_count} 章）"],
            "error": None,
            "created_at": now,
            "updated_at": now,
        }
        self._tasks[task_id] = state
        self._launch(task_id, state)
        return self._public_view(state)

    async def start_batch_write_async(self, **kwargs: Any) -> Dict[str, Any]:
        """启动并先落库再返回，避免“刚启动就查列表查不到”。"""
        view = self.start_batch_write(**kwargs)
        state = self._tasks.get(view["task_id"])
        if state:
            await self._persist(state)
            return self._public_view(state)
        return view

    async def start_multi_book_batch_write_async(
        self, books: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        out = self.start_multi_book_batch_write(books)
        for view in out:
            state = self._tasks.get(view["task_id"])
            if state:
                await self._persist(state)
        return [self._public_view(self._tasks[v["task_id"]]) for v in out if v["task_id"] in self._tasks]

    def start_multi_book_batch_write(self, books: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not books:
            raise ValueError("请至少选择 1 本作品")
        if len(books) > MAX_PARALLEL_BOOKS:
            raise ValueError(f"单次最多支持 {MAX_PARALLEL_BOOKS} 本作品隔离并行写作")
        started: List[Dict[str, Any]] = []
        seen_ids = set()
        for item in books:
            nid = str(item.get("novel_id") or "").strip()
            if not nid or nid in seen_ids:
                continue
            seen_ids.add(nid)
            started.append(self.start_batch_write(
                novel_id=nid,
                novel_title=str(item.get("novel_title") or nid),
                chapter_count=int(item.get("chapter_count") or 3),
                target_words=int(item.get("target_words") or 2200),
                flagship_first3=bool(item.get("flagship_first3", True)),
                skip_written_over_500=bool(item.get("skip_written_over_500", True)),
                instruction=str(item.get("instruction") or ""),
            ))
        return started

    # ───────────────────────── 主循环 ─────────────────────────

    @staticmethod
    def _backoff_seconds(exc: Exception, attempt: int) -> float:
        text = str(exc or "").lower()
        rate_limited = any(k in text for k in ("429", "rate limit", "rate_limit", "限流", "too many requests"))
        table = [12, 25, 45] if rate_limited else [4, 10, 20]
        return float(table[min(max(0, attempt - 1), len(table) - 1)])

    @staticmethod
    def _model_kwargs(model_id: Optional[str]) -> Dict[str, Any]:
        if not model_id:
            return {}
        from app.services.batch_summary_service import resolve_model_spec

        spec = resolve_model_spec(model_id)
        if spec:
            return {
                "model": spec["model_id"],
                "provider": spec["provider"],
                "base_url": spec["base_url"],
                "api_key": spec["api_key"],
            }
        return {"model": str(model_id)}

    async def _generate_with_retry(
        self,
        state: Dict[str, Any],
        messages: List[Dict[str, str]],
        chapter_no: int,
        model_id: Optional[str],
    ) -> str:
        from app.core.llm_helper import call_llm

        kwargs: Dict[str, Any] = {
            "messages": messages,
            "temperature": 0.78,
            "max_tokens": min(8192, max(1600, int(state["target_words"] * 2))),
            "timeout_seconds": 300,
        }
        kwargs.update(self._model_kwargs(model_id))
        last_err: Optional[Exception] = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                out = await call_llm(**kwargs)
                text = (out or "").strip() if isinstance(out, str) else ""
                if text:
                    return text
                raise ValueError("模型未返回正文")
            except Exception as exc:
                last_err = exc
                if attempt >= MAX_RETRIES:
                    break
                wait = self._backoff_seconds(exc, attempt)
                state["logs"].append(
                    f"[{datetime.now().strftime('%H:%M:%S')}] 第 {chapter_no} 章第 {attempt} 次失败，"
                    f"{wait:.0f}s 后重试：{str(exc)[:80]}"
                )
                await self._persist(state)
                await asyncio.sleep(wait)
        state["logs"].append(
            f"[{datetime.now().strftime('%H:%M:%S')}] 第 {chapter_no} 章重试 {MAX_RETRIES} 次仍失败："
            f"{str(last_err)[:120]}"
        )
        return ""

    async def _chapter_num_col(self, db) -> str:
        cur = await db.execute("PRAGMA table_info(chapters)")
        cols = {row[1] for row in await cur.fetchall()}
        return "chapter_num" if "chapter_num" in cols else "chapter_number"

    async def _next_chapter_no(self, novel_id: str) -> int:
        db = await self._db()
        try:
            num_col = await self._chapter_num_col(db)
            cur = await db.execute(
                f"SELECT COALESCE(MAX({num_col}), 0) + 1 FROM chapters WHERE novel_id = ?",
                (novel_id,),
            )
            row = await cur.fetchone()
            return int(row[0] or 1)
        finally:
            await db.close()

    async def _insert_chapter(
        self, novel_id: str, chapter_no: int, title: str, content: str
    ) -> str:
        db = await self._db()
        try:
            num_col = await self._chapter_num_col(db)
            cur = await db.execute("PRAGMA table_info(chapters)")
            valid_cols = {row[1] for row in await cur.fetchall()}
            ch_id = f"{novel_id}_bw_{uuid.uuid4().hex[:8]}"
            now_iso = datetime.now().isoformat()
            payload = {
                "id": ch_id,
                "novel_id": novel_id,
                "title": title,
                "content": content,
                "chapter_num": chapter_no,
                "chapter_number": chapter_no,
                "word_count": len(content),
                "status": "draft",
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            cols = [k for k in payload if k in valid_cols]
            await db.execute(
                f"INSERT INTO chapters ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                tuple(payload[k] for k in cols),
            )
            await db.commit()
            return ch_id
        finally:
            await db.close()

    @staticmethod
    def _clean_chapter_output(text: str, chapter_no: int) -> Dict[str, Any]:
        """剥掉模型混进正文的“前情梳理/构思/分析”，并取可信章节标题。"""
        raw = str(text or "").strip()
        if not raw:
            return {"ok": False, "title": "", "content": ""}
        lines = raw.splitlines()
        title_i = None
        title = ""
        for i, ln in enumerate(lines):
            s = ln.strip().lstrip("#").strip()
            if not s:
                continue
            if _TITLE_LINE_RE.match(s) and len(s) <= 48 and not _META_LINE_RE.match(s):
                title_i, title = i, s
                break
        body_lines = lines[title_i + 1:] if title_i is not None else lines
        start = 0
        for idx, ln in enumerate(body_lines):
            s = ln.strip()
            if not s:
                continue
            if _META_LINE_RE.match(s) or re.match(r"^(?:[-*•#]|\d+[.、])", s):
                start = idx + 1
                continue
            if s.endswith(("：", ":")):
                start = idx + 1
                continue
            if len(s) < 12:
                continue
            start = idx
            break
        body = "\n".join(body_lines[start:]).strip()
        for _ in range(3):
            paras = body.split("\n\n", 1)
            if len(paras) == 2 and _META_LINE_RE.match(paras[0].strip()):
                body = paras[1].strip()
            else:
                break
        if len(body) < 200:
            return {"ok": False, "title": title, "content": body}
        return {"ok": True, "title": title or f"第{chapter_no}章", "content": body}

    async def _run_loop(self, state: Dict[str, Any]) -> None:
        from app.core.generation_strategy import normalize_generation_strategy, strategy_prompt_blocks
        from app.services import batch_summary_service

        novel_id = state["novel_id"]
        norm_strategy = normalize_generation_strategy(state.get("strategy"))
        strategy_blocks = strategy_prompt_blocks(norm_strategy)

        try:
            db = await self._db()
            try:
                cur = await db.execute(
                    "SELECT title, genre, description FROM novels WHERE id = ? LIMIT 1",
                    (novel_id,),
                )
                n_row = await cur.fetchone()
                if not n_row:
                    raise ValueError(f"作品不存在: {novel_id}")
                novel_title = n_row[0] or state["novel_title"]
                novel_genre = n_row[1] or "网文"
                novel_desc = n_row[2] or ""
                state["novel_title"] = novel_title
                ch_cur = await db.execute(
                    "SELECT id, title, content FROM chapters WHERE novel_id = ?",
                    (novel_id,),
                )
                existing_chapters = await ch_cur.fetchall()
                c_cur = await db.execute(
                    "SELECT name, description FROM characters WHERE novel_id = ? LIMIT 12",
                    (novel_id,),
                )
                chars = await c_cur.fetchall()
                o_cur = await db.execute(
                    "SELECT title, content FROM outlines WHERE novel_id = ? ORDER BY id ASC LIMIT 12",
                    (novel_id,),
                )
                outlines = await o_cur.fetchall()
            finally:
                await db.close()

            prev_tail = ""
            if existing_chapters:
                prev_tail = str(existing_chapters[-1][2] or "").strip()[-700:]
            chars_text = "\n".join(f"- {r[0]}：{str(r[1] or '')[:80]}" for r in chars if r[0])
            outline_text = "\n".join(f"- {r[0]}：{str(r[1] or '')[:140]}" for r in outlines if r[0])

            # 旧任务无 written/degraded 字段：按已完成数回填，降级章不计完成
            state.setdefault("degraded_chapters", [])
            if not state.get("written_chapters"):
                state["written_chapters"] = int(state.get("completed_chapters") or 0) + len(state["degraded_chapters"])
            written_texts: List[str] = []
            await self._persist(state)
            while int(state["written_chapters"]) < int(state["total_chapters"]):
                if state.get("cancel_requested"):
                    state["status"] = "cancelled"
                    state["logs"].append(
                        f"[{datetime.now().strftime('%H:%M:%S')}] 已取消连写（已写章节保留）"
                    )
                    await self._persist(state)
                    return
                if state.get("pause_requested"):
                    state["status"] = "paused"
                    state["logs"].append(
                        f"[{datetime.now().strftime('%H:%M:%S')}] 已在开始下一章前安全暂停"
                    )
                    await self._persist(state)
                    return

                ch_no = await self._next_chapter_no(novel_id)
                state["current_chapter_no"] = ch_no
                use_flagship = bool(state["flagship_first3"]) and ch_no <= 3
                model_override = state["flagship_model"] if use_flagship else state["fast_model"]
                state["current_model_tier"] = "旗舰模型(黄金前三章)" if use_flagship else "常规/快模型"
                state["logs"].append(
                    f"[{datetime.now().strftime('%H:%M:%S')}] 开始撰写第 {ch_no} 章"
                    f"（{state['current_model_tier']}）"
                )
                await self._persist(state)

                memory_block = batch_summary_service.format_memory_block(
                    list(state.get("memories") or [])
                )
                sys_parts = [
                    f"你是资深中文网文作家，正在连续撰写《{novel_title}》（题材：{novel_genre}）。",
                    f"每章目标约 {state['target_words']} 字，直接输出简体中文正文。",
                    "输出纪律（最高优先级）：第一行必须是「第N章 标题」，第二行直接进入小说正文；"
                    "严禁输出前情梳理、前情提要、构思、分析、规划、字数统计、自检或任何说明。你不是在做方案，是在写正文。",
                    "必须与前文摘要、人物当前状态、未回收伏笔保持一致；本章要推进至少一条伏笔或制造新的明确悬念。",
                ]
                if strategy_blocks:
                    sys_parts.extend(strategy_blocks)

                user_prompt = (
                    f"【作品简介】\n{novel_desc[:300] or '（无）'}\n\n"
                    f"【主要人物】\n{chars_text or '（按剧情自然推进）'}\n\n"
                    f"【全书大纲参考】\n{outline_text or '（按上章自然推进）'}\n\n"
                    f"【前情滚动记忆】\n{memory_block or '（开篇阶段）'}\n\n"
                    f"【上章结尾衔接】\n{prev_tail or '（本书开篇）'}\n\n"
                    f"【作者附加指令】\n{state['instruction'] or '保持节奏紧凑、冲突鲜明、章末留钩子'}\n\n"
                    f"请撰写第 {ch_no} 章正文（第一行输出章节标题，例如：第{ch_no}章 xxx，随后空一行输出正文）："
                )
                messages = [
                    {"role": "system", "content": "\n\n".join(sys_parts)},
                    {"role": "user", "content": user_prompt},
                ]
                parsed: Optional[Dict[str, Any]] = None
                check: Optional[Dict[str, Any]] = None
                generated = ""
                # 指令兑现逐章硬查只适用于单章任务/首章；多章任务在收尾
                # 按全部已写章节聚合查（指令可能跨章兑现），见循环后。
                enforce_instruction = (
                    state.get("instruction") or ""
                ) if (int(state["total_chapters"]) == 1 or int(state["written_chapters"]) == 0) else ""
                for gen_try in range(3):
                    generated = await self._generate_with_retry(
                        state, messages, ch_no, model_override
                    )
                    if not generated:
                        break
                    parsed = self._clean_chapter_output(generated, ch_no)
                    if not parsed["ok"]:
                        check = None
                        reasons = "输出含前情梳理/构思或正文过短"
                    else:
                        # 承诺-兑现账（线C）：指令含爽点/兑现承诺时逐章对账，
                        # 压力免费化解/兑现不在主角身上降级（不计完成）
                        _promise = enforce_instruction if any(
                            k in enforce_instruction
                            for k in ("爽点", "兑现", "打脸", "清算", "赔偿")) else ""
                        check = validate_prose(
                            parsed["content"],
                            int(state["target_words"]),
                            min_ratio=0.7,
                            max_ratio=1.5,
                            instruction=enforce_instruction,
                            payoff_promise=_promise,
                            protagonist=str(chars[0][0]) if chars and chars[0][0] else "",
                        )
                        if not check["issues"]:
                            break
                        reasons = "；".join(i["message"] for i in check["issues"])
                    if gen_try == 2:
                        break
                    state["logs"].append(
                        f"[{datetime.now().strftime('%H:%M:%S')}] 第 {ch_no} 章质检未过"
                        f"（{reasons}），已丢弃并重写（{gen_try + 1}/3）"
                    )
                    await self._persist(state)
                    messages = messages + [{
                        "role": "system",
                        "content": (
                            f"上一次输出质检未过：{reasons}。整段作废重写本章："
                            "第一行只写「第N章 标题」，第二行直接进入小说正文，"
                            "禁止任何规划、说明、字数统计或自检；"
                            f"正文净字数须落在 {int(state['target_words'] * 0.8)}~{int(state['target_words'] * 1.25)} 字，"
                            "结尾必须是完整句，作者指令的剧情事件必须在正文里真正发生（只写进标题不算）；"
                            "承诺的爽点须在本章兑现（对手付出代价/主角拿到回报）或明示延期期限，"
                            "不许压力免费化解、兑现时主角不在场。"
                        ),
                    }]
                if not generated or not parsed or not parsed["ok"] or (check and check["blocking"]):
                    state["status"] = "failed"
                    _why = (
                        "；".join(i["message"] for i in check["issues"])
                        if check and check["issues"] else "多次输出思考过程/正文过短"
                    )
                    state["error"] = f"第 {ch_no} 章质检拦截（{_why}），已停止且未落库"
                    await self._persist(state)
                    return
                ch_title = parsed["title"]
                ch_content = check["content"] if check else parsed["content"]
                chapter_issues = list(check["issues"]) if check else []

                ch_id = await self._insert_chapter(novel_id, ch_no, ch_title, ch_content)
                prev_tail = ch_content[-700:]

                memory = await batch_summary_service.summarize_chapter(
                    ch_content,
                    chapter_no=ch_no,
                    genre=novel_genre,
                    model_id=state.get("fast_model"),
                )
                memory["chapter_no"] = ch_no
                state.setdefault("memories", []).append(memory)
                state.setdefault("memory_summaries", []).append(str(memory.get("summary") or ""))
                await self._persist_memory(state, memory)

                state["created_chapter_ids"].append(ch_id)
                state["written_chapters"] = int(state.get("written_chapters", 0)) + 1
                written_texts.append(ch_content)
                if chapter_issues:
                    # 降级落库：草稿保留供人工修，但不计完成、任务不得报 completed
                    state.setdefault("degraded_chapters", []).append({
                        "chapter_no": ch_no,
                        "chapter_id": ch_id,
                        "words": check["words"] if check else len(ch_content),
                        "target_words": int(state["target_words"]),
                        "issues": chapter_issues,
                    })
                    state["logs"].append(
                        f"[{datetime.now().strftime('%H:%M:%S')}] 第 {ch_no} 章降级落库"
                        f"（{check['words'] if check else len(ch_content)} 字，目标 {state['target_words']} 字，"
                        f"不计完成）：{'；'.join(i['message'] for i in chapter_issues)}"
                    )
                else:
                    state["completed_chapters"] = int(state.get("completed_chapters", 0)) + 1
                    state["logs"].append(
                        f"[{datetime.now().strftime('%H:%M:%S')}] 第 {ch_no} 章落库完成（{len(ch_content)} 字），"
                        f"{'已' if not memory.get('degraded') else '降级'}写入 AI 摘要/追踪"
                    )
                await self._persist(state)

            # 多章任务指令聚合兑现检查（跨章兑现也算，标题不算）
            if int(state["total_chapters"]) > 1 and state.get("instruction") and written_texts:
                missing = instruction_missing_clauses(
                    state["instruction"], "\n".join(written_texts))
                if missing:
                    state.setdefault("degraded_chapters", []).append({
                        "chapter_no": None,
                        "chapter_id": None,
                        "issues": [{
                            "code": "instruction_missing",
                            "message": "作者指令未在已写章节正文兑现：" + "；".join(missing[:4]),
                            "severity": "degrading",
                        }],
                    })
            if state.get("degraded_chapters"):
                state["status"] = "degraded"
                _flat = [
                    i["message"]
                    for d in state["degraded_chapters"] for i in (d.get("issues") or [])
                ]
                state["degraded_reason"] = "；".join(_flat[:4])
                state["logs"].append(
                    f"[{datetime.now().strftime('%H:%M:%S')}] 连写结束但未达标（降级）："
                    f"达标 {state['completed_chapters']}/{state['total_chapters']} 章，"
                    f"降级 {len(state['degraded_chapters'])} 项：{state['degraded_reason']}"
                )
            else:
                state["status"] = "completed"
                state["logs"].append(
                    f"[{datetime.now().strftime('%H:%M:%S')}] 连写任务全部完成"
                    f"（共 {state['completed_chapters']} 章）"
                )
            await self._persist(state)
        except Exception as e:
            logger.error("[BatchWriter] 连写任务异常 novel=%s: %s", novel_id, e, exc_info=True)
            state["status"] = "failed"
            state["error"] = str(e)
            await self._persist(state)


batch_writer_service = BatchWriterService()

"""
连写多章自动驾驶 + 多书并行隔离写作引擎（Phase 4.1 & 4.3）

特性：
1. 单本连写多章：按大纲/上章结尾/人物状态逐章生成并落库，每写完 1 章自动提炼滚动记忆喂给下一章；
2. 省钱模型切换：支持「黄金前三章用旗舰模型，第 4 章起切快模型」；
3. 安全暂停：随时设置暂停标志，安全停在当前章不丢稿；
4. 多书并行写作：最多 4 本书隔离并发（各自独立上下文流与暂停控制，互不串稿）。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_PARALLEL_BOOKS = 4


class BatchWriterService:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._runners: Dict[str, asyncio.Task] = {}

    def list_tasks(self, novel_id: Optional[str] = None) -> List[Dict[str, Any]]:
        items = list(self._tasks.values())
        if novel_id:
            items = [t for t in items if str(t.get("novel_id")) == str(novel_id)]
        items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return [self._public_view(t) for t in items[:30]]

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        t = self._tasks.get(task_id)
        return self._public_view(t) if t else None

    def pause_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        t = self._tasks.get(task_id)
        if not t:
            return None
        t["pause_requested"] = True
        if t["status"] == "running":
            t["status"] = "pausing"
        t["updated_at"] = datetime.now().isoformat()
        return self._public_view(t)

    @staticmethod
    def _public_view(t: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "task_id": t["task_id"],
            "novel_id": t["novel_id"],
            "novel_title": t.get("novel_title", ""),
            "status": t["status"],
            "total_chapters": t["total_chapters"],
            "completed_chapters": t["completed_chapters"],
            "skipped_chapters": t.get("skipped_chapters", 0),
            "current_chapter_no": t.get("current_chapter_no"),
            "current_model_tier": t.get("current_model_tier", ""),
            "flagship_first3": t.get("flagship_first3", True),
            "skip_written_over_500": t.get("skip_written_over_500", False),
            "created_chapter_ids": list(t.get("created_chapter_ids", [])),
            "logs": list(t.get("logs", []))[-20:],
            "error": t.get("error"),
            "created_at": t["created_at"],
            "updated_at": t["updated_at"],
        }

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
            "logs": [f"[{datetime.now().strftime('%H:%M:%S')}] 已启动连写任务（目标 {chapter_count} 章）"],
            "error": None,
            "created_at": now,
            "updated_at": now,
        }
        self._tasks[task_id] = state
        runner = asyncio.create_task(self._run_loop(state))
        self._runners[task_id] = runner
        return self._public_view(state)

    def start_multi_book_batch_write(
        self,
        books: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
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
            started.append(
                self.start_batch_write(
                    novel_id=nid,
                    novel_title=str(item.get("novel_title") or nid),
                    chapter_count=int(item.get("chapter_count") or 3),
                    target_words=int(item.get("target_words") or 2200),
                    flagship_first3=bool(item.get("flagship_first3", True)),
                    skip_written_over_500=bool(item.get("skip_written_over_500", True)),
                    instruction=str(item.get("instruction") or ""),
                )
            )
        return started

    async def _run_loop(self, state: Dict[str, Any]) -> None:
        from app.core.database import get_standalone_db
        from app.core.llm_helper import call_llm
        from app.core.generation_strategy import normalize_generation_strategy, strategy_prompt_blocks

        novel_id = state["novel_id"]
        norm_strategy = normalize_generation_strategy(state.get("strategy"))
        strategy_blocks = strategy_prompt_blocks(norm_strategy)

        try:
            # 读取作品基础信息、已有章节、大纲、角色（严格按 novel_id 隔离）
            db = await get_standalone_db("app")
            try:
                cur = await db.execute("SELECT title, genre, description FROM novels WHERE id = ? LIMIT 1", (novel_id,))
                n_row = await cur.fetchone()
                if not n_row:
                    raise ValueError(f"作品不存在: {novel_id}")
                novel_title = n_row[0] or state["novel_title"]
                novel_genre = n_row[1] or "网文"
                novel_desc = n_row[2] or ""
                state["novel_title"] = novel_title

                ch_cur = await db.execute(
                    "SELECT id, title, chapter_num, content, word_count FROM chapters "
                    "WHERE novel_id = ? ORDER BY chapter_num ASC, id ASC",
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

            next_chapter_num = len(existing_chapters) + 1
            prev_tail = ""
            if existing_chapters:
                last_content = str(existing_chapters[-1][3] or "").strip()
                prev_tail = last_content[-700:]

            chars_text = "\n".join(f"- {r[0]}：{str(r[1] or '')[:80]}" for r in chars if r[0])
            outline_text = "\n".join(f"- {r[0]}：{str(r[1] or '')[:140]}" for r in outlines if r[0])

            for step in range(state["total_chapters"]):
                if state["pause_requested"]:
                    state["status"] = "paused"
                    state["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] 已在开始下一章前安全暂停")
                    state["updated_at"] = datetime.now().isoformat()
                    return

                ch_no = next_chapter_num + step
                state["current_chapter_no"] = ch_no

                # 黄金前三章用旗舰模型，第 4 章起切快模型
                use_flagship = state["flagship_first3"] and ch_no <= 3
                model_override = state["flagship_model"] if use_flagship else state["fast_model"]
                state["current_model_tier"] = "旗舰模型(黄金前三章)" if use_flagship else "常规/快模型"
                state["logs"].append(
                    f"[{datetime.now().strftime('%H:%M:%S')}] 开始撰写第 {ch_no} 章（{state['current_model_tier']}）"
                )
                state["updated_at"] = datetime.now().isoformat()

                rolling_mem = "\n".join(state["memory_summaries"][-5:])
                sys_parts = [
                    f"你是资深中文网文作家，正在连续撰写《{novel_title}》（题材：{novel_genre}）。",
                    f"每章目标约 {state['target_words']} 字，直接输出简体中文正文，不要输出任何前言、大纲说明或自检。",
                ]
                if strategy_blocks:
                    sys_parts.extend(strategy_blocks)

                user_prompt = (
                    f"【作品简介】\n{novel_desc[:300] or '（无）'}\n\n"
                    f"【主要人物】\n{chars_text or '（按剧情自然推进）'}\n\n"
                    f"【全书大纲参考】\n{outline_text or '（按上章自然推进）'}\n\n"
                    f"【前情滚动记忆】\n{rolling_mem or '（开篇阶段）'}\n\n"
                    f"【上章结尾衔接】\n{prev_tail or '（本书开篇）'}\n\n"
                    f"【作者附加指令】\n{state['instruction'] or '保持节奏紧凑、冲突鲜明、章末留钩子'}\n\n"
                    f"请撰写第 {ch_no} 章正文（第一行输出章节标题，例如：第{ch_no}章 xxx，随后空一行输出正文）："
                )

                generated = ""
                try:
                    llm_kwargs: Dict[str, Any] = {
                        "messages": [
                            {"role": "system", "content": "\n\n".join(sys_parts)},
                            {"role": "user", "content": user_prompt},
                        ],
                        "temperature": 0.78,
                        "max_tokens": min(4096, max(1200, int(state["target_words"] * 1.4))),
                    }
                    if model_override:
                        llm_kwargs["model"] = model_override
                    out = await call_llm(**llm_kwargs)
                    generated = (out or "").strip() if isinstance(out, str) else ""
                except Exception as llm_err:
                    logger.warning(f"[BatchWriter] 第 {ch_no} 章生成异常: {llm_err}")
                    state["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] 第 {ch_no} 章模型调用失败：{llm_err}")
                    state["status"] = "failed"
                    state["error"] = str(llm_err)
                    state["updated_at"] = datetime.now().isoformat()
                    return

                if not generated:
                    state["status"] = "failed"
                    state["error"] = f"第 {ch_no} 章模型未返回正文"
                    state["updated_at"] = datetime.now().isoformat()
                    return

                lines = [ln.strip() for ln in generated.splitlines()]
                first_non_empty = next((ln for ln in lines if ln), f"第{ch_no}章")
                if len(first_non_empty) <= 40 and ("第" in first_non_empty or "章" in first_non_empty):
                    ch_title = first_non_empty.lstrip("#").strip()
                    body_idx = generated.find(first_non_empty) + len(first_non_empty)
                    ch_content = generated[body_idx:].strip()
                else:
                    ch_title = f"第{ch_no}章"
                    ch_content = generated

                # 落库章节
                ch_id = f"{novel_id}_bw_{uuid.uuid4().hex[:8]}"
                now_iso = datetime.now().isoformat()
                db = await get_standalone_db("app")
                try:
                    c_info = await db.execute("PRAGMA table_info(chapters)")
                    valid_cols = {r[1] for r in await c_info.fetchall()}
                    payload = {
                        "id": ch_id,
                        "novel_id": novel_id,
                        "title": ch_title,
                        "content": ch_content,
                        "chapter_num": ch_no,
                        "chapter_number": ch_no,
                        "word_count": len(ch_content),
                        "status": "draft",
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    }
                    cols = [k for k in payload.keys() if k in valid_cols]
                    ph = ",".join("?" for _ in cols)
                    await db.execute(
                        f"INSERT INTO chapters ({','.join(cols)}) VALUES ({ph})",
                        tuple(payload[k] for k in cols),
                    )
                    await db.commit()
                finally:
                    await db.close()

                # 自动滚动记忆回写（注入下一章）
                summary_line = f"第{ch_no}章《{ch_title}》：{ch_content[:120].replace(chr(10), ' ')}…结尾：{ch_content[-100:].replace(chr(10), ' ')}"
                state["memory_summaries"].append(summary_line)
                prev_tail = ch_content[-700:]
                state["created_chapter_ids"].append(ch_id)
                state["completed_chapters"] += 1
                state["logs"].append(
                    f"[{datetime.now().strftime('%H:%M:%S')}] 第 {ch_no} 章落库完成（{len(ch_content)} 字），已自动回写滚动记忆"
                )
                state["updated_at"] = datetime.now().isoformat()

            state["status"] = "completed"
            state["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] 连写任务全部完成（共 {state['completed_chapters']} 章）")
            state["updated_at"] = datetime.now().isoformat()
        except Exception as e:
            logger.error(f"[BatchWriter] 连写任务异常 novel={novel_id}: {e}", exc_info=True)
            state["status"] = "failed"
            state["error"] = str(e)
            state["updated_at"] = datetime.now().isoformat()


batch_writer_service = BatchWriterService()

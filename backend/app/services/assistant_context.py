"""
assistant_context.py — P3 上下文工程：对话链路的记忆与知识注入（推模式）

/ai/chat/stream 的上下文装配此前只有「拉模式」（P2 工具循环，模型自主查证）。
本模块补推模式：

  1) 跨会话记忆召回 — episodic_memory（FTS 检索与提问相关的历史对话片段；
     该服务此前完备但全后端零调用）；
  2) 作品长记忆 — 复用 /ai/write/stream 已验证的 G-009 RAG 桥
     （bridge 同步 + build_knowledge_context 向量检索正文），对话路径此前
     只有 hybrid_search 拉模式，正文级检索从未进入对话上下文；
  3) 轮次写入 — 对话结束后把本轮计入情节记忆（重要性打分自动过滤寒暄）。

纪律：所有函数失败返回空值/False，绝不抛给对话链路（旁路语义与
chat_archive_service.persist_chat_turn 一致）；
sqlite 连接经 to_thread 跨线程访问依赖 episodic_memory 的
check_same_thread=False（CPython threadsafety=3 已序列化）。
"""
import asyncio
import logging
import re
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_MEMORY_BLOCK_LIMIT = 4000     # 注入 system 的记忆块上限（词面+显式两段合计）
_RAG_BLOCK_LIMIT = 3000        # 作品长记忆块上限
_MEMORY_TOP_K = 4              # 词面召回条数上限
_EXPLICIT_TOP_K = 3            # 显式跨会话条目上限
_MEMORY_HIT_CHARS = 320        # 单条命中最多带多少字（账本与注入同口径）

#: 「这一轮在问记忆」的意图门槛 —— 显式跨会话通道**只**在这条门槛命中时开。
#: 依据（T-467 实测）：词面检索解释不了「我让你记的标记是什么」这类换说法的追问
#: （库里存「记住 MEM-RECALL-777」，两句零共同 n-gram ⇒ 实测 0 命中）；
#: 而「今天天气怎么样」这类与记忆无关的轮次不该被塞进任何跨会话条目。
#: 所以用**问句意图**而不是词面相似度来开这条通道：问「记不记得/我说的/上次/标记」
#: 才开，纯闲聊/写作请求不开。
#: 注意这里**不收**光秃秃的「记住 / 记下」：那是**交代写入**的语气（「记住，第三章节奏
#: 再慢点」），不是「问我还记不记得」；收进来就变成「用户每说一次记住，旧记忆就被糊一脸」。
_MEMORY_SEEK_RE = re.compile(
    r"记得|记不记得|记着(?:吗|没|么)|别忘|让你记|让我记|我让你|我让记|"
    r"我(?:说|讲|提|交代)过|之前(?:说|讲|提|聊|记)|上次(?:说|讲|提|聊|记)|标记|回忆|remember",
    re.IGNORECASE,
)


def _clip(text: str, limit: int = _MEMORY_HIT_CHARS) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _render_lexical(hits: List[Dict]) -> str:
    """词面命中 -> 与原 get_injection_prompt 完全同形的 <episodic-memory> 块。"""
    if not hits:
        return ""
    lines = ["<episodic-memory>"]
    for r in hits:
        lines.append(f"  [{r.get('role') or 'user'}] (重要性:{float(r.get('importance') or 0):.1f}) "
                     f"{_clip(r.get('snippet') or r.get('content') or '')}")
    lines.append("</episodic-memory>")
    return "\n".join(lines)


def _render_explicit(hits: List[Dict]) -> str:
    """显式跨会话条目 -> 独立小段：这些不看措辞，就是作者要求记的原文。"""
    if not hits:
        return ""
    lines = [
        "【作者明确要求记住的条目】这些是作者在以往会话里**明确要求记住**的内容，",
        "与当前问句的措辞是否吻合无关。用户问到「我让你记的东西」时，",
        "必须直接照这里的原文作答，不许声称没有记忆或让用户重说一遍：",
    ]
    for r in hits:
        lines.append(
            f"  - [{r.get('id') or ''} 重要性:{float(r.get('importance') or 0):.1f}] "
            f"{_clip(r.get('content') or r.get('snippet') or '')}"
        )
    return "\n".join(lines)


async def recall_episodic_detail(
    user_message: str,
    top_k: int = _MEMORY_TOP_K,
    explicit_top_k: int = _EXPLICIT_TOP_K,
    scope_key: str = "global",
) -> Tuple[str, List[Dict], List[Dict]]:
    """本轮记忆召回：返回 (注入块, 词面命中, 显式跨会话命中)；失败返回 ("", [], [])。

    两条通道共用同一套底层检索（episodic_memory.recall / list_explicit_memories），
    不是两套实现，差别只在**闸门**：
      · 词面通道：与提问有共同 n-gram 或重要性够高的历史片段（原有口径，min 0.2）；
      · 显式通道：只看「它是不是作者要求记住的」，与当前措辞无关 —— 换说法的追问
        （「我让你记的标记是什么」）只有这条通道能答；门槛是问句意图
        （_MEMORY_SEEK_RE），纯闲聊轮次不开。
    注入内容有界：条数 top_k + explicit_top_k，字符 _MEMORY_BLOCK_LIMIT。
    归属隔离：两条通道都只看 scope_key 当前归属+global，不串台。
    """
    if not (user_message or "").strip():
        return "", [], []
    lexical: List[Dict] = []
    explicit: List[Dict] = []
    try:
        from app.core.episodic_memory import get_episodic_memory
        mem = await asyncio.to_thread(get_episodic_memory)  # 首次调用在工作线程完成建库
        lexical = await asyncio.to_thread(
            mem.get_injection_hits, user_message, top_k, scope_key) or []
        if _MEMORY_SEEK_RE.search(user_message):
            explicit = await asyncio.to_thread(
                mem.recall_explicit, explicit_top_k, scope_key) or []
    except Exception as e:
        logger.debug("[AssistantContext] 情节记忆召回跳过: %s", e)
        return "", [], []

    seen = {str(h.get("id") or "") for h in lexical}
    explicit = [h for h in explicit if str(h.get("id") or "") not in seen]

    lexical_blk = _render_lexical(lexical)
    explicit_blk = _render_explicit(explicit)
    if not lexical_blk and not explicit_blk:
        return "", lexical, explicit
    parts: List[str] = []
    if lexical_blk:
        parts.append(
            "【跨会话记忆】以下是从历史对话中召回的相关片段（仅供参考；"
            "与当前作品事实冲突时以作品为准）：\n" + lexical_blk
        )
    if explicit_blk:
        parts.append(explicit_blk)
    return "\n\n".join(parts)[:_MEMORY_BLOCK_LIMIT], lexical, explicit


async def recall_episodic_block(
    user_message: str, top_k: int = _MEMORY_TOP_K, scope_key: str = "global"
) -> str:
    """召回与提问相关的跨会话记忆，返回带标签的注入块；无命中返回 ""。"""
    block, _lexical, _explicit = await recall_episodic_detail(
        user_message, top_k=top_k, scope_key=scope_key)
    return block


async def recall_novel_memory_block(
    novel_id,
    query: str,
    ensure_bridge=None,
) -> Tuple[str, List[dict]]:
    """作品长记忆（正文向量检索）召回，返回 (注入块, sources)；无命中返回 ("", [])。

    复用 /ai/write/stream 的 G-009 模式；rag_enabled=false 时跳过（同一开关）。
    ensure_bridge 由调用方传入（ai.py 的 _ensure_reader_bridge，带 TTL 缓存），
    失败仅跳过同步、继续尝试检索——与写作路径行为一致。
    """
    clean_nid = str(novel_id).replace("bridge-", "").strip() if novel_id else ""
    if not clean_nid or not (query or "").strip():
        return "", []
    try:
        from app.reader_v2.services.rag_config import is_rag_enabled
        if not await is_rag_enabled():
            return "", []
    except Exception as e:
        logger.debug("[AssistantContext] RAG 开关读取失败，按关闭处理: %s", e)
        return "", []
    if ensure_bridge is not None:
        try:
            await ensure_bridge(clean_nid)
        except Exception as e:
            logger.debug("[AssistantContext] RAG bridge 同步跳过: %s", e)
    try:
        from app.reader_v2.services.query_service import build_knowledge_context
        kb = await build_knowledge_context(f"bridge-{clean_nid}", query.strip()[:500])
        if not (kb and kb.get("context")):
            return "", []
        block = (
            "【作品长记忆】与提问相关的当前作品正文片段（向量检索，引用时标注[第X章]）：\n"
            + kb["context"][:_RAG_BLOCK_LIMIT]
        )
        # 来源必须带作品身份：此前只返回 {"type":"novel","title":"第X章"}，
        # 没有 novel_id/书名，前端会把这章误挂到当前作品下（引用来源错误根因之一）。
        chapter_nums: List[int] = []
        for s in (kb.get("sources") or [])[:3]:
            num = s.get("chapter") if isinstance(s, dict) else s
            try:
                chapter_nums.append(int(num))
            except (TypeError, ValueError):
                continue
        sources = [{
            "type": "novel",
            "novel_id": clean_nid,
            "novel_title": kb.get("novel_title") or "",
            "source": "novel_memory",
            "chapters": [{"chapter": n, "title": f"第{n}章", "snippet": ""} for n in chapter_nums],
        }] if chapter_nums else []
        return block, sources
    except Exception as e:
        logger.debug("[AssistantContext] 作品长记忆注入跳过: %s", e)
        return "", []


async def record_chat_turn_memory(
    user_message: str,
    assistant_message: str,
    novel_id: Optional[str] = None,
    session_key: str = "",
    scope_key: Optional[str] = None,
) -> bool:
    """把一轮对话计入情节记忆（写入侧旁路）。重要性打分自动过滤低价值消息。

    scope_key 未给时按 novel_id 推导（旧调用兼容）；给了以它为准
    （孵化 project / 熔炼 fusion 轮次 novel_id 为空，靠它归属）。
    """
    if not (user_message or "").strip() or not (assistant_message or "").strip():
        return False
    try:
        from app.core.episodic_memory import get_episodic_memory
        mem = await asyncio.to_thread(get_episodic_memory)
        from app.core.memory_scope import normalize_scope, resolve_scope

        scope = normalize_scope(scope_key) if scope_key else resolve_scope(novel_id=novel_id)
        tags = [f"novel:{novel_id}"] if novel_id else []
        meta = {"novel_id": str(novel_id) if novel_id else "",
                "session_key": session_key or "", "scope_key": scope}
        await asyncio.to_thread(
            mem.record_message, "user", user_message[:10000], None, tags, meta, scope)
        await asyncio.to_thread(
            mem.record_message, "assistant", assistant_message[:10000], None, tags, meta, scope)
        return True
    except Exception as e:
        logger.debug("[AssistantContext] 情节记忆写入跳过: %s", e)
        return False

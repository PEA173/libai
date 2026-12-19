"""
P3 上下文工程测试：assistant_context 推模式注入 + episodic 跨线程共享连接

- recall_episodic_block / recall_novel_memory_block / record_chat_turn_memory：
  全部走 mock（不触网、不触真实 LLM/向量库），验证标签块形状、来源归一化、
  旁路语义（失败返回空值绝不抛出）；
- EpisodicMemory 跨线程回归：连接在主线程创建后必须能在工作线程使用
  （check_same_thread=False，CPython sqlite3 threadsafety=3 序列化）——
  P3 对话链路经 asyncio.to_thread 访问单例，这条不钉死就是线上 ProgrammingError。
"""
import asyncio
import threading

import pytest

from app.services.assistant_context import (
    recall_episodic_block,
    recall_episodic_detail,
    recall_novel_memory_block,
    record_chat_turn_memory,
)


# ---------------------------------------------------------------- episodic 推模式

class _FakeMem:
    def __init__(self, hits=None, explicit=None, raise_on_get=False):
        self.hits = hits or []
        self.explicit = explicit or []
        self.raise_on_get = raise_on_get
        self.recorded = []
        self.queries = []

    def get_injection_hits(self, query, top_k=5, scope_key="global"):
        if self.raise_on_get:
            raise RuntimeError("boom")
        self.queries.append(query)
        return self.hits

    def recall_explicit(self, limit=3, scope_key="global"):
        if self.raise_on_get:
            raise RuntimeError("boom")
        return self.explicit

    def record_message(self, role, content, tool_calls=None, tags=None, metadata=None, scope_key="global"):
        self.recorded.append((role, content, tags, metadata))
        return f"ep_{len(self.recorded)}"


def test_recall_episodic_block_hit(monkeypatch):
    mem = _FakeMem(hits=[{
        "id": "ep_1", "role": "user", "importance": 0.8,
        "snippet": "我们之前讨论过主角的动机", "content": "我们之前讨论过主角的动机",
    }])

    import app.core.episodic_memory as em
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)

    block = asyncio.run(recall_episodic_block("主角的动机是什么"))
    assert block.startswith("【跨会话记忆】")
    assert "主角的动机" in block
    assert "与当前作品事实冲突时以作品为准" in block


def test_recall_episodic_block_no_hit_returns_empty(monkeypatch):
    import app.core.episodic_memory as em
    monkeypatch.setattr(em, "get_episodic_memory", lambda: _FakeMem())

    assert asyncio.run(recall_episodic_block("随便聊聊")) == ""


def test_recall_episodic_block_failure_is_bypass(monkeypatch):
    # 旁路纪律：任何异常都不许抛给对话链路
    import app.core.episodic_memory as em
    monkeypatch.setattr(em, "get_episodic_memory", lambda: _FakeMem(raise_on_get=True))

    assert asyncio.run(recall_episodic_block("测试")) == ""


def test_recall_episodic_block_blank_query_short_circuits(monkeypatch):
    import app.core.episodic_memory as em

    def _fail():
        raise AssertionError("空提问不该触发记忆服务")

    monkeypatch.setattr(em, "get_episodic_memory", _fail)
    assert asyncio.run(recall_episodic_block("   ")) == ""


# ---------------------------------------------------------------- T-467 跨会话召回

def _seed_session_run(tmp_path, extra_noise=True):
    """造一个「会话 A 明确要求记住」的库，再开**新会话**读它（真实 SQLite）。"""
    from app.core.episodic_memory import EpisodicMemory

    a = EpisodicMemory(base_dir=str(tmp_path))
    a.start_session("A")
    a.record_message("user", "记住 MEM-RECALL-777")
    a.record_message("assistant", "好的，我记住了：MEM-RECALL-777。")
    if extra_noise:
        a.record_message("user", "今天天气不错，随便聊聊")
        a.record_message("assistant", "是啊，适合出去走走。")
    a.end_session()
    return EpisodicMemory(base_dir=str(tmp_path))


def test_explicit_memory_answers_paraphrased_question(tmp_path, monkeypatch):
    """新会话换个说法问「我让你记的标记」必须召回 —— 这条就是 T-467 的病灶本身。"""
    import app.core.episodic_memory as em

    mem_b = _seed_session_run(tmp_path)
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem_b)

    block, lexical, explicit = asyncio.run(
        recall_episodic_detail("我让你记的标记是什么"))

    # 词面通道对这类**换说法**的追问本来就 0 命中（两句无共同 n-gram），
    # 这正是「答不出」的根因；显式通道必须把它捞回来。
    assert lexical == []
    assert len(explicit) == 1
    assert "MEM-RECALL-777" in block
    assert "作者明确要求记住" in block


def test_chat_turn_injects_no_explicit_memory(tmp_path, monkeypatch):
    """污染门槛：与记忆无关的一轮，显式通道必须不开（条数 0）。"""
    import app.core.episodic_memory as em

    mem_b = _seed_session_run(tmp_path)
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem_b)

    block, lexical, explicit = asyncio.run(
        recall_episodic_detail("帮我把 12 加 30 算一下"))
    assert explicit == []
    assert lexical == []
    assert block == ""


def test_write_request_does_not_drag_explicit_memory(tmp_path, monkeypatch):
    """写作请求同样不开显式通道：只有「问记忆」的问句才开。"""
    import app.core.episodic_memory as em

    mem_b = _seed_session_run(tmp_path)
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem_b)

    _block, _lexical, explicit = asyncio.run(
        recall_episodic_detail("继续写第三章的雨夜，气氛再压抑一点"))
    assert explicit == []


def test_imperative_remember_does_not_drag_memory(tmp_path, monkeypatch):
    """「记住，第三章节奏再慢点」是**交代写入**，不是问记忆 —— 不许顺手糊旧记忆。"""
    import app.core.episodic_memory as em

    mem_b = _seed_session_run(tmp_path)
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem_b)

    _block, _lexical, explicit = asyncio.run(
        recall_episodic_detail("记住，第三章的节奏再慢一点"))
    assert explicit == []


def test_recall_block_is_bounded(tmp_path, monkeypatch):
    """有界：条数 ≤ 词面 4 + 显式 3，字符 ≤ 4000（注入块上限）。"""
    import app.core.episodic_memory as em
    from app.core.episodic_memory import EpisodicMemory

    mem = EpisodicMemory(base_dir=str(tmp_path))
    mem.start_session("A")
    for i in range(12):
        mem.record_message("user", f"记住 MEM-BOUND-{i} " + "填充" * 400)
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)

    block, lexical, explicit = asyncio.run(
        recall_episodic_detail("我让你记的标记都有哪些"))
    assert len(lexical) <= 4
    assert len(explicit) <= 3
    assert 0 < len(block) <= 4000


def test_memory_recall_ledger_shape(monkeypatch):
    """ai.py 的账本：条数/通道/id/字符数 —— 「注入了哪几条」必须可核对。"""
    import app.api.ai as ai_mod
    import app.services.assistant_context as ctx_mod

    async def _fake_detail(user_message, top_k=4, explicit_top_k=3, scope_key="global"):
        return "【跨会话记忆】block", [{"id": "ep_a"}], [{"id": "ep_b"}]

    monkeypatch.setattr(ctx_mod, "recall_episodic_detail", _fake_detail)
    block, ledger = asyncio.run(ai_mod._memory_recall_for_turn("我让你记的标记是什么"))
    assert block.startswith("【跨会话记忆】")
    assert ledger["injected"] == 2
    assert ledger["lexical"] == 1
    assert ledger["explicit"] == 1
    assert ledger["ids"] == ["ep_a", "ep_b"]
    assert ledger["chars"] == len(block)


def test_memory_recall_ledger_bypass_on_failure(monkeypatch):
    """旁路纪律：召回炸了也只是一块空的账本，绝不抛给对话链路。"""
    import app.api.ai as ai_mod
    import app.services.assistant_context as ctx_mod

    async def _boom(user_message, top_k=4, explicit_top_k=3):
        raise RuntimeError("boom")

    monkeypatch.setattr(ctx_mod, "recall_episodic_detail", _boom)
    block, ledger = asyncio.run(ai_mod._memory_recall_for_turn("我让你记的标记是什么"))
    assert block == ""
    assert ledger["injected"] == 0


# ---------------------------------------------------------------- 作品长记忆

@pytest.fixture()
def rag_env(monkeypatch):
    """装配 reader_v2 三个接缝的 mock，返回可读的调用记录。"""
    calls = {"bridge": 0, "kb_query": None}

    async def _enabled():
        return True

    async def _bridge(novel_id):
        calls["bridge"] += 1

    async def _kb(reader_id, query):
        calls["kb_query"] = (reader_id, query)
        return {"context": "第三章的伏笔是主角在当铺看到的铜镜。", "sources": [3, 7, 11, 99]}

    import app.reader_v2.services.rag_config as rag_config
    import app.reader_v2.services.query_service as query_service
    monkeypatch.setattr(rag_config, "is_rag_enabled", _enabled)
    monkeypatch.setattr(query_service, "build_knowledge_context", _kb)
    return calls, _bridge


def test_recall_novel_memory_block_hit(rag_env):
    calls, bridge = rag_env

    block, sources = asyncio.run(
        recall_novel_memory_block("1782408427313", "第三章埋了什么伏笔", ensure_bridge=bridge))
    assert block.startswith("【作品长记忆】")
    assert "铜镜" in block
    assert calls["bridge"] == 1
    assert calls["kb_query"] == ("bridge-1782408427313", "第三章埋了什么伏笔")
    # sources 归一化为「一部作品一条来源 + chapters[]」：必须带作品身份，
    # 否则前端会把这章误挂到当前作品下（引用来源错误根因之一，2026-10-19 修复）
    assert len(sources) == 1
    src = sources[0]
    assert src["type"] == "novel"
    assert src["novel_id"] == "1782408427313"
    assert src["source"] == "novel_memory"
    # 章节截前 3 个，且标题不再是裸章节号
    assert [c["title"] for c in src["chapters"]] == ["第3章", "第7章", "第11章"]


def test_recall_novel_memory_block_rag_disabled(rag_env, monkeypatch):
    calls, bridge = rag_env

    async def _disabled():
        return False

    import app.reader_v2.services.rag_config as rag_config
    monkeypatch.setattr(rag_config, "is_rag_enabled", _disabled)

    block, sources = asyncio.run(
        recall_novel_memory_block("123", "随便", ensure_bridge=bridge))
    assert (block, sources) == ("", [])
    assert calls["bridge"] == 0  # 关闭时连桥都不同步


def test_recall_novel_memory_block_bridge_failure_still_searches(rag_env):
    calls, _bridge = rag_env

    async def _broken_bridge(novel_id):
        raise RuntimeError("bridge down")

    block, _ = asyncio.run(
        recall_novel_memory_block("123", "伏笔", ensure_bridge=_broken_bridge))
    # 桥失败只跳过同步，检索继续（与写作路径行为一致）
    assert calls["kb_query"] is not None
    assert "伏笔" in block


def test_recall_novel_memory_block_empty_args(rag_env):
    calls, bridge = rag_env
    assert asyncio.run(recall_novel_memory_block(None, "伏笔", ensure_bridge=bridge)) == ("", [])
    assert asyncio.run(recall_novel_memory_block("123", "   ", ensure_bridge=bridge)) == ("", [])
    assert calls["kb_query"] is None


# ---------------------------------------------------------------- 写入侧

def test_record_chat_turn_memory_records_both_roles(monkeypatch):
    mem = _FakeMem()
    import app.core.episodic_memory as em
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)

    ok = asyncio.run(record_chat_turn_memory(
        "帮我看看第三章的伏笔", "第三章的伏笔是铜镜……",
        novel_id="1782408427313", session_key="sess-abc"))
    assert ok is True
    assert [r[0] for r in mem.recorded] == ["user", "assistant"]
    # novel 锚定进 tags 与 metadata，防串书可溯源
    assert mem.recorded[0][2] == ["novel:1782408427313"]
    assert mem.recorded[0][3]["session_key"] == "sess-abc"


def test_record_chat_turn_memory_blank_bypass(monkeypatch):
    mem = _FakeMem()
    import app.core.episodic_memory as em
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)

    assert asyncio.run(record_chat_turn_memory("", "回答")) is False
    assert asyncio.run(record_chat_turn_memory("提问", "  ")) is False
    assert mem.recorded == []


# ---------------------------------------------------------------- 跨线程共享连接（根修复回归）

def test_episodic_connection_usable_across_threads(tmp_path):
    """连接在主线程创建后，必须能在另一个线程上读写——P3 的 to_thread 访问模型。"""
    from app.core.episodic_memory import EpisodicMemory

    mem = EpisodicMemory(base_dir=str(tmp_path))
    mem.record_message("user", "我们在昨天的讨论里定了主角姓杜，住在青溪镇。", tags=["测试"])

    results_holder = {}

    def _worker():
        # 不传任何东西，纯靠另一线程访问同一连接
        results_holder["hits"] = mem.recall("青溪镇", limit=5)

    t = threading.Thread(target=_worker)
    t.start()
    t.join()
    assert t.is_alive() is False

    hits = results_holder["hits"]
    assert hits, "跨线程检索必须能命中（check_same_thread=False 修复）"
    assert any("青溪镇" in h["content"] for h in hits)


# ================================================================
# T-477：ngram 误召降噪（最小信息量门槛）+ 非流式入口接召回
# ================================================================

def _insert_episode(mem, role: str, content: str, importance: float = 0.5) -> str:
    """直接落一条给定重要性的片段（绕开打分器，钉住「该不该被词面通道召回」）。"""
    import json as _json
    import time as _time
    import uuid as _uuid

    from app.core.episodic_memory import Episode

    ep = Episode(
        id=f"ep_{_uuid.uuid4().hex[:12]}",
        session_id=str(mem._current_session_id or "sess_fixture"),  # noqa: SLF001 - 造样本
        timestamp=_time.time(),
        role=role,
        content=content,
        tool_calls="",
        importance=importance,
        tags="",
        token_count=len(content) // 3,
        metadata_json=_json.dumps({}, ensure_ascii=False),
    )
    mem.db.insert_episode(ep)
    return ep.id


def _mem_with(tmp_path, episodes):
    """造一个只含这些片段的库（真实 SQLite），返回 EpisodicMemory。"""
    from app.core.episodic_memory import EpisodicMemory

    mem = EpisodicMemory(base_dir=str(tmp_path))
    mem.start_session("fixture")
    for role, content, importance in episodes:
        _insert_episode(mem, role, content, importance)
    return mem


def test_term_information_gate_units():
    """门槛口径：操作词/功能词/假片段判 0；内容词按 idf 放行。"""
    from app.core.episodic_memory import term_information

    # 记忆操作词 + 功能词：出现在任何一句里，不能证明相关
    assert term_information("记住", df=1, total=8) == 0.0
    assert term_information("记下", df=1, total=8) == 0.0
    assert term_information("别忘", df=1, total=8) == 0.0
    assert term_information("一下", df=1, total=8) == 0.0
    # 跨空格的假片段：只剩 1 个内容字
    assert term_information("把 1", df=1, total=8) == 0.0
    assert term_information("，第", df=2, total=8) == 0.0  # 标点不算内容字，只剩 1 个
    # 内容词：该放行（idf 随 df 下降，但四分之一记忆里出现仍算有信息）
    assert term_information("伏笔", df=2, total=8) > 0.0
    assert term_information("第三章", df=2, total=8) > 0.0
    # 处处都有的词：区分不出任何东西
    assert term_information("伏笔", df=8, total=8) == 0.0


def test_ngram_gate_rejects_marker_word(tmp_path, monkeypatch):
    """T-467 第 D 轮：只共用「记住」的旧记忆不许再被注入（原 lexical=1）。"""
    import app.core.episodic_memory as em

    mem = _mem_with(tmp_path, [
        ("user", "记住 MEM-RECALL-777", 0.35),
        ("assistant", "好的，我记住了：MEM-RECALL-777。", 0.15),
    ])
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)

    block, lexical, explicit = asyncio.run(
        recall_episodic_detail("记住，第三章的节奏再慢一点"))

    assert lexical == [], f"只共用记忆操作词不算相关：{lexical}"
    assert explicit == []
    assert "MEM-RECALL-777" not in block


def test_ngram_gate_rejects_cross_space_fake_intersection(tmp_path, monkeypatch):
    """T-467 第 E 轮：2-gram 跨空格拆成交集（「把」且「1」）不许再把整段拖进来。"""
    import app.core.episodic_memory as em

    prev_answer = (
        "已记下，第三章后续修改和推演时会整体压慢节奏。\n"
        "1. **拉长反应间隙**：把原本一笔带过的决定或肢体对抗拆出犹豫和层次。"
    )
    mem = _mem_with(tmp_path, [("assistant", prev_answer, 0.5)])
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)

    block, lexical, explicit = asyncio.run(
        recall_episodic_detail("帮我把 12 加 30 算一下，只要数字"))

    assert lexical == [], f"假交集不算相关：{[h.get('snippet') for h in lexical]}"
    assert explicit == []
    assert block == ""


def test_ngram_gate_keeps_content_word_match(tmp_path, monkeypatch):
    """该召回的仍召回：提问与旧片段确实共用内容词时必须命中（不许被门槛误杀）。"""
    import app.core.episodic_memory as em

    mem = _mem_with(tmp_path, [
        ("user", "第三章的伏笔要埋深一点，别在开篇就点破铜镜。", 0.5),
        ("assistant", "好的，铜镜这条伏笔留到中段再揭示。", 0.25),
    ])
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)

    block, lexical, explicit = asyncio.run(
        recall_episodic_detail("第三章的伏笔怎么写更好"))

    assert lexical, "内容词重合必须召回（门槛不许把该召回的拦掉）"
    assert any("伏笔" in (h.get("snippet") or h.get("content") or "") for h in lexical)
    assert "伏笔" in block
    assert explicit == []


def test_ngram_gate_keeps_paraphrase_channel(tmp_path, monkeypatch):
    """T-467 的成果不许回退：换说法的追问仍然靠显式通道答出（lexical=0/explicit=1）。"""
    import app.core.episodic_memory as em

    mem_b = _seed_session_run(tmp_path)
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem_b)

    block, lexical, explicit = asyncio.run(
        recall_episodic_detail("我让你记的标记是什么"))

    assert lexical == []
    assert len(explicit) == 1
    assert "MEM-RECALL-777" in block


_NONSTREAM_REQUEST = {
    "messages": [{"role": "system", "content": "你是梨最好食 AI 助手"},
                 {"role": "user", "content": "我让你记的标记是什么"}],
    "provider": "deepseek",
    "model": "deepseek-chat",
    "apiKey": "sk-test-SECRET-T477",
}


def _fake_kernel(monkeypatch, seen):
    """桩掉真实 spawn：记录交给内核的摊平 prompt。"""
    from app.core import dsh_bridge

    async def _fake_run(prompt, *, tier=None, **kwargs):
        seen.append(prompt)
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text="你让我记的标记是 MEM-RECALL-777。",
            exit_code=0, elapsed_s=0.01,
        )

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", _fake_run)


def _endpoint_isolation(monkeypatch, writes=None, patch_record=True):
    """非流式入口的最小隔离：挡掉凭据刷新、质量门禁、情节写入（除非要测写入）。"""
    import app.api.ai as ai_api
    import app.services.assistant_context as ctx_mod

    monkeypatch.setattr(ai_api, "refresh_credentials", lambda *a, **k: None)

    async def _quality(user_message, answer):
        return {"available": False, "mode": "observe", "rewritten": False}

    monkeypatch.setattr(ai_api, "_assess_answer_quality", _quality)

    if not patch_record:
        return

    async def _record(user_message, answer, novel_id=None, session_key="", scope_key="global"):
        if writes is not None:
            writes.append((user_message, answer, session_key))
        return True

    monkeypatch.setattr(ctx_mod, "record_chat_turn_memory", _record)


def test_nonstream_chat_injects_memory_block(monkeypatch):
    """非流式入口必须注入**同一份**召回块（T-467 只接了流式），并回传账本。"""
    import app.api.ai as ai_api
    import app.services.assistant_context as ctx_mod

    async def _fake_detail(user_message, top_k=4, explicit_top_k=3, scope_key="global"):
        return ("【作者明确要求记住的条目】\n  - [ep_x] 记住 MEM-RECALL-777",
                [{"id": "ep_y"}], [{"id": "ep_x"}])

    monkeypatch.setattr(ctx_mod, "recall_episodic_detail", _fake_detail)
    _endpoint_isolation(monkeypatch)
    seen = []
    _fake_kernel(monkeypatch, seen)

    body = asyncio.run(ai_api._ai_chat_core(dict(_NONSTREAM_REQUEST)))

    assert body["code"] == 0
    assert len(seen) == 1
    assert "MEM-RECALL-777" in seen[0], "召回块必须真的进了交给内核的 prompt"
    ledger = body["data"]["memory_recall"]
    assert ledger["injected"] == 2 and ledger["lexical"] == 1 and ledger["explicit"] == 1
    assert ledger["ids"] == ["ep_y", "ep_x"]


def test_nonstream_chat_reports_zero_ledger(monkeypatch):
    """没有命中时账本照样要给出（0 条），而不是缺字段让人无从判断。"""
    import app.api.ai as ai_api
    import app.services.assistant_context as ctx_mod

    async def _empty(user_message, top_k=4, explicit_top_k=3, scope_key="global"):
        return "", [], []

    monkeypatch.setattr(ctx_mod, "recall_episodic_detail", _empty)
    _endpoint_isolation(monkeypatch)
    seen = []
    _fake_kernel(monkeypatch, seen)

    body = asyncio.run(ai_api._ai_chat_core(dict(_NONSTREAM_REQUEST)))

    assert body["data"]["memory_recall"] == {
        "injected": 0, "lexical": 0, "explicit": 0, "ids": [], "chars": 0,
        "scope_key": "global", "curated": 0, "preference": 0}
    assert "跨会话记忆" not in seen[0]

def test_nonstream_chat_writes_memory_before_return(tmp_path, monkeypatch):
    """光接召回不够：非流式此前一条情节记忆都不落，「记住 X」之后永远查不到。

    这里走**真实**写入（record_chat_turn_memory + 真实 SQLite），只是库落在 tmp_path，
    因为要证明的是「返回体说写了，库里就真的有」—— 桩掉写入就证明不了这一点。
    """
    import app.api.ai as ai_api
    import app.core.episodic_memory as em
    import app.services.assistant_context as ctx_mod

    async def _empty(user_message, top_k=4, explicit_top_k=3, scope_key="global"):
        return "", [], []

    monkeypatch.setattr(ctx_mod, "recall_episodic_detail", _empty)
    mem = _mem_with(tmp_path, [])
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)
    _endpoint_isolation(monkeypatch, patch_record=False)
    seen = []
    _fake_kernel(monkeypatch, seen)

    request = {**_NONSTREAM_REQUEST, "session_id": "t477-test"}
    body = asyncio.run(ai_api._ai_chat_core(request))

    assert body["data"]["memory_written"] is True, "非流式入口必须真的落库"
    stored = mem.list_recent(10) or []
    assert any("我让你记的标记是什么" in str(item.get("content") or "") for item in stored), stored

def test_ngram_candidates_keep_latin_token_whole():
    """拉丁技术串必须是**整词**候选：切碎后「MEM」会在任何一条标记记忆里都出现。"""
    from app.core.episodic_memory import EpisodicMemoryDB

    assert EpisodicMemoryDB._ngram_candidates("记住 MEM-NONSTREAM-9") == [
        "记住", "MEM-NONSTREAM-9"]


def test_ngram_candidates_keep_latin_under_cap():
    """候选上限不许把拉丁整词挤掉：长中文提问的 3/2/4-gram 轻易超过 40 个。

    若按「先中文后拉丁」直接截断，MEM-X 这类唯一的高精度候选会静默消失，
    等于又回到「切碎只剩巧合」的老路 —— 这一条把「留位」钉住。
    """
    from app.core.episodic_memory import NGRAM_MAX_CANDIDATES, EpisodicMemoryDB

    long_q = "记住，" + "第三章的节奏再慢一点要注意铺垫和留白" * 3 + " MEM-NONSTREAM-9"
    cands = EpisodicMemoryDB._ngram_candidates(long_q)

    assert "MEM-NONSTREAM-9" in cands, cands
    assert len(cands) <= NGRAM_MAX_CANDIDATES


def test_fts5_hyphen_is_not_an_operator(tmp_path, monkeypatch):
    """FTS5 里的「-」是 NOT：提问 `记住 MEM-NONSTREAM-9` 曾被解析成
    「记住 AND MEM NOT NONSTREAM NOT 9」，于是只共用「记住」的旧记忆被命中。"""
    import app.core.episodic_memory as em

    mem = _mem_with(tmp_path, [("user", "记住 MEM-RECALL-777", 0.35)])
    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)

    block, lexical, explicit = asyncio.run(
        recall_episodic_detail("记住 MEM-NONSTREAM-9"))

    assert lexical == [], [h.get("id") for h in lexical]
    assert explicit == []
    assert "MEM-RECALL-777" not in block

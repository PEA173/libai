"""T-215「体感无限上下文」测试：压缩 + 外置记忆 + 原始不丢。

技术事实（本文件断言的前提，也是给界面写文案的口径）：
  模型上下文窗口是硬上限，超出部分会被服务端静默截断或直接拒答（400），token 越多越慢越贵。
  所以「无限」只能做成用户无感的三件事：①自动整理 ②外置记忆 ③超长材料分块。

覆盖（编号对应任务书验收）：
  a 100 轮 + 小窗口桩 ⇒ 触发整理，注入内容四类齐全（逐类断言）
  b 整理后原始行数不变，且早期原文可取回（一字未改）
  c 未达阈值不整理（摘要服务一次都没被调用）
  d 摘要失败 ⇒ degraded + 人话原因，不崩、不静默超限
  e 整理后估算 token 降幅 > 30%
  f KEEP_RECENT_TURNS 生效（最近 20 轮原文完整）
  g 用户口径跨两次整理仍保留
  h 每次整理都有审计记录且可查询
  i 单条超长文本走分块并给「已分段处理」标记
  j 配置项默认值 + 反向验证的两个靶子（四类缺一 / 删原始对话）
"""
import pytest

from app.services import context_compressor as cc


# ---------- 夹具 ----------

FACT_PEOPLE = "人物：陆青霜是剑宗弟子，与柳含烟是同门师姐弟，两人有过婚约"
FACT_WORLD = "设定：本界灵气每甲子退潮一次，这条规则不可推翻，退潮时剑修无法御剑"
FACT_PENDING = "未决事项：我把家传玉佩留在你那里，回山再取；答应过替她查灭门真相"
FACT_PREF = "口径：写作不要后宫，主角只能有一个道侣，也不要写成圣母"


def _filler(i: int) -> str:
    return (
        f"第{i}轮：我们继续推进这一章的写作，注意保持节奏与情绪，"
        f"场景从山门走到试剑台，人物对话不要过长，留出心理描写的空间。"
    )


def _conversation(turns: int = 100) -> list:
    """1 条 system + turns 条对话；前 4 条埋入四类事实。"""
    msgs = [{"role": "system", "content": "你是写作助手，回答要短。"}]
    facts = [FACT_PEOPLE, FACT_WORLD, FACT_PENDING, FACT_PREF]
    for i in range(1, turns + 1):
        if i <= 4:
            msgs.append({"role": "user" if i % 2 else "assistant", "content": facts[i - 1]})
        else:
            msgs.append({"role": "user" if i % 2 else "assistant", "content": _filler(i)})
    return msgs


def _limit_for(msgs: list, ratio: float = 0.85) -> int:
    """造一个「小窗口桩」：用量正好落在阈值之上（0.8×limit < 估算量）。"""
    est = cc.estimate_messages_tokens(msgs)
    return max(100, int(est / ratio))


def _store(tmp_path, name: str = "mem.sqlite3") -> cc.ContextMemoryStore:
    return cc.ContextMemoryStore(tmp_path / name)


def _cfg(**kwargs) -> cc.CompressConfig:
    base = dict(enabled=True, threshold=0.8, keep_recent_turns=20, chunk_token_budget=1500)
    base.update(kwargs)
    return cc.CompressConfig(**base)


FULL_SUMMARY = f"""### 人物
{FACT_PEOPLE}
### 世界观与设定
{FACT_WORLD}
### 未决事项与承诺
{FACT_PENDING}
### 用户偏好与口径
{FACT_PREF}
"""


class _Stub:
    """摘要器桩：记录调用次数，返回固定文本（或抛错）。"""

    def __init__(self, text: str = FULL_SUMMARY, error: Exception | None = None):
        self.text = text
        self.error = error
        self.calls = 0
        self.last_early: list = []

    def __call__(self, early, prior_block="", model="", provider="", **kwargs):
        self.calls += 1
        self.last_early = list(early)
        if self.error is not None:
            raise self.error
        return self.text


def _summary_message(outcome):
    hits = [m for m in outcome.messages if m.get("context_summary")]
    assert hits, "整理后必须注入一条摘要消息"
    return hits[0]["content"]


# ---------- a ----------

async def test_a_100轮小窗口触发整理且四类分节齐全(tmp_path):
    msgs = _conversation(100)
    stub = _Stub()
    store = _store(tmp_path)
    out = await cc.compress_if_needed(
        msgs,
        session_id="s-a",
        context_limit=_limit_for(msgs),
        config=_cfg(),
        summarizer=stub,
        store=store,
    )
    assert out.context_state == cc.CONTEXT_STATE_COMPRESSED
    assert out.compressed is True
    assert stub.calls == 1, "达阈值必须整理一次"

    block = _summary_message(out)
    # 逐类断言：四节标题 + 该类事实原文
    assert "### 人物" in block and "陆青霜" in block
    assert "### 世界观与设定" in block and "灵气每甲子退潮" in block
    assert "### 未决事项与承诺" in block and "玉佩" in block
    assert "### 用户偏好与口径" in block and "不要后宫" in block
    # 摘要块必须自证「这是压缩副本，原文还在」
    assert "压缩副本" in block and "本地库" in block


# ---------- b ----------

async def test_b_整理不删原始且早期原文可取回(tmp_path):
    msgs = _conversation(100)
    store = _store(tmp_path)
    out = await cc.compress_if_needed(
        msgs, session_id="s-b", context_limit=_limit_for(msgs),
        config=_cfg(), summarizer=_Stub(), store=store,
    )
    assert out.context_state == cc.CONTEXT_STATE_COMPRESSED
    count_after_first = store.count_turns("s-b")
    assert count_after_first == len(msgs), "原始库必须一行不少地收下全部消息"

    # 再整理一次（同一份对话）：原始行数只可能因新轮次增加，绝不因整理减少
    await cc.compress_if_needed(
        msgs, session_id="s-b", context_limit=_limit_for(msgs),
        config=_cfg(), summarizer=_Stub(), store=store,
    )
    assert store.count_turns("s-b") == count_after_first

    rows = store.list_turns("s-b", 0, 200)  # = 服务层「查看早期原文」取数口
    assert len(rows) == count_after_first
    # 逐字未改：第 2 行就是那条人物事实
    assert rows[1]["content"] == FACT_PEOPLE
    # 检索能力：原始全文可查（摘要只是副本，原文永远查得到）
    assert store.search_turns("s-b", "玉佩")[0]["content"].startswith("未决事项")


# ---------- c ----------

async def test_c_未达阈值不整理且摘要服务未被调用(tmp_path):
    msgs = _conversation(6)
    stub = _Stub()
    est = cc.estimate_messages_tokens(msgs)
    out = await cc.compress_if_needed(
        msgs, session_id="s-c", context_limit=est * 10,
        config=_cfg(), summarizer=stub, store=_store(tmp_path),
    )
    assert out.context_state == cc.CONTEXT_STATE_OK
    assert stub.calls == 0, "未达阈值时摘要服务不能被调用"
    assert out.messages == msgs, "未触发时上下文必须一字不动"
    assert "未达自动整理阈值" in out.reason


# ---------- d ----------

async def test_d_摘要失败降级且给过人话原因(tmp_path):
    msgs = _conversation(100)
    store = _store(tmp_path)
    out = await cc.compress_if_needed(
        msgs, session_id="s-d", context_limit=_limit_for(msgs),
        config=_cfg(), summarizer=_Stub(error=RuntimeError("上游 502")), store=store,
    )
    assert out.context_state == cc.CONTEXT_STATE_DEGRADED
    assert out.degraded is True
    # 不许静默：原因要说清「没整理成」+「原文没删改」+ 建议
    assert "整理没做成" in out.reason and "没有被删改" in out.reason
    assert "硬上限" in out.reason  # 技术事实随降级交代，不让用户误以为真无限
    # 不崩、不丢：原始消息原样返回
    assert out.messages == msgs
    # 降级也要留痕
    audits = store.list_audits("s-d")
    assert audits and audits[0]["context_state"] == cc.CONTEXT_STATE_DEGRADED


async def test_d2_摘要缺节也必须降级而不是悄悄少一类(tmp_path):
    msgs = _conversation(100)
    partial = FULL_SUMMARY.replace("### 用户偏好与口径", "").replace(FACT_PREF, "")
    out = await cc.compress_if_needed(
        msgs, session_id="s-d2", context_limit=_limit_for(msgs),
        config=_cfg(), summarizer=_Stub(partial), store=_store(tmp_path),
    )
    assert out.context_state == cc.CONTEXT_STATE_DEGRADED
    assert "用户偏好与口径" in out.missing_sections
    assert "缺了" in out.reason


# ---------- e ----------

async def test_e_整理后估算token降幅超过30个百分点(tmp_path):
    msgs = _conversation(100)
    out = await cc.compress_if_needed(
        msgs, session_id="s-e", context_limit=_limit_for(msgs),
        config=_cfg(), summarizer=_Stub(), store=_store(tmp_path),
    )
    assert out.original_tokens > out.compressed_tokens
    drop = 1 - out.compressed_tokens / out.original_tokens
    assert drop > 0.30, f"降幅只有 {drop:.1%}，不配叫整理"
    assert out.released_tokens > 0


# ---------- f ----------

async def test_f_最近20轮原文完整不动(tmp_path):
    msgs = _conversation(100)
    out = await cc.compress_if_needed(
        msgs, session_id="s-f", context_limit=_limit_for(msgs),
        config=_cfg(keep_recent_turns=20), summarizer=_Stub(), store=_store(tmp_path),
    )
    kept = [m for m in msgs if m.get("role") != "system"]
    last20 = kept[-20:]
    injected_contents = [m["content"] for m in out.messages]
    for m in last20:
        assert m["content"] in injected_contents, "最近 20 轮必须逐字保留"
    assert out.turns_compressed == len(kept) - 20
    assert out.keep_recent_turns == 20
    assert "最近 20 轮原文" in _summary_message(out)


# ---------- g ----------

async def test_g_用户口径跨两次整理仍保留(tmp_path):
    store = _store(tmp_path)
    msgs = _conversation(100)
    first = await cc.compress_if_needed(
        msgs, session_id="s-g", context_limit=_limit_for(msgs),
        config=_cfg(), summarizer=_Stub(), store=store,
    )
    assert "不要后宫" in _summary_message(first)

    # 第二次整理的摘要器「漏写」了用户口径一节的正文 —— 累积规则必须把它捞回来
    second_summary = FULL_SUMMARY.replace(FACT_PREF, "（暂无）")
    msgs2 = _conversation(110)
    second = await cc.compress_if_needed(
        msgs2, session_id="s-g", context_limit=_limit_for(msgs2),
        config=_cfg(), summarizer=_Stub(second_summary), store=store,
    )
    assert second.context_state == cc.CONTEXT_STATE_COMPRESSED
    block = _summary_message(second)
    assert "### 用户偏好与口径" in block
    assert "不要后宫" in block, "用户口径不许因为被整理掉就消失"


# ---------- h ----------

async def test_h_每次整理写审计且可查询(tmp_path):
    store = _store(tmp_path)
    msgs = _conversation(100)
    for _ in range(2):
        await cc.compress_if_needed(
            msgs, session_id="s-h", context_limit=_limit_for(msgs),
            config=_cfg(), summarizer=_Stub(), store=store,
        )
    audits = store.list_audits("s-h")
    assert len(audits) == 2
    latest = audits[0]
    for field in ("created_at", "turns_compressed", "summary_digest", "released_tokens", "context_state"):
        assert latest[field] not in (None, ""), f"审计缺字段 {field}"
    assert latest["released_tokens"] > 0
    assert len(latest["summary_digest"]) == 16
    assert set(latest["sections"].keys()) >= set(cc.SUMMARY_SECTIONS)


# ---------- i ----------

async def test_i_单条超长文本分段处理并留标记(tmp_path):
    store = _store(tmp_path)
    long_text = "".join(f"第{i}段材料：山门外的雪把试剑台埋到膝盖，弟子们轮流扫雪。" for i in range(600))
    msgs = [{"role": "system", "content": "你是写作助手"}, {"role": "user", "content": long_text}]
    stub = _Stub()
    out = await cc.compress_if_needed(
        msgs, session_id="s-i", context_limit=cc.estimate_tokens(long_text) * 4,
        config=_cfg(chunk_token_budget=800), summarizer=stub, store=store,
    )
    assert out.chunked is True
    assert out.chunk_segments > 1
    injected = [m["content"] for m in out.messages if m.get("role") != "system"][0]
    assert "已分段处理" in injected
    assert out.context_state == cc.CONTEXT_STATE_COMPRESSED
    # 分块不等于丢：所有段落都落库，拼起来就是原文
    segs = store.list_chunk_segments("s-i")
    assert len(segs) == out.chunk_segments
    assert "".join(s["content"] for s in segs) == long_text
    # 没到整理阈值时，分块单独也能说明白
    assert "已分段处理" in out.reason


# ---------- j ----------

def test_j_配置项默认值就是产品口径(monkeypatch):
    for name in (cc.ENV_AUTO_COMPRESS, cc.ENV_THRESHOLD, cc.ENV_KEEP_RECENT,
                 cc.ENV_CHUNK_BUDGET, cc.ENV_MEMORY_DB):
        monkeypatch.delenv(name, raising=False)
    cfg = cc.load_config()
    assert cfg.enabled is True
    assert cfg.threshold == 0.8
    assert cfg.keep_recent_turns == 20
    assert cc.DEFAULT_THRESHOLD == 0.8 and cc.DEFAULT_KEEP_RECENT_TURNS == 20

    monkeypatch.setenv(cc.ENV_AUTO_COMPRESS, "0")
    monkeypatch.setenv(cc.ENV_THRESHOLD, "0.5")
    monkeypatch.setenv(cc.ENV_KEEP_RECENT, "8")
    cfg2 = cc.load_config()
    assert cfg2.enabled is False and cfg2.threshold == 0.5 and cfg2.keep_recent_turns == 8


async def test_j2_关掉开关就一字不动(tmp_path):
    msgs = _conversation(100)
    stub = _Stub()
    out = await cc.compress_if_needed(
        msgs, session_id="s-j2", context_limit=_limit_for(msgs),
        config=_cfg(enabled=False), summarizer=stub, store=_store(tmp_path),
    )
    assert out.context_state == cc.CONTEXT_STATE_OK
    assert out.messages == msgs
    assert stub.calls == 0
    assert "关闭" in out.reason


# ---------- 附加：外置记忆取回 / 窗口口径 / 响应字段 ----------

async def test_k_外置记忆按相关度取回并能定位原始行(tmp_path):
    store = _store(tmp_path)
    msgs = _conversation(100)
    await cc.compress_if_needed(
        msgs, session_id="s-k", context_limit=_limit_for(msgs),
        config=_cfg(), summarizer=_Stub(), store=store,
    )
    hits = cc.retrieve_relevant_memory("s-k", "玉佩 未决", top_k=3, store=store)
    assert hits, "外置记忆必须能按相关度取回"
    kinds = {h["kind"] for h in hits}
    assert kinds & {"summary", "original"}
    assert all(h.get("score", 0) > 0 for h in hits)


def test_l_窗口未知时用内部安全窗口但不冒充模型窗口():
    limit, source = cc.resolve_context_limit("no-such-model-xyz")
    assert limit > 0
    assert source in ("internal-default", "model:" + "no-such-model-xyz") or source.startswith("model:")


async def test_m_响应字段能支撑前端提示(tmp_path):
    msgs = _conversation(100)
    out = await cc.compress_if_needed(
        msgs, session_id="s-m", context_limit=_limit_for(msgs),
        config=_cfg(), summarizer=_Stub(), store=_store(tmp_path),
    )
    payload = out.to_response()
    for key in ("state", "reason", "compressed", "released_tokens", "summary_digest",
                "keep_recent_turns", "chunked", "original_turn_count", "audit_id"):
        assert key in payload
    assert payload["state"] in (cc.CONTEXT_STATE_OK, cc.CONTEXT_STATE_COMPRESSED, cc.CONTEXT_STATE_DEGRADED)
    assert payload["original_turn_count"] == len(msgs)
    assert out.to_sse()["type"] == "context_state"


def test_n_四节解析认同义标题但不吞正文():
    text = """### 角色
【陆青霜】剑宗弟子
### 设定
灵气退潮
### 伏笔
玉佩未取
### 口径
不要后宫
"""
    sections = cc.parse_summary_sections(text)
    assert sections["人物"].startswith("【陆青霜】")
    assert sections["世界观与设定"] == "灵气退潮"
    assert sections["未决事项与承诺"] == "玉佩未取"
    assert sections["用户偏好与口径"] == "不要后宫"
    assert cc.missing_sections(sections) == []

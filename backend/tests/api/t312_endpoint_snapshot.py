"""T-312 端点回归快照（改前/改后各跑一次，比对状态码与键集合）。

不是 pytest 用例（文件名不以 test_ 开头），用真 HTTP（ASGI 传输）打孵化端点：
模型/内核用确定性桩，保证两次快照的变量只有被改的代码。
用法：cd backend && python -m tests.api.t312_endpoint_snapshot > snap_xxx.json
"""
import asyncio
import json
import sys
from unittest.mock import patch

import httpx


CALL_LLM_JSON = (
    '{"analysis":"结构完整","advice":"补上钩子",'
    '"candidates":["方案甲","方案乙","方案丙"]}'
)
SUMMARY_RAW = (
    "Here's a thinking process:\n"
    "Let me think about the user input.\n"
    "- 作品定位：频道：男频；分类：都市高武\n\n"
    "已定：书名《测试书名》；待决：世界观缺失；禁忌：不要系统文。"
)


class _Dsh:
    ok = True
    status = None
    text = "Here's a thinking process:\nLet me think step by step.\n\n结论：书名需要重写。"
    exit_code = 0
    elapsed_s = 0.01


async def _fake_call_llm(messages, **kwargs):
    # 压缩调用（system 里点名「滚动摘要」）返回含英文思考的原文，其余返回 JSON
    sys_text = " ".join(str(m.get("content", "")) for m in messages[:1])
    if "滚动摘要" in sys_text:
        return SUMMARY_RAW
    return CALL_LLM_JSON


async def _fake_run_assistant_task(prompt, **kwargs):
    from app.core import dsh_bridge

    return dsh_bridge.DshResult(
        ok=True, status=dsh_bridge.STATUS_OK, text=_Dsh.text, exit_code=0, elapsed_s=0.01
    )


def _history(n=10, chars=500):
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"第{i + 1}问：" + "稿子问题" * (chars // 4)})
        out.append({"role": "assistant", "content": f"第{i + 1}答：" + "建议修改" * (chars // 4)})
    return out


REQUESTS = [
    ("assistant_chat", "POST", "/api/incubate/assistant",
     {"stage": "outline", "content": "这个方向行不行？", "action": "chat",
      "anchors": {"channel": "男频", "category": "都市高武"}, "history": _history()}),
    ("assistant_analyze", "POST", "/api/incubate/assistant",
     {"stage": "title", "content": "测试书名", "action": "analyze",
      "anchors": {"channel": "男频", "category": "都市高武"}}),
    ("assistant_draft", "POST", "/api/incubate/assistant",
     {"stage": "source", "content": "", "action": "draft",
      "anchors": {"channel": "男频", "category": "都市高武"}}),
    ("quality_check", "POST", "/api/incubate/quality-check",
     {"blueprint": {"channel": "男频", "category": "都市高武"},
      "stage_contents": {"title": "测试书名"}}),
    ("prose_check", "POST", "/api/incubate/prose-check",
     {"blueprint": {"channel": "男频", "category": "都市高武"},
      "stage_contents": {"title": "测试书名"}, "text": "他推开门，风灌了进来。"}),
    ("field_shape_check", "POST", "/api/incubate/field-shape-check",
     {"stage": "world", "fields": {"worldview": ""}}),
    ("title_hook", "POST", "/api/incubate/title/hook",
     {"context": {"blueprint": {"channel": "男频", "category": "都市高武"}}, "title_hook": {}}),
    ("generate_stage", "POST", "/api/incubate/generate-stage",
     {"stage": "title", "context": {"blueprint": {"channel": "男频", "category": "都市高武"}}}),
]


async def main():
    from app.main import app

    out = {"endpoints": {}, "chat_prompt_contains_raw_summary": None}
    transport = httpx.ASGITransport(app=app)
    seen = {}
    with patch("app.api.incubate.call_llm", new=_fake_call_llm), patch(
        "app.core.dsh_bridge.run_assistant_task", new=_fake_run_assistant_task
    ), patch("app.core.dsh_bridge.assistant_engine_for_entry", new=lambda *a, **k: "dsh"):
        async with httpx.AsyncClient(transport=transport, base_url="http://t312") as client:
            for name, method, url, body in REQUESTS:
                try:
                    resp = await client.request(method, url, json=body, timeout=120.0)
                    try:
                        payload = resp.json()
                    except Exception:
                        payload = None
                    keys = sorted(payload.keys()) if isinstance(payload, dict) else None
                    dkeys = (
                        sorted(payload["data"].keys())
                        if isinstance(payload, dict) and isinstance(payload.get("data"), dict)
                        else None
                    )
                    out["endpoints"][name] = {
                        "status": resp.status_code, "keys": keys, "data_keys": dkeys,
                    }
                    if name == "assistant_chat" and isinstance(payload, dict):
                        out["chat_reply"] = payload.get("data", {}).get("reply")
                except Exception as e:  # noqa: BLE001
                    out["endpoints"][name] = {"error": f"{type(e).__name__}: {e}"}

    # 压缩摘要是否原样进了 system prompt（chat 路径的唯一消费者）
    captured = {}
    orig = _fake_call_llm

    async def capturing(messages, **kwargs):
        sys_text = " ".join(str(m.get("content", "")) for m in messages[:1])
        if "滚动摘要" in sys_text:
            captured["raw"] = SUMMARY_RAW
        return await orig(messages, **kwargs)

    with patch("app.api.incubate.call_llm", new=capturing), patch(
        "app.core.dsh_bridge.run_assistant_task", new=_fake_run_assistant_task
    ), patch("app.core.dsh_bridge.assistant_engine_for_entry", new=lambda *a, **k: "dsh"):
        async with httpx.AsyncClient(transport=transport, base_url="http://t312") as client:
            resp = await client.post("/api/incubate/assistant", json=REQUESTS[0][3])
        out["chat_result_status"] = resp.status_code

    from app.api.incubate import compress_chat_history, reset_ctx_summary_cache

    reset_ctx_summary_cache()
    with patch("app.api.incubate.call_llm", new=_fake_call_llm):
        _recent, summary = await compress_chat_history(_history(), "大纲")
    out["chat_prompt_contains_raw_summary"] = summary == SUMMARY_RAW
    out["summary_is_verbatim_raw"] = summary == SUMMARY_RAW
    out["summary_repr_len"] = len(summary)
    print(json.dumps(out, ensure_ascii=False, indent=1))


asyncio.run(main())

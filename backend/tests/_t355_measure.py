"""T-355 f) 四档实测探针 —— 手动运行，不是 pytest 用例。

为什么要有它：任务书要求"同一题在 低/中/高 各跑 2 次，记录 reasoning_tokens /
output_tokens / 耗时 / 回复里是否有要点·自查结构"，并给出"有没有差别"的明确结论。
后端 /api/ai/chat 只回传 prompt/completion tokens（backend/app/api/ai.py:4635），
reasoning_tokens 在上游 usage.completion_tokens_details 里，所以这里在 **HTTP 层**
包一层记录真正发出去的 json 与真正收到的 json，其余一行不改（T-343 的探针同款手法）。

口径（与前端 lib/reasoning.ts 的 THINKING_LADDER 一致）：
    关闭 → thinking=false，不加提示
    低   → thinking=true，不加提示
    中   → thinking=true，加"先列要点再作答"
    高   → thinking=true，加"先列要点 + 写完自查"

用法：
    cd backend
    python tests/_t355_measure.py            # 每档 2 次
    python tests/_t355_measure.py 3          # 每档 3 次
结果写到 docs/assets/t355-measure.json，并把 markdown 表打到 stdout。
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import re
import sys
import time

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.core import llm_helper  # noqa: E402

MODEL_CONFIG_ID = "1789071247539"  # 当前选中模型（nvidia/nemotron-3.5-lightning-30b-a3b）
QUESTION = "请用三句话解释：为什么 0.999...（无限循环的 9）等于 1？"
HINT_MEDIUM = "作答前请先列出要点，再展开作答；要点用短句，不要复述问题。"
HINT_HIGH = "作答前请先列出要点；写完后自查一遍（是否答全、是否有明显漏洞），再给出最终答案。"

TIERS = [
    ("关闭", False, ""),
    ("低", True, ""),
    ("中", True, HINT_MEDIUM),
    ("高", True, HINT_HIGH),
]

BULLET = re.compile(r"(^|\n)\s*(\d+[.、)]|[-*·•])\s")
SELFCHECK = re.compile(r"要点|自查|检查一遍|复核|核对")


class Recorder:
    """记录真正发出去的 payload 与真正收到的 json。"""

    def __init__(self) -> None:
        self.sent: dict = {}
        self.received: dict = {}

    async def post(self, url, headers=None, json=None, **kwargs):
        self.sent = json or {}
        async with httpx.AsyncClient(timeout=300.0) as client:
            resp = await client.post(url, headers=headers, json=json, **kwargs)
        try:
            self.received = resp.json()
        except Exception:  # noqa: BLE001 - 探针只关心能不能读出 json
            self.received = {"_raw": resp.text[:400]}
        return resp


def load_target() -> dict:
    """取当前选中模型（含解密后的 apiKey）：探针只读，不写盘。"""
    config = llm_helper.load_model_config()
    models = config.get("models") or []
    target = next((m for m in models if str(m.get("id")) == MODEL_CONFIG_ID), None)
    if target is None:
        target = next((m for m in models if m.get("apiKeys")), None)
    if target is None:
        raise SystemExit("没有可用的模型配置")
    key = ""
    for entry in target.get("apiKeys") or []:
        if entry.get("enabled") and entry.get("key"):
            key = str(entry["key"])
            break
    if not key:
        raise SystemExit("模型没有可用的 apiKey")
    return {
        "provider": str(target.get("provider") or ""),
        "model": str(target.get("modelId") or target.get("name") or ""),
        "base_url": str(target.get("baseUrl") or ""),
        "api_key": key,
    }


async def one_run(target: dict, thinking: bool, hint: str, effort: str) -> dict:
    messages = []
    if hint:
        messages.append({"role": "system", "content": hint})
    messages.append({"role": "user", "content": QUESTION})

    recorder = Recorder()
    original = llm_helper.get_http_client
    llm_helper.get_http_client = lambda: recorder
    started = time.perf_counter()
    try:
        await llm_helper.call_llm(
            messages,
            model=target["model"],
            provider=target["provider"],
            temperature=0.2,
            max_tokens=4000,
            top_p=0.9,
            api_key=target["api_key"],
            base_url=target["base_url"],
            enable_thinking=thinking,
            reasoning_effort=effort,
            skip_auto_injection=True,
            no_fallback=True,
        )
    finally:
        llm_helper.get_http_client = original
        elapsed = time.perf_counter() - started

    data = recorder.received or {}
    usage = data.get("usage") or {}
    details = usage.get("completion_tokens_details") or {}
    choice = (data.get("choices") or [{}])[0] or {}
    message = choice.get("message") or {}
    content = str(message.get("content") or "")
    reasoning = str(message.get("reasoning_content") or message.get("reasoning") or "")
    sent = recorder.sent or {}
    body_for_structure = content or reasoning
    return {
        "elapsed_s": round(elapsed, 2),
        "sent_reasoning_effort": sent.get("reasoning_effort", "<未发送>"),
        "sent_thinking": (sent.get("chat_template_kwargs") or {}).get("thinking", "<未注入>"),
        "sent_has_hint": bool(messages) and messages[0]["role"] == "system",
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "reasoning_tokens": details.get("reasoning_tokens"),
        "content_chars": len(content),
        "thinking_chars": len(reasoning),
        "has_bullets": bool(BULLET.search(body_for_structure)),
        "has_selfcheck": bool(SELFCHECK.search(body_for_structure)),
        "finish_reason": choice.get("finish_reason"),
        "preview": (content or reasoning).replace("\n", " ")[:80],
    }


async def main() -> None:
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    target = load_target()
    print(f"目标模型：{target['provider']} / {target['model']}")
    print(f"问题：{QUESTION}")
    print(f"每档 {runs} 次\n")

    records = []
    for label, thinking, hint in TIERS:
        effort = "" if not thinking else {"低": "low", "中": "medium", "高": "high"}[label]
        for index in range(runs):
            row = await one_run(target, thinking, hint, effort)
            row.update({"tier": label, "run": index + 1})
            records.append(row)
            print(
                f"{label:<3} #{index + 1}  耗时={row['elapsed_s']:>6}s  "
                f"reasoning_tokens={row['reasoning_tokens']}  "
                f"completion_tokens={row['completion_tokens']}  "
                f"正文={row['content_chars']}字 思考={row['thinking_chars']}字  "
                f"要点={row['has_bullets']} 自查={row['has_selfcheck']}  "
                f"effort={row['sent_reasoning_effort']} thinking={row['sent_thinking']}"
            )

    out = pathlib.Path(__file__).resolve().parents[2] / "docs" / "assets" / "t355-measure.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n原始记录：{out}")


if __name__ == "__main__":
    asyncio.run(main())

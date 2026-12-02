# -*- coding: utf-8 -*-
"""T-392：provider 级首字（TTFT）与吞吐测量 —— 把「模型的慢」和「内核的慢」分开。

内核 --json 只在 step 提交时发事件，所以内核路径上量到的「首字」= boot + 整步生成。
要判断「是不是模型慢 / 是不是 prompt 太长」，只能直连 provider 的流式接口：
  · TTFT        请求发出 → 第一个 delta（reasoning 或 content）
  · prefill 影响  同一模型、同一问题，system 极小 vs ≈1900 token
  · tok/s       output_tokens / (结束 - 首字)

用法（cwd=backend）：python scripts/measure_t392_provider_ttft.py [--models a,b] [--runs 2]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

try:
    from dotenv import load_dotenv

    load_dotenv(BACKEND / ".env", override=False)
except Exception as exc:  # noqa: BLE001
    print(f"[warn] dotenv 未加载：{type(exc).__name__}: {exc}", file=sys.stderr)

import httpx  # noqa: E402

CFG = json.loads((BACKEND / "config" / "model_config.json").read_text(encoding="utf-8"))
PROVIDER_KEY_ENV = {
    "nvidia": "NVIDIA_API_KEY",
    "agnes": "AGNES_API_KEY",
    "custom": "OLLAMA_API_KEY",
    "ollama": "OLLAMA_API_KEY",
    "google": "GOOGLE_API_KEY",
}
QUESTION = "按下面 1-5 项输出一段 Markdown 自检正文，不要解释，直接从二级标题开始：二级标题、加粗斜体行内代码、无序与有序列表加引用、3行2列表格、python 代码块、一个链接。"
# 「最小人设」：只有一句身份，不挂技能、不挂工具面
SYS_MIN = "你是一个中文写作助手。"
# 「现网口径」：把内核那份 system 的体量（实测 provider 报 inputTokens≈1900）按同样字符量
# 复刻出来（人设 + 技能目录 + 工具面清单 + 领域规范），用来量 prefill 到底吃多少钱。
SYS_FULL = (
    "你是一个运行在「梨最好食」桌面应用里的全局写作助手，服务于长篇小说创作。\n"
    "一、身份与人设：你熟悉网文的节奏、爽点、伏笔与人物弧线；回答要具体、可执行，不空谈。\n"
    "二、技能目录：章节续写、大纲扩写、人物小传、伏笔埋设与回收、因果链检查、对话润色、"
    "标题生成、爽点密度诊断、视角一致性检查、时间线校对、物品弧线检查、情感连续性检查。\n"
    "三、工具面（只读 5 个）：lzh_query_novels、lzh_list_chapters、lzh_read_chapter、"
    "lzh_read_outline、lzh_list_characters。\n"
    "四、工具面（写入 2 个）：lzh_save_chapter_content、lzh_update_outline。\n"
    "五、工具面（浏览器 4 个）：lzh_browser_open、lzh_browser_click、lzh_browser_type、"
    "lzh_browser_snapshot。\n"
    "六、领域规范：" + "正文必须承接上一章的悬念；不要替作者做未经确认的设定；" * 60 + "\n"
    "七、输出格式：markdown，不要前后客套。\n"
)


def model_entry(model_id: str) -> dict:
    for m in CFG.get("models") or []:
        if str(m.get("modelId")) == model_id or str(m.get("name")) == model_id:
            return m
    raise SystemExit(f"配置里没有 {model_id}")


async def one(model: dict, system: str, tag: str, runs: int) -> list[dict]:
    provider = str(model.get("provider") or "")
    key_env = PROVIDER_KEY_ENV.get(provider, "")
    key = os.environ.get(key_env, "")
    url = str(model.get("baseUrl") or "").rstrip("/") + "/chat/completions"
    out: list[dict] = []
    for i in range(runs):
        body = {
            "model": model.get("modelId"),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": QUESTION},
            ],
            "max_tokens": 400,
            "temperature": 0.3,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        rec = {"model": model.get("modelId"), "provider": provider, "system": tag,
               "sys_chars": len(system), "run": i + 1}
        t0 = time.perf_counter()
        first = None
        text_parts: list[str] = []
        usage: dict = {}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=20.0)) as cli:
                headers = {"Content-Type": "application/json"}
                if key:
                    headers["Authorization"] = f"Bearer {key}"
                async with cli.stream("POST", url, json=body, headers=headers) as resp:
                    rec["http"] = resp.status_code
                    if resp.status_code >= 400:
                        raw = (await resp.aread()).decode("utf-8", "replace")[:200]
                        rec["error"] = raw
                        rec["elapsed_s"] = round(time.perf_counter() - t0, 3)
                        out.append(rec)
                        continue
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            obj = json.loads(payload)
                        except ValueError:
                            continue
                        if obj.get("usage"):
                            usage = obj["usage"]
                        for ch in obj.get("choices") or []:
                            delta = ch.get("delta") or {}
                            piece = delta.get("content") or delta.get("reasoning_content") or ""
                            if piece:
                                if first is None:
                                    first = time.perf_counter() - t0
                                text_parts.append(piece)
        except Exception as exc:  # noqa: BLE001
            rec["error"] = type(exc).__name__ + ": " + str(exc)[:160]
            rec["elapsed_s"] = round(time.perf_counter() - t0, 3)
            out.append(rec)
            continue
        rec["t_first_token_s"] = round(first, 3) if first else None
        rec["elapsed_s"] = round(time.perf_counter() - t0, 3)
        rec["usage"] = usage
        rec["out_chars"] = sum(len(p) for p in text_parts)
        o_tok = int(usage.get("completion_tokens") or 0)
        if o_tok and first:
            rec["tok_per_s"] = round(o_tok / max(0.001, rec["elapsed_s"] - first), 2)
        out.append(rec)
    return out


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="nvidia/nemotron-3.5-lightning-30b-a3b")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    out_path = Path(args.out) if args.out else BACKEND.parent / ".t392-provider.jsonl"
    rows: list[dict] = []
    for mid in [m.strip() for m in args.models.split(",") if m.strip()]:
        entry = model_entry(mid)
        for system, tag in ((SYS_MIN, "min"), (SYS_FULL, "full")):
            rows.extend(await one(entry, system, tag, args.runs))
    with out_path.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    for r in rows:
        print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())

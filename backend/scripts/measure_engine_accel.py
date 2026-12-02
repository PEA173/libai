"""实测：同一模型同一提示词跑一次真实推理，记录 tokens/s 与首 token 延迟。

用途（T-188 验收 7）：
- 有可用 GPU 时才谈 GPU 数字；没有就只能测 CPU，并把「为什么没有 GPU」写进球里。
- 本脚本**只读探测 + 一次生成**，不启动/停止引擎，不改任何配置。

用法：
    python backend/scripts/measure_engine_accel.py --base-url http://127.0.0.1:11434 --model qwen2.5:7b
"""

import argparse
import json
import sys
import time

import httpx

PROMPT = "用一句话介绍你自己。"


def ps_summary(base_url: str) -> dict:
    try:
        with httpx.Client(timeout=5.0, trust_env=False) as client:
            resp = client.get(f"{base_url}/api/ps")
        payload = resp.json() if resp.status_code == 200 else {}
    except Exception as e:
        return {"error": str(e)[:120]}
    rows = payload.get("models") or []
    first = rows[0] if rows else {}
    size = float(first.get("size") or 0)
    vram = float(first.get("size_vram") or 0)
    return {
        "model": first.get("name") or first.get("model") or "",
        "size_gb": round(size / (1024 ** 3), 2) if size else 0.0,
        "size_vram_gb": round(vram / (1024 ** 3), 2) if vram else 0.0,
    }


def generate(base_url: str, model: str, max_tokens: int) -> dict:
    body = {"model": model, "prompt": PROMPT, "stream": True, "options": {"num_predict": max_tokens, "temperature": 0}}
    started = time.perf_counter()
    first_token_at = None
    chunks = 0
    final = {}
    with httpx.Client(timeout=180.0, trust_env=False) as client:
        with client.stream("POST", f"{base_url}/api/generate", json=body) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                item = json.loads(line)
                piece = item.get("response") or ""
                if piece.strip() and first_token_at is None:
                    first_token_at = time.perf_counter() - started
                if piece:
                    chunks += 1
                if item.get("done"):
                    final = item
    total = time.perf_counter() - started
    eval_count = int(final.get("eval_count") or 0)
    eval_ns = float(final.get("eval_duration") or 0)
    prompt_eval_ns = float(final.get("prompt_eval_duration") or 0)
    prompt_eval_count = int(final.get("prompt_eval_count") or 0)
    return {
        "prompt": PROMPT,
        "model": final.get("model") or model,
        "first_token_seconds": round(first_token_at, 3) if first_token_at is not None else None,
        "wall_seconds": round(total, 3),
        "chunks": chunks,
        "eval_count": eval_count,
        "tokens_per_second_engine": round(eval_count / (eval_ns / 1e9), 2) if eval_count and eval_ns else None,
        "tokens_per_second_wall": round(eval_count / total, 2) if eval_count and total else None,
        "prompt_eval_tokens": prompt_eval_count,
        "load_seconds": round(float(final.get("load_duration") or 0) / 1e9, 2),
        "prompt_eval_seconds": round(prompt_eval_ns / 1e9, 3) if prompt_eval_ns else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", default="qwen2.5:7b")
    parser.add_argument("--max-tokens", type=int, default=32)
    args = parser.parse_args()

    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
    from app.core import ollama_manager as om

    hardware = om.probe_hardware(use_cache=False)
    accel_ollama = om.accel_state("ollama")
    accel_llama = om.accel_state("llama_server")

    before = ps_summary(args.base_url)
    result = generate(args.base_url, args.model, args.max_tokens)
    after = ps_summary(args.base_url)

    payload = {
        "hardware": hardware,
        "accel_ollama": accel_ollama,
        "accel_llama_server": accel_llama,
        "libs_ollama": om.probe_engine_libraries("ollama"),
        "libs_llama_server": om.probe_engine_libraries("llama_server"),
        "ps_before": before,
        "ps_after": after,
        "run": result,
        "gpu_actually_used": bool(after.get("size_vram_gb")),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

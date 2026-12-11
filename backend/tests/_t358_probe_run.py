"""T-358 真跑一次探针（手动运行，不是 pytest 用例）。

为什么单独有它：验收要「用当前模型真跑一次，贴三档数字与结论」。这里直接调生产代码
app/core/effort_probe.py 的 probe_model（走 llm_helper.call_llm，与界面同一条路），
不带任何桩。

用法：
    cd backend
    python tests/_t358_probe_run.py                       # 当前在用的模型，90s 预算
    python tests/_t358_probe_run.py <model> <provider>    # 指定模型
结果同时写 docs/assets/t358-probe.json 并打到 stdout。
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.core import effort_probe  # noqa: E402

DEFAULT_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
DEFAULT_PROVIDER = "nvidia"


def _cell(value) -> str:
    return "-" if value is None else str(value)


async def _logged(model: str, provider: str, level: str, budget: float) -> dict:
    """包一层只为把每档跑完就打印（真跑时看得到进度，不用等整轮）。"""
    started = asyncio.get_event_loop().time()
    row = await effort_probe._default_run_one(model, provider, level, budget)
    print(
        f"  [{level}] 完成 思考量={row.get('reasoning_tokens')} "
        f"完成量={row.get('completion_tokens')} 正文={row.get('output_chars')} "
        f"耗时={row.get('elapsed_s')}s（预算内 {asyncio.get_event_loop().time() - started:.1f}s）",
        flush=True,
    )
    return row


async def main() -> None:
    model = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_MODEL
    provider = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_PROVIDER
    timeout_s = float(sys.argv[3]) if len(sys.argv) > 3 else effort_probe.PROBE_TIMEOUT_S
    print(f"目标模型：{provider} / {model}")
    print(f"问题：{effort_probe.PROBE_QUESTION}")
    print(f"预算：{timeout_s:.0f}s（三档共享）\n", flush=True)

    record = await effort_probe.probe_model(
        model, provider, force=True, timeout_s=timeout_s, run_one=_logged
    )

    header = f"{'档位':<4}{'思考量':>8}{'完成量':>8}{'正文':>6}{'耗时':>9}"
    print(header)
    print("-" * len(header))
    for level in effort_probe.PROBE_LEVELS:
        for row in (record.get("samples") or {}).get(level) or []:
            print(
                f"{level:<6}{_cell(row.get('reasoning_tokens')):>10}"
                f"{_cell(row.get('completion_tokens')):>10}"
                f"{_cell(row.get('output_chars')):>8}"
                f"{_cell(row.get('elapsed_s')):>11}"
            )
    print()
    print(f"结论：{record['verdict']}（依据 {record.get('rule') or '-'}：{record.get('reason')}）")
    print(f"超时标记：{record.get('probe_timeout')}  总耗时 {record.get('elapsed_s')}s")
    print("指标：")
    print(json.dumps(record.get("metrics") or {}, ensure_ascii=False, indent=1))

    out = pathlib.Path(__file__).resolve().parents[2] / "docs" / "assets" / "t358-probe.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n原始记录：{out}")
    print(f"缓存文件：{effort_probe.CACHE_PATH}")


if __name__ == "__main__":
    asyncio.run(main())

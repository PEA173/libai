"""生成/核对「内置提供商模型目录」快照（T-423）。

为什么要有这个脚本：
    用户原话——同一提供商、同一 API，DSH 与我们「获取可用模型」的**条数与名称不一致**。
    本体 `packages/llm/llm-pi-ai/src/discovery.ts` 的规矩是：catalog 里有的路线
    **直接读内置目录、一次网络请求都不发**；只有它不认识的路线才联网。我们照做，
    数据源就是 DSH 随包发布的 pi-ai 目录：
        <DSH 安装>/node_modules/@earendil-works/pi-ai/dist/providers/data/*.json
        <同目录>/.manifest.json      （schemaVersion / generatedAt / structureHash）

用法：
    python backend/scripts/gen_model_catalog.py                     # 自动定位 DSH 目录并生成
    python backend/scripts/gen_model_catalog.py --data-dir <路径>    # 显式指定 pi-ai data 目录
    python backend/scripts/gen_model_catalog.py --out <路径>         # 换个落点（默认 backend/data/model_catalog.json）
    python backend/scripts/gen_model_catalog.py --check              # 只核对：快照与线上目录是否一致
    python backend/scripts/gen_model_catalog.py --summary            # 顺带打印每家条数

DSH 升级后重跑一次即可（`model_catalog.ensure_fresh()` 运行期也会自检并就地重生成）。
退出码：0 = 生成/核对通过；1 = 找不到 DSH 目录，或 --check 发现不一致。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core import model_catalog  # noqa: E402 - 先摆好 sys.path 再导入


def _print_source(source: Dict[str, Any], out_path: Path) -> None:
    print(f"快照：{out_path}")
    print(f"  DSH 版本        : {source.get('dsh_version') or '（未知）'}")
    print(f"  pi-ai 版本      : {source.get('pi_ai_version') or '（未知）'}")
    print(f"  目录结构哈希    : {source.get('structure_hash') or '（未知）'}")
    print(f"  目录生成时间    : {source.get('catalog_generated_at') or '（未知）'}")
    print(f"  数据源目录      : {source.get('data_dir') or '（未知）'}")


def _print_summary(snapshot: Dict[str, Any]) -> None:
    providers = snapshot.get("providers") or {}
    total = 0
    for pid in sorted(providers):
        entry = providers[pid] or {}
        rows = entry.get("models") or []
        total += len(rows)
        sample = " / ".join(row.get("name") or row.get("id") or "" for row in rows[:3])
        print(f"  {pid:<28} {len(rows):>4} 条  {sample}")
    print(f"  合计 {len(providers)} 家 / {total} 个模型")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="生成内置提供商模型目录快照（T-423）")
    parser.add_argument("--data-dir", default=None, help="pi-ai 的 dist/providers/data 目录")
    parser.add_argument("--out", default=None, help="快照落点（默认 backend/data/model_catalog.json）")
    parser.add_argument("--check", action="store_true", help="只核对，不写文件")
    parser.add_argument("--summary", action="store_true", help="打印每家条数与前 3 个名称")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir) if args.data_dir else model_catalog.discover_data_dir(refresh=True)
    if data_dir is None or not model_catalog._is_catalog_data_dir(data_dir):  # noqa: SLF001 - 同一个模块的自检口径
        print(
            "找不到 DSH 的模型目录。用 --data-dir 指定 pi-ai 目录，"
            f"或设置环境变量 {model_catalog.DATA_DIR_ENV}。",
            file=sys.stderr,
        )
        return 1

    out_path = Path(args.out) if args.out else model_catalog.snapshot_path()
    live = model_catalog.fingerprint(data_dir)

    if args.check:
        source = (model_catalog.load_snapshot().get("source") or {}) if out_path == model_catalog.snapshot_path() else {}
        same = (
            (source.get("files_digest") or "") == live.get("files_digest")
            and (source.get("pi_ai_version") or "") == live.get("pi_ai_version")
            and (source.get("dsh_version") or "") == live.get("dsh_version")
        )
        print(f"线上：DSH {live.get('dsh_version') or '（未知）'} / pi-ai {live.get('pi_ai_version') or '（未知）'}")
        _print_source(source, out_path)
        print("结论：" + ("一致" if same else "不一致（跑一次不带 --check 的生成）"))
        return 0 if same else 1

    old_source = model_catalog.load_snapshot().get("source") or {}
    snapshot = model_catalog.generate_snapshot(data_dir, out_path)
    model_catalog.reset_cache()

    moved = old_source.get("files_digest") != (snapshot.get("source") or {}).get("files_digest")
    print(f"已生成{'（目录有变化）' if moved and old_source else ''}：")
    _print_source(snapshot.get("source") or {}, out_path)
    print(f"  家数 / 模型数    : {len(snapshot.get('providers') or {})} / "
          f"{sum(len(e.get('models') or []) for e in (snapshot.get('providers') or {}).values())}")
    if args.summary:
        _print_summary(snapshot)
    print(json.dumps({"ok": True, "out": str(out_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

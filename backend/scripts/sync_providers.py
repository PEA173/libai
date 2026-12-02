"""供应商目录自动同步的 CLI（T-195 · 要求 #7）。

用法：
  python backend/scripts/sync_providers.py --dry-run   # 演练：只算差异，不写缓存、不改目录
  python backend/scripts/sync_providers.py             # 真同步：拉上游并写入本地缓存
  python backend/scripts/sync_providers.py --offline   # 离线：不联网，只读现有缓存出合并结果

合并策略（详见 app/services/provider_sync.py）：
  · 上游新增 → 补进下拉并标 needsReview，中文名/分类不猜；
  · 上游变更 → 只输出 diff，我们的覆盖层不被覆盖；
  · 上游删除 → 只标 removedUpstream，条目保留，**永不自动删除**。

退出码：0 = 成功；1 = 上游不可达/内容异常（现有目录保持不变）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步上游供应商目录（ours-first 三层合并）")
    parser.add_argument("--dry-run", action="store_true", help="只演练：打印新增/变更/删除计数，不写缓存")
    parser.add_argument("--offline", action="store_true", help="不联网，只用现有磁盘缓存出合并结果")
    parser.add_argument("--timeout", type=float, default=None, help="单次拉取超时（秒，默认 30）")
    args = parser.parse_args(argv)

    from app.services import provider_sync

    if args.offline:
        snapshot = provider_sync.load_cached_snapshot()
        if snapshot is None:
            print("没有可用的本地缓存，请先运行一次同步")
            return 1
        report = provider_sync.merge(snapshot)
        print(f"离线模式：使用本地缓存 {provider_sync.upstream_cache_path()}")
        print(provider_sync.format_report({
            "ok": True,
            "dry_run": True,
            "source": "cache",
            "counts": report["counts"],
            "added": report["added"],
            "changed": report["changed"],
            "removed": report["removed"],
        }))
        return 0

    timeout = args.timeout if args.timeout is not None else provider_sync.FETCH_TIMEOUT_SECONDS
    try:
        snapshot = provider_sync.fetch_upstream(timeout=timeout)
    except provider_sync.UpstreamFetchError as exc:
        print(f"同步失败：{exc}")
        return 1

    report = provider_sync.sync(dry_run=args.dry_run, fetcher=lambda: snapshot)
    print(provider_sync.format_report(report))
    if not report.get("ok"):
        return 1
    if args.dry_run:
        print("演练结束：未写缓存、未改目录")
    else:
        print(f"缓存已更新：{provider_sync.upstream_cache_path()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""T-384 · 模型配置「提供商账本」迁移 / 回滚脚本。

用法（在仓库根目录，或任意目录，脚本自己解决 sys.path）：

    python backend/scripts/migrate_model_providers.py --dry-run    # 只算差异，不写盘
    python backend/scripts/migrate_model_providers.py              # 备份 + 迁移写回
    python backend/scripts/migrate_model_providers.py --rollback   # 用最新的 .bak-* 回滚
    python backend/scripts/migrate_model_providers.py --rollback --bak <文件>
    python backend/scripts/migrate_model_providers.py --expand-back  # 无 .bak 时的逆展开

写回走 llm_helper.save_model_config（密钥写盘恒为 Fernet 密文），
所以脚本本身绝不自己拼 JSON 写入逻辑。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _config_path() -> Path:
    from app.core.paths import model_config_path

    return Path(model_config_path())


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _shape(config: dict) -> dict:
    """统计口径：模型数 / provider 数 / 每个 provider 的模型数与密钥数。"""
    from app.core import model_provider_store as store

    providers = store.provider_list(config)
    models = [m for m in (config.get("models") or []) if isinstance(m, dict)]
    per_provider = Counter(str(m.get("providerId") or "") for m in models)
    return {
        "models": len(models),
        "providers": len(providers),
        "keys": {
            str(p.get("id") or ""): len([e for e in (p.get("apiKeys") or []) if isinstance(e, dict)])
            for p in providers
        },
        "modelsPerProvider": dict(sorted(per_provider.items())),
        "flatModelFields": sorted(
            {f for m in models for f in m.keys() if f in ("provider", "baseUrl", "apiKeys")}
        ),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="T-384 提供商账本迁移 / 回滚")
    parser.add_argument("--dry-run", action="store_true", help="只打印差异，不写盘")
    parser.add_argument("--rollback", action="store_true", help="用最新的 .bak-* 覆盖回去")
    parser.add_argument("--bak", default="", help="指定回滚用的备份文件")
    parser.add_argument("--expand-back", action="store_true", help="无备份时按账本逆展开成扁平形态")
    parser.add_argument("--config", default="", help="显式指定配置文件（默认走 LZH_MODEL_CONFIG_PATH）")
    args = parser.parse_args(argv)

    from app.core import model_provider_store as store

    path = Path(args.config) if args.config else _config_path()
    # --config 必须同时管住读和写：写入走 llm_helper.save_model_config，
    # 它认的是 paths.model_config_path()（LZH_MODEL_CONFIG_PATH 可改道）。
    os.environ["LZH_MODEL_CONFIG_PATH"] = str(path)
    if not path.is_file():
        print(json.dumps({"ok": False, "error": "配置文件不存在: " + str(path)}, ensure_ascii=False))
        return 2

    # ---------------- 回滚 ----------------
    if args.rollback:
        if args.bak:
            backup = Path(args.bak)
        else:
            candidates = sorted(path.parent.glob(path.name + ".bak-*"))
            backup = candidates[-1] if candidates else None
        if not backup or not backup.is_file():
            print(json.dumps({"ok": False, "error": "找不到备份文件（" + path.name + ".bak-*）"},
                             ensure_ascii=False))
            return 2
        path.write_bytes(backup.read_bytes())
        print(json.dumps({"ok": True, "rolledBackFrom": str(backup), "config": str(path)},
                         ensure_ascii=False))
        return 0

    config = _read(path)
    before = _shape(config)

    if args.expand_back:
        expanded = store.expand_back(config)
        if not args.dry_run:
            backup = store.backup_config(path)
            from app.core.llm_helper import save_model_config

            save_model_config(expanded)
            print(json.dumps({"ok": True, "mode": "expand-back", "backup": str(backup),
                              "before": before, "after": _shape(expanded)}, ensure_ascii=False))
        else:
            print(json.dumps({"ok": True, "mode": "expand-back", "dryRun": True,
                              "before": before, "after": _shape(expanded)}, ensure_ascii=False))
        return 0

    report = store.migrate_config(config)
    after = _shape(config)
    if args.dry_run:
        print(json.dumps({"ok": True, "dryRun": True, "report": report,
                          "before": before, "after": after}, ensure_ascii=False, indent=2))
        return 0

    if not report.get("changed"):
        print(json.dumps({"ok": True, "changed": False, "note": "已是账本形态，未写盘",
                          "before": before, "after": after}, ensure_ascii=False))
        return 0

    backup = store.backup_config(path)
    from app.core.llm_helper import save_model_config

    save_model_config(config)
    print(json.dumps({"ok": True, "changed": True, "backup": str(backup), "report": report,
                      "before": before, "after": _shape(_read(path))},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

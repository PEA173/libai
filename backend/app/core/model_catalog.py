"""T-423：内置提供商的模型目录 —— 读 DSH 自带 catalog 快照，不联网。

缺口（用户原话）：同一提供商、同一 API，DSH 与我们「获取可用模型」的**条数与名称不一致**。

本体口径（`packages/llm/llm-pi-ai/src/discovery.ts` 文件头 + `discoverModels`）：
- **catalog 里有的路线**：直接从内置目录回答，**一次网络请求都不发**；目录还带了
  列表接口给不出的上下文窗口与输出上限；
- **catalog 不认识的路线**（自定义网关 / 自托管）：才走网络（OpenAI 协议
  `GET {base}/models`，Anthropic `GET /v1/models`，其余明确说查不了，让用户手填）。

数据源：DSH 随包发布的 pi-ai 目录
`<DSH 安装>/node_modules/@earendil-works/pi-ai/dist/providers/data/*.json`
（加 `.manifest.json` 的 `schemaVersion` / `generatedAt` / `structureHash`）。
本模块在**生成时**把其中 `type=chat` 的模型摊平（与 pi-ai `flattenChatModelCatalog`
同序：按分组顺序、组内按 JSON 键序），落成本地快照
`backend/data/model_catalog.json`；运行期只读快照，**不联网、不读 DSH 安装**。

版本对齐（不许静默用旧数据）：
- 快照带 pi-ai / DSH 版本号、目录结构哈希、生成时间、逐文件指纹；
- 运行期自检：仍能定位到 DSH 目录时比对指纹，不一致 → 就地重生成；
  重生成不了 → `stale=True` 加一句中性提示，由接口如实带出去。

生成入口：`python backend/scripts/gen_model_catalog.py`（DSH 升级后跑一次，
或让 `ensure_fresh()` 自检带动）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from app.core import paths

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
SNAPSHOT_FILENAME = "model_catalog.json"
MANIFEST_NAME = ".manifest.json"
CHAT_TYPE = "chat"

# 环境变量：生成/自检时指向 pi-ai 目录本体，或直接指定快照文件（测试/打包用）
DATA_DIR_ENV = "MODEL_CATALOG_DATA_DIR"
SNAPSHOT_ENV = "MODEL_CATALOG_SNAPSHOT"
APP_ROOT_ENV = "DSH_APP_ROOT"

CATALOG_PACKAGE = "@earendil-works/pi-ai"
CATALOG_DATA_RELATIVE = Path("node_modules") / "@earendil-works" / "pi-ai" / "dist" / "providers" / "data"

# 界面只认这一句中性人话：不写「目录」「快照」「版本」这类内部词，也不报内部错误码
STALE_HINT = "模型列表可能不是最新的，请稍后重试"

# Electron 桌面应用的资源布局（只探这几层，不做全盘搜索）
_APP_LAYOUT_GLOBS = ("*/resources/app/dsh", "*/*/resources/app/dsh", "*/Contents/Resources/app/dsh")

_cache: Dict[str, Any] = {"key": None, "data": None}
_discover_cache: Dict[str, Optional[Path]] = {"done": False, "path": None}


# ------------------------------------------------------------------ 路径
def snapshot_path() -> Path:
    """快照文件位置：显式环境变量优先，否则 `backend/data/model_catalog.json`。

    锚在**软件目录**（`paths.ROOT_DIR`）而不是 `paths.DATA_DIR`：快照是随包发布的
    只读资产，不该跟着 `LIZUI_DATA_DIR` 搬到用户数据区去。取运行期当前值，
    不做 from-import（测试会 monkeypatch 这些路径）。
    """
    override = (os.environ.get(SNAPSHOT_ENV) or "").strip()
    if override:
        return Path(override)
    return Path(paths.ROOT_DIR) / "data" / SNAPSHOT_FILENAME


def _data_dir_override() -> Optional[Path]:
    raw = (os.environ.get(DATA_DIR_ENV) or "").strip()
    return Path(raw) if raw else None


def _is_catalog_data_dir(candidate: Optional[Path]) -> bool:
    """pi-ai 目录本体判定：有 .manifest.json，且有至少一个 <provider>.json。"""
    if candidate is None:
        return False
    try:
        if not candidate.is_dir() or not (candidate / MANIFEST_NAME).is_file():
            return False
        return any(p.suffix == ".json" and not p.name.startswith(".") for p in candidate.glob("*.json"))
    except OSError as exc:
        logger.warning("[T-423] 检查 DSH 目录失败 dir=%s err=%r", candidate, exc)
        return False


def _dsh_tree_data_dirs() -> List[Path]:
    """本仓库认的 DSH 树（dsh_bridge 的 CLI 入口就是它）里的 pi-ai 目录。

    单体仓库不装 pi-ai 在根 node_modules，pnpm 把它放在 `.pnpm/@earendil-works+pi-ai@<版本>/`。
    这里只借用 `dsh_bridge.DEFAULT_CLI_ENTRY` 这一个既有事实（本仓库定位 DSH 树的唯一出处），
    不另立一份路径常量。
    """
    try:
        from app.core import dsh_bridge
    except Exception as exc:  # noqa: BLE001 - 拿不到就跳过这条探路，不影响其它来源
        logger.info("[T-423] 读不到 dsh_bridge 的 DSH 入口，跳过仓库内探路 err=%r", exc)
        return []

    entry = str(getattr(dsh_bridge, "DEFAULT_CLI_ENTRY", "") or "").strip()
    if not entry:
        return []
    tree_root = Path(entry).parents[3] if len(Path(entry).parents) > 3 else None
    if tree_root is None:
        return []

    found: List[Path] = [tree_root / CATALOG_DATA_RELATIVE]
    for pnpm_dir in (tree_root / "node_modules" / ".pnpm").glob("@earendil-works+pi-ai@*"):
        found.append(pnpm_dir / "node_modules" / "@earendil-works" / "pi-ai" / "dist" / "providers" / "data")
    return found


def _candidate_app_roots() -> List[Path]:
    roots: List[Path] = []
    explicit = (os.environ.get(APP_ROOT_ENV) or "").strip()
    if explicit:
        roots.append(Path(explicit))
    local = (os.environ.get("LOCALAPPDATA") or "").strip()
    if local:
        roots.append(Path(local) / "Programs")
    for key in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        base = (os.environ.get(key) or "").strip()
        if base:
            roots.append(Path(base))
    roots.extend([Path("/Applications"), Path("/opt"), Path("/usr/lib")])
    return roots


def discover_data_dir(*, refresh: bool = False) -> Optional[Path]:
    """定位 pi-ai 目录：环境变量 > 快照里记的那个 > 常见桌面安装布局。找不到返回 None。"""
    if _discover_cache["done"] and not refresh:
        return _discover_cache["path"]

    found: Optional[Path] = None
    override = _data_dir_override()
    if _is_catalog_data_dir(override):
        found = override
    if found is None:
        recorded = (load_snapshot().get("source") or {}).get("data_dir") or ""
        if recorded and _is_catalog_data_dir(Path(recorded)):
            found = Path(recorded)
    if found is None:
        for candidate in _dsh_tree_data_dirs():
            if _is_catalog_data_dir(candidate):
                found = candidate
                break
    if found is None:
        for root in _candidate_app_roots():
            for pattern in _APP_LAYOUT_GLOBS:
                try:
                    for app_dir in root.glob(pattern):
                        candidate = app_dir / CATALOG_DATA_RELATIVE
                        if _is_catalog_data_dir(candidate):
                            found = candidate
                            break
                except OSError as exc:
                    logger.warning("[T-423] 探测 DSH 安装布局失败 root=%s err=%r", root, exc)
                if found is not None:
                    break
            if found is not None:
                break

    if found is None:
        logger.warning(
            "[T-423] 没找到本机 DSH 的模型目录；用现有快照，无法核对版本（设 %s 可显式指定）",
            DATA_DIR_ENV,
        )
    _discover_cache.update(done=True, path=found)
    return found


# ------------------------------------------------------------------ 读快照
def _read_json(path: Path) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("[T-423] 读 JSON 失败 path=%s err=%r", path, exc)
        return None


def _empty_snapshot() -> Dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "source": {}, "providers": {}}


def reset_cache() -> None:
    """丢掉进程内缓存（测试与重生成后用）。"""
    _cache.update(key=None, data=None)
    _discover_cache.update(done=False, path=None)


def load_snapshot() -> Dict[str, Any]:
    """当前快照（按 mtime/size 缓存）。快照缺失或坏了 → 空快照（退回联网路径）。"""
    path = snapshot_path()
    try:
        stat = path.stat()
        key: Any = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (str(path), None, None)

    if _cache["key"] == key and _cache["data"] is not None:
        return _cache["data"]

    raw = _read_json(path)
    if not isinstance(raw, dict):
        if key[1] is not None:
            logger.warning("[T-423] 快照内容不是对象，按空目录处理 path=%s", path)
        data = _empty_snapshot()
    else:
        providers = raw.get("providers")
        if not isinstance(providers, dict):
            raw["providers"] = {}
        source = raw.get("source")
        if not isinstance(source, dict):
            raw["source"] = {}
        data = raw

    _cache.update(key=key, data=data)
    return data


def catalog_provider_ids() -> List[str]:
    return sorted((load_snapshot().get("providers") or {}).keys())


# ------------------------------------------------------------------ 对外回答
def _positive_int(value: Any) -> Optional[int]:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _host(url: str) -> str:
    try:
        return (urlsplit(url.strip()).netloc or "").lower()
    except ValueError:
        return ""


def _api_row(model: Dict[str, Any]) -> Dict[str, Any]:
    """快照里的目录条目 → 接口口径的一行（字段名与 T-371 的 _row 一致）。"""
    mid = str(model.get("id") or "").strip()
    modalities = [str(x) for x in (model.get("input") or []) if isinstance(x, str)]
    return {
        "id": mid,
        "name": str(model.get("name") or "").strip() or mid,
        "owned_by": "",
        "context_length": _positive_int(model.get("context_window")),
        "max_output_tokens": _positive_int(model.get("max_output_tokens")),
        "input_modalities": modalities,
    }


def resolve_route(provider: str, base_url: str = "") -> Optional[List[Dict[str, Any]]]:
    """catalog 能回答这条路线就返回目录行；不能回答返回 None（调用方走网络）。

    与本体一致：**按 provider id 判**，不猜 URL。唯一例外更保守——用户把内置商
    指到了别的地址（网关 / 自托管），那就当自定义路线，老老实实联网查。
    """
    pid = (provider or "").strip().lower()
    entry = (load_snapshot().get("providers") or {}).get(pid)
    if not isinstance(entry, dict):
        return None
    models = entry.get("models")
    if not isinstance(models, list) or not models:
        return None

    base = (base_url or "").strip()
    default_url = str(entry.get("default_base_url") or "").strip()
    if base and default_url and _host(base) != _host(default_url):
        logger.info(
            "[T-423] provider=%s 的地址与目录默认地址不同主机，按自定义路线联网查询", provider
        )
        return None

    return [_api_row(m) for m in models if isinstance(m, dict)]


def meta() -> Dict[str, Any]:
    """快照元信息（**不含任何本机路径**，可安全放进接口返回）。"""
    snapshot = load_snapshot()
    source = snapshot.get("source") or {}
    providers = snapshot.get("providers") or {}
    model_count = 0
    for entry in providers.values():
        if isinstance(entry, dict) and isinstance(entry.get("models"), list):
            model_count += len(entry["models"])
    return {
        "schema_version": snapshot.get("schema_version"),
        "generated_at": source.get("generated_at") or "",
        "pi_ai_version": source.get("pi_ai_version") or "",
        "dsh_version": source.get("dsh_version") or "",
        "catalog_generated_at": source.get("catalog_generated_at") or "",
        "structure_hash": source.get("structure_hash") or "",
        "provider_count": len(providers),
        "model_count": model_count,
    }


# ------------------------------------------------------------------ 指纹 / 自检
def _package_dir_of(data_dir: Path) -> Optional[Path]:
    """pi-ai 包目录：从 data 目录往上找带 package.json 且包名对得上的那一层。"""
    for parent in list(Path(data_dir).parents)[:6]:
        package_json = parent / "package.json"
        if not package_json.is_file():
            continue
        payload = _read_json(package_json)
        if isinstance(payload, dict) and payload.get("name") == CATALOG_PACKAGE:
            return parent
    return None


def _dsh_version_of(data_dir: Path) -> str:
    """DSH 树版本：从 pi-ai 包目录往上找第一个 `@deepseek-ai/dsh*` 的 package.json。

    安装布局（`.../app/dsh/node_modules/@earendil-works/pi-ai`）与 monorepo 的
    pnpm 布局（`.../.pnpm/@earendil-works+pi-ai@x/node_modules/...`）层级不同，
    所以按包名走，不按固定层数走。
    """
    start = _package_dir_of(data_dir) or Path(data_dir)
    for parent in list(start.parents)[:8]:
        payload = _read_json(parent / "package.json")
        if not isinstance(payload, dict):
            continue
        if str(payload.get("name") or "").startswith("@deepseek-ai/dsh"):
            return str(payload.get("version") or "")
    return ""


def fingerprint(data_dir: Path) -> Dict[str, Any]:
    """DSH 目录指纹：manifest 的逐文件哈希 + 两边版本号。**不读 43 个模型 JSON**。"""
    data_dir = Path(data_dir)
    manifest = _read_json(data_dir / MANIFEST_NAME)
    manifest = manifest if isinstance(manifest, dict) else {}
    files = manifest.get("files")
    pairs: List[str] = []
    if isinstance(files, dict) and files:
        pairs = [f"{name}:{files[name]}" for name in sorted(files)]
    else:
        for path in sorted(data_dir.glob("*.json")):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            pairs.append(f"{path.name}:{digest}")

    package_dir = _package_dir_of(data_dir)
    package_json = _read_json(package_dir / "package.json") if package_dir else None
    pi_ai_version = str((package_json or {}).get("version") or "") if isinstance(package_json, dict) else ""

    return {
        "pi_ai_version": pi_ai_version,
        "dsh_version": _dsh_version_of(data_dir),
        "structure_hash": str(manifest.get("structureHash") or ""),
        "catalog_generated_at": str(manifest.get("generatedAt") or ""),
        "schema_version": manifest.get("schemaVersion"),
        "files_digest": hashlib.sha256("\n".join(pairs).encode("utf-8")).hexdigest() if pairs else "",
    }


def staleness() -> Dict[str, Any]:
    """快照与线上目录对不对得上。定位不到安装目录 → verified=False 且原因如实说出来。"""
    snapshot = load_snapshot()
    source = snapshot.get("source") or {}
    providers = snapshot.get("providers") or {}
    live_dir = discover_data_dir()

    report: Dict[str, Any] = {
        "snapshot_pi_ai_version": source.get("pi_ai_version") or "",
        "snapshot_dsh_version": source.get("dsh_version") or "",
        "live_pi_ai_version": "",
        "live_dsh_version": "",
        "verified": False,
        "stale": False,
        "reason": None,
        "hint": None,
    }

    if not providers:
        report.update(stale=True, reason="snapshot_empty", hint=STALE_HINT)
        if live_dir is None:
            report["reason"] = "snapshot_missing"
        return report

    if live_dir is None:
        report["reason"] = "install_not_found"
        return report

    try:
        live = fingerprint(live_dir)
    except OSError as exc:
        logger.warning("[T-423] 读 DSH 目录指纹失败 dir=%s err=%r", live_dir, exc)
        report["reason"] = "install_unreadable"
        return report

    report["verified"] = True
    report["live_pi_ai_version"] = live.get("pi_ai_version") or ""
    report["live_dsh_version"] = live.get("dsh_version") or ""

    if (live.get("pi_ai_version") or "") != (source.get("pi_ai_version") or ""):
        report.update(stale=True, reason="version_mismatch", hint=STALE_HINT)
    elif (live.get("dsh_version") or "") != (source.get("dsh_version") or ""):
        report.update(stale=True, reason="version_mismatch", hint=STALE_HINT)
    elif (live.get("files_digest") or "") != (source.get("files_digest") or ""):
        report.update(stale=True, reason="catalog_changed", hint=STALE_HINT)

    return report


def ensure_fresh(*, force: bool = False) -> Dict[str, Any]:
    """自检；不一致且找得到 DSH 目录就地重生成。**任何异常都不外抛**（拉取不能被它拖死）。"""
    report = staleness()
    report["regenerated"] = False
    if not report["stale"] and not force:
        return report

    live_dir = discover_data_dir()
    if live_dir is None:
        logger.warning("[T-423] 快照需要更新但找不到 DSH 目录，继续用现有快照（已标 stale）")
        return report

    try:
        generate_snapshot(live_dir, snapshot_path())
    except Exception as exc:  # noqa: BLE001 - 生成失败不能把拉取链路带崩，如实标 stale
        logger.warning("[T-423] 重新生成快照失败 dir=%s err=%r", live_dir, exc)
        report["regenerate_failed"] = True
        return report

    reset_cache()
    fresh = staleness()
    fresh["regenerated"] = True
    return fresh


# ------------------------------------------------------------------ 生成快照
def _flatten_chat_models(groups: Any) -> List[Dict[str, Any]]:
    """pi-ai `flattenChatModelCatalog` 的等价实现：分组顺序 × 组内 JSON 键序，只留 type=chat。"""
    if not isinstance(groups, dict):
        return []
    out: List[Dict[str, Any]] = []
    for group in groups.values():
        if not isinstance(group, dict):
            continue
        for model in group.values():
            if isinstance(model, dict) and model.get("type") == CHAT_TYPE:
                out.append(model)
    return out


def _modal_base_url(models: List[Dict[str, Any]]) -> str:
    """目录里这家出现最多的 baseUrl（等价 provider-data 的 defaultBaseURL，同一家只有一个）。"""
    tally: Dict[str, int] = {}
    for model in models:
        base = str(model.get("baseUrl") or "").strip()
        if base:
            tally[base] = tally.get(base, 0) + 1
    if not tally:
        return ""
    return sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def _snapshot_row(model: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(model.get("id") or "").strip(),
        "name": str(model.get("name") or "").strip(),
        "context_window": _positive_int(model.get("contextWindow")),
        "max_output_tokens": _positive_int(model.get("maxTokens")),
        "input": [str(x) for x in (model.get("input") or []) if isinstance(x, str)],
    }


def generate_snapshot(data_dir: Path, out_path: Path) -> Dict[str, Any]:
    """从 pi-ai 目录生成快照并落盘（脚本与自检共用）。返回写下去的整份快照。"""
    data_dir = Path(data_dir)
    if not _is_catalog_data_dir(data_dir):
        raise ValueError(f"不是 pi-ai 目录：{data_dir}")

    providers: Dict[str, Any] = {}
    for path in sorted(data_dir.glob("*.json")):
        if path.name.startswith("."):
            continue
        models = _flatten_chat_models(_read_json(path))
        rows = [row for row in (_snapshot_row(m) for m in models) if row["id"]]
        if not rows:
            continue
        providers[path.stem] = {
            "default_base_url": _modal_base_url(models),
            "models": rows,
        }

    source = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data_dir": str(data_dir),
        **fingerprint(data_dir),
        "provider_ids": sorted(providers),
    }
    snapshot = {"schema_version": SCHEMA_VERSION, "source": source, "providers": providers}

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    return snapshot

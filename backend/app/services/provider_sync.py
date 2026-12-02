"""供应商目录自动同步（T-195 · 用户要求 #7）。

现状与目标
----------
供应商下拉曾经两端各有一份表（前端 providerPresets 32 家、后端 30 家），
T-121 把后端收拢成 provider_catalog.py 唯一真源。T-195 补上最后一段：
**上游新增/变更/删除时，我们的目录怎么跟上，且不把人工校正冲掉。**

三层结构
--------
1. upstream 上游快照 —— https://models.dev/api.json（约 5.9MB / 232 家）。
   只保留 id / name / env / npm / api / doc 六个字段，落盘到
   backend/data/provider-upstream.json（**不进版本库**，离线可用）。
2. overlay 覆盖层 —— provider_catalog.py 里人工维护的
   zh_name / category / base_urls（国内站/国际站）/ requires_key / notes。
   随仓库走、可评审，**同步永不覆盖**。
3. merged 合并结果 —— 我们优先、上游补缺；前端只吃这一份。

三类差异（本模块的全部职责）
----------------------------
· 上游新增 → 补进合并结果并标 needs_review=True；中文名与分类**不猜**，
  留给人工补齐（猜错比空着更糟：会让用户选到一个说错话的"国内站"）。
· 上游变更 → 只出 diff 记录（字段级 ours/upstream），覆盖层一个字段都不改。
· 上游删除 → 保留条目并标 removed_upstream=True，**绝不自动删除**。
  删掉正在被模型配置引用的供应商，等于把用户的配置弄坏；
  上游抖一次就让下拉少几项，是不可接受的失败方式。

失败处理
--------
超时/网络错误重试若干次；仍然失败就**保持现有目录不变**（有磁盘缓存用缓存），
对外只给中性文案（不带端点名/状态码），CLI 退出码非 0。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from app.core import provider_catalog as pc

logger_name = __name__

# 上游地址与本地缓存位置（缓存是加速与离线兜底，不是真源）
UPSTREAM_SOURCE = "https://models.dev/api.json"
CACHE_RELATIVE = Path("backend") / "data" / "provider-upstream.json"

# 拉取参数：单次 30s、最多 3 次；失败后不再重试（调用方拿到中性错误即可）
FETCH_TIMEOUT_SECONDS = 30.0
FETCH_RETRIES = 3
RETRY_BACKOFF_SECONDS = 1.0

# 上游返回的家数下限：低于这个数视为"上游异常/被截断"，绝不能当成"上游全删了"
MIN_PLAUSIBLE_PROVIDERS = 30

# 中性错误文案：界面与 CLI 只看到这一句，不回显端点名/状态码/异常类型
NEUTRAL_FETCH_ERROR = "暂时无法连接上游目录，已保持现有目录不变"

# 上游快照里保留的字段（其余忽略，缓存文件因此很小）
UPSTREAM_FIELDS: Tuple[str, ...] = ("name", "api", "doc", "npm")

# 变更比对时参与 diff 的字段（覆盖层有值才比，避免空字段刷屏）
DIFF_FIELDS: Tuple[str, ...] = ("api", "env", "doc")


class UpstreamFetchError(RuntimeError):
    """上游不可达/内容异常。消息已是中性文案，可直接展示。"""


@dataclass(frozen=True)
class UpstreamProvider:
    """上游一家供应商的最小快照（只留有合并价值的部分）。"""

    id: str
    name: str
    env: Tuple[str, ...] = ()
    npm: str = ""
    api: str = ""
    doc: str = ""
    model_count: int = 0

    @property
    def first_env(self) -> str:
        return self.env[0] if self.env else ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "env": list(self.env),
            "npm": self.npm,
            "api": self.api,
            "doc": self.doc,
            "model_count": self.model_count,
        }


# ==========================================================================
# 缓存文件（backend/data/provider-upstream.json，.gitignore 已忽略）
# ==========================================================================
def repo_root() -> Path:
    """仓库根：本文件在 backend/app/services/ 下，向上三级。"""
    return Path(__file__).resolve().parents[3]


def upstream_cache_path() -> Path:
    return repo_root() / CACHE_RELATIVE


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ==========================================================================
# 上游快照：归一化 / 拉取 / 缓存读写
# ==========================================================================
def normalize_upstream(raw: Mapping[str, Any]) -> Dict[str, UpstreamProvider]:
    """把 models.dev/api.json 折成 {id: UpstreamProvider}。

    上游字段形状：id / name / env(list) / npm / api / doc / models(dict)。
    解析不出 api 也照样收下——"上游有这家但没给地址"是有用信息，
    不能因为缺字段就当它不存在。
    """
    if not isinstance(raw, Mapping):
        raise UpstreamFetchError(NEUTRAL_FETCH_ERROR)
    out: Dict[str, UpstreamProvider] = {}
    for pid, pdata in raw.items():
        if not isinstance(pid, str) or not pid.strip() or not isinstance(pdata, Mapping):
            continue
        env_raw = pdata.get("env")
        if isinstance(env_raw, str):
            env = (env_raw.strip(),) if env_raw.strip() else ()
        elif isinstance(env_raw, Sequence):
            env = tuple(str(v).strip() for v in env_raw if isinstance(v, str) and v.strip())
        else:
            env = ()
        models = pdata.get("models")
        out[pid.strip().lower()] = UpstreamProvider(
            id=pid.strip().lower(),
            name=str(pdata.get("name") or pid).strip(),
            env=env,
            npm=str(pdata.get("npm") or "").strip(),
            api=str(pdata.get("api") or "").strip(),
            doc=str(pdata.get("doc") or "").strip(),
            model_count=len(models) if isinstance(models, Mapping) else 0,
        )
    return out


def fetch_upstream(
    timeout: float = FETCH_TIMEOUT_SECONDS,
    retries: int = FETCH_RETRIES,
    getter: Optional[Callable[[str, float], Any]] = None,
) -> Dict[str, UpstreamProvider]:
    """拉上游并归一化；失败重试 retries 次，仍失败抛 UpstreamFetchError（中性文案）。

    getter 只为测试注入：签名 (url, timeout) -> 已解析的 JSON。
    """
    import httpx

    attempts = max(1, int(retries))
    last_error: Optional[Exception] = None
    for attempt in range(1, attempts + 1):
        try:
            if getter is not None:
                raw = getter(UPSTREAM_SOURCE, timeout)
            else:
                with httpx.Client(timeout=httpx.Timeout(timeout), follow_redirects=True) as http:
                    resp = http.get(UPSTREAM_SOURCE)
                    resp.raise_for_status()
                    raw = resp.json()
            snapshot = normalize_upstream(raw)
            if len(snapshot) < MIN_PLAUSIBLE_PROVIDERS:
                raise UpstreamFetchError("上游返回的供应商数量异常，已忽略本次结果")
            return snapshot
        except UpstreamFetchError:
            raise
        except Exception as exc:  # noqa: BLE001 - 网络/解析异常统一按"这次没成"处理
            last_error = exc
            logger_warning(f"上游目录拉取失败（第 {attempt}/{attempts} 次）：{type(exc).__name__}")
            if attempt < attempts:
                time.sleep(RETRY_BACKOFF_SECONDS * attempt)
    logger_warning(f"上游目录拉取最终失败：{type(last_error).__name__ if last_error else 'unknown'}")
    raise UpstreamFetchError(NEUTRAL_FETCH_ERROR)


def logger_warning(message: str) -> None:
    """轻量日志：本模块在 CLI/端点两处被调用，不依赖具体 logger 配置。"""
    try:
        import logging

        logging.getLogger(logger_name).warning(message)
    except Exception as exc:  # noqa: BLE001 - 日志失败不能影响同步结果
        print(f"[provider_sync] 日志写入失败：{type(exc).__name__}")


def load_cached_snapshot(path: Optional[Path] = None) -> Optional[Dict[str, UpstreamProvider]]:
    """读磁盘缓存；没有/损坏/过期结构一律返回 None（不编数据、不抛）。"""
    target = path or upstream_cache_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger_warning(f"缓存读取失败（忽略）：{type(exc).__name__}")
        return None
    providers = raw.get("providers") if isinstance(raw, Mapping) else None
    if not isinstance(providers, Mapping):
        return None
    snapshot = normalize_upstream(providers)
    return snapshot or None


def save_cached_snapshot(
    snapshot: Mapping[str, UpstreamProvider],
    path: Optional[Path] = None,
    fetched_at: Optional[str] = None,
) -> Path:
    """原子写法：先写 .tmp 再 os.replace，断电不会留下半个 JSON。"""
    target = path or upstream_cache_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "source": UPSTREAM_SOURCE,
        "fetched_at": fetched_at or _utc_now(),
        "count": len(snapshot),
        "providers": {pid: p.as_dict() for pid, p in snapshot.items()},
    }
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, target)
    return target


def cache_fetched_at(path: Optional[Path] = None) -> str:
    target = path or upstream_cache_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError) as exc:
        logger_warning(f"缓存时间戳读取失败（忽略）：{type(exc).__name__}")
        return ""
    return str(raw.get("fetched_at") or "") if isinstance(raw, Mapping) else ""


# ==========================================================================
# 三层合并
# ==========================================================================
def _overlay_index() -> Dict[str, str]:
    """别名 → 规范 id（上游常用官方 id，我们这边可能写成别名）。"""
    index: Dict[str, str] = {}
    for pid, entry in pc.PROVIDERS.items():
        index[pid] = pid
        for alias in entry.aliases:
            index[alias] = pid
    return index


def _our_addresses(entry: pc.ProviderEntry) -> List[str]:
    urls = entry.base_urls
    return [u.strip() for u in urls.values() if (u or "").strip()]


def _diff_for(entry: pc.ProviderEntry, up: UpstreamProvider) -> List[Dict[str, str]]:
    """覆盖层 vs 上游的字段级差异；覆盖层有值才比（空字段不比）。"""
    diffs: List[Dict[str, str]] = []
    ours_api = (entry.upstream.api or "").strip()
    our_urls = _our_addresses(entry)
    # 双站地址是我们人工维护的（上游只有一个 api，天然对不上），不比对，免得每次同步都喊
    if ours_api and up.api and ours_api != up.api and len(our_urls) <= 1:
        diffs.append({"id": entry.id, "field": "api", "ours": ours_api, "upstream": up.api})
    if entry.key_env and up.first_env and entry.key_env != up.first_env:
        diffs.append({"id": entry.id, "field": "env", "ours": entry.key_env, "upstream": up.first_env})
    if entry.docs_url and up.doc and entry.docs_url != up.doc:
        diffs.append({"id": entry.id, "field": "doc", "ours": entry.docs_url, "upstream": up.doc})
    return diffs


def _upstream_only_payload(up: UpstreamProvider, preference: str) -> Dict[str, Any]:
    """上游新增的供应商：能进下拉，但标 needs_review，分类/中文名留白不猜。"""
    base_urls = {"api": up.api} if up.api else {}
    return {
        "id": up.id,
        "name": up.name or up.id,
        "category": "",  # 待人工归类，不猜
        "base_urls": base_urls,
        "base_url": up.api,
        "requires_key": bool(up.env),
        "key_env": up.first_env,
        "docs_url": up.doc,
        "aliases": [],
        "address_source": "upstream",
        "upstream": {"api": up.api, "env": up.first_env, "npm": up.npm, "doc": up.doc},
        "overlay": {
            "zh_name": "",
            "category": "",
            "base_urls": {},
            "requires_key": bool(up.env),
            "requires_user_address": False,
            "notes": "",
        },
        "needs_review": True,
    }


def merge(
    upstream: Mapping[str, UpstreamProvider],
    preference: str = "auto",
) -> Dict[str, Any]:
    """三层合并：返回 {counts, added, changed, removed, providers, flags}。

    调用方拿到的是"该长什么样"，本函数**不改目录、不写磁盘**。
    """
    pref = pc.normalize_preference(preference)
    alias = _overlay_index()
    plausible = len(upstream) >= MIN_PLAUSIBLE_PROVIDERS

    added: List[Dict[str, Any]] = []
    changed: List[Dict[str, str]] = []
    removed: List[Dict[str, Any]] = []

    providers: List[Dict[str, Any]] = []
    for entry in pc.iter_entries():
        matched: Optional[UpstreamProvider] = None
        for key in entry.all_ids:
            if key in upstream:
                matched = upstream[key]
                break
        item = pc.entry_payload(entry, pref)
        item = dict(item)
        if matched is None:
            # 上游没这家：只在快照可信时才标"上游已删除"，绝不从目录里摘掉
            if plausible:
                item["removed_upstream"] = True
                removed.append({"id": entry.id, "name": entry.name})
        else:
            changed.extend(_diff_for(entry, matched))
        providers.append(item)

    for pid, up in upstream.items():
        canonical = alias.get(pid)
        if canonical is not None:
            continue
        added.append({"id": up.id, "name": up.name, "api": up.api, "model_count": up.model_count})
        providers.append(_upstream_only_payload(up, pref))

    return {
        "counts": {
            "upstream": len(upstream),
            "overlay": len(pc.PROVIDERS),
            "added": len(added),
            "changed": len(changed),
            "removed": len(removed),
            "merged": len(providers),
        },
        "added": added,
        "changed": changed,
        "removed": removed,
        "providers": providers,
    }


def merged_catalog(
    preference: str = "auto",
    snapshot: Optional[Mapping[str, UpstreamProvider]] = None,
) -> Dict[str, Any]:
    """给端点用：优先用传入快照，否则读磁盘缓存；两者都没有就是纯覆盖层目录。

    这里**不发网络请求**——拉取是同步任务（CLI / 手动触发）的事，
    请求路径只读现有结果，保证下拉永远秒开、离网可用。
    """
    snap = snapshot if snapshot is not None else load_cached_snapshot()
    if not snap:
        pref = pc.normalize_preference(preference)
        providers = [dict(pc.entry_payload(entry, pref)) for entry in pc.iter_entries()]
        return {
            "providers": providers,
            "sync": {
                "source": "overlay-only",
                "fetched_at": "",
                "cache_present": False,
                "counts": {
                    "upstream": 0,
                    "overlay": len(pc.PROVIDERS),
                    "added": 0,
                    "changed": 0,
                    "removed": 0,
                    "merged": len(providers),
                },
            },
        }
    report = merge(snap, preference)
    return {
        "providers": report["providers"],
        "sync": {
            "source": "cache",
            "fetched_at": cache_fetched_at(),
            "cache_present": True,
            "counts": report["counts"],
        },
    }


# ==========================================================================
# 同步任务（CLI 与手动端点共用）
# ==========================================================================
def sync(
    dry_run: bool = False,
    fetcher: Optional[Callable[[], Mapping[str, UpstreamProvider]]] = None,
    cache_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """拉上游 → 合并 → （非 dry-run 时）落盘缓存。

    失败时返回 ok=False + 中性文案，**目录一个字节都不动**。
    """
    started = _utc_now()
    try:
        snapshot = fetcher() if fetcher is not None else fetch_upstream()
    except UpstreamFetchError as exc:
        logger_warning("同步中止：上游不可达")
        return {
            "ok": False,
            "dry_run": dry_run,
            "source": UPSTREAM_SOURCE,
            "started_at": started,
            "error": str(exc) or NEUTRAL_FETCH_ERROR,
            "counts": None,
            "cache_written": False,
            "cache_present": (cache_path or upstream_cache_path()).exists(),
        }
    except Exception as exc:  # noqa: BLE001 - 任何意外都按"这次没成"处理，不破坏目录
        logger_warning(f"同步中止：{type(exc).__name__}")
        return {
            "ok": False,
            "dry_run": dry_run,
            "source": UPSTREAM_SOURCE,
            "started_at": started,
            "error": NEUTRAL_FETCH_ERROR,
            "counts": None,
            "cache_written": False,
            "cache_present": (cache_path or upstream_cache_path()).exists(),
        }

    report = merge(snapshot)
    cache_written = False
    if not dry_run:
        save_cached_snapshot(snapshot, path=cache_path, fetched_at=started)
        cache_written = True
    return {
        "ok": True,
        "dry_run": dry_run,
        "source": UPSTREAM_SOURCE,
        "started_at": started,
        "error": "",
        "counts": report["counts"],
        "added": report["added"],
        "changed": report["changed"],
        "removed": report["removed"],
        "cache_written": cache_written,
        "cache_present": (cache_path or upstream_cache_path()).exists(),
    }


def format_report(report: Mapping[str, Any]) -> str:
    """CLI 输出（人读）：先给计数，再分新增/变更/删除三类明细。"""
    lines: List[str] = []
    if not report.get("ok"):
        lines.append(f"同步失败：{report.get('error') or NEUTRAL_FETCH_ERROR}")
        return "\n".join(lines)
    counts = report.get("counts") or {}
    mode = "演练（不写缓存、不改目录）" if report.get("dry_run") else "已写入缓存"
    lines.append(f"上游来源：{report.get('source')}")
    lines.append(f"结果：{mode}")
    lines.append(
        "计数：上游 {upstream} 家 / 我们的覆盖层 {overlay} 家 / 新增 {added} / "
        "变更 {changed} / 删除标记 {removed} / 合并后 {merged}".format(
            upstream=counts.get("upstream", 0),
            overlay=counts.get("overlay", 0),
            added=counts.get("added", 0),
            changed=counts.get("changed", 0),
            removed=counts.get("removed", 0),
            merged=counts.get("merged", 0),
        )
    )
    added = report.get("added") or []
    if added:
        preview = ", ".join(str(a.get("id")) for a in added[:10])
        lines.append(f"新增（标 needsReview，分类待人工补齐）：{preview}{' …' if len(added) > 10 else ''}")
    changed = report.get("changed") or []
    if changed:
        for d in changed[:10]:
            lines.append(
                "变更：{id}.{field} 我们的={ours} 上游={upstream}（覆盖层不覆盖，只记录）".format(
                    id=d.get("id"), field=d.get("field"),
                    ours=d.get("ours") or "(空)", upstream=d.get("upstream") or "(空)",
                )
            )
        if len(changed) > 10:
            lines.append(f"变更：另有 {len(changed) - 10} 条")
    removed = report.get("removed") or []
    if removed:
        preview = ", ".join(str(r.get("id")) for r in removed[:10])
        lines.append(f"上游已删除（仅标记 removedUpstream，条目保留）：{preview}{' …' if len(removed) > 10 else ''}")
    return "\n".join(lines)

"""_cluster_aggregator.py — L2 aggregator shared logic (migrated from ProseForge)."""
from typing import Callable, List


def _status_to_score(status: str) -> int:
    s = (status or "PASS").upper()
    if s == "PASS":
        return 100
    if s in ("WARN", "WARNING", "NEED_REVISION"):
        return 60
    if s in ("FAIL", "BLOCK", "BLOCKED"):
        return 30
    return 80


def _normalize_status(s: str) -> str:
    s = (s or "PASS").upper()
    if s == "PASS":
        return "PASS"
    if s in ("FAIL", "BLOCK", "BLOCKED"):
        return "FAIL"
    return "WARNING"


def _run_subcheck(name: str, fn: Callable, *args, **kwargs) -> dict:
    try:
        raw = fn(*args, **kwargs)
        if isinstance(raw, tuple):
            raw = raw[0]
        if not isinstance(raw, dict):
            raw = {"status": "PASS"}
        raw.setdefault("guard", name)
        return raw
    except Exception as e:
        return {
            "guard": name, "status": "WARNING", "error": str(e),
            "findings": [{"code": f"{name}_CRASH", "message": f"子检测 {name} 异常: {e}", "severity": "WARN"}],
            "score": 60,
        }


def aggregate_cluster(cluster_name: str, sub_results: List[dict], chapter_no: int, metrics: dict = None) -> dict:
    sub_results = [r for r in sub_results if r is not None]
    sub_scores, sub_statuses, flags, issues = {}, {}, [], []
    for r in sub_results:
        name = r.get("guard", "?")
        status = _normalize_status(r.get("status"))
        sub_statuses[name] = status
        score = r.get("score")
        if score is None:
            score = _status_to_score(status)
        sub_scores[name] = score
        for f in r.get("flags", []) or []:
            if isinstance(f, dict):
                f = dict(f); f.setdefault("source", name); flags.append(f)
        for f in r.get("findings", []) or []:
            if isinstance(f, dict):
                f = dict(f); f.setdefault("source", name); flags.append(f)
        for i in r.get("issues", []) or []:
            if isinstance(i, dict):
                i = dict(i); i.setdefault("source", name); issues.append(i)
    if any(s == "FAIL" for s in sub_statuses.values()):
        overall_status = "FAIL"
    elif any(s == "WARNING" for s in sub_statuses.values()):
        overall_status = "WARNING"
    else:
        overall_status = "PASS"
    overall_score = (sum(sub_scores.values()) // len(sub_scores)) if sub_scores else 100
    out = {"guard": cluster_name, "status": overall_status, "score": overall_score,
           "flags": flags, "issues": issues, "sub_scores": sub_scores,
           "sub_statuses": sub_statuses, "_guards_raw": sub_results, "chapter_no": chapter_no}
    if metrics:
        out["metrics"] = metrics
    return out


def safe_run(name: str, fn: Callable, *args, **kwargs) -> dict:
    return _run_subcheck(name, fn, *args, **kwargs)

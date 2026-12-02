"""ranking_source_dryrun.py — 平台适配器 dry-run CLI（健康门第一道）。

用法：
    cd backend
    python -m scripts.ranking_source_dryrun --platform qimao --list hot_date --gender male
    python -m scripts.ranking_source_dryrun --platform qimao --list hot_date --all-genders
    python -m scripts.ranking_source_dryrun --platform jjwxc --list totalpoints

做什么：
1. 实机拉一次榜单（只读公开页）；
2. 按健康门口径出报告：条目数 / 书名·作者·排名完整率 / 字数·热度覆盖率 / 重复书 / 占位书；
3. 原始响应存 fixture（backend/tests/fixtures/ranking_sources/<platform>/），供离线 replay 测试；
4. 结果写入 ranking_source_status.json（实机通过即 active；ok_streak 为调度稳定性遥测）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.ranking_sources import jjwxc as jjwxc_adapter  # noqa: E402
from app.services.ranking_sources import qimao, record_dryrun  # noqa: E402

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "ranking_sources"

_UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def _save_fixture(platform: str, list_key: str, gender: str, raw_html: str) -> Path:
    d = FIXTURE_ROOT / platform
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{list_key}_{gender}.html"
    p.write_text(raw_html, encoding="utf-8")
    return p


def run_qimao(list_key: str, gender: str, *, save_fixture: bool = True) -> bool:
    import httpx

    channel = {"male": "boy", "female": "girl"}[gender]
    routes = {"hot_date": ("hot", "date"), "hot_month": ("hot", "month"),
              "new_date": ("new", "date"), "collect_date": ("collect", "date"),
              "update_date": ("update", "date")}
    if list_key not in routes:
        print(f"[SKIP] 七猫未登记榜单元型: {list_key}")
        return False
    list_type, period = routes[list_key]
    url = f"https://www.qimao.com/paihang/{channel}/{list_type}/{period}/"
    resp = httpx.get(url, headers=_UA, timeout=15.0, follow_redirects=True)
    if resp.status_code != 200:
        print(f"[FAIL] {url} -> HTTP {resp.status_code}")
        record_dryrun("qimao", ok=False, list_key=list_key, notes=f"HTTP {resp.status_code}")
        return False

    try:
        books = qimao.parse_fixture(resp.text)
    except Exception as exc:  # noqa: BLE001 — CLI 兜底，报告而非崩溃
        print(f"[FAIL] 解析异常: {exc}")
        record_dryrun("qimao", ok=False, list_key=list_key, notes=f"parse error: {exc}")
        return False

    n = len(books)
    name_ok = sum(1 for b in books if b.get("name"))
    author_ok = sum(1 for b in books if b.get("author"))
    rank_ok = sum(1 for b in books if b.get("rank"))
    words_ok = sum(1 for b in books if b.get("words"))
    heat_ok = sum(1 for b in books if b.get("heat"))
    names = [b["name"] for b in books]
    dupes = n - len(set(names))
    placeholders = sum(1 for b in books if (b.get("name") or "").strip() in ("未知书名", "未知", ""))

    # 健康门口径：解析率 ≥90%，单榜 ≥10 本，书名/作者/排名 100%，字数/热度 ≥60% 或明确为 null
    checks = {
        "单榜≥10本": n >= 10,
        "书名100%": n > 0 and name_ok == n,
        "作者100%": n > 0 and author_ok == n,
        "排名100%": n > 0 and rank_ok == n,
        "字数≥60%或全null": n == 0 or words_ok / n >= 0.6 or words_ok == 0,
        "热度≥60%或全null": n == 0 or heat_ok / n >= 0.6 or heat_ok == 0,
        "0重复书": dupes == 0,
        "0占位书": placeholders == 0,
    }
    parse_rate = (name_ok / n) if n else 0.0
    ok = all(checks.values())

    print(f"\n=== 七猫 dry-run: {list_key} / {gender} ===")
    print(f"URL: {url} -> HTTP {resp.status_code}")
    print(f"条目: {n} | 书名 {name_ok}/{n} | 作者 {author_ok}/{n} | 排名 {rank_ok}/{n} | 字数 {words_ok}/{n} | 热度 {heat_ok}/{n} | 重复 {dupes}")
    for b in books[:3]:
        print(f"  #{b['rank']} {b['name']} / {b['author']} / {b.get('category') or '-'} / {b.get('status') or '-'} / 热度 {b.get('heat')}")
    for k, v in checks.items():
        print(f"  [{'PASS' if v else 'FAIL'}] {k}")
    verdict = "PASS" if ok else "FAIL"
    print(f"结论: {verdict}（ok_streak 见 status 文件）")

    if save_fixture:
        fp = _save_fixture("qimao", list_key, gender, resp.text)
        meta = fp.with_suffix(".meta.json")
        meta.write_text(json.dumps({
            "url": url, "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "items": n, "ok": ok,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"fixture: {fp}")

    record_dryrun("qimao", ok=ok, parse_rate=parse_rate, sample_count=n,
                  list_key=list_key, notes="; ".join(k for k, v in checks.items() if not v))
    return ok


JJWXC_ROUTES = {"totalpoints": 7, "qianzi": 21, "finish_quan": 22}


def run_jjwxc(list_key: str) -> bool:
    import httpx

    if list_key not in JJWXC_ROUTES:
        print(f"[SKIP] 晋江未登记/未验证榜单元型: {list_key}")
        return False
    url = f"https://www.jjwxc.net/topten.php?orderstr={JJWXC_ROUTES[list_key]}"
    resp = httpx.get(url, headers=_UA, timeout=20.0, follow_redirects=True)
    if resp.status_code != 200:
        print(f"[FAIL] {url} -> HTTP {resp.status_code}")
        record_dryrun("jjwxc", ok=False, list_key=list_key, notes=f"HTTP {resp.status_code}")
        return False
    resp.encoding = "gb18030"
    books = jjwxc_adapter.parse_fixture(resp.text)
    n = len(books)
    name_ok = sum(1 for b in books if b.get("name"))
    author_ok = sum(1 for b in books if b.get("author"))
    dupes = n - len({b["name"] for b in books})
    checks = {
        "单榜≥10本": n >= 10,
        "书名100%": n > 0 and name_ok == n,
        "作者100%": n > 0 and author_ok == n,
        "0重复书": dupes == 0,
    }
    ok = all(checks.values())
    print(f"\n=== 晋江 dry-run: {list_key} ===")
    print(f"URL: {url} -> HTTP {resp.status_code} | 条目 {n} | 书名 {name_ok}/{n} | 作者 {author_ok}/{n} | 重复 {dupes}")
    for b in books[:3]:
        print(f"  #{b['rank']} {b['name']} / {b['author']} / {b.get('category')} / 积分 {b.get('heat')}")
    for k, v in checks.items():
        print(f"  [{'PASS' if v else 'FAIL'}] {k}")
    fp = _save_fixture("jjwxc", list_key, "female", resp.text)
    print(f"fixture: {fp}")
    record_dryrun("jjwxc", ok=ok, parse_rate=(name_ok / n) if n else 0.0, sample_count=n, list_key=list_key,
                  notes="; ".join(k for k, v in checks.items() if not v))
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description="榜单来源 dry-run（健康门第一道）")
    ap.add_argument("--platform", default="qimao", choices=["qimao", "jjwxc"])
    ap.add_argument("--list", default="hot_date", help="榜单元型 list_key")
    ap.add_argument("--gender", default="male", choices=["male", "female"])
    ap.add_argument("--all-genders", action="store_true", help="男频+女频各跑一次")
    args = ap.parse_args()

    if args.platform == "jjwxc":
        return 0 if run_jjwxc(args.list) else 1
    genders = ["male", "female"] if args.all_genders else [args.gender]
    results = [run_qimao(args.list, g) for g in genders]
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

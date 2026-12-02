# -*- coding: utf-8 -*-
"""measure_prose_baseline.py — 复算质感守卫的阈值基线

守卫里那几个数（抽象词 中位 0.83 / p99 3.91、套话 p99 0.44、空洞总结句 中位 1% / 最大 29%）
不是拍脑袋来的，是从本地真实语料量的：`novel_assistant.db` 里已入库章节正文。
词表或阈值改了，就跑这个脚本重算，别手改常量。

用法：
    python scripts/measure_prose_baseline.py            # 全量语料
    python scripts/measure_prose_baseline.py --sample 500
    python scripts/measure_prose_baseline.py --check    # 只与代码里的常量比对，不一致退出码 1
"""
from __future__ import annotations

import random
import re
import statistics
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.services.guards.human_texture_quality import (  # noqa: E402
    ABSTRACT_FAIL,
    ABSTRACT_WARN,
    ABSTRACT_WORDS,
    CLICHE_FAIL,
    CLICHE_PATTERNS,
    CLICHE_WARN,
    CORPUS_ABSTRACT_P99,
    EMPTY_SUMMARY_WARN,
)

NOVEL_DB = BACKEND / "data" / "novel_assistant.db"
MIN_CHAPTER_CHARS = 800
_SENT = re.compile(r"[。！？…；\n]+")
_CONC = re.compile(
    r"[0-9０-９]+|秒|分钟|小时|天|夜|章|元|块|斤|米|楼|门|窗|街|路|房|桌|刀|枪|车|"
    r"水|饭|纸|钱|字|号|层|箱|袋|瓶|根|张"
)
_ACT = re.compile(
    r"(说|问|答|喊|叫|走|跑|打|砍|劈|推|拉|拿|放|看|听|闻|摸|握|抓|踢|砸|翻|爬|跪|站|坐|转身|抬手)"
)


def _quantiles(vals):
    v = sorted(vals)
    def q(p):
        return v[int(p * (len(v) - 1))]
    return {"median": statistics.median(v), "p90": q(0.90), "p99": q(0.99), "max": v[-1]}


def measure(chapters):
    ab, cl, em = [], [], []
    for t in chapters:
        kt = max(len(t) / 1000, 1e-9)
        ab.append(sum(t.count(w) for w in ABSTRACT_WORDS) / kt)
        cl.append(sum(len(re.findall(p, t)) for p, _ in CLICHE_PATTERNS) / kt)
        S = [s.strip() for s in _SENT.split(t) if len(s.strip()) >= 6]
        if S:
            empty = [s for s in S if not _CONC.search(s) and not _ACT.search(s) and any(w in s for w in ABSTRACT_WORDS)]
            em.append(len(empty) / len(S))
    return {"abstract": _quantiles(ab), "cliche": _quantiles(cl), "empty_summary": _quantiles(em)}


def main() -> int:
    args = sys.argv[1:]
    check = "--check" in args
    sample = None
    if "--sample" in args:
        i = args.index("--sample")
        if i + 1 < len(args):
            sample = int(args[i + 1])

    if not NOVEL_DB.exists():
        print(f"[ERR] 找不到语料库 {NOVEL_DB}")
        return 1
    conn = sqlite3.connect(f"file:{NOVEL_DB}?mode=ro", uri=True)
    rows = [r[0] for r in conn.execute("SELECT content FROM chapters").fetchall() if r[0] and len(r[0]) >= MIN_CHAPTER_CHARS]
    conn.close()
    if not rows:
        print("[ERR] 语料为空（章节正文未入库）")
        return 1
    if sample and sample < len(rows):
        random.seed(7)
        rows = random.sample(rows, sample)
    total_chars = sum(len(t) for t in rows)
    m = measure(rows)

    print(f"语料：{len(rows)} 章 / {total_chars / 10000:.1f} 万字")
    print(f"  抽象词/千字      中位 {m['abstract']['median']:.2f}  p90 {m['abstract']['p90']:.2f}  p99 {m['abstract']['p99']:.2f}  max {m['abstract']['max']:.2f}")
    print(f"  设定腔套话/千字   中位 {m['cliche']['median']:.2f}  p90 {m['cliche']['p90']:.2f}  p99 {m['cliche']['p99']:.2f}  max {m['cliche']['max']:.2f}")
    print(f"  空洞总结句占比    中位 {m['empty_summary']['median']:.0%}  p90 {m['empty_summary']['p90']:.0%}  p99 {m['empty_summary']['p99']:.0%}  max {m['empty_summary']['max']:.0%}")
    print(f"\n代码里的常量：抽象 warn {ABSTRACT_WARN} / fail {ABSTRACT_FAIL}（p99 常量 {CORPUS_ABSTRACT_P99}）"
          f"｜套话 warn {CLICHE_WARN} / fail {CLICHE_FAIL}｜空洞句 warn {EMPTY_SUMMARY_WARN:.0%}")

    drift = []
    # 阈值必须始终 ≥ 真人 p99 的 2 倍：低于这条就会把正常写作判成垃圾
    if ABSTRACT_WARN < m["abstract"]["p99"] * 2:
        drift.append(f"ABSTRACT_WARN {ABSTRACT_WARN} 低于真人 p99 的 2 倍（{m['abstract']['p99'] * 2:.2f}）")
    if CLICHE_WARN < m["cliche"]["p99"] * 2:
        drift.append(f"CLICHE_WARN {CLICHE_WARN} 低于真人 p99 的 2 倍（{m['cliche']['p99'] * 2:.2f}）")
    if abs(CORPUS_ABSTRACT_P99 - m["abstract"]["p99"]) > max(0.5, m["abstract"]["p99"] * 0.2):
        drift.append(f"CORPUS_ABSTRACT_P99 常量 {CORPUS_ABSTRACT_P99} 与实测 {m['abstract']['p99']:.2f} 偏差过大")
    if drift:
        for d in drift:
            print(f"[DRIFT] {d}")
        return 1 if check else 0
    print("[OK] 阈值仍在「不误伤真人写作」的安全侧")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""backfill_text_samples.py — 给存量拆书记录补齐「原文样本 / 文风量化」

为什么需要：这两个字段是 V26.10 才加进 cov 的，此前拆过的书永远没有原文样本，
仿写时下游拿不到一句真原文。补齐是纯算术（不调模型、不重拆、不升 DECON_CACHE_VER）。

正文从哪来：拆书不把全文写进 coverage，但整本正文一直在 novel_assistant.db，
cov.novel_id 就指向它。取 `f"{title}\\n\\n{content}"` 按章号拼接，与
`novel_database.get_novel_full_text()` 同一套口径。

对不上怎么办（这是本脚本的全部难点）：
- 现在库里的长度 == 拆书时记录的 chars → 精确窗口，直接用。
- 现在比拆书时长（事后补下过章、或老版本拆的是节选）→ 只取前 `chars` 字，
  并写 `sample_origin="head"`：样本仍是这本书的真原文，只是窗口形状不同。
- 现在比拆书时短（正文被删过/换过）→ **跳过并列明原因**。宁可没有样本，
  也不能拿半截文本算出文风量化再宣称它描述的是拆书时那版。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.services.text_sample_picker import compute_style_stats, pick_text_samples  # noqa: E402

APP_DB = BACKEND / "data" / "app.db"
NOVEL_DB = BACKEND / "data" / "novel_assistant.db"
INCUB_DB = BACKEND / "data" / "incubation.db"

# 精确判定容差：拼接口径若有十几个字的水印/标题差异，视为同一窗口
EXACT_TOLERANCE = 0.02


def _load_full_text(novel_conn: sqlite3.Connection, novel_id: str) -> str:
    rows = novel_conn.execute(
        "SELECT title, content FROM chapters WHERE novel_id = ?"
        " ORDER BY chapter_number ASC",
        (novel_id,),
    ).fetchall()
    return "\n\n".join(f"{t}\n\n{c}" for t, c in rows)


def _decide(reported: int, current: int) -> tuple[str, str]:
    """(mode, detail)：mode ∈ exact / head / skip。"""
    if not reported or reported <= 0:
        return "skip", "coverage 没有可信的 chars"
    if current == 0:
        return "skip", "本地无留存正文"
    if current < reported * (1 - EXACT_TOLERANCE):
        return "skip", f"本地正文只剩 {current} 字 < 拆书时 {reported} 字（数据缩了，不可复原）"
    if current <= reported * (1 + EXACT_TOLERANCE):
        return "exact", ""
    return "head", f"本地已扩至 {current} 字，取拆书时前 {reported} 字窗口"


def backfill(dry_run: bool = True) -> tuple[list[dict], dict]:
    app = sqlite3.connect(str(APP_DB))
    app.row_factory = sqlite3.Row
    novel = sqlite3.connect(str(NOVEL_DB))

    report: list[dict] = []
    patched: dict[str, dict] = {}   # book_id -> {text_samples, style_stats, sample_origin}

    for row in app.execute(
        "SELECT book_id, name, coverage_json FROM deconstruct_results"
    ).fetchall():
        book_id, name, cov_json = row["book_id"], row["name"], row["coverage_json"]
        try:
            cov = json.loads(cov_json) if cov_json else {}
        except json.JSONDecodeError as e:
            report.append({"book": name, "mode": "skip", "detail": f"coverage_json 解析失败: {e}"})
            continue

        if cov.get("text_samples") and cov.get("style_stats"):
            # decon 行本身已补齐，但素材卡快照可能还缺（卡片是加卡那一刻的拷贝，
            # 且可能被回滚到补齐前的版本）→ 照样进 patched，供卡片同步用
            payload = {
                "text_samples": cov["text_samples"],
                "style_stats": cov["style_stats"],
                "sample_origin": cov.get("sample_origin"),
                "sample_origin_note": cov.get("sample_origin_note"),
            }
            patched[book_id] = payload
            report.append({"book": name, "mode": "已有", "detail": "decon 行已补齐，仅检查卡片"})
            continue

        novel_id = cov.get("novel_id")
        if not novel_id:
            report.append({"book": name, "mode": "skip", "detail": "coverage 无 novel_id，取不到正文"})
            continue

        text = _load_full_text(novel, novel_id)
        # 口径 P0：cov.chars 现为规范化字数（去缩进/空行，< 原始长度），窗口复原必须用
        # 原始长度 chars_raw；存量记录没有该字段、当年 chars 就是原始长度 → 兼容回退
        _raw_chars = int(cov.get("chars_raw") or cov.get("chars") or 0)
        mode, detail = _decide(_raw_chars, len(text))
        if mode == "skip":
            report.append({"book": name, "mode": "skip", "detail": detail})
            continue

        window = text if mode == "exact" else text[:_raw_chars]
        samples = pick_text_samples(window)
        stats = compute_style_stats(window)
        payload = {
            "text_samples": samples,
            "style_stats": stats,
            # 口径来源必须留在数据里：head 窗口不是拆书时那段，展示层要如实标注
            "sample_origin": mode,
            "sample_origin_note": detail,
        }
        patched[book_id] = payload
        report.append({
            "book": name, "mode": mode,
            "detail": (detail + "；" if detail else "") + f"样本 {len(samples)} 条 / 覆盖 {stats.get('chars')} 字",
        })

        if not dry_run:
            cov.update(payload)
            app.execute(
                "UPDATE deconstruct_results SET coverage_json = ? WHERE book_id = ?",
                (json.dumps(cov, ensure_ascii=False), book_id),
            )

    novel.close()
    if not dry_run:
        app.commit()
    app.close()
    return report, patched


def patch_source_cards(patched: dict[str, dict], dry_run: bool = True) -> list[str]:
    """孵化素材卡里的 coverage 是拆书时的快照，不跟着改的话 UI 仍看不到样本。"""
    if not patched or dry_run:
        return []
    touched: list[str] = []
    inc = sqlite3.connect(str(INCUB_DB))
    for pid, data in inc.execute(
        "SELECT project_id, data FROM incubation_projects WHERE length(data) > 100"
    ).fetchall():
        try:
            proj = json.loads(data)
        except json.JSONDecodeError as e:
            print(f"  ! 项目 {pid} 解析失败，未改动: {e}")
            continue
        cards = ((proj.get("ai_content") or {}).get("source_cards")) or []
        changed = 0
        for card in cards:
            if card.get("type") != "book_analysis":
                continue
            payload = patched.get(str(card.get("book_id") or ""))
            if not payload:
                continue
            cov = card.get("coverage")
            if not isinstance(cov, dict) or not cov:
                continue   # ranking 卡的 coverage 是空的，不无中生有
            if cov.get("text_samples"):
                continue
            cov.update(payload)
            changed += 1
        if changed:
            inc.execute(
                "UPDATE incubation_projects SET data = ? WHERE project_id = ?",
                (json.dumps(proj, ensure_ascii=False), pid),
            )
            touched.append(f"{pid}（{changed} 张卡）")
    inc.commit()
    inc.close()
    return touched


def main() -> int:
    dry_run = "--apply" not in sys.argv
    if dry_run:
        print("== 演练模式（未写库）：加 --apply 才真正写入 ==\n")
    report, patched = backfill(dry_run=dry_run)
    for r in report:
        print(f"  {r['mode']:6} 《{r['book']}》 {r['detail']}")
    print(f"\n可补齐 {len(patched)} 本 / 共 {len(report)} 条拆书记录")
    if dry_run:
        print("（演练模式未写入素材卡）")
    else:
        touched = patch_source_cards(patched, dry_run=False)
        print(f"素材卡同步更新：{touched or '无'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

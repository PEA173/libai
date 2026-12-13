#!/usr/bin/env python3
"""从 review_angles.json 生成 6 份共用审读契约的 SKILL.md。

设计边界：运行时仍然只读 SKILL.md（SKILL.md 是唯一事实源），本脚本只收敛
「维护侧」的重复——视角、5 条检查项、JSON 契约、审读判据各只写一次。
review_chief_editor / review_de_ai 是独立契约，不在此脚本管辖范围。

用法：
    python scripts/skills/gen_review_prompts.py            # 写盘
    python scripts/skills/gen_review_prompts.py --check    # 只比对，漂移退出码 1
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent.parent
DATA_FILE = SCRIPT_DIR / "review_angles.json"
SKILLS_DIR = ROOT / "skills"

REVIEW_CRITERION = (
    "审读判据：区分事实性问题与读感问题；猜测不冒充事实；原文证据不足时不编造解释；"
    "没有具体依据不凑问题；检查项只作提醒，不按项数凑缺陷。"
)

REVIEW_CONTRACT = """请以JSON格式返回：
{
    "score": 0-100的整数,
    "status": "PASS/WARNING/FAIL",
    "findings": [
        {"level": "info/warning/fail", "message": "描述", "evidence": "引用原文", "suggestion": "建议"}
    ]
}"""


def render(angle: dict) -> str:
    checks = "\n".join(f"{i}. {item}" for i, item in enumerate(angle["checks"], 1))
    frontmatter = "\n".join([
        "---",
        f"name: {angle['id']}",
        f"display_name: {angle['display_name']}",
        f"description: {angle['description']}",
        "keywords:",
        "agent_visible: true",
        "source: builtin",
        f"origin_prompt: {angle['id']}",
        "version: 1.0.0",
        "---",
        "",
        "",
    ])
    body = (
        f"你是一位专业的长篇小说{angle['role']}审读编辑。"
        f"请检查以下章节内容的{angle['focus']}，关注：\n"
        f"{checks}\n\n"
        f"{REVIEW_CRITERION}\n\n"
        f"{REVIEW_CONTRACT}\n"
    )
    return frontmatter + body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只比对不写盘，漂移退出 1")
    args = parser.parse_args()

    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    ids = [angle["id"] for angle in data["angles"]]
    if len(ids) != len(set(ids)):
        print("review_angles.json 存在重复 id", file=sys.stderr)
        return 1

    problems: list[str] = []
    for angle in data["angles"]:
        if len(angle.get("checks", [])) != 5:
            problems.append(f"{angle['id']}: 检查项必须是 5 条")
            continue
        path = SKILLS_DIR / angle["id"] / "SKILL.md"
        wanted = render(angle)
        if args.check:
            if not path.exists():
                problems.append(f"{angle['id']}: 技能文件缺失 {path}")
                continue
            actual = path.read_text(encoding="utf-8")
            if actual != wanted:
                diff = "".join(difflib.unified_diff(
                    actual.splitlines(True), wanted.splitlines(True),
                    fromfile=str(path.relative_to(ROOT)), tofile="generated",
                ))
                problems.append(f"{angle['id']}:\n{diff}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(wanted, encoding="utf-8")
            print("wrote", path.relative_to(ROOT))

    if problems:
        print("DRIFT DETECTED:\n" + "\n".join(problems), file=sys.stderr)
        return 1
    print("OK: 6 份审稿技能与单一数据源一致" if args.check else "DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

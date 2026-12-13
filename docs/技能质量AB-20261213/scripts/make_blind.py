"""生成盲评包：把 A/B/B' 输出匿名成 1/2/3，映射表单独落盘。

评分者只读 blind/ 下的匿名文件；mapping.json 在评分完成前不打开。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
RAW = BASE / "raw"
BLIND = BASE / "blind"
CASES = BASE / "cases.jsonl"
VERSIONS = ("A", "B", "B'")


def main() -> None:
    BLIND.mkdir(exist_ok=True)
    cases = [json.loads(l) for l in CASES.read_text(encoding="utf-8").splitlines() if l.strip()]
    rng = random.Random(20261213)
    mapping: dict[str, dict] = {}
    items: list[dict] = []
    for case in cases:
        gate = "gate1b" if case.get("persona") else "gate1"
        versions = ["A", "B"]
        if not case.get("persona"):
            versions.append("B'")
        labels = ["1", "2", "3"][: len(versions)]
        rng.shuffle(labels)
        assign = dict(zip(versions, labels))
        mapping[case["id"]] = {"assign": assign, "skill": case["skill"], "case": case["case"]}
        for version in versions:
            src_dir = "gate2" if version == "B'" else gate
            src = RAW / src_dir / case["id"] / f"{version}.txt"
            if not src.exists():
                continue
            label = assign[version]
            dst = BLIND / f"{case['id']}__{label}.txt"
            dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
            items.append({
                "id": case["id"], "label": label, "skill": case["skill"],
                "case": case["case"], "kind": case.get("kind", ""),
                "expect_json": case.get("expect_json", False),
                "file": str(dst.relative_to(BASE)),
            })
    (BLIND / "items.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    (BASE / "mapping.json").write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"blind items={len(items)} mapping={len(mapping)}")


if __name__ == "__main__":
    main()

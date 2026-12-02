"""T-337 一次性：生成产品内置技能清单 skills/.builtin_manifest.json。"""
import json
from pathlib import Path

root = Path(__file__).resolve().parents[2] / "skills"
ids = sorted(
    p.name for p in root.iterdir()
    if p.is_dir() and not p.name.startswith(".") and p.name != "_learned"
    and (p / "SKILL.md").exists()
)
data = {
    "note": (
        "Product-shipped skills. These can never be deleted (only disabled and "
        "restored); user-created skills are not listed here and can be deleted."
    ),
    "count": len(ids),
    "ids": ids,
}
(root / ".builtin_manifest.json").write_text(
    json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
print(len(ids))

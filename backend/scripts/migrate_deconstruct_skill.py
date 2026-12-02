# -*- coding: utf-8 -*-
"""T-227：拆书三份旧配置 → 一个技能两个阶段的一次性迁移（默认 --dry-run）。

搬什么：
  skills/l1_system/SKILL.md       正文 → skills/deconstruct/stage1.md
  skills/l2_system/SKILL.md       正文 → skills/deconstruct/stage2.md
  skills/deconstruct_prompt/SKILL.md  旧统一入口，只登记进 meta.json，不搬正文

纪律：
  - 正文保真：stage 文件内容 = 旧技能正文（逐字），不重新排版、不丢用户改动
  - 旧目录**保留不删**（兼容期读旧键仍逐字相等）
  - 目标已存在且非空时默认不动（避免覆盖新结构里的手工修改），要覆盖必须 --force
  - 默认 dry-run：只打印计划，不写任何文件

用法：
  python backend/scripts/migrate_deconstruct_skill.py                 # dry-run（默认）
  python backend/scripts/migrate_deconstruct_skill.py --apply         # 真正写
  python backend/scripts/migrate_deconstruct_skill.py --apply --force # 覆盖已有 stage 文件
  python backend/scripts/migrate_deconstruct_skill.py --skills-root <dir>   # 指定技能根（测试/临时副本）
"""
import argparse
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

SKILL_ID = "deconstruct"
MIGRATIONS = (
    ("stage1", "l1_system", "判断商业结构"),
    ("stage2", "l2_system", "拆到章节"),
)
LEGACY_UNIFIED = "deconstruct_prompt"


def _read_body(path: Path) -> str:
    """剥 frontmatter，返回正文（与 prompt_registry/get_prompt 同一解析口径）。"""
    from app.core.prompt_registry import _read_skill_body

    if not path.exists():
        return ""
    return (_read_skill_body(path) or "").strip()


def default_skills_root() -> Path:
    from app.core import paths

    return Path(paths.SKILLS_ROOT)


def _new_meta(skills_root: Path) -> dict:
    """有仓库模板就抄模板里的阶段元信息，没有就按最小字段生成。"""
    template = default_skills_root() / SKILL_ID / "meta.json"
    legacy_keys = {"stage1": ["l1_system", LEGACY_UNIFIED], "stage2": ["l2_system", LEGACY_UNIFIED]}
    if template.exists():
        try:
            meta = json.loads(template.read_text(encoding="utf-8"))
            if isinstance(meta, dict) and meta.get("stages"):
                return meta
        except Exception as e:
            print(f"  ! 模板 meta.json 解析失败，改用最小字段: {e}")
    return {
        "name": SKILL_ID,
        "display_name": "拆书（商业判断 · 逐章拆解）",
        "version": "2.0.0",
        "entry": "SKILL.md",
        "shared": "shared.md",
        "stages": [
            {"id": stage, "file": f"{stage}.md", "name": name, "legacy_keys": legacy_keys[stage]}
            for stage, _legacy, name in MIGRATIONS
        ],
    }


def plan(skills_root: Path, force: bool) -> list:
    """生成迁移计划：[(动作, 源, 目标, 正文)]。"""
    target_dir = skills_root / SKILL_ID
    steps = []
    for stage, legacy_key, _name in MIGRATIONS:
        src = skills_root / legacy_key / "SKILL.md"
        dst = target_dir / f"{stage}.md"
        body = _read_body(src)
        if not body:
            steps.append(("skip-源缺失", src, dst, ""))
        elif dst.exists() and not force:
            steps.append(("skip-目标已存在", src, dst, body))
        else:
            steps.append(("write", src, dst, body))
    meta_path = target_dir / "meta.json"
    steps.append(("write" if (force or not meta_path.exists()) else "skip-目标已存在",
                  skills_root / LEGACY_UNIFIED / "SKILL.md", meta_path, ""))
    return steps


def run(skills_root: Path, apply: bool, force: bool) -> int:
    mode = "APPLY" if apply else "DRY-RUN"
    print(f"[T-227] 拆书配置收敛迁移 [{mode}]")
    print(f"  技能根: {skills_root}")
    target_dir = skills_root / SKILL_ID
    steps = plan(skills_root, force)

    written = 0
    for action, src, dst, body in steps:
        if action != "write":
            print(f"  - {action}: {dst}")
            continue
        if not apply:
            print(f"  - 将写入: {dst}  ({len(body)} 字符)" if body else f"  - 将写入: {dst}")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.suffix == ".json":
            dst.write_text(json.dumps(_new_meta(skills_root), ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
        else:
            dst.write_text(_first_line_safe(body), encoding="utf-8")
        written += 1
        size = f"{len(body)} 字符" if body else "阶段元信息"
        print(f"  [写入] {dst}  ({size})")

    print("  旧配置目录（保留不删，兼容期读取仍逐字相等）:")
    for key in ("l1_system", "l2_system", LEGACY_UNIFIED):
        p = skills_root / key / "SKILL.md"
        print(f"    {'[在]' if p.exists() else '[缺]'} {p}")
    if apply:
        print(f"  完成：写入 {written} 个文件；target={target_dir}")
    else:
        print("  完成：DRY-RUN，未改动任何文件（加 --apply 真正写入）")
    return 0


def _first_line_safe(body: str) -> str:
    """正文逐字落盘：只在末尾补一个换行（不改任何已有字符）。"""
    return body if body.endswith("\n") else body + "\n"


def main(argv=None) -> int:
    try:  # Windows 控制台默认 GBK，中文/符号打不出来会抛 UnicodeEncodeError
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception as e:
        print(f"  ! stdout 改 utf-8 失败（不影响迁移）: {e}")
    ap = argparse.ArgumentParser(description="拆书三份旧配置 → 一个技能两个阶段")
    ap.add_argument("--apply", action="store_true", help="真正写文件（默认 dry-run）")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划（默认行为）")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的 stage/meta 文件")
    ap.add_argument("--skills-root", default=None, help="技能根目录（默认 paths.SKILLS_ROOT）")
    args = ap.parse_args(argv)
    apply = bool(args.apply) and not bool(args.dry_run)
    root = Path(args.skills_root) if args.skills_root else default_skills_root()
    if not root.exists():
        print(f"  ! 技能根不存在: {root}")
        return 2
    return run(root, apply, args.force)


if __name__ == "__main__":
    raise SystemExit(main())

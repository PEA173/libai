"""修复「分支 ref 被截断」导致的 HEAD 失效。

症状（本项目已发生三次）：
  git status 把全仓文件显示成 A（新增），git log 报
  fatal: your current branch appears to be broken
  fatal: ambiguous argument 'HEAD': unknown revision
成因：提交写入过程中宿主机被重启/杀进程，对象写完了但 refs/heads/<branch>
      只写了空白（实测文件内容是若干空格），于是 HEAD 指向一个空 ref。
危害：不是数据丢失 —— 提交对象仍在 .git/objects 里，reflog 也记着 tip。

做法：读 .git/logs/HEAD 最后一行的 new-sha，写回 refs/heads/<branch>，再 git reset 对齐索引。

用法：
  python backend/scripts/git_ref_repair.py            # 只诊断
  python backend/scripts/git_ref_repair.py --fix      # 诊断并修复
退出码：0 = HEAD 正常或已修复；1 = 需要人工介入（打印原因）。
"""
from __future__ import annotations

import argparse
import io
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

REF_RE = re.compile(r"^refs/heads/(.+)$")


def _git(repo: Path, *args: str) -> Tuple[int, str]:
    p = subprocess.run(["git", *args], cwd=str(repo), capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return p.returncode, (p.stdout or "").strip()


def head_ok(repo: Path) -> bool:
    code, _ = _git(repo, "rev-parse", "--verify", "HEAD")
    return code == 0


def branch_of(repo: Path) -> Optional[str]:
    head = repo / ".git" / "HEAD"
    if not head.is_file():
        return None
    text = head.read_text(encoding="utf-8", errors="replace").strip()
    m = REF_RE.match(text.replace("ref: ", "", 1)) if text.startswith("ref: ") else None
    return m.group(1) if m else None


def reflog_tip(repo: Path) -> Optional[str]:
    logs = repo / ".git" / "logs" / "HEAD"
    if not logs.is_file():
        return None
    lines = [l for l in logs.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    if not lines:
        return None
    parts = lines[-1].split()
    return parts[1] if len(parts) >= 2 else None


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="修复被截断的分支 ref")
    ap.add_argument("--repo", default=".", help="仓库根目录")
    ap.add_argument("--fix", action="store_true", help="执行修复（默认只诊断）")
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    if not (repo / ".git").is_dir():
        print(f"[FAIL] 不是 git 仓库: {repo}")
        return 1

    if head_ok(repo):
        code, sha = _git(repo, "rev-parse", "--short", "HEAD")
        print(f"[OK] HEAD 正常: {sha}")
        return 0

    branch = branch_of(repo)
    tip = reflog_tip(repo)
    print(f"[BAD] HEAD 无法解析（分支 ref 被截断）")
    print(f"      分支: {branch or '(未知)'}")
    print(f"      reflog tip: {tip or '(无)'}")
    if not branch or not tip:
        print("[FAIL] 缺少分支名或 reflog tip，需人工介入")
        return 1

    ref_path = repo / ".git" / "refs" / "heads" / branch
    if ref_path.exists():
        print(f"      当前 ref 文件内容: {ref_path.read_text(encoding='ascii', errors='replace')!r}")

    if not args.fix:
        print("      加 --fix 执行修复（写入 ref 并 git reset 对齐索引）")
        return 1

    ref_path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(ref_path, "w", encoding="ascii", newline="\n") as fh:
        fh.write(tip + "\n")
    _git(repo, "reset", "-q")

    if head_ok(repo):
        code, sha = _git(repo, "rev-parse", "--short", "HEAD")
        count_code, count = _git(repo, "rev-list", "--count", "HEAD")
        print(f"[FIXED] 已恢复: {sha}（提交数 {count if count_code == 0 else '?'}）")
        print("        提交对象仍在 .git/objects，未丢数据；索引已对齐 HEAD")
        return 0

    print("[FAIL] 修复后 HEAD 仍不可解析，需人工介入")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

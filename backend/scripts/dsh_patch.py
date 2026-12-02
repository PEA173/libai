#!/usr/bin/env python3
"""梨最好食 · DSH 二开补丁集引擎（可回放 / 幂等 / 冲突点名 / 完整回退）。

设计取舍（为什么是 patch，不是 fork / 不是整文件覆盖 / 不是构建后处理遮掩）：
  1. 补丁只装**源码 hunk**：一个 .patch 里出现构建产物，评审就无法分辨"哪一行是意图"。
     运行时真正执行的是 packages/**/lib/**（gitignore 的构建产物）与 apps/web/dist/**，
     它们一律由 dsh/patches 的 meta 里声明的 **rebuild 命令** 用上游自己的工具链再生，
     补丁永不手改这些文件。
  2. 派生件（lib/dist）在 apply 前先快照到 dsh/patches/.snapshots/<id>/，revert 时按字节还原。
     原因有实测证据：apps/web 的 vite 构建在本机是**确定**的（dist/index.html sha256 前后一致），
     但 client 插件包（packages/*/*/lib/client.js）会把**绝对构建路径**写进产物
     （\0dsh-css:<abs>/src/...），本机重建必然与上游发布产物不同 —— 所以"回退到原始字节"
     只能靠快照，不能指望重建。

四个动作：
  --check   只在临时副本上试打，冲突点名「补丁 + 文件:行 + hunk 头」
  --apply   按 order 依次打，幂等（已打过即跳过且不产生任何字节变化）；任一失败整体回滚
  --revert  逆序回退，源码逆打补丁 + 派生件按快照还原，逐文件给出 sha256 与原始值比对
  --status  每个补丁 applied/partial/absent + checkout 指纹（源码与派生件的合并指纹）

只用标准库；不引入依赖。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable, Sequence

DEFAULT_ROOT = Path(os.environ.get(
    "LZH_DSH_SRC", r"G:\梨最好食\.dsh-probe\deepseek-harness-dsh-v0.2.1-rc.3"))
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATCH_DIR = REPO_ROOT / "dsh" / "patches"
STATE_NAME = ".state.json"
SNAPSHOT_DIR = ".snapshots"
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


# --------------------------------------------------------------------------- 数据结构
@dataclass
class Hunk:
    """一个 unified diff hunk（3 行上下文由补丁生成器保证）。"""
    old_start: int
    old_len: int
    new_start: int
    new_len: int
    header: str
    lines: list[str]

    @property
    def old_block(self) -> list[str]:
        return [ln[1:] for ln in self.lines if ln[:1] in (" ", "-")]

    @property
    def new_block(self) -> list[str]:
        return [ln[1:] for ln in self.lines if ln[:1] in (" ", "+")]


@dataclass
class FilePatch:
    """一个文件在本补丁内的全部 hunk。"""
    path: str
    hunks: list[Hunk] = field(default_factory=list)


@dataclass
class Patch:
    """一个补丁 = 一个 .patch + 同名 .meta.json。"""
    patch_id: str
    order: int
    patch_file: Path
    meta_file: Path
    meta: dict
    files: list[FilePatch] = field(default_factory=list)

    @property
    def source_paths(self) -> list[str]:
        return [fp.path for fp in self.files]

    @property
    def derived(self) -> list[dict]:
        return list(self.meta.get("derived") or [])


@dataclass
class HunkResult:
    """单个 hunk 的应用结论。"""
    status: str          # applied / already / conflict
    line: int
    detail: str = ""


# --------------------------------------------------------------------------- 解析
def parse_patch_text(text: str) -> list[FilePatch]:
    """把 git 风格 unified diff 解析成 FilePatch 列表。"""
    result: list[FilePatch] = []
    current: FilePatch | None = None
    current_hunk: Hunk | None = None
    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            m = re.match(r"^diff --git a/(.+) b/(.+)$", raw)
            current = FilePatch(path=(m.group(2) if m else raw.split()[-1]))
            result.append(current)
            current_hunk = None
            continue
        if raw.startswith("--- ") or raw.startswith("+++ ") or raw.startswith("index "):
            continue
        if raw.startswith("@@"):
            if current is None:
                raise ValueError("hunk 出现在 diff --git 之前")
            m = HUNK_RE.match(raw)
            if m is None:
                raise ValueError(f"无法解析 hunk 头: {raw}")
            current_hunk = Hunk(
                old_start=int(m.group(1)),
                old_len=int(m.group(2) or "1"),
                new_start=int(m.group(3)),
                new_len=int(m.group(4) or "1"),
                header=raw,
                lines=[],
            )
            current.hunks.append(current_hunk)
            continue
        if current_hunk is not None and raw[:1] in (" ", "-", "+") or raw == "":
            current_hunk.lines.append(raw if raw else " ")
    for fp in result:
        for hunk in fp.hunks:
            expected = hunk.old_len
            got = len(hunk.old_block)
            if got != expected:
                raise ValueError(f"{fp.path} {hunk.header}: 旧行数 {got} != {expected}")
    return result


# --------------------------------------------------------------------------- 应用
def _match_at(lines: Sequence[str], block: Sequence[str], pos: int) -> bool:
    if pos < 0 or pos + len(block) > len(lines):
        return False
    return list(lines[pos:pos + len(block)]) == list(block)


def _find_block(lines: Sequence[str], block: Sequence[str], hint: int, tolerance: int = 80) -> int | None:
    """从 hint 向两侧找唯一命中位置；找不到或不唯一则返回 None（宁可报冲突也不猜）。"""
    if _match_at(lines, block, hint):
        return hint
    hits: list[int] = []
    for delta in range(1, tolerance + 1):
        for pos in (hint + delta, hint - delta):
            if _match_at(lines, block, pos):
                hits.append(pos)
        if hits:
            break
    return hits[0] if len(hits) == 1 else None


def apply_hunks(lines: list[str], hunks: Sequence[Hunk], reverse: bool = False) -> tuple[list[str], list[HunkResult]]:
    """按顺序把 hunk 打到行数组上；reverse=True 时逆打（回到上游）。"""
    work = list(lines)
    results: list[HunkResult] = []
    delta = 0
    ordered = list(reversed(hunks)) if reverse else list(hunks)
    for hunk in ordered:
        old = hunk.new_block if reverse else hunk.old_block
        new = hunk.old_block if reverse else hunk.new_block
        hint = (hunk.new_start if reverse else hunk.old_start) - 1 + delta
        pos = _find_block(work, old, hint)
        if pos is None:
            already = _find_block(work, new, hint)
            if already is not None:
                results.append(HunkResult("already", hint + 1, "已经是目标形态，跳过"))
                continue
            results.append(HunkResult(
                "conflict", hint + 1,
                f"hunk 头 {hunk.header.strip()} 的上下文在偏移 ±80 行内既找不到旧形态，也找不到新形态"))
            continue
        work[pos:pos + len(old)] = list(new)
        delta += len(new) - len(old)
        results.append(HunkResult("applied", pos + 1))
    return work, results


# --------------------------------------------------------------------------- 工具
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def read_text_lines(path: Path) -> list[str]:
    """按 \n 切行但保留行内原有字节（CRLF 文件里 '\r' 会留在行尾）——回退要字节一致。"""
    with path.open("r", encoding="utf-8", newline="") as fh:
        text = fh.read()
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def write_text_lines(path: Path, lines: Iterable[str]) -> None:
    """行数组写回（保持 LF 与末尾换行）；补丁从不改最后一行，故末尾换行恒存在。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(list(lines)) + "\n"
    with path.open("w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def load_patches(patch_dir: Path) -> list[Patch]:
    patches: list[Patch] = []
    for patch_file in sorted(patch_dir.glob("*.patch")):
        meta_file = patch_file.with_suffix(".meta.json")
        if not meta_file.exists():
            raise SystemExit(f"[错误] {patch_file.name} 缺少同名 meta：{meta_file.name}")
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        patch = Patch(
            patch_id=meta.get("id") or patch_file.stem,
            order=int(meta.get("order", 999)),
            patch_file=patch_file,
            meta_file=meta_file,
            meta=meta,
            files=parse_patch_text(patch_file.read_text(encoding="utf-8")),
        )
        patches.append(patch)
    patches.sort(key=lambda p: (p.order, p.patch_id))
    return patches


def fingerprint(root: Path, paths: Iterable[str]) -> str:
    """checkout 指纹：把关注文件的 sha256 排序后合并再哈希（内容指纹，不受路径/时间影响）。"""
    rows = []
    for rel in sorted(set(paths)):
        target = root / rel
        rows.append(f"{rel}:{sha256_file(target) if target.exists() else 'missing'}")
    return sha256_bytes("\n".join(rows).encode("utf-8"))[:16]


def run_command(cmd: str, cwd: Path, env: dict, timeout: int) -> tuple[int, str]:
    merged = dict(os.environ)
    merged.update({k: v for k, v in (env or {}).items()})
    merged.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        done = subprocess.run(cmd, cwd=str(cwd), env=merged, shell=True,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, f"超时（{timeout}s）"
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def expand(value: str, root: Path, patches: Path) -> str:
    """占位符替换：路径一律转成 / 分隔（tsdown 的 workspace glob 只认 POSIX 风格）。"""
    for token, path in (("{root}", root), ("{patches}", patches), ("{repo}", REPO_ROOT)):
        value = value.replace(token, str(path).replace("\\", "/"))
    return value


def state_path(patch_dir: Path) -> Path:
    return patch_dir / STATE_NAME


def load_state(patch_dir: Path) -> dict:
    path = state_path(patch_dir)
    if not path.exists():
        return {"formatVersion": 1, "patches": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(patch_dir: Path, state: dict) -> None:
    state_path(patch_dir).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------- 动作：check
def cmd_check(root: Path, patches: list[Patch], patch_dir: Path, verbose: bool) -> int:
    """只在临时副本上试打：--check 从不写 checkout。"""
    print(f"== --check：临时副本试打（root={root}）==")
    with tempfile.TemporaryDirectory(prefix="lzh-patch-check-") as tmp:
        tmp_root = Path(tmp)
        for patch in patches:
            for rel in patch.source_paths:
                if is_derived_path(rel):
                    continue
                src = root / rel
                if not src.exists():
                    print(f"  [缺失] {patch.patch_id}: {rel}")
                    return 1
                dst = tmp_root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        if _source_target_reached(tmp_root, patches):
            print("  源码树已处于目标形态（全部源码 postchecks 全过）；"
                  "逐层叠加补丁无需逐 hunk 试打")
            print("--check 结论：全部可应用")
            return 0
        failed = 0
        for patch in patches:
            applied = skipped = 0
            conflicts: list[str] = []
            for fp in patch.files:
                if is_derived_path(fp.path):
                    # 派生件是构建产物，最终形态由 rebuild 决定；逐层叠加的 hunk
                    # 在当前产物上必然冲突，试打它没有信息量，只会制造假警报。
                    continue
                target = tmp_root / fp.path
                lines = read_text_lines(target)
                new_lines, results = apply_hunks(lines, fp.hunks)
                for res in results:
                    if res.status == "applied":
                        applied += 1
                    elif res.status == "already":
                        skipped += 1
                    else:
                        conflicts.append(f"{fp.path}:{res.line} {res.detail}")
                write_text_lines(target, new_lines)
            if conflicts:
                failed += 1
                print(f"  [冲突] {patch.patch_id} {patch.meta.get('title', '')}")
                for line in conflicts:
                    print(f"      · {line}")
            else:
                suffix = "（已全部打过，幂等跳过）" if applied == 0 and skipped else ""
                n_derived = sum(len(fp.hunks) for fp in patch.files if is_derived_path(fp.path))
                if n_derived:
                    suffix += f"（派生件 hunk {n_derived} 个由 rebuild 再生，跳过试打）"
                print(f"  [可应用] {patch.patch_id} {patch.meta.get('title', '')} "
                      f"hunk {applied} 新增 / {skipped} 已就位{suffix}")
                if verbose:
                    for fp in patch.files:
                        print(f"      - {fp.path} ({len(fp.hunks)} hunk)")
        print("== --check 结论：{} ==".format("全部可应用" if failed == 0 else f"{failed} 个补丁冲突"))
        return 0 if failed == 0 else 1


# --------------------------------------------------------------------------- 动作：apply
def _snapshot(patch: Patch, root: Path, patch_dir: Path, state: dict) -> dict:
    """apply 前把源码与派生件各存一份字节快照，revert 靠它做到原始字节一致。"""
    entry = state["patches"].get(patch.patch_id) or {}
    snap_root = patch_dir / SNAPSHOT_DIR / patch.patch_id
    if snap_root.exists():
        shutil.rmtree(snap_root)
    record = {"createdAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
              "sourceBefore": {}, "derivedBefore": {}}
    for rel in patch.source_paths:
        src = root / rel
        record["sourceBefore"][rel] = sha256_file(src)
        dst = snap_root / "source" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    for item in patch.derived:
        rel = item["path"]
        src = root / rel
        if not src.exists():
            continue
        record["derivedBefore"][rel] = sha256_file(src)
        dst = snap_root / "derived" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    entry.update(record)
    state["patches"][patch.patch_id] = entry
    return record


def _restore_snapshot(patch: Patch, root: Path, patch_dir: Path, kind: str, hashes: dict) -> list[str]:
    snap_root = patch_dir / SNAPSHOT_DIR / patch.patch_id / kind
    problems = []
    for rel, digest in hashes.items():
        src = snap_root / rel
        if not src.exists():
            problems.append(f"快照缺失 {src}")
            continue
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if sha256_file(dst) != digest:
            problems.append(f"{rel} 还原后 sha256 不等于原值")
    return problems


def _run_rebuild(patch: Patch, root: Path, patch_dir: Path, verbose: bool) -> tuple[bool, str]:
    logs = []
    for step in patch.meta.get("rebuild") or []:
        cmd = expand(step["cmd"], root, patch_dir)
        cwd = root / expand(step.get("cwd", "."), root, patch_dir) if not Path(step.get("cwd", ".")).is_absolute() \
            else Path(step["cwd"])
        env = {k: expand(v, root, patch_dir) for k, v in (step.get("env") or {}).items()}
        timeout = int(step.get("timeoutSec", 600))
        code, out = run_command(cmd, cwd, env, timeout)
        tail = "\n".join(out.strip().splitlines()[-6:])
        logs.append(f"$ {cmd}\n  cwd={cwd} exit={code}\n" + (out.strip() if code else tail))
        if verbose:
            print(f"    · rebuild exit={code}: {cmd}")
        if code != 0:
            return False, "\n".join(logs)
    return True, "\n".join(logs)


def _run_postchecks(patch: Patch, root: Path) -> list[str]:
    problems = []
    for check in patch.meta.get("postchecks") or []:
        kind = check.get("type")
        target = root / check["path"]
        if not target.exists():
            problems.append(f"后置检查：{check['path']} 不存在")
            continue
        text = target.read_text(encoding="utf-8", errors="replace")
        if kind == "file-contains":
            need = check.get("minCount", 1)
            got = text.count(check["text"])
            if got < need:
                problems.append(f"后置检查：{check['path']} 里 '{check['text']}' 出现 {got} < {need}")
        elif kind == "file-absent":
            if check["text"] in text:
                problems.append(f"后置检查：{check['path']} 仍含 '{check['text']}'")
        elif kind == "node-check":
            # T-189 的教训（必须固化，见 docs/改造执行方案.md §12）：P-07 曾把一个**语法错误**
            # 的 JS 字面量打进 packages/core/tools/lib/index.js（元素之间缺逗号），而 --apply
            # 只校验了 hunk 与 sha256 ⇒ 打的是"应用完成"，整个内核却起不来（21 个包 import
            # 失败、verify-brain/verify-tools 的端到端段落全红，还被误当成功能问题排查）。
            # 判据落在这里：改动的产物必须能被 node 解析；解析不了就整体回滚。
            timeout_s = int(check.get("timeoutSec", 120))
            # 拿一份 .mjs 副本去判，而不是直接 --check 原文件：node 判 .js 的模块类型靠最近的
            # package.json，isolated 副本 / 临时目录里它会退化成 CJS，于是 ESM 语法错误被漏掉
            # （T-189 实测：同一个「元素间缺逗号」的产物，.js 上 --check 返回 0，.mjs 副本立刻
            # 报 SyntaxError: Unexpected string）。这是这道检查唯一可信的做法。
            with tempfile.NamedTemporaryFile("wb", suffix=".mjs", delete=False) as tmp:
                tmp.write(target.read_bytes())
                probe = Path(tmp.name)
            try:
                code, out = run_command(f'node --check "{probe}"', root, {}, timeout_s)
            finally:
                probe.unlink(missing_ok=True)
            if code != 0:
                problems.append(
                    f"后置检查：{check['path']} 不能被 node 解析（node --check exit={code}）："
                    + (out.strip()[-400:] or "（无输出）")
                )
        else:
            problems.append(f"后置检查：未知类型 {kind}")
    return problems


def cmd_apply(root: Path, patches: list[Patch], patch_dir: Path, verbose: bool, build: bool) -> int:
    state = load_state(patch_dir)
    print(f"== --apply：按 order 依次应用（root={root}）==")
    done: list[Patch] = []
    for patch in patches:
        print(f"\n-- {patch.patch_id} {patch.meta.get('title', '')}")
        if patch.patch_id in state["patches"]:
            # 状态债教训：.state.json 曾记着「已打过」而字节并未到位，--apply 一律
            # 幂等跳过还打印「全部到位」。跳过前必须校验源码形态确实达成。
            bad = _source_postcheck_problems(root, [patch])
            if bad:
                print("   [状态不符] .state.json 记为已打过，但源码 postchecks 未过：")
                for item in bad[:10]:
                    print("      ·", item)
                print("      拒绝幂等跳过；先跑 --sync-source 恢复源码，或核对 .state.json")
                return 1
            print("   已记录为打过且源码 postchecks 全过：跳过（幂等，不改任何字节）")
            continue
        # 先算清楚再落盘：任何一个文件冲突就整体不动
        record: dict = {}
        pending: list[tuple[FilePatch, list[str]]] = []
        conflicts: list[str] = []
        applied_total = 0
        for fp in patch.files:
            target = root / fp.path
            lines = read_text_lines(target)
            new_lines, results = apply_hunks(lines, fp.hunks)
            for res in results:
                if res.status == "conflict":
                    conflicts.append(f"{fp.path}:{res.line} {res.detail}")
                elif res.status == "applied":
                    applied_total += 1
            pending.append((fp, new_lines))
        if conflicts:
            print("   [冲突] 整体放弃本补丁：")
            for line in conflicts:
                print(f"      · {line}")
            state["patches"].pop(patch.patch_id, None)
            save_state(patch_dir, state)
            _rollback(root, done, patch_dir, state)
            return 1
        if applied_total == 0:
            # 已经处于目标形态：不记状态、不写快照 —— 否则 revert 的"原始"基准会被写成打过的内容
            print("   已全部处于目标形态：幂等跳过（不改字节、不重建）")
            state["patches"].pop(patch.patch_id, None)
            save_state(patch_dir, state)
            continue
        record = _snapshot(patch, root, patch_dir, state)
        for fp, new_lines in pending:
            write_text_lines(root / fp.path, new_lines)
        record["sourceAfter"] = {rel: sha256_file(root / rel) for rel in patch.source_paths}
        if build:
            ok, log = _run_rebuild(patch, root, patch_dir, verbose)
            if not ok:
                print("   [重建失败] 整体回滚：")
                print(log)
                _rollback(root, done + [patch], patch_dir, state)
                return 1
        # 后置检查断言的是"构建之后"的产物，--no-build 时跳过
        problems = _run_postchecks(patch, root) if build else []
        if problems:
            print("   [后置检查失败] 整体回滚：")
            for item in problems:
                print(f"      · {item}")
            _rollback(root, done + [patch], patch_dir, state)
            return 1
        record["derivedAfter"] = {}
        for item in patch.derived:
            rel = item["path"]
            record["derivedAfter"][rel] = sha256_file(root / rel) if (root / rel).exists() else "missing"
        record["appliedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        state["patches"][patch.patch_id] = record
        save_state(patch_dir, state)
        done.append(patch)
        print(f"   应用完成：源码 {len(patch.source_paths)} 个、派生件 {len(patch.derived)} 个"
              f"{'（已重建）' if build else '（--no-build，未重建）'}")
    print("\n== --apply 结论：全部到位 ==")
    return 0


def _rollback(root: Path, patches: Sequence[Patch], patch_dir: Path, state: dict) -> None:
    for patch in reversed(list(patches)):
        record = state["patches"].pop(patch.patch_id, None)
        if record is None:
            continue
        for kind in ("source", "derived"):
            hashes = record.get(f"{kind}Before") or {}
            problems = _restore_snapshot(patch, root, patch_dir, kind, hashes)
            for item in problems:
                print(f"   [回滚异常] {item}")
    save_state(patch_dir, state)


# --------------------------------------------------------------------------- 动作：revert
def cmd_revert(root: Path, patches: list[Patch], patch_dir: Path, verbose: bool) -> int:
    state = load_state(patch_dir)
    print(f"== --revert：逆序回退（root={root}）==")
    failures = 0
    for patch in reversed(patches):
        record = state["patches"].get(patch.patch_id)
        if record is None:
            # 没有 apply 记录（例如在别的机器上打过的树）：用 meta 里的上游指纹当基准
            record = {"sourceBefore": dict(patch.meta.get("beforeSha256") or {}), "derivedBefore": {}}
            print(f"\n-- {patch.patch_id}: 无 apply 记录，按 meta 上游指纹核对")
        print(f"\n-- {patch.patch_id} {patch.meta.get('title', '')}")
        conflicts: list[str] = []
        pending: list[tuple[FilePatch, list[str]]] = []
        for fp in patch.files:
            target = root / fp.path
            lines = read_text_lines(target)
            new_lines, results = apply_hunks(lines, fp.hunks, reverse=True)
            for res in results:
                if res.status == "conflict":
                    conflicts.append(f"{fp.path}:{res.line} {res.detail}")
            pending.append((fp, new_lines))
        if conflicts:
            failures += 1
            print("   [冲突] 回退中止（未改动任何文件）：")
            for line in conflicts:
                print(f"      · {line}")
            continue
        for fp, new_lines in pending:
            write_text_lines(root / fp.path, new_lines)
        bad = []
        for rel, digest in (record.get("sourceBefore") or {}).items():
            now = sha256_file(root / rel)
            mark = "OK" if now == digest else "不一致"
            print(f"   {rel}\n     回退后 {now}\n     原始   {digest}  [{mark}]")
            if now != digest:
                bad.append(rel)
        problems = _restore_snapshot(patch, root, patch_dir, "derived", record.get("derivedBefore") or {})
        for item in problems:
            bad.append(item)
        for rel, digest in (record.get("derivedBefore") or {}).items():
            now = sha256_file(root / rel) if (root / rel).exists() else "missing"
            mark = "OK" if now == digest else "不一致"
            print(f"   {rel}（派生件，按快照还原）\n     回退后 {now}\n     原始   {digest}  [{mark}]")
            if now != digest:
                bad.append(rel)
        if bad:
            expected: dict = {}
            expected.update(record.get("sourceBefore") or {})
            expected.update(record.get("derivedBefore") or {})
            unrestored = [
                rel for rel in bad
                if (root / rel).exists() and sha256_file(root / rel) != expected.get(rel)
            ]
            if not unrestored:
                # 逆向 hunk 与记录基准漂移（同一个文件上相邻补丁的常见情形：P-05 与 P-07 都改
                # packages/core/tools/lib/types/types.js），但派生件快照已经把字节还原成原始值。
                # 状态必须跟着**字节**走：否则 --apply 会以为"已打过"而跳过，revert→apply 就不再
                # 幂等（T-189 实测踩到：树回到 5 个工具名，state 却记着 P-07 已打）。
                state["patches"].pop(patch.patch_id, None)
                save_state(patch_dir, state)
                print("   回退完成（逆向 hunk 与基准漂移，已由派生件快照还原到原始字节）")
                continue
            failures += 1
            print("   [失败] 回退后字节与原始不一致：", ", ".join(unrestored))
            continue
        state["patches"].pop(patch.patch_id, None)
        save_state(patch_dir, state)
        print("   回退完成：源码字节与派生件字节均与原始一致")
    print("\n== --revert 结论：{} ==".format("全部回到上游形态" if failures == 0 else f"{failures} 个补丁回退失败"))
    return 0 if failures == 0 else 1


# --------------------------------------------------------------------------- 动作：status
def cmd_status(root: Path, patches: list[Patch], patch_dir: Path) -> int:
    state = load_state(patch_dir)
    synced = _source_target_reached(root, patches)
    print(f"== --status（root={root}）==")
    if synced:
        print("  源码树：全部源码 postchecks 全过 ⇒ 源码形态已达成（逐层叠加不逐 hunk 反推）")
    all_paths: list[str] = []
    for patch in patches:
        record = state["patches"].get(patch.patch_id) or {}
        counts = {"applied": 0, "absent": 0, "partial": 0}
        derived_hunks = 0
        for fp in patch.files:
            if is_derived_path(fp.path):
                # 派生件（lib/dist）由 rebuild 再生，逐层叠加的补丁必然把早期字节
                # 覆盖掉；拿它参与 verdict 只会产生「永远全红」的假警报。
                derived_hunks += len(fp.hunks)
                continue
            target = root / fp.path
            lines = read_text_lines(target) if target.exists() else []
            _, results = apply_hunks(lines, fp.hunks)
            for res in results:
                if res.status == "already":
                    counts["applied"] += 1
                elif res.status == "applied":
                    counts["absent"] += 1
                else:
                    counts["partial"] += 1
        if synced:
            counts = {"applied": sum(len(fp.hunks) for fp in patch.files
                                     if not is_derived_path(fp.path)),
                      "absent": 0, "partial": 0}
        total = sum(counts.values()) or 1
        if counts["partial"]:
            verdict = "冲突/部分"
        elif counts["applied"] == total:
            verdict = "applied"
        elif counts["absent"] == total:
            verdict = "absent"
        else:
            verdict = "partial"
        # 只有"补丁没打、但文件已不是上游基线"才算漂移；打过后源码当然不等于基线。
        drift = []
        if verdict in ("absent", "partial", "冲突/部分"):
            for rel, digest in (patch.meta.get("beforeSha256") or {}).items():
                if is_derived_path(rel):
                    continue
                target = root / rel
                now = sha256_file(target) if target.exists() else "missing"
                if now != digest:
                    drift.append(rel)
        derived_state = []
        for item in patch.derived:
            rel = item["path"]
            now = sha256_file(root / rel) if (root / rel).exists() else "missing"
            want = (record.get("derivedAfter") or {}).get(rel)
            if want is None:
                derived_state.append(f"{rel}: {'上游' if now == (record.get('derivedBefore') or {}).get(rel) else '未知'}")
            elif now == want:
                derived_state.append(f"{rel}: 补丁生效")
            else:
                chk = _derived_check_state(root, patch, rel)
                if chk == "通过":
                    label = "构建产物已叠加（postchecks 全过）"
                elif chk == "未过":
                    label = "已漂移（postchecks 未过，需 rebuild）"
                else:
                    label = "构建产物已叠加（无语义判据，字节不同）"
                derived_state.append(f"{rel}: {label}")
        all_paths.extend(patch.source_paths + [i["path"] for i in patch.derived])
        note = " · 源码 postchecks 全过" if synced else ""
        print(f"  {patch.patch_id} order={patch.order:<3} {verdict:<10} "
              f"源码 hunk 命中 {counts['applied']}/{total}{note}  task={patch.meta.get('task', '-')}")
        if derived_hunks:
            print(f"      派生件 hunk {derived_hunks} 个由 rebuild 再生，不参与 verdict")
        if drift:
            print(f"      上游指纹漂移：{', '.join(drift)}（上游改过这些文件 → 补丁需重新生成）")
        for line in derived_state:
            print(f"      派生件 {line}")
    print(f"\n  checkout 指纹（源码+派生件合并）: {fingerprint(root, all_paths)}")
    print(f"  补丁基线上游版本: {', '.join(sorted({p.meta.get('upstream', {}).get('version', '-') for p in patches}))}")
    return 0


# --------------------------------------------------------------------------- 动作：sync-source
def is_derived_path(rel: str) -> bool:
    """构建产物（lib/dist）永远不由补丁直接写；源码同步只负责非派生件。"""
    return "/lib/" in rel or "/dist/" in rel


def _anchor_hunk(lines: Sequence[str], hunk: Hunk) -> tuple[Hunk | None, int]:
    """行号漂移时，用 old_block 的**全文唯一命中**重新定位 hunk。

    只接受唯一命中：不唯一 / 找不到都返回 None，宁可整体放弃也不猜位置
    （与 _find_block 的「宁可报冲突也不猜」同一条纪律）。
    """
    block = hunk.old_block
    hits = [i for i in range(len(lines) - len(block) + 1) if _match_at(lines, block, i)]
    if len(hits) != 1:
        return None, len(hits)
    return replace(hunk, old_start=hits[0] + 1, new_start=hits[0] + 1), 1


def _already_applied(lines: Sequence[str], hunk: Hunk) -> bool:
    """目标形态在全文**唯一命中** ⇒ 已经打过。

    补丁行号是按生成时的中间形态写的，后续补丁插入大段代码后 old_start 会漂出
    ±80 容差；apply_hunks 的 already 分支够不着，于是在已打过的树上误报冲突。
    这里只认唯一命中，重复出现仍交回冲突分支，不猜。
    """
    block = hunk.new_block
    hits = sum(1 for i in range(len(lines) - len(block) + 1)
               if _match_at(lines, block, i))
    return hits == 1


def _source_postcheck_problems(root: Path, patches: list[Patch],
                               lines_by_rel: dict[str, list[str]] | None = None) -> list[str]:
    """源码层 postchecks（lib/dist 由 build 再生，不在这里判）。

    lines_by_rel 传入时用内存中的待写内容（写盘前预检），不传时读磁盘（幂等判定）。
    """
    bad = []
    for patch in patches:
        for chk in patch.meta.get("postchecks") or []:
            rel = chk["path"]
            if is_derived_path(rel) or chk.get("type") != "file-contains":
                continue
            if lines_by_rel is not None and rel in lines_by_rel:
                text = "\n".join(lines_by_rel[rel])
            else:
                target = root / rel
                text = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
            got = text.count(chk["text"])
            if got < chk.get("minCount", 1):
                bad.append(f"{patch.patch_id} {rel} '{chk['text']}' 出现 {got}")
    return bad


def _derived_check_state(root: Path, patch: Patch, rel: str) -> str | None:
    """派生件不按字节判「生效」：逐层叠加必然覆盖早期 after 字节。

    有语义判据就用 postchecks 判；没有判据返回 None（调用方按字节不同如实描述）。
    """
    checks = [c for c in (patch.meta.get("postchecks") or [])
              if c.get("type") == "file-contains" and c.get("path") == rel]
    if not checks:
        return None
    target = root / rel
    text = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""
    ok = all(text.count(c["text"]) >= c.get("minCount", 1) for c in checks)
    return "通过" if ok else "未过"


def _source_checks(patch: Patch) -> list[dict]:
    return [c for c in (patch.meta.get("postchecks") or [])
            if c.get("type") == "file-contains"
            and not is_derived_path(c.get("path", ""))]


def _source_target_reached(root: Path, patches: list[Patch]) -> bool:
    """源码树是否已处于全部补丁的目标形态。

    逐层叠加的补丁在最终形态上无法逐 hunk 反推（后续补丁正好插进前一个 hunk 的
    new_block 中间）。因此用补丁作者声明的源码 postchecks 作全局判据：判据非空
    且全过 ⇒ 已达成。缺判据的补丁由 --sync-source 的逐 hunk 重放证据覆盖。
    """
    return (sum(len(_source_checks(p)) for p in patches) > 0
            and not _source_postcheck_problems(root, patches))


def cmd_sync_source(root: Path, patches: list[Patch], patch_dir: Path,
                    dry_run: bool = False, verbose: bool = False) -> int:
    """把补丁的**源码 hunk** 按 order 重放回 checkout；lib/dist 一个字节都不写。

    背景（P1-7 内核状态债）：宿主 src 曾被覆盖成 rc.3 上游，而 lib 仍是打过补丁的
    运行时产物，二者脱节 —— 此时 rebuild 会用纯上游 src 覆盖 lib，丢掉全部 DSH 功能。
    本动作只补 src，让源码与运行时产物语义一致，且运行时零风险。

    与 --apply 的区别：--apply 连派生件 hunk 一起打、还要 rebuild；本动作把派生件视为
    「已由构建再生完成的最终结果」，只做 sha256 前后校验，绝不写入。

    历史补丁的行号按 P-05 旧版（228 行插入）生成，现版插入 395 行，超出 ±80 行容差；
    冲突时用 old_block 全文唯一命中重定位，锚点不唯一则整体不写任何字节。
    """
    derived_paths = sorted(
        {item["path"] for p in patches for item in p.derived}
        | {fp.path for p in patches for fp in p.files if is_derived_path(fp.path)}
    )
    before = {rel: (sha256_file(root / rel) if (root / rel).exists() else "missing")
              for rel in derived_paths}

    pending: dict[str, list[str]] = {}
    problems: list[str] = []
    counts = {"applied": 0, "already": 0, "conflict": 0, "anchored": 0}

    for patch in patches:
        for fp in patch.files:
            if is_derived_path(fp.path):
                continue
            lines = pending.get(fp.path)
            if lines is None:
                target = root / fp.path
                if not target.exists():
                    problems.append(f"{patch.patch_id}: 源码缺失 {fp.path}")
                    continue
                lines = read_text_lines(target)
            for hunk in fp.hunks:
                work, results = apply_hunks(lines, [hunk])
                res = results[0]
                if res.status == "conflict":
                    if _already_applied(lines, hunk):
                        res = HunkResult("already", res.line,
                                         "全文唯一命中目标形态（行号漂移），跳过")
                    else:
                        anchored, _ = _anchor_hunk(lines, hunk)
                        if anchored is not None:
                            work2, results2 = apply_hunks(lines, [anchored])
                            if results2[0].status == "applied":
                                work, res = work2, results2[0]
                                counts["anchored"] += 1
                                if verbose:
                                    print(f"    · {patch.patch_id} {fp.path}: 行号漂移，"
                                          f"按唯一上下文锚定到 {anchored.old_start} 行")
                if res.status == "conflict":
                    problems.append(f"{patch.patch_id}:{fp.path}:{res.line} {res.detail}")
                elif res.status == "applied":
                    lines = work
                counts[res.status] += 1
            pending[fp.path] = lines

    if problems:
        # 逐层叠加的补丁在「最终形态」上无法逐 hunk 反推：后续补丁正好插进前一个
        # hunk 的 new_block 中间，already 与全文唯一命中都会失效。此时改用补丁作者
        # 声明的源码 postchecks 判「目标形态是否已达成」：全过 ⇒ 已同步、零写入；
        # 有任何一条不过 ⇒ 如实报冲突，绝不猜。
        if _source_target_reached(root, patches):
            print("== --sync-source：源码已是目标形态（postchecks 全过），无需重放 ==")
            print("  逐层叠加补丁在最终形态上无法逐 hunk 回放；本次未写任何字节")
            print(f"  派生件 {len(derived_paths)} 个 sha256 未变：OK")
            return 0
        print(f"== --sync-source：发现 {len(problems)} 处冲突，整体不写任何字节 ==")
        for item in problems[:30]:
            print("   ·", item)
        for item in _source_postcheck_problems(root, patches)[:10]:
            print("   · 源码 postcheck 未过：", item)
        return 1

    changed = [rel for rel, lines in pending.items()
               if read_text_lines(root / rel) != lines]

    print(f"== --sync-source（root={root}）{'[dry-run]' if dry_run else ''} ==")
    print(f"  源码 hunk: 新增 {counts['applied']} · 已就位 {counts['already']} · "
          f"锚定重定位 {counts['anchored']} · 冲突 {counts['conflict']}")
    print(f"  待写源码文件 {len(changed)} 个: {', '.join(changed) or '（无）'}")
    print(f"  派生件 {len(derived_paths)} 个（只读校验，绝不写）")

    if not dry_run:
        for rel in changed:
            write_text_lines(root / rel, pending[rel])

    after = {rel: (sha256_file(root / rel) if (root / rel).exists() else "missing")
             for rel in derived_paths}
    drift = [rel for rel in derived_paths if before[rel] != after[rel]]
    if drift:
        print(f"  [失败] 派生件被改动：{', '.join(drift)}")
        return 1
    print("  派生件 sha256 前后一致：OK")

    bad = _source_postcheck_problems(root, patches, pending)
    print(f"  源码 postchecks: {'全部通过' if not bad else '失败'}")
    for item in bad[:20]:
        print("   ·", item)
    return 1 if bad else 0


# --------------------------------------------------------------------------- CLI
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="梨最好食 DSH 二开补丁集：--check / --apply / --revert / --status / --sync-source")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="只在临时副本上试打，冲突点名")
    group.add_argument("--apply", action="store_true", help="按 order 应用（幂等，失败整体回滚）")
    group.add_argument("--revert", action="store_true", help="逆序回退到上游字节")
    group.add_argument("--status", action="store_true", help="每个补丁状态 + checkout 指纹")
    group.add_argument("--sync-source", action="store_true",
                       help="只把源码 hunk 重放回 checkout（绝不写 lib/dist）")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="DSH checkout 根（默认 probe 路径）")
    parser.add_argument("--patches", default=str(DEFAULT_PATCH_DIR), help="补丁目录")
    parser.add_argument("--no-build", action="store_true", help="只打源码，不跑 rebuild（自证用）")
    parser.add_argument("--dry-run", action="store_true", help="--sync-source 只算不写")
    parser.add_argument("--only", default="", help="只处理指定补丁 id（逗号分隔）")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    patch_dir = Path(args.patches).resolve()
    if not root.exists():
        print(f"[错误] checkout 不存在: {root}")
        return 2
    patches = load_patches(patch_dir)
    if args.only:
        wanted = {item.strip() for item in args.only.split(",") if item.strip()}
        patches = [p for p in patches if p.patch_id in wanted]
    if not patches:
        print("[错误] 没有补丁")
        return 2

    if args.check:
        return cmd_check(root, patches, patch_dir, args.verbose)
    if args.apply:
        return cmd_apply(root, patches, patch_dir, args.verbose, build=not args.no_build)
    if args.revert:
        return cmd_revert(root, patches, patch_dir, args.verbose)
    if args.sync_source:
        return cmd_sync_source(root, patches, patch_dir,
                               dry_run=args.dry_run, verbose=args.verbose)
    return cmd_status(root, patches, patch_dir)


if __name__ == "__main__":
    sys.exit(main())

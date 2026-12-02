"""T-184 = T-171 阶段 1：把用户目录里的两个库搬进软件目录（只复制不移动）。

审计依据 docs/audit/t171-data-locality.md：
  A1 情节记忆   ~/.novel_assistant/episodic_memory.db  → <软件目录>/data/episodic_memory.db
  A2 AI-Reader  ~/.ai-reader-v2/{data.db,chroma,geonames}
                → <软件目录>/data/reader.db / reader-chroma / reader-geonames
                  （在用 reader.db 已存在时，旧库以**存档**形式落到
                    <软件目录>/data/legacy-ai-reader-v2/，绝不覆盖在用库）

四条铁律（违反任何一条都算失败）：
  1. 只复制不移动：旧文件一律不删，改名留一版（.migrated-YYYYMMDD）
  2. 动 sqlite 之前先 PRAGMA wal_checkpoint(TRUNCATE)，-wal/-shm 一并归并
  3. 逐表 count(*) 对账（chroma 用 collection 条数，不是文件数）；任一不等即
     中止迁移、回滚刚写出的新副本、退出码非 0，旧文件原封不动
  4. 落点由 LIZUI_DATA_DIR / AI_READER_DATA_DIR 决定（调用时解析），随时可指回旧位置

用法：
  python -m scripts.migrate_data_inward --target all             # 默认 dry-run，零写入
  python -m scripts.migrate_data_inward --target all --apply     # 真复制 + 对账表
  python -m scripts.migrate_data_inward --target reader --apply --dry-run   # 拒绝（互斥）

T-190 起新增 models 目标（用户裁定 D-28，语义与上面三项**不同**）：
  python -m scripts.migrate_data_inward --target models            # dry-run 看计划
  python -m scripts.migrate_data_inward --target models --apply     # 复制→校验→切落点→删旧
  python -m scripts.migrate_data_inward --target models --apply --keep-old   # 校验通过但保留旧目录

  ~/.ollama/models → <软件目录>/data/models，对账三件套：
  blobs 个数 + blobs 总字节 + manifests 条目数，外加逐项同名同字节。
  校验不过 ⇒ 回滚本次副本、旧目录一个字节都不删、退出码 1。
  顺序是硬约束：**先校验后删旧**，任何重构都不得改成"先删后校验"。

T-194 起新增 dsh-home 目标（T-171 阶段 2，审计 A14 / D-25）：
  python -m scripts.migrate_data_inward --target dsh-home            # dry-run（默认）
  python -m scripts.migrate_data_inward --target dsh-home --apply    # 真复制 + 对账表

  <软件目录外>/.dsh-probe/dsh-home → <软件目录>/backend/data/dsh-home，
  对账四件套：sessions 文件数 / storages 文件数 / profiles 目录数 / workspace 文件数，
  四项必须严格相等；node_modules 一个都不复制（铁律 4：改用联接或重装）。
  旧目录**原样保留**（只复制不移动），回滚 = 把 DSH_HOME 指回旧目录。

退出码：0 = 全部成功或已迁移跳过；1 = 对账失败/迁移中止（已回滚）。
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

# 允许 python backend/scripts/migrate_data_inward.py 直接跑
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.core import paths as lzh_paths  # noqa: E402
from app.core.episodic_memory import (  # noqa: E402
    checkpoint_sqlite,
    copy_sqlite,
    open_sqlite_snapshot,
    sqlite_table_counts,
)

RETIRED_SUFFIX = ".migrated-"


# ============================================================
# 数据落点
# ============================================================

def default_data_dir() -> Path:
    """软件目录内的数据根（调用时取 paths 的 module 属性）。"""
    return lzh_paths.ai_reader_data_dir()


def default_episodic_root() -> Path:
    return lzh_paths.LEGACY_EPISODIC_DIR


def default_reader_root() -> Path:
    return lzh_paths.LEGACY_AI_READER_DIR


def stamp() -> str:
    return time.strftime("%Y%m%d")


# ============================================================
# 计划
# ============================================================

class Item:
    """一条迁移项。kind: sqlite | chroma | dirtree。"""

    def __init__(self, label: str, kind: str, src: Path, dst: Path):
        self.label = label
        self.kind = kind
        self.src = Path(src)
        self.dst = Path(dst)

    def __repr__(self) -> str:  # pragma: no cover - 仅调试
        return f"<Item {self.label} {self.kind}>"


def build_plan(
    target: str,
    data_dir: Path,
    episodic_root: Path,
    reader_root: Path,
) -> List[Item]:
    items: List[Item] = []

    if target in ("episodic", "all"):
        items.append(
            Item(
                "A1 情节记忆库",
                "sqlite",
                episodic_root / "episodic_memory.db",
                data_dir / "episodic_memory.db",
            )
        )

    if target in ("reader", "all"):
        live_db = data_dir / "reader.db"
        archive = data_dir / "legacy-ai-reader-v2"
        promote = not live_db.exists()
        tag = "" if promote else "（存档：在用 reader.db 已存在，不覆盖）"
        items.append(
            Item(
                "A2 AI-Reader 主库" + tag,
                "sqlite",
                reader_root / "data.db",
                live_db if promote else archive / "reader.db",
            )
        )
        items.append(
            Item(
                "A2 chroma 向量库" + tag,
                "chroma",
                reader_root / "chroma",
                (data_dir / "reader-chroma") if promote else archive / "chroma",
            )
        )
        items.append(
            Item(
                "A2 geonames 地名库" + tag,
                "dirtree",
                reader_root / "geonames",
                (data_dir / "reader-geonames") if promote else archive / "geonames",
            )
        )

    return items


# ============================================================
# 计数与对账
# ============================================================

def chroma_collection_counts(
    path: Path,
    loader: Optional[Callable[[Path], Dict[str, int]]] = None,
) -> Dict[str, int]:
    """按 collection 条数统计（不是文件数）。

    默认零依赖：只读打开 chroma.sqlite3 做 SQL 统计，绝不创建/写文件。
    测试与打包场景可注入 loader(path) -> {collection: count}。
    """
    if loader is not None:
        return dict(loader(Path(path)))

    sqlite_file = Path(path) / "chroma.sqlite3"
    if not sqlite_file.is_file():
        return {}
    try:
        # 只读副本：绝不在用户目录留下 -wal/-shm
        conn, tmpdir = open_sqlite_snapshot(str(sqlite_file))
    except (sqlite3.Error, OSError):
        return {}
    try:
        rows = conn.execute(
            "SELECT c.name, COUNT(e.id) FROM collections c "
            "LEFT JOIN segments s ON s.collection = c.id "
            "LEFT JOIN embeddings e ON e.segment_id = s.id "
            "GROUP BY c.name"
        ).fetchall()
        return {str(name): int(count or 0) for name, count in rows}
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
        shutil.rmtree(tmpdir, ignore_errors=True)


def dirtree_stats(path: Path) -> Dict[str, int]:
    files = 0
    total = 0
    if not Path(path).is_dir():
        return {"files": 0, "bytes": 0}
    for root_dir, _dirs, names in os.walk(path):
        for name in names:
            files += 1
            try:
                total += os.path.getsize(os.path.join(root_dir, name))
            except OSError:
                continue
    return {"files": files, "bytes": total}


def source_counts(item: Item) -> Dict[str, object]:
    if item.kind == "sqlite":
        return sqlite_table_counts(str(item.src))
    if item.kind == "chroma":
        return chroma_collection_counts(item.src)
    return dirtree_stats(item.src)


def target_counts(item: Item) -> Dict[str, object]:
    if item.kind == "sqlite":
        return sqlite_table_counts(str(item.dst))
    if item.kind == "chroma":
        return chroma_collection_counts(item.dst)
    return dirtree_stats(item.dst)


def dst_is_populated(item: Item) -> bool:
    """目标是否已有内容（幂等判定的唯一依据）。"""
    if item.kind == "sqlite":
        return bool(sum(sqlite_table_counts(str(item.dst)).values()))
    if item.kind == "chroma":
        return bool(chroma_collection_counts(item.dst)) or item.dst.exists()
    return dirtree_stats(item.dst)["files"] > 0


# ============================================================
# 复制 / 回滚 / 留版
# ============================================================

def _rollback(item: Item) -> None:
    """删掉**本次刚写出**的副本（旧文件从不在此列）。"""
    if item.kind == "sqlite":
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(str(item.dst) + suffix)
            except FileNotFoundError:
                continue
            except OSError as exc:  # pragma: no cover
                print(f"  [警告] 回滚删除失败 {item.dst}{suffix}: {exc}")
    else:
        shutil.rmtree(item.dst, ignore_errors=True)


def _retire_source(item: Item) -> Optional[Path]:
    """铁律 1：旧文件改名留一版，绝不删除。"""
    if not item.src.exists():
        return None
    retired = item.src.with_name(item.src.name + RETIRED_SUFFIX + stamp())
    if retired.exists():  # 同一天跑第二次也不覆盖
        retired = item.src.with_name(
            item.src.name + RETIRED_SUFFIX + stamp() + "-" + str(int(time.time()))
        )
    item.src.rename(retired)
    return retired


def _copy(item: Item) -> None:
    if item.kind == "sqlite":
        checkpoint_sqlite(str(item.src))  # 铁律 2
        copy_sqlite(str(item.src), str(item.dst))
    else:
        shutil.copytree(item.src, item.dst)


# ============================================================
# models 目标（D-28）：复制 → 校验 → 切换落点 → 删旧
# ============================================================
#
# 与上面三个目标不同：用户裁定 D-28 —— 本地模型**自动全搬并删旧**。
# 因此这里的顺序是硬约束，任何重构都不得改变它：
#     复制 → 逐项校验 → 切换落点 → 删旧
# 校验不过一律回滚本次副本 + 保留旧目录 + 退出码 1（绝不"先删后校验"）。

MODELS_SUBDIRS = ("blobs", "manifests")


def _blob_sizes(models_root: Path) -> Dict[str, int]:
    """blobs/<name> → 字节数。文件名本身就是内容寻址的 sha256，天然可当校验键。"""
    blobs = Path(models_root) / "blobs"
    sizes: Dict[str, int] = {}
    if not blobs.is_dir():
        return sizes
    try:
        with os.scandir(blobs) as it:
            for entry in it:
                try:
                    if entry.is_file():
                        sizes[entry.name] = entry.stat().st_size
                except OSError:
                    continue
    except OSError:
        return {}
    return sizes


def _manifest_files(models_root: Path) -> Dict[str, bytes]:
    """manifests 下每个条目（如 registry.ollama.ai/library/qwen2.5/latest）→ 文件字节。"""
    root = Path(models_root) / "manifests"
    out: Dict[str, bytes] = {}
    if not root.is_dir():
        return out
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            try:
                with open(full, "rb") as fh:
                    out[rel] = fh.read()
            except OSError:
                out[rel] = b""
    return out


def ollama_dir_stats(models_root: Path) -> Dict[str, int]:
    """对账三件套：blobs 个数 / blobs 总字节 / manifests 条目数。"""
    sizes = _blob_sizes(models_root)
    return {
        "blobs": len(sizes),
        "blob_bytes": int(sum(sizes.values())),
        "manifests": len(_manifest_files(models_root)),
    }


def same_physical_dir(a: Path, b: Path) -> bool:
    """两个路径是否指向同一个物理目录（软链 / 目录联接都算）。"""
    try:
        return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))
    except OSError:
        return False


def reconcile_models(src: Path, dst: Path):
    """逐项对账。返回 (是否通过, 对账行, 问题清单)。

    判据是**包含**（目标 ⊇ 旧位置），因为旧位置可能只是一部分存量；
    但只要任一同名条目字节不等、或有条目没搬过来，就算不通过。
    """
    src_blobs = _blob_sizes(src)
    dst_blobs = _blob_sizes(dst)
    src_man = _manifest_files(src)
    dst_man = _manifest_files(dst)

    rows: List[Tuple[str, str, object, object, str]] = []
    problems: List[str] = []

    for key, old, new in (
        ("blobs 个数", len(src_blobs), len(dst_blobs)),
        ("blobs 总字节", int(sum(src_blobs.values())), int(sum(dst_blobs.values()))),
        ("manifests 条目数", len(src_man), len(dst_man)),
    ):
        ok = new >= old
        rows.append(("models 模型库", key, old, new, "OK" if ok else "MISMATCH"))
        if not ok:
            problems.append(f"{key}: 旧 {old} > 新 {new}")

    matched = 0
    for name, size in sorted(src_blobs.items()):
        if name not in dst_blobs:
            rows.append(("models 模型库", f"blob {name[:23]}", size, "缺失", "MISMATCH"))
            problems.append(f"blob {name} 没有搬过来")
        elif dst_blobs[name] != size:
            rows.append(("models 模型库", f"blob {name[:23]}", size, dst_blobs[name], "MISMATCH"))
            problems.append(f"blob {name} 字节不等（旧 {size} / 新 {dst_blobs[name]}）")
        else:
            matched += 1

    for rel, content in sorted(src_man.items()):
        if rel not in dst_man:
            rows.append(("models 模型库", f"manifest {rel[-23:]}", "有", "缺失", "MISMATCH"))
            problems.append(f"manifest {rel} 没有搬过来")
        elif dst_man[rel] != content:
            rows.append(("models 模型库", f"manifest {rel[-23:]}", len(content), len(dst_man[rel]), "MISMATCH"))
            problems.append(f"manifest {rel} 内容不一致")
        else:
            matched += 1

    total = len(src_blobs) + len(src_man)
    rows.append((
        "models 模型库",
        "逐项同名同字节",
        total,
        matched,
        "OK" if matched == total else "MISMATCH",
    ))
    if matched != total:
        problems.append(f"逐项比对 {matched}/{total} 通过")
    return (not problems), rows, problems


def _copy_models_tree(src: Path, dst: Path, copier: Callable[[str, str], object]) -> List[str]:
    """把 src 的 blobs/manifests 逐个文件**合进** dst，返回本次新写出的文件（供回滚）。"""
    written: List[str] = []
    for sub in MODELS_SUBDIRS:
        sub_src = Path(src) / sub
        if not sub_src.is_dir():
            continue
        for dirpath, _dirs, names in os.walk(sub_src):
            rel_dir = os.path.relpath(dirpath, str(src))
            target_dir = Path(dst) / rel_dir
            target_dir.mkdir(parents=True, exist_ok=True)
            for name in names:
                src_file = Path(dirpath) / name
                dst_file = target_dir / name
                existed = dst_file.exists()
                copier(str(src_file), str(dst_file))
                if not existed:
                    written.append(str(dst_file))
    return written


def _rollback_written(written: List[str]) -> None:
    """只删**本次刚写出**的副本，旧位置一个文件都不碰。"""
    for path in written:
        try:
            os.remove(path)
        except FileNotFoundError:
            continue
        except OSError as exc:  # pragma: no cover
            print(f"  [警告] 回滚删除失败 {path}: {exc}")
    # 顺手清掉因回滚变空的目录（blobs/manifests 本身留给别的内容）
    for path in sorted(set(os.path.dirname(p) for p in written), key=len, reverse=True):
        d = path
        while d and os.path.isdir(d) and not os.listdir(d):
            try:
                os.rmdir(d)
            except OSError:
                break
            d = os.path.dirname(d)


def remove_old_location(path: Path, dst: Path) -> bool:
    """删旧位置。**只摘链接，不动真实目录**当它与落点是同一个物理目录时。"""
    try:
        if same_physical_dir(path, dst):
            # 旧位置只是一条指向软件目录的桥（软链 / 目录联接）：摘掉链接即可，
            # 绝不能 rmtree —— 那会把刚校验通过的模型本体删掉。
            if os.path.islink(path):
                os.unlink(path)
            else:
                os.rmdir(path)
            print(f"  [删旧] 摘除指向落点的旧链接（模型本体未动）：{path}")
            return True
        shutil.rmtree(path)
        print(f"  [删旧] 旧目录已删除：{path}")
        return True
    except FileNotFoundError:
        return True
    except OSError as exc:
        print(f"  [警告] 旧目录删除失败（模型已在新落点，可稍后手动清理）：{exc}")
        return False


def run_models(
    src: Path,
    dst: Path,
    apply: bool = False,
    keep_old: bool = False,
    copier: Optional[Callable[[str, str], object]] = None,
) -> int:
    """models 目标的完整流程。退出码：0 = 成功/已迁移；1 = 校验不通过（已回滚，旧目录完好）。"""
    src = Path(src)
    dst = Path(dst)
    copier = copier or shutil.copy2
    mode = "APPLY（真搬运）" if apply else "DRY-RUN（不写任何文件）"

    print("")
    print(f"=== 迁移计划 [{mode}] ===")
    print("[models] 本地模型库（Ollama 模型目录，D-28：搬完校验通过才删旧）")
    print(f"    旧位置：{src}  ({'存在' if src.exists() else '不存在'})")
    print(f"    目标位：{dst}")
    src_stats = ollama_dir_stats(src) if src.exists() else {"blobs": 0, "blob_bytes": 0, "manifests": 0}
    print(f"    将复制：blobs {src_stats['blobs']} 个 / {src_stats['blob_bytes']} 字节 / "
          f"manifests {src_stats['manifests']} 条")
    print(f"    --keep-old：{'保留旧目录' if keep_old else '校验通过后删除旧目录'}")

    if not src.exists():
        print("")
        print("  [跳过] 旧位置不存在：本机没有存量模型，无需迁移。")
        return 0

    if same_physical_dir(src, dst):
        print("")
        print("  [跳过] 旧位置与目标位是同一个物理目录（旧位置只是指向软件目录的链接）。")
        print("         模型本体本来就在软件目录内，没有需要搬运的数据。")
        if apply and not keep_old:
            remove_old_location(src, dst)
        elif keep_old:
            print("  [保留] 按 --keep-old 保留旧链接。")
        return 0

    ok_now, _rows_now, _problems_now = reconcile_models(src, dst)
    if ok_now and dst.exists():
        print("")
        print(f"  [跳过] 已迁移，跳过（目标已完整包含旧位置的内容）：{dst}")
        if apply and not keep_old:
            remove_old_location(src, dst)
        elif keep_old:
            print("  [保留] 按 --keep-old 保留旧目录。")
        return 0

    if not apply:
        print("")
        print("[DRY-RUN] 未写入任何文件。确认无误后加 --apply 真搬运。")
        return 0

    dst.mkdir(parents=True, exist_ok=True)
    print("")
    print(f"  [复制] {src} → {dst}")
    written = _copy_models_tree(src, dst, copier)

    ok, rows, problems = reconcile_models(src, dst)
    print_reconcile_table(rows)
    if not ok:
        print("")
        print("  [中止] 校验不通过，删除本次副本、旧目录原封不动：")
        for item in problems:
            print(f"    - {item}")
        _rollback_written(written)
        print(f"  [中止] 已回滚 {len(written)} 个新写文件；旧位置未删一字：{src}")
        return 1

    print("")
    print(f"  [校验通过] blobs {src_stats['blobs']} 个 / {src_stats['blob_bytes']} 字节 / "
          f"manifests {src_stats['manifests']} 条，逐项同名同字节。")

    print("")
    print("  [切换落点] 引擎启动时以 OLLAMA_MODELS 显式指向软件目录内：")
    print(f"             OLLAMA_MODELS={dst}")
    print("             （resolve_paths() 不再读 ~/.ollama/models，落点不会被系统残留带走）")

    if keep_old:
        print("")
        print(f"  [保留] 按 --keep-old 保留旧目录：{src}")
    else:
        print("")
        remove_old_location(src, dst)

    print("")
    print("=== 回滚方法 ===")
    print(f"  把模型目录指回旧位置即可：设 OLLAMA_MODELS={src} 后重启软件；")
    print("  模型是内容寻址的，blobs 同名即同内容，换个目录不会失效。")
    return 0


# ============================================================
# dsh-home 目标（T-194 = T-171 阶段 2，审计 A14）
# ============================================================
#
# AI 的会话记录 / profile 配置 / 插件安装位置 / 工作区都在 DSH home 里，此前写在
# **软件目录之外**的探针目录（paths.LEGACY_DSH_HOME_DIR），违反 D-25。
# 与 episodic/reader 同口径：**只复制不移动** —— 旧目录原样留着（不改名、不删除），
# 所以回滚只是把 DSH_HOME 指回旧目录，一个字节都不用搬回来。
# 铁律 4：profiles 下的 node_modules **不复制**（几千文件 + 平台相关），
# 依赖用联接或重装（dsh/lzh-plugin/verify-brain.sh ① 就是幂等重接的那份做法）。

DSH_HOME_ITEMS = ("sessions", "storages", "profiles", "workspace")
DSH_SKIP_DIRS = frozenset({"node_modules"})


def default_dsh_home_src() -> Path:
    """旧 DSH home（软件目录之外，只作迁移的只读源）。"""
    return Path(lzh_paths.LEGACY_DSH_HOME_DIR)


def _files_under(path: Path) -> int:
    path = Path(path)
    if not path.is_dir():
        return 0
    total = 0
    for _dirpath, _dirs, names in os.walk(path):
        total += len(names)
    return total


def _dirs_under(path: Path) -> int:
    path = Path(path)
    if not path.is_dir():
        return 0
    try:
        with os.scandir(path) as it:
            return sum(1 for entry in it if entry.is_dir())
    except OSError:
        return 0


def dsh_home_counts(root: Path) -> Dict[str, int]:
    """对账四件套：sessions 文件数 / storages 文件数 / profiles 目录数 / workspace 文件数。"""
    root = Path(root)
    return {
        "sessions": _files_under(root / "sessions"),
        "storages": _files_under(root / "storages"),
        "profiles": _dirs_under(root / "profiles"),
        "workspace": _files_under(root / "workspace"),
    }


def _tree_bytes(path: Path, skip: Optional[frozenset] = None) -> int:
    """目录字节数（dry-run 要报"多大"）。skip 里的目录整棵不计入。"""
    path = Path(path)
    if not path.is_dir():
        return 0
    total = 0
    for dirpath, dirnames, filenames in os.walk(path):
        if skip:
            dirnames[:] = [d for d in dirnames if d not in skip]
        for name in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:  # pragma: no cover - 权限/占用
                continue
    return total


def _mb(n: int) -> str:
    return f"{int(n) / 1048576:.1f} MB"


def _inside_software_dir(path: Path) -> bool:
    """目标是否落在软件目录内（D-25 的硬要求，dry-run 里直接打给人看）。"""
    try:
        Path(path).resolve().relative_to(Path(lzh_paths.REPO_ROOT).resolve())
        return True
    except (ValueError, OSError):
        return False


def _node_modules_count(root: Path) -> int:
    """profiles 下 node_modules 目录数（只统计、只打印；铁律 4 要求一个都不复制）。"""
    root = Path(root) / "profiles"
    if not root.is_dir():
        return 0
    total = 0
    for _dirpath, dirnames, _names in os.walk(root):
        total += sum(1 for name in dirnames if name == "node_modules")
        # 剪枝：只数复制器真正会停下的那一层，嵌套的 node_modules 不重复计数
        dirnames[:] = [d for d in dirnames if d not in DSH_SKIP_DIRS]
    return total


def _profiles_with_deps(root: Path) -> List[str]:
    """profiles 下**顶层**带 node_modules 的 profile 名（迁移后需要接依赖的名单）。"""
    profiles = Path(root) / "profiles"
    if not profiles.is_dir():
        return []
    names: List[str] = []
    for entry in sorted(profiles.iterdir()):
        if entry.is_dir() and (entry / "node_modules").is_dir():
            names.append(entry.name)
    return names


def _copy_dsh_tree(
    src: Path,
    dst: Path,
    copier: Callable[[str, str], object],
) -> Tuple[List[str], List[str]]:
    """把 src 逐个文件合进 dst（跳过 node_modules），返回 (新写出的文件, 新建的目录)。"""
    written: List[str] = []
    created: List[str] = []
    src = Path(src)
    dst = Path(dst)
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = sorted(d for d in dirnames if d not in DSH_SKIP_DIRS)
        rel = os.path.relpath(dirpath, src)
        target_dir = dst if rel == os.curdir else dst / rel
        if not target_dir.is_dir():
            target_dir.mkdir(parents=True, exist_ok=True)
            created.append(str(target_dir))
        for name in sorted(filenames):
            target_file = target_dir / name
            if target_file.exists():  # 目标已有同名文件：不覆盖（只增不改）
                continue
            copier(str(Path(dirpath) / name), str(target_file))
            written.append(str(target_file))
    return written, created


def reconcile_dsh_home(
    src: Path,
    dst: Path,
    counter: Optional[Callable[[Path], Dict[str, int]]] = None,
) -> Tuple[bool, List[Tuple[str, str, object, object, str]]]:
    """四项逐项相等才算通过（严格相等：少一个文件就是失败的迁移，不是"差不多"）。

    计数默认来自 dsh_home_counts；测试可注入 counter 造"少一个文件"的桩，
    用来证明对账真的会拦下不合格的迁移（不是只打印一张好看的表）。
    """
    count = counter or dsh_home_counts
    old = count(Path(src))
    new = count(Path(dst))
    rows: List[Tuple[str, str, object, object, str]] = []
    problems: List[str] = []
    labels = {
        "sessions": "sessions 文件数",
        "storages": "storages 文件数",
        "profiles": "profiles 目录数",
        "workspace": "workspace 文件数",
    }
    for key in DSH_HOME_ITEMS:
        same = old.get(key) == new.get(key)
        rows.append(("A14 DSH home", labels[key], old.get(key), new.get(key), "OK" if same else "MISMATCH"))
        if not same:
            problems.append(f"{labels[key]}: 旧 {old.get(key)} / 新 {new.get(key)}")
    leaked = _node_modules_count(dst)
    rows.append(("A14 DSH home", "node_modules（应 0）", 0, leaked, "OK" if leaked == 0 else "MISMATCH"))
    if leaked:
        problems.append(f"node_modules 被复制了 {leaked} 个目录（铁律 4）")
    return (not problems), rows, problems


def print_dsh_table(rows: List[Tuple[str, str, object, object, str]]) -> None:
    print("")
    print("=== 对账表（文件数 / 目录数）===")
    print(f"{'项目':<16}{'口径':<24}{'旧':>10}{'新':>10}  判定")
    for label, key, old, new, verdict in rows:
        print(f"{label:<16}{key:<24}{str(old):>10}{str(new):>10}  {verdict}")


def _rollback_dsh(written: List[str], created: List[str]) -> None:
    """只删**本次刚写出**的副本；旧目录一个文件都不碰。"""
    for path in written:
        try:
            os.remove(path)
        except FileNotFoundError:
            continue
        except OSError as exc:  # pragma: no cover
            print(f"  [警告] 回滚删除失败 {path}: {exc}")
    for path in sorted(created, key=len, reverse=True):
        try:
            os.rmdir(path)  # 只删空目录：里面若有别人的东西会失败，正好
        except OSError:
            continue


def run_dsh_home(
    src: Path,
    dst: Path,
    apply: bool = False,
    copier: Optional[Callable[[str, str], object]] = None,
    counter: Optional[Callable[[Path], Dict[str, int]]] = None,
) -> int:
    """dsh-home 目标。退出码：0 = 成功/已迁移跳过；1 = 对账不通过（已回滚，旧目录完好）。"""
    src = Path(src)
    dst = Path(dst)
    copier = copier or shutil.copy2
    mode = "APPLY（真复制）" if apply else "DRY-RUN（不写任何文件）"
    src_counts = dsh_home_counts(src) if src.exists() else {k: 0 for k in DSH_HOME_ITEMS}
    src_bytes = {key: _tree_bytes(src / key, DSH_SKIP_DIRS) for key in DSH_HOME_ITEMS}
    copyable_files = sum(v for k, v in src_counts.items() if k != "profiles")
    copyable_bytes = sum(src_bytes.values())
    nm_dirs = _node_modules_count(src)
    nm_bytes = max(0, _tree_bytes(src / "profiles") - src_bytes["profiles"])

    print("")
    print(f"=== 迁移计划 [{mode}] ===")
    print("[dsh-home] DSH 内核 home（会话记录 / profile / 插件 / 工作区）")
    print(f"    旧位置：{src}  ({'存在' if src.exists() else '不存在'})")
    print(f"    目标位：{dst}  （软件目录内：{'是' if _inside_software_dir(dst) else '否'}）")
    for key in DSH_HOME_ITEMS:
        unit = "个目录" if key == "profiles" else "个文件"
        print(f"    将复制：{key:<10} {src_counts[key]:>5} {unit}  {_mb(src_bytes[key])}")
    print(f"    合计  ：{copyable_files} 个文件 + {src_counts['profiles']} 个 profile 目录，{_mb(copyable_bytes)}")
    print(f"    不复制：node_modules（{nm_dirs} 个目录 / {_mb(nm_bytes)}，铁律 4：改用联接或重装）")
    print("    旧目录：原样保留（只复制不移动，不改名、不删除）")
    print("    建议先关闭软件再 --apply（会话文件正在追加会写进半个文件，对账会拦下）")

    if not src.exists():
        print("")
        print("  [跳过] 旧位置不存在：本机没有存量 DSH home，无需迁移。")
        return 0

    if dst.exists() and any(src_counts.values()) and dsh_home_counts(dst) == src_counts:
        print("")
        print(f"  [跳过] 已迁移，跳过（四项计数已与旧位置相等）：{dst}")
        return 0

    if not apply:
        print("")
        print("[DRY-RUN] 未写入任何文件。确认无误后加 --apply 真复制。")
        return 0

    print("")
    print(f"  [复制] {src} → {dst}（跳过 node_modules）")
    written, created = _copy_dsh_tree(src, dst, copier)
    print(f"  [复制] 新写出 {len(written)} 个文件（新建 {len(created)} 个目录），node_modules 未复制")

    ok, rows, problems = reconcile_dsh_home(src, dst, counter=counter)
    print_dsh_table(rows)
    if not ok:
        print("")
        print("  [中止] 对账不通过，删除本次副本、旧目录原封不动：")
        for item in problems:
            print(f"    - {item}")
        _rollback_dsh(written, created)
        print(f"  [中止] 已回滚 {len(written)} 个新写文件；旧位置未动一字：{src}")
        return 1

    print("")
    print("  [对账通过] 四项计数与旧位置相等。")
    deps = _profiles_with_deps(src)
    if deps:
        print("")
        print(f"  [依赖未复制] 这些 profile 的 node_modules 还在旧目录里（铁律 4），二选一：")
        print("    · 联接：cmd //c mklink //J \"<目标>/profiles/<p>/node_modules\" \"<旧>/profiles/<p>/node_modules\"")
        print("    · 重装：cd <目标>/profiles/<p> && pnpm install")
        print("    · lzh-brain 可以直接跑 sh dsh/lzh-plugin/verify-brain.sh（① 幂等重建插件链接）")
        for name in deps:
            print(f"      - {name}")

    print("")
    print("=== 旧目录留版（只复制不移动）===")
    print(f"  旧目录原样保留、未改名、未删除：{src}")
    print("  这是数据安全的兜底：新落点对不上时直接回到旧目录，不需要先把数据搬回来。")

    print("")
    print("=== 回滚方法 ===")
    print(f"  把 DSH_HOME 指回旧目录再重启软件：DSH_HOME={src}")
    print("  （写进 backend/.env 那一行，或删掉它让代码默认值生效）")
    print("  新落点是纯副本，回滚时删不删都不影响数据完整性。")
    return 0


# ============================================================
# 输出
# ============================================================

def _fmt_counts(counts: Dict[str, object]) -> str:
    if not counts:
        return "（空）"
    if "files" in counts and "bytes" in counts:
        return f"{counts['files']} 文件 / {counts['bytes']} 字节"
    return str(sum(int(v) for v in counts.values())) + " 行"


def print_plan(items: List[Item], apply: bool) -> None:
    mode = "APPLY（真复制）" if apply else "DRY-RUN（不写任何文件）"
    print("")
    print(f"=== 迁移计划 [{mode}] ===")
    for item in items:
        flag = "存在" if item.src.exists() else "不存在"
        print(f"[{item.kind}] {item.label}")
        print(f"    旧位置：{item.src}  ({flag})")
        print(f"    目标位：{item.dst}")
        if item.src.exists():
            print(f"    将复制：{_fmt_counts(source_counts(item))}")


def print_reconcile_table(rows: List[Tuple[str, str, object, object, str]]) -> None:
    print("")
    print("=== 对账表（逐表 count(*) / collection 条数）===")
    print(f"{'项目':<40}{'表/collection':<30}{'旧库':>10}{'新库':>10}  判定")
    for label, key, old, new, verdict in rows:
        print(f"{label:<40}{key:<30}{str(old):>10}{str(new):>10}  {verdict}")


def _print_retired(retired: List[Tuple[Path, Path]]) -> None:
    if not retired:
        return
    print("")
    print("=== 旧文件留版（只改名，不删除）===")
    for old, new in retired:
        print(f"{old}\n  → {new}")


# ============================================================
# 主流程
# ============================================================

def _reconcile(item: Item) -> Tuple[bool, List[Tuple[str, str, object, object, str]]]:
    try:
        old = source_counts(item)
        new = target_counts(item)
    except Exception as exc:  # 读不出来也算对账失败，绝不放行
        print(f"  [对账异常] {item.label}: {exc}")
        return False, [(item.label, "（读取失败）", "-", "-", "中止")]

    ok = old == new
    rows: List[Tuple[str, str, object, object, str]] = []
    if item.kind == "dirtree":
        rows.append((item.label, "files", old.get("files"), new.get("files"),
                     "OK" if old.get("files") == new.get("files") else "MISMATCH"))
        rows.append((item.label, "bytes", old.get("bytes"), new.get("bytes"),
                     "OK" if old.get("bytes") == new.get("bytes") else "MISMATCH"))
    elif not (set(old) | set(new)):
        rows.append((item.label, "（无表 / 无 collection）", 0, 0, "OK"))
    else:
        for key in sorted(set(old) | set(new)):
            same = old.get(key) == new.get(key)
            rows.append((item.label, key, old.get(key), new.get(key),
                         "OK" if same else "MISMATCH"))
    return ok, rows


def default_ollama_models_root() -> Path:
    """系统 Ollama 的模型目录（只作为搬运来源；运行期落点永远在软件目录内）。"""
    from app.core.ollama_manager import legacy_ollama_models_dir

    return Path(legacy_ollama_models_dir())


def run(
    target: str = "all",
    data_dir: Optional[Path] = None,
    episodic_root: Optional[Path] = None,
    reader_root: Optional[Path] = None,
    apply: bool = False,
    keep_old: bool = False,
    models_root: Optional[Path] = None,
    dsh_home_src: Optional[Path] = None,
    copier: Optional[Callable[[str, str], object]] = None,
    counter: Optional[Callable[[Path], Dict[str, int]]] = None,
) -> int:
    data_dir = Path(data_dir) if data_dir else default_data_dir()

    if target == "dsh-home":
        # T-194：与 models 一样是独立流程（四项对账 + 只复制不移动），不要塞进下面的循环。
        return run_dsh_home(
            Path(dsh_home_src) if dsh_home_src else default_dsh_home_src(),
            data_dir / "dsh-home",
            apply=apply,
            copier=copier,
            counter=counter,
        )

    if target == "models":
        # D-28 的流程与前三项不同（搬完删旧），单独走一条路，不要塞进下面的循环。
        return run_models(
            Path(models_root) if models_root else default_ollama_models_root(),
            data_dir / "models",
            apply=apply,
            keep_old=keep_old,
            copier=copier,
        )

    episodic_root = Path(episodic_root) if episodic_root else default_episodic_root()
    reader_root = Path(reader_root) if reader_root else default_reader_root()

    items = build_plan(target, data_dir, episodic_root, reader_root)
    print_plan(items, apply)

    if not apply:
        print("")
        print("[DRY-RUN] 未写入任何文件。确认无误后加 --apply 真复制。")
        return 0

    all_rows: List[Tuple[str, str, object, object, str]] = []
    retired: List[Tuple[Path, Path]] = []

    for item in items:
        print("")
        print(f"--- {item.label} ---")
        if not item.src.exists():
            print(f"  [跳过] 旧文件不存在（可能已迁移）：{item.src}")
            continue
        if dst_is_populated(item):
            print(f"  [跳过] 已迁移，跳过（目标已有数据）：{item.dst}")
            continue
        if item.dst.exists():
            squashed = item.dst.with_name(item.dst.name + ".pre-import-" + stamp())
            item.dst.rename(squashed)
            print(f"  [提示] 目标原是空壳，已改名留版：{squashed}")

        item.dst.parent.mkdir(parents=True, exist_ok=True)
        _copy(item)

        ok, rows = _reconcile(item)
        all_rows.extend(rows)
        print_reconcile_table(rows)
        if not ok:
            print(f"  [中止] 对账不通过，回滚本次副本：{item.dst}")
            _rollback(item)
            print("  [中止] 旧文件未被改名、未被删除，数据完好。")
            return 1

        done = _retire_source(item)
        if done is not None:
            retired.append((item.src, done))

    print_reconcile_table(all_rows)
    _print_retired(retired)
    print("")
    print("=== 回滚方法（随时可回，落点由环境变量决定）===")
    print(f"  情节记忆：把旧文件改回原名，并设 LIZUI_DATA_DIR={episodic_root}")
    print(f"  AI-Reader：设 AI_READER_DATA_DIR={reader_root}")
    print("  （或指向旧库存档目录 data\\legacy-ai-reader-v2）")
    print("  两个变量都必须在启动软件前设置；代码在调用时解析，不缓存。")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="把 ~/.novel_assistant 与 ~/.ai-reader-v2 搬进软件目录（只复制不移动）"
    )
    parser.add_argument(
        "--target", choices=["episodic", "reader", "models", "dsh-home", "all"], default="all"
    )
    parser.add_argument("--apply", action="store_true", help="真复制（默认 dry-run）")
    parser.add_argument("--dry-run", action="store_true", help="显式 dry-run（默认行为）")
    parser.add_argument("--data-dir", default=None, help="软件目录内的数据根（默认 DATA_DIR）")
    parser.add_argument("--episodic-root", default=None, help="旧情节记忆目录（默认 ~/.novel_assistant）")
    parser.add_argument("--reader-root", default=None, help="旧 AI-Reader 目录（默认 ~/.ai-reader-v2）")
    parser.add_argument("--models-root", default=None, help="旧 Ollama 模型目录（默认 ~/.ollama/models）")
    parser.add_argument("--dsh-home-src", default=None, help="旧 DSH home 目录（默认软件目录外的探针目录）")
    parser.add_argument(
        "--keep-old",
        action="store_true",
        help="搬运校验通过后保留旧目录（models 目标默认会删旧，见 D-28）",
    )
    args = parser.parse_args(argv)

    if args.apply and args.dry_run:
        parser.error("--apply 与 --dry-run 互斥")

    return run(
        target=args.target,
        data_dir=Path(args.data_dir) if args.data_dir else None,
        episodic_root=Path(args.episodic_root) if args.episodic_root else None,
        reader_root=Path(args.reader_root) if args.reader_root else None,
        apply=bool(args.apply),
        keep_old=bool(args.keep_old),
        models_root=Path(args.models_root) if args.models_root else None,
        dsh_home_src=Path(args.dsh_home_src) if args.dsh_home_src else None,
    )


if __name__ == "__main__":
    raise SystemExit(main())

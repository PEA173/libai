"""
梨最好食小说创作软件 - 备份健康监测与在线自愈服务
防止双盘备份静默衰减，外接盘掉线强告警，提供统一的健康评估与一键在线备份能力。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("backup_health")

DEFAULT_BACKUP_ROOTS = [
    Path("E:/梨最好食数据备份"),
    Path("F:/梨最好食数据备份"),
]


class BackupHealthService:
    @staticmethod
    def inspect_target(root: Path) -> dict:
        """检查单个备份目标的状态与衰减情况"""
        root = Path(root)
        drive = root.drive
        res = {
            "path": str(root),
            "drive": drive,
            "exists": False,
            "drive_mounted": True,
            "latest_stamp": None,
            "age_days": None,
            "size_mb": 0.0,
            "level": "CRITICAL",
            "message": "",
        }

        # 检查盘符是否存在（Windows 环境）
        if drive:
            drive_root = Path(f"{drive}/")
            if not drive_root.exists():
                res["drive_mounted"] = False
                res["level"] = "CRITICAL"
                res["message"] = f"盘符 {drive} 未连接或外接驱动器已拔出"
                return res

        if not root.exists():
            res["level"] = "CRITICAL"
            res["message"] = f"备份目录不存在，从未执行过备份"
            return res

        res["exists"] = True
        latest_file = root / "latest.txt"
        if not latest_file.exists():
            res["level"] = "CRITICAL"
            res["message"] = "未找到 latest.txt 备份标记，备份不完整或已损坏"
            return res

        try:
            stamp = latest_file.read_text(encoding="utf-8", errors="replace").strip()
            res["latest_stamp"] = stamp
            target_dir = root / stamp
            if not target_dir.exists():
                res["level"] = "CRITICAL"
                res["message"] = f"最新标记指向 {stamp}，但备份实际目录缺失"
                return res

            mtime = target_dir.stat().st_mtime
            age_days = round((time.time() - mtime) / 86400, 1)
            res["age_days"] = age_days

            # 计算总大小（轻量计算）
            try:
                manifest_file = target_dir / "manifest.json"
                if manifest_file.exists():
                    manifest_data = json.loads(manifest_file.read_text(encoding="utf-8", errors="replace"))
                    res["size_mb"] = round(manifest_data.get("total_bytes", 0) / 1048576, 1)
                else:
                    total_bytes = sum(f.stat().st_size for f in target_dir.rglob("*") if f.is_file())
                    res["size_mb"] = round(total_bytes / 1048576, 1)
            except Exception:
                res["size_mb"] = 0.0

            if age_days <= 7.0:
                res["level"] = "HEALTHY"
                res["message"] = f"备份新鲜（{age_days} 天前）"
            elif age_days <= 14.0:
                res["level"] = "WARNING"
                res["message"] = f"备份略有衰减（{age_days} 天前，建议更新）"
            else:
                res["level"] = "CRITICAL"
                res["message"] = f"备份已严重衰减（{age_days} 天前，存在数据丢失风险！）"

        except Exception as e:
            logger.error(f"[备份健康检查] 检查 {root} 失败: {e}")
            res["level"] = "CRITICAL"
            res["message"] = f"读取备份状态异常: {e}"

        return res

    @classmethod
    def check_backup_health(cls, roots: Optional[List[Path]] = None) -> dict:
        """评估所有候选盘符的备份健康度并给出全局警报等级"""
        targets = [Path(r) for r in roots] if roots else DEFAULT_BACKUP_ROOTS
        reports = [cls.inspect_target(t) for t in targets]

        healthy_count = sum(1 for r in reports if r["level"] == "HEALTHY")
        warning_count = sum(1 for r in reports if r["level"] == "WARNING")
        critical_count = sum(1 for r in reports if r["level"] == "CRITICAL")

        if healthy_count >= 2:
            overall = "HEALTHY"
            overall_msg = "双盘副本均保持最新健康状态"
        elif healthy_count == 1:
            overall = "WARNING"
            overall_msg = "仅有一份最新副本，另一盘缺失或衰减，失去双盘容灾能力"
        elif warning_count > 0:
            overall = "WARNING"
            overall_msg = "所有备份均已超期衰减，建议尽快执行一键备份"
        else:
            overall = "CRITICAL"
            overall_msg = "无任何有效近期数据副本，数据面临严重安全隐患！"

        return {
            "overall_level": overall,
            "overall_message": overall_msg,
            "reports": reports,
            "checked_at": datetime.now().isoformat(),
        }

    @staticmethod
    def backup_single_sqlite(src: Path, dst: Path) -> Tuple[int, int]:
        """在线热备份 SQLite 数据库，安全处理并发锁"""
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            try:
                dst.unlink()
            except OSError as _unlink_err:
                logger.debug("[备份] 清理临时文件跳过: %s", _unlink_err)
        conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        try:
            target = sqlite3.connect(str(dst))
            try:
                conn.backup(target)
            finally:
                target.close()
            rows = 0
            for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                try:
                    rows += conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                except sqlite3.Error as _cnt_err:
                    logger.debug("[备份] 统计表行数跳过: %s", _cnt_err)
        finally:
            conn.close()
        return rows, dst.stat().st_size

    @classmethod
    def trigger_backup(
        cls,
        dest_root: Optional[Path] = None,
        data_dir: Optional[Path] = None,
        light: bool = True,
    ) -> dict:
        """触发执行在线热备份"""
        # 确定目标目录
        target_root = Path(dest_root) if dest_root else DEFAULT_BACKUP_ROOTS[0]
        try:
            target_root.mkdir(parents=True, exist_ok=True)
        except (PermissionError, OSError) as e:
            logger.error(f"[备份触发] 目标目录不可写或盘符不存在: {target_root}, 错误: {e}")
            return {
                "success": False,
                "error": str(e),
                "message": f"目标路径 {target_root} 无法写入或盘符离线，请检查外接盘连接",
            }

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = target_root / stamp
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return {"success": False, "error": str(e), "message": f"创建备份目录失败: {e}"}

        # 批次 S / P1-5：业务库真源是 app.core.paths.DATA_DIR（尊重 LIZUI_DATA_DIR 改道）。
        # 旧写法 Path(__file__).parent.parent.parent / "data" 指向代码目录 backend/data，
        # 安装版那里只有 gepa/models，导致备份"成功"但一个业务库都没拷到。
        if data_dir:
            source_data = Path(data_dir)
        else:
            try:
                from app.core.paths import DATA_DIR as _DATA_DIR
                source_data = Path(_DATA_DIR)
            except Exception as _paths_err:  # noqa: BLE001 -  paths 不可用退回代码目录，如实记录
                logger.warning(f"[备份触发] 无法读取 DATA_DIR，退回代码目录: {_paths_err}")
                source_data = Path(__file__).resolve().parent.parent.parent / "data"
        total_bytes = 0
        t0 = time.monotonic()
        items = {}

        # 核心数据库热备
        dbs_to_backup = [
            "app.db",
            "novel_assistant.db",
            "incubation.db",
            "llm_result_cache.db",
        ]
        verification: Dict[str, dict] = {}
        for db_name in dbs_to_backup:
            src_file = source_data / db_name
            if src_file.exists():
                try:
                    rows, size = cls.backup_single_sqlite(src_file, dest / "data" / db_name)
                    total_bytes += size
                    # 批次 S / P1-5：备份文件校验——副本必须能打开且行数与原库一致，
                    # 否则「备份成功」只是拷了个坏文件，用户要恢复时才发现。
                    backup_file = dest / "data" / db_name
                    src_rows, dst_rows = 0, 0
                    integrity_ok = False
                    try:
                        src_conn = sqlite3.connect(f"file:{src_file}?mode=ro", uri=True)
                        dst_conn = sqlite3.connect(f"file:{backup_file}?mode=ro", uri=True)
                        try:
                            src_rows = src_conn.execute(
                                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
                            ).fetchone()[0]
                            dst_rows = dst_conn.execute(
                                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
                            ).fetchone()[0]
                            integrity_ok = (
                                dst_conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                                and src_rows == dst_rows
                            )
                        finally:
                            src_conn.close()
                            dst_conn.close()
                    except sqlite3.Error as verify_err:
                        logger.warning(f"[备份校验] {db_name} 校验失败: {verify_err}")
                    verification[db_name] = {
                        "verified": integrity_ok,
                        "source_tables": src_rows,
                        "backup_tables": dst_rows,
                    }
                    items[f"data/{db_name}"] = {
                        "bytes": size, "rows": rows, "verified": integrity_ok,
                    }
                except Exception as db_err:
                    logger.warning(f"[备份触发] 数据库 {db_name} 备份遇到异常: {db_err}")
                    verification[db_name] = {"verified": False, "error": str(db_err)}

        # 写入清单与 latest.txt
        all_verified = bool(verification) and all(
            v.get("verified") for v in verification.values()
        )
        manifest = {
            "started": stamp,
            "items": items,
            "verification": verification,
            "all_verified": all_verified,
            "source_data": str(source_data),
            "total_bytes": total_bytes,
            "seconds": round(time.monotonic() - t0, 1),
        }
        try:
            (dest / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            (target_root / "latest.txt").write_text(stamp, encoding="utf-8")
        except Exception as write_err:
            return {"success": False, "error": str(write_err), "message": f"写入清单失败: {write_err}"}

        return {
            "success": True,
            "dest": str(dest),
            "stamp": stamp,
            "total_bytes": total_bytes,
            "size_mb": round(total_bytes / 1048576, 1),
            "seconds": manifest["seconds"],
            "verified": all_verified,
            "source_data": str(source_data),
            "message": (
                "备份完成，文件已校验"
                if all_verified else
                "备份文件已生成，但校验未通过，请检查备份完整性"
            ),
        }

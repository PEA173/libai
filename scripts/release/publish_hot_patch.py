"""
publish_hot_patch.py — 梨白热更新补丁发布脚本

把少量可热更文件打成签名 .lzhupd 补丁 + hot-meta.json，上传到基线版
GitHub Release（tag v<base_version>）的资产里；客户端经 Worker
GET /updates/hot-meta 发现补丁，再走 /updates/<file> 下载。

用法（在仓库根目录执行）：
  # 私钥只经环境变量或仓库外文件注入，绝不写进仓库、绝不打印
  $env:LZH_UPDATE_SIGNING_KEY = "<base64 32 字节 Ed25519 种子>"
  $env:GH_TOKEN = "<Fine-grained PAT for PEA173/libai>"
  backend\\venv_win\\Scripts\\python.exe scripts\\release\\publish_hot_patch.py `
      --base-version 1.0.73 --patch-version 1.0.73.1 `
      --files skills/foo/SKILL.md backend/app/api/bar.py `
      --delete skills/old/SKILL.md `
      --notes "修复说明"

  # 只在本地构建验证、不上传：
  ... publish_hot_patch.py --base-version 1.0.73 --patch-version 1.0.73.1 `
      --files skills/foo/SKILL.md --notes "修复说明" --dry-run

路径映射（仓库路径 -> 安装版 resources 相对路径，补丁 payload 用安装版路径）：
  ui-frontend/dist/**          -> frontend/**
  skills/**                    -> skills/**
  contracts/**                 -> backend/_internal/contracts/**
  backend/config/contracts/**  -> backend/_internal/config/contracts/**
  dsh/lzh-plugin/**            -> backend/_internal/dsh/lzh-plugin/**
  backend/app/**/*.py          -> backend/hotpatch_overlay/app/**/*.py
  backend/app/**（非 .py）     -> backend/_internal/app/**
其余路径（桌面壳/二进制/数据/密钥等）一律拒绝，不能热更，须发整包。

安全口径：
  - 无私钥明示拒绝，绝不产出无签名补丁；
  - 有公钥文件时构建后自验签（默认 backend/config/update_public_key.txt，
    可用 --public-key-file 指定），验不过删除产物并拒绝；
  - 非 dry-run 无 GH_TOKEN 明示拒绝；同名旧资产先删后传，
    先传补丁包、最后传 hot-meta.json，避免客户端读到指向缺失文件的 meta。
"""
from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import json
import os
import re
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PUBLIC_KEY_FILE = REPO_ROOT / "backend" / "config" / "update_public_key.txt"

OWNER = os.environ.get("RELEASE_GH_OWNER", "PEA173").strip()
REPO = os.environ.get("RELEASE_GH_REPO", "libai").strip()

_VERSION_RE = re.compile(r"^\d+(\.\d+)+$")
# 即便落在可映射目录下也绝不热更的敏感文件
_SENSITIVE_NAME_RE = re.compile(
    r"(^\.env($|\.)|\.(pem|key|p12|pfx)$|^id_rsa|^id_ed25519|update_signing|signing_key)",
    re.IGNORECASE,
)


def _err(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)


def map_repo_path(raw: str) -> str | None:
    """仓库相对路径 -> 安装版 resources 相对路径；不可热更返回 None。"""
    p = str(raw or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not p or p.startswith("/") or ":" in p.split("/")[0]:
        return None
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts or any(x == ".." for x in parts):
        return None
    p = "/".join(parts)
    if _SENSITIVE_NAME_RE.search(parts[-1]):
        return None

    def rest(prefix: str) -> str | None:
        if p.startswith(prefix) and len(p) > len(prefix):
            return p[len(prefix):]
        return None

    r = rest("ui-frontend/dist/")
    if r:
        return f"frontend/{r}"
    r = rest("backend/config/contracts/")
    if r:
        return f"backend/_internal/config/contracts/{r}"
    r = rest("contracts/")
    if r:
        return f"backend/_internal/contracts/{r}"
    r = rest("dsh/lzh-plugin/")
    if r:
        return f"backend/_internal/dsh/lzh-plugin/{r}"
    r = rest("skills/")
    if r:
        return f"skills/{r}"
    r = rest("backend/app/")
    if r:
        if r.lower().endswith(".py"):
            return f"backend/hotpatch_overlay/app/{r}"
        return f"backend/_internal/app/{r}"
    return None


def _flatten(groups: list[list[str]] | None) -> list[str]:
    out: list[str] = []
    for g in groups or []:
        out.extend(g)
    return out


def _load_signing_key(key_file: str | None) -> str:
    if key_file:
        p = Path(key_file).expanduser()
        if not p.is_file():
            raise ValueError(f"签名私钥文件不存在: {p}")
        # 取首个非空行，容忍文件带换行/注释空行
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                return line.strip()
        return ""
    return os.environ.get("LZH_UPDATE_SIGNING_KEY", "").strip()


def _validate_signing_key(key_b64: str) -> None:
    try:
        raw = base64.b64decode(key_b64, validate=True)
    except Exception as exc:
        raise ValueError("签名私钥不是合法 base64（须为 base64 的 32 字节 Ed25519 种子）") from exc
    if len(raw) != 32:
        raise ValueError(f"签名私钥长度不对：解码后 {len(raw)} 字节，须为 32 字节 Ed25519 种子")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _upload_to_github(base_version: str, bundle_path: Path, meta_path: Path) -> int:
    token = os.environ.get("GH_TOKEN", "").strip()
    if not token:
        _err(
            "GH_TOKEN 环境变量缺失，拒绝上传。\n"
            "  设置方式（只放内存/用户环境变量，绝不写进仓库）：$env:GH_TOKEN='...'\n"
            "  只想本地构建验证请加 --dry-run。"
        )
        return 1

    import httpx

    tag = f"v{base_version}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    with httpx.Client(timeout=httpx.Timeout(300.0, connect=30.0), follow_redirects=True) as client:
        r_rel = client.get(
            f"https://api.github.com/repos/{OWNER}/{REPO}/releases/tags/{tag}",
            headers=headers,
        )
        if r_rel.status_code == 404:
            _err(f"基线版 Release {tag} 不存在（{OWNER}/{REPO}），补丁无处挂载；请先发布整包 {tag}。")
            return 1
        if r_rel.status_code != 200:
            _err(f"查询 Release {tag} 失败: HTTP {r_rel.status_code} {r_rel.text[:300]}")
            return 1
        rel = r_rel.json()

        # 资产可能超过默认分页 30，单独拉满一页
        existing: dict[str, int] = {}
        assets_url = rel.get("assets_url") or ""
        if assets_url:
            r_assets = client.get(assets_url, headers=headers, params={"per_page": 100})
            if r_assets.status_code == 200:
                existing = {a["name"]: a["id"] for a in r_assets.json()}
        if not existing:
            existing = {a["name"]: a["id"] for a in rel.get("assets", [])}

        upload_base = rel["upload_url"].split("{")[0]
        # 先传补丁包、最后传 hot-meta.json，避免客户端读到指向缺失文件的 meta
        for local_file, content_type in (
            (bundle_path, "application/octet-stream"),
            (meta_path, "application/json"),
        ):
            name = local_file.name
            if name in existing:
                r_del = client.delete(
                    f"https://api.github.com/repos/{OWNER}/{REPO}/releases/assets/{existing[name]}",
                    headers=headers,
                )
                if r_del.status_code not in (200, 204):
                    _err(f"删除同名旧资产 {name} 失败: HTTP {r_del.status_code} {r_del.text[:300]}")
                    return 1
                print(f"已删除同名旧资产: {name}", flush=True)
            print(f"上传 {name} ({local_file.stat().st_size} bytes) -> {tag} ...", flush=True)
            r_up = client.post(
                f"{upload_base}?name={name}",
                headers={**headers, "Content-Type": content_type},
                content=local_file.read_bytes(),
            )
            if r_up.status_code not in (200, 201):
                _err(f"上传 {name} 失败: HTTP {r_up.status_code} {r_up.text[:300]}")
                return 1
            print(f"  OK -> {r_up.json().get('browser_download_url', '')}", flush=True)

        print(f"DONE! 补丁已挂到 {tag}: {rel.get('html_url', '')}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="构建签名热更新补丁（.lzhupd + hot-meta.json）并上传到基线版 Release",
    )
    parser.add_argument("--base-version", required=True, help="基线整包版本，如 1.0.73")
    parser.add_argument(
        "--patch-version", required=True,
        help="补丁版本，须以 base 为前缀且更长，如 1.0.73.1",
    )
    parser.add_argument(
        "--files", action="append", nargs="+", metavar="PATH",
        help="要热更的仓库相对路径（可多个，可重复传 --files）",
    )
    parser.add_argument(
        "--delete", action="append", nargs="+", metavar="PATH",
        help="要在安装版删除的仓库相对路径（可选，同样走路径映射）",
    )
    parser.add_argument("--notes", default="", help="更新说明")
    parser.add_argument(
        "--signing-key-file",
        help="签名私钥文件（仓库外；不传则读环境变量 LZH_UPDATE_SIGNING_KEY）",
    )
    parser.add_argument(
        "--public-key-file",
        help="自验签公钥文件（默认 backend/config/update_public_key.txt，存在才验）",
    )
    parser.add_argument("--files-from", help="每行一个仓库相对路径的文件（长清单避免命令行超长）")
    parser.add_argument("--delete-from", help="每行一个删除路径的文件")
    parser.add_argument("--dry-run", action="store_true", help="只落本地文件并打印清单，不上传")
    parser.add_argument(
        "--out-dir", default="desktop/release",
        help="产物目录（相对路径按仓库根解析，默认 desktop/release）",
    )
    args = parser.parse_args(argv)

    base_version = args.base_version.strip().lstrip("v")
    patch_version = args.patch_version.strip().lstrip("v")
    if not _VERSION_RE.match(base_version):
        _err(f"--base-version 不合法: {args.base_version}（须为数字点分版本，如 1.0.73）")
        return 2
    if not _VERSION_RE.match(patch_version) or not patch_version.startswith(base_version + "."):
        _err(
            f"--patch-version 不合法: {args.patch_version}"
            f"（须以基线 {base_version} 为前缀且更长，如 {base_version}.1）"
        )
        return 2

    file_paths = _flatten(args.files)
    delete_paths = _flatten(args.delete)
    for attr, target in (("files_from", file_paths), ("delete_from", delete_paths)):
        list_file = getattr(args, attr)
        if list_file:
            try:
                lines = Path(list_file).read_text(encoding="utf-8-sig").splitlines()
            except OSError as exc:
                _err(f"清单文件读不了: {list_file}: {exc}")
                return 2
            target.extend(x.strip() for x in lines if x.strip())
    if not file_paths and not delete_paths:
        _err("没有要发布的内容：--files 与 --delete 至少给一个。")
        return 2

    # 路径映射 + 存在性校验，全部问题一次列清再拒绝
    problems: list[str] = []
    mapped_files: list[tuple[str, str]] = []  # (仓库路径, 安装版路径)
    seen_installed: dict[str, str] = {}
    for raw in file_paths:
        installed = map_repo_path(raw)
        if installed is None:
            problems.append(f"不可热更路径（无映射，桌面壳/二进制/数据/密钥须发整包）: {raw}")
            continue
        if not (REPO_ROOT / raw.replace("\\", "/")).is_file():
            problems.append(f"文件不存在: {raw}")
            continue
        if installed in seen_installed:
            problems.append(f"映射冲突: {raw} 与 {seen_installed[installed]} 都映射到 {installed}")
            continue
        seen_installed[installed] = raw
        mapped_files.append((raw, installed))

    mapped_deletes: list[tuple[str, str]] = []
    for raw in delete_paths:
        installed = map_repo_path(raw)
        if installed is None:
            problems.append(f"不可热更路径（--delete 无映射）: {raw}")
            continue
        if installed in seen_installed:
            problems.append(f"冲突: {raw} 既在 --files 又在 --delete（{installed}）")
            continue
        if installed not in {d for _, d in mapped_deletes}:
            mapped_deletes.append((raw, installed))

    if problems:
        _err("以下路径被拒绝，补丁未构建：")
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 2

    # 私钥：无私钥绝不产出无签名补丁
    try:
        signing_key = _load_signing_key(args.signing_key_file)
    except ValueError as exc:
        _err(str(exc))
        return 2
    if not signing_key:
        _err(
            "未提供签名私钥，拒绝构建无签名补丁。\n"
            "  设置环境变量 LZH_UPDATE_SIGNING_KEY（base64 32 字节 Ed25519 种子），"
            "或用 --signing-key-file 指向仓库外私钥文件。"
        )
        return 2
    try:
        _validate_signing_key(signing_key)
    except ValueError as exc:
        _err(str(exc))
        return 2

    # 非 dry-run 先确认 GH_TOKEN，免得构建完才发现传不了
    if not args.dry_run and not os.environ.get("GH_TOKEN", "").strip():
        _err(
            "GH_TOKEN 环境变量缺失，拒绝上传。\n"
            "  设置方式（只放内存/用户环境变量，绝不写进仓库）：$env:GH_TOKEN='...'\n"
            "  只想本地构建验证请加 --dry-run。"
        )
        return 1

    out_dir = Path(args.out_dir).expanduser()
    if not out_dir.is_absolute():
        out_dir = REPO_ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    bundle_name = f"hotpatch-{patch_version}.lzhupd"
    bundle_path = out_dir / bundle_name
    meta_path = out_dir / "hot-meta.json"

    files_map = {
        installed: (REPO_ROOT / raw.replace("\\", "/")).read_bytes()
        for raw, installed in mapped_files
    }
    manifest_data = {
        "version": patch_version,
        "min_supported_version": base_version,
        "release_notes": args.notes,
        "actions": [{"action": "delete", "path": installed} for _, installed in mapped_deletes],
    }

    sys.path.insert(0, str(REPO_ROOT / "backend"))
    from app.services.updater import LzhUpdater  # noqa: E402

    prev_sign_key = os.environ.get("LZH_UPDATE_SIGNING_KEY")
    os.environ["LZH_UPDATE_SIGNING_KEY"] = signing_key
    try:
        LzhUpdater.create_bundle(files_map, manifest_data, bundle_path)
    finally:
        if prev_sign_key is None:
            os.environ.pop("LZH_UPDATE_SIGNING_KEY", None)
        else:
            os.environ["LZH_UPDATE_SIGNING_KEY"] = prev_sign_key

    # 签名必须非空（create_bundle 无私钥会静默不签，这里兜底拦死）
    with zipfile.ZipFile(bundle_path, "r") as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
    if not manifest.get("signature"):
        bundle_path.unlink(missing_ok=True)
        _err("构建产物缺少签名，已删除并拒绝发布。")
        return 1

    # 有公钥文件时自验签：私钥与随包公钥不配对的补丁绝不能发出去
    public_key_file = (
        Path(args.public_key_file).expanduser() if args.public_key_file else DEFAULT_PUBLIC_KEY_FILE
    )
    if args.public_key_file and not public_key_file.is_file():
        bundle_path.unlink(missing_ok=True)
        _err(f"--public-key-file 不存在: {public_key_file}，已删除产物并拒绝。")
        return 2
    if public_key_file.is_file():
        prev_pub_key = os.environ.get("LZH_UPDATE_PUBLIC_KEY")
        os.environ["LZH_UPDATE_PUBLIC_KEY"] = public_key_file.read_text(encoding="utf-8").strip()
        try:
            LzhUpdater.verify_bundle(bundle_path, current_version=base_version)
        except Exception as exc:
            bundle_path.unlink(missing_ok=True)
            _err(f"自验签失败（私钥与公钥 {public_key_file} 不配对或产物损坏），已删除产物并拒绝: {exc}")
            return 1
        finally:
            if prev_pub_key is None:
                os.environ.pop("LZH_UPDATE_PUBLIC_KEY", None)
            else:
                os.environ["LZH_UPDATE_PUBLIC_KEY"] = prev_pub_key
        print(f"自验签通过（公钥: {public_key_file}）", flush=True)
    else:
        print(f"警告: 未找到公钥文件 {public_key_file}，跳过自验签（签名已确认非空）", flush=True)

    sha256 = _sha256_file(bundle_path)
    size = bundle_path.stat().st_size
    hot_meta = {
        "ok": True,
        "kind": "hot-patch",
        "version": patch_version,
        "base_version": base_version,
        "min_supported_version": base_version,
        "file": bundle_name,
        "download_url": f"/updates/{bundle_name}",
        "sha256": sha256,
        "size": size,
        "release_notes": args.notes,
        "published_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    meta_path.write_text(
        json.dumps(hot_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print(f"补丁清单（基线 {base_version} -> 补丁 {patch_version}）：", flush=True)
    for raw, installed in mapped_files:
        print(f"  patch  {raw} -> {installed}", flush=True)
    for raw, installed in mapped_deletes:
        print(f"  delete {raw} -> {installed}", flush=True)
    print(f"产物: {bundle_path} ({size} bytes, sha256={sha256})", flush=True)
    print(f"产物: {meta_path}", flush=True)

    if args.dry_run:
        print("dry-run：只落本地文件，未上传。", flush=True)
        return 0
    return _upload_to_github(base_version, bundle_path, meta_path)


if __name__ == "__main__":
    raise SystemExit(main())

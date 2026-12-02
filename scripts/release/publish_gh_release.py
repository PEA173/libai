"""
publish_gh_release.py — 梨白 · 笔最好使 私有 GitHub Releases 自动发布脚本

用法（在仓库根目录执行，通过环境变量传入参数，绝不把 GH_TOKEN 写入仓库文件）：
  $env:GH_TOKEN = "<Fine-grained PAT for PEA173/libai>"
  $env:RELEASE_VERSION = "1.0.3"            # 可选；默认读取 desktop/package.json 的 version
  $env:RELEASE_NOTES = "自定义更新日志..."   # 可选；或用 RELEASE_NOTES_FILE 指定 Markdown 文件
  $env:DELETE_TAGS = ""                     # 可选；逗号分隔需要清理的旧 tag，例如 "v1.0.0"
  backend\\venv_win\\Scripts\\python.exe scripts\\release\\publish_gh_release.py
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
DESKTOP_PKG = REPO_ROOT / "desktop" / "package.json"
RELEASE_DIR = REPO_ROOT / "desktop" / "release"

OWNER = os.environ.get("RELEASE_GH_OWNER", "PEA173").strip()
REPO = os.environ.get("RELEASE_GH_REPO", "libai").strip()
WORKER_BASE = os.environ.get(
    "RELEASE_WORKER_BASE", "https://libai-feedback.915376513.workers.dev/updates"
).rstrip("/")


def _load_default_version() -> str:
    data = json.loads(DESKTOP_PKG.read_text(encoding="utf-8"))
    return str(data["version"]).strip()


def _load_release_notes(tag: str) -> str:
    notes_file = os.environ.get("RELEASE_NOTES_FILE", "").strip()
    if notes_file:
        p = Path(notes_file)
        if not p.is_absolute():
            p = REPO_ROOT / p
        return p.read_text(encoding="utf-8").strip()
    inline = os.environ.get("RELEASE_NOTES", "").strip()
    if inline:
        return inline
    return (
        f"## 梨白 · 笔最好使 {tag} 更新内容\n\n"
        "- 体验优化与稳定性修复，建议及时更新。\n"
    )


def _compute_sha512_b64(file_path: Path) -> str:
    h = hashlib.sha512()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return base64.b64encode(h.digest()).decode("ascii")


def _request_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    max_attempts: int = 3,
    **kwargs,
) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            resp = client.request(method, url, **kwargs)
            return resp
        except (
            httpx.RemoteProtocolError,
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.ProxyError,
        ) as exc:
            last_exc = exc
            if attempt < max_attempts:
                wait_s = attempt * 3
                print(
                    f"  [retry {attempt}/{max_attempts}] network hiccup ({exc}), retrying in {wait_s}s...",
                    flush=True,
                )
                time.sleep(wait_s)
    assert last_exc is not None
    raise last_exc


def _extract_changelog_bullets(release_body: str) -> str:
    lines = [ln.rstrip() for ln in release_body.strip().splitlines()]
    # 去掉顶部的 "## 梨白 · 笔最好使 vX.Y.Z ..." 标题行
    while lines and (not lines[0].strip() or lines[0].lstrip().startswith("#")):
        lines.pop(0)
    body = "\n".join(lines).strip()
    return body or "- 体验优化与稳定性修复，建议及时更新。"


def _sync_readme_changelog(
    client: httpx.Client,
    headers: dict[str, str],
    tag: str,
    release_body: str,
) -> None:
    """上传 Release 后自动同步私有发行仓库的 README.md「更新日志」区块。"""
    url = f"https://api.github.com/repos/{OWNER}/{REPO}/contents/README.md"
    r_get = _request_with_retry(client, "GET", url, headers=headers)
    if r_get.status_code != 200:
        print(f"README sync skipped (fetch status={r_get.status_code})", flush=True)
        return
    data = r_get.json()
    old_sha = data["sha"]
    content = base64.b64decode(data["content"]).decode("utf-8")

    # 本地东八区日期，与历史 README 习惯一致
    date_str = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
    bullets = _extract_changelog_bullets(release_body)
    new_entry = f"### `{tag}`（{date_str}）\n{bullets}\n"

    # 「## 📋 更新日志」区块仅保留最新版本的更新公告（替换整个区块直到下一个 --- 或 ## 标题）
    section_pat = re.compile(
        r"(^## [^\n]*更新日志[^\n]*\n+)(?:(?!^---\s*$|^## ).*\n?)*",
        re.MULTILINE,
    )
    m = section_pat.search(content)
    if not m:
        print("README sync skipped (changelog heading not found)", flush=True)
        return
    updated = content[: m.start()] + m.group(1) + new_entry + "\n" + content[m.end() :]

    # 归一化多余连续空行
    updated = re.sub(r"\n{3,}", "\n\n", updated)
    if updated == content:
        print(f"README.md already up to date for {tag}", flush=True)
        return

    payload = {
        "message": f"docs: update README changelog for {tag}",
        "content": base64.b64encode(updated.encode("utf-8")).decode("ascii"),
        "sha": old_sha,
    }
    r_put = _request_with_retry(client, "PUT", url, headers=headers, json=payload)
    if r_put.status_code in (200, 201):
        print(f"Updated README.md changelog for {tag}", flush=True)
    else:
        print(f"README sync warning: PUT returned {r_put.status_code} {r_put.text}", flush=True)


def main() -> int:
    token = os.environ.get("GH_TOKEN", "").strip()
    if not token:
        print(
            "ERROR: GH_TOKEN environment variable is required.\n"
            "Set it in memory ($env:GH_TOKEN='...') or as a Windows User Environment Variable.",
            file=sys.stderr,
        )
        return 1

    version = os.environ.get("RELEASE_VERSION", "").strip() or _load_default_version()
    delete_tags = [t.strip() for t in os.environ.get("DELETE_TAGS", "").split(",") if t.strip()]
    tag = f"v{version}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    exe_path = RELEASE_DIR / f"梨白-笔最好使-Setup-{version}.exe"
    blk_path = RELEASE_DIR / f"梨白-笔最好使-Setup-{version}.exe.blockmap"
    yml_path = RELEASE_DIR / "latest.yml"

    if not exe_path.is_file():
        print(f"ERROR: Missing build artifact: {exe_path}", file=sys.stderr)
        return 1

    sha512_b64 = _compute_sha512_b64(exe_path)
    size_bytes = exe_path.stat().st_size
    asset_exe_name = f"libai-setup-{version}.exe"
    asset_blk_name = f"libai-setup-{version}.exe.blockmap"
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    release_body = _load_release_notes(tag)
    indented_notes = "\n".join(f"  {ln}" for ln in release_body.splitlines())

    latest_yml = (
        f"version: {version}\n"
        f"files:\n"
        f"  - url: {asset_exe_name}\n"
        f"    sha512: {sha512_b64}\n"
        f"    size: {size_bytes}\n"
        f"path: {asset_exe_name}\n"
        f"sha512: {sha512_b64}\n"
        f"releaseDate: '{now_iso}'\n"
        f"releaseNotes: |\n"
        f"{indented_notes}\n"
    )
    yml_path.write_text(latest_yml, encoding="utf-8")
    print(f"Generated latest.yml for {tag} ({size_bytes} bytes)", flush=True)

    with httpx.Client(timeout=httpx.Timeout(600.0, connect=30.0), follow_redirects=True) as client:
        for dtag in delete_tags:
            r_old = _request_with_retry(
                client, "GET", f"https://api.github.com/repos/{OWNER}/{REPO}/releases/tags/{dtag}", headers=headers
            )
            if r_old.status_code == 200:
                rid = r_old.json()["id"]
                r_del = _request_with_retry(
                    client, "DELETE", f"https://api.github.com/repos/{OWNER}/{REPO}/releases/{rid}", headers=headers
                )
                print(f"Deleted release {dtag}: {r_del.status_code}", flush=True)
            r_ref = _request_with_retry(
                client, "DELETE", f"https://api.github.com/repos/{OWNER}/{REPO}/git/refs/tags/{dtag}", headers=headers
            )
            print(f"Deleted tag ref {dtag}: {r_ref.status_code}", flush=True)

        r_rel = _request_with_retry(
            client, "GET", f"https://api.github.com/repos/{OWNER}/{REPO}/releases/tags/{tag}", headers=headers
        )
        if r_rel.status_code == 200:
            rel = r_rel.json()
            _request_with_retry(
                client,
                "PATCH",
                f"https://api.github.com/repos/{OWNER}/{REPO}/releases/{rel['id']}",
                headers=headers,
                json={"name": tag, "body": "", "make_latest": "true"},
            )
            print("Updated existing release:", rel["html_url"], flush=True)
        else:
            r_create = _request_with_retry(
                client,
                "POST",
                f"https://api.github.com/repos/{OWNER}/{REPO}/releases",
                headers=headers,
                json={
                    "tag_name": tag,
                    "name": tag,
                    "body": "",
                    "draft": False,
                    "prerelease": False,
                    "make_latest": "true",
                },
            )
            if r_create.status_code not in (200, 201):
                raise RuntimeError(f"Create release failed: {r_create.status_code} {r_create.text}")
            rel = r_create.json()
            print("Created release:", rel["html_url"], flush=True)

        upload_base = rel["upload_url"].split("{")[0]
        existing_assets = {a["name"]: a["id"] for a in rel.get("assets", [])}

        # 先传安装包本体，全部成功后再传 latest.yml（避免大文件中断时客户端先读到新版 yml）
        upload_items = [
            (exe_path, asset_exe_name, "application/octet-stream"),
            (yml_path, "latest.yml", "text/yaml"),
        ]
        if blk_path.is_file():
            upload_items.insert(1, (blk_path, asset_blk_name, "application/octet-stream"))
        elif asset_blk_name in existing_assets:
            _request_with_retry(
                client,
                "DELETE",
                f"https://api.github.com/repos/{OWNER}/{REPO}/releases/assets/{existing_assets[asset_blk_name]}",
                headers=headers,
            )
            print(f"Removed obsolete blockmap asset: {asset_blk_name}", flush=True)

        curl_bin = shutil.which("curl.exe") or shutil.which("curl")

        for local_file, remote_name, content_type in upload_items:
            if remote_name in existing_assets:
                _request_with_retry(
                    client,
                    "DELETE",
                    f"https://api.github.com/repos/{OWNER}/{REPO}/releases/assets/{existing_assets[remote_name]}",
                    headers=headers,
                )
            fsize = local_file.stat().st_size
            print(f"Uploading {remote_name} ({fsize / (1024 * 1024):.2f} MB)...", flush=True)
            upload_url = f"{upload_base}?name={remote_name}"
            if curl_bin and fsize > 10 * 1024 * 1024:
                # 大文件走系统 curl（Schannel/流式上传），规避 Python OpenSSL 代理大包 EOF
                last_err = ""
                download_url = ""
                for attempt in range(1, 4):
                    if attempt > 1:
                        # 清理上次中断可能残留的 starter 资产
                        r_rel_ref = _request_with_retry(
                            client, "GET", f"https://api.github.com/repos/{OWNER}/{REPO}/releases/{rel['id']}", headers=headers
                        )
                        if r_rel_ref.status_code == 200:
                            for asset in r_rel_ref.json().get("assets", []):
                                if asset.get("name") == remote_name:
                                    _request_with_retry(
                                        client,
                                        "DELETE",
                                        f"https://api.github.com/repos/{OWNER}/{REPO}/releases/assets/{asset['id']}",
                                        headers=headers,
                                    )
                    cmd = [
                        curl_bin,
                        "-sS",
                        "--http1.1",
                        "--connect-timeout",
                        "30",
                        "--keepalive-time",
                        "20",
                        "--max-time",
                        "1800",
                        "-w",
                        "\n%{http_code}",
                        "-X",
                        "POST",
                        "-K",
                        "-",
                        "-H",
                        "Accept: application/vnd.github+json",
                        "-H",
                        "X-GitHub-Api-Version: 2022-11-28",
                        "-H",
                        f"Content-Type: {content_type}",
                        "--data-binary",
                        f"@{local_file}",
                        upload_url,
                    ]
                    curl_cfg = f'header = "Authorization: Bearer {token}"\n'
                    proc = subprocess.run(
                        cmd,
                        input=curl_cfg,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )
                    out_lines = (proc.stdout or "").strip().splitlines()
                    http_code = int(out_lines[-1]) if out_lines and out_lines[-1].isdigit() else 0
                    body_text = "\n".join(out_lines[:-1]) if len(out_lines) > 1 else ""
                    if proc.returncode == 0 and http_code in (200, 201):
                        try:
                            download_url = json.loads(body_text).get("browser_download_url", "")
                        except Exception:
                            download_url = f"https://github.com/{OWNER}/{REPO}/releases/download/{tag}/{remote_name}"
                        break
                    last_err = f"rc={proc.returncode} http={http_code} stderr={proc.stderr.strip()} body={body_text[:300]}"
                    if attempt < 3:
                        wait_s = attempt * 5
                        print(f"  [curl retry {attempt}/3] {last_err}, retrying in {wait_s}s...", flush=True)
                        time.sleep(wait_s)
                else:
                    raise RuntimeError(f"Upload {remote_name} failed after 3 attempts: {last_err}")
                print(f"  OK -> {download_url}", flush=True)
            else:
                payload_bytes = local_file.read_bytes()
                up_headers = {**headers, "Content-Type": content_type}
                r_up = _request_with_retry(
                    client, "POST", upload_url, headers=up_headers, content=payload_bytes
                )
                if r_up.status_code not in (200, 201):
                    raise RuntimeError(f"Upload {remote_name} failed: {r_up.status_code} {r_up.text}")
                print(f"  OK -> {r_up.json().get('browser_download_url', '')}", flush=True)

        print("DONE! Release URL:", rel["html_url"], flush=True)

        # 公开分发仓库保持低调极简 README，不再自动写入软件名与功能介绍（避免被搜索引擎索引）
        if os.environ.get("RELEASE_SYNC_README", "0").strip() == "1":
            try:
                _sync_readme_changelog(client, headers, tag, release_body)
            except Exception as exc:
                print(f"README sync warning (non-fatal): {exc}", flush=True)

        # 顺带校验 Cloudflare Worker 更新代理是否已刷新到最新元数据（不阻断主流程）
        try:
            r_meta = client.get(f"{WORKER_BASE}/latest-meta", timeout=15.0)
            r_yml = client.get(f"{WORKER_BASE}/latest.yml", timeout=15.0)
            meta_ver = r_meta.json().get("version") if r_meta.status_code == 200 else None
            print(
                f"Worker check: latest-meta={r_meta.status_code} (version={meta_ver}), "
                f"latest.yml={r_yml.status_code}",
                flush=True,
            )
        except Exception as exc:
            print(f"Worker check skipped (network error): {exc}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""
sync_source_to_gh.py — 梨白 · 笔最好使 完整源码脱敏扫描与推送脚本（PEA173/libai）

职责：
1. 从本地仓库筛选干净的完整源码（严格排除数据目录、模型、二进制、依赖、构建产物、.env 等）；
2. 对所有待推送文本文件执行强制密钥/凭据扫描，命中任意高危模式立即阻断（绝不打印密钥明文）；
3. 支持 --scan-only 仅扫描预览，或通过 git 将脱敏后的完整源码同步推送到 PEA173/libai 的 main 分支
   （保留远端极简 README.md 与 assets/ 不被覆盖，维持低曝光）。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OWNER = os.environ.get("RELEASE_GH_OWNER", "PEA173").strip()
REPO = os.environ.get("RELEASE_GH_REPO", "libai").strip()

# 允许同步的顶层目录与单文件白名单（宁缺毋滥，杜绝运行时数据目录混入）
ALLOWED_TOP_DIRS = {
    "backend",
    "ui-frontend",
    "desktop",
    "scripts",
    "deploy",
    "skills",
    "dsh",
    "docs",
}
ALLOWED_TOP_FILES = {
    ".gitignore",
    ".npmrc",
    "AGENTS.md",
    "verify_style.py",
    "verify_logic.py",
    "verify_system.py",
    "verify_baseline.json",
    "verify_style_baseline.json",
    "verify_ui_copy_baseline.json",
}

# 任何层级命中即跳过的目录名
EXCLUDED_DIR_NAMES = {
    ".git",
    "node_modules",
    "dsh-runtime",
    "venv",
    "venv_win",
    "venv_win.bak_corrupted",
    "venv_wsl_backup",
    "__pycache__",
    ".pytest_cache",
    ".pytest_tmp",
    ".tmp_e2e",
    ".tmp",
    "_tmp_probe",
    "dist",
    "build",
    "dist_pkg",
    "dist_dsh_bundle",
    "build_pkg",
    "logs",
    "cache",
    "models",
    "runtime",
    "vendor",
    "exports",
    "downloads",
    ".trae",
    ".codegraph",
    ".workbuddy",
    ".qoder",
    ".idea",
    ".vscode",
    "playwright-report",
    "test-results",
    "screenshots",
    "gui-test-screenshots",
    ".dsh_catalog",
    "generated",
}

# 精确相对路径前缀排除（全部小写正斜杠）
EXCLUDED_PREFIXES = (
    "desktop/release/",
    "release/",
    "backend/data/",
    "backend/bin/",
    "backend/logs/",
    "backend/cache/",
    "backend/backend/",
    "backend/scripts/output/",
    "backend/config/model_config.json",
    "docs/openwrite-",
    "docs/oh-story-claudecode-main/",
    "docs/project-tech-doc/",
    "docs/rea/",
    "docs/rea-corpus/",
    "docs/全站实机验收-",
    "docs/竞品穷举-",
    "scripts/rea_corpus/",
    "dsh/patches/.snapshots/",
)

EXCLUDED_FILE_EXTS = {
    ".exe",
    ".dll",
    ".pyd",
    ".so",
    ".dylib",
    ".bin",
    ".gguf",
    ".safetensors",
    ".onnx",
    ".pt",
    ".pth",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".db-wal",
    ".db-shm",
    ".db-journal",
    ".log",
    ".err",
    ".pid",
    ".pyc",
    ".pyo",
    ".blockmap",
    ".zip",
    ".7z",
    ".tar",
    ".gz",
    ".rdb",
    ".bak",
    ".pem",
    ".key",
    ".p12",
    ".webm",
    ".mp4",
    ".wav",
    ".mp3",
}

EXCLUDED_FILE_NAMES = {
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    "package-lock.json",
    "nul",
    "null",
    "dump.rdb",
    # 环境相关/运行时生成的散件：不随源码外发
    "sitecustomize.py",
    "pua_mapping_dynamic.json",
}

# 运行时生成的散件前缀（celerybeat-schedule.dat/.dir 等）
EXCLUDED_FILE_PREFIXES = (
    "celerybeat-schedule.",
)

# 构建/打包残留目录：同名不断增（dist.old-1.0.62、win-unpacked.partial-091822、
# libai-backend.keep-1.0.62…）曾因目录名精确匹配漏网，这里改按前缀特征识别
ARTIFACT_DIR_RE = re.compile(
    r"^(dist|build|dist_pkg|win-unpacked|libai-backend|release)[._-](old|keep|partial|failed|bak|corrupt|broken)",
)


def _is_excluded_dir(name: str) -> bool:
    low = name.lower()
    if low in EXCLUDED_DIR_NAMES or low.startswith(".pytest"):
        return True
    return bool(ARTIFACT_DIR_RE.match(low))

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件上限 2MB

# 高危密钥正则（命中即阻断）
SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("GitHub Fine-grained PAT", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("GitHub Classic PAT", re.compile(r"ghp_[A-Za-z0-9]{20,}")),
    ("GitHub OAuth/App Token", re.compile(r"gh[ousr]_[A-Za-z0-9]{20,}")),
    ("Private Key Block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("OpenAI/DeepSeek Live Key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}\b")),
    ("Resend API Key", re.compile(r"\bre_[A-Za-z0-9_]{24,}\b")),
    ("Anthropic API Key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{24,}\b")),
]

# 仅对文本后缀执行正则扫描
TEXT_EXTS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg",
    ".md", ".txt", ".css", ".scss", ".less", ".html",
    ".ps1", ".sh", ".nsh", ".spec", ".sql",
}


def _should_skip_rel(rel_posix: str, path: Path) -> bool:
    low = rel_posix.lower()
    if any(low.startswith(pref) for pref in EXCLUDED_PREFIXES):
        return True
    name_low = path.name.lower()
    if name_low in EXCLUDED_FILE_NAMES or name_low.startswith(".env."):
        return True
    if any(name_low.startswith(pref) for pref in EXCLUDED_FILE_PREFIXES):
        return True
    if path.suffix.lower() in EXCLUDED_FILE_EXTS:
        return True
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return True
    except OSError:
        return True
    return False


def collect_source_files() -> list[tuple[Path, str]]:
    collected: list[tuple[Path, str]] = []
    for fname in sorted(ALLOWED_TOP_FILES):
        p = REPO_ROOT / fname
        if p.is_file() and not _should_skip_rel(fname, p):
            collected.append((p, fname))

    for dname in sorted(ALLOWED_TOP_DIRS):
        root_dir = REPO_ROOT / dname
        if not root_dir.is_dir():
            continue
        for cur_root, dirnames, filenames in os.walk(root_dir):
            cur_path = Path(cur_root)
            # 原地裁剪排除目录
            kept_dirs = []
            for dn in sorted(dirnames):
                if _is_excluded_dir(dn):
                    continue
                rel_d = (cur_path / dn).relative_to(REPO_ROOT).as_posix().lower() + "/"
                if any(rel_d.startswith(pref) for pref in EXCLUDED_PREFIXES):
                    continue
                kept_dirs.append(dn)
            dirnames[:] = kept_dirs

            for fn in sorted(filenames):
                fp = cur_path / fn
                rel = fp.relative_to(REPO_ROOT).as_posix()
                if _should_skip_rel(rel, fp):
                    continue
                collected.append((fp, rel))
    return collected


def scan_secrets(files: list[tuple[Path, str]]) -> list[str]:
    findings: list[str] = []
    for fp, rel in files:
        if fp.suffix.lower() not in TEXT_EXTS and fp.name not in {".gitignore", ".npmrc"}:
            continue
        # 跳过本扫描脚本自身的正则定义
        if rel == "scripts/release/sync_source_to_gh.py":
            continue
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            # 跳过明显占位示例（含 xxx / your_ / placeholder / <...）
            low_line = line.lower()
            if any(tok in low_line for tok in ("your_", "placeholder", "example", "<your", "sk-xxxx", "sk-test")):
                continue
            for label, pat in SECRET_PATTERNS:
                if pat.search(line):
                    findings.append(f"{rel}:{lineno} [{label}]")
    return findings


def _find_git() -> str:
    found = shutil.which("git")
    if found:
        return found
    for cand in (
        r"C:\Program Files\Git\cmd\git.exe",
        r"C:\Program Files (x86)\Git\cmd\git.exe",
    ):
        if os.path.isfile(cand):
            return cand
    raise RuntimeError("未找到 git.exe，请确认已安装 Git for Windows。")


def _run_git(git_bin: str, args: list[str], cwd: Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [git_bin, *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


# 网络抖动（代理 502 / TLS 中断）是历史失败主因，clone 与 push 都做有限重试
NETWORK_ATTEMPTS = int(os.environ.get("LIBAI_SYNC_ATTEMPTS", "4"))
NETWORK_BACKOFF_SEC = int(os.environ.get("LIBAI_SYNC_BACKOFF", "8"))
# 传输停滞判定：低于 1KB/s 持续 60s 视为死连接，主动断开交给重试
NETWORK_GUARD_ARGS = [
    "-c", "http.lowSpeedLimit=1024",
    "-c", "http.lowSpeedTime=60",
]


def _is_network_error(text: str) -> bool:
    low = text.lower()
    return any(
        tok in low
        for tok in (
            "502", "503", "504", "429",
            "bad gateway", "tls", "ssl", "rpc failed",
            "early eof", "connection reset", "connection was reset",
            "timed out", "timeout", "unable to access",
            "could not resolve host", "proxy", "gnutls", "schannel",
        )
    )


def _run_git_network(
    git_bin: str,
    args: list[str],
    cwd: Path,
    extra_env: dict[str, str] | None = None,
    label: str = "git",
    cleanup: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """带重试的网络型 git 操作；仅在疑似网络错误时重试，认证/权限错误立即失败。"""
    last: subprocess.CompletedProcess[str] | None = None
    for attempt in range(1, NETWORK_ATTEMPTS + 1):
        if attempt > 1 and cleanup is not None and cleanup.exists():
            shutil.rmtree(cleanup, ignore_errors=True)
        if attempt > 1:
            delay = NETWORK_BACKOFF_SEC * (attempt - 1)
            print(f"{label} 第 {attempt - 1} 次失败，{delay}s 后重试…", flush=True)
            time.sleep(delay)
        r = _run_git(git_bin, [*NETWORK_GUARD_ARGS, *args], cwd, extra_env)
        if r.returncode == 0:
            if attempt > 1:
                print(f"{label} 第 {attempt} 次成功。", flush=True)
            return r
        last = r
        err = (r.stderr or "") + (r.stdout or "")
        if not _is_network_error(err):
            return r
        print(f"{label} 第 {attempt} 次网络错误：{err.strip().splitlines()[-1][:160] if err.strip() else 'unknown'}", flush=True)
    assert last is not None
    return last


def sync_to_github(files: list[tuple[Path, str]], commit_message: str) -> None:
    token = os.environ.get("GH_TOKEN", "").strip()
    if not token:
        raise RuntimeError("缺少环境变量 GH_TOKEN，无法推送源码。")

    git_bin = _find_git()
    remote_url = f"https://github.com/{OWNER}/{REPO}.git"

    # 通过临时 GIT_ASKPASS 脚本传递令牌，避免命令行或 .git/config 落盘明文 token
    with tempfile.TemporaryDirectory(prefix="libai_src_sync_") as tmp:
        tmp_path = Path(tmp)
        repo_dir = tmp_path / "repo"
        askpass = tmp_path / "askpass.cmd"
        askpass.write_text(
            "@echo off\r\n"
            "echo %LIBAI_SYNC_TOKEN%\r\n",
            encoding="ascii",
        )
        git_env = {
            "GIT_ASKPASS": str(askpass),
            "GIT_TERMINAL_PROMPT": "0",
            "LIBAI_SYNC_TOKEN": token,
        }
        auth_url = f"https://x-access-token@github.com/{OWNER}/{REPO}.git"

        print(f"Cloning {remote_url} (depth=1)...", flush=True)
        r_clone = _run_git_network(
            git_bin,
            ["-c", "credential.helper=", "-c", "http.version=HTTP/1.1", "clone", "--depth", "1", "--branch", "main", auth_url, str(repo_dir)],
            tmp_path,
            git_env,
            label="git clone",
            cleanup=repo_dir,
        )
        if r_clone.returncode != 0:
            raise RuntimeError(f"git clone 失败: {r_clone.stderr.strip()}")

        # 清理旧源码（严格保留 .git、极简 README.md 与 assets/）
        keep_top = {".git", "README.md", "assets"}
        for entry in list(repo_dir.iterdir()):
            if entry.name in keep_top:
                continue
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()

        print(f"Copying {len(files)} source files...", flush=True)
        # 复制脱敏后的完整源码
        for src_file, rel in files:
            if rel in {"README.md"} or rel.startswith("assets/"):
                continue
            dst_file = repo_dir / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)

        _run_git(git_bin, ["config", "user.name", OWNER], repo_dir, git_env)
        _run_git(git_bin, ["config", "user.email", f"{OWNER}@users.noreply.github.com"], repo_dir, git_env)
        _run_git(git_bin, ["config", "credential.helper", ""], repo_dir, git_env)
        _run_git(git_bin, ["config", "http.version", "HTTP/1.1"], repo_dir, git_env)
        _run_git(git_bin, ["config", "http.postBuffer", "524288000"], repo_dir, git_env)

        print("Staging & committing...", flush=True)
        # 强制入库（-f）：源仓库 .gitignore 里有几条会误伤源码的宽规则
        # （`_*.py` 命中全部 __init__.py、`*.bat` 命中 start.bat、`/*.json` 命中 verify_baseline.json）。
        # 安全性由脚本自身保证：能进到这里的一定是 collect_source_files() 白名单 + 已过密钥扫描的文件。
        r_add = _run_git(git_bin, ["add", "-A", "-f"], repo_dir, git_env)
        if r_add.returncode != 0:
            raise RuntimeError(f"git add 失败: {r_add.stderr.strip()}")

        r_status = _run_git(git_bin, ["status", "--porcelain"], repo_dir, git_env)
        if not r_status.stdout.strip():
            print("No source changes to push; remote is already up to date.", flush=True)
            return

        r_commit = _run_git(git_bin, ["commit", "-m", commit_message], repo_dir, git_env)
        if r_commit.returncode != 0:
            raise RuntimeError(f"git commit 失败: {r_commit.stderr.strip()}")

        print("Pushing to origin/main (HTTP/1.1)...", flush=True)
        r_push = _run_git_network(
            git_bin,
            ["-c", "credential.helper=", "push", "origin", "main"],
            repo_dir,
            git_env,
            label="git push",
        )
        if r_push.returncode != 0:
            raise RuntimeError(f"git push 失败: {r_push.stderr.strip()}")

        r_sha = _run_git(git_bin, ["rev-parse", "--short", "HEAD"], repo_dir, git_env)
        print(f"Pushed {len(files)} source files to {remote_url} (HEAD={r_sha.stdout.strip()})", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="脱敏扫描并同步完整源码到 PEA173/libai")
    parser.add_argument("--scan-only", action="store_true", help="仅收集文件并执行密钥扫描，不推送")
    parser.add_argument("-m", "--message", default="chore: sync sanitized source", help="提交信息")
    args = parser.parse_args()

    files = collect_source_files()
    total_mb = sum(fp.stat().st_size for fp, _ in files) / (1024 * 1024)
    print(f"Collected {len(files)} source files ({total_mb:.2f} MB)", flush=True)

    findings = scan_secrets(files)
    if findings:
        print("ERROR: Secret scan blocked push! Potential secrets found:", file=sys.stderr)
        for item in findings[:30]:
            print(f"  - {item}", file=sys.stderr)
        return 2
    print("Secret scan passed: 0 findings.", flush=True)

    if args.scan_only:
        return 0

    sync_to_github(files, args.message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

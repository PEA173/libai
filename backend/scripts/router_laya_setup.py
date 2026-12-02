#!/usr/bin/env python
"""Router-laya 判定服务的「就地化」与生命周期管理（T-235，D-25）。

D-25 硬约束：随软件分发的数据必须落在**软件目录内**。插件原安装位置在
「~/.dsh/profiles/desktop/node_modules/dsh-router-laya」（用户目录，软件根之外），
本脚本把三样东西搬到「backend/data/router-laya/」：

    weights/model/…         推理权重（环境变量 LAYA_MODEL 指向它）
    venv/Scripts/python.exe  判定服务的解释器（插件行配置 servicePython）
    service/laya_router.py   判定服务源码（只读镜像，不改一行）

**不修改插件包内任何代码**：搬迁全部走插件本就支持的入口 ——
行配置 servicePython/serviceScript（见插件 index.js 的 serviceLaunchSpec），
以及服务自己的环境变量 LAYA_MODEL（见 service/laya_router.py）。插件在 Windows 上
用绝对路径 python.exe 直接启动服务（不经 shebang），因此整棵 venv 复制过来即可用。

子命令：
    paths            打印解析后的全部路径（JSON）
    migrate          从旧位置复制 weights/venv/service 到软件目录（幂等）
    health           GET /health（判定服务）
    start / stop / restart
    judge --text …   发一次判定，打印 JSON
    facade           前台运行浏览器直连用的本地桥（CORS 白名单，仅 loopback）
    install-profile  给 lzh-brain / lzh-brain-rw / lzh-brain-full 备份并加启动层
    rollback-profile 用备份还原（逐字比对）
    models           打印本机每个模型的合法思考强度 + 自动映射表
    verify           一次跑完：路径前缀 / 不与 ~/.dsh 交集 / 健康 / 映射表合法
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = REPO_ROOT / "backend" / "data" / "router-laya"
WEIGHTS_DIR = DATA_ROOT / "weights" / "model"
VENV_DIR = DATA_ROOT / "venv"
SERVICE_DIR = DATA_ROOT / "service"
SERVICE_ENTRY = DATA_ROOT / "service_entry.py"
LOG_DIR = DATA_ROOT / "logs"

# 旧位置：插件在 desktop profile 里的安装目录（搬走之后运行期不再引用）
LEGACY_PLUGIN_DIR = Path.home() / ".dsh" / "profiles" / "desktop" / "node_modules" / "dsh-router-laya"

JUDGE_PORT = int(os.environ.get("LAYA_ROUTER_PORT") or 8765)
FACADE_PORT = int(os.environ.get("LAYA_FACADE_PORT") or 8766)
JUDGE_BASE = "http://127.0.0.1:%d" % JUDGE_PORT

# 与 ui-frontend/src/lib/reasoning.ts 的 GENERIC_REASONING_OPTIONS 同值：
# 未声明档位的模型只走这三档（max 只有声明过它的路由才原样发出）
GENERIC_EFFORTS = ("low", "medium", "high")
TIER_ORDER = ("low", "medium", "high", "max")

PROFILES = ("lzh-brain", "lzh-brain-rw", "lzh-brain-full")
ROW_BEGIN = "# ---- T-235 router-laya：思考强度自动判定（本段由 backend/scripts/router_laya_setup.py 维护） ----"
ROW_END = "# ---- end T-235 router-laya ----"

MODEL_CONFIG = REPO_ROOT / "backend" / "config" / "model_config.json"


# ---------------------------------------------------------------- 路径
def paths() -> dict:
    return {
        "data_root": str(DATA_ROOT),
        "weights": str(WEIGHTS_DIR),
        "venv": str(VENV_DIR),
        "python": str(VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")),
        "service_entry": str(SERVICE_ENTRY),
        "service_source": str(SERVICE_DIR / "laya_router.py"),
        "logs": str(LOG_DIR),
        "judge_base": JUDGE_BASE,
        "facade_base": "http://127.0.0.1:%d" % FACADE_PORT,
    }


def dsh_home() -> Path:
    """部署用的 DSH_HOME：与 backend/app/core/dsh_bridge.py 同一口径（env 优先，其次软件目录内）。"""
    env = os.environ.get("DSH_HOME")
    return Path(env) if env else DATA_ROOT.parent / "dsh-home"


def profile_patch(profile: str) -> Path:
    return dsh_home() / "profiles" / profile / "cordis.patch.yml"


# ---------------------------------------------------------------- 搬迁
def _copy_tree(src: Path, dst: Path) -> int:
    """复制一棵目录树；Windows 用 robocopy（29726 个文件的 venv 上比 shutil 快一个数量级）。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        proc = subprocess.run(
            ["robocopy", str(src), str(dst), "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/MT:8"],
            capture_output=True,
        )
        # robocopy 的返回值是位掩码：0-7 都是成功，>=8 才是失败
        return 0 if proc.returncode < 8 else proc.returncode
    shutil.copytree(src, dst, dirs_exist_ok=True)
    return 0


SERVICE_ENTRY_SOURCE = '''"""判定服务的启动壳（T-235）：把 LAYA_MODEL 指到软件目录内的权重，再跑原服务。

插件的 Python 服务只认环境变量 LAYA_MODEL（service/laya_router.py 的 ft_load 调用点）。
这里在 exec 之前把它设成 backend/data/router-laya/weights/model，于是**不改插件源码**
也能让权重就地，并且服务源码仍然只有一份（service/laya_router.py 的只读镜像）。
"""
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("LAYA_MODEL", os.path.join(HERE, "weights", "model"))
os.environ.setdefault("LAYA_DEVICE", "cpu")

service_dir = os.path.join(HERE, "service")
sys.path.insert(0, service_dir)  # runpy 不像 python script.py 那样把脚本目录放进 sys.path
runpy.run_path(os.path.join(service_dir, "laya_router.py"), run_name="__main__")
'''


def ensure_service_entry() -> Path:
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    if not SERVICE_ENTRY.is_file() or SERVICE_ENTRY.read_text(encoding="utf-8") != SERVICE_ENTRY_SOURCE:
        SERVICE_ENTRY.write_text(SERVICE_ENTRY_SOURCE, encoding="utf-8")
    return SERVICE_ENTRY


def migrate(source: Path | None = None, force: bool = False) -> int:
    """把 weights / venv / service 复制到软件目录。已就绪且非 force 时不动。"""
    src = Path(source) if source else LEGACY_PLUGIN_DIR
    if not src.is_dir():
        print("源目录不存在：%s" % src, file=sys.stderr)
        return 2
    plan = [
        (src / "weights", DATA_ROOT / "weights"),
        (src / ".venv-router", VENV_DIR),
        (src / "service", SERVICE_DIR),
    ]
    for s, d in plan:
        if not s.is_dir():
            print("跳过（源缺失）：%s" % s, file=sys.stderr)
            continue
        if d.is_dir() and any(d.iterdir()) and not force:
            print("已就绪，跳过：%s" % d)
            continue
        print("复制 %s -> %s" % (s, d), flush=True)
        rc = _copy_tree(s, d)
        if rc != 0:
            print("复制失败 rc=%d：%s" % (rc, s), file=sys.stderr)
            return rc
    ensure_service_entry()
    print(json.dumps(paths(), ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------- 健康 / 判定
def _get_json(url: str, timeout: float = 3.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def health(base: str = JUDGE_BASE):
    return _get_json(base + "/health")


def judge(text: str, prev_tier=None, prev_task=None, session_id: str = "t235", base: str = JUDGE_BASE):
    body = json.dumps({"task": text, "prev_tier": prev_tier, "prev_task": prev_task,
                       "session_id": session_id}).encode("utf-8")
    req = urllib.request.Request(base + "/judge", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"error": "%s: %s" % (type(exc).__name__, exc)}


# ---------------------------------------------------------------- 启停
def _port_owner_pids(port: int) -> list[int]:
    if os.name != "nt":
        return []
    proc = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    pids = []
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(":%d" % port):
            try:
                pids.append(int(parts[4]))
            except ValueError:
                pass
    return sorted(set(pids))


def stop() -> int:
    stopped = 0
    for port in (JUDGE_PORT, FACADE_PORT):
        for pid in _port_owner_pids(port):
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
            stopped += 1
            print("已停止 :%d 上的进程 %d" % (port, pid))
    if stopped == 0:
        print("没有在跑的服务")
    return 0


def start(wait_seconds: int = 180) -> int:
    """启动判定服务（幂等）+ 浏览器直连桥。权重路径由 service_entry.py 固定为软件目录内。"""
    ensure_service_entry()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    py = paths()["python"]
    if not Path(py).is_file():
        print("解释器缺失：%s（先跑 migrate）" % py, file=sys.stderr)
        return 2

    info = health()
    if info and info.get("protocol") == "finetuned":
        print("判定服务已在跑：%s" % json.dumps(info, ensure_ascii=False))
    else:
        log = open(LOG_DIR / "judge.log", "ab")
        creation = 0x00000008 if os.name == "nt" else 0  # DETACHED_PROCESS
        subprocess.Popen([py, str(SERVICE_ENTRY), "--http", "--port", str(JUDGE_PORT)],
                         stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                         creationflags=creation, close_fds=True,
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            time.sleep(1.0)
            info = health()
            if info and info.get("protocol") == "finetuned":
                break
        print("判定服务：%s" % (json.dumps(info, ensure_ascii=False) if info else "未就绪（见 logs/judge.log）"))
        if not (info and info.get("protocol") == "finetuned"):
            return 3

    facade_log = open(LOG_DIR / "facade.log", "ab")
    creation = 0x00000008 if os.name == "nt" else 0
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "facade"],
                     stdout=facade_log, stderr=facade_log, stdin=subprocess.DEVNULL,
                     creationflags=creation, close_fds=True)
    time.sleep(0.8)
    f = _get_json("http://127.0.0.1:%d/auto/health" % FACADE_PORT)
    print("浏览器直连桥：%s" % ("就绪" if f else "未就绪（见 logs/facade.log）"))
    return 0


# ---------------------------------------------------------------- 浏览器直连桥
def serve_facade() -> int:
    """本地桥：给**产品界面**一个能跨源读取的判定入口。

    判定服务本身的 POST /judge 没有 CORS 头（只有 /health 与 /state 调 _cors），
    浏览器从 :5200 直接 POST 会被拦。这个桥只做两件事：加白名单 CORS + 转发到 :8765，
    判定逻辑一行不复制。
    """
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    allowed = ("http://127.0.0.1:", "http://localhost:", "http://[::1]:")

    class Handler(BaseHTTPRequestHandler):
        def _cors(self):
            origin = self.headers.get("Origin") or ""
            if origin.startswith(allowed):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def _send(self, payload, status=200):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self._send({}, 204)

        def do_GET(self):
            if self.path == "/auto/health":
                info = health()
                self._send({"judge": bool(info and info.get("protocol") == "finetuned"),
                            "model": (info or {}).get("model", ""),
                            "protocol": (info or {}).get("protocol", "")})
                return
            if self.path == "/auto/state":
                self._send(_get_json(JUDGE_BASE + "/state") or {"sessions": {}})
                return
            self._send({"error": "not found"}, 404)

        def do_POST(self):
            if self.path != "/auto/decide":
                self._send({"error": "not found"}, 404)
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                self._send({"error": "bad json"}, 400)
                return
            text = str(payload.get("text") or "")
            if not text.strip():
                self._send({"error": "empty text"}, 400)
                return
            result = judge(text, payload.get("prev_tier"), payload.get("prev_task"),
                           str(payload.get("session") or "lzh-ui"))
            if "error" in result:
                self._send(result, 503)
                return
            self._send(result)

        def log_message(self, fmt, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", FACADE_PORT), Handler)
    print("facade on http://127.0.0.1:%d" % FACADE_PORT, flush=True)
    server.serve_forever()
    return 0


# ---------------------------------------------------------------- 模型档位
def read_models() -> list[dict]:
    """读本机模型清单（只读；model_config.json 不在本任务的改动范围内）。"""
    data = json.loads(MODEL_CONFIG.read_text(encoding="utf-8"))
    raw = data.get("models") or []
    if isinstance(raw, dict):
        raw = [dict(v, id=k) for k, v in raw.items()]
    out = []
    for m in raw:
        declared = m.get("reasoningEfforts") or m.get("reasoning_efforts") or []
        declared = [e for e in declared if e in TIER_ORDER]
        out.append({
            "id": str(m.get("id") or m.get("name") or ""),
            "name": str(m.get("name") or m.get("modelId") or m.get("model_id") or ""),
            "provider": str(m.get("provider") or ""),
            "declared": declared,
            "supported": declared or list(GENERIC_EFFORTS),
        })
    return out


def map_tier(tier: str, supported: list[str]) -> tuple[str, str | None]:
    """判定出的强度 -> 该模型真正支持的强度。返回 (实际发送的档位, 回落说明或 None)。

    「不支持的组合不许静默」：回落时一定带一句人话原因，界面直接显示。
    """
    tier = (tier or "").strip().lower()
    if tier in supported:
        return tier, None
    if tier == "max":
        top = [e for e in ("high", "medium", "low") if e in supported]
        if top:
            return top[0], "这个模型最高支持到「高」，自动按「高」发送"
    if not supported:
        return "", "这个模型没有可用的思考强度，自动不作用于它"
    return supported[-1], "这个模型不支持判定出的强度，已按它支持的最高一档发送"


def models_report() -> list[dict]:
    rows = []
    for m in read_models():
        mapping = {}
        for tier in ("low", "high", "max"):
            effort, note = map_tier(tier, m["supported"])
            mapping[tier] = {"effort": effort, "note": note}
        rows.append({**m, "auto_mapping": mapping,
                     "participates": bool(mapping["low"]["effort"] or mapping["high"]["effort"])})
    return rows


# ---------------------------------------------------------------- profile 层
ROW_BLOCK = "\n".join([
    ROW_BEGIN,
    "# 判定服务由 backend/scripts/router_laya_setup.py start 负责启停（autoStart: false），",
    "# 权重/venv 都在 backend/data/router-laya 下（D-25）。mode 默认 manual：用户没选「自动」",
    "# 时插件一个字都不改请求，与「思考强度: 默认」一致。",
    "# 必须是 insert 形状：裸的「- id: router-laya」在 patch 语义里是改一个已存在的条目，",
    "# DSH 会直接报 patch: entry \"router-laya\" not found（实测）。",
    "- insert:",
    "    - id: router-laya",
    "      name: 'dsh-router-laya'",
    "      config:",
    "        auto: true",
    "        global: false",
    "        mode: manual",
    "        autoStart: false",
    ROW_END,
    "",
])


def install_profile(profile: str, dry_run: bool = False) -> int:
    target = profile_patch(profile)
    if not target.is_file():
        print("没有这个 profile：%s" % target, file=sys.stderr)
        return 2
    text = target.read_text(encoding="utf-8")
    if ROW_BEGIN in text:
        print("%s：已有该层，跳过" % profile)
        return 0
    backup = Path(str(target) + ".bak-t235")
    if not backup.exists():
        shutil.copyfile(target, backup)
        print("%s：备份 -> %s" % (profile, backup.name))
    if dry_run:
        print("%s：待写入（dry-run）" % profile)
        return 0
    target.write_text(text.rstrip("\n") + "\n\n" + ROW_BLOCK, encoding="utf-8")
    print("%s：已加层" % profile)
    return 0


def rollback_profile(profile: str) -> int:
    target = profile_patch(profile)
    backup = Path(str(target) + ".bak-t235")
    if not backup.is_file():
        print("%s：没有备份，无法回滚" % profile, file=sys.stderr)
        return 2
    shutil.copyfile(backup, target)
    same = target.read_bytes() == backup.read_bytes()
    print("%s：已还原（逐字一致=%s）" % (profile, same))
    return 0 if same else 4


# ---------------------------------------------------------------- 插件包装进 profile
PLUGIN_PACKAGE = "dsh-router-laya"
# 插件只会装在用户目录里的 desktop profile（桌面应用的「插件」页），我们自己的 profile 里没有。
PLUGIN_SOURCE = Path.home() / ".dsh" / "profiles" / "desktop" / "node_modules" / PLUGIN_PACKAGE
# index.js 第一行就 `import z from '@deepseek-ai/schemastery'`：裸名解析是从**插件文件自己**向上找
# node_modules，所以 peer 必须落在同一个模块根里；schemastery 自己还要 cosmokit 与 @standard-schema/spec。
# 版本由插件的 peerDependencies 决定（schemastery ~3.18.4），这里直接从桌面那份安装里复制同一份。
PEER_PACKAGES = ("@deepseek-ai/schemastery", "@deepseek-ai/cosmokit", "@standard-schema/spec")


def profile_module_root(profile: str) -> Path:
    return dsh_home() / "profiles" / profile / "node_modules"


def _node() -> str:
    return os.environ.get("NODE") or shutil.which("node") or "node"


def install_plugin(profile: str) -> int:
    """把 dsh-router-laya（+ 它的 peer）装进某个 profile 的模块根，并证明能被 import。

    只走插件包自己的 `install.mjs`（复制四个文件，不链接、不改包内代码）；peer 是纯复制。
    幂等：重复跑结果一致（install.mjs 覆盖写，copytree 用 dirs_exist_ok）。
    """
    root = profile_module_root(profile)
    if not root.is_dir():
        print("%s：没有模块根 %s" % (profile, root), file=sys.stderr)
        return 2
    installer = PLUGIN_SOURCE / "install.mjs"
    if not installer.is_file():
        print("%s：找不到插件源 %s" % (profile, PLUGIN_SOURCE), file=sys.stderr)
        return 3
    proc = subprocess.run(
        [_node(), str(installer), str(root)],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        print("%s：install.mjs 失败 rc=%d %s" % (profile, proc.returncode, proc.stderr[-500:]),
              file=sys.stderr)
        return proc.returncode
    for rel in PEER_PACKAGES:
        src = PLUGIN_SOURCE.parent / rel
        if not src.is_dir():
            print("%s：缺 peer 源 %s" % (profile, src), file=sys.stderr)
            return 4
        shutil.copytree(src, root / rel, dirs_exist_ok=True)
    # 验：在模块根里真解析一次（dump-config 不 import，证明不了这件事）
    probe = subprocess.run(
        [_node(), "--input-type=module", "-e",
         "const m = await import('%s'); console.log(m.name)" % PLUGIN_PACKAGE],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if probe.returncode != 0:
        print("%s：装好但 import 不了：%s" % (profile, probe.stderr.strip()[-500:]), file=sys.stderr)
        return 5
    print("%s：已装 %s -> %s（import 名=%s）"
          % (profile, PLUGIN_PACKAGE, root, probe.stdout.strip()))
    return 0


# ---------------------------------------------------------------- 验收
def verify() -> int:
    ok = True
    p = paths()
    home = Path.home() / ".dsh"
    for key in ("weights", "venv", "python", "service_entry", "service_source"):
        value = Path(p[key])
        inside = DATA_ROOT in value.parents or value == DATA_ROOT
        outside_home = home not in value.parents
        exists = value.exists()
        print("%-14s %-72s inside=%s outside_home=%s exists=%s"
              % (key, value, inside, outside_home, exists))
        ok = ok and inside and outside_home and exists
    info = health()
    ok = ok and bool(info and info.get("protocol") == "finetuned")
    served = (info or {}).get("model", "")
    print("judge /health model=%s（必须在软件目录内）" % served)
    served_path = Path(served).resolve() if served else None
    ok = ok and served_path is not None and DATA_ROOT.resolve() in served_path.parents
    for row in models_report():
        legal = all((m["effort"] in row["supported"]) or (m["effort"] == "" and not row["participates"])
                    for m in row["auto_mapping"].values())
        print("模型 %-45s 声明=%s 支持=%s 自动合法=%s"
              % (row["id"], row["declared"] or "无", row["supported"], legal))
        ok = ok and legal
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="router-laya 就地化 / 启停 / profile 层管理（T-235）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("paths")
    m = sub.add_parser("migrate")
    m.add_argument("--from", dest="source")
    m.add_argument("--force", action="store_true")
    sub.add_parser("health")
    sub.add_parser("start")
    sub.add_parser("stop")
    sub.add_parser("restart")
    sub.add_parser("facade")
    j = sub.add_parser("judge")
    j.add_argument("--text", required=True)
    sub.add_parser("models")
    sub.add_parser("verify")
    for name in ("install-profile", "rollback-profile", "install-plugin"):
        sp = sub.add_parser(name)
        sp.add_argument("--profile", action="append", default=[])
    args = ap.parse_args(argv)

    if args.cmd == "paths":
        print(json.dumps(paths(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "migrate":
        return migrate(args.source, args.force)
    if args.cmd == "health":
        info = health()
        print(json.dumps(info, ensure_ascii=False) if info else "未就绪")
        return 0 if info else 3
    if args.cmd == "start":
        return start()
    if args.cmd == "stop":
        return stop()
    if args.cmd == "restart":
        stop()
        time.sleep(1.0)
        return start()
    if args.cmd == "facade":
        return serve_facade()
    if args.cmd == "judge":
        print(json.dumps(judge(args.text), ensure_ascii=False))
        return 0
    if args.cmd == "models":
        print(json.dumps(models_report(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "verify":
        return verify()
    if args.cmd == "install-profile":
        rc = 0
        for name in (args.profile or list(PROFILES)):
            rc = max(rc, install_profile(name))
        return rc
    if args.cmd == "rollback-profile":
        rc = 0
        for name in (args.profile or list(PROFILES)):
            rc = max(rc, rollback_profile(name))
        return rc
    if args.cmd == "install-plugin":
        rc = 0
        for name in (args.profile or list(PROFILES)):
            rc = max(rc, install_plugin(name))
        return rc
    return 2


if __name__ == "__main__":
    sys.exit(main())

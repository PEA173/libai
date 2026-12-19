#!/usr/bin/env python3
"""业务逻辑体检 verify_logic.py：AGENTS.md 红线静态扫描 + 真实端点连通性。

默认全程只读（GET 端点 + 扫源码），不写任何业务数据。
    python verify_logic.py            # 只读体检（需要后端在跑，否则端点项降级为 WARN）
    python verify_logic.py --offline  # 只扫源码，不打后端
    python verify_logic.py --write    # 额外做一次「建作品→查→删」往返，验证写路径与清理

退出码：0 = 无 ERROR；1 = 有 ERROR。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONT_SRC = ROOT / "ui-frontend" / "src"

# T-396：后端真实监听 8000（start-all.ps1 / backend/.env 的 API_PORT 都对齐到它）。
# T-399：原先排在后面的 8001 兜底已删 —— 多一个候选端口只会在 8000 没起时
# 连到一个"没人监听或别的进程"的端口，把「后端没起」误报成「端点坏了」。
API_BASES = ("http://127.0.0.1:8000",)

SKIP_DIRS = {"node_modules", "dist", "build", ".git", "__pycache__", ".venv", "venv", ".pytest_cache"}
TEST_HINTS = ("__tests__", ".test.", ".spec.", "__debug_")

errors: list[str] = []
warnings: list[str] = []
passed: list[str] = []
# 本机设备密钥：破坏性只读端点（如 /incubate/sync/projects）要求 Bearer，探测前先引导
_AUTH_TOKEN: str | None = None


def ok(m: str) -> None:
    passed.append(m)


def warn(m: str) -> None:
    warnings.append(m)


def fail(m: str) -> None:
    errors.append(m)


def walk(base: Path, suffixes: tuple[str, ...]):
    if not base.exists():
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if fn.endswith(suffixes):
                yield Path(dirpath) / fn


def is_test_file(p: Path) -> bool:
    s = str(p).replace("\\", "/")
    return any(h in s for h in TEST_HINTS)


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


# ── 红线 1：前端 API 双前缀（历史上反复出现 3 次）──────────────
# client / aiClient 的 baseURL 已经是 /api，路径再写 /api 就变成 /api/api/... → 404
DOUBLE_PREFIX_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:client|aiClient|apiClient)\s*\.\s*(?:get|post|put|delete|patch)"
    r"(?:<[^>]*>)?\s*\(\s*[`'\"](/api/)"
)


def check_double_prefix() -> None:
    hits = []
    for f in walk(FRONT_SRC, (".ts", ".tsx")):
        for i, line in enumerate(read(f).splitlines(), 1):
            if DOUBLE_PREFIX_RE.search(line):
                hits.append(f"{f.relative_to(ROOT)}:{i}: {line.strip()[:90]}")
    for h in hits:
        fail(f"API 双前缀（会请求成 /api/api/...）{h}")
    if not hits:
        ok("前端无 client/aiClient 路径带 /api 双前缀")


# ── 红线 2：禁止 /api/proseforge/* 独立前缀（必须已消融）───────
def check_proseforge_prefix() -> None:
    hits = []
    for f in walk(FRONT_SRC, (".ts", ".tsx")):
        for i, line in enumerate(read(f).splitlines(), 1):
            if re.search(r"[`'\"]/api/proseforge/", line):
                hits.append(f"{f.relative_to(ROOT)}:{i}")
    for f in walk(BACKEND / "app", (".py",)):
        for i, line in enumerate(read(f).splitlines(), 1):
            if re.search(r'prefix\s*=\s*"/?proseforge', line):
                hits.append(f"{f.relative_to(ROOT)}:{i}（后端独立 proseforge 前缀）")
    for h in hits:
        fail(f"违反消融规范：禁用 /api/proseforge/* 前缀 {h}")
    if not hits:
        ok("无 /api/proseforge/* 独立前缀")


# ── 红线 3：LLM 调用必须走统一网关 ───────────────────────────
# llm_helper 自己当然要打 /chat/completions，扫描范围排除它本身
def check_llm_gateway() -> None:
    hits = []
    for f in walk(BACKEND / "app", (".py",)):
        if f.name == "llm_helper.py" or "llm_helper" in str(f.parent):
            continue
        text = read(f)
        if re.search(r"https?://[^\s\"']*/chat/completions", text):
            hits.append(str(f.relative_to(ROOT)))
    for h in hits:
        fail(f"疑似直连模型端点，未走 llm_helper.call_llm：{h}")
    if not hits:
        ok("除 llm_helper 外无直连 /chat/completions")


# ── 红线 4：空 catch / 空 except（棘轮式闸门，只罚新增）───────
# 存量 400+ 处（localStorage 尽力而为、hook 统计、DOM 探测一类）。当硬闸门会让体检
# 天天红、从此没人看；但完全不罚，这个模式就会继续长——本轮"异常被静默吞掉"就在
# 三处各自发作过（拆书落库只记 WARNING / reader 导出直接 pass / 创作侧别名查询
# except 返回 {}），每一次都是"出了问题但没人知道"。
# 所以做成棘轮：基线记在 verify_baseline.json（按文件计数，行号漂移不误报），
# 任何文件**新增**即 FAIL；修少了提示可以 --update-baseline 收紧。
BASELINE_FILE = ROOT / "verify_baseline.json"


def _scan_empty_catch() -> dict[str, int]:
    per_file: dict[str, int] = {}
    for f in walk(FRONT_SRC, (".ts", ".tsx")):
        if is_test_file(f):
            continue
        n = len(re.findall(r"catch\s*(?:\([^)]*\))?\s*\{\s*\}", read(f)))
        if n:
            per_file[str(f.relative_to(ROOT)).replace("\\", "/")] = n
    for f in walk(BACKEND / "app", (".py",)):
        lines = read(f).splitlines()
        n = sum(
            1 for i in range(len(lines) - 1)
            if re.match(r"\s*except[^\n:]*:\s*$", lines[i]) and re.match(r"\s*pass\s*$", lines[i + 1])
        )
        if n:
            per_file[str(f.relative_to(ROOT)).replace("\\", "/")] = n
    return per_file


def check_empty_catch(update_baseline: bool = False) -> None:
    current = _scan_empty_catch()
    total = sum(current.values())

    if update_baseline or not BASELINE_FILE.exists():
        BASELINE_FILE.write_text(
            json.dumps({"empty_catch": current}, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8",
        )
        verb = "已按当前值收紧" if update_baseline else "基线缺失，已生成"
        warn(f"{verb}：空 catch/except 基线 = {total} 处 / {len(current)} 个文件；"
             "此后任何文件新增即 FAIL。")
        return

    baseline = json.loads(BASELINE_FILE.read_text(encoding="utf-8")).get("empty_catch", {})
    worse = sorted(
        ((p, n, baseline.get(p, 0)) for p, n in current.items() if n > baseline.get(p, 0)),
        key=lambda x: -(x[1] - x[2]),
    )
    base_total = sum(baseline.values())
    if worse:
        for p, n, b in worse:
            fail(f"新增空 catch/except：{p} 由 {b} 处升到 {n} 处（规范：至少记录错误）")
        warn(f"基线 {base_total} → 当前 {total}。要么把新增改成记录错误，"
             "要么确实接受现状再跑 --update-baseline")
    elif total < base_total:
        ok(f"无新增空 catch/except；且比基线少 {base_total - total} 处，"
           "可跑 --update-baseline 收紧")
    else:
        ok(f"无新增空 catch/except（基线 {base_total} 处）")


# ── 红线 5：console.log / TODO 治理 ──────────────────────────
def check_hygiene() -> None:
    logs, todos = [], []
    for f in walk(FRONT_SRC, (".ts", ".tsx")):
        if is_test_file(f):
            continue
        for i, line in enumerate(read(f).splitlines(), 1):
            if re.search(r"(?<![.\w])console\.log\(", line):
                logs.append(f"{f.relative_to(ROOT)}:{i}")
            if re.search(r"//\s*(TODO|FIXME)", line):
                todos.append(f"{f.relative_to(ROOT)}:{i}")
    for h in logs:
        warn(f"生产代码里的 console.log（规范只允许 warn/error）{h}")
    for h in todos[:10]:
        warn(f"TODO/FIXME 待清 {h}")
    if not logs and not todos:
        ok("生产代码无 console.log / 无 TODO-FIXME 残留")


# ── 红线 6：z-index 不得用野值 ───────────────────────────────
def check_zindex() -> None:
    hits = []
    for f in walk(FRONT_SRC, (".ts", ".tsx", ".css")):
        for i, line in enumerate(read(f).splitlines(), 1):
            for m in re.finditer(r"z-?index\D{0,3}(\d{3,})", line, re.I):
                if int(m.group(1)) > 1003:
                    hits.append(f"{f.relative_to(ROOT)}:{i} = {m.group(1)}")
    for h in hits:
        warn(f"z-index 超出规范上限 1003：{h}")
    if not hits:
        ok("z-index 未出现野值（≤1003）")


# 拆书持久层的三个辅助：判本地是否还有正文、区分可回填与不可回填、找同书多行
def _novel_text_chars(novel_id: str) -> int:
    """某 novel 在本地的正文总字数（回填脚本判 skip 用的就是这一口径）。"""
    db = BACKEND / "data" / "novel_assistant.db"
    if not novel_id or not db.exists():
        return 0
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        n = conn.execute(
            "SELECT COALESCE(SUM(LENGTH(content)), 0) FROM chapters WHERE novel_id = ?",
            (novel_id,),
        ).fetchone()[0]
        conn.close()
        return int(n or 0)
    except sqlite3.Error:
        return 0


def _split_backfillable(rows) -> tuple[list[str], list[str]]:
    """缺样本的记录分成「脚本能补」与「本地已无正文、脚本必 skip」两组。"""
    backfillable: list[str] = []
    dead: list[str] = []
    for book_id, name, cov_json in rows:
        try:
            cov = json.loads(cov_json or "{}")
        except json.JSONDecodeError:
            continue
        if cov.get("text_samples") and cov.get("style_stats"):
            continue
        (backfillable if _novel_text_chars(str(cov.get("novel_id") or "")) > 0 else dead).append(name)
    return backfillable, dead


def _duplicate_book_rows(rows) -> list[str]:
    """同一本书因平台前缀不同落多行（book_id 去掉前缀后撞车）。"""
    by_key: dict[str, list[tuple[str, str]]] = {}
    for book_id, name, _cov in rows:
        bare = str(book_id).split("_", 1)[-1]
        by_key.setdefault(bare, []).append((str(book_id), name))
    return [
        f"《{name}》{len(group)} 行（{' / '.join(b for b, _ in group)}）"
        for group in by_key.values() if len(group) > 1
        for name in [group[0][1]]
    ]


# ── 拆书持久层健康：面板说完成，落库未必 ──────────────────────
# 09-23 实证过 UNIQUE 撞库导致 coverage 缺维度，这里做长期哨兵
def check_decon_store() -> None:
    db = BACKEND / "data" / "app.db"
    if not db.exists():
        warn(f"未找到 {db.relative_to(ROOT)}，跳过拆书持久层检查")
        return
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = conn.execute(
            "SELECT book_id, name, coverage_json FROM deconstruct_results"
        ).fetchall()
        conn.close()
    except sqlite3.Error as e:
        warn(f"拆书持久层读取失败：{e}")
        return
    if not rows:
        ok("拆书持久层暂无记录")
        return
    thin = []
    no_sample = []
    for book_id, name, cov_json in rows:
        try:
            cov = json.loads(cov_json or "{}")
        except json.JSONDecodeError:
            thin.append(f"{name}（coverage_json 解析失败）")
            continue
        missing = [k for k in ("factions_analysis", "world_building", "weird_plots") if not cov.get(k)]
        if missing:
            thin.append(f"{name} 缺 {'/'.join(missing)}")
        if not cov.get("text_samples") or not cov.get("style_stats"):
            no_sample.append(name)
    if thin:
        for t in thin:
            warn(f"拆书结果维度不全（重拆可补，或该版本本就未抽）：{t}")
    else:
        ok(f"拆书持久层 {len(rows)} 条记录三维度齐全")
    if no_sample:
        # 原文样本/文风量化是 V26.10 加的，存量记录靠脚本补（0 token、不必重拆）。
        # 但脚本有一条硬规则：本地没有留存正文就 skip——所以"照 WARN 跑一遍脚本"
        # 对那类记录是白跑。分开报，别给错处方。
        backfillable, dead = _split_backfillable(rows)
        if backfillable:
            warn("拆书结果缺原文样本/文风量化（跑 backend/scripts/backfill_text_samples.py --apply）："
                 + "、".join(backfillable))
        if dead:
            warn("拆书结果缺原文样本且本地无留存正文，回填脚本会 skip，只能重下正文或重拆："
                 + "、".join(dead))
    else:
        ok(f"拆书结果 {len(rows)} 条均带原文样本与文风量化")
    dupes = _duplicate_book_rows(rows)
    if dupes:
        warn("同一本书在拆书持久层有多行（book_id 平台前缀未归一的历史形态），"
             "读取按裸 ID → 前缀依次匹配，写入已归一：" + "；".join(dupes))


# ── 真实端点连通性（只读）────────────────────────────────────
READ_ENDPOINTS = [
    "/api/health",
    "/api/novel/list",
    "/api/guard/list",
    "/api/guard/modes",
    "/api/incubate/sync/projects",
    "/api/v1/inspiration/deconstruct/history",
]
# 这几个要求 novel_id 查询参数，得先拿一本真实作品再查
NOVEL_SCOPED = [
    "/api/creative/causality/list",
    "/api/creative/foreshadowings/list",
    "/api/creative/characters/list",
]


def check_endpoints(base: str) -> str | None:
    global _AUTH_TOKEN
    _AUTH_TOKEN = _bootstrap_token(base)
    for path in READ_ENDPOINTS:
        status, raw = http("GET", base + path)
        if status == 200:
            ok(f"端点 {path} → 200")
        else:
            fail(f"端点 {path} → HTTP {status}（{raw[:90]}）")

    novel_id = None
    status, raw = http("GET", base + "/api/novel/list")
    if status == 200:
        novel_id = _first_novel_id(raw)
        if not novel_id:
            warn("作品列表为空，跳过按作品维度的端点检查")
    if novel_id:
        for path in NOVEL_SCOPED:
            status, raw = http("GET", f"{base}{path}?novel_id={novel_id}")
            if status == 200:
                ok(f"端点 {path}?novel_id={str(novel_id)[:12]}… → 200")
            else:
                fail(f"端点 {path} → HTTP {status}（{raw[:90]}）")
    return novel_id


def _first_novel_id(raw: str) -> str | None:
    """从作品列表响应里挖第一个 novel id。后端有 snake/camel 两种形状，都试。"""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    node = payload.get("data", payload)
    if isinstance(node, dict):
        node = node.get("novels") or node.get("items") or node.get("list") or []
    if not isinstance(node, list) or not node:
        return None
    first = node[0]
    if isinstance(first, dict):
        for k in ("id", "novel_id", "novelId"):
            if first.get(k):
                return str(first[k])
    return None


def _bootstrap_token(base: str) -> str | None:
    """本机引导设备密钥（仅回环可用），供要求破坏性鉴权的只读端点探测使用。"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(base + "/api/auth/local-bootstrap", method="GET")
        with opener.open(req, timeout=5) as r:
            payload = json.loads(r.read().decode("utf-8", errors="replace"))
        token = str(payload.get("token") or "").strip()
        return token or None
    except Exception as exc:
        warn(f"本机设备密钥引导失败（受门禁的只读端点会 401）：{exc}")
        return None


def http(method: str, url: str, body: dict | None = None, timeout: float = 12.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if _AUTH_TOKEN and url.startswith(API_BASES[0]):
        req.add_header("Authorization", f"Bearer {_AUTH_TOKEN}")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
            return r.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def resolve_base() -> str | None:
    for b in API_BASES:
        status, _ = http("GET", f"{b}/api/health", timeout=3.0)
        if status == 200:
            # T-396：8000 才是约定端口，落在别处才是"不一致"
            if not b.endswith("8000"):
                warn(f"后端在 {b}（与 8000 的约定不一致），本次按 {b} 检查")
            return b
    return None


def check_double_prefix_is_real_bug(base: str) -> None:
    """反向确认：/api/api/... 必须 404。若哪天返回 200，说明 baseURL 约定被改坏了。"""
    status, _ = http("GET", f"{base}/api/api/health", timeout=6.0)
    if status == 404:
        ok("双重前缀路径确实 404（baseURL=/api 约定成立）")
    else:
        warn(f"/api/api/health 返回 {status}，与「双前缀必 404」的约定不符")


# ── 可选写路径体检 ───────────────────────────────────────────
def check_write_roundtrip(base: str) -> None:
    title = "__体检临时作品_请删除__"
    status, raw = http("POST", f"{base}/api/novel/create?mode=minimal", {"title": title})
    if status not in (200, 201):
        fail(f"创建测试作品失败 HTTP {status}：{raw[:120]}")
        return
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        fail(f"创建测试作品返回非 JSON：{raw[:120]}")
        return
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    novel_id = data.get("id") or data.get("novel_id")
    if not novel_id:
        fail(f"创建成功但没拿到 id：{raw[:160]}")
        return
    try:
        status, raw = http("GET", f"{base}/api/novel/{novel_id}/chapters")
        ok(f"新作品章节端点 → HTTP {status}")
        status, raw = http("DELETE", f"{base}/api/novel/{novel_id}")
        if status not in (200, 204):
            fail(f"删除测试作品失败 HTTP {status}：{raw[:120]}（残留 id={novel_id}）")
            return
        status, raw = http("GET", f"{base}/api/novel/list")
        if novel_id and str(novel_id) in (raw or ""):
            fail(f"删除后列表仍能看到 {novel_id}，清理不彻底")
        else:
            ok("写路径往返通过：创建 → 查章节 → 删除 → 列表已无残留")
    finally:
        print(f"  （测试作品 id={novel_id} 已按创建→删除走完）")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    offline = "--offline" in sys.argv

    print("=" * 62)
    print("业务逻辑体检 verify_logic.py")
    print("=" * 62)

    check_double_prefix()
    check_proseforge_prefix()
    check_llm_gateway()
    check_empty_catch("--update-baseline" in sys.argv)
    check_hygiene()
    check_zindex()
    check_decon_store()

    if offline:
        warn("--offline：跳过端点连通性检查")
    else:
        base = resolve_base()
        if not base:
            warn(f"后端未启动（{API_BASES[0]} 不通），端点连通性检查跳过——先跑 .\\start-all.ps1")
        else:
            check_endpoints(base)
            check_double_prefix_is_real_bug(base)
            if "--write" in sys.argv:
                check_write_roundtrip(base)
            else:
                warn("未做写路径体检（加 --write 会创建并删除一个临时作品）")

    for m in passed:
        print(f"  [OK]   {m}")
    for m in warnings:
        print(f"  [WARN] {m}")
    for m in errors:
        print(f"  [FAIL] {m}")
    print("-" * 62)
    print(f"通过 {len(passed)} · 警告 {len(warnings)} · 失败 {len(errors)}")
    if errors:
        print("结论：业务逻辑体检未通过")
        return 1
    print("结论：业务逻辑体检通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())

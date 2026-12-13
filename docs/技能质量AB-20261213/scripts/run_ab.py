"""技能正文质量 A/B 运行器（全开 62 次；按 docs/技能正文质量AB方案-20261213.md）。

Gate1: 18 main case × A/B = 36
Gate1b: 4 review case × A/B = 8
Gate2: 18 main case × B' = 18

A = 旧一句话空壳（backup/skills/<id>.SKILL.md 正文）
B = 当前六要素正文（skills/<id>/SKILL.md 正文）
B'= 现场派生「执行指令版」：从 B 删掉「何时用/开始前读什么/用到的模板脚本」三节，
     只留步骤/禁区/自检/JSON 契约，**不落盘到 skills/**。

只差 system 正文；user fixture、模型、采样参数逐字相同。
输出与 usage 逐份落盘；任何调用失败写 errors.jsonl 并继续其余 case（最后汇总）。
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
REPO = BASE.parent.parent
SKILLS = REPO / "skills"
BACKUP = REPO / "docs" / "技能治理验收-20261213" / "backup" / "skills"
CASES = BASE / "cases.jsonl"
RAW = BASE / "raw"

# 必须插到 sys.path 才能在仓库外 import app.core.llm_helper
sys.path.insert(0, str(REPO / "backend"))
os.environ.setdefault("TESTING", "1")
os.environ.setdefault("E2E_ISOLATED", "1")

MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
PROVIDER = "nvidia"
TEMPERATURE = 0.7
TOP_P = 0.9
SEED = 20261213
PRIMARY_RE = re.compile(r"(?m)^##\s+(何时用|开始前读什么|用到的模板脚本)\b.*?(?=^##\s|\Z)", re.S)


def body_of(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return text.split("---", 2)[-1].strip() if text.startswith("---") else text.strip()


def bprime(body: str) -> str:
    cleaned = PRIMARY_RE.sub("", body)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def apply_placeholders(text: str, repl: dict | None) -> str:
    for key, val in (repl or {}).items():
        text = text.replace("{" + key + "}", val)
    return text


def transpile(system_body: str, case: dict) -> str:
    """审稿 persona 需复现 unified_review_service 的 system 拼装；其余直接用正文。"""
    prompt = apply_placeholders(system_body, case.get("placeholder"))
    if not case.get("persona"):
        return prompt
    clues = case.get("clues", "未发现机械硬伤，重点审读人物心理与叙事张力")
    criterion = (
        "\n审读判据：区分事实性问题与读感问题；猜测不冒充事实；原文证据不足时不编造解释；"
        "没有具体依据不凑问题；检查项只作提醒，不按项数凑缺陷。"
    )
    # A 版：旧正文 + 旧 service（无判据句）；B 版：新正文已自带判据，service 也追加
    suffix = (
        f"【客观质检矩阵探测到的可疑切片（供你研判参考）】：\n{clues}\n\n"
        "【输出指令】：\n"
        "请围绕「因果连续性」「人物对白质感」「行文节奏美学」三大维度输出审稿报告。\n"
        "务必引用原文短句作为证据，给出具体的改写建议，言辞专业、客观、直击痛点。"
        "不要改写整章，不要输出闲聊。"
    )
    return prompt.strip() + "\n\n" + suffix + criterion


async def call_one(*, system: str, user: str, max_tokens: int) -> tuple[str, dict, float]:
    from app.core.llm_helper import call_llm

    usage: dict = {}
    t0 = time.time()
    result = await call_llm(
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        model=MODEL, provider=PROVIDER,
        temperature=TEMPERATURE, top_p=TOP_P, max_tokens=max_tokens,
        use_cache=False, skip_auto_injection=True, no_fallback=True,
        timeout_seconds=120, seed=SEED, usage_out=usage,
    )
    return str(result), usage, time.time() - t0


def strip_fence(s: str) -> str:
    s = s.strip()
    m = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", s, re.I)
    return m.group(1).strip() if m else s


def metrics(case: dict, version: str, out: str, usage: dict, elapsed: float, system: str) -> dict:
    row = {
        "case_id": case["id"], "skill": case["skill"], "version": version,
        "elapsed_s": round(elapsed, 2),
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "out_chars": len(out), "system_chars": len(system),
        "META_LEAK": bool(re.search(r"何时用|开始前读什么|用到的模板脚本|无外部模板|本技能不自带", out)),
        "INVALID_JSON": False, "FIELD_DRIFT": [], "PLACEHOLDER_LEFT": bool(re.search(r"\{(?:directive|focus)\}", out)),
        "META_OUTPUT": False, "OVER_REPORT": False, "UNGROUNDED": [],
    }
    if case.get("expect_json"):
        try:
            parsed = json.loads(strip_fence(out))
            if isinstance(parsed, dict):
                missing = [f for f in case.get("json_fields", []) if f not in parsed]
                row["FIELD_DRIFT"] = missing
        except Exception:
            row["INVALID_JSON"] = True
    if case["skill"] == "novel_creation_output_only" and re.search(r"好的|以下是|^说明|作为 ?AI", out.strip()):
        row["META_OUTPUT"] = True
    if case.get("persona") and case.get("kind") == "boundary":
        # 干净正文的 findings 数由后续盲评对照 A/B 判定，这里只标原始数量
        try:
            parsed = json.loads(strip_fence(out))
            row["findings_count"] = len(parsed.get("findings") or []) if isinstance(parsed, dict) else -1
        except Exception:
            row["findings_count"] = -1
    return row


async def run_gate(cases: list[dict], versions: list[str], label: str, errors: list, resume: bool = False) -> list[dict]:
    from app.core.llm_helper import call_llm  # noqa: F401  预热 import

    rows: list[dict] = []
    total = len(cases) * len(versions)
    done = 0
    for case in cases:
        sid = case["skill"]
        for version in versions:
            if version == "A":
                src = BACKUP / f"{sid}.SKILL.md"
                body = body_of(src)
            else:
                src = SKILLS / sid / "SKILL.md"
                body = body_of(src)
                if version == "B'":
                    body = bprime(body)
            system = transpile(body, case)
            out_dir = RAW / label / case["id"]
            out_dir.mkdir(parents=True, exist_ok=True)
            target = out_dir / f"{version}.txt"
            if resume and target.exists():
                out = target.read_text(encoding="utf-8")
                usage_file = out_dir / f"{version}.usage.json"
                usage = json.loads(usage_file.read_text(encoding="utf-8")).get("usage", {}) if usage_file.exists() else {}
                rows.append(metrics(case, version, out, usage, 0.0, system))
                done += 1
                print(f"[{label}] SKIP {done}/{total} {case['id']} {version}", flush=True)
                continue
            try:
                out, usage, elapsed = await call_one(
                    system=system, user=case["user"], max_tokens=case.get("max_tokens", 1000)
                )
                target.write_text(out, encoding="utf-8")
                (out_dir / f"{version}.usage.json").write_text(
                    json.dumps({"usage": usage, "elapsed_s": round(elapsed, 2),
                                "system_sha256": hashlib.sha256(system.encode("utf-8")).hexdigest(),
                                "model": MODEL, "provider": PROVIDER, "seed": SEED},
                               ensure_ascii=False, indent=2), encoding="utf-8"
                )
                rows.append(metrics(case, version, out, usage, elapsed, system))
            except Exception as e:
                errors.append({"case": case["id"], "version": version, "error": f"{type(e).__name__}: {e}"})
                rows.append({"case_id": case["id"], "skill": sid, "version": version, "ERROR": f"{type(e).__name__}: {str(e)[:200]}"})
            done += 1
            print(f"[{label}] {done}/{total} {case['id']} {version}", flush=True)
    return rows


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gate", choices=["1", "1b", "2", "all"], default="all")
    ap.add_argument("--resume", action="store_true", help="已有输出的 case/version 跳过，不重复消耗额度")
    ap.add_argument("--only", default="", help="逗号分隔 case id 白名单（复测单点负例用）")
    ap.add_argument("--versions", default="", help="覆盖版本列表，如 B 或 B,A（复测只跑新版）")
    ap.add_argument("--tag", default="", help="输出子目录/汇总文件后缀，避免覆盖首轮结果")
    args = ap.parse_args()
    suffix = f"-{args.tag}" if args.tag else ""
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.only:
        wanted = {s.strip() for s in args.only.split(",") if s.strip()}
        cases = [c for c in cases if c["id"] in wanted]
        missing = wanted - {c["id"] for c in cases}
        if missing:
            raise SystemExit(f"unknown case id: {sorted(missing)}")
    main_cases = [c for c in cases if not c.get("persona")]
    review_cases = [c for c in cases if c.get("persona")]
    versions = [v.strip() for v in args.versions.split(",") if v.strip()] if args.versions else None
    errors: list[dict] = []
    rows: list[dict] = []
    if args.gate in ("1", "all"):
        rows += await run_gate(main_cases, versions or ["A", "B"], f"gate1{suffix}", errors, args.resume)
    if args.gate in ("1b", "all"):
        rows += await run_gate(review_cases, versions or ["A", "B"], f"gate1b{suffix}", errors, args.resume)
    if args.gate in ("2", "all"):
        rows += await run_gate(main_cases, versions or ["B'"], f"gate2{suffix}", errors, args.resume)

    (BASE / f"metrics{suffix}.csv").write_text(
        ",".join(["case_id", "skill", "version", "elapsed_s", "prompt_tokens", "completion_tokens",
                  "out_chars", "system_chars", "META_LEAK", "INVALID_JSON", "FIELD_DRIFT",
                  "PLACEHOLDER_LEFT", "META_OUTPUT", "OVER_REPORT", "UNGROUNDED", "findings_count", "ERROR"])
        + "\n" + "\n".join(
            ",".join(json.dumps(r.get(k, ""), ensure_ascii=False) if isinstance(r.get(k, ""), (list, dict)) else str(r.get(k, ""))
                     for k in ["case_id", "skill", "version", "elapsed_s", "prompt_tokens", "completion_tokens",
                               "out_chars", "system_chars", "META_LEAK", "INVALID_JSON", "FIELD_DRIFT",
                               "PLACEHOLDER_LEFT", "META_OUTPUT", "OVER_REPORT", "UNGROUNDED", "findings_count", "ERROR"])
            for r in rows
        ) + "\n", encoding="utf-8"
    )
    (BASE / f"errors{suffix}.jsonl").write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in errors), encoding="utf-8")
    (BASE / f"run-log{suffix}.md").write_text(
        f"# A/B 运行记录\n\n- 完成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"- 调用总数：{len(rows)}，其中失败 {len(errors)}\n"
        f"- 模型：{PROVIDER}/{MODEL}，temperature={TEMPERATURE}，top_p={TOP_P}，seed={SEED}\n"
        f"- 过滤：only={args.only or '全部'} versions={versions or '默认'}\n"
        f"- 产物：raw/gate*{suffix}/ 下逐 case 输出与 usage；metrics{suffix}.csv；errors{suffix}.jsonl\n",
        encoding="utf-8",
    )
    print(f"DONE calls={len(rows)} errors={len(errors)}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())

# backend/app/services/prompt_evaluation.py
"""
Prompt Evaluation Engine — 评测用例 / 基线 vs 候选 / 回归门禁 / 发布阈值

定位（8 层架构的 Evaluation Engine 层）:
    没有评测，AI 无法回答「我这次改 Prompt 到底有没有变好」。
    本模块提供最小但完整的闭环评测：

        eval_cases   评测用例：输入变量 + 上下文 + rubric + 关键词硬校验 + 权重
        eval_runs    评测运行：候选得分 / 基线得分 / delta / 回归门禁结论

    run_evaluation()  → 对指定版本跑全部用例 → 加权得分(0-100) → 回填版本 eval_score
    compare_versions() → 同一批用例上基线 vs 候选，输出 delta 与 PASS/FAIL

门禁（发布策略，三道同时满足才 PASS）:
    - 绝对阈值：候选得分 ≥ min_score（默认 70 —— 「平庸不可发布」，
      修复旧默认 50 导致 51→50 这类低质基线也能放行的问题）
    - 回归容忍：候选得分 ≥ 基线得分 - tolerance（吸收跨次评审漂移）
    - 关键词地板：定义了 expect_keywords 的用例，其加权命中率 ≥ keyword_floor
      （默认 0.6）—— 确定性硬校验，评审模型打亲情分也压不过实打实的缺词
    prompt_versioning.publish_version(require_eval=True) 据此决定能否发布。

评审可靠性（针对「生成模型与评审模型同偏好 → 自我强化」）:
    - 评审取 JUDGE_SAMPLES 次调用的中位数，单次离群分拉不动结论
    - judge_model 可与生成模型分离（不同模型族评审，降低同偏好自我强化）
    - keyword_floor 让确定性信号拥有否决权，不完全信赖 LLM 主观分
    - case_deltas 逐用例对比基线，直接指出「哪条用例变差了」，
      供 AI 定位问题而非只看总分

计分方式（透明、可复算）:
    单用例 = 评审样本中位数(0-10)；若配置 expect_keywords，按
    0.6*评审分 + 0.4*关键词命中率*10 混合（关键词是可确定性验证的硬要求）。
    总分 = Σ(单例分 * weight) / Σweight * 10 → 0-100。

纪律: 所有 LLM 调用走 call_llm 统一网关；评测失败落日志与 runs.error，不静默吞错。
"""
import json
import logging
import statistics
from datetime import datetime
from typing import Any, Dict, List, Optional

import aiosqlite

import app.core.database as _database
from app.services import prompt_versioning
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


async def _default_standalone_db(name: str = "app") -> aiosqlite.Connection:
    """默认连接源（晚绑定，理由见 prompt_versioning._default_standalone_db）"""
    return await _database.get_standalone_db(name)


# 模块级名字：保留 `prompt_evaluation.get_standalone_db` 这个 patch 点
get_standalone_db = _default_standalone_db

# 默认门禁参数
DEFAULT_TOLERANCE = 2.0      # 回归容忍：允许候选比基线低 ≤ 2 分（吸收跨次漂移）
DEFAULT_MIN_SCORE = 70.0     # 绝对发布阈值：低于 70 的 Prompt 视为平庸，不可发布
DEFAULT_KEYWORD_FLOOR = 0.6  # 关键词地板：有关键词的用例加权命中率下限（确定性否决权）
DEFAULT_MAX_CASES = 20       # 单次评测用例上限（控制 token 成本）
JUDGE_SAMPLES = 3            # 评审采样次数，取中位数（压单次离群分）
JUDGE_TEMPERATURE = 0.2
OUTPUT_MAX_TOKENS = 1024

_JUDGE_SYSTEM_DEFAULT = (
"你是严格的 Prompt 效果评测员。你会看到：System Prompt、任务输入、模型输出、"
    "以及评分标准(rubric)。请只输出 JSON，不要任何其他文字，格式：\n"
    '{"score": <0-10 的数字>, "reasons": "<简要理由>", '
    '"checks": [{"name": "<检查项>", "pass": <true|false>}]}\n'
    "评分维度：任务完成度、指令遵循、输出质量与结构、是否符合 rubric。"
    "从严打分：明显缺陷扣分，不要给友情分。"
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS eval_cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    input_vars TEXT NOT NULL DEFAULT '{}',
    context TEXT NOT NULL DEFAULT '',
    rubric TEXT NOT NULL DEFAULT '',
    expect_keywords TEXT NOT NULL DEFAULT '[]',
    weight REAL NOT NULL DEFAULT 1.0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS eval_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    baseline_version INTEGER,
    case_results TEXT NOT NULL DEFAULT '[]',
    score REAL,
    baseline_score REAL,
    delta REAL,
    passed INTEGER,
    gate_detail TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_eval_cases_pid ON eval_cases(prompt_id);
CREATE INDEX IF NOT EXISTS idx_eval_runs_pid ON eval_runs(prompt_id);
"""

# LLM 会在 call_llm 里做公理锁注入，评测不需要创作域增强，跳过自动注入
_LLM_KWARGS: Dict[str, Any] = {"temperature": JUDGE_TEMPERATURE, "max_tokens": OUTPUT_MAX_TOKENS}


# ============================================================
# 基础设施
# ============================================================

def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


async def _connect() -> aiosqlite.Connection:
    db = await get_standalone_db("app")
    db.row_factory = aiosqlite.Row
    try:
        for stmt in _SCHEMA.strip().split(";"):
            if stmt.strip():
                await db.execute(stmt)
    except Exception as e:
        logger.error(f"[PromptEval] 建表失败: {e}")
        raise
    return db


def _parse_json_block(text: str) -> Dict[str, Any]:
    """从 LLM 输出中提取 JSON（容忍代码围栏 / 前后杂文）"""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t.startswith("json"):
            t = t[4:]
        t = t.strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        start, end = t.find("{"), t.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(t[start:end + 1])
            except json.JSONDecodeError as e:
                logger.warning(f"[PromptEval] 评审 JSON 解析失败: {e}")
        raise ValueError(f"评审输出不是合法 JSON: {text[:200]}")


def _render_prompt(content: str, variables: Dict[str, Any]) -> str:
    """安全模板渲染：占位符缺失/多余花括号时保持原文（与 get_prompt 纪律一致）"""
    if not variables:
        return content
    try:
        return content.format(**variables)
    except (KeyError, IndexError, ValueError) as e:
        logger.warning(f"[PromptEval] 模板渲染回落原文（{e}）")
        return content


def _keyword_ratio(text: str, keywords: List[str]) -> float:
    if not keywords:
        return 1.0
    hits = sum(1 for k in keywords if k and k in text)
    return hits / len(keywords)


def compute_gate(
    score: float,
    baseline_score: Optional[float],
    case_results: List[Dict[str, Any]],
    *,
    min_score: float = DEFAULT_MIN_SCORE,
    tolerance: float = DEFAULT_TOLERANCE,
    keyword_floor: float = DEFAULT_KEYWORD_FLOOR,
) -> Dict[str, Any]:
    """三道门禁的纯函数计算（不碰库、不调 LLM）。

    run_evaluation 用它生成门禁结论；prompt_versioning 发布前也用它按
    **当前默认阈值**复算历史 run —— 否则跑评测时传个 min_score=0 就能把
    低分 run 洗成 passed=True 混过发布门禁。

    Returns: {"passed", "delta", "keyword_ratio", "parts"}
    """
    parts = [f"candidate={score}", f"min_score={min_score}"]
    passed = score >= min_score
    delta: Optional[float] = None
    if baseline_score is not None:
        delta = round(score - baseline_score, 2)
        parts += [f"baseline={baseline_score}", f"delta={delta:+}", f"tolerance={tolerance}"]
        if delta < -tolerance:
            passed = False
    else:
        parts.append("baseline=none(绝对阈值判定)")

    # 关键词地板：只统计真正配置了关键词的用例（无关键词用例恒为 1.0，不能拿来凑）
    kw_items = [
        r for r in (case_results or [])
        if not r.get("error") and r.get("keywords_configured")
    ]
    kw_ratio_agg: Optional[float] = None
    if kw_items:
        kw_weight = sum(float(r.get("weight", 1.0)) for r in kw_items)
        if kw_weight > 0:
            kw_ratio_agg = round(
                sum(r.get("keyword_ratio", 0.0) * float(r.get("weight", 1.0))
                    for r in kw_items) / kw_weight,
                3,
            )
            parts += [f"kw_ratio={kw_ratio_agg}", f"keyword_floor={keyword_floor}"]
            if kw_ratio_agg < keyword_floor:
                passed = False
    if kw_ratio_agg is None:
        parts.append("keyword_floor=n/a(用例未配置关键词)")

    return {
        "passed": passed,
        "delta": delta,
        "keyword_ratio": kw_ratio_agg,
        "parts": parts,
    }


# ============================================================
# 用例 CRUD
# ============================================================

async def add_case(
    prompt_id: str,
    name: str,
    *,
    description: str = "",
    input_vars: Optional[Dict[str, Any]] = None,
    context: str = "",
    rubric: str = "",
    expect_keywords: Optional[List[str]] = None,
    weight: float = 1.0,
) -> Dict[str, Any]:
    if not prompt_id or not name:
        raise ValueError("prompt_id 与 name 不能为空")
    db = await _connect()
    try:
        cur = await db.execute(
            "INSERT INTO eval_cases"
            " (prompt_id, name, description, input_vars, context, rubric,"
            "  expect_keywords, weight, enabled, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,1,?)",
            (
                prompt_id, name, description,
                json.dumps(input_vars or {}, ensure_ascii=False),
                context, rubric,
                json.dumps(expect_keywords or [], ensure_ascii=False),
                float(weight), _now(),
            ),
        )
        await db.commit()
        case_id = cur.lastrowid
        logger.info(f"[PromptEval] 新增用例 #{case_id} {prompt_id}/{name}")
        return {"success": True, "id": case_id}
    finally:
        await db.close()


async def list_cases(prompt_id: str = "", enabled_only: bool = True) -> List[Dict[str, Any]]:
    db = await _connect()
    try:
        sql, args = "SELECT * FROM eval_cases", []
        conds = []
        if prompt_id:
            conds.append("prompt_id = ?")
            args.append(prompt_id)
        if enabled_only:
            conds.append("enabled = 1")
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY prompt_id, id"
        cur = await db.execute(sql, args)
        rows = []
        for r in await cur.fetchall():
            item = dict(r)
            item["input_vars"] = json.loads(item["input_vars"] or "{}")
            item["expect_keywords"] = json.loads(item["expect_keywords"] or "[]")
            item["enabled"] = bool(item["enabled"])
            rows.append(item)
        return rows
    finally:
        await db.close()


async def set_case_enabled(case_id: int, enabled: bool) -> bool:
    db = await _connect()
    try:
        cur = await db.execute(
            "UPDATE eval_cases SET enabled = ? WHERE id = ?",
            (1 if enabled else 0, case_id),
        )
        await db.commit()
        if cur.rowcount == 0:
            raise ValueError(f"用例 #{case_id} 不存在")
        return True
    finally:
        await db.close()


async def ensure_seed_cases(
    prompt_id: str, seeds: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """零用例时播种种子评测用例（幂等：已有任何用例——含已禁用——则跳过）。

    接入纪律：绑定协议的 Prompt（如层 1 输出格式块绑 tool_call 协议）
    必须先有评测用例才允许接入线，否则发布门禁无据可依。
    已禁用的用例也算存在 —— 人工禁用视为明确意图，重启不复活。
    """
    existing = await list_cases(prompt_id, enabled_only=False)
    if existing:
        return {"prompt_id": prompt_id, "seeded": 0, "existing": len(existing)}
    seeded = 0
    for seed in seeds:
        await add_case(prompt_id, **seed)
        seeded += 1
    logger.info(f"[PromptEval] 播种 {prompt_id} 种子评测用例 {seeded} 条")
    return {"prompt_id": prompt_id, "seeded": seeded, "existing": 0}


# ============================================================
# 评测执行
# ============================================================

async def run_evaluation(
    prompt_id: str,
    version: int,
    actor: str = "user",
    baseline_version: Optional[int] = None,
    model: str = "",
    tolerance: float = DEFAULT_TOLERANCE,
    min_score: float = DEFAULT_MIN_SCORE,
    keyword_floor: float = DEFAULT_KEYWORD_FLOOR,
    judge_model: str = "",
    judge_samples: int = JUDGE_SAMPLES,
) -> Dict[str, Any]:
    """对指定版本跑全部启用用例，算加权分并回填 eval_score + 记录回归门禁。

    judge_model 可与生成 model 分离（不同模型族评审，降低同偏好自我强化）；
    评审取 judge_samples 次中位数；keyword_floor 给确定性关键词命中率否决权。
    """
    entry = await prompt_versioning.get_prompt_entry(prompt_id)
    if entry is None:
        raise ValueError(f"Prompt '{prompt_id}' 未注册")
    target = await prompt_versioning.get_version(prompt_id, version)
    if target is None:
        raise ValueError(f"{prompt_id} v{version} 不存在")

    cases = await list_cases(prompt_id, enabled_only=True)
    if not cases:
        raise ValueError(f"{prompt_id} 没有启用的评测用例，先创建 eval case")
    if len(cases) > DEFAULT_MAX_CASES:
        logger.warning(
            f"[PromptEval] {prompt_id} 用例 {len(cases)} 条，超过上限 {DEFAULT_MAX_CASES}，截断"
        )
        cases = cases[:DEFAULT_MAX_CASES]

    llm_kwargs = dict(_LLM_KWARGS)
    if model:
        llm_kwargs["model"] = model
    # 评审模型与生成模型分离（不同模型族评审，降低同偏好自我强化）
    judge_kwargs = dict(_LLM_KWARGS)
    judge_model_name = judge_model or model
    if judge_model_name:
        judge_kwargs["model"] = judge_model_name
    judge_samples = max(1, int(judge_samples))

    # ---- 逐用例生成 + 评审 ----
    case_results: List[Dict[str, Any]] = []
    total_weight = 0.0
    weighted_sum = 0.0
    for case in cases:
        weight = float(case.get("weight") or 1.0)
        try:
            output = await _generate_with(case, target["content"], llm_kwargs)
            judged = await _judge_with(
                case, target["content"], output, judge_kwargs, samples=judge_samples
            )
            weighted_sum += judged["final_score"] * weight
            total_weight += weight
            case_results.append({
                "case_id": case["id"],
                "name": case["name"],
                "weight": weight,
                **judged,
                "output_excerpt": (output or "")[:500],
                "error": "",
            })
        except Exception as e:
            logger.error(f"[PromptEval] 用例 {case['name']} 评测失败: {e}")
            case_results.append({
                "case_id": case["id"],
                "name": case["name"],
                "weight": weight,
                "judge_score": 0.0,
                "judge_scores": [],
                "keyword_ratio": 0.0,
                "final_score": 0.0,
                "reasons": "",
                "checks": [],
                "output_excerpt": "",
                "error": str(e)[:300],
            })
            # 失败用例也计入权重，避免「删掉失败用例刷分」
            total_weight += weight

    if total_weight <= 0:
        raise ValueError("评测权重和为 0，无法计分")
    score = round(weighted_sum / total_weight * 10, 2)

    # ---- 基线（含逐用例结果，供 case_deltas 定位「哪条变差了」）----
    baseline_score: Optional[float] = None
    baseline_cases: Dict[int, Dict[str, Any]] = {}
    if baseline_version is not None and baseline_version != version:
        base_ver = await prompt_versioning.get_version(prompt_id, baseline_version)
        if base_ver is None:
            raise ValueError(f"基线 v{baseline_version} 不存在")
        baseline_score = base_ver["eval_score"]
        if baseline_score is None:
            logger.info(
                f"[PromptEval] 基线 v{baseline_version} 无历史评分，先补跑基线评测"
            )
            base_run = await run_evaluation(
                prompt_id, baseline_version, actor=actor, model=model,
                tolerance=tolerance, min_score=min_score, keyword_floor=keyword_floor,
                judge_model=judge_model, judge_samples=judge_samples,
            )
            baseline_score = base_run.get("score")
            baseline_cases = {c["case_id"]: c for c in base_run.get("cases", [])}
        else:
            # 已有评分：取该版本最近一次完成的评测 run 还原逐用例结果
            baseline_cases = await _load_latest_run_cases(prompt_id, baseline_version)

    # 逐用例 delta：直接指出哪条用例相对基线变差（AI 定位问题用，不只看总分）
    case_deltas: List[Dict[str, Any]] = []
    if baseline_cases:
        for r in case_results:
            b = baseline_cases.get(r["case_id"])
            if b is None:
                continue
            d = round(r["final_score"] - b.get("final_score", 0.0), 2)
            case_deltas.append({
                "case_id": r["case_id"], "name": r["name"],
                "baseline": b.get("final_score", 0.0),
                "candidate": r["final_score"], "delta": d,
                "regressed": d < 0,
            })

    # ---- 门禁（三道：绝对阈值 + 回归容忍 + 关键词地板，纯函数 compute_gate）----
    gate = compute_gate(
        score, baseline_score, case_results,
        min_score=min_score, tolerance=tolerance, keyword_floor=keyword_floor,
    )
    passed = gate["passed"]
    delta = gate["delta"]
    gate_parts = gate["parts"]
    n_regressed = sum(1 for d in case_deltas if d["regressed"])
    if case_deltas:
        gate_parts.append(f"case_regressed={n_regressed}/{len(case_deltas)}")
    gate_parts.append(f"judge={judge_model_name or 'default'}x{judge_samples}")
    gate_detail = " | ".join(gate_parts) + f" → {'PASS' if passed else 'FAIL'}"

    # ---- 落库 ----
    db = await _connect()
    try:
        cur = await db.execute(
            "INSERT INTO eval_runs"
            " (prompt_id, version, baseline_version, case_results, score, baseline_score,"
            "  delta, passed, gate_detail, model, actor, status, error, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                prompt_id, version, baseline_version,
                json.dumps(case_results, ensure_ascii=False),
                score, baseline_score, delta, 1 if passed else 0,
                gate_detail, model or "", actor, "completed", "", _now(),
            ),
        )
        await db.commit()
        run_id = cur.lastrowid
    finally:
        await db.close()

    await prompt_versioning.record_eval_result(prompt_id, version, score, run_id)
    logger.info(f"[PromptEval] {prompt_id} v{version} 评测完成 score={score} {gate_detail}")
    return {
        "success": True,
        "run_id": run_id,
        "prompt_id": prompt_id,
        "version": version,
        "baseline_version": baseline_version,
        "score": score,
        "baseline_score": baseline_score,
        "delta": delta,
        "passed": passed,
        "gate_detail": gate_detail,
        "keyword_ratio": gate["keyword_ratio"],
        "cases": case_results,
        "case_deltas": case_deltas,
    }


async def _generate_with(
    case: Dict[str, Any], content: str, llm_kwargs: Dict[str, Any]
) -> str:
    from app.core.llm_helper import call_llm

    variables = case.get("input_vars") or {}
    system = _render_prompt(content, variables)
    user_parts = []
    if case.get("context"):
        user_parts.append(case["context"])
    if variables:
        user_parts.append("输入参数: " + json.dumps(variables, ensure_ascii=False))
    if not user_parts:
        user_parts.append("请按 System Prompt 的要求完成任务。")
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(user_parts)},
    ]
    return await call_llm(messages, **llm_kwargs)


async def _judge_with(
    case: Dict[str, Any], content: str, output: str, llm_kwargs: Dict[str, Any],
    samples: int = JUDGE_SAMPLES,
) -> Dict[str, Any]:
    """评审单条产出：取 samples 次调用的中位数（压单次离群分），关键词做确定性混合。"""
    from app.core.llm_helper import call_llm

    keywords = case.get("expect_keywords") or []
    payload = {
        "system_prompt": content[:4000],
        "task_input": {
            "context": (case.get("context") or "")[:2000],
            "input_vars": case.get("input_vars") or {},
        },
        "model_output": output[:4000],
        "rubric": case.get("rubric") or "任务完成度、指令遵循、输出质量",
        "required_keywords": keywords,
    }
    messages = [
        {"role": "system", "content": get_prompt("judge", _JUDGE_SYSTEM_DEFAULT)},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]

    scores: List[float] = []
    reasons = ""
    checks: List[Any] = []
    for i in range(max(1, samples)):
        try:
            raw = await call_llm(messages, **llm_kwargs)
            data = _parse_json_block(raw)
            scores.append(max(0.0, min(10.0, float(data.get("score", 0)))))
            # 保留最后一次成功评审的理由（中位数取分不取理由，避免拼接膨胀）
            reasons = str(data.get("reasons", ""))[:500]
            checks = data.get("checks", [])
        except Exception as e:
            # 单次评审失败不整例作废：还有其他样本可取中位数；全失败才记 0 分
            logger.warning(f"[PromptEval] 第 {i + 1}/{samples} 次评审失败: {e}")

    if scores:
        judge_score = float(statistics.median(scores))
        if len(scores) < samples:
            reasons = (reasons + f"（{samples - len(scores)} 次评审失败，按成功样本取中位数）")[:500]
    else:
        # 全部评审失败：有关键词就退化为确定性校验，否则记 0 分并如实上报
        logger.error(f"[PromptEval] {samples} 次评审全部失败")
        judge_score = 0.0
        reasons = f"评审调用失败（{samples}/{samples} 次）"

    kw_ratio = _keyword_ratio(output, keywords)
    if keywords:
        final = 0.6 * judge_score + 0.4 * kw_ratio * 10
    else:
        final = judge_score
    return {
        "judge_score": round(judge_score, 2),
        "judge_scores": [round(s, 2) for s in scores],
        "keyword_ratio": round(kw_ratio, 3),
        "keywords_configured": bool(keywords),
        "final_score": round(final, 2),
        "reasons": reasons,
        "checks": checks,
    }


async def compare_versions(
    prompt_id: str,
    base_version: int,
    target_version: int,
    actor: str = "user",
    model: str = "",
    tolerance: float = DEFAULT_TOLERANCE,
    min_score: float = DEFAULT_MIN_SCORE,
    keyword_floor: float = DEFAULT_KEYWORD_FLOOR,
    judge_model: str = "",
    judge_samples: int = JUDGE_SAMPLES,
) -> Dict[str, Any]:
    """同一用例集上基线 vs 候选，输出 delta、逐用例 case_deltas 与回归结论。"""
    if base_version == target_version:
        raise ValueError("基线与候选版本不能相同")
    return await run_evaluation(
        prompt_id, target_version, actor=actor, baseline_version=base_version,
        model=model, tolerance=tolerance, min_score=min_score,
        keyword_floor=keyword_floor, judge_model=judge_model, judge_samples=judge_samples,
    )


async def _load_latest_run_cases(
    prompt_id: str, version: int
) -> Dict[int, Dict[str, Any]]:
    """取某版本最近一次完成评测的逐用例结果（case_id → 结果），供 case_deltas 对比。

    查不到（该版本评分来自别处 / run 已清理）时返回空 dict，case_deltas 随之为空，
    不影响总分门禁——这是增强信号，不是硬依赖。
    """
    try:
        db = await _connect()
        try:
            cur = await db.execute(
                "SELECT case_results FROM eval_runs"
                " WHERE prompt_id = ? AND version = ? AND status = 'completed'"
                " ORDER BY id DESC LIMIT 1",
                (prompt_id, version),
            )
            row = await cur.fetchone()
            if row is None:
                return {}
            items = json.loads(row["case_results"] or "[]")
            return {c["case_id"]: c for c in items if isinstance(c, dict) and "case_id" in c}
        finally:
            await db.close()
    except Exception as e:
        # 基线逐用例结果是增强信号：拿不到就退化为只比总分，不阻断评测
        logger.warning(f"[PromptEval] 加载基线 v{version} 逐用例结果失败: {e}")
        return {}


async def list_runs(prompt_id: str = "", limit: int = 50) -> List[Dict[str, Any]]:
    db = await _connect()
    try:
        if prompt_id:
            cur = await db.execute(
                "SELECT * FROM eval_runs WHERE prompt_id = ? ORDER BY id DESC LIMIT ?",
                (prompt_id, limit),
            )
        else:
            cur = await db.execute(
                "SELECT * FROM eval_runs ORDER BY id DESC LIMIT ?", (limit,)
            )
        rows = []
        for r in await cur.fetchall():
            item = dict(r)
            try:
                item["case_results"] = json.loads(item["case_results"] or "[]")
            except json.JSONDecodeError as e:
                logger.warning(f"[PromptEval] runs.case_results 解析失败 id={item['id']}: {e}")
                item["case_results"] = []
            item["passed"] = bool(item["passed"])
            rows.append(item)
        return rows
    finally:
        await db.close()


async def get_run(run_id: int) -> Optional[Dict[str, Any]]:
    runs = await list_runs(limit=1000)
    for r in runs:
        if r["id"] == run_id:
            return r
    return None


__all__ = [
    "DEFAULT_TOLERANCE", "DEFAULT_MIN_SCORE", "DEFAULT_KEYWORD_FLOOR", "JUDGE_SAMPLES",
    "add_case", "list_cases", "set_case_enabled",
    "run_evaluation", "compare_versions", "list_runs", "get_run",
]

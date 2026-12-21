"""
Guard 注册中心 - 统一管理所有 Guard 的注册、调度和结果汇总
合并了原 guard_registry_ext.py 中的 ProseForge 守卫
"""

from typing import Dict, Any, List, Callable


# ========== 基础守卫导入 ==========

from .anti_ai_guard import run_anti_ai_check
from .hallucination_guard import run_hallucination_check
from .padding_guard import run_padding_check
from .consequence_lexicon import get_consequence_score
from .meme_overuse_guard import run_meme_overuse_check
from .conflict_delta_guard import run_conflict_delta_check
from .micro_aesthetic_guard import run_micro_aesthetic_check


# ========== Guard 注册表 ==========

GUARD_REGISTRY: Dict[str, Dict[str, Any]] = {
    "anti_ai": {
        "name": "反AI腔检测",
        "description": "检测AI生成文本中的典型模式",
        "runner": run_anti_ai_check,
        "level": 1,  # 1=基础检查, 2=标准检查, 3=严格检查
        "category": "language",
    },
    "hallucination": {
        "name": "幻觉拦截",
        "description": "检测人物状态突变、关系突变、新设定未授权等幻觉问题",
        "runner": run_hallucination_check,
        "level": 1,
        "category": "logic",
    },
    "padding": {
        "name": "水文检测",
        "description": "检测水文、凑字、重复解释等问题",
        "runner": run_padding_check,
        "level": 1,
        "category": "quality",
    },
    "meme_overuse": {
        "name": "梗过度检测",
        "description": "检测梗密度过高和连续无梗章节问题",
        "runner": run_meme_overuse_check,
        "level": 1,
        "category": "quality",
    },
    # 创作方法论引擎 P1：矛盾推进预检（0 token 启发式；语义级判定走矛盾分析器）
    "conflict_delta": {
        "name": "矛盾推进检测",
        "description": "检测本章结束后矛盾状态是否变化（力量/关系/认知/信息差/矛盾形态五维），空转章节报警",
        "runner": run_conflict_delta_check,
        "level": 2,
        "category": "structure",
    },
    # 微观文字美学审读矩阵：对白声音同质化、句式同模、段首连环撞车
    "micro_aesthetic": {
        "name": "微观文字美学审读",
        "description": "检测对白千人一面同质化、连续段落句式同模排比、段首高频套话起笔",
        "runner": run_micro_aesthetic_check,
        "level": 2,
        "category": "aesthetic",
    },
}

# Guard 运行模式
GUARD_MODES = {
    "draft": {
        "name": "初稿检查",
        "description": "快速检查，只运行基础Guard",
        "guards": ["anti_ai", "hallucination", "padding", "meme_overuse"],
    },
    "standard": {
        "name": "标准检查",
        "description": "日常标准检查",
        "guards": ["anti_ai", "hallucination", "padding", "meme_overuse", "micro_aesthetic"],
    },
    "submission": {
        "name": "发布检查",
        "description": "发布前全面检查",
        "guards": ["anti_ai", "hallucination", "padding", "meme_overuse", "conflict_delta", "micro_aesthetic"],
    },
}


# ========== ProseForge 守卫适配器 ==========
# PF guards have different signatures; adapters bridge them to the registry format.

def _adapt_continuity(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    """Adapter: registry calls (text, chapter_no), ProseForge calls (chapter_no, content, prev_tail, prev_brief)."""
    from app.services.proseforge.guards.continuity_evidence_guard import run_continuity_evidence_check
    prev_tail = kwargs.get("prev_tail", "")
    prev_brief = kwargs.get("prev_brief") or kwargs.get("previous_chapter_summary")
    raw = run_continuity_evidence_check(chapter_no, text, prev_tail=prev_tail, prev_brief=prev_brief)
    status = raw.get("status", "PASS").lower()
    if status in ("fail", "blocked"):
        status = "fail"
    elif status in ("warning", "warn"):
        status = "warning"
    else:
        status = "pass"
    return {
        "guard": "continuity_evidence", "status": status,
        "score": int(raw.get("continuity_evidence_score", 1.0) * 100),
        "max_score": 100, "findings": [], "metrics": raw,
        "summary": f"连续性得分: {raw.get('continuity_evidence_score', 1.0)}",
    }


def _adapt_canon(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    from app.services.proseforge.guards.canon_evidence_guard import run_canon_evidence_check
    task_card = kwargs.get("task_card")
    prev_tail = kwargs.get("prev_tail", "")
    prev_brief = kwargs.get("prev_brief")
    known_facts = kwargs.get("known_facts")
    worldbuilding = kwargs.get("worldbuilding")
    raw, claims = run_canon_evidence_check(
        text, chapter_no, task_card=task_card, prev_tail=prev_tail,
        prev_brief=prev_brief, known_facts=known_facts, worldbuilding=worldbuilding)
    status = raw.get("status", "PASS")
    if isinstance(status, str):
        status = status.lower()
        if status in ("fail", "blocked"):
            status = "fail"
        elif status in ("warning", "warn"):
            status = "warning"
        else:
            status = "pass"
    coverage = raw.get("evidence_coverage", 1.0)
    return {
        "guard": "canon_evidence", "status": status,
        "score": int(coverage * 100), "max_score": 100,
        "findings": raw.get("flags", []), "metrics": raw,
        "summary": f"设定一致性覆盖: {coverage:.2%}",
    }


def _adapt_hallucination(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    from app.services.proseforge.guards.hallucination_guard import run_hallucination_check
    task_card = kwargs.get("task_card")
    prev_tail = kwargs.get("prev_tail", "")
    prev_brief = kwargs.get("prev_brief")
    known_facts = kwargs.get("known_facts")
    plot_threads = kwargs.get("plot_threads")
    reader_promises = kwargs.get("reader_promises")
    known_states = kwargs.get("known_states")
    known_relations = kwargs.get("known_relations")
    known_worldbuilding = kwargs.get("known_worldbuilding")
    raw = run_hallucination_check(
        text, chapter_no, task_card=task_card, prev_tail=prev_tail,
        prev_brief=prev_brief, known_facts=known_facts, plot_threads=plot_threads,
        reader_promises=reader_promises, known_states=known_states,
        known_relations=known_relations, known_worldbuilding=known_worldbuilding)
    status = raw.get("status", "PASS")
    if isinstance(status, str):
        status = status.lower()
        if status in ("fail", "blocked"):
            status = "fail"
        elif status in ("warning", "warn"):
            status = "warning"
        else:
            status = "pass"
    coverage = raw.get("evidence_coverage", 1.0)
    return {
        "guard": "hallucination", "status": status,
        "score": int(coverage * 100), "max_score": 100,
        "findings": raw.get("flags", []), "metrics": raw,
        "summary": f"幻觉检测覆盖: {coverage:.2%}",
    }


def _adapt_scene_delta(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    from app.services.proseforge.guards.scene_delta_guard import run_scene_delta_check
    chapter_type = kwargs.get("chapter_type", "normal")
    padding_score = kwargs.get("padding_score", 0)
    raw = run_scene_delta_check(text, chapter_type=chapter_type, padding_score=padding_score)
    passed = raw.get("overall_passed", True)
    delta_count = raw.get("effective_scene_delta_count", 0)
    return {
        "guard": "scene_delta", "status": "pass" if passed else "warning",
        "score": min(100, delta_count * 25), "max_score": 100,
        "findings": raw.get("flags", []), "metrics": raw,
        "summary": f"有效场景变化: {delta_count}",
    }


def _adapt_scene_grounding(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    from app.services.proseforge.guards.scene_grounding_guard import run_scene_grounding_check
    raw = run_scene_grounding_check(text, chapter_no)
    return {
        "guard": "scene_grounding",
        "status": raw.get("status", "pass").lower() if isinstance(raw.get("status"), str) else "pass",
        "score": raw.get("score", 100), "max_score": 100,
        "findings": raw.get("flags", []), "metrics": raw,
        "summary": f"场景落地感: {raw.get('score', 100)}",
    }


def _adapt_narrative_rhythm(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    from app.services.proseforge.guards.narrative_rhythm_guard import run_narrative_rhythm_check
    chapter_type = kwargs.get("chapter_type", "normal")
    raw = run_narrative_rhythm_check(text, chapter_no, chapter_type=chapter_type)
    return {
        "guard": "narrative_rhythm",
        "status": raw.get("status", "pass").lower() if isinstance(raw.get("status"), str) else "pass",
        "score": raw.get("score", 100), "max_score": 100,
        "findings": raw.get("flags", []), "metrics": raw,
        "summary": f"叙事节奏: {raw.get('score', 100)}",
    }


def _adapt_dialogue_quality(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    from app.services.proseforge.guards.dialogue_quality_guard import run_dialogue_quality_check
    extra_context = kwargs.get("extra_context") or kwargs.get("voice_context")
    raw = run_dialogue_quality_check(text, chapter_no, extra_context=extra_context)
    return {
        "guard": "dialogue_quality",
        "status": raw.get("status", "pass").lower() if isinstance(raw.get("status"), str) else "pass",
        "score": raw.get("score", 100), "max_score": 100,
        "findings": raw.get("flags", []), "metrics": raw,
        "summary": f"对话质量: {raw.get('score', 100)}",
    }


def _adapt_prose_authenticity(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    from app.services.proseforge.guards.prose_authenticity_guard import run_prose_authenticity_check
    extra_context = kwargs.get("extra_context")
    raw = run_prose_authenticity_check(text, chapter_no, extra_context=extra_context)
    return {
        "guard": "prose_authenticity",
        "status": raw.get("status", "pass").lower() if isinstance(raw.get("status"), str) else "pass",
        "score": raw.get("score", 100), "max_score": 100,
        "findings": raw.get("flags", []), "metrics": raw,
        "summary": f"散文真实性: {raw.get('score', 100)}",
    }


def _adapt_reader_engagement(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    from app.services.proseforge.guards.reader_engagement_guard import run_reader_engagement_check
    extra_context = kwargs.get("extra_context") or kwargs.get("previous_chapter_summary")
    raw = run_reader_engagement_check(text, chapter_no, extra_context=extra_context)
    return {
        "guard": "reader_engagement",
        "status": raw.get("status", "pass").lower() if isinstance(raw.get("status"), str) else "pass",
        "score": raw.get("score", 100), "max_score": 100,
        "findings": raw.get("flags", []), "metrics": raw,
        "summary": f"读者卷入度: {raw.get('score', 100)}",
    }


def _adapt_compliance(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    from app.services.proseforge.guards.compliance_selfcheck_guard import run_compliance_selfcheck
    raw = run_compliance_selfcheck(text, chapter_no)
    status = raw.get("status", "PASS")
    if isinstance(status, str):
        status = status.lower()
        if status in ("block", "blocked", "fail"):
            status = "fail"
        elif status in ("warning", "warn"):
            status = "warning"
        else:
            status = "pass"
    return {
        "guard": "compliance_selfcheck", "status": status,
        "score": raw.get("score", 100), "max_score": 100,
        "findings": raw.get("flags", []), "metrics": raw,
        "summary": f"合规自检: {status}",
    }


def _adapt_source_overlap(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
    """仿写查重：稿子 vs 对标原文的连续相同字数 + 专名重合。

    需要调用方给 targets=[{book, text, nouns}]；没有对标正文就没有结论，
    runner 自己会把这类书标成 unchecked 并降级为 warning，不返回 pass。
    """
    from app.services.source_overlap import check_draft
    targets = kwargs.get("overlap_targets") or []
    raw = check_draft(
        text,
        sources=targets,
        min_run=int(kwargs.get("min_run", 12)),
        risk_run=int(kwargs.get("risk_run", 30)),
    )
    return {
        "guard": "source_overlap", "status": raw["status"],
        "score": raw["score"], "max_score": 100,
        "findings": raw["findings"], "metrics": raw["metrics"],
        "summary": raw["summary"],
    }


# ========== Human Texture Guards ==========
# 只登记"有实现、且判据能用本地语料复算"的守卫。2026-09-24 之前这里挂着 10 个名字，
# 其中 8 个的模块文件不存在，而工厂函数把 ImportError 吞掉后返回 pass/100 —— 假绿。
# 被摘掉的（注水密度/冲突压力/生活质感/段落节奏/口吻多样性/情节节奏控制）不是"不重要"，
# 是**没有可靠基线就不做**：宁可界面上少一格，也不要一个永远显示"已通过"的检测器。
HUMAN_TEXTURE_GUARDS = {
    "cliche_sentence": ("陈词滥调检测", "设定腔套话密度（阈值＝真人正文 p99 的 4.5 倍以上）"),
    "emotion_summary": ("情感摘要检测", "纯结论句占比：无场景、无动作、无对白的抽象句"),
    "character_psychology": ("角色心理检测", "检查角色心理状态是否合理"),
    "prompt_specificity": ("具体度检测", "抽象词密度：报出是真人正文 p99 的几倍"),
}

TEXTURE_GUARD_MODULES = {
    "cliche_sentence": ("app.services.guards.human_texture_quality", "run_cliche_sentence_check"),
    "emotion_summary": ("app.services.guards.human_texture_quality", "run_emotion_summary_check"),
    "prompt_specificity": ("app.services.guards.human_texture_quality", "run_prompt_specificity_check"),
    "character_psychology": ("app.services.proseforge.guards.human_texture.character_psychology_guard", "run_character_psychology_check"),
}


def _make_texture_guard(name: str, display_name: str, desc: str):
    """Factory for human texture guards — tries real impl, falls back to stub."""
    module_path, func_name = TEXTURE_GUARD_MODULES.get(name, ("", ""))

    def _not_run(reason: str) -> Dict[str, Any]:
        # 绝不能报"通过"：分数 100 + 无 findings 与"真检测过且干净"长得一模一样，是假绿。
        return {
            "guard": f"texture_{name}", "status": "warning",
            "score": 0, "max_score": 100,
            "findings": [{
                "level": "warning",
                "category": f"texture_{name}_not_run",
                "message": f"{display_name}未执行（{reason}）——未检测不等于通过",
            }],
            "metrics": {"implemented": False},
            "summary": f"{display_name}：未执行",
        }

    def _guard(text: str, chapter_no: int = 1, **kwargs) -> Dict[str, Any]:
        if not module_path:
            return _not_run("实现未登记")
        try:
            import importlib
            mod = importlib.import_module(module_path)
            fn = getattr(mod, func_name)
            raw = fn(text, chapter_no)
            if isinstance(raw, tuple):
                raw = raw[0]
            status = raw.get("status", "PASS")
            if isinstance(status, str):
                status = status.lower()
                if status in ("fail", "blocked"):
                    status = "fail"
                elif status in ("warning", "warn"):
                    status = "warning"
                else:
                    status = "pass"
            return {
                "guard": f"texture_{name}", "status": status,
                "score": raw.get("score", 100), "max_score": 100,
                "findings": raw.get("flags", raw.get("findings", [])),
                "metrics": raw, "summary": f"{display_name}: {status}",
            }
        except (ImportError, AttributeError) as e:
            return _not_run(f"实现缺失 {e.__class__.__name__}")
    _guard.__name__ = f"run_texture_{name}_check"
    _guard.__doc__ = desc
    return _guard


# ========== ProseForge Guard Registration (module-level) ==========

# L1 Safety — REAL implementations
GUARD_REGISTRY["continuity_evidence"] = {
    "name": "连续性证据检测",
    "description": "检查章节间情节连贯性、伏笔衔接、上下文真空",
    "runner": _adapt_continuity,
    "level": 1, "category": "structure",
}
GUARD_REGISTRY["canon_evidence"] = {
    "name": "设定一致性检测",
    "description": "检查世界观、角色设定、时间线的前后矛盾",
    "runner": _adapt_canon,
    "level": 1, "category": "structure",
}
# PF hallucination guard overwrites the basic one (more comprehensive)
GUARD_REGISTRY["hallucination"] = {
    "name": "幻觉拦截",
    "description": "检测人物状态突变、关系突变、新设定未授权等幻觉问题",
    "runner": _adapt_hallucination,
    "level": 1, "category": "logic",
}
GUARD_REGISTRY["scene_delta"] = {
    "name": "场景推进检测",
    "description": "检查章节是否有实质性场景变化",
    "runner": _adapt_scene_delta,
    "level": 1, "category": "structure",
}

# L2 Quality — REAL implementations
GUARD_REGISTRY["scene_grounding"] = {
    "name": "场景落地感",
    "description": "检查场景物理锚点、感官细节、因果关系",
    "runner": _adapt_scene_grounding,
    "level": 2, "category": "quality",
}
GUARD_REGISTRY["narrative_rhythm"] = {
    "name": "叙事节奏",
    "description": "检查风格变化、节奏变化、注水、标点",
    "runner": _adapt_narrative_rhythm,
    "level": 2, "category": "quality",
}
GUARD_REGISTRY["dialogue_quality"] = {
    "name": "对话质量",
    "description": "检查对话节奏、结构、角色口吻",
    "runner": _adapt_dialogue_quality,
    "level": 2, "category": "quality",
}
GUARD_REGISTRY["prose_authenticity"] = {
    "name": "散文真实性",
    "description": "检查反AI、展示不告知、困惑度质量",
    "runner": _adapt_prose_authenticity,
    "level": 2, "category": "quality",
}
GUARD_REGISTRY["reader_engagement"] = {
    "name": "读者卷入度",
    "description": "检查开篇钩子、读者拉力、情感冲击",
    "runner": _adapt_reader_engagement,
    "level": 2, "category": "quality",
}

# L3 Compliance — REAL implementation
GUARD_REGISTRY["compliance_selfcheck"] = {
    "name": "合规自检",
    "description": "内容合规性检查",
    "runner": _adapt_compliance,
    "level": 3, "category": "compliance",
}
# 仿写查重：不进任何默认模式——它必须有对标原文，缺原文时只能判「未检测」
GUARD_REGISTRY["source_overlap"] = {
    "name": "仿写查重",
    "description": "对标原文比对：最长连续相同字数 + 专名重合（需传入对标来源）",
    "runner": _adapt_source_overlap,
    "level": 3, "category": "compliance",
}

# Human Texture guards — REAL implementations where available
for _name, (_display_name, _desc) in HUMAN_TEXTURE_GUARDS.items():
    _guard_fn = _make_texture_guard(_name, _display_name, _desc)
    GUARD_REGISTRY[f"texture_{_name}"] = {
        "name": _display_name,
        "description": _desc,
        "runner": _guard_fn,
        "level": 2, "category": "texture",
    }

# ProseForge guard modes
GUARD_MODES["pf_draft"] = {
    "name": "ProseForge 草稿检查",
    "description": "L1安全 + 节奏/拉力",
    "guards": [
        "continuity_evidence", "canon_evidence", "hallucination",
        "narrative_rhythm", "reader_engagement",
    ],
}
GUARD_MODES["pf_standard"] = {
    "name": "ProseForge 标准检查",
    "description": "L1 + 全部L2",
    "guards": [
        "continuity_evidence", "canon_evidence", "hallucination", "scene_delta",
        "scene_grounding", "narrative_rhythm", "dialogue_quality",
        "prose_authenticity", "reader_engagement",
    ],
}
GUARD_MODES["pf_submission"] = {
    "name": "ProseForge 投稿检查",
    "description": "全部10个守卫",
    "guards": [
        "continuity_evidence", "canon_evidence", "hallucination", "scene_delta",
        "scene_grounding", "narrative_rhythm", "dialogue_quality",
        "prose_authenticity", "reader_engagement", "compliance_selfcheck",
    ],
}
GUARD_MODES["pf_texture"] = {
    "name": "ProseForge 人物质感检查",
    "description": "人物质感子守卫",
    "guards": [f"texture_{_n}" for _n in HUMAN_TEXTURE_GUARDS],
}
GUARD_MODES["facts_only"] = {
    "name": "事实层门控",
    "description": "仅运行 L1 事实/证据守卫（连续性/正典/幻觉），用于对话与状态核对的后置防线",
    "guards": ["continuity_evidence", "canon_evidence", "hallucination"],
}


# ========== Runtime Functions ==========

def run_guard(
    guard_name: str,
    text: str,
    chapter_no: int = 1,
    **kwargs
) -> Dict[str, Any]:
    """
    运行单个 Guard
    """
    guard_config = GUARD_REGISTRY.get(guard_name)
    if not guard_config:
        return {
            "guard": guard_name,
            "status": "error",
            "message": f"Guard '{guard_name}' not found",
        }

    try:
        runner = guard_config["runner"]
        result = runner(text, chapter_no=chapter_no, **kwargs)
        return result
    except Exception as e:
        return {
            "guard": guard_name,
            "status": "error",
            "message": str(e),
        }


def run_guards(
    text: str,
    chapter_no: int = 1,
    mode: str = "standard",
    guard_names: List[str] = None,
    **kwargs
) -> Dict[str, Any]:
    """
    运行多个 Guard
    """
    if guard_names is None:
        mode_config = GUARD_MODES.get(mode, GUARD_MODES["standard"])
        guard_names = mode_config["guards"]

    results = []
    total_score = 0
    max_score = 0
    all_findings = []

    for guard_name in guard_names:
        result = run_guard(guard_name, text, chapter_no, **kwargs)
        results.append(result)

        if "score" in result:
            total_score += result["score"]
            max_score += result.get("max_score", 100)

        if "findings" in result:
            all_findings.extend(result["findings"])

    # 平均分只算真给了分的守卫并按各自满分归一；旧版除以守卫总数，
    # 没给分的守卫被当 0 分拉低总分，还出现 24 分却 PASS 的自相矛盾。
    scored = [r for r in results if isinstance(r.get("score"), (int, float))]
    avg_score = (
        sum(float(r["score"]) / float(r.get("max_score", 100) or 100) * 100 for r in scored) / len(scored)
        if scored else 0
    )

    statuses = [r.get("status", "pass") for r in results]
    finding_levels = [f.get("level") for f in all_findings]
    if "fail" in statuses or "error" in finding_levels or (scored and avg_score < 40):
        overall_status = "fail"
    elif "warning" in statuses or "warning" in finding_levels or (scored and avg_score < 70):
        overall_status = "warning"
    else:
        overall_status = "pass"

    all_findings.sort(key=lambda x: 0 if x.get("level") == "error" else 1 if x.get("level") == "warning" else 2)

    return {
        "status": overall_status,
        "mode": mode,
        "score": round(avg_score, 1),
        "max_score": 100,
        "total_score": total_score,
        "guards_run": len(results),
        "results": results,
        "findings": all_findings,
        "findings_count": {
            "error": len([f for f in all_findings if f.get("level") == "error"]),
            "warning": len([f for f in all_findings if f.get("level") == "warning"]),
            "info": len([f for f in all_findings if f.get("level") == "info"]),
        },
        "summary": f"本地规则体检: {overall_status.upper()}（{len(results)}项规则，参考分{avg_score:.1f}/100；只查机械项，不等于质量结论）",
    }


def list_guards() -> List[Dict[str, Any]]:
    """
    列出所有已注册的 Guard
    """
    return [
        {
            "name": name,
            "config": {
                "name": config.get("name", ""),
                "description": config.get("description", ""),
                "level": config.get("level", 1),
                "category": config.get("category", ""),
            },
        }
        for name, config in GUARD_REGISTRY.items()
    ]

"""
MemeLibrary V3 - 题型识别分析链（精准识别核心）

链路（禁止 截图→LLM总结→直接生成机制）：

  A. 事实重建      谁说了什么 / 谁回应谁 / 顺序 / 发生了什么 / 哪一句触发
  B. 信息状态重建  参与者知道什么 / 不知道什么 / 公共知识 / 读者预期知道什么
  C. 现象解释      提出一个或多个机制假设
  D. 证据验证      每个机制绑定具体 SourceNode，回答支持/反驳/去条件是否仍成立

产出：KnowledgeState(认知结构) + MechanismCategory(精准分类) + 假设 + 证据。

韦一敏效应为一级 Golden Case：
必须识别为"公共知识存在 + 角色知识缺失 + 读者拥有该知识 → 认知反差"，
严禁输出"普通语义歧义"。
"""

from __future__ import annotations

import re
import logging
from typing import Dict, List, Optional, Tuple

from app.services.meme3_entity import (
    SourceNode, FormationEdge, MemeFormationCluster, FormationType, RelationType,
    MechanismHypothesis, MechanismCategory, Evidence,
    KnowledgeState, KnowledgeEntry, KnowledgeActorType,
)

logger = logging.getLogger(__name__)


# ─── 公共文化对象识别辅助 ────────────────────────────────────────────────────
# 用于"读者预期知道什么"的判定：书名号/引号包裹的对象 + 常见大众作品名词。
_PUBLIC_OBJECT_TITLE_PATTERN = re.compile(r"《([^》]+)》|「([^」]+)」|“([^”]+)”")
# 常见大众文化名词（示例，可在分析时扩展）
_COMMON_PUBLIC_OBJECTS = {
    "你的名字", "哪吒", "陈情令", "甄嬛传", "西游记", "红楼梦", "哈利波特",
    "孤勇者", "青花瓷", "周杰伦", "b站", "小红书",
}


def _public_object_candidates(text: str) -> List[str]:
    """从文本中抽取可能的大众文化对象（书名号内 + 常见名词命中）。"""
    found: List[str] = []
    for m in _PUBLIC_OBJECT_TITLE_PATTERN.finditer(text or ""):
        obj = m.group(1) or m.group(2) or m.group(3)
        if obj:
            found.append(obj)
    for obj in _COMMON_PUBLIC_OBJECTS:
        if obj in (text or ""):
            found.append(obj)
    # 去重保序
    seen = set()
    out: List[str] = []
    for o in found:
        if o not in seen:
            seen.add(o)
            out.append(o)
    return out


# ─── 认知状态解析辅助 ───────────────────────────────────────────────────────


_SELF_REF_PATTERNS = [
    "我", "我叫", "我名字", "我没看", "我名字叫", "我姓",
]
_NAME_STOPWORDS = {"我的", "我是", "我不知道"}
# 把公共对象误当作人名/自己名的结构信号（韦一敏类误读）
_PERSON_NAME_CONTEXT = (
    "我叫", "我名字", "我姓", "我没名字", "我表哥叫", "我表哥名字",
    "我兄弟叫", "我朋友叫", "咱村叫", "我们村", "有人叫", "我妈叫", "他叫",
    "她叫", "我认识个叫", "有个叫", "我同学叫",
)


def _is_self_anchored(content: str) -> bool:
    """是否把某个对象当作指向自己/熟人的标识来回应（自我锚定误读）。"""
    content = content or ""
    if any(p in content for p in ("我名字", "我叫", "我姓", "我没名字")):
        return True
    # 将公共对象误认为人名/村名等私人指称
    return any(p in content for p in _PERSON_NAME_CONTEXT)


def _parse_utterance(node: SourceNode) -> Tuple[str, str, List[str]]:
    """
    把一条节点解析为 (actor, content, public_objects)。
    若节点无作者标识则用序号占位。
    """
    actor = node.user_anon_id or f"发言者{node.seq}"
    return actor, node.content or "", _public_object_candidates(node.content or "")


class KnowledgeStateAnalyzer:
    """
    信息状态重建 + 认知反差判定。

    对一次上传的节点序列做结构化推理，返回：
      - KnowledgeState：谁知道/谁不知道/公共知识/读者预期知道/不对称/依赖
      - 判定出的 MechanismCategory（精准，而非笼统）
    """

    def analyze(self, nodes: List[SourceNode]) -> Tuple[KnowledgeState, MechanismCategory]:
        ks = KnowledgeState()
        if not nodes:
            return ks, MechanismCategory.OTHER

        # 按 seq 排序保证原始顺序
        ordered = sorted(nodes, key=lambda n: n.seq)

        # A. 事实重建：抽取每条发言及其公共对象
        parsed = [_parse_utterance(n) for n in ordered]

        # 统计出现了哪些公共文化对象
        all_objects: Dict[str, List[int]] = {}   # object -> [seqs that mention it]
        for idx, (_, content, objs) in enumerate(parsed):
            for obj in objs:
                all_objects.setdefault(obj, []).append(idx)

        public_shared_list: List[Dict[str, object]] = []
        for obj, seqs in all_objects.items():
            public_shared_list.append({
                "object": obj,
                "mentioned_seqs": seqs,
                "nature": "public_cultural_reference",
            })
        ks.public_shared = public_shared_list

        # 逐发言建立认知条目，寻找"引用公共对象但按其自身状态误读"的主体
        self_misread_seqs: List[int] = []
        for idx, (actor, content, objs) in enumerate(parsed):
            entry = KnowledgeEntry(
                actor=actor,
                actor_type=KnowledgeActorType.CHARACTER,
                subject=content[:40] or "...",
                knows=False,
                note=f"seq{idx} 发言: {content[:50]}",
            )
            ks.entries.append(entry)

            # 自我锚定误读 = 角色公共知识缺失的直接证据
            if _is_self_anchored(content):
                self_misread_seqs.append(idx)
                ks.not_known.append({
                    "actor": actor,
                    "subject": "所引用的公共文化对象",
                    "evidence_seq": idx,
                    "reason": "角色按自身状态理解该对象（自我锚定误读）",
                })

        reader_expected = [
            {"object": obj, "note": "读者普遍具备该大众文化知识，能够识别角色误解之所在"}
            for obj in all_objects
        ]
        ks.reader_expected = reader_expected

        # 判定机制
        category = self._classify(ks, parsed, self_misread_seqs)

        ks.mechanism_category = category
        ks.asymmetries = self._build_asymmetries(ks, self_misread_seqs)
        ks.dependencies = self._build_dependencies(ks, category, self_misread_seqs)
        ks.summary = self._summarize(ks, category)
        return ks, category

    # ─── 机制判定（核心） ─────────────────────────────────────────────────

    def _classify(
        self,
        ks: KnowledgeState,
        parsed: List[Tuple[str, str, List[str]]],
        self_misread_seqs: List[int],
    ) -> MechanismCategory:
        has_public = bool(ks.public_shared)
        has_misread = bool(self_misread_seqs)
        has_reader = bool(ks.reader_expected)

        if has_public and has_misread and has_reader:
            # 公共知识存在 + 角色知识缺失 + 读者拥有该知识 → 认知反差
            # 这是韦一敏效应（及其广义"有名有姓却不知名物"）的结构签名
            return MechanismCategory.PUBLIC_KNOWLEDGE_GAP

        if has_public and has_misread:
            # 有公共对象 + 有误读，但读者侧知识未显式成立
            return MechanismCategory.ROLE_KNOWLEDGE_ASYMMETRY

        if has_public or has_reader and not has_misread:
            # 有公共/读者知识但无人误读 —— 仅是无害表达，倾向歧义但需谨慎
            return MechanismCategory.SEMANTIC_AMBIGUITY

        return MechanismCategory.OTHER

    def _build_asymmetries(
        self, ks: KnowledgeState, self_misread_seqs: List[int]
    ) -> List[Dict[str, object]]:
        asym: List[Dict[str, object]] = []
        for obj in ks.public_shared:
            for seq in self_misread_seqs:
                asym.append({
                    "subject": obj["object"],
                    "side_a": "大众/公共",
                    "side_a_knows": True,
                    "side_b": f"存在自我锚定误读的发言者(seq{seq})",
                    "side_b_knows": False,
                    "asymmetry": "角色知识缺失 vs 公共知识存在",
                })
        return asym

    def _build_dependencies(
        self, ks: KnowledgeState, category: MechanismCategory, self_misread_seqs: List[int]
    ) -> List[Dict[str, object]]:
        deps: List[Dict[str, object]] = []
        if category == MechanismCategory.PUBLIC_KNOWLEDGE_GAP:
            deps = [
                {"dependency": "公共知识必须存在于大众语境", "holder": "public"},
                {"dependency": "目标角色必须缺失该知识", "holder": "character"},
                {"dependency": "读者必须拥有该知识以识别反差", "holder": "reader"},
                {"dependency": "角色误解必须来自其自身的知识状态", "holder": "mechanism"},
            ]
        elif category == MechanismCategory.SEMANTIC_AMBIGUITY:
            deps = [{"dependency": "语言本身存在无害歧义", "holder": "language"}]
        return deps

    def _summarize(self, ks: KnowledgeState, category: MechanismCategory) -> str:
        if category == MechanismCategory.PUBLIC_KNOWLEDGE_GAP:
            parts = ["词语/对象属于大众公共文化知识", "某角色缺失该公共知识",
                     "角色依据自身知识状态作出感知反应", "读者拥有该知识"]
            return "；".join(parts) + " → 认知反差产生效果"
        if category == MechanismCategory.SEMANTIC_AMBIGUITY:
            return "属于普通语义歧义（双方共享知识下产生的无害歧义）"
        if category == MechanismCategory.ROLE_KNOWLEDGE_ASYMMETRY:
            return "角色知识与公共知识存在不对称"
        return "暂未判定出明确机制"


# ─── 梗形成分析 ─────────────────────────────────────────────────────────────


class FormationAnalyzer:
    """对一次上传节点做局部聚合，识别形成方式并建立关系边。"""

    def build_cluster(
        self,
        bundle_id: str,
        nodes: List[SourceNode],
        multi_bundle: Optional[List[str]] = None,
    ) -> Tuple[MemeFormationCluster, List[SourceNode]]:
        ordered = sorted(nodes, key=lambda n: n.seq)
        edges: List[FormationEdge] = []
        id_by_seq: Dict[int, str] = {n.seq: n.id for n in ordered}

        # 依据 parent_seq 建立回复链
        for n in ordered:
            if n.parent_seq is not None and n.parent_seq in id_by_seq:
                edges.append(FormationEdge(
                    from_node_id=id_by_seq[n.parent_seq],
                    to_node_id=n.id,
                    relation=RelationType.REPLY,
                    note=f"回复 seq{n.parent_seq}",
                ))
                n.parent_node_id = id_by_seq[n.parent_seq]

        formation_type = self._infer_formation(ordered, edges)
        cluster = MemeFormationCluster(
            id=self._new_id(),
            bundle_ids=[bundle_id] + (multi_bundle or []),
            node_ids=[n.id for n in ordered],
            formation_type=formation_type,
            edges=edges,
            evidence_summary=self._summarize(ordered),
        )
        return cluster, ordered

    def _infer_formation(self, nodes: List[SourceNode], edges: List[FormationEdge]) -> FormationType:
        if len(nodes) == 1 and not edges:
            return FormationType.SINGLE_UTTERANCE
        reply_edges = [e for e in edges if e.relation == RelationType.REPLY]
        if reply_edges:
            return FormationType.REPLY_CHAIN
        users = {n.user_anon_id for n in nodes if n.user_anon_id}
        if len(users) >= 3:
            return FormationType.MULTI_COMMENT_COCREATE
        return FormationType.MULTI_COMMENT_COCREATE if len(nodes) >= 2 else FormationType.SINGLE_UTTERANCE

    def _summarize(self, nodes: List[SourceNode]) -> str:
        if not nodes:
            return ""
        return "；".join((n.content or "")[:30] for n in nodes[:3])

    @staticmethod
    def _new_id() -> str:
        import uuid
        return uuid.uuid4().hex[:12]


# ─── 机制假设生成 ───────────────────────────────────────────────────────────


class MechanismHypothesisGenerator:
    """C.现象解释：根据认知状态提出机制假设。"""

    def generate(
        self,
        cluster: MemeFormationCluster,
        nodes: List[SourceNode],
        ks: KnowledgeState,
        category: MechanismCategory,
    ) -> List[MechanismHypothesis]:
        support_ids = [n.id for n in nodes]
        hyps: List[MechanismHypothesis] = []

        # 主假设：由认知状态判定，置信度最高
        main = MechanismHypothesis(
            cluster_id=cluster.id,
            category=category,
            description=self._describe(category),
            explanation=self._explain(category, ks),
            support_node_ids=support_ids,
            counterfactual=self._counterfactual(category),
            status="proposed",
            confidence=0.0,  # 待证据验证后回填
        )
        hyps.append(main)

        # 对抗假设：普通语义歧义，用于反向验证（防止把认知反差误判成歧义）
        counter = MechanismHypothesis(
            cluster_id=cluster.id,
            category=MechanismCategory.SEMANTIC_AMBIGUITY,
            description="该现象或许只是普通语义歧义",
            explanation="双方共享知识下，同一词句被过度解读产生的无害歧义",
            support_node_ids=[],
            counter_node_ids=support_ids,
            counterfactual="若删去公共知识/角色缺失中的任一条件，则成为普通歧义",
            status="proposed",
            confidence=0.0,
        )
        if category != MechanismCategory.SEMANTIC_AMBIGUITY:
            hyps.append(counter)

        return hyps

    @staticmethod
    def _describe(cat: MechanismCategory) -> str:
        return {
            MechanismCategory.PUBLIC_KNOWLEDGE_GAP: "公共知识存在 + 角色知识缺失 → 认知反差",
            MechanismCategory.ROLE_KNOWLEDGE_ASYMMETRY: "角色知识与公共知识不对称",
            MechanismCategory.SEMANTIC_AMBIGUITY: "普通语义歧义",
            MechanismCategory.OTHER: "机制未明确",
        }.get(cat, "机制未明确")

    @staticmethod
    def _explain(cat: MechanismCategory, ks: KnowledgeState) -> str:
        if cat == MechanismCategory.PUBLIC_KNOWLEDGE_GAP:
            objs = [d.get("object") or "" for d in ks.public_shared]
            return (
                "大众知道%s是知名的公共文化对象；某角色缺失这一公共知识，"
                "于是依据自身的知识状态对该对象产生理解；读者拥有该知识，"
                "因此读者与大众站在认知优势一侧，能立即识别角色误解之处，"
                "笑点来自“公共知识存在 + 角色知识缺失 + 读者拥有该知识”的认知反差。"
                % ("、".join(objs) if objs else "该对象")
            )
        if cat == MechanismCategory.SEMANTIC_AMBIGUITY:
            return "语言本身存在无害歧义，双方知识无不对称。"
        return ks.summary or "机制待进一步分析。"

    @staticmethod
    def _counterfactual(cat: MechanismCategory) -> str:
        if cat == MechanismCategory.PUBLIC_KNOWLEDGE_GAP:
            return "去掉“公共知识存在”“角色知识缺失”或“读者拥有该知识”任一条件，认知反差即消失，仅剩普通歧义或无效果。"
        return "删去歧义条件后该现象不再成立。"


# ─── 证据验证 ──────────────────────────────────────────────────────────────


class EvidenceVerifier:
    """D.证据验证：每个机制绑定具体 SourceNode，保留通过验证的机制。"""

    def verify(
        self,
        cluster: MemeFormationCluster,
        hypotheses: List[MechanismHypothesis],
        ks: KnowledgeState,
    ) -> Tuple[List[MechanismHypothesis], List[Evidence]]:
        validated: List[MechanismHypothesis] = []
        evidence_list: List[Evidence] = []

        for hyp in hypotheses:
            ev, passed = self._verify_one(hyp, cluster, ks)
            evidence_list.append(ev)
            if passed:
                hyp.status = "validated"
                if hyp.category == MechanismCategory.OTHER:
                    # 未知机制不配高置信：不强行宣称识别成功
                    hyp.confidence = 0.2
                else:
                    hyp.confidence = 0.9 if hyp.category == ks.mechanism_category else 0.4
                validated.append(hyp)
            else:
                hyp.status = "rejected"
        return validated, evidence_list

    def _verify_one(
        self, hyp: MechanismHypothesis, cluster: MemeFormationCluster, ks: KnowledgeState
    ) -> Tuple[Evidence, bool]:
        # 找到该假设直接支撑的节点
        support_nodes = [n for n in hyp.support_node_ids]
        counter_nodes = hyp.counter_node_ids

        support_text, against_text, removal_consequence = hyp_specific_verification(
            hyp, ks
        )

        ev = Evidence(
            hypothesis_id=hyp.id,
            node_ids=list(support_nodes) if support_nodes else counter_nodes,
            support_text=support_text,
            against_text=against_text,
            removal_consequence=removal_consequence,
            weight=1.0,
        )

        # 通过标准：主假设需有节点支撑
        passed = bool(support_nodes if support_text else counter_nodes)
        if not support_nodes and not counter_nodes:
            passed = False
        return ev, passed


def hyp_specific_verification(
    hyp: MechanismHypothesis, ks: KnowledgeState
) -> Tuple[str, str, str]:
    """按假设类型给出验证说明。"""
    if hyp.category == MechanismCategory.PUBLIC_KNOWLEDGE_GAP:
        support = ("证据：存在公共文化对象" +
                   ("、".join(str(d.get("object")) for d in ks.public_shared) if ks.public_shared else "") +
                   "，且存在自我锚定误读的发言记录，读者预期具备该知识。")
        against = "可能反驳：若该对象并非大众公认，或角色误读另有他因，则该假设不成立。"
        removal = "去掉公共知识条件 → 无认知优势；去掉角色缺失 → 无误解；去掉读者拥有 → 无人能识别反差。"
        return support, against, removal

    if hyp.category == MechanismCategory.SEMANTIC_AMBIGUITY:
        support = "证据：存在一词多义的可能。"
        against = "反驳：若存在公共知识 + 角色缺失 + 读者拥有的不对称结构，不应降级为普通歧义。"
        removal = "删去歧义后不再成立。"
        return support, against, removal

    return "证据有限。", "待补充。", "待补充。"


# ─── 候选构建 ──────────────────────────────────────────────────────────────


def build_candidate(
    cluster: MemeFormationCluster,
    validated: List[MechanismHypothesis],
    ks: KnowledgeState,
    nodes: List[SourceNode],
    suggested_name: str = "",
) -> "MemeCandidate":
    """由通过验证的机制构建候选梗 MemeCandidate。"""
    from app.services.meme3_entity import MemeCandidate, FormationType

    main = max(validated, key=lambda h: h.confidence) if validated else None
    if main is None or main.category == MechanismCategory.OTHER:
        # 无通过验证的机制或机制未知：不强行生成 Meme（G6 普通内容）
        cand = MemeCandidate(status="rejected", confidence=0.0, cluster_id=cluster.id)
        cand.hypotheses = list(validated)
        return cand

    name = suggested_name or _default_name(cluster, nodes)
    described_eff = mechanism_effect(main.category)

    return MemeCandidate(
        cluster_id=cluster.id,
        name=name,
        description=ks.summary,
        original_formation=cluster.evidence_summary,
        core_mechanism=main.description,
        mechanism_category=main.category,
        hypotheses=validated,
        validated_hypothesis_id=main.id,
        evidence_count=len(validated),
        formation_type=cluster.formation_type,
        effect=described_eff[0],
        emotion=described_eff[1],
        propagation_reason=_propagation_reason(main.category),
        surface_carrier=cluster.evidence_summary,
        confidence=main.confidence,
        status="candidate",
    )


def _default_name(cluster: MemeFormationCluster, nodes: List[SourceNode]) -> str:
    for n in nodes:
        if n.content and n.user_anon_id:
            return f"{n.user_anon_id}式效应"
    return "待命名梗"


def mechanism_effect(cat: MechanismCategory) -> Tuple[str, str]:
    return {
        MechanismCategory.PUBLIC_KNOWLEDGE_GAP: ("认知反差与会心一笑", "好笑/意外/机智"),
        MechanismCategory.ROLE_KNOWLEDGE_ASYMMETRY: ("信息差带来的错位", "困惑/戏谑"),
        MechanismCategory.SEMANTIC_AMBIGUITY: ("无害歧义误解", "好笑"),
        MechanismCategory.OTHER: ("未明确", "中性"),
    }.get(cat, ("未明确", "中性"))


def _propagation_reason(cat: MechanismCategory) -> str:
    if cat == MechanismCategory.PUBLIC_KNOWLEDGE_GAP:
        return "低门槛、可复刻：凡是大众文化对象 + 取者缺失 + 读者拥有 的结构都能再造类似笑点，因而易于二次创作传播。"
    if cat == MechanismCategory.SEMANTIC_AMBIGUITY:
        return "语言歧义普遍存在，观者容易产生共鸣。"
    return "待观测。"


# ─── 对外主入口：四段链路 ───────────────────────────────────────────────────


def run_analysis_pipeline(nodes: List[SourceNode]) -> Dict[str, object]:
    """
    一次性执行 A/B/C/D 四段：
      A 事实重建（节点解析）
      B 信息状态重建（KnowledgeStateAnalyzer）
      C 现象解释（假设生成）
      D 证据验证（EvidenceVerifier）
    返回 { knowledge_state, category, cluster, hypotheses, evidence, candidate }。
    """
    form = FormationAnalyzer()
    cluster, ordered = form.build_cluster("", nodes)

    ks_analyzer = KnowledgeStateAnalyzer()
    ks, category = ks_analyzer.analyze(ordered)

    gen = MechanismHypothesisGenerator()
    hypotheses = gen.generate(cluster, ordered, ks, category)

    verifier = EvidenceVerifier()
    validated, evidence = verifier.verify(cluster, hypotheses, ks)

    # 所有写入前的对象，交由 service 持久化
    candidate = build_candidate(cluster, validated, ks, ordered)
    return {
        "cluster": cluster,
        "ordered_nodes": ordered,
        "knowledge_state": ks,
        "category": category,
        "hypotheses": validated,
        "all_hypotheses": hypotheses,
        "evidence": evidence,
        "candidate": candidate,
    }
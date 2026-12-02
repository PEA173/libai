"""Task 4: Plot Adapter (C5) — Implementation.

M2.19 PlotPlan → M2.20 PlotArtifact Adapter.

C5 Contract:
    - PlotPlan → PlotArtifact transformation
    - AI cannot directly publish — output is Candidate (PENDING review)
    - Preserve: causal_refs, simulation_refs, narrative_refs
    - Preserve: candidate_ids, arc_structure

Boundary enforcement:
    - M2.19 ACCEPTED → M2.20 DRAFT (must go through Review)
    - AI is creator, not publisher

Architecture:
    - Adapter pattern: wraps M2.19 PlotPlan into M2.20 Artifact
    - No reverse dependencies: M2.20 references M2.19 only via DTO
    - Single responsibility: conversion logic only
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.m2_20.contracts import (
    ArtifactType,
    compute_content_hash,
)
from app.m2_20.models.artifact import (
    ArtifactStatus,
    PlotArtifact,
)


# ============================================================
# PlotPlanDTO — Data Transfer Object for M2.19 integration
# ============================================================

class PlotPlanDTO(BaseModel):
    """Data Transfer Object for M2.19 PlotPlan data.

    Decouples M2.19 internal structure from M2.20 adapter.
    Can be constructed from M2.19 PlotPlan object or raw dict.
    """
    model_config = {"extra": "forbid"}

    id: str = Field(..., description="M2.19 PlotPlan identifier")
    title: str = Field(..., description="Plot plan title")
    arc: dict[str, Any] = Field(default_factory=dict, description="PlotArc structure")
    candidate_ids: list[str] = Field(default_factory=list, description="Associated candidate IDs")
    created_by: str = Field(default="AI", description="Creator identifier")
    approved_by: str | None = Field(None, description="Approver identifier")
    causal_refs: list[str] = Field(default_factory=list, description="Causality graph references")
    simulation_refs: list[str] = Field(default_factory=list, description="Simulation layer references")
    narrative_refs: list[str] = Field(default_factory=list, description="Narrative references")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlotPlanDTO:
        """Create PlotPlanDTO from dictionary.

        Args:
            data: Dictionary with M2.19 PlotPlan data

        Returns:
            PlotPlanDTO instance
        """
        return cls(
            id=data.get("id", ""),
            title=data.get("title", "Untitled Plot"),
            arc=data.get("arc", {"chapters": [], "turning_points": []}),
            candidate_ids=data.get("candidate_ids", []),
            created_by=data.get("created_by", "AI"),
            approved_by=data.get("approved_by"),
            causal_refs=data.get("causal_refs", []),
            simulation_refs=data.get("simulation_refs", []),
            narrative_refs=data.get("narrative_refs", []),
        )

    @classmethod
    def from_m219_model(cls, plot_plan: Any) -> PlotPlanDTO:
        """Create PlotPlanDTO from M2.19 PlotPlan model.

        Args:
            plot_plan: M2.19 PlotPlan instance

        Returns:
            PlotPlanDTO instance
        """
        arc_data = {"chapters": [], "turning_points": []}
        if hasattr(plot_plan, "arc") and plot_plan.arc:
            arc_data = {
                "chapters": [
                    {
                        "chapter_number": ch.chapter_number,
                        "title": ch.title,
                        "description": ch.description,
                    }
                    for ch in plot_plan.arc.chapters
                ],
                "turning_points": [
                    {
                        "chapter_number": tp.chapter_number,
                        "event": tp.event,
                        "impact": tp.impact,
                    }
                    for tp in plot_plan.arc.turning_points
                ],
            }

        return cls(
            id=plot_plan.id,
            title=plot_plan.title,
            arc=arc_data,
            candidate_ids=list(plot_plan.candidate_ids),
            created_by=plot_plan.created_by,
            approved_by=plot_plan.approved_by,
        )


# ============================================================
# PlotArc to Markdown Converter
# ============================================================

def convert_plot_arc_to_markdown(arc: dict[str, Any]) -> str:
    """Convert PlotArc structure to Markdown canonical form.

    Args:
        arc: Dictionary with "chapters" and "turning_points" lists

    Returns:
        Markdown string representation of the plot arc
    """
    lines: list[str] = []

    chapters = arc.get("chapters", [])
    turning_points = arc.get("turning_points", [])

    if chapters:
        lines.append("## Chapters")
        lines.append("")
        for ch in chapters:
            ch_num = ch.get("chapter_number", "?")
            ch_title = ch.get("title", "Untitled")
            ch_desc = ch.get("description", "")
            lines.append(f"### Chapter {ch_num}: {ch_title}")
            lines.append("")
            if ch_desc:
                lines.append(ch_desc)
                lines.append("")

    if turning_points:
        lines.append("## Turning Points")
        lines.append("")
        for tp in turning_points:
            ch_num = tp.get("chapter_number", "?")
            event = tp.get("event", "")
            impact = tp.get("impact", "medium")
            lines.append(f"- **Chapter {ch_num}**: {event} (Impact: {impact})")
        lines.append("")

    return "\n".join(lines) if lines else "## Plot\n\nNo plot details available."


# ============================================================
# PlotPlanAdapter — Main Adapter
# ============================================================

class PlotPlanAdapter:
    """Adapter for converting M2.19 PlotPlan to M2.20 PlotArtifact.

    Enforces C5 boundary:
        - Output is always DRAFT (PENDING review)
        - AI cannot bypass review process
        - All metadata preserved in artifact.metadata

    Usage:
        adapter = PlotPlanAdapter()
        artifact = adapter.to_artifact(plot_plan_dict)
    """

    def to_artifact(self, plot_plan_data: dict[str, Any] | PlotPlanDTO) -> PlotArtifact:
        """Convert M2.19 PlotPlan to M2.20 PlotArtifact.

        Args:
            plot_plan_data: M2.19 PlotPlan data (dict or DTO)

        Returns:
            PlotArtifact in DRAFT status (PENDING review)

        C5 Enforcement:
            - Status always starts as DRAFT
            - Source marked as "m2_19"
            - candidate_ids preserved
            - arc_structure preserved
        """
        # Convert to DTO if needed
        if isinstance(plot_plan_data, dict):
            dto = PlotPlanDTO.from_dict(plot_plan_data)
        else:
            dto = plot_plan_data

        # Convert arc to Markdown content
        content_markdown = self._build_content(dto)

        # Build metadata with preserved references
        metadata: dict[str, Any] = {
            "source": "m2_19",
            "candidate_ids": dto.candidate_ids,
            "arc_structure": dto.arc,
        }

        # Preserve optional reference fields if present
        if dto.causal_refs:
            metadata["causal_refs"] = dto.causal_refs
        if dto.simulation_refs:
            metadata["simulation_refs"] = dto.simulation_refs
        if dto.narrative_refs:
            metadata["narrative_refs"] = dto.narrative_refs
        if dto.approved_by:
            metadata["m219_approved_by"] = dto.approved_by

        # Create PlotArtifact in DRAFT status (C5: AI cannot publish directly)
        return PlotArtifact(
            id=f"art_{uuid.uuid4().hex[:12]}",
            title=dto.title,
            content=content_markdown,
            created_by=dto.created_by,
            metadata=metadata,
        )

    def _build_content(self, dto: PlotPlanDTO) -> str:
        """Build Markdown content from PlotPlanDTO.

        Args:
            dto: PlotPlanDTO with plot data

        Returns:
            Markdown canonical form string
        """
        lines: list[str] = []

        # Title as H1
        lines.append(f"# {dto.title}")
        lines.append("")

        # Arc content
        arc_markdown = convert_plot_arc_to_markdown(dto.arc)
        lines.append(arc_markdown)

        return "\n".join(lines)


# ============================================================
# Factory Function
# ============================================================

def convert_plot_plan_to_artifact(plot_plan_data: dict[str, Any]) -> PlotArtifact:
    """Convert M2.19 PlotPlan to M2.20 PlotArtifact.

    Factory function for convenience.

    Args:
        plot_plan_data: M2.19 PlotPlan data as dictionary

    Returns:
        PlotArtifact in DRAFT status (PENDING review)
    """
    adapter = PlotPlanAdapter()
    return adapter.to_artifact(plot_plan_data)

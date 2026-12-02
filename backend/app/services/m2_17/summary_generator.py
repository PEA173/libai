# backend/app/services/m2_17/summary_generator.py
import uuid
from typing import List, Any, Optional
from datetime import datetime, timezone
from app.models.m2_17.summary import SummaryArtifact, SummaryMetadata
from app.models.m2_17.emotion import EmotionAnalysis
from app.models.m2_17.motivation import MotivationAnalysis
from app.models.m2_17.conflict import ConflictAnalysis


class SummaryGeneratorService:
    """Generate versioned Summary Artifacts from analysis results."""

    def generate(
        self,
        chapter_id: str,
        narrative_id: str,
        emotion_analyses: List[EmotionAnalysis],
        motivation_analyses: List[MotivationAnalysis],
        conflict_analyses: List[ConflictAnalysis],
        source_event_ids: List[str],
        source_simulation_id: Optional[str] = None,
    ) -> SummaryArtifact:
        """Generate a new Summary Artifact."""
        now = datetime.now(timezone.utc).isoformat()
        summary_id = f"sum_{uuid.uuid4().hex[:12]}"

        return SummaryArtifact(
            summary_id=summary_id,
            chapter_id=chapter_id,
            source_event_ids=source_event_ids,
            source_simulation_id=source_simulation_id,
            source_narrative_id=narrative_id,
            summary_content=self._build_content(
                emotion_analyses, motivation_analyses, conflict_analyses
            ),
            metadata=SummaryMetadata(
                word_count=0,
                key_themes=[],
                narrative_arc_phase="setup",
                importance_score=0.5,
            ),
            version=1,
            created_at=now,
            updated_at=now,
            conflict_analysis_ids=[c.conflict_id for c in conflict_analyses],
        )

    def regenerate(
        self,
        previous_artifact: SummaryArtifact,
        reason: Optional[str] = None,
    ) -> SummaryArtifact:
        """Regenerate Summary with new version."""
        now = datetime.now(timezone.utc).isoformat()
        new_summary_id = f"sum_{uuid.uuid4().hex[:12]}"

        return SummaryArtifact(
            summary_id=new_summary_id,
            chapter_id=previous_artifact.chapter_id,
            source_event_ids=previous_artifact.source_event_ids,
            source_simulation_id=previous_artifact.source_simulation_id,
            source_narrative_id=previous_artifact.source_narrative_id,
            summary_content=previous_artifact.summary_content,
            metadata=previous_artifact.metadata,
            version=previous_artifact.version + 1,
            previous_version_id=previous_artifact.summary_id,
            created_at=now,
            updated_at=now,
            conflict_analysis_ids=previous_artifact.conflict_analysis_ids,
        )

    def _build_content(
        self,
        emotions: List[EmotionAnalysis],
        motivations: List[MotivationAnalysis],
        conflicts: List[ConflictAnalysis],
    ) -> str:
        """Build summary content from analyses."""
        # Phase 1: Return placeholder (to be enhanced with LLM integration)
        return "Summary content pending LLM integration."

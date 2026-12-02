# backend/app/services/m2_17/motivation_analyzer.py
from typing import List, Any
from datetime import datetime, timezone
from app.models.m2_17.motivation import MotivationAnalysis, MotivationGoal


class MotivationAnalyzerService:
    """Analyze character motivations from narrative results."""

    def analyze(
        self,
        narrative_result: dict[str, Any],
        world_snapshot: dict[str, Any],
        character_ids: list[str],
    ) -> List[MotivationAnalysis]:
        """Analyze motivation for each character.

        Args:
            narrative_result: M2.16 NarrativeResult data
            world_snapshot: M2.8 WorldSnapshot for character info
            character_ids: List of character IDs to analyze

        Returns:
            List of MotivationAnalysis objects
        """
        if not character_ids:
            return []

        characters = {
            c["id"]: c for c in world_snapshot.get("characters", [])
        }
        results = []

        for char_id in character_ids:
            char = characters.get(char_id)
            if not char:
                continue

            analysis = MotivationAnalysis(
                character_id=char_id,
                character_name=char.get("name", "Unknown"),
                goals=[],
                primary_motivation="",
                motivation_conflicts=[],
                analysis_timestamp=datetime.now(timezone.utc),
                source_narrative_id=narrative_result.get("narrative_id", ""),
            )
            results.append(analysis)

        return results

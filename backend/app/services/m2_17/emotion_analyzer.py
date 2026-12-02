# backend/app/services/m2_17/emotion_analyzer.py
from typing import List, Any
from datetime import datetime, timezone
from app.models.m2_17.emotion import EmotionAnalysis, EmotionPoint


class EmotionAnalyzerService:
    """Analyze character emotion curves from narrative results."""

    def analyze(
        self,
        narrative_result: dict[str, Any],
        world_snapshot: dict[str, Any],
        character_ids: list[str],
    ) -> List[EmotionAnalysis]:
        """Analyze emotion for each character.

        Args:
            narrative_result: M2.16 NarrativeResult data
            world_snapshot: M2.8 WorldSnapshot for character info
            character_ids: List of character IDs to analyze

        Returns:
            List of EmotionAnalysis objects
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

            analysis = EmotionAnalysis(
                character_id=char_id,
                character_name=char.get("name", "Unknown"),
                emotion_curve=self._build_emotion_curve(char_id, narrative_result),
                dominant_emotion="neutral",
                emotional_volatility=0.0,
                analysis_timestamp=datetime.now(timezone.utc),
                source_narrative_id=narrative_result.get("narrative_id", ""),
            )
            results.append(analysis)

        return results

    def _build_emotion_curve(
        self, character_id: str, narrative_result: dict[str, Any]
    ) -> List[EmotionPoint]:
        """Build emotion curve from narrative events."""
        # Phase 1: Return empty curve (to be enhanced with LLM integration)
        return []

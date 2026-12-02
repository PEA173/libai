"""
Tests for HybridSearchEngine: FTS5 trigram search, vector search, and RRF fusion.
"""
import sys
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services.hybrid_search import HybridSearchEngine


# ======================================================================
# TestRRFFusion
# ======================================================================

class TestRRFFusion:
    """Pure-function tests for the RRF fusion algorithm."""

    def test_rrf_empty_inputs(self):
        engine = HybridSearchEngine.__new__(HybridSearchEngine)
        result = engine.rrf_fusion([], [], k=60)
        assert result == []

    def test_rrf_single_fts_only(self):
        engine = HybridSearchEngine.__new__(HybridSearchEngine)
        fts_results = [
            {"id": "ch1", "score": 0.9, "text": "alpha"},
            {"id": "ch2", "score": 0.7, "text": "beta"},
            {"id": "ch3", "score": 0.5, "text": "gamma"},
        ]
        result = engine.rrf_fusion(fts_results, [], k=60)
        assert len(result) == 3
        assert result[0]["id"] == "ch1"
        assert result[1]["id"] == "ch2"
        assert result[2]["id"] == "ch3"
        assert result[0]["rrf_score"] > result[1]["rrf_score"] > result[2]["rrf_score"]

    def test_rrf_single_vector_only(self):
        engine = HybridSearchEngine.__new__(HybridSearchEngine)
        vec_results = [
            {"id": "doc_a", "score": 0.8, "text": "hello"},
            {"id": "doc_b", "score": 0.6, "text": "world"},
        ]
        result = engine.rrf_fusion([], vec_results, k=60)
        assert len(result) == 2
        assert result[0]["id"] == "doc_a"
        assert result[1]["id"] == "doc_b"
        assert result[0]["rrf_score"] > result[1]["rrf_score"]

    def test_rrf_fusion_merges_results(self):
        engine = HybridSearchEngine.__new__(HybridSearchEngine)
        fts_results = [
            {"id": "ch1", "score": 0.9, "text": "alpha"},
            {"id": "ch2", "score": 0.7, "text": "beta"},
        ]
        vec_results = [
            {"id": "ch1", "score": 0.8, "text": "alpha"},
            {"id": "ch3", "score": 0.6, "text": "gamma"},
        ]
        result = engine.rrf_fusion(fts_results, vec_results, k=60)
        assert len(result) == 3
        ids = [r["id"] for r in result]
        assert "ch1" in ids
        assert "ch2" in ids
        assert "ch3" in ids
        ch1_score = next(r["rrf_score"] for r in result if r["id"] == "ch1")
        ch2_score = next(r["rrf_score"] for r in result if r["id"] == "ch2")
        ch3_score = next(r["rrf_score"] for r in result if r["id"] == "ch3")
        assert ch1_score > ch2_score
        assert ch1_score > ch3_score

    def test_rrf_fusion_k_parameter(self):
        engine = HybridSearchEngine.__new__(HybridSearchEngine)
        fts_results = [{"id": "ch1", "score": 0.9, "text": "alpha"}]
        vec_results = [{"id": "ch2", "score": 0.8, "text": "beta"}]

        result_k1 = engine.rrf_fusion(fts_results, vec_results, k=1)
        result_k60 = engine.rrf_fusion(fts_results, vec_results, k=60)

        scores_k1 = {r["id"]: r["rrf_score"] for r in result_k1}
        scores_k60 = {r["id"]: r["rrf_score"] for r in result_k60}
        for doc_id in scores_k1:
            assert scores_k1[doc_id] > scores_k60[doc_id]


# ======================================================================
# TestHybridSearchEngine
# ======================================================================

class TestHybridSearchEngine:
    """Tests for HybridSearchEngine constructor and search methods."""

    @pytest.fixture
    def mock_db(self):
        db = AsyncMock()
        db.row_factory = None
        return db

    @pytest.fixture
    def mock_chroma(self):
        collection = MagicMock()
        collection.query.return_value = {
            "ids": [[]],
            "documents": [[]],
            "metadatas": [[]],
            "distances": [[]],
        }
        return collection

    @pytest.fixture
    def engine(self, mock_db, mock_chroma):
        return HybridSearchEngine(db_session=mock_db, chroma_collection=mock_chroma)

    def test_init_stores_references(self, engine, mock_db, mock_chroma):
        assert engine.db is mock_db
        assert engine.chroma is mock_chroma

    @pytest.mark.asyncio
    async def test_fts5_trigram_search_empty_query(self, engine):
        result = await engine.fts5_trigram_search("novel_1", "")
        assert result == []

    @pytest.mark.asyncio
    async def test_fts5_trigram_search_calls_correct_sql(self, engine, mock_db):
        cursor = AsyncMock()
        cursor.fetchall = AsyncMock(return_value=[
            (1, -0.5, "Hello World"),
            (2, -0.3, "Hello Again"),
        ])
        mock_db.execute = AsyncMock(return_value=cursor)
        mock_db.__aenter__ = AsyncMock(return_value=mock_db)
        mock_db.__aexit__ = AsyncMock(return_value=False)

        result = await engine.fts5_trigram_search("novel_1", "Hello", limit=5)
        assert len(result) == 2
        assert result[0]["id"] == 1
        assert result[0]["text"] == "Hello World"

    @pytest.mark.asyncio
    async def test_vector_search_empty_query(self, engine):
        result = await engine.vector_search("novel_1", "")
        assert result == []

    @pytest.mark.asyncio
    async def test_vector_search_returns_converted_scores(self, engine, mock_chroma):
        mock_chroma.query.return_value = {
            "ids": [["doc_1", "doc_2"]],
            "documents": [["text one", "text two"]],
            "metadatas": [[{"novel_id": "novel_1"}, {"novel_id": "novel_1"}]],
            "distances": [[0.5, 1.5]],
        }

        result = await engine.vector_search("novel_1", "test query", limit=2)
        assert len(result) == 2
        assert result[0]["id"] == "doc_1"
        assert result[0]["text"] == "text one"
        expected_score_0 = 1.0 / (1.0 + 0.5)
        expected_score_1 = 1.0 / (1.0 + 1.5)
        assert abs(result[0]["score"] - expected_score_0) < 1e-9
        assert abs(result[1]["score"] - expected_score_1) < 1e-9

    @pytest.mark.asyncio
    async def test_vector_search_with_novel_id_filter(self, engine, mock_chroma):
        mock_chroma.query.return_value = {
            "ids": [["doc_1"]],
            "documents": [["text"]],
            "metadatas": [[{"novel_id": "novel_1"}]],
            "distances": [[0.3]],
        }

        await engine.vector_search("novel_1", "query", limit=1)
        call_kwargs = mock_chroma.query.call_args
        assert call_kwargs[1]["where"] == {"novel_id": "novel_1"}


# ======================================================================
# TestForeshadowingWakeup
# ======================================================================

class TestForeshadowingWakeup:
    """Tests for HybridSearchEngine.check_and_wakeup_foreshadowing."""

    @pytest.fixture
    def mock_db(self):
        db = AsyncMock()
        db.row_factory = None
        return db

    @pytest.fixture
    def engine(self, mock_db):
        chroma = MagicMock()
        return HybridSearchEngine(db_session=mock_db, chroma_collection=chroma)

    @pytest.mark.asyncio
    async def test_wakeup_detects_keyword_match(self, engine, mock_db):
        cursor = AsyncMock()
        cursor.fetchall = AsyncMock(return_value=[
            (1, "古墓", "古墓的秘密", "mainline", "planted"),
            (2, "钥匙", "神秘钥匙", "sub", "planted"),
        ])
        mock_db.execute = AsyncMock(return_value=cursor)

        active_chunk = "他们来到了古墓的入口，发现了一扇石门。"

        suggestions = await engine.check_and_wakeup_foreshadowing(
            novel_id=1, active_chunk=active_chunk
        )
        assert len(suggestions) == 1
        assert suggestions[0]["foreshadowing_id"] == 1
        assert suggestions[0]["title"] == "古墓"
        assert "古墓" in suggestions[0]["suggestion"]

    @pytest.mark.asyncio
    async def test_wakeup_no_match(self, engine, mock_db):
        cursor = AsyncMock()
        cursor.fetchall = AsyncMock(return_value=[
            (1, "古墓", "古墓的秘密", "mainline", "planted"),
            (2, "钥匙", "神秘钥匙", "sub", "planted"),
        ])
        mock_db.execute = AsyncMock(return_value=cursor)

        active_chunk = "今天天气真好，适合出去散步。"

        suggestions = await engine.check_and_wakeup_foreshadowing(
            novel_id=1, active_chunk=active_chunk
        )
        assert len(suggestions) == 0

    @pytest.mark.asyncio
    async def test_wakeup_returns_suggestion_text(self, engine, mock_db):
        cursor = AsyncMock()
        cursor.fetchall = AsyncMock(return_value=[
            (10, "红宝石项链", "母亲留下的红宝石项链", "mainline", "planted"),
        ])
        mock_db.execute = AsyncMock(return_value=cursor)

        active_chunk = "她无意中看到了那条红宝石项链，想起了母亲的话。"

        suggestions = await engine.check_and_wakeup_foreshadowing(
            novel_id=5, active_chunk=active_chunk
        )
        assert len(suggestions) == 1
        suggestion = suggestions[0]
        assert suggestion["foreshadowing_id"] == 10
        assert suggestion["title"] == "红宝石项链"
        assert suggestion["category"] == "mainline"
        assert isinstance(suggestion["suggestion"], str)
        assert len(suggestion["suggestion"]) > 0

    @pytest.mark.asyncio
    async def test_wakeup_empty_foreshadowings(self, engine, mock_db):
        cursor = AsyncMock()
        cursor.fetchall = AsyncMock(return_value=[])
        mock_db.execute = AsyncMock(return_value=cursor)

        suggestions = await engine.check_and_wakeup_foreshadowing(
            novel_id=1, active_chunk="任何文本"
        )
        assert suggestions == []

    @pytest.mark.asyncio
    async def test_wakeup_multiple_matches(self, engine, mock_db):
        cursor = AsyncMock()
        cursor.fetchall = AsyncMock(return_value=[
            (1, "古墓", "古墓的秘密", "mainline", "planted"),
            (2, "钥匙", "打开古墓的钥匙", "sub", "planted"),
            (3, "宝藏", "传说中的宝藏", "mainline", "planted"),
        ])
        mock_db.execute = AsyncMock(return_value=cursor)

        active_chunk = "他们找到了钥匙，准备进入古墓寻找宝藏。"

        suggestions = await engine.check_and_wakeup_foreshadowing(
            novel_id=1, active_chunk=active_chunk
        )
        assert len(suggestions) == 3
        matched_titles = {s["title"] for s in suggestions}
        assert matched_titles == {"古墓", "钥匙", "宝藏"}

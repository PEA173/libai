import pytest
import pytest_asyncio
import aiosqlite
import tempfile
import os
from app.m2_19.repository import PlotPlanRepository
from app.m2_19.models.plot_plan import PlotPlan, PlotArc, ChapterPlan, TurningPoint, PlotPlanStatus


class TestPlotPlanRepository:
    @pytest_asyncio.fixture
    async def repo(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        db = await aiosqlite.connect(db_path)
        repository = PlotPlanRepository(db)
        await repository.create_tables()
        yield repository
        await db.close()
        os.unlink(db_path)

    @pytest.mark.asyncio
    async def test_save_and_retrieve(self, repo):
        plan = PlotPlan(
            id="plan_001",
            title="Betrayal Arc",
            status=PlotPlanStatus.DRAFT,
            arc=PlotArc(
                chapters=[ChapterPlan(chapter_number=12, title="Discovery", description="A finds evidence")],
                turning_points=[TurningPoint(chapter_number=12, event="Evidence found", impact="high")]
            )
        )

        await repo.save(plan)
        retrieved = await repo.get_by_id("plan_001")

        assert retrieved is not None
        assert retrieved.title == "Betrayal Arc"
        assert retrieved.status == PlotPlanStatus.DRAFT

    @pytest.mark.asyncio
    async def test_update_status(self, repo):
        plan = PlotPlan(id="plan_002", title="Test", status=PlotPlanStatus.DRAFT)
        await repo.save(plan)

        await repo.update_status("plan_002", PlotPlanStatus.ACCEPTED, approved_by="author_001")
        retrieved = await repo.get_by_id("plan_002")

        assert retrieved.status == PlotPlanStatus.ACCEPTED
        assert retrieved.approved_by == "author_001"

    @pytest.mark.asyncio
    async def test_list_all(self, repo):
        plan1 = PlotPlan(id="plan_003", title="Arc 1", status=PlotPlanStatus.DRAFT)
        plan2 = PlotPlan(id="plan_004", title="Arc 2", status=PlotPlanStatus.ACCEPTED)

        await repo.save(plan1)
        await repo.save(plan2)

        plans = await repo.list_all()
        assert len(plans) == 2

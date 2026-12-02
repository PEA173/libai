import aiosqlite
import json
from datetime import datetime
from app.m2_19.models.plot_plan import PlotPlan, PlotArc, PlotPlanStatus


class PlotPlanRepository:
    """Persistence layer for PlotPlan Draft Artifacts."""

    def __init__(self, db: aiosqlite.Connection):
        self.db = db

    async def create_tables(self):
        await self.db.execute("""
            CREATE TABLE IF NOT EXISTS plot_plans (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                arc JSON NOT NULL DEFAULT '{}',
                candidate_ids JSON NOT NULL DEFAULT '[]',
                created_by TEXT NOT NULL DEFAULT 'AI',
                approved_by TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await self.db.commit()

    async def save(self, plan: PlotPlan):
        await self.db.execute("""
            INSERT OR REPLACE INTO plot_plans (id, title, status, arc, candidate_ids, created_by, approved_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """, (
            plan.id,
            plan.title,
            plan.status.value,
            json.dumps(plan.arc.model_dump()),
            json.dumps(plan.candidate_ids),
            plan.created_by,
            plan.approved_by
        ))
        await self.db.commit()

    async def get_by_id(self, plan_id: str) -> PlotPlan | None:
        cursor = await self.db.execute(
            "SELECT id, title, status, arc, candidate_ids, created_by, approved_by FROM plot_plans WHERE id = ?",
            (plan_id,)
        )
        row = await cursor.fetchone()
        if not row:
            return None
        return self._row_to_plan(row)

    async def list_all(self) -> list[PlotPlan]:
        cursor = await self.db.execute("SELECT id, title, status, arc, candidate_ids, created_by, approved_by FROM plot_plans")
        rows = await cursor.fetchall()
        return [self._row_to_plan(row) for row in rows]

    async def update_status(self, plan_id: str, status: PlotPlanStatus, approved_by: str | None = None):
        if approved_by:
            await self.db.execute(
                "UPDATE plot_plans SET status = ?, approved_by = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (status.value, approved_by, plan_id)
            )
        else:
            await self.db.execute(
                "UPDATE plot_plans SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (status.value, plan_id)
            )
        await self.db.commit()

    def _row_to_plan(self, row) -> PlotPlan:
        return PlotPlan(
            id=row[0],
            title=row[1],
            status=PlotPlanStatus(row[2]),
            arc=PlotArc(**json.loads(row[3])),
            candidate_ids=json.loads(row[4]),
            created_by=row[5],
            approved_by=row[6]
        )

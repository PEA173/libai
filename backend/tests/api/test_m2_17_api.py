# backend/tests/api/test_m2_17_api.py
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.m2_17 import enhancement_router, summary_router

app = FastAPI()
app.include_router(enhancement_router)
app.include_router(summary_router)

client = TestClient(app)


class TestM2_17API:
    def test_enhance_endpoint_exists(self):
        response = client.post("/api/m2_17/enhance", json={
            "narrative_id": "nar_001",
            "analysis_types": ["emotion"],
            "generate_summary": False,
        })
        assert response.status_code in [200, 202]

    def test_get_enhancement_status(self):
        response = client.get("/api/m2_17/enhancement/nonexistent")
        assert response.status_code in [200, 404]

    def test_get_summary(self):
        response = client.get("/api/m2_17/summary/nonexistent")
        assert response.status_code in [200, 404]

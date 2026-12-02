# backend/app/world_model/m2_11/tests/conftest.py
import sys
from pathlib import Path

# 将 backend 目录加入 Python 路径
# conftest.py 在 backend/app/world_model/m2_11/tests/
# 需要向上回溯 5 级到达 backend/
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent.parent.parent
sys.path.insert(0, str(BACKEND_DIR))

# Import fixtures from fixtures package
from app.world_model.m2_11.tests.fixtures.causal_cases import causal_chain_result  # noqa: F401

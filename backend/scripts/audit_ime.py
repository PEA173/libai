# -*- coding: utf-8 -*-
from pathlib import Path

frontend_dir = Path("ui-frontend/src")
for p in frontend_dir.rglob("*.tsx"):
    if "test" in p.name.lower() or "spec" in p.name.lower():
        continue
    txt = p.read_text(encoding="utf-8", errors="ignore")
    if "onKeyDown" in txt and ("'Enter'" in txt or '"Enter"' in txt):
        if "isComposing" not in txt:
            print(f"{p.relative_to(frontend_dir)}")

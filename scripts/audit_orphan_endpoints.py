import os
import json
import re

with open('docs/全站实机验收-20261115/artifacts/orphan-endpoints.json', 'r', encoding='utf-8') as f:
    data = json.load(f)
orphans = [op.get('path', '') for op in data.get('orphan', [])]

# Read all ts/tsx files in ui-frontend/src
src_dir = 'ui-frontend/src'
all_content = []
for root, _, files in os.walk(src_dir):
    for f in files:
        if f.endswith(('.ts', '.tsx')):
            try:
                with open(os.path.join(root, f), 'r', encoding='utf-8') as fh:
                    all_content.append((os.path.join(root, f), fh.read()))
            except Exception:
                pass

actually_referenced = []
truly_unreferenced = []

for p in orphans:
    # normalize path to check: e.g. /api/creative/causality/list -> causality/list or creative/causality/list
    clean_p = p.replace('/api/', '').replace('/api', '')
    # regex for path pattern
    # e.g. /creative/story/health/{novel_id} -> creative/story/health
    base_p = re.sub(r'\{[^}]+\}', '', clean_p).rstrip('/')
    
    if len(base_p) < 4:
        truly_unreferenced.append(p)
        continue

    found = False
    for filepath, content in all_content:
        if base_p in content:
            found = True
            actually_referenced.append((p, filepath, base_p))
            break
    if not found:
        truly_unreferenced.append(p)

print(f"Total claimed orphans: {len(orphans)}")
print(f"Actually referenced in ui-frontend/src: {len(actually_referenced)}")
print(f"Truly unreferenced: {len(truly_unreferenced)}")

print("\nSample 10 actually referenced (false positives in old orphan scan):")
for p, f, base in actually_referenced[:10]:
    print(f"  {p} -> via '{base}' in {os.path.basename(f)}")

print("\nBreakdown of truly unreferenced by module:")
from collections import Counter
module_counts = Counter()
for p in truly_unreferenced:
    parts = [x for x in p.split('/') if x]
    mod = parts[1] if len(parts) > 1 else parts[0]
    module_counts[mod] += 1
for mod, cnt in module_counts.most_common(15):
    print(f"  {mod}: {cnt}")

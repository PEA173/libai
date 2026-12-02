"""Batch graph extraction pipeline — async Map-Reduce for imported novels."""
from __future__ import annotations
import asyncio
import json
import time
from typing import List, Dict
from app.core.llm_helper import call_llm
from app.core.database import get_standalone_db
from app.services.graph_extractor import GraphExtractor

# Map: extract entities/relationships from a chunk of chapters
CHUNK_SIZE = 5  # chapters per batch chunk
RATE_LIMIT_DELAY = 3.0  # seconds between LLM calls


def _infer_role(name: str, degree_map: dict) -> str:
    """Infer entity role based on connection degree."""
    degree = degree_map.get(name, 0)
    if degree >= 8:
        return 'protagonist'
    elif degree >= 4:
        return 'supporting'
    elif degree >= 1:
        return 'minor'
    return 'neutral'


def _normalize_for_frontend(entities: list, relationships: list) -> dict:
    """Normalize entity/relation data to match frontend CharacterGraph3D interface."""
    # Build degree map from relationships
    degree_map = {}
    for r in relationships:
        src = r.get('source', '')
        tgt = r.get('target', '')
        degree_map[src] = degree_map.get(src, 0) + 1
        degree_map[tgt] = degree_map.get(tgt, 0) + 1

    # Normalize entities
    normalized_entities = []
    for e in entities:
        name = e.get('name', '')
        ne = {
            'name': name,
            'type': e.get('type', 'person'),
            'aliases': e.get('aliases', []),
            'description': e.get('description', ''),
            'centrality_score': min(100, degree_map.get(name, 0) * 10),
            'role': e.get('role', _infer_role(name, degree_map)),
            'rarity': e.get('rarity', ''),
        }
        normalized_entities.append(ne)

    # Normalize relationships
    normalized_rels = []
    for r in relationships:
        nr = {
            'source': r.get('source', ''),
            'target': r.get('target', ''),
            'relation': r.get('relation', r.get('type', '认识')),
            'type': r.get('type', 'social'),
            'weight': r.get('weight', 1),
            'evidence': r.get('evidence', ''),
        }
        normalized_rels.append(nr)

    return {'entities': normalized_entities, 'relationships': normalized_rels}


async def process_batch(novel_id: int):
    """Background task: process all unprocessed chapters."""
    db = await get_standalone_db()
    try:
        # Get unprocessed chapters
        cursor = await db.execute(
            "SELECT chapter_no, content FROM chapters WHERE novel_id = ? AND chapter_no NOT IN (SELECT chapter_no FROM chapter_graphs WHERE novel_id = ? AND status = 'done') ORDER BY chapter_no",
            (novel_id, novel_id)
        )
        chapters = await cursor.fetchall()
        
        if not chapters:
            return
        
        total = len(chapters)
        extractor = GraphExtractor()
        
        # Process in chunks of CHUNK_SIZE
        for i in range(0, total, CHUNK_SIZE):
            chunk = chapters[i:i+CHUNK_SIZE]
            chunk_text = "\n\n".join(f"第{ch[0]}章\n{ch[1]}" for ch in chunk if ch[1])
            
            if not chunk_text.strip():
                continue
            
            # Extract
            try:
                result = await extractor.extract(chunk_text)
                entities = result.get("entities", [])
                relationships = result.get("relationships", [])
            except Exception as e:
                entities = []
                relationships = []
            
            # Write each chapter's graph fragment
            for ch_no, _ in chunk:
                # For simplicity, assign all entities/relationships from the chunk to each chapter
                # In production, you'd do per-chapter extraction
                await db.execute(
                    "INSERT OR REPLACE INTO chapter_graphs (novel_id, chapter_no, entities_json, relationships_json, status) VALUES (?, ?, ?, ?, 'done')",
                    (novel_id, ch_no, json.dumps(entities, ensure_ascii=False), json.dumps(relationships, ensure_ascii=False))
                )
            
            await db.commit()
            
            # Rate limit
            await asyncio.sleep(RATE_LIMIT_DELAY)
    finally:
        await db.close()


async def get_batch_status(novel_id: int) -> Dict:
    """Get batch processing status for a novel."""
    db = await get_standalone_db()
    try:
        # Total chapters
        cursor = await db.execute("SELECT COUNT(*) FROM chapters WHERE novel_id = ?", (novel_id,))
        total = (await cursor.fetchone())[0]
        
        # Processed chapters
        cursor = await db.execute(
            "SELECT COUNT(*) FROM chapter_graphs WHERE novel_id = ? AND status = 'done'",
            (novel_id,))
        processed = (await cursor.fetchone())[0]
        
        return {
            "total": total,
            "processed": processed,
            "percentage": round(processed / max(total, 1) * 100, 1),
            "is_complete": processed >= total,
        }
    finally:
        await db.close()


async def merge_chapter_graphs(novel_id: int) -> Dict:
    """Fast in-memory merge of all chapter graph fragments. No LLM calls."""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT entities_json, relationships_json FROM chapter_graphs WHERE novel_id = ? AND status = 'done'",
            (novel_id,)
        )
        rows = await cursor.fetchall()
        
        if not rows:
            return {"entities": [], "relationships": []}
        
        # Merge all entities
        entity_map = {}  # id -> entity
        for row in rows:
            entities = json.loads(row[0]) if row[0] else []
            for e in entities:
                eid = e.get("name", e.get("id", ""))
                if eid in entity_map:
                    # Merge: keep longest description, merge aliases
                    existing = entity_map[eid]
                    existing_aliases = set(existing.get("aliases", []))
                    existing_aliases.update(e.get("aliases", []))
                    if len(e.get("description", "")) > len(existing.get("description", "")):
                        existing["description"] = e["description"]
                    existing["aliases"] = list(existing_aliases)
                    existing["degree"] = existing.get("degree", 0) + e.get("degree", 0)
                else:
                    entity_map[eid] = dict(e)
        
        # Merge all relationships
        rel_map = {}  # (source, target) -> relationship
        for row in rows:
            rels = json.loads(row[1]) if row[1] else []
            for r in rels:
                key = (r.get("source", ""), r.get("target", ""))
                if key in rel_map:
                    # Keep higher weight
                    if r.get("weight", 0) > rel_map[key].get("weight", 0):
                        rel_map[key] = r
                else:
                    rel_map[key] = dict(r)
        
        return _normalize_for_frontend(list(entity_map.values()), list(rel_map.values()))
    finally:
        await db.close()

"""M2.13 Import Pipeline - orchestrate Scanner → Mapper → Validator → WorldService.

Responsibilities:
- Coordinate import flow
- Transaction boundary (single file)
- Error isolation (file-level)
- ImportReport generation

NOT responsibilities:
- Business mapping rules (EntityMapper)
- Field validation (Validation)
- Database write (WorldService)
"""
from dataclasses import dataclass, field
from pathlib import Path
import sqlite3

from app.world_model.m2_13.vault_scanner import VaultScanner, VaultDocument
from app.world_model.m2_13.entity_mapper import EntityMapper, EntityCreateRequest
from app.world_model.m2_13.validation import ImportValidator, ValidationResult
from app.world_model.m2_13.world_service import WorldService
from app.world_model.schema import SCHEMA_SQL, SEED_MAIN_BRANCH_SQL


@dataclass
class ImportReport:
    """Import audit report."""
    total_files: int = 0
    processed_files: int = 0
    created_entities: int = 0
    updated_entities: int = 0
    created_relationships: int = 0
    skipped_files: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class ImportPipeline:
    """Coordinates Vault import flow.

    Flow:
        VaultScanner → EntityMapper → ImportValidator → WorldService
    """

    def __init__(self, vault_path: str, novel_id: str, db_path: str):
        self.vault_path = vault_path
        self.novel_id = novel_id
        self.db_path = db_path
        self.scanner = VaultScanner(vault_path)
        self.mapper = EntityMapper()
        self.validator = ImportValidator()
        self.world_service = WorldService(novel_id=novel_id, db_path=db_path)
        self._ensure_schema()

    def import_vault(self) -> ImportReport:
        """Import all Markdown files from Vault.

        Returns:
            ImportReport with statistics and errors.
        """
        report = ImportReport()

        # 1. Scan Vault
        documents = self.scanner.scan()
        report.total_files = len(documents)

        # 2. Two-pass import:
        #    Pass 1: Create all entities
        #    Pass 2: Process wikilinks (after all entities exist)
        requests: list[tuple[VaultDocument, EntityCreateRequest]] = []

        # Pass 1: Map, Validate, Create Entities
        for doc in documents:
            try:
                # 空笔记（无 frontmatter、正文空白）不建实体：否则会按文件名
                # 生成垃圾实体（如 bad.md → 角色「bad」），明示跳过进 errors。
                body = doc.content
                if body.startswith("---"):
                    parts = body.split("---", 2)
                    body = parts[2] if len(parts) > 2 else ""
                if not doc.frontmatter and not body.strip():
                    report.errors.append(f"{doc.relative_path}: 空笔记，已跳过")
                    report.skipped_files += 1
                    continue
                req = self.mapper.map_to_entity_create_request(doc)
                val_result = self.validator.validate_entity(req)
                if not val_result.valid:
                    report.errors.append(
                        f"{doc.relative_path}: {'; '.join(val_result.errors)}"
                    )
                    report.skipped_files += 1
                    continue
                self._upsert_entity(req, report)
                requests.append((doc, req))
            except Exception as e:
                report.errors.append(f"{doc.relative_path}: {e}")
                report.skipped_files += 1

        # Pass 2: Process Wikilinks (all entities now exist)
        for doc, req in requests:
            try:
                self._process_wikilinks(req, report)
                report.processed_files += 1
            except Exception as e:
                report.errors.append(f"{doc.relative_path}: wikilink error: {e}")

        return report

    def _ensure_schema(self) -> None:
        """Initialize database schema if tables don't exist."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.executescript(SCHEMA_SQL)
            conn.execute(SEED_MAIN_BRANCH_SQL)

    def _import_single_document(self, doc: VaultDocument, report: ImportReport) -> None:
        """Import single document with error isolation.

        Transaction boundary: single file.
        """
        try:
            # 2.1 Map to EntityCreateRequest
            req = self.mapper.map_to_entity_create_request(doc)

            # 2.2 Validate
            val_result = self.validator.validate_entity(req)
            if not val_result.valid:
                report.errors.append(
                    f"{doc.relative_path}: {'; '.join(val_result.errors)}"
                )
                report.skipped_files += 1
                return

            # 2.3 Create or Update Entity
            is_update = self._upsert_entity(req, report)

            # 2.4 Process wikilinks (create relationships)
            self._process_wikilinks(req, report)

            report.processed_files += 1

        except Exception as e:
            report.errors.append(f"{doc.relative_path}: {e}")
            report.skipped_files += 1

    def _upsert_entity(self, req: EntityCreateRequest, report: ImportReport) -> bool:
        """Create or update Entity.

        Returns:
            True if updated, False if created.
        """
        # Check if entity already exists (by id or name+type)
        existing = None
        if req.entity_id:
            existing = self.world_service.find_entity(name=req.name, entity_type=req.entity_type)
        else:
            existing = self.world_service.find_entity(name=req.name, entity_type=req.entity_type)

        if existing is not None:
            # Update
            self.world_service.upsert_entity(
                name=req.name,
                entity_type=req.entity_type,
                attributes=req.attributes,
            )
            report.updated_entities += 1
            return True
        else:
            # Create
            self.world_service.create_entity(
                name=req.name,
                entity_type=req.entity_type,
                attributes=req.attributes,
                entity_id=req.entity_id,
            )
            report.created_entities += 1
            return False

    def _process_wikilinks(self, req: EntityCreateRequest, report: ImportReport) -> None:
        """Process wikilinks and create relationships.

        MVP: Only supports [[target]] format.
        Target must exist in World Model (by name lookup).
        """
        if not req.wikilinks:
            return

        # Get source entity ID
        source_entity = self.world_service.find_entity(
            name=req.name, entity_type=req.entity_type
        )
        if source_entity is None:
            return

        for target_name in req.wikilinks:
            # Validate relationship candidate
            val_result = self.validator.validate_relationship_candidate(
                source_id=source_entity.id,
                target_id=target_name,  # Will be resolved below
            )
            if not val_result.valid:
                # Self-link or empty target → skip with warning
                report.warnings.append(
                    f"{req.source_file}: wikilink '{target_name}' skipped: {'; '.join(val_result.errors)}"
                )
                continue

            # Resolve target entity by name
            target_entity = self.world_service.find_entity(name=target_name)
            if target_entity is None:
                report.warnings.append(
                    f"{req.source_file}: wikilink target '{target_name}' not found, skipped"
                )
                continue

            # Validate with resolved target_id
            val_result = self.validator.validate_relationship_candidate(
                source_id=source_entity.id,
                target_id=target_entity.id,
            )
            if not val_result.valid:
                report.warnings.append(
                    f"{req.source_file}: wikilink '{target_name}' skipped: {'; '.join(val_result.errors)}"
                )
                continue

            # Check for duplicate relationship
            existing_rel = self.world_service.find_relationship(
                source_id=source_entity.id,
                target_id=target_entity.id,
            )
            if existing_rel is not None:
                continue  # Skip duplicate

            # Create relationship
            self.world_service.create_relationship(
                source_id=source_entity.id,
                target_id=target_entity.id,
                relation_type="unknown",
            )
            report.created_relationships += 1

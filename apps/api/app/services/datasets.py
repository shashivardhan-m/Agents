"""Dataset service: datasets, immutable versions, items, content hashing, import/export."""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.models import Dataset, DatasetItem, DatasetVersion
from app.services.evaluation import canonical_item_hash


def item_to_hashable(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "external_id": item.get("external_id"),
        "input_text": item.get("input_text") or item.get("input"),
        "expected_output": item.get("expected_output") or item.get("expected"),
        "actual_output": item.get("actual_output") or item.get("output"),
        "context_text": item.get("context_text") or item.get("context"),
        "contexts": item.get("contexts"),
        "tags": item.get("tags"),
        "metadata": item.get("metadata"),
    }


def compute_dataset_hash(items: list[dict[str, Any]]) -> str:
    return canonical_item_hash([item_to_hashable(i) for i in items])


class DatasetService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_dataset(
        self,
        *,
        org_id: str,
        project_id: str,
        created_by: str | None,
        name: str,
        description: str | None,
        kind: str,
    ) -> Dataset:
        existing = (
            await self.db.execute(
                select(Dataset).where(Dataset.project_id == str(project_id), Dataset.name == name)
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(f"Dataset named '{name}' already exists in this project")
        ds = Dataset(
            id=str(uuid.uuid4()),
            org_id=str(org_id),
            project_id=str(project_id),
            name=name,
            description=description,
            kind=kind,
            created_by=str(created_by) if created_by else None,
        )
        self.db.add(ds)
        await self.db.flush()
        return ds

    async def get_dataset(self, project_id: str, dataset_id: str) -> Dataset:
        ds = (
            await self.db.execute(
                select(Dataset).where(
                    Dataset.id == dataset_id, Dataset.project_id == str(project_id)
                )
            )
        ).scalar_one_or_none()
        if ds is None:
            raise NotFoundError("Dataset not found")
        return ds

    async def list_datasets(self, project_id: str) -> list[Dataset]:
        rows = (
            (
                await self.db.execute(
                    select(Dataset)
                    .where(Dataset.project_id == str(project_id))
                    .order_by(Dataset.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def create_version(
        self,
        *,
        dataset: Dataset,
        created_by: str | None,
        items: list[dict[str, Any]],
        status: str = "ready",
    ) -> DatasetVersion:
        max_version = (
            await self.db.execute(
                select(func.max(DatasetVersion.version)).where(
                    DatasetVersion.dataset_id == dataset.id
                )
            )
        ).scalar_one()
        next_version = int(max_version or 0) + 1
        version = DatasetVersion(
            id=str(uuid.uuid4()),
            dataset_id=dataset.id,
            version=next_version,
            status=status,
            item_count=len(items),
            content_hash=compute_dataset_hash(items),
            created_by=str(created_by) if created_by else None,
        )
        self.db.add(version)
        await self.db.flush()
        for raw in items:
            meta = raw.get("metadata") or {}
            if not isinstance(meta, dict):
                meta = {"value": meta}
            # top-level completion criteria / tool calls ride along in metadata
            for key in (
                "completion_criteria",
                "criteria",
                "tool_calls",
                "actual_tool_calls",
                "expected_tool_calls",
            ):
                if raw.get(key) is not None:
                    meta[key] = raw.get(key)
            self.db.add(
                DatasetItem(
                    id=str(uuid.uuid4()),
                    dataset_id=dataset.id,
                    version_id=version.id,
                    external_id=raw.get("external_id"),
                    input_text=raw.get("input_text") or raw.get("input") or raw.get("question"),
                    expected_output=raw.get("expected_output") or raw.get("expected"),
                    actual_output=raw.get("actual_output")
                    or raw.get("output")
                    or raw.get("answer"),
                    context_text=raw.get("context_text") or raw.get("context"),
                    contexts=raw.get("contexts"),
                    tags=raw.get("tags"),
                    item_metadata=meta or None,
                )
            )
        await self.db.flush()
        return version

    async def get_version(self, project_id: str, version_id: str) -> DatasetVersion:
        ds_ids = select(Dataset.id).where(Dataset.project_id == str(project_id))
        ver = (
            await self.db.execute(
                select(DatasetVersion).where(
                    DatasetVersion.id == version_id, DatasetVersion.dataset_id.in_(ds_ids)
                )
            )
        ).scalar_one_or_none()
        if ver is None:
            raise NotFoundError("Dataset version not found")
        return ver

    async def list_versions(self, project_id: str, dataset_id: str) -> list[DatasetVersion]:
        await self.get_dataset(project_id, dataset_id)
        rows = (
            (
                await self.db.execute(
                    select(DatasetVersion)
                    .where(DatasetVersion.dataset_id == dataset_id)
                    .order_by(DatasetVersion.version.desc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def list_items(
        self, project_id: str, version_id: str, *, limit: int = 100, offset: int = 0
    ) -> tuple[list[DatasetItem], int]:
        await self.get_version(project_id, version_id)
        total = int(
            (
                await self.db.execute(
                    select(func.count(DatasetItem.id)).where(DatasetItem.version_id == version_id)
                )
            ).scalar_one()
            or 0
        )
        rows = (
            (
                await self.db.execute(
                    select(DatasetItem)
                    .where(DatasetItem.version_id == version_id)
                    .order_by(DatasetItem.created_at, DatasetItem.id)
                    .limit(limit)
                    .offset(offset)
                )
            )
            .scalars()
            .all()
        )
        return list(rows), total

    async def delete_dataset(self, project_id: str, dataset_id: str) -> None:
        ds = await self.get_dataset(project_id, dataset_id)
        ds.updated_at = datetime.now(UTC)
        await self.db.delete(ds)
        await self.db.flush()

    # Import/Export functionality

    async def import_items(
        self,
        *,
        project_id: str,
        dataset_id: str,
        file_content: bytes,
        format: str,  # csv, json, jsonl
        created_by: str | None,
        external_id_field: str = "external_id",
        max_items: int = 10000,
    ) -> tuple[DatasetVersion, list[str]]:
        """Import items from file, create new version."""
        ds = await self.get_dataset(project_id, dataset_id)

        # Parse file based on format
        items = []
        errors = []

        text = file_content.decode("utf-8")

        if format == "jsonl":
            for i, line in enumerate(text.strip().split("\n")):
                if i >= max_items:
                    errors.append(f"Max items ({max_items}) reached, stopping")
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    items.append(json.loads(line))
                except json.JSONDecodeError as e:
                    errors.append(f"Line {i + 1}: Invalid JSON - {e}")

        elif format == "json":
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    items = parsed[:max_items]
                    if len(parsed) > max_items:
                        errors.append(f"Truncated to {max_items} items")
                else:
                    items = [parsed]
            except json.JSONDecodeError as e:
                errors.append(f"Invalid JSON: {e}")

        elif format == "csv":
            try:
                reader = csv.DictReader(io.StringIO(text))
                for i, row in enumerate(reader):
                    if i >= max_items:
                        errors.append(f"Max items ({max_items}) reached, stopping")
                        break
                    # Convert empty strings to None
                    items.append({k: (v if v != "" else None) for k, v in row.items()})
            except Exception as e:
                errors.append(f"CSV parsing error: {e}")
        else:
            raise ValidationError(f"Unsupported format: {format}. Use csv, json, or jsonl")

        # Validate items have required fields
        valid_items = []
        for i, item in enumerate(items):
            if not any(
                item.get(f)
                for f in [
                    "input_text",
                    "input",
                    "question",
                    "expected_output",
                    "expected",
                    "actual_output",
                    "output",
                    "answer",
                ]
            ):
                errors.append(
                    f"Item {i}: Missing required fields (input_text/expected_output/actual_output)"
                )
                continue
            valid_items.append(item)

        if not valid_items:
            raise ValidationError(f"No valid items to import. Errors: {errors}")

        # Create version
        version = await self.create_version(
            dataset=ds,
            created_by=created_by,
            items=valid_items,
            status="ready",
        )

        return version, errors

    async def export_version(
        self,
        *,
        project_id: str,
        version_id: str,
        format: str,  # csv, json, jsonl
        limit: int | None = None,
    ) -> bytes:
        """Export version items to file format."""
        await self.get_version(project_id, version_id)
        items, _ = await self.list_items(project_id, version_id, limit=limit or 100000, offset=0)

        # Convert to dict
        data = []
        for item in items:
            data.append(
                {
                    "id": item.id,
                    "external_id": item.external_id,
                    "input_text": item.input_text,
                    "expected_output": item.expected_output,
                    "actual_output": item.actual_output,
                    "context_text": item.context_text,
                    "contexts": item.contexts,
                    "tags": item.tags,
                    "metadata": item.item_metadata,
                    "created_at": item.created_at.isoformat() if item.created_at else None,
                }
            )

        if format == "jsonl":
            lines = [json.dumps(row, ensure_ascii=False) for row in data]
            return "\n".join(lines).encode("utf-8")
        elif format == "json":
            return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        elif format == "csv":
            if not data:
                return b""
            output = io.StringIO()
            fieldnames = list(data[0].keys())
            writer = csv.DictWriter(output, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(data)
            return output.getvalue().encode("utf-8")
        else:
            raise ValidationError(f"Unsupported export format: {format}")

    async def search_items(
        self,
        *,
        project_id: str,
        version_id: str,
        query: str | None = None,
        tags: list[str] | None = None,
        has_expected: bool | None = None,
        has_actual: bool | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[DatasetItem], int]:
        """Search/filter dataset items."""
        await self.get_version(project_id, version_id)

        stmt = select(DatasetItem).where(DatasetItem.version_id == version_id)

        if query:
            # Search in input_text, expected_output, actual_output
            query_lower = f"%{query.lower()}%"
            stmt = stmt.where(
                (DatasetItem.input_text.ilike(query_lower))
                | (DatasetItem.expected_output.ilike(query_lower))
                | (DatasetItem.actual_output.ilike(query_lower))
            )

        if tags:
            for tag in tags:
                stmt = stmt.where(DatasetItem.tags.contains([tag]))

        if has_expected is not None:
            if has_expected:
                stmt = stmt.where(DatasetItem.expected_output.is_not(None))
            else:
                stmt = stmt.where(DatasetItem.expected_output.is_(None))

        if has_actual is not None:
            if has_actual:
                stmt = stmt.where(DatasetItem.actual_output.is_not(None))
            else:
                stmt = stmt.where(DatasetItem.actual_output.is_(None))

        total = int(
            (await self.db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
            or 0
        )

        stmt = stmt.order_by(DatasetItem.created_at, DatasetItem.id).limit(limit).offset(offset)
        rows = (await self.db.execute(stmt)).scalars().all()
        return list(rows), total

    async def verify_version_hash(self, project_id: str, version_id: str) -> bool:
        """Verify content hash matches current items."""
        ver = await self.get_version(project_id, version_id)
        items, _ = await self.list_items(project_id, version_id, limit=100000)

        current_items = []
        for item in items:
            current_items.append(
                item_to_hashable(
                    {
                        "external_id": item.external_id,
                        "input_text": item.input_text,
                        "expected_output": item.expected_output,
                        "actual_output": item.actual_output,
                        "context_text": item.context_text,
                        "contexts": item.contexts,
                        "tags": item.tags,
                        "metadata": item.item_metadata,
                    }
                )
            )

        current_hash = compute_dataset_hash(current_items)
        return current_hash == ver.content_hash

    async def get_version_diff(
        self, project_id: str, version_a_id: str, version_b_id: str
    ) -> dict[str, Any]:
        """Compare two dataset versions."""
        ver_a = await self.get_version(project_id, version_a_id)
        ver_b = await self.get_version(project_id, version_b_id)

        items_a, _ = await self.list_items(project_id, version_a_id, limit=100000)
        items_b, _ = await self.list_items(project_id, version_b_id, limit=100000)

        # Index by external_id or position
        map_a = {item.external_id or f"idx_{i}": item for i, item in enumerate(items_a)}
        map_b = {item.external_id or f"idx_{i}": item for i, item in enumerate(items_b)}

        keys_a = set(map_a.keys())
        keys_b = set(map_b.keys())

        added = keys_b - keys_a
        removed = keys_a - keys_b
        common = keys_a & keys_b

        modified = []
        for key in common:
            a = map_a[key]
            b = map_b[key]
            if (
                a.item_metadata != b.item_metadata
                or a.input_text != b.input_text
                or a.expected_output != b.expected_output
                or a.actual_output != b.actual_output
            ):
                modified.append(key)

        return {
            "version_a": {"id": ver_a.id, "version": ver_a.version, "hash": ver_a.content_hash},
            "version_b": {"id": ver_b.id, "version": ver_b.version, "hash": ver_b.content_hash},
            "added": list(added),
            "removed": list(removed),
            "modified": modified,
            "unchanged": len(common) - len(modified),
        }

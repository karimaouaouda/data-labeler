from __future__ import annotations

import json
from pathlib import Path
from threading import RLock
from typing import Any, Protocol

from sqlalchemy import ForeignKey, JSON, String, create_engine, func, or_, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship


NO_CLASS_FILTER = "__no_class__"


def _record_has_no_class(record: dict[str, Any]) -> bool:
    value = record.get("values", {}).get("category")
    return value is None or str(value).strip() == ""


def _filter_by_category(
    records: list[dict[str, Any]], category: str | None
) -> list[dict[str, Any]]:
    if not category:
        return records
    if category == NO_CLASS_FILTER:
        return [record for record in records if _record_has_no_class(record)]
    return [
        record
        for record in records
        if record.get("values", {}).get("category") == category
    ]


class Storage(Protocol):
    def create(self, record: dict[str, Any]) -> dict[str, Any]: ...

    def update(
        self, record_id: str, values: dict[str, Any], schema_version: int
    ) -> dict[str, Any] | None: ...

    def list(
        self, limit: int = 200, offset: int = 0, category: str | None = None
    ) -> list[dict[str, Any]]: ...

    def get(self, record_id: str) -> dict[str, Any] | None: ...

    def count(self, category: str | None = None) -> int: ...

    def delete(self, record_id: str) -> bool: ...


class JsonStorage:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        if not self.path.exists():
            self._write([])

    def _read(self) -> list[dict[str, Any]]:
        try:
            content = self.path.read_text(encoding="utf-8").strip()
            return json.loads(content) if content else []
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid JSON storage file: {self.path}") from exc

    def _write(self, records: list[dict[str, Any]]) -> None:
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(records, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(self.path)

    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            records = self._read()
            records.append(record)
            self._write(records)
        return record

    def update(
        self, record_id: str, values: dict[str, Any], schema_version: int
    ) -> dict[str, Any] | None:
        with self._lock:
            records = self._read()
            for record in records:
                if record["id"] == record_id:
                    record["values"] = values
                    record["schema_version"] = schema_version
                    self._write(records)
                    return record
        return None

    def list(
        self, limit: int = 200, offset: int = 0, category: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            records = self._read()
        records = _filter_by_category(records, category)
        records.reverse()
        return records[offset : offset + limit]

    def get(self, record_id: str) -> dict[str, Any] | None:
        with self._lock:
            return next(
                (record for record in self._read() if record["id"] == record_id),
                None,
            )

    def count(self, category: str | None = None) -> int:
        with self._lock:
            records = self._read()
        return len(_filter_by_category(records, category))

    def delete(self, record_id: str) -> bool:
        with self._lock:
            records = self._read()
            filtered = [record for record in records if record["id"] != record_id]
            if len(filtered) == len(records):
                return False
            self._write(filtered)
            return True


class Base(DeclarativeBase):
    pass


class DatasetRecord(Base):
    __tablename__ = "dataset_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[str] = mapped_column(String(40), index=True)
    dataset_name: Mapped[str] = mapped_column(String(191), index=True)
    schema_version: Mapped[int]
    values: Mapped[dict[str, Any]] = mapped_column(JSON)
    images: Mapped[list["DatasetImage"]] = relationship(
        back_populates="record", cascade="all, delete-orphan", lazy="selectin"
    )


class DatasetImage(Base):
    __tablename__ = "dataset_images"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    record_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_records.id", ondelete="CASCADE"), index=True
    )
    field_name: Mapped[str] = mapped_column(String(191))
    original_name: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(String(500))
    url: Mapped[str] = mapped_column(String(500))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]
    width: Mapped[int]
    height: Mapped[int]
    record: Mapped[DatasetRecord] = relationship(back_populates="images")


def _model_to_record(model: DatasetRecord) -> dict[str, Any]:
    return {
        "id": model.id,
        "created_at": model.created_at,
        "dataset": model.dataset_name,
        "schema_version": model.schema_version,
        "values": model.values,
        "images": {
            image.field_name: {
                "id": image.id,
                "original_name": image.original_name,
                "path": image.path,
                "url": image.url,
                "content_type": image.content_type,
                "size_bytes": image.size_bytes,
                "width": image.width,
                "height": image.height,
            }
            for image in model.images
        },
    }


class MySQLStorage:
    def __init__(self, database_url: str) -> None:
        self.engine = create_engine(database_url, pool_pre_ping=True)
        Base.metadata.create_all(self.engine)

    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        model = DatasetRecord(
            id=record["id"],
            created_at=record["created_at"],
            dataset_name=record["dataset"],
            schema_version=record["schema_version"],
            values=record["values"],
        )
        for field_name, image in record["images"].items():
            model.images.append(
                DatasetImage(
                    id=image["id"],
                    field_name=field_name,
                    original_name=image["original_name"],
                    path=image["path"],
                    url=image["url"],
                    content_type=image["content_type"],
                    size_bytes=image["size_bytes"],
                    width=image["width"],
                    height=image["height"],
                )
            )
        with Session(self.engine) as session:
            session.add(model)
            session.commit()
        return record

    def update(
        self, record_id: str, values: dict[str, Any], schema_version: int
    ) -> dict[str, Any] | None:
        with Session(self.engine, expire_on_commit=False) as session:
            model = session.get(DatasetRecord, record_id)
            if not model:
                return None
            model.values = dict(values)
            model.schema_version = schema_version
            session.commit()
            return _model_to_record(model)

    def list(
        self, limit: int = 200, offset: int = 0, category: str | None = None
    ) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            query = select(DatasetRecord).order_by(DatasetRecord.created_at.desc())
            if category == NO_CLASS_FILTER:
                category_value = DatasetRecord.values["category"].as_string()
                query = query.where(
                    or_(category_value.is_(None), category_value == "")
                )
            elif category:
                query = query.where(
                    DatasetRecord.values["category"].as_string() == category
                )
            models = session.scalars(query.limit(limit).offset(offset)).all()
            return [_model_to_record(model) for model in models]

    def get(self, record_id: str) -> dict[str, Any] | None:
        with Session(self.engine) as session:
            model = session.get(DatasetRecord, record_id)
            return _model_to_record(model) if model else None

    def count(self, category: str | None = None) -> int:
        with Session(self.engine) as session:
            query = select(func.count(DatasetRecord.id))
            if category == NO_CLASS_FILTER:
                category_value = DatasetRecord.values["category"].as_string()
                query = query.where(
                    or_(category_value.is_(None), category_value == "")
                )
            elif category:
                query = query.where(
                    DatasetRecord.values["category"].as_string() == category
                )
            return int(session.scalar(query) or 0)

    def delete(self, record_id: str) -> bool:
        with Session(self.engine) as session:
            model = session.get(DatasetRecord, record_id)
            if not model:
                return False
            session.delete(model)
            session.commit()
            return True


class StorageRegistry:
    def __init__(self) -> None:
        self._lock = RLock()
        self._signature: tuple[str, str] | None = None
        self._storage: Storage | None = None

    def get(self, settings: dict[str, Any]) -> Storage:
        storage_settings = settings["storage"]
        backend = storage_settings["backend"]
        target = (
            storage_settings["json_path"]
            if backend == "json"
            else storage_settings["database_url"]
        )
        signature = (backend, target)
        with self._lock:
            if self._storage is None or signature != self._signature:
                self._storage = (
                    JsonStorage(target)
                    if backend == "json"
                    else MySQLStorage(target)
                )
                self._signature = signature
            return self._storage

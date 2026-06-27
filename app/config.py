from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from threading import RLock
from typing import Any

import yaml


FIELD_TYPES = {
    "image",
    "text",
    "textarea",
    "number",
    "select",
    "multiselect",
    "checkbox",
    "date",
    "datetime",
}
FIELD_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


class ConfigurationError(ValueError):
    pass


class ConfigStore:
    def __init__(self, path: Path | str | None = None) -> None:
        default_path = Path(__file__).resolve().parent.parent / "config.yaml"
        self.path = Path(path or os.getenv("DATASET_CONFIG", default_path)).resolve()
        self._lock = RLock()
        self._mtime_ns: int | None = None
        self._settings: dict[str, Any] | None = None

    def get(self) -> dict[str, Any]:
        with self._lock:
            try:
                mtime_ns = self.path.stat().st_mtime_ns
            except FileNotFoundError as exc:
                raise ConfigurationError(f"Configuration file not found: {self.path}") from exc

            if self._settings is None or self._mtime_ns != mtime_ns:
                self._settings = self._load()
                self._mtime_ns = mtime_ns
            return copy.deepcopy(self._settings)

    def _load(self) -> dict[str, Any]:
        raw = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise ConfigurationError("config.yaml must contain a mapping.")

        settings = {
            "app": {
                "title": raw.get("app", {}).get("title", "Dataset Capture"),
                "subtitle": raw.get("app", {}).get(
                    "subtitle", "Capture images and structured annotations."
                ),
            },
            "dataset": {
                "name": raw.get("dataset", {}).get("name", "dataset"),
                "schema_version": int(raw.get("dataset", {}).get("schema_version", 1)),
            },
            "storage": self._normalize_storage(raw.get("storage", {})),
            "uploads": {
                "max_image_mb": float(raw.get("uploads", {}).get("max_image_mb", 15)),
                "allowed_formats": [
                    str(item).upper()
                    for item in raw.get("uploads", {}).get(
                        "allowed_formats", ["JPEG", "PNG", "WEBP"]
                    )
                ],
            },
            "fields": self._normalize_fields(raw.get("fields", [])),
        }
        return settings

    def _normalize_storage(self, storage: dict[str, Any]) -> dict[str, Any]:
        backend = os.getenv("DATASET_STORAGE_BACKEND", storage.get("backend", "json")).lower()
        if backend not in {"json", "mysql"}:
            raise ConfigurationError("storage.backend must be either 'json' or 'mysql'.")

        base_dir = self.path.parent
        json_path = Path(
            os.getenv("DATASET_JSON_PATH", storage.get("json_path", "data/records.json"))
        )
        media_dir = Path(storage.get("media_dir", "data/images"))
        if not json_path.is_absolute():
            json_path = base_dir / json_path
        if not media_dir.is_absolute():
            media_dir = base_dir / media_dir

        database_url = os.getenv(
            "DATASET_DATABASE_URL", storage.get("database_url", "")
        )
        if backend == "mysql" and not database_url:
            raise ConfigurationError(
                "storage.database_url or DATASET_DATABASE_URL is required for MySQL."
            )

        return {
            "backend": backend,
            "json_path": str(json_path.resolve()),
            "media_dir": str(media_dir.resolve()),
            "database_url": database_url,
        }

    def _normalize_fields(self, fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not isinstance(fields, list) or not fields:
            raise ConfigurationError("At least one field must be configured.")

        names: set[str] = set()
        normalized: list[dict[str, Any]] = []
        for index, field in enumerate(fields):
            if not isinstance(field, dict):
                raise ConfigurationError(f"Field #{index + 1} must be a mapping.")

            name = str(field.get("name", "")).strip()
            field_type = str(field.get("type", "text")).lower()
            if not FIELD_NAME_PATTERN.match(name):
                raise ConfigurationError(
                    f"Invalid field name '{name}'. Use letters, numbers, and underscores."
                )
            if name in names:
                raise ConfigurationError(f"Duplicate field name: {name}")
            if field_type not in FIELD_TYPES:
                raise ConfigurationError(
                    f"Unsupported type '{field_type}' for field '{name}'."
                )

            item = dict(field)
            item["name"] = name
            item["type"] = field_type
            item["label"] = str(field.get("label", name.replace("_", " ").title()))
            item["required"] = bool(field.get("required", False))
            if "default" in field or "default_value" in field:
                if field_type == "image":
                    raise ConfigurationError(
                        f"Image field '{name}' cannot have a default value."
                    )
                item["default"] = field.get("default", field.get("default_value"))

            if field_type in {"select", "multiselect"}:
                options = []
                for option in field.get("options", []):
                    if isinstance(option, dict):
                        value = str(option.get("value", ""))
                        label = str(option.get("label", value))
                    else:
                        value = str(option)
                        label = value.replace("_", " ").title()
                    options.append({"value": value, "label": label})
                if not options:
                    raise ConfigurationError(f"Field '{name}' requires options.")
                item["options"] = options
                allowed = {option["value"] for option in options}
                if "default" in item:
                    if field_type == "select":
                        item["default"] = str(item["default"])
                        if item["default"] not in allowed:
                            raise ConfigurationError(
                                f"Default for field '{name}' must match an option."
                            )
                    else:
                        if not isinstance(item["default"], list):
                            raise ConfigurationError(
                                f"Default for multiselect field '{name}' must be a list."
                            )
                        item["default"] = [str(value) for value in item["default"]]
                        if any(value not in allowed for value in item["default"]):
                            raise ConfigurationError(
                                f"Default for field '{name}' contains an invalid option."
                            )

            if field_type == "checkbox" and "default" in item:
                default = item["default"]
                item["default"] = (
                    default
                    if isinstance(default, bool)
                    else str(default).lower() in {"1", "true", "on", "yes"}
                )

            names.add(name)
            normalized.append(item)

        if not any(field["type"] == "image" for field in normalized):
            raise ConfigurationError("Configure at least one image field.")
        return normalized

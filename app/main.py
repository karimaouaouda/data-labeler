from __future__ import annotations

import io
import json
import hashlib
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image
from starlette.datastructures import UploadFile

from .config import ConfigStore, ConfigurationError
from .storage import NO_CLASS_FILTER, StorageRegistry


APP_DIR = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=APP_DIR / "templates")
SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")
FORMAT_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
DEFAULT_RECORDS_PER_PAGE = 24
MAX_RECORDS_PER_PAGE = 96
DUPLICATES_VIEW = "duplicates"


def normalize_category_filter(category: str | None) -> str | None:
    if category is None:
        return None
    category = category.strip()
    return category or None


def normalize_search_query(query: str | None) -> str | None:
    if query is None:
        return None
    query = query.strip()
    return query or None


def normalize_records_view(view: str | None) -> str | None:
    if view is None:
        return None
    view = view.strip().lower()
    return view if view == DUPLICATES_VIEW else None


def record_original_names(record: dict[str, Any]) -> list[str]:
    names: set[str] = set()
    for image in record.get("images", {}).values():
        original_name = str(image.get("original_name", "")).strip()
        if original_name:
            names.add(original_name)
    return sorted(names, key=str.casefold)


def duplicate_original_name_counts(
    records: list[dict[str, Any]],
) -> tuple[dict[str, int], dict[str, str]]:
    counts: dict[str, int] = {}
    display_names: dict[str, str] = {}
    for record in records:
        for name in record_original_names(record):
            key = name.casefold()
            counts[key] = counts.get(key, 0) + 1
            display_names.setdefault(key, name)
    return counts, display_names


def safe_media_path(media_root: Path, stored_path: str) -> Path | None:
    stored_path = stored_path.strip()
    if not stored_path:
        return None
    image_path = (media_root / stored_path).resolve()
    try:
        image_path.relative_to(media_root)
    except ValueError:
        return None
    return image_path


def image_pixel_fingerprint(
    media_root: Path, image_metadata: dict[str, Any]
) -> tuple[str, str] | None:
    stored_path = str(image_metadata.get("path", ""))
    image_path = safe_media_path(media_root, stored_path)
    if not image_path or not image_path.is_file():
        return None

    try:
        with Image.open(image_path) as image:
            matrix = image.convert("RGBA")
            digest = hashlib.sha256()
            digest.update(f"{matrix.width}x{matrix.height}:RGBA:".encode())
            digest.update(matrix.tobytes())
            return digest.hexdigest(), f"{matrix.width}×{matrix.height} px"
    except Exception:
        return None


def duplicate_analysis(
    records: list[dict[str, Any]], media_root: Path
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    media_root = media_root.resolve()
    name_counts, display_names = duplicate_original_name_counts(records)
    pixel_counts: dict[str, int] = {}
    pixel_labels: dict[str, str] = {}
    record_pixel_keys: dict[str, set[str]] = {}

    for record in records:
        pixel_keys: set[str] = set()
        for image in record.get("images", {}).values():
            fingerprint = image_pixel_fingerprint(media_root, image)
            if not fingerprint:
                continue
            key, label = fingerprint
            pixel_keys.add(key)
            pixel_labels.setdefault(key, label)
        record_pixel_keys[record["id"]] = pixel_keys
        for key in pixel_keys:
            pixel_counts[key] = pixel_counts.get(key, 0) + 1

    info: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        groups: list[dict[str, Any]] = [
            {
                "kind": "name",
                "label": "Same original image name",
                "name": f"Same original image name: {display_names[name.casefold()]}",
                "count": name_counts[name.casefold()],
            }
            for name in record_original_names(record)
            if name_counts.get(name.casefold(), 0) > 1
        ]
        groups.extend(
            {
                "kind": "pixels",
                "label": "Same pixel matrix",
                "name": f"Same pixel matrix: {pixel_labels[key]}",
                "count": pixel_counts[key],
            }
            for key in sorted(record_pixel_keys.get(record["id"], set()))
            if pixel_counts.get(key, 0) > 1
        )
        if groups:
            info[record["id"]] = groups

    duplicate_ids = set(info)
    return [record for record in records if record["id"] in duplicate_ids], info


def duplicate_records(
    records: list[dict[str, Any]], media_root: Path
) -> list[dict[str, Any]]:
    duplicates, _ = duplicate_analysis(records, media_root)
    return duplicates


def record_search_text(
    record: dict[str, Any], field_options: dict[str, dict[str, str]]
) -> str:
    parts: list[str] = [
        str(record.get("id", "")),
        str(record.get("created_at", "")),
        str(record.get("dataset", "")),
        json.dumps(record.get("values", {}), ensure_ascii=False, sort_keys=True),
    ]

    for name, value in record.get("values", {}).items():
        options = field_options.get(name)
        if not options:
            continue
        if isinstance(value, list):
            parts.extend(options.get(str(item), str(item)) for item in value)
        elif value is not None:
            parts.append(options.get(str(value), str(value)))

    for image in record.get("images", {}).values():
        parts.append(str(image.get("original_name", "")))
        parts.append(str(image.get("path", "")))

    return " ".join(parts).lower()


def search_records(
    records: list[dict[str, Any]],
    query: str | None,
    field_options: dict[str, dict[str, str]],
) -> list[dict[str, Any]]:
    if not query:
        return records
    query = query.lower()
    return [
        record
        for record in records
        if query in record_search_text(record, field_options)
    ]


def clamp_records_per_page(per_page: int) -> int:
    return min(max(per_page, 1), MAX_RECORDS_PER_PAGE)


def pagination_window(current_page: int, total_pages: int) -> list[int | None]:
    if total_pages <= 7:
        return list(range(1, total_pages + 1))

    pages: set[int] = {1, total_pages}
    for page in range(current_page - 1, current_page + 2):
        if 1 <= page <= total_pages:
            pages.add(page)

    ordered = sorted(pages)
    window: list[int | None] = []
    previous = 0
    for page in ordered:
        if previous and page - previous > 1:
            window.append(None)
        window.append(page)
        previous = page
    return window


def create_app(config_path: Path | str | None = None) -> FastAPI:
    config_store = ConfigStore(config_path)
    storage_registry = StorageRegistry()
    startup_settings = config_store.get()
    media_dir = Path(startup_settings["storage"]["media_dir"])
    media_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(
        title=startup_settings["app"]["title"],
        version="1.0.0",
        description="Configurable, camera-first dataset acquisition and annotation.",
    )
    app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
    app.mount("/media", StaticFiles(directory=media_dir, check_dir=False), name="media")

    def runtime() -> tuple[dict[str, Any], Any]:
        try:
            settings = config_store.get()
            return settings, storage_registry.get(settings)
        except ConfigurationError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    def context(request: Request, active: str) -> dict[str, Any]:
        settings, storage = runtime()
        return {
            "request": request,
            "active": active,
            "settings": settings,
            "record_count": storage.count(),
            "storage_backend": settings["storage"]["backend"],
            "field_labels": {
                field["name"]: field["label"] for field in settings["fields"]
            },
            "field_options": {
                field["name"]: {
                    option["value"]: option["label"] for option in field["options"]
                }
                for field in settings["fields"]
                if field["type"] in {"select", "multiselect"}
            },
            "no_class_filter": NO_CLASS_FILTER,
        }

    @app.get("/", response_class=HTMLResponse)
    async def capture_page(request: Request) -> HTMLResponse:
        page_context = context(request, "capture")
        _, storage = runtime()
        page_context["recent_records"] = storage.list(limit=3)
        return TEMPLATES.TemplateResponse(request, "index.html", page_context)

    @app.get("/records", response_class=HTMLResponse)
    async def records_page(
        request: Request,
        category: str | None = None,
        q: str | None = None,
        view: str | None = None,
        page: int = 1,
        per_page: int = DEFAULT_RECORDS_PER_PAGE,
    ) -> HTMLResponse:
        active_search = normalize_search_query(q)
        active_view = None if active_search else normalize_records_view(view)
        active_duplicates_view = active_view == DUPLICATES_VIEW
        active_category = (
            None
            if active_search or active_duplicates_view
            else normalize_category_filter(category)
        )
        safe_per_page = clamp_records_per_page(per_page)
        page_context = context(request, "records")
        settings, storage = runtime()
        current_media_root = Path(settings["storage"]["media_dir"])
        if active_search:
            search_matches = search_records(
                storage.list(limit=1_000_000),
                active_search,
                page_context["field_options"],
            )
            matching_record_count = len(search_matches)
            duplicate_matches: list[dict[str, Any]] = []
            duplicate_info: dict[str, list[dict[str, Any]]] = {}
        elif active_duplicates_view:
            all_records = storage.list(limit=1_000_000)
            search_matches = []
            duplicate_matches, duplicate_info = duplicate_analysis(
                all_records, current_media_root
            )
            matching_record_count = len(duplicate_matches)
        else:
            search_matches = []
            duplicate_matches = []
            duplicate_info = {}
            matching_record_count = storage.count(category=active_category)
        total_pages = max(1, math.ceil(matching_record_count / safe_per_page))
        current_page = min(max(page, 1), total_pages)
        offset = (current_page - 1) * safe_per_page
        page_context["records"] = (
            search_matches[offset : offset + safe_per_page]
            if active_search
            else duplicate_matches[offset : offset + safe_per_page]
            if active_duplicates_view
            else storage.list(
                limit=safe_per_page,
                offset=offset,
                category=active_category,
            )
        )
        page_context["matching_record_count"] = matching_record_count
        page_context["active_category"] = active_category
        page_context["active_search"] = active_search
        page_context["active_view"] = active_view
        page_context["active_duplicates_view"] = active_duplicates_view
        page_context["duplicates_view"] = DUPLICATES_VIEW
        page_context["duplicate_info_by_record"] = duplicate_info
        category_labels = page_context["field_options"].get("category", {})
        if active_search:
            active_category_label = "Search results"
        elif active_duplicates_view:
            active_category_label = "Duplicate records"
        elif active_category == NO_CLASS_FILTER:
            active_category_label = "No class"
        elif active_category:
            active_category_label = category_labels.get(
                active_category, active_category.replace("_", " ").title()
            )
        else:
            active_category_label = "All records"
        page_context["active_category_label"] = active_category_label
        page_context["default_records_per_page"] = DEFAULT_RECORDS_PER_PAGE

        def records_url(target_page: int, *, include_category: bool = True) -> str:
            params: dict[str, str | int] = {
                "page": target_page,
                "per_page": safe_per_page,
            }
            if include_category and active_category:
                params["category"] = active_category
            if active_view:
                params["view"] = active_view
            if active_search:
                params["q"] = active_search
            return f"/records?{urlencode(params)}"

        start_index = offset + 1 if matching_record_count else 0
        end_index = min(offset + len(page_context["records"]), matching_record_count)
        page_context["pagination"] = {
            "page": current_page,
            "per_page": safe_per_page,
            "total_pages": total_pages,
            "total_count": matching_record_count,
            "start_index": start_index,
            "end_index": end_index,
            "has_previous": current_page > 1,
            "has_next": current_page < total_pages,
            "previous_url": records_url(max(1, current_page - 1)),
            "next_url": records_url(min(total_pages, current_page + 1)),
            "clear_filter_url": records_url(1, include_category=False),
            "pages": [
                {
                    "number": item,
                    "url": records_url(item) if item is not None else None,
                    "is_current": item == current_page,
                }
                for item in pagination_window(current_page, total_pages)
            ],
        }
        return TEMPLATES.TemplateResponse(request, "records.html", page_context)

    @app.get("/api/schema")
    async def schema() -> dict[str, Any]:
        settings, _ = runtime()
        return {
            "dataset": settings["dataset"],
            "fields": settings["fields"],
            "storage_backend": settings["storage"]["backend"],
        }

    @app.get("/api/records")
    async def list_records(
        limit: int = 200,
        offset: int = 0,
        category: str | None = None,
        q: str | None = None,
        view: str | None = None,
    ) -> dict[str, Any]:
        active_search = normalize_search_query(q)
        active_view = None if active_search else normalize_records_view(view)
        active_duplicates_view = active_view == DUPLICATES_VIEW
        active_category = (
            None
            if active_search or active_duplicates_view
            else normalize_category_filter(category)
        )
        settings, storage = runtime()
        safe_limit = min(max(limit, 1), 1000)
        safe_offset = max(offset, 0)
        if active_search:
            field_options = {
                field["name"]: {
                    option["value"]: option["label"] for option in field["options"]
                }
                for field in settings["fields"]
                if field["type"] in {"select", "multiselect"}
            }
            records = search_records(
                storage.list(limit=1_000_000),
                active_search,
                field_options,
            )
            return {
                "items": records[safe_offset : safe_offset + safe_limit],
                "count": len(records),
            }
        if active_duplicates_view:
            records = duplicate_records(
                storage.list(limit=1_000_000),
                Path(settings["storage"]["media_dir"]),
            )
            return {
                "items": records[safe_offset : safe_offset + safe_limit],
                "count": len(records),
            }
        return {
            "items": storage.list(
                limit=safe_limit, offset=safe_offset, category=active_category
            ),
            "count": storage.count(category=active_category),
        }

    @app.get("/api/records/{record_id}")
    async def get_record(record_id: str) -> dict[str, Any]:
        _, storage = runtime()
        record = storage.get(record_id)
        if not record:
            raise HTTPException(status_code=404, detail="Record not found.")
        return record

    @app.post("/api/records", status_code=201)
    async def create_record(request: Request) -> dict[str, Any]:
        settings, storage = runtime()
        form = await request.form()
        record_id = str(uuid4())
        values: dict[str, Any] = {}
        images: dict[str, dict[str, Any]] = {}
        saved_files: list[Path] = []

        try:
            for field in settings["fields"]:
                name = field["name"]
                if field["type"] == "image":
                    upload = form.get(name)
                    if not isinstance(upload, UploadFile) or not upload.filename:
                        if field["required"]:
                            raise HTTPException(
                                status_code=422, detail=f"{field['label']} is required."
                            )
                        continue
                    image_metadata, saved_path = await save_image(
                        upload, field, settings, record_id
                    )
                    images[name] = image_metadata
                    saved_files.append(saved_path)
                else:
                    values[name] = parse_field_value(field, form)

            record = {
                "id": record_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "dataset": settings["dataset"]["name"],
                "schema_version": settings["dataset"]["schema_version"],
                "values": values,
                "images": images,
            }
            storage.create(record)
            return record
        except Exception:
            for path in saved_files:
                path.unlink(missing_ok=True)
            raise

    @app.patch("/api/records/{record_id}")
    async def update_record(record_id: str, request: Request) -> dict[str, Any]:
        settings, storage = runtime()
        record = storage.get(record_id)
        if not record:
            raise HTTPException(status_code=404, detail="Record not found.")

        form = await request.form()
        values = dict(record.get("values", {}))
        for field in settings["fields"]:
            if field["type"] == "image":
                continue
            name = field["name"]
            if name not in form and f"{name}__present" not in form:
                continue
            values[name] = parse_field_value(field, form)

        updated = storage.update(
            record_id,
            values,
            settings["dataset"]["schema_version"],
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Record not found.")
        return updated

    @app.delete("/api/records/{record_id}")
    async def delete_record(record_id: str) -> dict[str, bool]:
        _, storage = runtime()
        record = storage.get(record_id)
        if not record:
            raise HTTPException(status_code=404, detail="Record not found.")
        if not storage.delete(record_id):
            raise HTTPException(status_code=404, detail="Record not found.")

        media_root = media_dir.resolve()
        for image in record.get("images", {}).values():
            stored_path = str(image.get("path", "")).strip()
            image_path = safe_media_path(media_root, stored_path)
            if not image_path:
                continue
            if image_path.is_file():
                image_path.unlink(missing_ok=True)
        return {"deleted": True}

    @app.get("/api/export")
    async def export_records() -> JSONResponse:
        settings, storage = runtime()
        records = storage.list(limit=1_000_000)
        filename = f"{settings['dataset']['name']}.json"
        return JSONResponse(
            content=records,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/health")
    async def health() -> dict[str, Any]:
        settings, storage = runtime()
        return {
            "status": "ok",
            "dataset": settings["dataset"]["name"],
            "storage": settings["storage"]["backend"],
            "records": storage.count(),
        }

    return app


def parse_field_value(field: dict[str, Any], form: Any) -> Any:
    name = field["name"]
    field_type = field["type"]

    if field_type == "checkbox":
        if form.get(f"{name}__present") is not None:
            return str(form.get(name, "")).lower() in {"1", "true", "on", "yes"}
        if form.get(name) is None:
            return bool(field.get("default", False))
        return str(form.get(name)).lower() in {"1", "true", "on", "yes"}
    if field_type == "multiselect":
        raw_values = [str(value) for value in form.getlist(name) if str(value)]
        if (
            not raw_values
            and form.get(name) is None
            and form.get(f"{name}__present") is None
            and "default" in field
        ):
            raw_values = list(field["default"])
        allowed = {option["value"] for option in field["options"]}
        if field["required"] and not raw_values:
            raise HTTPException(status_code=422, detail=f"{field['label']} is required.")
        if any(value not in allowed for value in raw_values):
            raise HTTPException(status_code=422, detail=f"Invalid {field['label']}.")
        return raw_values

    raw_value = form.get(name)
    if raw_value is None and "default" in field:
        raw_value = field["default"]
    value = str(raw_value).strip() if raw_value is not None else ""
    if field["required"] and not value:
        raise HTTPException(status_code=422, detail=f"{field['label']} is required.")
    if not value:
        return None

    if field_type == "number":
        try:
            number = float(value)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=f"{field['label']} must be a number."
            ) from exc
        if "min" in field and number < float(field["min"]):
            raise HTTPException(
                status_code=422,
                detail=f"{field['label']} must be at least {field['min']}.",
            )
        if "max" in field and number > float(field["max"]):
            raise HTTPException(
                status_code=422,
                detail=f"{field['label']} must be at most {field['max']}.",
            )
        return int(number) if number.is_integer() else number

    if field_type == "select":
        allowed = {option["value"] for option in field["options"]}
        if value not in allowed:
            raise HTTPException(status_code=422, detail=f"Invalid {field['label']}.")
    return value


async def save_image(
    upload: UploadFile,
    field: dict[str, Any],
    settings: dict[str, Any],
    record_id: str,
) -> tuple[dict[str, Any], Path]:
    max_bytes = int(settings["uploads"]["max_image_mb"] * 1024 * 1024)
    content = await upload.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"{field['label']} exceeds {settings['uploads']['max_image_mb']:g} MB.",
        )

    try:
        with Image.open(io.BytesIO(content)) as image:
            image.verify()
        with Image.open(io.BytesIO(content)) as image:
            image_format = str(image.format).upper()
            width, height = image.size
    except Exception as exc:
        raise HTTPException(status_code=422, detail="The uploaded file is not a valid image.") from exc

    allowed = settings["uploads"]["allowed_formats"]
    if image_format not in allowed or image_format not in FORMAT_EXTENSIONS:
        raise HTTPException(
            status_code=422,
            detail=f"Image format {image_format} is not allowed. Use {', '.join(allowed)}.",
        )

    media_dir = Path(settings["storage"]["media_dir"])
    media_dir.mkdir(parents=True, exist_ok=True)
    original_name = SAFE_FILENAME.sub("_", Path(upload.filename or "image").name)
    stored_name = (
        f"{record_id}_{field['name']}_{uuid4().hex[:10]}{FORMAT_EXTENSIONS[image_format]}"
    )
    saved_path = media_dir / stored_name
    saved_path.write_bytes(content)

    metadata = {
        "id": str(uuid4()),
        "original_name": original_name,
        "path": stored_name,
        "url": f"/media/{stored_name}",
        "content_type": f"image/{'jpeg' if image_format == 'JPEG' else image_format.lower()}",
        "size_bytes": len(content),
        "width": width,
        "height": height,
    }
    return metadata, saved_path


app = create_app()

from __future__ import annotations

import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image
from starlette.datastructures import UploadFile

from .config import ConfigStore, ConfigurationError
from .storage import StorageRegistry


APP_DIR = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=APP_DIR / "templates")
SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")
FORMAT_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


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
        }

    @app.get("/", response_class=HTMLResponse)
    async def capture_page(request: Request) -> HTMLResponse:
        page_context = context(request, "capture")
        _, storage = runtime()
        page_context["recent_records"] = storage.list(limit=3)
        return TEMPLATES.TemplateResponse(request, "index.html", page_context)

    @app.get("/records", response_class=HTMLResponse)
    async def records_page(request: Request) -> HTMLResponse:
        page_context = context(request, "records")
        _, storage = runtime()
        page_context["records"] = storage.list(limit=500)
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
    async def list_records(limit: int = 200, offset: int = 0) -> dict[str, Any]:
        _, storage = runtime()
        safe_limit = min(max(limit, 1), 1000)
        safe_offset = max(offset, 0)
        return {
            "items": storage.list(limit=safe_limit, offset=safe_offset),
            "count": storage.count(),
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
            image_path = (media_root / image["path"]).resolve()
            if image_path.parent == media_root:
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

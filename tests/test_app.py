from __future__ import annotations

import io
import json
from pathlib import Path

import yaml
from fastapi.testclient import TestClient
from PIL import Image

from app.main import create_app


def make_config(tmp_path: Path) -> Path:
    config = {
        "app": {"title": "Test Capture"},
        "dataset": {"name": "test_dataset", "schema_version": 2},
        "storage": {
            "backend": "json",
            "json_path": str(tmp_path / "records.json"),
            "media_dir": str(tmp_path / "images"),
        },
        "fields": [
            {"name": "image", "label": "Image", "type": "image", "required": True},
            {
                "name": "category",
                "label": "Category",
                "type": "select",
                "required": True,
                "options": ["plastic_bottle", "metal_can", "glass"],
            },
            {
                "name": "mass_g",
                "label": "Mass",
                "type": "number",
                "required": True,
                "min": 0,
            },
            {
                "name": "state",
                "label": "State",
                "type": "select",
                "required": True,
                "default_value": "normal",
                "options": ["normal", "crash", "hollow"],
            },
            {
                "name": "reviewed",
                "label": "Reviewed",
                "type": "checkbox",
                "default": True,
            },
        ],
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return path


def image_bytes() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (32, 24), "#88aa44").save(output, format="JPEG")
    return output.getvalue()


def test_create_list_export_and_delete_record(tmp_path: Path) -> None:
    app = create_app(make_config(tmp_path))
    client = TestClient(app)

    response = client.post(
        "/api/records",
        data={"category": "plastic_bottle", "mass_g": "125.5"},
        files={"image": ("sample.jpg", image_bytes(), "image/jpeg")},
    )
    assert response.status_code == 201
    record = response.json()
    assert record["dataset"] == "test_dataset"
    assert record["schema_version"] == 2
    assert record["values"] == {
        "category": "plastic_bottle",
        "mass_g": 125.5,
        "state": "normal",
        "reviewed": True,
    }
    assert record["images"]["image"]["width"] == 32

    listing = client.get("/api/records").json()
    assert listing["count"] == 1
    assert listing["items"][0]["id"] == record["id"]

    records_page = client.get("/records")
    assert records_page.status_code == 200
    assert record["id"][:8] in records_page.text
    assert "125.5" in records_page.text
    assert f'data-edit-record="{record["id"]}"' in records_page.text

    exported = client.get("/api/export")
    assert exported.status_code == 200
    assert exported.json()[0]["id"] == record["id"]

    deleted = client.delete(f"/api/records/{record['id']}")
    assert deleted.status_code == 200
    assert client.get("/api/records").json()["count"] == 0
    assert not list((tmp_path / "images").iterdir())


def test_rejects_invalid_select_value(tmp_path: Path) -> None:
    client = TestClient(create_app(make_config(tmp_path)))
    response = client.post(
        "/api/records",
        data={
            "category": "plastic_bottle",
            "mass_g": "10",
            "state": "unknown",
        },
        files={"image": ("sample.jpg", image_bytes(), "image/jpeg")},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "Invalid State."
    assert not list((tmp_path / "images").iterdir())


def test_capture_page_renders_configured_fields(tmp_path: Path) -> None:
    client = TestClient(create_app(make_config(tmp_path)))
    response = client.get("/")
    assert response.status_code == 200
    assert 'name="mass_g"' in response.text
    assert 'name="category"' in response.text
    assert 'name="state"' in response.text
    assert '<option value="normal" selected>' in response.text
    assert 'name="reviewed"' in response.text
    assert "checked" in response.text
    assert "Test Capture" in response.text


def test_checked_default_can_be_explicitly_unchecked(tmp_path: Path) -> None:
    client = TestClient(create_app(make_config(tmp_path)))
    response = client.post(
        "/api/records",
        data={
            "category": "plastic_bottle",
            "mass_g": "10",
            "state": "normal",
            "reviewed__present": "1",
        },
        files={"image": ("sample.jpg", image_bytes(), "image/jpeg")},
    )
    assert response.status_code == 201
    assert response.json()["values"]["reviewed"] is False


def test_old_record_can_be_assigned_a_category_and_edited(tmp_path: Path) -> None:
    client = TestClient(create_app(make_config(tmp_path)))
    created = client.post(
        "/api/records",
        data={
            "category": "plastic_bottle",
            "mass_g": "10",
            "state": "normal",
        },
        files={"image": ("sample.jpg", image_bytes(), "image/jpeg")},
    ).json()

    records_path = tmp_path / "records.json"
    stored_records = json.loads(records_path.read_text(encoding="utf-8"))
    stored_records[0]["values"].pop("category")
    records_path.write_text(json.dumps(stored_records), encoding="utf-8")

    records_page = client.get("/records")
    assert records_page.status_code == 200
    assert "Needs category" in records_page.text

    updated = client.patch(
        f"/api/records/{created['id']}",
        data={"category": "metal_can", "mass_g": "12.5"},
    )
    assert updated.status_code == 200
    record = updated.json()
    assert record["values"]["category"] == "metal_can"
    assert record["values"]["mass_g"] == 12.5
    assert record["values"]["state"] == "normal"
    assert record["images"] == created["images"]


def test_edit_rejects_invalid_category(tmp_path: Path) -> None:
    client = TestClient(create_app(make_config(tmp_path)))
    created = client.post(
        "/api/records",
        data={
            "category": "glass",
            "mass_g": "10",
            "state": "normal",
        },
        files={"image": ("sample.jpg", image_bytes(), "image/jpeg")},
    ).json()

    response = client.patch(
        f"/api/records/{created['id']}",
        data={"category": "not_a_category"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "Invalid Category."
    assert client.get(f"/api/records/{created['id']}").json()["values"]["category"] == "glass"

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


def image_bytes(color: str = "#88aa44") -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (32, 24), color).save(output, format="JPEG")
    return output.getvalue()


def create_test_record(
    client: TestClient,
    *,
    category: str = "metal_can",
    mass_g: str = "10",
    filename: str = "sample.jpg",
    color: str = "#88aa44",
) -> dict:
    response = client.post(
        "/api/records",
        data={"category": category, "mass_g": mass_g},
        files={"image": (filename, image_bytes(color), "image/jpeg")},
    )
    assert response.status_code == 201
    return response.json()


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
    assert ">Apply<" not in records_page.text

    exported = client.get("/api/export")
    assert exported.status_code == 200
    assert exported.json()[0]["id"] == record["id"]

    deleted = client.delete(f"/api/records/{record['id']}")
    assert deleted.status_code == 200
    assert client.get("/api/records").json()["count"] == 0
    assert not list((tmp_path / "images").iterdir())


def test_records_can_be_filtered_by_category(tmp_path: Path) -> None:
    client = TestClient(create_app(make_config(tmp_path)))
    plastic = client.post(
        "/api/records",
        data={"category": "plastic_bottle", "mass_g": "10"},
        files={"image": ("plastic.jpg", image_bytes(), "image/jpeg")},
    ).json()
    metal = client.post(
        "/api/records",
        data={"category": "metal_can", "mass_g": "12"},
        files={"image": ("metal.jpg", image_bytes(), "image/jpeg")},
    ).json()
    missing_category = client.post(
        "/api/records",
        data={"category": "glass", "mass_g": "14"},
        files={"image": ("missing.jpg", image_bytes(), "image/jpeg")},
    ).json()
    blank_category = client.post(
        "/api/records",
        data={"category": "glass", "mass_g": "16"},
        files={"image": ("blank.jpg", image_bytes(), "image/jpeg")},
    ).json()

    records_path = tmp_path / "records.json"
    stored_records = json.loads(records_path.read_text(encoding="utf-8"))
    for record in stored_records:
        if record["id"] == missing_category["id"]:
            record["values"].pop("category")
        if record["id"] == blank_category["id"]:
            record["values"]["category"] = ""
    records_path.write_text(json.dumps(stored_records), encoding="utf-8")

    listing = client.get("/api/records", params={"category": "metal_can"}).json()
    assert listing["count"] == 1
    assert listing["items"][0]["id"] == metal["id"]
    assert listing["items"][0]["values"]["category"] == "metal_can"

    records_page = client.get("/records", params={"category": "metal_can"})
    assert records_page.status_code == 200
    assert f'data-edit-record="{metal["id"]}"' in records_page.text
    assert f'data-edit-record="{plastic["id"]}"' not in records_page.text
    assert '<option value="metal_can" selected>' in records_page.text

    no_class_listing = client.get(
        "/api/records", params={"category": "__no_class__"}
    ).json()
    assert no_class_listing["count"] == 2
    assert {record["id"] for record in no_class_listing["items"]} == {
        missing_category["id"],
        blank_category["id"],
    }

    no_class_page = client.get("/records", params={"category": "__no_class__"})
    assert no_class_page.status_code == 200
    assert f'data-edit-record="{missing_category["id"]}"' in no_class_page.text
    assert f'data-edit-record="{blank_category["id"]}"' in no_class_page.text
    assert f'data-edit-record="{metal["id"]}"' not in no_class_page.text
    assert '<option value="__no_class__" selected>' in no_class_page.text
    assert "No class / needs category" in no_class_page.text


def test_records_page_is_paginated_and_preserves_filter(tmp_path: Path) -> None:
    client = TestClient(create_app(make_config(tmp_path)))
    created = [
        create_test_record(client, category="metal_can", mass_g=str(index))
        for index in range(5)
    ]

    response = client.get(
        "/records",
        params={"category": "metal_can", "page": 2, "per_page": 2},
    )
    assert response.status_code == 200
    text = response.text
    assert "Page 2 of 3" in text
    assert "3-4 of 5" in text
    assert f'data-edit-record="{created[2]["id"]}"' in text
    assert f'data-edit-record="{created[1]["id"]}"' in text
    assert f'data-edit-record="{created[4]["id"]}"' not in text
    assert f'data-edit-record="{created[3]["id"]}"' not in text
    assert f'data-edit-record="{created[0]["id"]}"' not in text
    assert 'href="/records?page=1&amp;per_page=2&amp;category=metal_can"' in text
    assert 'href="/records?page=3&amp;per_page=2&amp;category=metal_can"' in text
    assert ">Apply<" not in text
    assert "filter-card-heading" not in text


def test_search_runs_across_all_records_and_clears_category_filter(tmp_path: Path) -> None:
    client = TestClient(create_app(make_config(tmp_path)))
    plastic = create_test_record(client, category="plastic_bottle", mass_g="88")
    metal_one = create_test_record(client, category="metal_can", mass_g="11")
    metal_two = create_test_record(client, category="metal_can", mass_g="22")

    listing = client.get(
        "/api/records",
        params={"category": "plastic_bottle", "q": "metal can", "limit": 5},
    ).json()
    assert listing["count"] == 2
    assert {record["id"] for record in listing["items"]} == {
        metal_one["id"],
        metal_two["id"],
    }

    page = client.get(
        "/records",
        params={
            "category": "plastic_bottle",
            "q": "metal can",
            "page": 1,
            "per_page": 1,
        },
    )
    assert page.status_code == 200
    text = page.text
    assert "Search results" in text
    assert 'value="metal can"' in text
    assert f'data-edit-record="{plastic["id"]}"' not in text
    assert f'data-edit-record="{metal_two["id"]}"' in text
    assert f'data-edit-record="{metal_one["id"]}"' not in text
    assert '<option value="plastic_bottle" selected>' not in text
    assert 'href="/records?page=2&amp;per_page=1&amp;q=metal+can"' in text


def test_duplicate_records_view_and_delete_removes_image_file(tmp_path: Path) -> None:
    client = TestClient(create_app(make_config(tmp_path)))
    duplicate_one = create_test_record(
        client,
        category="plastic_bottle",
        mass_g="31",
        filename="same-name.jpg",
        color="#884444",
    )
    duplicate_two = create_test_record(
        client,
        category="metal_can",
        mass_g="32",
        filename="same-name.jpg",
        color="#448844",
    )
    unique = create_test_record(
        client,
        category="glass",
        mass_g="33",
        filename="unique-name.jpg",
        color="#444488",
    )

    listing = client.get("/api/records", params={"view": "duplicates"}).json()
    assert listing["count"] == 2
    assert {record["id"] for record in listing["items"]} == {
        duplicate_one["id"],
        duplicate_two["id"],
    }

    page = client.get("/records", params={"view": "duplicates"})
    assert page.status_code == 200
    text = page.text
    assert "Duplicate records" in text
    assert "Same original image name" in text
    assert "same-name.jpg" in text
    assert f'data-edit-record="{duplicate_one["id"]}"' in text
    assert f'data-delete-record="{duplicate_one["id"]}"' in text
    assert f'data-edit-record="{duplicate_two["id"]}"' in text
    assert f'data-edit-record="{unique["id"]}"' not in text

    image_path = tmp_path / "images" / duplicate_one["images"]["image"]["path"]
    assert image_path.exists()
    deleted = client.delete(f"/api/records/{duplicate_one['id']}")
    assert deleted.status_code == 200
    assert client.get(f"/api/records/{duplicate_one['id']}").status_code == 404
    assert not image_path.exists()
    assert client.get("/api/records", params={"view": "duplicates"}).json()["count"] == 0


def test_duplicate_records_view_detects_same_pixel_matrix(tmp_path: Path) -> None:
    client = TestClient(create_app(make_config(tmp_path)))
    same_pixels_one = create_test_record(
        client,
        category="plastic_bottle",
        mass_g="41",
        filename="first-name.jpg",
        color="#336699",
    )
    same_pixels_two = create_test_record(
        client,
        category="metal_can",
        mass_g="42",
        filename="second-name.jpg",
        color="#336699",
    )
    unique = create_test_record(
        client,
        category="glass",
        mass_g="43",
        filename="unique-pixels.jpg",
        color="#996633",
    )

    listing = client.get("/api/records", params={"view": "duplicates"}).json()
    assert listing["count"] == 2
    assert {record["id"] for record in listing["items"]} == {
        same_pixels_one["id"],
        same_pixels_two["id"],
    }

    page = client.get("/records", params={"view": "duplicates"})
    assert page.status_code == 200
    text = page.text
    assert "Same pixel matrix" in text
    assert "Same original image name" not in text
    assert f'data-edit-record="{same_pixels_one["id"]}"' in text
    assert f'data-edit-record="{same_pixels_two["id"]}"' in text
    assert f'data-edit-record="{unique["id"]}"' not in text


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

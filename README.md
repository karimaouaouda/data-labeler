# Droven Dataset Capture

A small, camera-first FastAPI tool for acquiring images and structured annotations. The form is generated from `config.yaml`, so fields can be added or changed without editing Python or HTML.

## Quick start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). On a phone connected to the same network, open the computer's LAN IP and port `8000`; camera access normally requires HTTPS except on localhost. The regular **Take or choose photo** button still opens the phone camera through the native file picker.

To make the server reachable on the local network:

```powershell
uvicorn app.main:app --reload --host 0.0.0.0
```

## Configure fields

Edit the `fields` array in `config.yaml`. Each record is stored with the current dataset name, schema version, UTC timestamp, configured values, and image metadata.

Add `default:` or `default_value:` to prefill any non-image field. The same
default is used when that field is omitted from a direct API submission.

Supported field types:

- `image`
- `text`
- `textarea`
- `number`
- `select`
- `multiselect`
- `checkbox`
- `date`
- `datetime`

Example:

```yaml
- name: color
  label: Dominant color
  type: select
  required: true
  default: green
  options:
    - black
    - green
    - transparent

- name: temperature_c
  label: Temperature
  type: number
  min: -20
  max: 100
  step: 0.1
  default: 20
  unit: °C
```

Checkbox and multiselect defaults use the same key:

```yaml
- name: reviewed
  label: Reviewed
  type: checkbox
  default: true

- name: tags
  label: Tags
  type: multiselect
  default: [recyclable, clean]
  options: [recyclable, clean, damaged]
```

For `multiselect`, the default must be a list. For `select`, the default must
match a configured option. Image fields cannot have defaults because browsers
do not allow file inputs to be prefilled.

Field changes are picked up automatically. Restart the server after changing storage paths or the storage backend.

## JSON storage

JSON is the default:

```yaml
storage:
  backend: json
  json_path: data/records.json
  media_dir: data/images
```

The file is an array of records. Image files are stored in `data/images`, and every record contains metadata and a relative path to its image.

## MySQL storage

Create an empty MySQL database, then change:

```yaml
storage:
  backend: mysql
  media_dir: data/images
  database_url: mysql+pymysql://user:password@127.0.0.1:3306/dataset_capture
```

Or keep credentials outside the file:

```powershell
$env:DATASET_STORAGE_BACKEND = "mysql"
$env:DATASET_DATABASE_URL = "mysql+pymysql://user:password@127.0.0.1:3306/dataset_capture"
uvicorn app.main:app --reload
```

Tables are created automatically:

- `dataset_records` stores the annotation values as JSON.
- `dataset_images` stores image metadata and links to `dataset_records` through a foreign key.

Image binaries remain in `media_dir`, which keeps the database compact and makes datasets easier to move.

## API

- `GET /api/schema`
- `POST /api/records` using `multipart/form-data`
- `GET /api/records` with optional `category`, `q`, or `view=duplicates` query filtering
  - `view=duplicates` finds records that share an image original filename or the same decoded pixel matrix.
- `GET /api/records/{id}`
- `PATCH /api/records/{id}` using `multipart/form-data`
- `DELETE /api/records/{id}`
- `GET /api/export`
- `GET /health`
- Interactive docs: `GET /docs`

## Tests

```powershell
pip install -r requirements-dev.txt
pytest
```

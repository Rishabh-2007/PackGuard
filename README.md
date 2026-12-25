# PackGuard

## Project metadata

| Field | Details |
| --- | --- |
| Project | PackGuard |
| Type | Flask web application |
| Database | SQLite |
| Main use | Packaged-food label checks, personal nutrition logging, and pantry tracking |
| Public demo | Not configured |

## Overview

PackGuard helps a user review packaged foods and keep a lightweight nutrition and pantry log. Scan a barcode or enter product details manually, inspect a nutrition and ingredient screening, log portions and meals, and track pantry expiry dates. Products not already in the local database can be looked up through Open Food Facts.

Nutrition results are screening guidance, not medical advice or official product certification. The app compares per-100 g values with its configured thresholds and uses WHO adult reference benchmarks based on a 2,000 kcal diet; they are not personalized clinical recommendations.

## Motivation

Packaged-food labels can be difficult to inspect and compare while shopping or planning everyday meals. I built PackGuard as a CS50x final project to make those labels easier to review and to bring product checks, nutrition logs, and pantry tracking together in one place.

## Features

- **Product lookup and entry:** Read a barcode with the camera or upload an image; look up products in the local SQLite database and Open Food Facts, or save product details manually.
- **Nutrition label assistance:** Upload a label photo for AI-assisted field extraction. Review extracted values before saving.
- **Product audit:** Screen sugar, sodium, saturated fat, and trans fat, and search ingredient text for seeded ingredient/additive aliases.
- **Barcode image recovery:** Try multiple browser decoders and image-preprocessing passes, then use an optional server-side vision endpoint if browser decoding fails.
- **Nutrition and meal logging:** Record packaged-food portions and custom meals; review daily nutrient totals, protein progress, and a seven-day trend.
- **Pantry expiry tracking:** Track pantry/fridge location, printed expiry, and category-based period-after-opening (PAO) dates.
- **Healthy swaps:** Browse curated category swaps or request product-specific alternatives, with curated results available when AI is unavailable.
- **Input validation:** Reject malformed, non-finite, or out-of-range numeric form values and invalid dates with a user-facing validation message.

## Architecture

```mermaid
flowchart TD
    Browser["Browser: Flask templates + JavaScript"]
    Scanner["scanner.js + html5-qrcode"]
    Flask["Flask routes in app.py"]
    Helpers["helpers.py"]
    SQLite[("SQLite: packguard.db")]
    OFF["Open Food Facts API"]
    Vision["Groq vision/text APIs"]
    Gemini["Gemini API (optional fallback)"]
    SwapJS["ai-swaps.js"]

    Browser --> Flask
    Scanner --> Browser
    SwapJS --> Browser
    Flask --> Helpers
    Helpers --> SQLite
    Helpers --> OFF
    Flask --> Vision
    Flask -. configured fallback .-> Gemini
    Flask --> Browser
```

`app.py` serves the pages, validates form submissions, and exposes the JSON endpoints. `helpers.py` handles database connections, product lookup and caching, product normalization, audits, and expiry calculations. `schema.sql` defines and seeds the SQLite schema. Server-rendered HTML templates provide the pages, with JavaScript for barcode scanning and swap requests.

## Project structure

```text
.
├── .env                         # Local settings; create from .env.example
├── .env.example                 # Environment variable names and Groq defaults
├── .gitignore
├── Procfile                     # gunicorn app:app
├── README.md
├── app.py                       # Flask app, routes, validation, AI integrations
├── helpers.py                   # SQLite, Open Food Facts, audits, expiry logic
├── packguard.db                 # Default local SQLite database
├── requirements.txt
├── schema.sql                   # Tables, reference data, and curated swaps
├── smoke_test.py                # Isolated Flask test-client smoke checks
├── static/
│   ├── css/
│   │   └── style.css
│   └── js/
│       ├── ai-swaps.js
│       └── scanner.js
└── templates/
    ├── audit.html
    ├── calendar.html
    ├── index.html
    ├── layout.html
    ├── new_product.html
    ├── pantry.html
    ├── scan.html
    └── swaps.html
```

The local `.env` and `packguard.db` are machine-specific. The database defaults to `packguard.db` in the project directory; set `PACKGUARD_DB_PATH` to use a different file.

## Tech stack

- **Backend:** Python, Flask
- **Data:** SQLite, `requests`, Open Food Facts API
- **Images:** Pillow for orientation correction, RGB conversion, resizing, and JPEG normalization
- **AI providers:** Groq (`groq`) and optional Gemini (`google-genai`)
- **Configuration / server:** `python-dotenv`, Gunicorn
- **Frontend:** Jinja templates, HTML, CSS, and vanilla JavaScript
- **Browser libraries:** html5-qrcode for barcode decoding, Chart.js for the calendar chart, and Lucide icons; these are loaded by the templates from CDNs

Python dependencies are listed in `requirements.txt`.

## Local setup

Run commands from the project root. Python 3.10 or newer is recommended.

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

### macOS or Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Edit `.env`:

```dotenv
GROQ_API_KEY=your_groq_api_key
FLASK_SECRET_KEY=replace_with_a_long_random_secret
GROQ_TEXT_MODEL=llama-3.3-70b-versatile
PACKGUARD_DB_PATH=
# GEMINI_API_KEY=your_gemini_api_key
# GEMINI_VISION_MODEL=gemini-3.5-flash-lite
```

`GROQ_API_KEY` enables Groq-backed AI features. Gemini is optional: add `GEMINI_API_KEY` to `.env` to enable it as a fallback for label scanning, server-side barcode image recognition, and AI swaps. Its model defaults to `gemini-3.5-flash-lite`; optionally override that with `GEMINI_VISION_MODEL`. The AI audit explanation endpoint currently uses Groq and requires `GROQ_API_KEY`.

Set `PACKGUARD_DB_PATH` to a database file path to keep the SQLite database somewhere other than the project-root `packguard.db`. Leave it empty to use the default. The parent directory of a custom path must already exist. `python-dotenv` loads `.env` without overriding environment variables already set by the shell.

Set `FLASK_SECRET_KEY` to a private random value. The code has a development fallback, which should not be used for a deployed application.

Start the app:

```powershell
.\.venv\Scripts\python.exe app.py
```

Or, with the virtual environment activated:

```bash
python app.py
```

Then open `http://127.0.0.1:5000`.

## Main pages

| Route | Purpose |
| --- | --- |
| `/` | Daily dashboard, nutrient totals, protein progress, recent packaged logs, and approaching pantry expiry |
| `/scan` | Camera, barcode image upload, and manual barcode entry |
| `/audit/<barcode>` | Product audit, portion logging, pantry options, AI explanation, and product-specific swaps |
| `/product/new` | Manual product entry and label-image autofill |
| `/pantry` | Pantry and fridge items with open/finish actions |
| `/swaps` | Curated category swaps, category filter, and latest scanned product swaps |
| `/calendar` | Date-based meal and packaged-food logs, protein goal, and seven-day chart |

## JSON API

The examples below show the response shapes produced by the Flask routes. Error responses include an `error` field; AI/image endpoints also include `success: false`.

### `POST /api/scan-barcode-image`

Upload multipart form data using the field name `barcode_image`. The uploaded image is normalized with Pillow before the configured vision provider is asked to read the barcode.

Successful response:

```json
{
  "success": true,
  "barcode": "0123456789012"
}
```

The endpoint accepts only digit strings with 8, 12, 13, or 14 digits. It returns `400` for a missing, empty, or unsupported image, `413` for an upload larger than 12 MB, `503` if neither provider is configured, and `502` if all configured providers fail or return an invalid barcode.

### `POST /api/ai-scan-label`

Upload a label image as multipart form data using `label_image`. A successful response contains the extracted product fields and `success: true`, for example:

```json
{
  "success": true,
  "name": "Example product",
  "brand": "Example brand",
  "category": "snacks",
  "pack_weight_g": 100.0,
  "serving_size_g": 30.0,
  "protein_100g": 6.0,
  "sugar_100g": 12.0,
  "sodium_mg_100g": 250.0,
  "sat_fat_100g": 2.0,
  "trans_fat_100g": 0.0,
  "ingredients_text": "Example ingredients"
}
```

Images, including WebP uploads, are EXIF-corrected, converted to RGB, resized so neither dimension exceeds 1,600 pixels, and encoded as JPEG for the vision request. The upload limit is 12 MB. Provider errors are returned as sanitized, actionable error text.

### `GET /api/ai-swaps/<barcode>`

Returns exactly three validated alternatives when results are available. Groq is tried first and Gemini is tried if configured and Groq fails. If AI is unavailable or fails, category-matched curated swaps are returned when present.

```json
{
  "success": true,
  "source": "ai",
  "swaps": [
    {
      "name": "Roasted unsalted chana",
      "category": "snacks",
      "why_healthier": "A roasted option with protein and fiber.",
      "comparison_note": "Likely lower in sodium than the scanned product."
    },
    {
      "name": "Dry-roasted makhana",
      "category": "snacks",
      "why_healthier": "A lighter crunchy alternative.",
      "comparison_note": "A category-matched alternative to the scanned snack."
    },
    {
      "name": "Fresh seasonal fruit",
      "category": "snacks",
      "why_healthier": "Provides whole-food fiber.",
      "comparison_note": "An everyday option instead of another packaged snack."
    }
  ]
}
```

`source` is either `"ai"` or `"curated"`. Curated responses may also include a `notice`. Invalid barcodes return `400`; unknown products return `404`; missing providers with no matching curated swaps return `503`; and provider failures without a curated fallback return `502`.

### `GET /api/ai-audit-explain/<barcode>`

Returns a text explanation and uses the product's normalized nutrition facts plus today's packaged and custom-food logs:

```json
{
  "success": true,
  "explanation": "Example audit explanation."
}
```

This route currently requires Groq. It returns `400` for an invalid barcode, `404` when the product cannot be found, `503` when `GROQ_API_KEY` is not configured, and `502` on provider failure.

### `GET /api/lookup/<barcode>`

Looks up a local or Open Food Facts product:

```json
{
  "found": true,
  "product": {
    "barcode": "0123456789012",
    "name": "Example product",
    "category": "snacks",
    "sugar_100g": 12.0,
    "sodium_mg_100g": 250.0
  }
}
```

The full product object includes its available product and nutrition fields. A miss returns `{"found": false}` with status `404`.

## Design decisions

- **Groq primary, Gemini fallback:** Label-image extraction, server-side barcode image recognition, and product-specific swaps try Groq first when configured, then Gemini if configured and the Groq call or response fails. Gemini uses `google-genai` and defaults to `gemini-3.5-flash-lite` (`GEMINI_VISION_MODEL` can override it). The AI audit explanation route is Groq-only.
- **Resilient barcode upload:** `scanner.js` tries the original image, padded/trimmed and thresholded canvas PNGs, a bars-only crop, `BarcodeDetector` when available, and an upscaled PNG. Each `html5-qrcode` file pass uses `showImage=false`; the page keeps one uploaded-image preview during decoding. If browser passes fail, it posts the original file to `/api/scan-barcode-image`.
- **Constrained image payloads:** Pillow handles WebP and other supported formats consistently, corrects EXIF orientation, converts to RGB, caps image dimensions, and emits JPEG. Uploads are limited to 12 MB.
- **Validated AI swaps with a local fallback:** AI output must be JSON with exactly three swap objects and the expected fields/categories. The app uses locally seeded category swaps when AI cannot provide a valid response, so the feature remains useful without credentials.
- **Local-first data:** SQLite stores products, intake logs, profile settings, pantry records, curated swaps, and reference rules. Open Food Facts is consulted for a barcode not found locally; successfully retrieved products are cached.
- **Explicit form validation:** Numeric form inputs are parsed as finite values and checked against field-specific bounds; dates are parsed as ISO dates. Invalid form submissions return to the relevant page with a validation message instead of proceeding with malformed values.

## Limitations & Future Work

- On Render, SQLite data on an ephemeral disk can be lost when the service restarts or redeploys. Attach a persistent disk and set `PACKGUARD_DB_PATH` to its mounted database path to retain it.
- `/api/ai-audit-explain/<barcode>` currently uses Groq only; adding Gemini fallback would make this explanation available when Groq is not configured or unavailable.

## Testing

Run the smoke checks from the project root:

```powershell
.\.venv\Scripts\python.exe smoke_test.py
```

Or:

```bash
python smoke_test.py
```

`smoke_test.py` sets `PACKGUARD_DB_PATH` to a temporary database path **before importing the Flask app**. It checks the main page routes, malformed form values and successful form submissions, barcode digit validation, and representative AI `400`/`502`/`503` and fallback responses. Provider calls are mocked; the script does not require live AI credentials. The temporary database is removed when the test exits, leaving the normal local `packguard.db` untouched.

## Deployment note

The repository includes a `Procfile` declaring `gunicorn app:app`, but no live deployment URL or public demo is configured.

# PackGuard — Packaged-Food Label Auditor & Nutrition Tracker

Live Demo: https://packguard-p6zk.onrender.com

Video Demo: <!-- Add your YouTube demo URL here -->

| Field | Details |
|---|---|
| Project | PackGuard |
| Name | Rishabh Upadhyay|
| GitHub | Rishabh-2007 |
| edX | Rishabh_107 |
| Location | Mumbai, India |
| Date | 26 December 2026 |

## Description

PackGuard is a Flask application for screening packaged-food nutrition labels and tracking food intake and pantry expiry dates. Its deterministic Python audit screens four per-100 g metrics—**Sugar, Sodium, Saturated Fat, and Trans Fat**—and checks ingredient text for configured aliases. The dashboard compares logged intake with WHO adult reference benchmarks based on a 2,000 kcal diet; this is screening guidance, not medical advice or official product certification.

Products are looked up in **Open Food Facts** when they are not in the local **SQLite** cache. PackGuard uses **Groq** as its primary AI provider and can fall back to **Gemini (`gemini-3.5-flash-lite`)** for label extraction, barcode-image recognition, and swap recommendations when both providers are configured. Numeric and form validation and the core audit calculations are handled in Python rather than delegated to AI.

## Features

- 📷 Scan product barcodes with the camera using `html5-qrcode`, or upload a barcode image.
- 🔎 Try multiple browser-side barcode decoding and image-preprocessing passes in `static/js/scanner.js` (using `showImage=false`), then send an unreadable image to `/api/scan-barcode-image` for server-side vision recognition.
- 🏷️ Extract nutrition and ingredient information from label images; Pillow corrects orientation, converts and resizes the image, and prepares it for AI vision.
- 🔁 Use Groq first and Gemini as a configurable fallback for label scans, barcode-image recognition, and swaps. Audit explanations at `/api/ai-audit-explain/<barcode>` use Groq only.
- 🧮 Screen sugar, sodium, saturated fat, and trans fat and flag matching ingredient aliases with deterministic Python logic.
- 🥗 Request product-specific suggestions from `/api/ai-swaps/<barcode>`; curated SQLite category swaps can be returned when AI is unavailable.
- 📊 Log packaged-food intake and custom meals; view logged nutrition and a seven-day Chart.js trend on the calendar.
- 🥫 Track pantry and fridge items against printed expiry dates and category/storage-zone period-after-opening (PAO) rules.
- 🌐 Look up products through Open Food Facts and cache retrieved product data in SQLite.
- ✅ Validate submitted numeric values as finite numbers and dates as ISO dates.
- 🧪 Run `smoke_test.py` to exercise Flask routes and validation against an isolated temporary database.
- 🔐 Configure API keys and application settings with environment variables loaded from `.env` locally or the deployment environment in production.

## Live Deployment

Visit [https://packguard-p6zk.onrender.com](https://packguard-p6zk.onrender.com).

### Deployment Stack

- **Platform:** Render
- **Web framework:** Flask
- **Production server:** Gunicorn
- **Database:** SQLite
- **Environment:** Render environment variables

### Production Notes

- `.gitignore` excludes local environment files, virtual environments, Python cache files, and the local `packguard.db`.
- Render installs Python dependencies from `requirements.txt`.
- `Procfile` starts the web process with `gunicorn app:app`.
- Render's Free web service can spin down after inactivity, so the first request after idle time may be delayed. Its filesystem is ephemeral; SQLite data can be reset when the service restarts or is redeployed. `PACKGUARD_DB_PATH` selects the database path, but durable storage requires a persistent disk configured for the service.

## Project Structure

```text
packguard/
├── app.py
├── helpers.py
├── schema.sql
├── smoke_test.py
├── requirements.txt
├── Procfile
├── .env.example
├── .gitignore
├── README.md
├── templates/
│   ├── layout.html
│   ├── index.html
│   ├── scan.html
│   ├── audit.html
│   ├── new_product.html
│   ├── pantry.html
│   ├── swaps.html
│   └── calendar.html
└── static/
    ├── css/
    │   └── style.css
    └── js/
        ├── scanner.js
        └── ai-swaps.js
```

## System Architecture

```text
                         +------------------------------+
                         | Browser                      |
                         | Flask pages + scanner.js     |
                         +--------------+---------------+
                                        | HTTP / multipart
                                        v
                         +------------------------------+
                         | Flask application (app.py)   |
                         | routes, input validation,    |
                         | deterministic audit logic    |
                         +-------+-----------+----------+
                                 |           |
                         product lookup   image / AI routes
                                 |           |
                 +---------------v--+    +---v------------------+
                 | SQLite           |    | Pillow image prep    |
                 | local product    |    +---+------------------+
                 | cache, logs,     |        |
                 | rules, swaps     |        v
                 +-------+----------+    +----------------------+
                         | cache miss    | Groq primary         |
                         v               | Gemini fallback      |
                 +-----------------+     | when configured      |
                 | Open Food Facts |     +----------------------+
                 | product API     |
                 +-------+---------+
                         | retrieved product
                         +---------------> SQLite cache

       Audit explanations: Groq only
       AI swap failure/unavailable: curated category swaps from SQLite
       Logged intake ---> SQLite ---> Calendar page / Chart.js trend
```

## API Response Schema Examples

The examples below show successful responses. Routes can also return an error object with an appropriate non-2xx status.

### `POST /api/scan-barcode-image`

Send a multipart form upload using the `barcode_image` field. A successful response is:

```json
{
  "success": true,
  "barcode": "8901234567890"
}
```

### `POST /api/ai-scan-label`

Send a multipart form upload using the `label_image` field. Extracted fields are returned with `success`:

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
  "sodium_mg_100g": 450.0,
  "sat_fat_100g": 3.0,
  "trans_fat_100g": 0.0,
  "ingredients_text": "example ingredients"
}
```

### `GET /api/ai-swaps/<barcode>`

An AI response identifies its source and returns three validated swap entries:

```json
{
  "success": true,
  "source": "ai",
  "swaps": [
    {
      "name": "Example alternative 1",
      "category": "snacks",
      "why_healthier": "A suitable alternative for this category.",
      "comparison_note": "Compare the nutrition information on the package."
    },
    {
      "name": "Example alternative 2",
      "category": "snacks",
      "why_healthier": "A suitable alternative for this category.",
      "comparison_note": "Compare the nutrition information on the package."
    },
    {
      "name": "Example alternative 3",
      "category": "snacks",
      "why_healthier": "A suitable alternative for this category.",
      "comparison_note": "Compare the nutrition information on the package."
    }
  ]
}
```

When AI swaps are unavailable and curated swaps exist, the response uses `"source": "curated"` and may include a `notice`.

### `GET /api/ai-audit-explain/<barcode>`

This route uses Groq for a product explanation:

```json
{
  "success": true,
  "explanation": "Markdown-formatted product audit explanation."
}
```

### `GET /api/lookup/<barcode>`

A successful lookup returns the product record:

```json
{
  "found": true,
  "product": {
    "barcode": "8901234567890",
    "name": "Example product",
    "brand": "Example brand",
    "category": "snacks",
    "pack_weight_g": 100.0,
    "serving_size_g": 30.0,
    "protein_100g": 6.0,
    "calories_100g": 250.0,
    "sugar_100g": 12.0,
    "sodium_mg_100g": 450.0,
    "sat_fat_100g": 3.0,
    "trans_fat_100g": 0.0,
    "ingredients_text": "example ingredients"
  }
}
```

## Main Pages

| Route | Page |
|---|---|
| `/` | Dashboard with logged intake, daily benchmarks, and pantry reminders |
| `/scan` | Camera, barcode-image, and manual barcode scanning |
| `/audit/<barcode>` | Product screening, intake logging, and pantry options |
| `/product/new` | Add or update a product manually, with label-image autofill |
| `/pantry` | Pantry and fridge items and effective expiry dates |
| `/swaps` | Curated healthy swaps |
| `/calendar` | Intake history and seven-day nutrition trend |

## Tech Stack

| Area | Technologies |
|---|---|
| Backend | Python 3, Flask |
| Database | SQLite |
| Production server | Gunicorn |
| Image handling | Pillow |
| AI providers | Groq, Google Gemini |
| Product data | Open Food Facts API |
| Templates and styling | HTML, CSS, Jinja2 |
| Browser libraries | `html5-qrcode`, Chart.js, Lucide, JavaScript |
| Hosting | Render |

## How to Run Locally

### 1. Clone the repository

```bash
git clone https://github.com/Rishabh-2007/PackGuard.git
cd PackGuard
```

### 2. Create and configure `.env`

Copy `.env.example` to `.env`, then set your Groq API key and a secret key:

```dotenv
GROQ_API_KEY=your_groq_api_key
FLASK_SECRET_KEY=replace_with_a_random_secret
GROQ_TEXT_MODEL=llama-3.3-70b-versatile
PACKGUARD_DB_PATH=
# Optional Gemini fallback:
# GEMINI_API_KEY=your_gemini_api_key
# GEMINI_VISION_MODEL=gemini-3.5-flash-lite
```

`GROQ_API_KEY` enables Groq-backed features; configure `GEMINI_API_KEY` as well to enable Gemini fallback. Leave `PACKGUARD_DB_PATH` empty to use the default `packguard.db` in the project directory.

### 3. Install dependencies and start the app

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000` in a browser. To run the smoke checks from another terminal with the project environment active:

```bash
python smoke_test.py
```

## Design Decisions

- **Groq with Gemini fallback:** Keep Groq as the first configured provider and use Gemini when Groq is unavailable or fails for supported vision and swap tasks. Audit explanations intentionally use Groq only.
- **Multi-pass barcode decoding:** Try browser decoders and image-preprocessing variants before server-side vision recognition; `scanner.js` passes `showImage=false` to `html5-qrcode` file scans.
- **Strict validation around AI and forms:** Parse AI outputs into expected structures where applicable, validate finite numeric form values and ISO dates, and calculate the core four-metric screening in Python.
- **Local-first product lookup:** Check SQLite before requesting an unknown product from Open Food Facts, then cache a successful lookup locally.

## Limitations & Future Work

- SQLite on Render's ephemeral filesystem does not provide durable production storage; data can be lost when the service restarts or is redeployed. Configure persistent storage and point `PACKGUARD_DB_PATH` to its mounted path when durable data is needed.
- `/api/ai-audit-explain/<barcode>` is Groq-only and does not fall back to Gemini.

## Motivation

PackGuard brings packaged-food label screening, nutrition logging, and pantry expiry tracking into one place. It pairs an explainable Python screening process with optional AI-assisted label extraction and recommendations, while keeping product lookup and application records in SQLite.

## CS50x Final Project

PackGuard is the CS50x Final Project by Rishabh Upadhyay.

“This was CS50!”

import base64
import calendar as pycal
from datetime import date, timedelta
from io import BytesIO
import json
import math
import os
import re
from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for
from groq import Groq
from dotenv import load_dotenv
from PIL import Image, ImageOps, UnidentifiedImageError

load_dotenv(override=False)

from helpers import (
    WHO_LIMITS,
    audit_product,
    compute_effective_expiry,
    fetch_product_by_barcode,
    get_category_swaps,
    get_db,
    init_db,
    normalize_product,
)

app = Flask(__name__)
init_db()
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-secret-change-for-production")

MAX_LABEL_IMAGE_BYTES = 12 * 1024 * 1024
MAX_LABEL_IMAGE_DIMENSION = 1600
PRODUCT_CATEGORIES = {"snacks", "chips", "biscuits", "beverage", "dairy", "sauce"}
STORAGE_ZONES = {"pantry", "fridge"}
_REQUIRED = object()


def parse_form_float(
    field,
    default=_REQUIRED,
    minimum=None,
    strict_minimum=False,
    maximum=None,
):
    raw_value = request.form.get(field)
    if raw_value is None or not raw_value.strip():
        if default is _REQUIRED:
            raise ValueError("{} is required.".format(field.replace("_", " ").capitalize()))
        value = float(default)
    else:
        try:
            value = float(raw_value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("{} must be a number.".format(field.replace("_", " ").capitalize()))

    label = field.replace("_", " ").capitalize()
    if not math.isfinite(value):
        raise ValueError("{} must be a finite number.".format(label))
    if minimum is not None and (value < minimum or (strict_minimum and value == minimum)):
        condition = "greater than" if strict_minimum else "at least"
        raise ValueError("{} must be {} {}.".format(label, condition, minimum))
    if maximum is not None and value > maximum:
        raise ValueError("{} must be no more than {}.".format(label, maximum))
    return value


def parse_form_int(field, minimum=1):
    raw_value = request.form.get(field)
    label = field.replace("_", " ").capitalize()
    try:
        value = int(raw_value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("{} must be a whole number.".format(label))
    if value < minimum:
        raise ValueError("{} must be at least {}.".format(label, minimum))
    return value


def parse_form_date(field, default=_REQUIRED):
    raw_value = request.form.get(field)
    label = field.replace("_", " ").capitalize()
    if raw_value is None or not raw_value.strip():
        if default is _REQUIRED:
            raise ValueError("{} is required.".format(label))
        return default
    try:
        return date.fromisoformat(raw_value)
    except ValueError:
        raise ValueError("{} must be a valid ISO date.".format(label))


def form_validation_redirect(message, endpoint, **values):
    flash(message, "error")
    return redirect(url_for(endpoint, **values))


def get_groq_client():
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        return None
    return Groq(api_key=api_key)


def normalize_label_image(image_bytes):
    with Image.open(BytesIO(image_bytes)) as uploaded_image:
        uploaded_image.load()
        oriented_image = ImageOps.exif_transpose(uploaded_image)
        if oriented_image.mode in ("RGBA", "LA") or "transparency" in oriented_image.info:
            rgba_image = oriented_image.convert("RGBA")
            normalized_image = Image.new("RGB", rgba_image.size, "white")
            normalized_image.paste(rgba_image, mask=rgba_image.getchannel("A"))
        else:
            normalized_image = oriented_image.convert("RGB")

    normalized_image.thumbnail(
        (MAX_LABEL_IMAGE_DIMENSION, MAX_LABEL_IMAGE_DIMENSION),
        Image.Resampling.LANCZOS,
    )
    png_buffer = BytesIO()
    normalized_image.save(png_buffer, format="JPEG", quality=85, optimize=True)
    return png_buffer.getvalue()


def parse_label_response(raw_content):
    raw_content = (raw_content or "").strip()
    raw_content = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        raw_content,
        flags=re.IGNORECASE,
    ).strip()
    if not raw_content:
        raise ValueError("Model returned empty JSON.")

    try:
        parsed = json.loads(raw_content)
    except json.JSONDecodeError as exc:
        raise ValueError("Model returned invalid JSON.") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Model did not return a JSON object.")
    return parsed


def parse_ai_swaps(raw_content):
    cleaned = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        (raw_content or "").strip(),
        flags=re.IGNORECASE,
    ).strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict) or set(parsed) != {"swaps"}:
        raise ValueError("AI response must contain only a swaps array.")
    if not isinstance(parsed["swaps"], list) or len(parsed["swaps"]) != 3:
        raise ValueError("AI response must contain exactly three swaps.")

    required_keys = {"name", "category", "why_healthier", "comparison_note"}
    allowed_categories = {"snacks", "chips", "biscuits", "beverage", "dairy", "sauce"}
    validated = []
    seen_names = set()
    for swap in parsed["swaps"]:
        if not isinstance(swap, dict) or set(swap) != required_keys:
            raise ValueError("AI swap entries have an invalid shape.")
        if swap["category"] not in allowed_categories:
            raise ValueError("AI swap has an unsupported category.")
        clean_swap = {}
        for field in required_keys:
            value = swap[field]
            if not isinstance(value, str) or not value.strip() or len(value) > 400:
                raise ValueError("AI swap contains an invalid text field.")
            clean_swap[field] = value.strip()
        name_key = clean_swap["name"].casefold()
        if name_key in seen_names:
            raise ValueError("AI response contains duplicate swap names.")
        seen_names.add(name_key)
        validated.append(clean_swap)
    return validated


def request_groq_swaps(prompt):
    client = get_groq_client()
    completion = client.chat.completions.create(
        model=os.environ.get("GROQ_TEXT_MODEL", "llama-3.3-70b-versatile"),
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2,
        response_format={"type": "json_object"},
    )
    return completion.choices[0].message.content


def request_gemini_swaps(prompt):
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    response = client.models.generate_content(
        model=os.environ.get("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite"),
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )
    return response.text


def get_curated_swap_recommendations(product):
    product = normalize_product(product)
    curated = get_category_swaps(product["category"], 3)
    recommendations = []
    for swap in curated:
        lower_nutrients = []
        if swap["sugar_100g"] < (product.get("sugar_100g") or 0.0):
            lower_nutrients.append("sugar")
        if swap["sodium_mg_100g"] < (product.get("sodium_mg_100g") or 0.0):
            lower_nutrients.append("sodium")
        if lower_nutrients:
            comparison = "Lower {} per 100g than the scanned product.".format(
                " and ".join(lower_nutrients)
            )
        else:
            comparison = (
                "Curated category option; listed at {}g sugar and {}mg sodium per 100g."
            ).format(swap["sugar_100g"], swap["sodium_mg_100g"])
        recommendations.append({
            "name": swap["swap_name"],
            "category": swap["bad_category"],
            "why_healthier": swap["reason"],
            "comparison_note": comparison,
        })
    return recommendations


def get_label_provider_error(provider, exc):
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        status_code = getattr(getattr(exc, "response", None), "status_code", None)

    message = re.sub(r"\s+", " ", str(exc)).strip()
    for secret in (os.environ.get("GROQ_API_KEY"), os.environ.get("GEMINI_API_KEY")):
        if secret:
            message = message.replace(secret, "[REDACTED]")
    if not message:
        message = type(exc).__name__
    if status_code is not None:
        message = "HTTP {}: {}".format(status_code, message)
    return "{}: {}".format(provider, message[:400])


def request_groq_label_scan(prompt, base64_image):
    client = get_groq_client()
    vision_model = os.environ.get(
        "GROQ_VISION_MODEL",
        "meta-llama/llama-4-scout-17b-16e-instruct",
    )
    completion = client.chat.completions.create(
        model=vision_model,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64,{}".format(base64_image)},
                    },
                ],
            }
        ],
        temperature=0.1,
        response_format={"type": "json_object"},
    )
    return completion.choices[0].message.content


def request_gemini_label_scan(prompt, image_bytes):
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    response = client.models.generate_content(
        model=os.environ.get("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite"),
        contents=[
            prompt,
            types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.1,
        ),
    )
    return response.text


def request_groq_barcode_scan(prompt, base64_image):
    client = get_groq_client()
    vision_model = os.environ.get(
        "GROQ_VISION_MODEL",
        "meta-llama/llama-4-scout-17b-16e-instruct",
    )
    completion = client.chat.completions.create(
        model=vision_model,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64,{}".format(base64_image)},
                    },
                ],
            }
        ],
        temperature=0,
    )
    return completion.choices[0].message.content


def request_gemini_barcode_scan(prompt, image_bytes):
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    response = client.models.generate_content(
        model=os.environ.get("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite"),
        contents=[
            prompt,
            types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
        ],
        config=types.GenerateContentConfig(
            response_mime_type="text/plain",
            temperature=0,
        ),
    )
    return response.text


def parse_barcode_digits(raw_content):
    candidate = (raw_content or "").strip()
    if candidate.startswith("{"):
        try:
            response = json.loads(candidate)
        except json.JSONDecodeError:
            response = None
        if isinstance(response, dict) and set(response) == {"barcode"}:
            candidate = response["barcode"]

    if not isinstance(candidate, str) or not re.fullmatch(
        r"(?:[0-9]{8}|[0-9]{12}|[0-9]{13}|[0-9]{14})",
        candidate,
    ):
        raise ValueError("Model did not return a digits-only barcode with 8, 12, 13, or 14 digits.")
    return candidate


@app.route("/api/ai-scan-label", methods=["POST"])
def ai_scan_label():
    groq_api_key = os.environ.get("GROQ_API_KEY")
    gemini_api_key = os.environ.get("GEMINI_API_KEY")
    if not groq_api_key and not gemini_api_key:
        return jsonify({
            "success": False,
            "error": "Configure GROQ_API_KEY or GEMINI_API_KEY.",
        }), 503

    if "label_image" not in request.files:
        return jsonify({"success": False, "error": "No image uploaded"}), 400

    file = request.files["label_image"]
    image_bytes = file.stream.read(MAX_LABEL_IMAGE_BYTES + 1)
    if not image_bytes:
        return jsonify({"success": False, "error": "Uploaded image is empty."}), 400
    if len(image_bytes) > MAX_LABEL_IMAGE_BYTES:
        return jsonify({
            "success": False,
            "error": "Uploaded image exceeds the 12 MB limit.",
        }), 413

    try:
        normalized_image = normalize_label_image(image_bytes)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return jsonify({"success": False, "error": "The uploaded file is not a supported image."}), 400

    base64_image = base64.b64encode(normalized_image).decode("utf-8")

    prompt = """
    Analyze this nutrition facts label and ingredient list from a packaged food product.
    Extract the following exact fields in valid JSON format. If a nutrient value is missing or not found, return 0.0.

    Required JSON Schema:
    {
        "name": "Product name (or best guess from label)",
        "brand": "Brand name",
        "category": "One of: snacks, chips, biscuits, beverage, dairy, sauce",
        "pack_weight_g": 100.0,
        "serving_size_g": 30.0,
        "protein_100g": 0.0,
        "sugar_100g": 0.0,
        "sodium_mg_100g": 0.0,
        "sat_fat_100g": 0.0,
        "trans_fat_100g": 0.0,
        "ingredients_text": "Clean comma-separated ingredients list"
    }

    Return ONLY raw JSON, with no markdown, no explanation, and no backticks.
    """

    providers = []
    if groq_api_key:
        providers.append(("Groq", lambda: request_groq_label_scan(prompt, base64_image)))
    if gemini_api_key:
        providers.append(("Gemini", lambda: request_gemini_label_scan(prompt, normalized_image)))

    failures = []
    for provider, scan in providers:
        try:
            parsed = parse_label_response(scan())
            parsed["success"] = True
            return jsonify(parsed)
        except Exception as exc:
            reason = get_label_provider_error(provider, exc)
            failures.append(reason)
            app.logger.error("%s label scan failed: %s", provider, reason)

    return jsonify({
        "success": False,
        "error": "All configured vision providers failed: {}".format("; ".join(failures)),
    }), 502


@app.route("/api/scan-barcode-image", methods=["POST"])
def scan_barcode_image():
    groq_api_key = os.environ.get("GROQ_API_KEY")
    gemini_api_key = os.environ.get("GEMINI_API_KEY")
    if not groq_api_key and not gemini_api_key:
        return jsonify({
            "success": False,
            "error": "Configure GROQ_API_KEY or GEMINI_API_KEY.",
        }), 503

    if "barcode_image" not in request.files:
        return jsonify({"success": False, "error": "No image uploaded."}), 400

    image_bytes = request.files["barcode_image"].stream.read(MAX_LABEL_IMAGE_BYTES + 1)
    if not image_bytes:
        return jsonify({"success": False, "error": "Uploaded image is empty."}), 400
    if len(image_bytes) > MAX_LABEL_IMAGE_BYTES:
        return jsonify({
            "success": False,
            "error": "Uploaded image exceeds the 12 MB limit.",
        }), 413

    try:
        normalized_image = normalize_label_image(image_bytes)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return jsonify({"success": False, "error": "The uploaded file is not a supported image."}), 400

    prompt = (
        "Read the numeric product barcode printed beneath the bars in this image. "
        "Return only its digits, with no words, spaces, quotes, or punctuation. "
        "Do not return nutrition values or digits from other text. "
        "If the barcode cannot be read, return no value."
    )
    base64_image = base64.b64encode(normalized_image).decode("utf-8")
    providers = []
    if groq_api_key:
        providers.append(("Groq", lambda: request_groq_barcode_scan(prompt, base64_image)))
    if gemini_api_key:
        providers.append(("Gemini", lambda: request_gemini_barcode_scan(prompt, normalized_image)))

    failures = []
    for provider, scan in providers:
        try:
            barcode = parse_barcode_digits(scan())
            return jsonify({"success": True, "barcode": barcode})
        except Exception as exc:
            reason = get_label_provider_error(provider, exc)
            failures.append(reason)
            app.logger.error("%s barcode image scan failed: %s", provider, reason)

    return jsonify({
        "success": False,
        "error": "All configured vision providers failed: {}".format("; ".join(failures)),
    }), 502


@app.route("/api/ai-swaps/<barcode>")
def ai_swaps(barcode):
    if not re.fullmatch(r"(?:[0-9]{8}|[0-9]{12}|[0-9]{13}|[0-9]{14})", barcode):
        return jsonify({"success": False, "error": "Invalid barcode."}), 400

    product = fetch_product_by_barcode(barcode)
    if not product:
        return jsonify({"success": False, "error": "Product not found."}), 404
    product = normalize_product(product)

    curated = get_curated_swap_recommendations(product)
    groq_api_key = os.environ.get("GROQ_API_KEY")
    gemini_api_key = os.environ.get("GEMINI_API_KEY")
    if not groq_api_key and not gemini_api_key:
        if curated:
            return jsonify({
                "success": True,
                "source": "curated",
                "notice": "AI is not configured; showing curated swaps for this category.",
                "swaps": curated,
            })
        return jsonify({
            "success": False,
            "error": "AI is not configured and no curated swaps exist for this category.",
        }), 503

    prompt = """
    Recommend exactly 3 realistic, healthier alternatives for the scanned packaged product below.
    Prefer common Indian packaged or everyday food options when appropriate to its category.
    Compare alternatives with the scanned product's nutrition per 100g. Explain likely benefits
    such as lower sugar, sodium, or saturated fat, or higher protein/fiber. Do not invent exact
    nutrition values for alternatives; keep comparisons qualitative unless values are well known.

    Product: {name}
    Category: {category}
    Sugar: {sugar} g / 100g
    Sodium: {sodium} mg / 100g
    Saturated fat: {sat_fat} g / 100g
    Calories: {calories} kcal / 100g
    Protein: {protein} g / 100g

    Each swap category must be exactly one of: snacks, chips, biscuits, beverage, dairy, sauce.
    Return only valid JSON with exactly this shape:
    {{
      "swaps": [
        {{
          "name": "alternative name",
          "category": "snacks",
          "why_healthier": "specific short health reason",
          "comparison_note": "quick comparison with the scanned product"
        }}
      ]
    }}
    """.format(
        name=product.get("name") or "Unknown product",
        category=product.get("category") or "snacks",
        sugar=product.get("sugar_100g") or 0,
        sodium=product.get("sodium_mg_100g") or 0,
        sat_fat=product.get("sat_fat_100g") or 0,
        calories=product.get("calories_100g") or 0,
        protein=product.get("protein_100g") or 0,
    )
    providers = []
    if groq_api_key:
        providers.append(("Groq", request_groq_swaps))
    if gemini_api_key:
        providers.append(("Gemini", request_gemini_swaps))

    failures = []
    for provider, request_swaps in providers:
        try:
            swaps = parse_ai_swaps(request_swaps(prompt))
            return jsonify({"success": True, "source": "ai", "swaps": swaps})
        except Exception as exc:
            reason = get_label_provider_error(provider, exc)
            failures.append(reason)
            app.logger.error("%s AI swaps failed: %s", provider, reason)

    if curated:
        return jsonify({
            "success": True,
            "source": "curated",
            "notice": "AI swaps are unavailable; showing curated swaps for this category.",
            "swaps": curated,
        })
    return jsonify({
        "success": False,
        "error": "AI swaps failed and no curated swaps exist for this category: {}".format(
            "; ".join(failures)
        ),
    }), 502


def get_user_profile():
    conn = get_db()
    row = conn.execute("SELECT * FROM user_profile WHERE id = 1").fetchone()
    conn.close()
    if row:
        return dict(row)
    return {"weight_kg": 70.0, "activity_factor": 1.0, "daily_protein_target_g": 70.0}


@app.route("/")
def index():
    today_str = date.today().isoformat()
    conn = get_db()

    # Cumulative daily intake vs. WHO benchmarks
    pack_totals = conn.execute(
        """
        SELECT
            COALESCE(SUM(sugar_g), 0) AS sugar_g,
            COALESCE(SUM(sodium_mg), 0) AS sodium_mg,
            COALESCE(SUM(sat_fat_g), 0) AS sat_fat_g,
            COALESCE(SUM(trans_fat_g), 0) AS trans_fat_g
        FROM daily_intake_logs
        WHERE log_date = ?
        """,
        (today_str,),
    ).fetchone()

    meal_totals = conn.execute(
        """
        SELECT
            COALESCE(SUM(sugar_g), 0) AS sugar_g,
            COALESCE(SUM(sodium_mg), 0) AS sodium_mg,
            COALESCE(SUM(sat_fat_g), 0) AS sat_fat_g,
            COALESCE(SUM(trans_fat_g), 0) AS trans_fat_g
        FROM custom_food_logs
        WHERE log_date = ?
        """,
        (today_str,),
    ).fetchone()

    totals = {
        "sugar_g": round(pack_totals["sugar_g"] + meal_totals["sugar_g"], 2),
        "sodium_mg": round(pack_totals["sodium_mg"] + meal_totals["sodium_mg"], 1),
        "sat_fat_g": round(pack_totals["sat_fat_g"] + meal_totals["sat_fat_g"], 2),
        "trans_fat_g": round(pack_totals["trans_fat_g"] + meal_totals["trans_fat_g"], 2),
    }

    pack_protein = conn.execute(
        "SELECT COALESCE(SUM(protein_g), 0) AS p FROM daily_intake_logs WHERE log_date = ?",
        (today_str,),
    ).fetchone()["p"]
    meal_protein = conn.execute(
        "SELECT COALESCE(SUM(protein_g), 0) AS p FROM custom_food_logs WHERE log_date = ?",
        (today_str,),
    ).fetchone()["p"]
    protein_total = round(pack_protein + meal_protein, 1)

    recent_logs = conn.execute(
        """
        SELECT d.id, d.grams_consumed, d.protein_g, d.sugar_g, d.sodium_mg, p.name, p.barcode
        FROM daily_intake_logs d
        JOIN products p ON d.product_id = p.id
        WHERE d.log_date = ?
        ORDER BY d.id DESC
        LIMIT 8
        """,
        (today_str,),
    ).fetchall()

    # Open / sealed pantry items ordered by soonest effective expiry
    pantry_rows = conn.execute(
        """
        SELECT pi.*, p.name, p.brand, p.barcode, p.category
        FROM pantry_items pi
        JOIN products p ON pi.product_id = p.id
        WHERE pi.status != 'finished'
        ORDER BY pi.effective_expiry ASC
        """,
    ).fetchall()
    conn.close()

    profile = get_user_profile()
    target_p = profile["daily_protein_target_g"]
    protein_pct = min(round((protein_total / target_p) * 100, 1), 200) if target_p > 0 else 0
    protein_remaining = round(max(0.0, target_p - protein_total), 1)
    protein_done = protein_total >= target_p

    today = date.today()
    expiring_soon = []
    for row in pantry_rows:
        item = dict(row)
        days_left = (date.fromisoformat(item["effective_expiry"]) - today).days
        item["days_left"] = days_left
        if days_left <= 3:
            expiring_soon.append(item)

    percentages = {
        "sugar": min(round((totals["sugar_g"] / WHO_LIMITS["sugar_g"]) * 100, 1), 200),
        "sodium": min(round((totals["sodium_mg"] / WHO_LIMITS["sodium_mg"]) * 100, 1), 200),
        "sat_fat": min(round((totals["sat_fat_g"] / WHO_LIMITS["sat_fat_g"]) * 100, 1), 200),
        "trans_fat": min(round((totals["trans_fat_g"] / WHO_LIMITS["trans_fat_g"]) * 100, 1), 200),
    }

    return render_template(
        "index.html",
        today_str=today_str,
        totals=dict(totals),
        limits=WHO_LIMITS,
        percentages=percentages,
        recent_logs=[dict(r) for r in recent_logs],
        expiring_soon=expiring_soon,
        profile=profile,
        protein_total=protein_total,
        protein_pct=protein_pct,
        protein_remaining=protein_remaining,
        protein_done=protein_done,
    )


@app.route("/scan")
def scan():
    return render_template("scan.html")


@app.route("/api/lookup/<barcode>")
def api_lookup(barcode):
    clean = "".join(ch for ch in barcode if ch.isalnum())
    if not clean:
        return jsonify({"found": False, "error": "Invalid barcode"}), 400
    product = fetch_product_by_barcode(clean)
    if not product:
        return jsonify({"found": False}), 404
    return jsonify({"found": True, "product": product})


@app.route("/product/new", methods=["GET", "POST"])
def new_product():
    if request.method == "POST":
        barcode = (request.form.get("barcode") or "").strip()
        name = (request.form.get("name") or "").strip()
        if not barcode or not name:
            return form_validation_redirect(
                "Barcode and product name are required.",
                "new_product",
                barcode=barcode,
            )
        category = (request.form.get("category") or "snacks").strip().lower()
        if category not in PRODUCT_CATEGORIES:
            return form_validation_redirect(
                "Choose a valid product category.",
                "new_product",
                barcode=barcode,
            )
        try:
            pack_weight_g = parse_form_float(
                "pack_weight_g", 100.0, minimum=0, strict_minimum=True, maximum=1_000_000
            )
            serving_size_g = parse_form_float(
                "serving_size_g", 30.0, minimum=0, strict_minimum=True, maximum=1_000_000
            )
            protein_100g = parse_form_float("protein_100g", 0.0, minimum=0, maximum=100)
            sugar_100g = parse_form_float("sugar_100g", 0.0, minimum=0, maximum=100)
            sodium_mg_100g = parse_form_float("sodium_mg_100g", 0.0, minimum=0, maximum=100_000)
            sat_fat_100g = parse_form_float("sat_fat_100g", 0.0, minimum=0, maximum=100)
            trans_fat_100g = parse_form_float("trans_fat_100g", 0.0, minimum=0, maximum=100)
        except ValueError as exc:
            return form_validation_redirect(str(exc), "new_product", barcode=barcode)

        conn = get_db()
        conn.execute(
            """
            INSERT INTO products
            (barcode, name, brand, category, pack_weight_g, serving_size_g,
             protein_100g, sugar_100g, sodium_mg_100g, sat_fat_100g, trans_fat_100g, ingredients_text)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(barcode) DO UPDATE SET
                name = excluded.name,
                brand = excluded.brand,
                category = excluded.category,
                pack_weight_g = excluded.pack_weight_g,
                serving_size_g = excluded.serving_size_g,
                protein_100g = excluded.protein_100g,
                sugar_100g = excluded.sugar_100g,
                sodium_mg_100g = excluded.sodium_mg_100g,
                sat_fat_100g = excluded.sat_fat_100g,
                trans_fat_100g = excluded.trans_fat_100g,
                ingredients_text = excluded.ingredients_text
            """,
            (
                barcode,
                name,
                (request.form.get("brand") or "Custom").strip(),
                category,
                pack_weight_g,
                serving_size_g,
                protein_100g,
                sugar_100g,
                sodium_mg_100g,
                sat_fat_100g,
                trans_fat_100g,
                (request.form.get("ingredients_text") or "").strip(),
            ),
        )
        conn.commit()
        conn.close()
        flash("Product saved to PackGuard database.", "success")
        return redirect(url_for("audit", barcode=barcode))

    prefill_barcode = request.args.get("barcode", "")
    return render_template("new_product.html", barcode=prefill_barcode)


@app.route("/audit/<barcode>")
def audit(barcode):
    product = fetch_product_by_barcode(barcode)
    if not product:
        flash("Barcode not found in cache or Open Food Facts. Add its label manually.", "info")
        return redirect(url_for("new_product", barcode=barcode))

    session["last_scanned_barcode"] = product["barcode"]
    verdict = audit_product(product)

    swaps = get_category_swaps(product["category"], 3)
    if not swaps:
        conn = get_db()
        swaps = [
            dict(row)
            for row in conn.execute("SELECT * FROM healthy_swaps LIMIT 3").fetchall()
        ]
        conn.close()

    default_expiry = date.today().replace(year=date.today().year + 1).isoformat()
    return render_template(
        "audit.html",
        product=product,
        verdict=verdict,
        swaps=swaps,
        default_expiry=default_expiry,
    )

@app.route("/api/ai-audit-explain/<barcode>")
def ai_audit_explain(barcode):
    clean = "".join(ch for ch in barcode if ch.isalnum())
    if not clean:
        return jsonify({"error": "Invalid barcode."}), 400

    product = fetch_product_by_barcode(clean)
    if not product:
        return jsonify({"error": "Product not found."}), 404
    product = normalize_product(product)

    client = get_groq_client()
    if not client:
        return jsonify({"error": "GROQ_API_KEY is not configured."}), 503

    profile = get_user_profile()
    today_str = date.today().isoformat()

    # Context on today's remaining WHO limit (matches app's local date logic)
    conn = get_db()
    totals = conn.execute(
        """
        SELECT COALESCE(SUM(sugar_g), 0) AS s, COALESCE(SUM(sodium_mg), 0) AS n
        FROM (
            SELECT sugar_g, sodium_mg FROM daily_intake_logs WHERE log_date = ?
            UNION ALL
            SELECT sugar_g, sodium_mg FROM custom_food_logs WHERE log_date = ?
        )
        """,
        (today_str, today_str),
    ).fetchone()
    conn.close()

    prompt = f"""
    Product: {product['name']} ({product['brand']})
    Category: {product['category']}
    Nutrition per 100g: Protein {product['protein_100g']}g, Sugar {product['sugar_100g']}g, Sodium {product['sodium_mg_100g']}mg, Sat Fat {product['sat_fat_100g']}g.
    Ingredients: {product['ingredients_text']}

    User context: Weight {profile['weight_kg']}kg, Protein target {profile['daily_protein_target_g']}g.
    Today's accumulated intake so far: Sugar {totals['s']}g, Sodium {totals['n']}mg.

    Provide:
    1. A concise 2-sentence breakdown of why this product passes or breaches WHO limits.
    2. Explanation of any sneaky additives or INS codes present.
    3. 2 personalized healthy Indian swaps specifically tailored to the user's current nutrition state.

    Format nicely in markdown.
    """

    try:
        text_model = os.environ.get(
            "GROQ_TEXT_MODEL",
            "llama-3.3-70b-versatile",
        )
        chat_completion = client.chat.completions.create(
            model=text_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
        )
        explanation = (chat_completion.choices[0].message.content or "").strip()
        if not explanation:
            return jsonify({"error": "The AI returned an empty explanation."}), 502
        return jsonify({"success": True, "explanation": explanation})
    except Exception:
        app.logger.exception("Groq audit explanation failed")
        return jsonify({"error": "Audit explanation failed. Please try again."}), 502


@app.route("/log-intake", methods=["POST"])
def log_intake():
    try:
        product_id = parse_form_int("product_id")
        grams = parse_form_float(
            "grams_consumed", minimum=0, strict_minimum=True, maximum=1_000_000
        )
        store_remaining = request.form.get("store_remaining") == "1"
        if store_remaining:
            storage_zone = (request.form.get("storage_zone") or "pantry").strip().lower()
            if storage_zone not in STORAGE_ZONES:
                raise ValueError("Choose a valid storage zone.")
            printed_expiry = parse_form_date(
                "printed_expiry",
                default=date.today(),
            ).isoformat()
    except ValueError as exc:
        return form_validation_redirect(str(exc), "scan")

    conn = get_db()
    product_row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    if not product_row:
        conn.close()
        flash("Product not found; scan the item again.", "error")
        return redirect(url_for("scan"))
    product = normalize_product(dict(product_row))

    factor = grams / 100.0
    protein_g = round((product["protein_100g"] or 0.0) * factor, 2)
    sugar_g = round(product["sugar_100g"] * factor, 2)
    sodium_mg = round(product["sodium_mg_100g"] * factor, 1)
    sat_fat_g = round(product["sat_fat_100g"] * factor, 2)
    trans_fat_g = round(product["trans_fat_100g"] * factor, 2)

    conn.execute(
        """
        INSERT INTO daily_intake_logs
        (product_id, log_date, grams_consumed, protein_g, sugar_g, sodium_mg, sat_fat_g, trans_fat_g)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (product_id, date.today().isoformat(), grams, protein_g, sugar_g, sodium_mg, sat_fat_g, trans_fat_g),
    )

    # Optional: store remaining portion in pantry as opened
    if store_remaining:
        opened_today = date.today().isoformat()
        effective = compute_effective_expiry(product["category"], storage_zone, printed_expiry, opened_today)
        conn.execute(
            """
            INSERT INTO pantry_items
            (product_id, storage_zone, printed_expiry, opened_date, effective_expiry, status)
            VALUES (?, ?, ?, ?, ?, 'opened')
            """,
            (product_id, storage_zone, printed_expiry, opened_today, effective),
        )

    conn.commit()
    conn.close()
    flash(f"Logged {grams}g ({protein_g}g protein) of {product['name']} to today's tracker.", "success")
    return redirect(url_for("index"))


@app.route("/pantry")
def pantry():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT pi.*, p.name, p.brand, p.barcode, p.category
        FROM pantry_items pi
        JOIN products p ON pi.product_id = p.id
        WHERE pi.status != 'finished'
        ORDER BY pi.effective_expiry ASC
        """,
    ).fetchall()
    conn.close()

    today = date.today()
    items = []
    for r in rows:
        d = dict(r)
        d["days_left"] = (date.fromisoformat(d["effective_expiry"]) - today).days
        items.append(d)

    return render_template("pantry.html", items=items)


@app.route("/pantry/add", methods=["POST"])
def pantry_add():
    try:
        product_id = parse_form_int("product_id")
        storage_zone = (request.form.get("storage_zone") or "pantry").strip().lower()
        if storage_zone not in STORAGE_ZONES:
            raise ValueError("Choose a valid storage zone.")
        printed_expiry = parse_form_date("printed_expiry").isoformat()
    except ValueError as exc:
        return form_validation_redirect(str(exc), "pantry")

    conn = get_db()
    product = conn.execute(
        "SELECT category FROM products WHERE id = ?",
        (product_id,),
    ).fetchone()
    if not product:
        conn.close()
        return form_validation_redirect("Product not found.", "pantry")
    category = product["category"] or "snacks"
    if category not in PRODUCT_CATEGORIES:
        conn.close()
        return form_validation_redirect("Product has an invalid category.", "pantry")

    opened_now = request.form.get("opened_now") == "1"

    opened_date = date.today().isoformat() if opened_now else None
    status = "opened" if opened_now else "sealed"
    effective_expiry = compute_effective_expiry(category, storage_zone, printed_expiry, opened_date)

    conn.execute(
        """
        INSERT INTO pantry_items
        (product_id, storage_zone, printed_expiry, opened_date, effective_expiry, status)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (product_id, storage_zone, printed_expiry, opened_date, effective_expiry, status),
    )
    conn.commit()
    conn.close()
    flash("Added to pantry tracker.", "success")
    return redirect(url_for("pantry"))


@app.route("/pantry/<int:item_id>/open", methods=["POST"])
def pantry_mark_opened(item_id):
    conn = get_db()
    row = conn.execute(
        """
        SELECT pi.*, p.category
        FROM pantry_items pi
        JOIN products p ON pi.product_id = p.id
        WHERE pi.id = ?
        """,
        (item_id,),
    ).fetchone()
    if not row:
        conn.close()
        return form_validation_redirect("Pantry item not found.", "pantry")
    opened_today = date.today().isoformat()
    effective = compute_effective_expiry(
        row["category"], row["storage_zone"], row["printed_expiry"], opened_today
    )
    conn.execute(
        """
        UPDATE pantry_items
        SET status = 'opened', opened_date = ?, effective_expiry = ?
        WHERE id = ?
        """,
        (opened_today, effective, item_id),
    )
    conn.commit()
    flash("Marked opened today — PAO decay deadline applied.", "info")
    conn.close()
    return redirect(url_for("pantry"))


@app.route("/pantry/<int:item_id>/finish", methods=["POST"])
def pantry_mark_finished(item_id):
    conn = get_db()
    cursor = conn.execute("UPDATE pantry_items SET status = 'finished' WHERE id = ?", (item_id,))
    conn.commit()
    conn.close()
    if cursor.rowcount == 0:
        return form_validation_redirect("Pantry item not found.", "pantry")
    flash("Item removed from active pantry.", "success")
    return redirect(url_for("pantry"))


@app.route("/swaps")
def swaps():
    conn = get_db()
    rows = conn.execute("SELECT * FROM healthy_swaps ORDER BY bad_category, sodium_mg_100g ASC").fetchall()
    categories = sorted({row["bad_category"] for row in rows})
    recent_product = None
    recent_barcode = session.get("last_scanned_barcode")
    if recent_barcode:
        product = conn.execute(
            "SELECT * FROM products WHERE barcode = ?",
            (recent_barcode,),
        ).fetchone()
        if product:
            recent_product = dict(product)
    conn.close()
    return render_template(
        "swaps.html",
        swaps=[dict(r) for r in rows],
        categories=categories,
        recent_product=recent_product,
    )


@app.route("/profile", methods=["POST"])
def update_profile():
    try:
        weight_kg = parse_form_float("weight_kg", minimum=20, maximum=500)
        activity_factor = parse_form_float(
            "activity_factor",
            minimum=0,
            strict_minimum=True,
            maximum=3,
        )
    except ValueError as exc:
        return form_validation_redirect(str(exc), "calendar_view")
    target = round(weight_kg * activity_factor, 1)

    conn = get_db()
    conn.execute(
        """
        INSERT INTO user_profile (id, weight_kg, activity_factor, daily_protein_target_g)
        VALUES (1, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            weight_kg = excluded.weight_kg,
            activity_factor = excluded.activity_factor,
            daily_protein_target_g = excluded.daily_protein_target_g
        """,
        (weight_kg, activity_factor, target),
    )
    conn.commit()
    conn.close()
    flash(f"Daily protein target updated to {target}g ({weight_kg} kg × {activity_factor} g/kg).", "success")
    return redirect(request.referrer or url_for("calendar_view"))


@app.route("/log-food", methods=["POST"])
def log_custom_food():
    try:
        log_date = parse_form_date("log_date", default=date.today()).isoformat()
        protein_g = parse_form_float("protein_g", minimum=0, maximum=1_000_000)
        sugar_g = parse_form_float("sugar_g", 0.0, minimum=0, maximum=1_000_000)
        sodium_mg = parse_form_float("sodium_mg", 0.0, minimum=0, maximum=1_000_000)
        sat_fat_g = parse_form_float("sat_fat_g", 0.0, minimum=0, maximum=1_000_000)
        trans_fat_g = parse_form_float("trans_fat_g", 0.0, minimum=0, maximum=1_000_000)
    except ValueError as exc:
        return form_validation_redirect(str(exc), "calendar_view")

    food_name = (request.form.get("food_name") or "").strip()
    if not food_name:
        return form_validation_redirect(
            "Food name is required.",
            "calendar_view",
            date=log_date,
        )

    conn = get_db()
    conn.execute(
        """
        INSERT INTO custom_food_logs
        (log_date, food_name, protein_g, sugar_g, sodium_mg, sat_fat_g, trans_fat_g)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (log_date, food_name, protein_g, sugar_g, sodium_mg, sat_fat_g, trans_fat_g),
    )
    conn.commit()
    conn.close()
    flash(f"Logged {food_name} ({protein_g}g protein) for {log_date}.", "success")
    return redirect(url_for("calendar_view", date=log_date))


@app.route("/calendar")
def calendar_view():
    selected_str = request.args.get("date") or date.today().isoformat()
    try:
        selected = date.fromisoformat(selected_str)
    except ValueError:
        selected = date.today()
        selected_str = selected.isoformat()

    profile = get_user_profile()
    conn = get_db()

    # Packaged items logged on selected date
    pack_logs = conn.execute(
        """
        SELECT d.id AS log_id, p.name, d.grams_consumed, d.protein_g, d.sugar_g, d.sodium_mg, d.sat_fat_g, d.trans_fat_g, 'pack' AS source
        FROM daily_intake_logs d
        JOIN products p ON d.product_id = p.id
        WHERE d.log_date = ?
        """,
        (selected_str,),
    ).fetchall()

    # Custom food / protein items logged on selected date
    food_logs = conn.execute(
        """
        SELECT id AS log_id, food_name AS name, 0.0 AS grams_consumed, protein_g, sugar_g, sodium_mg, sat_fat_g, trans_fat_g, 'meal' AS source
        FROM custom_food_logs
        WHERE log_date = ?
        """,
        (selected_str,),
    ).fetchall()

    # Dates in this month that have any logged entry (for dot highlights)
    month_prefix = f"{selected.year:04d}-{selected.month:02d}-%"
    active_pack = conn.execute(
        "SELECT DISTINCT log_date FROM daily_intake_logs WHERE log_date LIKE ?", (month_prefix,)
    ).fetchall()
    active_food = conn.execute(
        "SELECT DISTINCT log_date FROM custom_food_logs WHERE log_date LIKE ?", (month_prefix,)
    ).fetchall()

    # 7-day trend ending on selected date
    trend_labels = []
    trend_protein = []
    trend_sugar = []
    trend_sodium = []
    for offset in range(6, -1, -1):
        d = selected - timedelta(days=offset)
        d_str = d.isoformat()
        p_row = conn.execute(
            """
            SELECT COALESCE(SUM(protein_g), 0) AS p, COALESCE(SUM(sugar_g), 0) AS s, COALESCE(SUM(sodium_mg), 0) AS n
            FROM daily_intake_logs WHERE log_date = ?
            """,
            (d_str,),
        ).fetchone()
        m_row = conn.execute(
            """
            SELECT COALESCE(SUM(protein_g), 0) AS p, COALESCE(SUM(sugar_g), 0) AS s, COALESCE(SUM(sodium_mg), 0) AS n
            FROM custom_food_logs WHERE log_date = ?
            """,
            (d_str,),
        ).fetchone()
        trend_labels.append(d.strftime("%b %d"))
        trend_protein.append(round(p_row["p"] + m_row["p"], 1))
        trend_sugar.append(round(p_row["s"] + m_row["s"], 1))
        trend_sodium.append(round(p_row["n"] + m_row["n"], 0))
    conn.close()

    active_dates = {r["log_date"] for r in active_pack} | {r["log_date"] for r in active_food}
    entries = [dict(r) for r in pack_logs] + [dict(r) for r in food_logs]

    totals = {
        "protein_g": round(sum(e["protein_g"] for e in entries), 1),
        "sugar_g": round(sum(e["sugar_g"] for e in entries), 1),
        "sodium_mg": round(sum(e["sodium_mg"] for e in entries), 1),
        "sat_fat_g": round(sum(e["sat_fat_g"] for e in entries), 1),
        "trans_fat_g": round(sum(e["trans_fat_g"] for e in entries), 2),
    }

    target_p = profile["daily_protein_target_g"]
    protein_pct = min(round((totals["protein_g"] / target_p) * 100, 1), 200) if target_p > 0 else 0
    protein_remaining = round(max(0.0, target_p - totals["protein_g"]), 1)
    protein_done = totals["protein_g"] >= target_p

    # Build calendar weeks for current month
    cal = pycal.Calendar(firstweekday=0)
    weeks = cal.monthdayscalendar(selected.year, selected.month)
    month_name = selected.strftime("%B %Y")

    return render_template(
        "calendar.html",
        selected=selected,
        selected_str=selected_str,
        month_name=month_name,
        weeks=weeks,
        active_dates=active_dates,
        profile=profile,
        entries=entries,
        totals=totals,
        protein_pct=protein_pct,
        protein_remaining=protein_remaining,
        protein_done=protein_done,
        limits=WHO_LIMITS,
        trend_labels=trend_labels,
        trend_protein=trend_protein,
        trend_sugar=trend_sugar,
        trend_sodium=trend_sodium,
    )

@app.route("/logs/pack/<int:log_id>/delete", methods=["POST"])
def delete_pack_log(log_id):
    conn = get_db()
    cursor = conn.execute("DELETE FROM daily_intake_logs WHERE id = ?", (log_id,))
    conn.commit()
    conn.close()
    if cursor.rowcount == 0:
        return form_validation_redirect("Packaged log entry not found.", "index")
    flash("Packaged log removed.", "success")
    return redirect(request.referrer or url_for("index"))


@app.route("/logs/pack/<int:log_id>/edit", methods=["POST"])
def edit_pack_log(log_id):
    try:
        grams = parse_form_float(
            "grams_consumed", minimum=0, strict_minimum=True, maximum=1_000_000
        )
    except ValueError as exc:
        return form_validation_redirect(str(exc), "index")

    conn = get_db()
    p = conn.execute(
        """
        SELECT p.protein_100g, p.sugar_100g, p.sodium_mg_100g, p.sat_fat_100g, p.trans_fat_100g
        FROM daily_intake_logs d
        JOIN products p ON d.product_id = p.id
        WHERE d.id = ?
        """,
        (log_id,),
    ).fetchone()
    if not p:
        conn.close()
        return form_validation_redirect("Packaged log entry not found.", "index")
    product = normalize_product(dict(p))
    factor = grams / 100.0
    conn.execute(
        """
        UPDATE daily_intake_logs
        SET grams_consumed = ?,
            protein_g = ?,
            sugar_g = ?,
            sodium_mg = ?,
            sat_fat_g = ?,
            trans_fat_g = ?
        WHERE id = ?
        """,
        (
            grams,
            round(product["protein_100g"] * factor, 2),
            round(product["sugar_100g"] * factor, 2),
            round(product["sodium_mg_100g"] * factor, 1),
            round(product["sat_fat_100g"] * factor, 2),
            round(product["trans_fat_100g"] * factor, 2),
            log_id,
        ),
    )
    conn.commit()
    flash("Portion updated.", "success")
    conn.close()
    return redirect(request.referrer or url_for("index"))


@app.route("/logs/meal/<int:log_id>/delete", methods=["POST"])
def delete_meal_log(log_id):
    conn = get_db()
    cursor = conn.execute("DELETE FROM custom_food_logs WHERE id = ?", (log_id,))
    conn.commit()
    conn.close()
    if cursor.rowcount == 0:
        return form_validation_redirect("Meal entry not found.", "calendar_view")
    flash("Meal entry removed.", "success")
    return redirect(request.referrer or url_for("calendar_view"))

if __name__ == "__main__":
    app.run(debug=True)

import re
import sqlite3
import math
from datetime import date, timedelta
import requests
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
configured_db_path = os.environ.get("PACKGUARD_DB_PATH")
DB_PATH = (
    os.path.abspath(configured_db_path)
    if configured_db_path
    else os.path.join(BASE_DIR, "packguard.db")
)
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")

# WHO adult daily upper benchmarks (2,000 kcal baseline)
WHO_LIMITS = {
    "sugar_g": 25.0,        # Ideal 5% free sugar target (50g is 10% max)
    "sodium_mg": 2000.0,    # < 5g salt/day
    "sat_fat_g": 22.0,      # < 10% kcal/day
    "trans_fat_g": 2.2,     # < 1% kcal/day
}

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _safe_float(value, default=0.0):
    try:
        numeric_value = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return numeric_value if math.isfinite(numeric_value) else default


def normalize_product(product: dict) -> dict:
    normalized = dict(product)
    numeric_defaults = {
        "pack_weight_g": 100.0,
        "serving_size_g": 30.0,
        "protein_100g": 0.0,
        "calories_100g": 0.0,
        "sugar_100g": 0.0,
        "sodium_mg_100g": 0.0,
        "sat_fat_100g": 0.0,
        "trans_fat_100g": 0.0,
    }
    positive_fields = {"pack_weight_g", "serving_size_g"}
    for field, default in numeric_defaults.items():
        value = _safe_float(normalized.get(field, default), default)
        if not math.isfinite(value) or value < 0 or (field in positive_fields and value == 0):
            value = default
        normalized[field] = value

    normalized["name"] = normalized.get("name") or "Unknown Product"
    normalized["brand"] = normalized.get("brand") or "Unknown"
    normalized["category"] = normalized.get("category") or "snacks"
    normalized["ingredients_text"] = normalized.get("ingredients_text") or ""
    return normalized


def fetch_product_by_barcode(barcode: str):
    """Check local SQLite cache first, then fall back to Open Food Facts API."""
    conn = get_db()
    row = conn.execute("SELECT * FROM products WHERE barcode = ?", (barcode,)).fetchone()
    if row:
        conn.close()
        return normalize_product(dict(row))

    url = f"https://world.openfoodfacts.org/api/v2/product/{barcode}.json"
    headers = {"User-Agent": "PackGuard-CS50x/1.0"}
    try:
        resp = requests.get(url, headers=headers, timeout=6)
        data = resp.json()
    except Exception:
        conn.close()
        return None

    if not isinstance(data, dict):
        conn.close()
        return None
    if data.get("status") != 1:
        conn.close()
        return None
    p = data.get("product") or {}
    if not isinstance(p, dict):
        conn.close()
        return None
    nut = p.get("nutriments") or {}
    if not isinstance(nut, dict):
        nut = {}

    # Convert sodium from g to mg if needed
    sodium_g = _safe_float(nut.get("sodium_100g"))
    sodium_mg = round(sodium_g * 1000.0, 1)
    calories_value = nut.get("energy-kcal_100g")
    if calories_value is None:
        calories_value = nut.get("energy-kcal_value")
    if calories_value is not None:
        calories = _safe_float(calories_value)
    else:
        calories = _safe_float(nut.get("energy_100g")) / 4.184

    product = {
        "barcode": barcode,
        "name": p.get("product_name") or "Unknown Product",
        "brand": p.get("brands") or "Unknown",
        "category": map_category(p.get("categories") or ""),
        "pack_weight_g": _safe_float(p.get("product_quantity"), 100.0),
        "serving_size_g": 30.0,
        "protein_100g": _safe_float(nut.get("proteins_100g")),
        "calories_100g": calories,
        "sugar_100g": _safe_float(nut.get("sugars_100g")),
        "sodium_mg_100g": sodium_mg,
        "sat_fat_100g": _safe_float(nut.get("saturated-fat_100g")),
        "trans_fat_100g": _safe_float(nut.get("trans-fat_100g")),
        "ingredients_text": p.get("ingredients_text") or "",
    }

    conn.execute(
        """INSERT OR IGNORE INTO products
        (barcode, name, brand, category, pack_weight_g, serving_size_g,
         protein_100g, calories_100g, sugar_100g, sodium_mg_100g, sat_fat_100g,
         trans_fat_100g, ingredients_text)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            product["barcode"], product["name"], product["brand"], product["category"],
            product["pack_weight_g"], product["serving_size_g"], product["protein_100g"],
            product["calories_100g"],
            product["sugar_100g"], product["sodium_mg_100g"], product["sat_fat_100g"],
            product["trans_fat_100g"], product["ingredients_text"],
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM products WHERE barcode = ?", (barcode,)).fetchone()
    conn.close()
    return normalize_product(dict(row))


def get_category_swaps(category: str, limit: int = 3):
    conn = get_db()
    rows = conn.execute(
        """
        SELECT * FROM healthy_swaps
        WHERE bad_category = ?
        ORDER BY sodium_mg_100g ASC, sugar_100g ASC
        LIMIT ?
        """,
        (category, limit),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def map_category(raw_categories: str) -> str:
    text = str(raw_categories or "").lower()
    if any(k in text for k in ["chip", "crisp", "namkeen", "puff"]):
        return "chips"
    if any(k in text for k in ["biscuit", "cookie", "wafer"]):
        return "biscuits"
    if any(k in text for k in ["beverage", "drink", "soda", "juice"]):
        return "beverage"
    if any(k in text for k in ["milk", "dairy", "yogurt", "curd"]):
        return "dairy"
    if any(k in text for k in ["sauce", "ketchup", "jam", "spread"]):
        return "sauce"
    return "snacks"

def audit_product(product: dict):
    """Evaluate a product against WHO thresholds and detect hidden ingredient aliases."""
    product = normalize_product(product)
    conn = get_db()
    aliases = conn.execute("SELECT alias_term, group_name, severity FROM ingredient_aliases").fetchall()
    conn.close()

    ingredients = (product.get("ingredients_text") or "").lower()
    flagged_aliases = []
    for a in aliases:
        if re.search(rf"\b{re.escape(a['alias_term'].lower())}\b", ingredients):
            flagged_aliases.append(dict(a))

    reasons = []
    status = "WHO-Benchmark Aligned"

    # Per-100g quick screening thresholds
    if product["sugar_100g"] > 15.0:
        reasons.append(f"High sugar ({product['sugar_100g']}g / 100g)")
    if product["sodium_mg_100g"] > 600.0:
        reasons.append(f"High sodium ({product['sodium_mg_100g']}mg / 100g)")
    if product["sat_fat_100g"] > 5.0:
        reasons.append(f"High saturated fat ({product['sat_fat_100g']}g / 100g)")
    if product["trans_fat_100g"] > 0.2:
        reasons.append(f"Contains trans fat ({product['trans_fat_100g']}g / 100g)")

    has_danger = any(a["severity"] == "danger" for a in flagged_aliases)
    if has_danger or len(reasons) >= 2:
        status = "Exceeds WHO Thresholds"
    elif reasons or flagged_aliases:
        status = "Moderate / Watch Portion"

    return {
        "status": status,
        "reasons": reasons,
        "flagged_aliases": flagged_aliases,
    }

def compute_effective_expiry(category: str, storage_zone: str, printed_expiry_str: str, opened_date_str: str = None) -> str:
    """Two-state expiry: uses printed date if sealed, else min(printed, opened + pao_days)."""
    printed = date.fromisoformat(printed_expiry_str)
    if not opened_date_str:
        return printed.isoformat()

    opened = date.fromisoformat(opened_date_str)
    conn = get_db()
    rule = conn.execute(
        "SELECT pao_days FROM pao_rules WHERE category = ? AND storage_zone = ?",
        (category, storage_zone),
    ).fetchone()
    conn.close()

    pao_days = rule["pao_days"] if rule else 7
    pao_expiry = opened + timedelta(days=pao_days)
    return min(printed, pao_expiry).isoformat()

def _table_columns(conn, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {r["name"] for r in rows}

def init_db():
    conn = get_db()
    if os.path.exists(SCHEMA_PATH):
        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            conn.executescript(f.read())

    # Ensure profile & custom meal tables exist even if schema.sql wasn't updated yet
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS user_profile (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            weight_kg REAL NOT NULL DEFAULT 70.0,
            activity_factor REAL NOT NULL DEFAULT 1.0,
            daily_protein_target_g REAL NOT NULL DEFAULT 70.0
        );
        INSERT OR IGNORE INTO user_profile (id, weight_kg, activity_factor, daily_protein_target_g)
        VALUES (1, 70.0, 1.0, 70.0);

        CREATE TABLE IF NOT EXISTS custom_food_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            log_date DATE NOT NULL,
            food_name TEXT NOT NULL,
            protein_g REAL NOT NULL DEFAULT 0.0,
            sugar_g REAL NOT NULL DEFAULT 0.0,
            sodium_mg REAL NOT NULL DEFAULT 0.0,
            sat_fat_g REAL NOT NULL DEFAULT 0.0,
            trans_fat_g REAL NOT NULL DEFAULT 0.0
        );
    """)

    # Safe migrations for existing DB files
    if "protein_100g" not in _table_columns(conn, "products"):
        conn.execute("ALTER TABLE products ADD COLUMN protein_100g REAL DEFAULT 0.0")
    if "calories_100g" not in _table_columns(conn, "products"):
        conn.execute("ALTER TABLE products ADD COLUMN calories_100g REAL NOT NULL DEFAULT 0.0")
    if "protein_g" not in _table_columns(conn, "daily_intake_logs"):
        conn.execute("ALTER TABLE daily_intake_logs ADD COLUMN protein_g REAL NOT NULL DEFAULT 0.0")

    # Remove duplicate seeded swaps on existing databases
    conn.execute("""
        DELETE FROM healthy_swaps
        WHERE id NOT IN (
            SELECT MIN(id) FROM healthy_swaps
            GROUP BY bad_category, swap_name
        )
    """)

    conn.commit()
    conn.close()

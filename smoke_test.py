import io
import os
import sys
import tempfile
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode = True


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def require_form_error(client, path, data):
    response = client.post(path, data=data, follow_redirects=True)
    require(response.status_code == 200, "{} returned {}".format(path, response.status_code))
    require(b"flash-error" in response.data, "{} did not flash a validation error".format(path))


def make_scan_image():
    from PIL import Image

    image = Image.new("RGB", (80, 48), "white")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def main():
    with tempfile.TemporaryDirectory(prefix="packguard-smoke-") as temp_dir:
        os.environ["PACKGUARD_DB_PATH"] = os.path.join(temp_dir, "smoke.db")

        import app as app_module
        import helpers

        app = app_module.app
        app.config["TESTING"] = True
        client = app.test_client()

        routes = ["/", "/scan", "/pantry", "/swaps", "/calendar", "/product/new"]
        for path in routes:
            response = client.get(path)
            require(response.status_code == 200, "{} returned {}".format(path, response.status_code))
            print("{} {}".format(response.status_code, path))

        require_form_error(client, "/product/new", {"name": "Missing barcode"})
        invalid_product = {
            "barcode": "8901111111111",
            "name": "Invalid product",
            "pack_weight_g": "not-a-number",
        }
        require_form_error(client, "/product/new", invalid_product)
        invalid_product["pack_weight_g"] = "100"
        invalid_product["protein_100g"] = "NaN"
        require_form_error(client, "/product/new", invalid_product)
        invalid_product["protein_100g"] = "0"
        invalid_product["serving_size_g"] = "0"
        require_form_error(client, "/product/new", invalid_product)

        product_form = {
            "barcode": "8901234567890",
            "name": "Smoke Test Chips",
            "brand": "PackGuard",
            "category": "chips",
            "pack_weight_g": "100",
            "serving_size_g": "30",
            "protein_100g": "6",
            "sugar_100g": "18",
            "sodium_mg_100g": "780",
            "sat_fat_100g": "8",
            "trans_fat_100g": "0",
        }
        response = client.post("/product/new", data=product_form, follow_redirects=True)
        require(response.status_code == 200, "Valid manual product save failed.")
        conn = helpers.get_db()
        product = conn.execute(
            "SELECT id, barcode FROM products WHERE barcode = ?",
            (product_form["barcode"],),
        ).fetchone()
        require(product is not None, "Manual product was not saved.")
        product_id = product["id"]
        conn.close()

        require_form_error(client, "/log-intake", {"product_id": str(product_id), "grams_consumed": "bad"})
        require_form_error(client, "/log-intake", {"product_id": str(product_id), "grams_consumed": "0"})
        require_form_error(client, "/log-intake", {"product_id": "missing", "grams_consumed": "25"})
        response = client.post(
            "/log-intake",
            data={"product_id": str(product_id), "grams_consumed": "30"},
        )
        require(response.status_code == 302, "Valid intake log did not redirect.")
        conn = helpers.get_db()
        pack_log = conn.execute(
            "SELECT id FROM daily_intake_logs WHERE product_id = ? ORDER BY id DESC LIMIT 1",
            (product_id,),
        ).fetchone()
        conn.close()
        require(pack_log is not None, "Valid intake log was not saved.")
        pack_log_id = pack_log["id"]
        require_form_error(
            client,
            "/logs/pack/{}/edit".format(pack_log_id),
            {"grams_consumed": "Infinity"},
        )
        require_form_error(
            client,
            "/logs/pack/{}/edit".format(pack_log_id),
            {"grams_consumed": "-5"},
        )
        response = client.post(
            "/logs/pack/{}/edit".format(pack_log_id),
            data={"grams_consumed": "35"},
        )
        require(response.status_code == 302, "Valid portion edit did not redirect.")

        require_form_error(client, "/profile", {"weight_kg": "NaN", "activity_factor": "1.2"})
        require_form_error(client, "/profile", {"weight_kg": "70", "activity_factor": "0"})
        require_form_error(client, "/profile", {"activity_factor": "1.2"})
        today = date.today().isoformat()
        require_form_error(
            client,
            "/log-food",
            {"log_date": today, "food_name": "Lunch", "protein_g": "5", "sodium_mg": "-1"},
        )
        require_form_error(
            client,
            "/log-food",
            {"log_date": "not-a-date", "food_name": "Lunch", "protein_g": "5"},
        )
        require_form_error(client, "/log-food", {"log_date": today, "protein_g": "5"})

        response = client.post(
            "/log-food",
            data={
                "log_date": today,
                "food_name": "Smoke Test Lunch",
                "protein_g": "5",
                "sugar_g": "4",
                "sodium_mg": "50",
                "sat_fat_g": "1",
                "trans_fat_g": "0",
            },
        )
        require(response.status_code == 302, "Valid calendar meal did not redirect.")
        conn = helpers.get_db()
        meal_log = conn.execute(
            "SELECT id FROM custom_food_logs WHERE food_name = ? ORDER BY id DESC LIMIT 1",
            ("Smoke Test Lunch",),
        ).fetchone()
        conn.close()
        require(meal_log is not None, "Valid calendar meal was not saved.")

        require_form_error(client, "/pantry/add", {"product_id": "bad"})
        require_form_error(
            client,
            "/pantry/add",
            {"product_id": str(product_id), "storage_zone": "pantry", "printed_expiry": "bad-date"},
        )
        require_form_error(
            client,
            "/pantry/add",
            {"product_id": str(product_id), "storage_zone": "unknown", "printed_expiry": "2027-01-01"},
        )
        response = client.post(
            "/pantry/add",
            data={
                "product_id": str(product_id),
                "storage_zone": "pantry",
                "printed_expiry": "2027-01-01",
                "opened_now": "0",
            },
        )
        require(response.status_code == 302, "Valid pantry add did not redirect.")
        conn = helpers.get_db()
        pantry_item = conn.execute(
            "SELECT id FROM pantry_items WHERE product_id = ? ORDER BY id DESC LIMIT 1",
            (product_id,),
        ).fetchone()
        conn.close()
        require(pantry_item is not None, "Valid pantry item was not saved.")
        item_id = pantry_item["id"]
        require_form_error(client, "/pantry/999999/open", {})
        require_form_error(client, "/pantry/999999/finish", {})
        require_form_error(client, "/logs/pack/999999/delete", {})
        require_form_error(client, "/logs/meal/999999/delete", {})

        conn = helpers.get_db()
        conn.execute(
            """INSERT INTO products
            (barcode, name, brand, category, pack_weight_g, serving_size_g, protein_100g,
             calories_100g, sugar_100g, sodium_mg_100g, sat_fat_100g, trans_fat_100g, ingredients_text)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("8902222222222", "Manual Product With Missing Facts", None, "chips", 100, 30, None, 0, None, None, None, None, None),
        )
        conn.execute(
            """INSERT INTO products
            (barcode, name, brand, category, pack_weight_g, serving_size_g, protein_100g,
             calories_100g, sugar_100g, sodium_mg_100g, sat_fat_100g, trans_fat_100g, ingredients_text)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("12345678", "Unknown Category Product", "Test", "other", 100, 30, 0, 0, 0, 0, 0, 0, ""),
        )
        conn.commit()
        conn.close()

        invalid_barcode = client.get("/api/ai-audit-explain/---")
        require(invalid_barcode.status_code == 400, "AI explain invalid barcode should return 400.")
        require(client.get("/api/ai-swaps/bad").status_code == 400, "AI swaps invalid barcode should return 400.")
        manual_barcode = "8902222222222"
        with patch.dict(os.environ, {"GROQ_API_KEY": "", "GEMINI_API_KEY": ""}, clear=False):
            require(
                client.get("/api/ai-audit-explain/" + manual_barcode).status_code == 503,
                "AI explain without a provider should return 503.",
            )
            swaps_response = client.get("/api/ai-swaps/" + manual_barcode)
            require(swaps_response.status_code == 200, "Curated AI swaps fallback failed.")
            require(len(swaps_response.get_json()["swaps"]) == 3, "Curated swaps should return three entries.")
            require(
                client.get("/api/ai-swaps/12345678").status_code == 503,
                "AI swaps without a provider or category fallback should return 503.",
            )

        bad_swaps_barcode = "12345678"
        with patch.dict(os.environ, {"GROQ_API_KEY": "test-key", "GEMINI_API_KEY": ""}, clear=False):
            with patch.object(app_module, "request_groq_swaps", side_effect=RuntimeError("provider unavailable")):
                require(
                    client.get("/api/ai-swaps/" + bad_swaps_barcode).status_code == 502,
                    "AI swaps provider failure without fallback should return 502.",
                )

        class FakeCompletions:
            def create(self, **kwargs):
                prompt = kwargs["messages"][0]["content"]
                self.prompt = prompt
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="Smoke test explanation"))]
                )

        completions = FakeCompletions()
        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        with patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}, clear=False):
            with patch.object(app_module, "get_groq_client", return_value=fake_client):
                explain_response = client.get("/api/ai-audit-explain/" + manual_barcode)
        require(explain_response.status_code == 200, "AI explain failed for missing nutrition fields.")
        require("Protein 0.0g" in completions.prompt, "Missing protein should normalize to zero.")
        require("Sugar 0.0g" in completions.prompt, "Missing sugar should normalize to zero.")
        require(
            "Today's accumulated intake so far: Sugar 10.3g, Sodium 323.0mg." in completions.prompt,
            "AI explain did not read today's local-date meal logs.",
        )

        class FailedCompletions:
            def create(self, **kwargs):
                raise RuntimeError("test model failure")

        failed_client = SimpleNamespace(chat=SimpleNamespace(completions=FailedCompletions()))
        with patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}, clear=False):
            with patch.object(app_module, "get_groq_client", return_value=failed_client):
                require(
                    client.get("/api/ai-audit-explain/" + manual_barcode).status_code == 502,
                    "AI explain provider failure should return 502.",
                )

        scan_image = make_scan_image()
        with patch.dict(os.environ, {"GROQ_API_KEY": "", "GEMINI_API_KEY": ""}, clear=False):
            response = client.post(
                "/api/scan-barcode-image",
                data={"barcode_image": (io.BytesIO(scan_image), "scan.png")},
            )
            require(response.status_code == 503, "Barcode image scan without a provider should return 503.")
        with patch.dict(os.environ, {"GROQ_API_KEY": "", "GEMINI_API_KEY": "test-key"}, clear=False):
            with patch.object(app_module, "request_gemini_barcode_scan", return_value="Barcode: 8901234567890"):
                response = client.post(
                    "/api/scan-barcode-image",
                    data={"barcode_image": (io.BytesIO(scan_image), "scan.png")},
                )
                require(response.status_code == 502, "Non-digit barcode response should return 502.")
                require("digits-only" in response.get_json()["error"], "Invalid barcode reason was not returned.")
            with patch.object(app_module, "request_gemini_barcode_scan", return_value="0123456789012"):
                response = client.post(
                    "/api/scan-barcode-image",
                    data={"barcode_image": (io.BytesIO(scan_image), "scan.png")},
                )
                require(response.status_code == 200, "Valid OCR barcode response failed.")
                require(
                    response.get_json() == {"success": True, "barcode": "0123456789012"},
                    "Barcode endpoint returned an unexpected response shape.",
                )

        for path, data in (
            ("/profile", {"weight_kg": "70", "activity_factor": "1.2"}),
            ("/pantry/{}/open".format(item_id), {}),
            ("/pantry/{}/finish".format(item_id), {}),
            ("/logs/pack/{}/delete".format(pack_log_id), {}),
            ("/logs/meal/{}/delete".format(meal_log["id"]), {}),
        ):
            response = client.post(path, data=data)
            require(response.status_code == 302, "{} did not redirect cleanly.".format(path))

        print("POST validation, AI API error, missing-nutrition, local-date, and barcode OCR checks passed.")

    print("All smoke tests passed; the repository database was not used.")


if __name__ == "__main__":
    main()

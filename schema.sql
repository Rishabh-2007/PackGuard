-- Products cache (Open Food Facts + custom local entries)
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    brand TEXT DEFAULT 'Unknown',
    category TEXT DEFAULT 'snacks',
    pack_weight_g REAL DEFAULT 100.0,
    serving_size_g REAL DEFAULT 30.0,
    protein_100g REAL DEFAULT 0.0,
    calories_100g REAL NOT NULL DEFAULT 0.0,
    sugar_100g REAL DEFAULT 0.0,
    sodium_mg_100g REAL DEFAULT 0.0,
    sat_fat_100g REAL DEFAULT 0.0,
    trans_fat_100g REAL DEFAULT 0.0,
    ingredients_text TEXT DEFAULT ''
);

-- Disguised sugars, refined oils, and additives
CREATE TABLE IF NOT EXISTS ingredient_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alias_term TEXT UNIQUE NOT NULL,
    group_name TEXT NOT NULL,
    severity TEXT NOT NULL CHECK(severity IN ('warn', 'danger'))
);

-- Cumulative daily intake normalized to actual grams eaten
CREATE TABLE IF NOT EXISTS daily_intake_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL,
    log_date DATE NOT NULL,
    grams_consumed REAL NOT NULL,
    sugar_g REAL NOT NULL,
    sodium_mg REAL NOT NULL,
    sat_fat_g REAL NOT NULL,
    trans_fat_g REAL NOT NULL,
    FOREIGN KEY (product_id) REFERENCES products(id)
);

-- Two-state expiry tracker (Sealed vs. Opened)
CREATE TABLE IF NOT EXISTS pantry_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL,
    storage_zone TEXT NOT NULL CHECK(storage_zone IN ('pantry', 'fridge')),
    printed_expiry DATE NOT NULL,
    opened_date DATE,
    effective_expiry DATE NOT NULL,
    status TEXT NOT NULL DEFAULT 'sealed' CHECK(status IN ('sealed', 'opened', 'finished')),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

-- Period-After-Opening (PAO) decay rules in days
CREATE TABLE IF NOT EXISTS pao_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    storage_zone TEXT NOT NULL,
    pao_days INTEGER NOT NULL,
    UNIQUE(category, storage_zone)
);

-- Healthier swap recommendations by category
CREATE TABLE IF NOT EXISTS healthy_swaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bad_category TEXT NOT NULL,
    swap_name TEXT NOT NULL,
    reason TEXT NOT NULL,
    sugar_100g REAL NOT NULL,
    sodium_mg_100g REAL NOT NULL,
    UNIQUE(bad_category, swap_name)
);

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


-- Seed: Ingredient aliases
INSERT OR IGNORE INTO ingredient_aliases (alias_term, group_name, severity) VALUES
('maltodextrin', 'Hidden Sugar', 'warn'),
('dextrose', 'Hidden Sugar', 'warn'),
('invert syrup', 'Hidden Sugar', 'warn'),
('liquid glucose', 'Hidden Sugar', 'warn'),
('high fructose corn syrup', 'Hidden Sugar', 'danger'),
('palm oil', 'Refined Saturated Fat', 'warn'),
('palmolein', 'Refined Saturated Fat', 'warn'),
('partially hydrogenated', 'Industrial Trans Fat', 'danger'),
('hydrogenated vegetable oil', 'Industrial Trans Fat', 'danger'),
('sucralose', 'Non-Sugar Sweetener', 'warn'),
('acesulfame', 'Non-Sugar Sweetener', 'warn'),
('aspartame', 'Non-Sugar Sweetener', 'warn'),
('monosodium glutamate', 'Flavor Enhancer', 'warn');

-- Seed: PAO decay rules (days safe after opening)
INSERT OR IGNORE INTO pao_rules (category, storage_zone, pao_days) VALUES
('dairy', 'fridge', 3),
('dairy', 'pantry', 1),
('sauce', 'fridge', 30),
('sauce', 'pantry', 7),
('biscuits', 'pantry', 14),
('biscuits', 'fridge', 21),
('chips', 'pantry', 5),
('beverage', 'fridge', 4),
('beverage', 'pantry', 1),
('snacks', 'pantry', 10);

-- Seed: Healthy swaps
INSERT OR IGNORE INTO healthy_swaps (bad_category, swap_name, reason, sugar_100g, sodium_mg_100g) VALUES
('chips', 'Roasted Unsalted Chana', 'High protein & fiber, minimal oil, low sodium', 2.0, 40.0),
('chips', 'Dry-Roasted Makhana (Fox Nuts)', 'Lighter crunch without deep-fried palm oil', 0.5, 120.0),
('chips', 'Plain Air-Popped Popcorn', 'Whole-grain crunch with no added salt or deep-frying', 0.5, 5.0),
('biscuits', 'Dates, Nuts & Seeds Bar', 'Whole-food sweetness with zero refined sugar', 24.0, 20.0),
('biscuits', 'Plain Rolled Oats + Peanut Butter', 'Sustained energy without invert syrup or palm oil', 1.5, 10.0),
('biscuits', 'Plain Whole-Wheat Khakhra', 'Baked whole-grain option with less added sugar', 2.0, 250.0),
('beverage', 'Unsweetened Coconut Water / Chaas', 'Hydration without free sugar spikes', 2.6, 105.0),
('beverage', 'Unsweetened Lemon Water', 'No added sugar and very little sodium', 0.5, 5.0),
('beverage', 'Plain Water', 'Hydration without added sugar, sodium, or calories', 0.0, 0.0),
('snacks', 'Mixed Raw Almonds & Walnuts', 'Healthy fats instead of refined carbs & trans fat', 4.0, 5.0),
('snacks', 'Dry-Roasted Chana', 'More protein and fiber with little added sodium', 2.0, 40.0),
('snacks', 'Fresh Guava or Seasonal Fruit', 'Whole fruit adds fiber without packaged additives', 9.0, 2.0),
('dairy', 'Plain Low-Fat Dahi', 'Unsweetened dairy with protein and less saturated fat', 4.0, 45.0),
('dairy', 'Unsweetened Chaas', 'A lighter, lower-sugar dairy drink', 2.5, 90.0),
('dairy', 'Toned Milk', 'Protein-rich everyday dairy without added sugar', 5.0, 45.0),
('sauce', 'Fresh Mint-Coriander Chutney', 'Fresh herbs without added sugar or excess sodium', 2.0, 120.0),
('sauce', 'Unsalted Tomato Puree', 'Tomato flavor with less sodium than many sauces', 4.0, 10.0),
('sauce', 'Homemade Tomato Chutney', 'Adjustable salt and no required added sugar', 5.0, 90.0);

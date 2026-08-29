-- Milestone 2 — rental expense tracking (schema_version = 2)
-- Additive only. Nothing from Milestone 1 is dropped or rewritten.

-- Reference table for Schedule E buckets. Kept in the DB so future milestones
-- and reports can join against line numbers without hardcoding them.
CREATE TABLE IF NOT EXISTS schedule_e_categories (
  code           TEXT PRIMARY KEY,
  schedule_line  INTEGER,
  label          TEXT NOT NULL,
  notes          TEXT,
  counts_toward_schedule_e INTEGER NOT NULL DEFAULT 1,
  sort_order     INTEGER NOT NULL DEFAULT 0
);

INSERT OR IGNORE INTO schedule_e_categories
  (code, schedule_line, label, notes, counts_toward_schedule_e, sort_order) VALUES
  ('advertising',            5,  'Advertising',                        'Listing fees, marketing', 1, 5),
  ('auto_travel',            6,  'Auto and travel',                    'Mileage, trip costs', 1, 6),
  ('cleaning_maintenance',   7,  'Cleaning and maintenance',           'Routine cleaning', 1, 7),
  ('commissions',            8,  'Commissions',                        'Realtor/agent fees', 1, 8),
  ('insurance',              9,  'Insurance',                          'Landlord/hazard policies', 1, 9),
  ('legal_professional',     10, 'Legal and other professional fees',  'Attorney, CPA', 1, 10),
  ('management_fees',        11, 'Management fees',                    'Property manager', 1, 11),
  ('mortgage_interest',      12, 'Mortgage interest paid to banks',    'Usually from 1098', 1, 12),
  ('other_interest',         13, 'Other interest',                     NULL, 1, 13),
  ('repairs',                14, 'Repairs',                            'Non-capital fixes', 1, 14),
  ('supplies',               15, 'Supplies',                           'Consumables', 1, 15),
  ('taxes',                  16, 'Taxes',                              'Property tax, local', 1, 16),
  ('utilities',              17, 'Utilities',                          'Water, gas, electric, trash', 1, 17),
  ('depreciation',           18, 'Depreciation',                       'Read-only; computed externally', 1, 18),
  ('other',                  19, 'Other',                              'Requires a sub-label', 1, 19),
  ('capital_improvement',    NULL, 'Capital improvement',              'Depreciated, not deducted this year', 0, 90),
  ('personal_not_deductible',NULL, 'Personal / not deductible',        'Excluded from totals', 0, 91),
  ('unclear_needs_review',   NULL, 'Needs review',                     'Default for low-confidence results', 0, 99);

-- Rental properties get real rows now so transactions can key off an id.
CREATE TABLE IF NOT EXISTS properties (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year   INTEGER NOT NULL,
  label      TEXT NOT NULL,
  address    TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (tax_year, label),
  FOREIGN KEY (tax_year) REFERENCES tax_years(year)
);

-- Standing rules learned from the user's own corrections.
CREATE TABLE IF NOT EXISTS expense_rules (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year     INTEGER,
  property_id  INTEGER,
  match_type   TEXT NOT NULL CHECK (match_type IN ('contains','equals','regex')),
  match_value  TEXT NOT NULL,
  category     TEXT NOT NULL,
  sub_label    TEXT,
  priority     INTEGER NOT NULL DEFAULT 100,
  active       INTEGER NOT NULL DEFAULT 1,
  times_applied INTEGER NOT NULL DEFAULT 0,
  created_at   TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE CASCADE,
  FOREIGN KEY (category)    REFERENCES schedule_e_categories(code)
);

CREATE INDEX IF NOT EXISTS idx_rules_active ON expense_rules(active, priority);

CREATE TABLE IF NOT EXISTS receipts (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year       INTEGER NOT NULL,
  property_id    INTEGER,
  file_path      TEXT NOT NULL,
  file_hash      TEXT NOT NULL UNIQUE,
  original_filename TEXT NOT NULL,
  transaction_id INTEGER,
  vendor         TEXT,
  receipt_date   TEXT,
  amount         REAL,
  raw_text       TEXT,
  created_at     TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY (tax_year)       REFERENCES tax_years(year),
  FOREIGN KEY (property_id)    REFERENCES properties(id) ON DELETE SET NULL,
  FOREIGN KEY (transaction_id) REFERENCES transactions(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_receipts_year ON receipts(tax_year);
CREATE INDEX IF NOT EXISTS idx_receipts_txn  ON receipts(transaction_id);

-- Record of every CSV brought in, so a bad import can be traced or undone.
CREATE TABLE IF NOT EXISTS expense_imports (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year      INTEGER NOT NULL,
  property_id   INTEGER,
  source_file   TEXT NOT NULL,
  file_hash     TEXT NOT NULL,
  row_count     INTEGER NOT NULL DEFAULT 0,
  imported_count INTEGER NOT NULL DEFAULT 0,
  skipped_count INTEGER NOT NULL DEFAULT 0,
  column_mapping TEXT,
  created_at    TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE SET NULL
);

-- Extend M1's transactions table.
ALTER TABLE transactions ADD COLUMN property_id     INTEGER REFERENCES properties(id) ON DELETE SET NULL;
ALTER TABLE transactions ADD COLUMN vendor          TEXT;
ALTER TABLE transactions ADD COLUMN sub_label       TEXT;
ALTER TABLE transactions ADD COLUMN import_id       INTEGER REFERENCES expense_imports(id) ON DELETE SET NULL;
ALTER TABLE transactions ADD COLUMN dedupe_key      TEXT;
ALTER TABLE transactions ADD COLUMN entry_method    TEXT NOT NULL DEFAULT 'csv';
ALTER TABLE transactions ADD COLUMN applied_rule_id INTEGER REFERENCES expense_rules(id) ON DELETE SET NULL;
ALTER TABLE transactions ADD COLUMN excluded        INTEGER NOT NULL DEFAULT 0;
ALTER TABLE transactions ADD COLUMN verified_at     TEXT;

CREATE INDEX IF NOT EXISTS idx_transactions_property ON transactions(property_id);
CREATE INDEX IF NOT EXISTS idx_transactions_review   ON transactions(tax_year, needs_review);
CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_dedupe
  ON transactions(tax_year, dedupe_key) WHERE dedupe_key IS NOT NULL;

INSERT OR IGNORE INTO schema_version(version) VALUES (2);

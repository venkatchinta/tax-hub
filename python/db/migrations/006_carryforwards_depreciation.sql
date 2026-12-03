-- Milestone 6 (Track B) — carryforwards & rental depreciation schedules (schema_version = 6)
-- Additive only. Nothing from earlier milestones is dropped or rewritten.

CREATE TABLE IF NOT EXISTS carryforwards (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year            INTEGER NOT NULL,
  kind                TEXT NOT NULL CHECK (
    kind IN ('passive_loss', 'qbi_loss', 'capital_loss_short', 'capital_loss_long', 'charitable')
  ),
  activity_name       TEXT NOT NULL DEFAULT '',
  prior_unallowed     REAL NOT NULL DEFAULT 0,
  current_year_change REAL NOT NULL DEFAULT 0,
  allowed_this_year   REAL NOT NULL DEFAULT 0,
  ending_balance      REAL NOT NULL DEFAULT 0,
  source_form         TEXT,
  notes               TEXT,
  updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (tax_year, kind, activity_name),
  FOREIGN KEY (tax_year) REFERENCES tax_years(year)
);

CREATE INDEX IF NOT EXISTS idx_carryforwards_year ON carryforwards(tax_year, kind);

CREATE TABLE IF NOT EXISTS depreciation_assets (
  id                        INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year                  INTEGER NOT NULL,
  property_id               INTEGER,
  property_label            TEXT NOT NULL,
  description               TEXT NOT NULL,
  asset_kind                TEXT NOT NULL CHECK (
    asset_kind IN (
      'residential_rental',
      'foreign_residential_rental',
      'improvement',
      'appliance_5yr',
      'land_improvement_15yr'
    )
  ),
  placed_in_service         TEXT NOT NULL,
  cost_basis                REAL NOT NULL,
  recovery_years            REAL NOT NULL,
  prior_depreciation        REAL NOT NULL DEFAULT 0,
  current_year_depreciation REAL NOT NULL DEFAULT 0,
  notes                     TEXT,
  created_at                TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY (tax_year)    REFERENCES tax_years(year),
  FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_depreciation_year ON depreciation_assets(tax_year, property_id);

INSERT OR IGNORE INTO schema_version(version) VALUES (6);

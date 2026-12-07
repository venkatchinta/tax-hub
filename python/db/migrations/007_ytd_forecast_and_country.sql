-- Milestone 7 — Multi-country monthly YTD snapshots & estimated payments (schema_version = 7)
-- Additive only. Nothing from earlier milestones is dropped or rewritten.

CREATE TABLE IF NOT EXISTS monthly_ytd_snapshots (
  id                     INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year               INTEGER NOT NULL,
  country_code           TEXT NOT NULL DEFAULT 'US',
  month                  TEXT NOT NULL,
  source_type            TEXT NOT NULL CHECK (
    source_type IN ('paystub', 'brokerage_statement', 'broker_csv', 'manual', 'mcp')
  ),
  source_label           TEXT NOT NULL DEFAULT '',
  wages_ytd              REAL NOT NULL DEFAULT 0,
  federal_withheld_ytd   REAL NOT NULL DEFAULT 0,
  state_withheld_ytd     REAL NOT NULL DEFAULT 0,
  pre_tax_retirement_ytd REAL NOT NULL DEFAULT 0,
  hsa_ytd                REAL NOT NULL DEFAULT 0,
  st_gain_loss_ytd       REAL NOT NULL DEFAULT 0,
  lt_gain_loss_ytd       REAL NOT NULL DEFAULT 0,
  ordinary_dividends_ytd REAL NOT NULL DEFAULT 0,
  qualified_dividends_ytd REAL NOT NULL DEFAULT 0,
  interest_ytd           REAL NOT NULL DEFAULT 0,
  other_income_ytd       REAL NOT NULL DEFAULT 0,
  foreign_tax_paid_ytd   REAL NOT NULL DEFAULT 0,
  unrealized_gain_loss   REAL,
  notes                  TEXT,
  updated_at             TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (tax_year, country_code, month, source_type, source_label),
  FOREIGN KEY (tax_year) REFERENCES tax_years(year)
);

CREATE INDEX IF NOT EXISTS idx_ytd_snapshots_year
  ON monthly_ytd_snapshots(tax_year, country_code, month);

CREATE TABLE IF NOT EXISTS estimated_payments (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year     INTEGER NOT NULL,
  country_code TEXT NOT NULL DEFAULT 'US',
  quarter      TEXT NOT NULL CHECK (quarter IN ('Q1', 'Q2', 'Q3', 'Q4', 'OTHER')),
  jurisdiction TEXT NOT NULL DEFAULT 'federal' CHECK (
    jurisdiction IN ('federal', 'state', 'advance_tax', 'self_assessment')
  ),
  payment_date TEXT NOT NULL,
  amount       REAL NOT NULL,
  notes        TEXT,
  created_at   TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY (tax_year) REFERENCES tax_years(year)
);

CREATE INDEX IF NOT EXISTS idx_estimated_payments_year
  ON estimated_payments(tax_year, country_code, quarter);

INSERT OR IGNORE INTO schema_version(version) VALUES (7);

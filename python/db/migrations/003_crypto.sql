-- Milestone 3 — crypto ledger and Form 8949 (schema_version = 3)
-- Additive only. Nothing from Milestones 1 or 2 is dropped or rewritten.

CREATE TABLE IF NOT EXISTS crypto_accounts (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year   INTEGER NOT NULL,
  label      TEXT NOT NULL,
  kind       TEXT NOT NULL DEFAULT 'exchange' CHECK (kind IN ('exchange','wallet')),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (tax_year, label),
  FOREIGN KEY (tax_year) REFERENCES tax_years(year)
);

-- One row per normalized event from an exchange or wallet export.
CREATE TABLE IF NOT EXISTS crypto_transactions (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year         INTEGER NOT NULL,
  account_id       INTEGER,
  occurred_at      TEXT NOT NULL,          -- ISO 8601, UTC
  kind             TEXT NOT NULL CHECK (kind IN (
                     'buy','sell','trade','transfer_in','transfer_out',
                     'income','spend','fiat_deposit','fiat_withdrawal','unknown')),
  asset            TEXT NOT NULL,
  quantity         REAL NOT NULL,
  usd_value        REAL,                   -- proceeds for disposals, cost for acquisitions
  fee_usd          REAL NOT NULL DEFAULT 0,
  counter_asset    TEXT,                   -- the asset received in a trade
  counter_quantity REAL,
  income_kind      TEXT,                   -- staking, mining, airdrop, interest
  source_file      TEXT,
  external_id      TEXT,
  dedupe_key       TEXT,
  transfer_match_id INTEGER REFERENCES crypto_transactions(id) ON DELETE SET NULL,
  needs_review     INTEGER NOT NULL DEFAULT 1,
  user_verified    INTEGER NOT NULL DEFAULT 0,
  needs_price      INTEGER NOT NULL DEFAULT 0,   -- USD value missing from the source
  notes            TEXT,
  created_at       TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY (tax_year)   REFERENCES tax_years(year),
  FOREIGN KEY (account_id) REFERENCES crypto_accounts(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_crypto_txn_year   ON crypto_transactions(tax_year);
CREATE INDEX IF NOT EXISTS idx_crypto_txn_asset  ON crypto_transactions(asset, occurred_at);
CREATE INDEX IF NOT EXISTS idx_crypto_txn_kind   ON crypto_transactions(tax_year, kind);
CREATE UNIQUE INDEX IF NOT EXISTS idx_crypto_txn_dedupe
  ON crypto_transactions(dedupe_key) WHERE dedupe_key IS NOT NULL;

-- Acquisition lots. Every disposal consumes from these.
CREATE TABLE IF NOT EXISTS crypto_lots (
  id                 INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year           INTEGER NOT NULL,
  asset              TEXT NOT NULL,
  acquired_at        TEXT NOT NULL,
  quantity           REAL NOT NULL,
  remaining_quantity REAL NOT NULL,
  cost_basis_usd     REAL NOT NULL,
  source_transaction_id INTEGER REFERENCES crypto_transactions(id) ON DELETE CASCADE,
  origin             TEXT NOT NULL DEFAULT 'buy',
  created_at         TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_lots_asset ON crypto_lots(asset, acquired_at);

-- A taxable disposition. One row per Form 8949 line before aggregation.
CREATE TABLE IF NOT EXISTS crypto_disposals (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year       INTEGER NOT NULL,
  transaction_id INTEGER NOT NULL REFERENCES crypto_transactions(id) ON DELETE CASCADE,
  asset          TEXT NOT NULL,
  quantity       REAL NOT NULL,
  disposed_at    TEXT NOT NULL,
  proceeds_usd   REAL NOT NULL,
  cost_basis_usd REAL NOT NULL,
  gain_loss_usd  REAL NOT NULL,
  term           TEXT NOT NULL CHECK (term IN ('short','long')),
  method         TEXT NOT NULL DEFAULT 'fifo',
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_disposals_year ON crypto_disposals(tax_year, term);

-- Which lots a disposal consumed, and how much of each. This is the audit trail.
CREATE TABLE IF NOT EXISTS crypto_disposal_lots (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  disposal_id    INTEGER NOT NULL REFERENCES crypto_disposals(id) ON DELETE CASCADE,
  lot_id         INTEGER NOT NULL REFERENCES crypto_lots(id) ON DELETE CASCADE,
  quantity       REAL NOT NULL,
  cost_basis_usd REAL NOT NULL,
  acquired_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_disposal_lots ON crypto_disposal_lots(disposal_id);

CREATE TABLE IF NOT EXISTS crypto_imports (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year       INTEGER NOT NULL,
  account_id     INTEGER REFERENCES crypto_accounts(id) ON DELETE SET NULL,
  source_file    TEXT NOT NULL,
  file_hash      TEXT NOT NULL,
  format         TEXT,
  row_count      INTEGER NOT NULL DEFAULT 0,
  imported_count INTEGER NOT NULL DEFAULT 0,
  skipped_count  INTEGER NOT NULL DEFAULT 0,
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

INSERT OR IGNORE INTO schema_version(version) VALUES (3);

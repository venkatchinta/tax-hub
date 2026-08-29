-- Tax Document Hub — Milestone 1 schema (schema_version = 1)
-- All tables are IF NOT EXISTS and safe to re-run.

CREATE TABLE IF NOT EXISTS schema_version (
  version INTEGER PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS settings (
  key        TEXT PRIMARY KEY,
  value      TEXT NOT NULL,
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS tax_years (
  year         INTEGER PRIMARY KEY,
  profile_json TEXT NOT NULL,
  created_at   TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS documents (
  id                    INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year              INTEGER NOT NULL,
  file_path             TEXT NOT NULL,
  file_hash             TEXT NOT NULL UNIQUE,
  original_filename     TEXT NOT NULL,
  doc_type              TEXT,
  source                TEXT,
  status                TEXT NOT NULL CHECK (status IN ('received','extracted','verified','error')),
  extracted_json        TEXT,
  raw_text              TEXT,
  extraction_model      TEXT,
  extraction_confidence REAL,
  verification_notes    TEXT,
  verified_at           TEXT,
  created_at            TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY (tax_year) REFERENCES tax_years(year)
);

CREATE INDEX IF NOT EXISTS idx_documents_year   ON documents(tax_year);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);

CREATE TABLE IF NOT EXISTS checklist_items (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year        INTEGER NOT NULL,
  category        TEXT NOT NULL,
  doc_type        TEXT NOT NULL,
  expected_source TEXT,
  label           TEXT NOT NULL,
  status          TEXT NOT NULL CHECK (status IN ('not_expected','expected','received','verified')),
  document_id     INTEGER,
  notes           TEXT,
  sort_order      INTEGER NOT NULL DEFAULT 0,
  FOREIGN KEY (tax_year)    REFERENCES tax_years(year),
  FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_checklist_year ON checklist_items(tax_year);

-- Reserved for Milestone 2. Created now so the M2 migration is additive only.
CREATE TABLE IF NOT EXISTS transactions (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year            INTEGER NOT NULL,
  property_label      TEXT,
  transaction_date    TEXT NOT NULL,
  amount              REAL NOT NULL,
  description         TEXT,
  source_file         TEXT,
  category            TEXT,
  category_confidence REAL,
  suggestion_source   TEXT,
  needs_review        INTEGER NOT NULL DEFAULT 1,
  receipt_path        TEXT,
  user_verified       INTEGER NOT NULL DEFAULT 0,
  notes               TEXT,
  created_at          TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_transactions_year ON transactions(tax_year);

-- Embedding provenance. Vectors themselves live in vec0 virtual tables,
-- created separately because they require the sqlite-vec extension.
CREATE TABLE IF NOT EXISTS document_embeddings_meta (
  document_id INTEGER PRIMARY KEY,
  model       TEXT NOT NULL,
  source_text TEXT NOT NULL,
  text_hash   TEXT NOT NULL,
  created_at  TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS transaction_embeddings_meta (
  transaction_id INTEGER PRIMARY KEY,
  model          TEXT NOT NULL,
  source_text    TEXT NOT NULL,
  text_hash      TEXT NOT NULL,
  created_at     TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY (transaction_id) REFERENCES transactions(id) ON DELETE CASCADE
);

INSERT OR IGNORE INTO schema_version(version) VALUES (1);

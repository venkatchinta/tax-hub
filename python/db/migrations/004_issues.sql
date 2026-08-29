-- Milestone 4 — cross-checks, anomaly detection, and the Issues view (schema_version = 4)
-- Additive only. Nothing from earlier milestones is dropped or rewritten.

-- A frozen picture of a completed year, so next year's comparisons do not have
-- to re-derive figures from documents that may since have been edited.
CREATE TABLE IF NOT EXISTS year_snapshots (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year      INTEGER NOT NULL,
  taken_at      TEXT NOT NULL DEFAULT (datetime('now')),
  payload_json  TEXT NOT NULL,
  document_count INTEGER NOT NULL DEFAULT 0,
  is_current    INTEGER NOT NULL DEFAULT 1,
  FOREIGN KEY (tax_year) REFERENCES tax_years(year)
);

CREATE INDEX IF NOT EXISTS idx_snapshots_year ON year_snapshots(tax_year, is_current);

-- One row per finding. Fingerprints keep re-runs from duplicating an issue and
-- let a dismissal survive the next evaluation.
CREATE TABLE IF NOT EXISTS issues (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year       INTEGER NOT NULL,
  fingerprint    TEXT NOT NULL,
  code           TEXT NOT NULL,
  severity       TEXT NOT NULL CHECK (severity IN ('blocker','warning','info')),
  category       TEXT NOT NULL,
  title          TEXT NOT NULL,
  detail         TEXT,
  suggested_action TEXT,
  entity_type    TEXT,
  entity_id      INTEGER,
  status         TEXT NOT NULL DEFAULT 'open'
                 CHECK (status IN ('open','resolved','dismissed')),
  dismiss_reason TEXT,
  first_seen_at  TEXT NOT NULL DEFAULT (datetime('now')),
  last_seen_at   TEXT NOT NULL DEFAULT (datetime('now')),
  resolved_at    TEXT,
  FOREIGN KEY (tax_year) REFERENCES tax_years(year)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_issues_fingerprint ON issues(tax_year, fingerprint);
CREATE INDEX IF NOT EXISTS idx_issues_status ON issues(tax_year, status, severity);
CREATE INDEX IF NOT EXISTS idx_issues_entity ON issues(entity_type, entity_id);

INSERT OR IGNORE INTO schema_version(version) VALUES (4);

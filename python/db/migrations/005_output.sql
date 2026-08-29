-- Milestone 5 — output package generation (schema_version = 5)
-- Additive only. Nothing from earlier milestones is dropped or rewritten.

CREATE TABLE IF NOT EXISTS output_packages (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  tax_year         INTEGER NOT NULL,
  directory        TEXT NOT NULL,
  generated_at     TEXT NOT NULL DEFAULT (datetime('now')),
  readiness_pct    INTEGER NOT NULL DEFAULT 0,
  open_blockers    INTEGER NOT NULL DEFAULT 0,
  exported_anyway  INTEGER NOT NULL DEFAULT 0,
  file_manifest    TEXT NOT NULL,
  FOREIGN KEY (tax_year) REFERENCES tax_years(year)
);

CREATE INDEX IF NOT EXISTS idx_packages_year ON output_packages(tax_year, generated_at);

INSERT OR IGNORE INTO schema_version(version) VALUES (5);

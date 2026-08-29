"""The issues engine.

Running the evaluators is idempotent. A finding that fires again updates its
existing row rather than creating a second one; a finding that stops firing is
auto-resolved; and a dismissal survives every future run, because being told the
same thing you already dismissed is how people learn to ignore the whole list.
"""
from __future__ import annotations

import sqlite3

from issues import snapshot as snap
from issues.evaluators import Finding, run_all

SEVERITY_ORDER = {"blocker": 0, "warning": 1, "info": 2}


def evaluate(conn: sqlite3.Connection, tax_year: int) -> dict:
    """Run every check and reconcile the results with what is already stored."""
    findings = run_all(conn, tax_year)
    seen: set[str] = set()
    created = updated = 0

    for finding in findings:
        fingerprint = finding.fingerprint()
        seen.add(fingerprint)

        existing = conn.execute(
            "SELECT id, status FROM issues WHERE tax_year = ? AND fingerprint = ?",
            (tax_year, fingerprint),
        ).fetchone()

        if existing:
            # A dismissed issue stays dismissed. A resolved one that fires again
            # reopens, because the underlying problem came back.
            status = existing["status"]
            new_status = "dismissed" if status == "dismissed" else "open"
            conn.execute(
                "UPDATE issues SET severity = ?, title = ?, detail = ?, "
                "suggested_action = ?, entity_type = ?, entity_id = ?, status = ?, "
                "last_seen_at = datetime('now'), "
                "resolved_at = CASE WHEN ? = 'open' THEN NULL ELSE resolved_at END "
                "WHERE id = ?",
                (
                    finding.severity, finding.title, finding.detail, finding.suggested_action,
                    finding.entity_type, finding.entity_id, new_status, new_status,
                    existing["id"],
                ),
            )
            updated += 1
        else:
            conn.execute(
                "INSERT INTO issues(tax_year, fingerprint, code, severity, category, title, "
                "detail, suggested_action, entity_type, entity_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    tax_year, fingerprint, finding.code, finding.severity, finding.category,
                    finding.title, finding.detail, finding.suggested_action,
                    finding.entity_type, finding.entity_id,
                ),
            )
            created += 1

    # Anything that no longer fires has been fixed.
    resolved = 0
    stale = conn.execute(
        "SELECT id, fingerprint FROM issues WHERE tax_year = ? AND status = 'open'",
        (tax_year,),
    ).fetchall()
    for row in stale:
        if row["fingerprint"] not in seen:
            conn.execute(
                "UPDATE issues SET status = 'resolved', resolved_at = datetime('now') "
                "WHERE id = ?",
                (row["id"],),
            )
            resolved += 1

    conn.commit()
    return {
        "evaluated": len(findings),
        "created": created,
        "updated": updated,
        "auto_resolved": resolved,
        **counts(conn, tax_year),
    }


def counts(conn: sqlite3.Connection, tax_year: int) -> dict:
    rows = conn.execute(
        "SELECT severity, COUNT(*) n FROM issues WHERE tax_year = ? AND status = 'open' "
        "GROUP BY severity",
        (tax_year,),
    ).fetchall()
    by_severity = {r["severity"]: r["n"] for r in rows}

    dismissed = conn.execute(
        "SELECT COUNT(*) c FROM issues WHERE tax_year = ? AND status = 'dismissed'",
        (tax_year,),
    ).fetchone()["c"]

    return {
        "blockers": by_severity.get("blocker", 0),
        "warnings": by_severity.get("warning", 0),
        "info": by_severity.get("info", 0),
        "dismissed": dismissed,
        "open_total": sum(by_severity.values()),
    }


def list_issues(
    conn: sqlite3.Connection,
    tax_year: int,
    status: str = "open",
    severity: str | None = None,
    category: str | None = None,
) -> list[dict]:
    where = ["tax_year = ?"]
    params: list = [tax_year]

    if status != "all":
        where.append("status = ?")
        params.append(status)
    if severity:
        where.append("severity = ?")
        params.append(severity)
    if category:
        where.append("category = ?")
        params.append(category)

    rows = conn.execute(
        f"SELECT * FROM issues WHERE {' AND '.join(where)} "
        "ORDER BY CASE severity WHEN 'blocker' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, "
        "category, id",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def for_entity(conn: sqlite3.Connection, entity_type: str, entity_id: int) -> list[dict]:
    """Issues attached to one document or transaction, for inline callouts."""
    rows = conn.execute(
        "SELECT * FROM issues WHERE entity_type = ? AND entity_id = ? AND status = 'open' "
        "ORDER BY CASE severity WHEN 'blocker' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END",
        (entity_type, entity_id),
    ).fetchall()
    return [dict(r) for r in rows]


def dismiss(conn: sqlite3.Connection, issue_id: int, reason: str | None = None) -> dict:
    row = conn.execute("SELECT * FROM issues WHERE id = ?", (issue_id,)).fetchone()
    if not row:
        raise ValueError(f"Issue {issue_id} not found")

    conn.execute(
        "UPDATE issues SET status = 'dismissed', dismiss_reason = ? WHERE id = ?",
        (reason, issue_id),
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM issues WHERE id = ?", (issue_id,)).fetchone())


def reopen(conn: sqlite3.Connection, issue_id: int) -> dict:
    conn.execute(
        "UPDATE issues SET status = 'open', dismiss_reason = NULL, resolved_at = NULL "
        "WHERE id = ?",
        (issue_id,),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM issues WHERE id = ?", (issue_id,)).fetchone()
    if not row:
        raise ValueError(f"Issue {issue_id} not found")
    return dict(row)


# ---- readiness ---------------------------------------------------------

def readiness(conn: sqlite3.Connection, tax_year: int) -> dict:
    """Whether the year is ready to export.

    A blocker means filing on this would likely be wrong, so the gate is closed
    until each one is fixed or explicitly dismissed. Warnings never block — the
    user decides what is worth chasing.
    """
    issue_counts = counts(conn, tax_year)

    checklist = conn.execute(
        "SELECT status, COUNT(*) n FROM checklist_items WHERE tax_year = ? "
        "AND status != 'not_expected' GROUP BY status",
        (tax_year,),
    ).fetchall()
    by_status = {r["status"]: r["n"] for r in checklist}
    expected = sum(by_status.values())
    verified = by_status.get("verified", 0)

    blockers = issue_counts["blockers"]
    return {
        "tax_year": tax_year,
        "ready": blockers == 0 and expected > 0 and verified == expected,
        "blocked_by": blockers,
        "documents": {
            "expected": expected,
            "verified": verified,
            "pct": round(100 * verified / expected) if expected else 0,
        },
        **issue_counts,
    }


def snapshot_year(conn: sqlite3.Connection, tax_year: int) -> dict:
    """Freeze the year so next year has something to compare against."""
    payload = snap.save(conn, tax_year)
    return {
        "tax_year": tax_year,
        "documents": len(payload["documents"]),
        "properties": len(payload["rental"]["properties"]),
    }

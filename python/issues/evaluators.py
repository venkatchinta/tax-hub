"""Evaluators.

Each evaluator inspects one year and yields Finding objects. They are pure
functions of the database plus the prior-year snapshot — no model, no network,
no writes — which keeps every finding reproducible and explainable.

Severity means:
    blocker  — filing on this would likely be wrong
    warning  — probably fine, but worth a look
    info     — context, no action implied
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field

from issues import snapshot as snap
from models import schedule_e

# Relative change that counts as worth mentioning.
YOY_THRESHOLD = 0.30
YOY_ABSOLUTE_FLOOR = 500.0   # ignore big percentage swings on trivial amounts

REGISTRY: list = []


@dataclass
class Finding:
    code: str
    severity: str
    category: str
    title: str
    detail: str = ""
    suggested_action: str = ""
    entity_type: str | None = None
    entity_id: int | None = None
    key: str = ""          # distinguishes findings from the same evaluator

    def fingerprint(self) -> str:
        return f"{self.code}:{self.key or f'{self.entity_type}:{self.entity_id}'}"


@dataclass
class Context:
    conn: sqlite3.Connection
    tax_year: int
    prior: dict | None = None
    current: dict = field(default_factory=dict)


def evaluator(func):
    REGISTRY.append(func)
    return func


def _money(value: float) -> str:
    return f"${value:,.2f}"


def _pct(current: float, prior: float) -> float:
    return (current - prior) / abs(prior) if prior else 0.0


# =======================================================================
# Missing documents
# =======================================================================

@evaluator
def missing_expected_documents(ctx: Context):
    """The profile said to expect it and it never arrived."""
    rows = ctx.conn.execute(
        "SELECT id, label, doc_type, category, expected_source, status "
        "FROM checklist_items WHERE tax_year = ? AND status = 'expected'",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        yield Finding(
            code="missing_document",
            severity="blocker",
            category="documents",
            title=f"{row['label']} has not been added",
            detail=(
                f"Your profile expects a {row['doc_type']}"
                + (f" from {row['expected_source']}" if row["expected_source"] else "")
                + ", but nothing has been filed against it."
            ),
            suggested_action=(
                "Add the document, or edit your profile if you no longer expect it."
            ),
            entity_type="checklist_item",
            entity_id=row["id"],
            key=f"checklist:{row['id']}",
        )


@evaluator
def received_but_unverified(ctx: Context):
    """Extracted but never confirmed. The figures do not count yet."""
    rows = ctx.conn.execute(
        "SELECT id, doc_type, source, original_filename FROM documents "
        "WHERE tax_year = ? AND status IN ('extracted', 'error')",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        yield Finding(
            code="unverified_document",
            severity="blocker",
            category="documents",
            title=f"{row['doc_type'] or 'A document'} is waiting for your review",
            detail=(
                f"{row['original_filename']} was read but you have not confirmed the figures. "
                "Nothing counts toward your return until you do."
            ),
            suggested_action="Open the document and confirm or correct each field.",
            entity_type="document",
            entity_id=row["id"],
            key=f"document:{row['id']}",
        )


@evaluator
def document_present_last_year_absent_now(ctx: Context):
    """You had one last year and nothing this year — often a forgotten account."""
    if not ctx.prior:
        return

    current_types = {
        (d["doc_type"], (d.get("source") or "").lower())
        for d in ctx.current.get("documents", [])
    }
    current_bare = {t for t, _ in current_types}

    checklist_types = {
        item["doc_type"] for item in ctx.current.get("checklist", [])
    }

    for prior_doc in ctx.prior.get("documents", []):
        doc_type = prior_doc["doc_type"]
        source = (prior_doc.get("source") or "").lower()
        if (doc_type, source) in current_types or doc_type in current_bare:
            continue
        if doc_type in checklist_types:
            continue  # already covered by the missing-document check

        yield Finding(
            code="missing_vs_prior_year",
            severity="warning",
            category="documents",
            title=f"You filed a {doc_type} last year but not this year",
            detail=(
                f"Last year's return included a {doc_type}"
                + (f" from {prior_doc['source']}" if prior_doc.get("source") else "")
                + ". Nothing similar has been added for this year."
            ),
            suggested_action=(
                "Add it if the account is still open, or ignore this if you closed it."
            ),
            key=f"prior_doc:{doc_type}:{source}",
        )


# =======================================================================
# Year-over-year deltas
# =======================================================================

@evaluator
def year_over_year_field_deltas(ctx: Context):
    """A figure moved sharply against last year. Usually real, sometimes a misread."""
    if not ctx.prior:
        return

    for doc in ctx.current.get("documents", []):
        prior_doc = snap.find_document(ctx.prior, doc["doc_type"], doc.get("source"))
        if not prior_doc:
            continue

        for field_name, value in doc["fields"].items():
            prior_value = prior_doc["fields"].get(field_name)
            if not isinstance(prior_value, (int, float)) or prior_value == 0:
                continue
            if abs(value) < YOY_ABSOLUTE_FLOOR and abs(prior_value) < YOY_ABSOLUTE_FLOOR:
                continue

            change = _pct(value, prior_value)
            if abs(change) < YOY_THRESHOLD:
                continue

            direction = "up" if change > 0 else "down"
            label = field_name.replace("_box", " (box ").replace("_", " ")
            if "(box" in label:
                label += ")"

            yield Finding(
                code="yoy_delta",
                severity="warning",
                category="consistency",
                title=(
                    f"{doc['doc_type']} {label} is {direction} {abs(change):.0%} "
                    "from last year"
                ),
                detail=(
                    f"{_money(prior_value)} last year, {_money(value)} this year"
                    + (f", on the {doc['doc_type']} from {doc['source']}" if doc.get("source") else "")
                    + "."
                ),
                suggested_action=(
                    "Check the figure against the source document. A large swing is often "
                    "real, but it is also what a misread digit looks like."
                ),
                entity_type="document",
                entity_id=doc["id"],
                key=f"yoy:{doc['doc_type']}:{doc.get('source')}:{field_name}",
            )


@evaluator
def rental_total_swing(ctx: Context):
    if not ctx.prior:
        return

    prior_props = ctx.prior.get("rental", {}).get("properties", {})
    for label, current in ctx.current.get("rental", {}).get("properties", {}).items():
        prior = prior_props.get(label)
        if not prior:
            continue
        prior_total = prior.get("total_deductible", 0.0)
        current_total = current.get("total_deductible", 0.0)
        if prior_total < YOY_ABSOLUTE_FLOOR:
            continue

        change = _pct(current_total, prior_total)
        if abs(change) < YOY_THRESHOLD:
            continue

        yield Finding(
            code="rental_yoy_swing",
            severity="warning",
            category="rental",
            title=(
                f"{label} expenses are {'up' if change > 0 else 'down'} "
                f"{abs(change):.0%} from last year"
            ),
            detail=(
                f"{_money(prior_total)} last year, {_money(current_total)} this year. "
                "A drop often means a bank export was never imported."
            ),
            suggested_action="Confirm every card and bank statement for the year is in.",
            key=f"rental_swing:{label}",
        )


# =======================================================================
# Cross-document consistency
# =======================================================================

@evaluator
def duplicate_documents(ctx: Context):
    """Two verified documents of the same type from the same issuer."""
    rows = ctx.conn.execute(
        "SELECT doc_type, source, COUNT(*) n, GROUP_CONCAT(id) ids FROM documents "
        "WHERE tax_year = ? AND status = 'verified' AND source IS NOT NULL "
        "GROUP BY doc_type, LOWER(source) HAVING n > 1",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        yield Finding(
            code="duplicate_document",
            severity="warning",
            category="consistency",
            title=f"{row['n']} {row['doc_type']} forms from {row['source']}",
            detail=(
                "Two documents of the same type from the same issuer usually means one is a "
                "corrected version or a duplicate copy. Filing both would double-count."
            ),
            suggested_action="Keep the correct one and remove the other.",
            key=f"dupe:{row['doc_type']}:{(row['source'] or '').lower()}",
        )


@evaluator
def hsa_contributions_over_limit(ctx: Context):
    """5498-SA above the statutory family limit is worth a second look."""
    for doc in ctx.current.get("documents", []):
        if doc["doc_type"] != "5498-SA":
            continue
        total = doc["fields"].get("total_contributions_box3")
        if isinstance(total, (int, float)) and total > 10_300:
            yield Finding(
                code="hsa_over_limit",
                severity="warning",
                category="consistency",
                title=f"HSA contributions of {_money(total)} look high",
                detail=(
                    "This exceeds the usual family contribution limit including catch-up. "
                    "An excess contribution is taxable if it is not withdrawn."
                ),
                suggested_action="Verify box 3 against the form, then check with your custodian.",
                entity_type="document",
                entity_id=doc["id"],
                key=f"hsa:{doc['id']}",
            )


@evaluator
def mortgage_interest_without_1098(ctx: Context):
    """A property with a mortgage but no 1098 filed against it."""
    profile_row = ctx.conn.execute(
        "SELECT profile_json FROM tax_years WHERE year = ?", (ctx.tax_year,)
    ).fetchone()
    if not profile_row:
        return
    try:
        profile = json.loads(profile_row["profile_json"])
    except ValueError:
        return

    filed_1098 = ctx.conn.execute(
        "SELECT COUNT(*) c FROM documents WHERE tax_year = ? AND doc_type = '1098' "
        "AND status = 'verified'",
        (ctx.tax_year,),
    ).fetchone()["c"]

    expected = 0
    if (profile.get("primary_home") or {}).get("has_mortgage"):
        expected += 1
    expected += sum(1 for r in profile.get("rentals", []) if r.get("has_mortgage"))

    if expected and filed_1098 < expected:
        yield Finding(
            code="missing_1098",
            severity="blocker",
            category="consistency",
            title=f"{expected - filed_1098} mortgage interest statement(s) missing",
            detail=(
                f"Your profile lists {expected} mortgaged propert"
                f"{'y' if expected == 1 else 'ies'} but only {filed_1098} verified 1098"
                f"{'' if filed_1098 == 1 else 's'} are filed. Mortgage interest is usually "
                "one of the largest deductions on the return."
            ),
            suggested_action="Download the missing 1098 from your servicer.",
            key="missing_1098",
        )


@evaluator
def rental_1098_also_claimed_as_expense(ctx: Context):
    """Mortgage interest claimed twice — once from the 1098, once as a transaction."""
    manual = ctx.conn.execute(
        "SELECT COUNT(*) n, COALESCE(SUM(amount), 0) total FROM transactions "
        "WHERE tax_year = ? AND category = 'mortgage_interest' AND user_verified = 1 "
        "AND excluded = 0",
        (ctx.tax_year,),
    ).fetchone()

    if not manual["n"]:
        return

    has_1098 = ctx.conn.execute(
        "SELECT COUNT(*) c FROM documents WHERE tax_year = ? AND doc_type = '1098' "
        "AND status = 'verified'",
        (ctx.tax_year,),
    ).fetchone()["c"]

    if has_1098:
        yield Finding(
            code="mortgage_interest_double_counted",
            severity="blocker",
            category="rental",
            title="Mortgage interest may be counted twice",
            detail=(
                f"{manual['n']} transaction(s) totaling {_money(manual['total'])} are "
                "categorized as mortgage interest, and a 1098 is also on file. Schedule E "
                "line 12 should come from the 1098, not from bank transactions."
            ),
            suggested_action=(
                "Recategorize those transactions, or exclude them, so the interest is "
                "claimed once."
            ),
            key="mortgage_double_count",
        )


# =======================================================================
# Rental
# =======================================================================

@evaluator
def unverified_rental_transactions(ctx: Context):
    unverified = ctx.current.get("rental", {}).get("unverified_transactions", 0)
    if not unverified:
        return

    total = ctx.conn.execute(
        "SELECT COALESCE(SUM(amount), 0) t FROM transactions WHERE tax_year = ? "
        "AND user_verified = 0 AND excluded = 0",
        (ctx.tax_year,),
    ).fetchone()["t"]

    yield Finding(
        code="unverified_transactions",
        severity="blocker",
        category="rental",
        title=f"{unverified} rental transaction(s) are unconfirmed",
        detail=(
            f"{_money(total)} of expenses have a suggested category but no confirmation. "
            "None of it reaches your Schedule E totals yet."
        ),
        suggested_action="Work through the review queue on the rental expenses page.",
        key="unverified_transactions",
    )


@evaluator
def rental_missing_common_categories(ctx: Context):
    """A rental with no insurance or tax expense usually means a gap, not a saving."""
    expected = {
        "insurance": "insurance",
        "taxes": "property tax",
    }
    for label, data in ctx.current.get("rental", {}).get("properties", {}).items():
        categories = data.get("categories", {})
        if not categories:
            continue  # nothing imported yet; a different check covers that
        for code, human in expected.items():
            if categories.get(code, {}).get("total", 0) > 0:
                continue
            yield Finding(
                code="rental_missing_category",
                severity="warning",
                category="rental",
                title=f"{label} has no {human} expense recorded",
                detail=(
                    f"Most rentals carry {human} every year. Nothing is categorized under it "
                    "for this property."
                ),
                suggested_action=(
                    f"Check whether the {human} payment is in an export you have not imported, "
                    "or add it manually."
                ),
                key=f"rental_missing:{label}:{code}",
            )


@evaluator
def large_repair_might_be_capital(ctx: Context):
    """A four-figure repair is often an improvement, and the difference matters."""
    rows = ctx.conn.execute(
        "SELECT id, vendor, description, amount, transaction_date FROM transactions "
        "WHERE tax_year = ? AND category = 'repairs' AND user_verified = 1 "
        "AND excluded = 0 AND amount >= 2500",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        yield Finding(
            code="large_repair",
            severity="warning",
            category="rental",
            title=f"{_money(row['amount'])} repair from {row['vendor'] or 'an unnamed vendor'}",
            detail=(
                "A repair restores original condition and deducts this year. Work at this size "
                "is often a capital improvement instead, which is depreciated over years."
            ),
            suggested_action=(
                "If this replaced or upgraded something rather than fixing it, recategorize it "
                "as a capital improvement."
            ),
            entity_type="transaction",
            entity_id=row["id"],
            key=f"large_repair:{row['id']}",
        )


# =======================================================================
# Crypto
# =======================================================================

@evaluator
def crypto_missing_prices(ctx: Context):
    rows = ctx.conn.execute(
        "SELECT COUNT(*) c FROM crypto_transactions WHERE tax_year = ? AND needs_price = 1",
        (ctx.tax_year,),
    ).fetchone()
    if not rows["c"]:
        return

    yield Finding(
        code="crypto_missing_price",
        severity="blocker",
        category="crypto",
        title=f"{rows['c']} crypto transaction(s) have no USD value",
        detail=(
            "Some exports, Kraken ledgers in particular, omit USD values. Without them a gain "
            "cannot be computed, and the app will not guess a price."
        ),
        suggested_action="Enter the value for each flagged transaction, then recompute.",
        key="crypto_missing_price",
    )


@evaluator
def crypto_unmatched_transfers(ctx: Context):
    rows = ctx.conn.execute(
        "SELECT id, kind, asset, quantity, occurred_at FROM crypto_transactions "
        "WHERE tax_year = ? AND kind IN ('transfer_in','transfer_out') "
        "AND transfer_match_id IS NULL",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        outgoing = row["kind"] == "transfer_out"
        yield Finding(
            code="unmatched_transfer",
            severity="blocker",
            category="crypto",
            title=(
                f"Unpaired transfer {'out of' if outgoing else 'into'} "
                f"{row['quantity']:g} {row['asset']}"
            ),
            detail=(
                "An unpaired transfer out looks like a sale, and an unpaired transfer in has no "
                "cost basis behind it. Either way the gain will be wrong."
                if outgoing else
                "This deposit has no matching withdrawal from an account you own, so there is no "
                "basis behind it. It would be treated as zero-basis on sale."
            ),
            suggested_action=(
                "Pair it with the other side on the crypto page, or reclassify it if it really "
                "was a sale or a gift."
            ),
            entity_type="crypto_transaction",
            entity_id=row["id"],
            key=f"unmatched_transfer:{row['id']}",
        )


@evaluator
def crypto_zero_basis_disposals(ctx: Context):
    rows = ctx.conn.execute(
        "SELECT id, asset, quantity, proceeds_usd, disposed_at FROM crypto_disposals "
        "WHERE tax_year = ? AND cost_basis_usd = 0 AND proceeds_usd > 0",
        (ctx.tax_year,),
    ).fetchall()

    for row in rows:
        yield Finding(
            code="zero_basis_disposal",
            severity="warning",
            category="crypto",
            title=f"{row['quantity']:g} {row['asset']} sold with no cost basis",
            detail=(
                f"The full {_money(row['proceeds_usd'])} is being reported as gain because no "
                "acquisition was found for this asset. That overstates your tax."
            ),
            suggested_action=(
                "Import the account where you originally bought it, including prior years."
            ),
            entity_type="crypto_disposal",
            entity_id=row["id"],
            key=f"zero_basis:{row['id']}",
        )


@evaluator
def crypto_unreviewed(ctx: Context):
    count = ctx.conn.execute(
        "SELECT COUNT(*) c FROM crypto_transactions WHERE tax_year = ? AND user_verified = 0",
        (ctx.tax_year,),
    ).fetchone()["c"]
    if not count:
        return

    yield Finding(
        code="crypto_unreviewed",
        severity="warning",
        category="crypto",
        title=f"{count} crypto transaction(s) have not been reviewed",
        detail=(
            "Parsers classify each row from the export's own labels, which are not always right, "
            "especially for conversions and DeFi activity."
        ),
        suggested_action="Skim the transaction list and confirm the classifications.",
        key="crypto_unreviewed",
    )


@evaluator
def crypto_reported_but_no_1099b_match(ctx: Context):
    """Crypto proceeds far below a broker 1099-B suggests a missing export."""
    crypto = ctx.current.get("crypto", {})
    crypto_proceeds = crypto["short_term"]["proceeds"] + crypto["long_term"]["proceeds"]
    if crypto_proceeds > 0:
        return

    has_activity = ctx.conn.execute(
        "SELECT COUNT(*) c FROM crypto_transactions WHERE tax_year = ?", (ctx.tax_year,)
    ).fetchone()["c"]
    if not has_activity:
        return

    sales = ctx.conn.execute(
        "SELECT COUNT(*) c FROM crypto_transactions WHERE tax_year = ? "
        "AND kind IN ('sell','trade','spend')",
        (ctx.tax_year,),
    ).fetchone()["c"]
    if not sales:
        return

    yield Finding(
        code="crypto_not_computed",
        severity="blocker",
        category="crypto",
        title="Crypto sales are recorded but no gains have been computed",
        detail=(
            f"{sales} disposition(s) are in the ledger but the cost basis has not been rebuilt, "
            "so Form 8949 would come out empty."
        ),
        suggested_action="Run the recompute on the crypto page.",
        key="crypto_not_computed",
    )


# =======================================================================
# Runner
# =======================================================================

def run_all(conn: sqlite3.Connection, tax_year: int) -> list[Finding]:
    ctx = Context(
        conn=conn,
        tax_year=tax_year,
        prior=snap.load(conn, tax_year - 1),
        current=snap.build(conn, tax_year),
    )

    findings: list[Finding] = []
    for evaluate in REGISTRY:
        try:
            findings.extend(evaluate(ctx))
        except Exception as exc:  # one broken check must not hide the others
            findings.append(Finding(
                code="evaluator_error",
                severity="info",
                category="system",
                title=f"A check could not run: {evaluate.__name__}",
                detail=str(exc),
                key=f"error:{evaluate.__name__}",
            ))
    return findings

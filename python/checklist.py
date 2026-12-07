"""Turn a tax profile into the list of documents to expect this year."""
from __future__ import annotations

from models.profile import TaxProfile


def _build_india(profile: TaxProfile) -> list[dict]:
    items: list[dict] = []

    def add(category: str, doc_type: str, label: str, source: str | None = None) -> None:
        items.append(
            {"category": category, "doc_type": doc_type, "label": label, "expected_source": source}
        )

    if profile.expect_federal_return or profile.is_prior_year_archive:
        add("returns", "in_itr", "Filed Income Tax Return (ITR)")

    if profile.is_prior_year_archive:
        return items

    for employer in profile.employers:
        if employer.expects_w2:
            add("income", "in_form16", f"Form 16 from {employer.name}", employer.name)

    for account in profile.brokerages:
        if account.expects_1099_b or account.expects_1099_div:
            add("income", "in_capital_gains", f"Capital Gains & Dividend Statement — {account.institution}", account.institution)

    add("income", "in_ais_26as", "AIS / Form 26AS Annual Information Statement")

    for rental in profile.rentals:
        add("rental", "property_tax_statement", f"Municipal / property tax receipt — {rental.label}", rental.label)
        add("rental", "insurance_statement", f"Insurance statement — {rental.label}", rental.label)

    if profile.has_foreign_accounts:
        countries = [c.strip() for c in profile.foreign_account_countries if c.strip()]
        for country in countries or ["Foreign"]:
            add(
                "other",
                "foreign_account_statement",
                f"Foreign asset statement — {country} (Schedule FA)",
                country,
            )

    for exchange in profile.crypto_exchanges:
        add("other", "unknown", f"VDA / Crypto transaction CSV — {exchange}", exchange)

    return items


def build(profile: TaxProfile) -> list[dict]:
    if (profile.country_code or "US").strip().upper() == "IN":
        return _build_india(profile)

    items: list[dict] = []

    def add(category: str, doc_type: str, label: str, source: str | None = None) -> None:
        items.append(
            {"category": category, "doc_type": doc_type, "label": label, "expected_source": source}
        )

    if profile.expect_federal_return or (
        profile.is_prior_year_archive
        and not profile.expect_state_return
        and not profile.expect_irs_transcript
    ):
        add("returns", "tax_return_federal", "Filed Federal Tax Return (Form 1040)")

    if profile.expect_state_return:
        st = (profile.state_code or "").strip().upper()
        add(
            "returns",
            "tax_return_state",
            f"Filed State Tax Return{f' ({st})' if st else ''}",
            st or None,
        )

    if profile.expect_irs_transcript:
        add("returns", "irs_transcript", "IRS Tax Return / Account Transcript")

    for employer in profile.employers:
        if employer.expects_w2:
            add("income", "W-2", f"W-2 from {employer.name}", employer.name)

    for account in profile.brokerages:
        if account.expects_1099_b:
            add("income", "1099-B", f"1099-B from {account.institution}", account.institution)
        if account.expects_1099_da:
            add("income", "1099-DA", f"1099-DA from {account.institution}", account.institution)
        if account.expects_1099_div:
            add("income", "1099-DIV", f"1099-DIV from {account.institution}", account.institution)
        if account.expects_1099_int:
            add("income", "1099-INT", f"1099-INT from {account.institution}", account.institution)

    if profile.has_k1:
        add("income", "K-1", "Schedule K-1")

    if profile.has_retirement_distributions:
        add("income", "1099-R", "1099-R retirement / IRA distribution")

    if profile.primary_home:
        home = profile.primary_home
        if home.has_mortgage:
            servicer = home.mortgage_servicer or "mortgage servicer"
            add("primary_home", "1098", f"1098 mortgage interest from {servicer}", home.mortgage_servicer)
        add("primary_home", "property_tax_statement", "Property tax statement (primary home)")

    for rental in profile.rentals:
        suffix = f" ({rental.country})" if rental.is_foreign and rental.country else (" (Foreign)" if rental.is_foreign else "")
        if rental.has_mortgage:
            servicer = rental.mortgage_servicer or "mortgage servicer"
            add("rental", "1098", f"1098 mortgage interest — {rental.label}{suffix} ({servicer})", rental.mortgage_servicer)
        add("rental", "property_tax_statement", f"Property tax statement — {rental.label}{suffix}", rental.label)
        add("rental", "insurance_statement", f"Insurance statement — {rental.label}{suffix}", rental.label)
        if rental.has_hoa:
            add("rental", "hoa_statement", f"HOA statement — {rental.label}{suffix}", rental.label)

    if profile.has_hsa:
        custodian = profile.hsa_custodian
        add("hsa", "5498-SA", f"5498-SA HSA contributions{f' from {custodian}' if custodian else ''}", custodian)
        add("hsa", "1099-SA", f"1099-SA HSA distributions{f' from {custodian}' if custodian else ''}", custodian)

    if profile.has_student_loans:
        add("other", "1098-E", "1098-E student loan interest")

    if profile.has_marketplace_insurance:
        add("other", "1095-A", "1095-A marketplace health coverage")

    if profile.has_charitable_donations:
        add("other", "charitable_receipt", "Charitable donation receipt(s)")

    if profile.purchased_vehicle:
        add("other", "vehicle_purchase", "Vehicle purchase agreement / sales tax receipt")

    if profile.has_foreign_accounts:
        countries = [c.strip() for c in profile.foreign_account_countries if c.strip()]
        if countries:
            for country in countries:
                add(
                    "other",
                    "foreign_account_statement",
                    f"Foreign financial account statement — {country} (Schedule B Part III / FBAR)",
                    country,
                )
        else:
            add(
                "other",
                "foreign_account_statement",
                "Foreign financial account statement (Schedule B Part III / FBAR)",
            )

    for exchange in profile.crypto_exchanges:
        add("other", "unknown", f"Transaction CSV export — {exchange}", exchange)

    return items


def summary(profile: TaxProfile) -> dict:
    items = build(profile)
    by_category: dict[str, int] = {}
    for item in items:
        by_category[item["category"]] = by_category.get(item["category"], 0) + 1
    return {"total": len(items), "by_category": by_category}

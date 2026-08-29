"""Generate synthetic tax-form PDFs for testing extraction.

Every figure here is invented. Nothing in fixtures/synthetic/ contains real
taxpayer data, which is why it is the one PDF path the .gitignore allows.

    python scripts/make_fixtures.py
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.units import inch
    from reportlab.pdfgen import canvas
except ImportError:
    sys.exit("Install reportlab first:  pip install reportlab")

OUT = Path(__file__).parent.parent / "fixtures" / "synthetic"
YEAR = 2025


def _form(path: Path, title: str, header: list[tuple[str, str]], boxes: list[tuple[str, str, str]]):
    c = canvas.Canvas(str(path), pagesize=letter)
    width, height = letter

    c.setFont("Helvetica-Bold", 14)
    c.drawString(inch, height - inch, title)
    c.setFont("Helvetica", 9)
    c.drawString(inch, height - inch - 16, f"Tax Year {YEAR}  ·  SYNTHETIC TEST DOCUMENT")

    y = height - inch - 50
    c.setFont("Helvetica", 10)
    for label, value in header:
        c.drawString(inch, y, f"{label}: {value}")
        y -= 16

    y -= 14
    for box, label, value in boxes:
        c.rect(inch, y - 26, 5.6 * inch, 30)
        c.setFont("Helvetica", 7)
        c.drawString(inch + 4, y - 2, box)
        c.setFont("Helvetica", 9)
        c.drawString(inch + 4, y - 16, label)
        c.setFont("Helvetica-Bold", 11)
        c.drawRightString(inch + 5.5 * inch, y - 16, value)
        y -= 36
        if y < inch:
            c.showPage()
            y = height - inch

    c.save()
    print(f"  {path.name}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    print(f"Writing synthetic fixtures to {OUT}")

    _form(
        OUT / "w2_acme_2025.pdf",
        "Form W-2  Wage and Tax Statement",
        [("Employer", "Acme Corporation"), ("Employer EIN", "45-1234567"),
         ("Employee", "Pat Taxpayer")],
        [("Box 1", "Wages, tips, other compensation", "184,320.00"),
         ("Box 2", "Federal income tax withheld", "38,907.44"),
         ("Box 3", "Social security wages", "168,600.00"),
         ("Box 4", "Social security tax withheld", "10,453.20"),
         ("Box 5", "Medicare wages and tips", "184,320.00"),
         ("Box 6", "Medicare tax withheld", "2,672.64"),
         ("Box 16", "State wages, tips, etc.", "184,320.00"),
         ("Box 17", "State income tax", "9,216.00")],
    )

    _form(
        OUT / "1098_wellsfargo_2025.pdf",
        "Form 1098  Mortgage Interest Statement",
        [("Lender", "Wells Fargo Home Mortgage"), ("Borrower", "Pat Taxpayer"),
         ("Property", "412 Maple St")],
        [("Box 1", "Mortgage interest received", "14,208.31"),
         ("Box 2", "Outstanding mortgage principal", "382,500.00"),
         ("Box 3", "Mortgage origination date", "06/14/2019"),
         ("Box 6", "Points paid on purchase", "0.00"),
         ("", "Real estate taxes paid from escrow", "6,842.00")],
    )

    _form(
        OUT / "1099b_robinhood_2025.pdf",
        "Form 1099-B  Proceeds From Broker Transactions",
        [("Payer", "Robinhood Securities LLC"), ("Recipient", "Pat Taxpayer"),
         ("Account", "****4417")],
        [("", "Short-term proceeds", "48,912.67"),
         ("", "Short-term cost basis", "44,203.18"),
         ("", "Long-term proceeds", "112,405.90"),
         ("", "Long-term cost basis", "88,117.42"),
         ("", "Wash sale loss disallowed", "1,204.55"),
         ("Box 4", "Federal income tax withheld", "0.00")],
    )

    _form(
        OUT / "1099div_fidelity_2025.pdf",
        "Form 1099-DIV  Dividends and Distributions",
        [("Payer", "Fidelity Investments"), ("Recipient", "Pat Taxpayer")],
        [("Box 1a", "Total ordinary dividends", "7,412.09"),
         ("Box 1b", "Qualified dividends", "6,880.44"),
         ("Box 2a", "Total capital gain distributions", "1,203.77"),
         ("Box 4", "Federal income tax withheld", "0.00"),
         ("Box 7", "Foreign tax paid", "142.18")],
    )

    _form(
        OUT / "5498sa_healthequity_2025.pdf",
        "Form 5498-SA  HSA Contribution Information",
        [("Trustee", "HealthEquity Inc"), ("Participant", "Pat Taxpayer")],
        [("Box 2", "Total HSA contributions made in 2025", "4,150.00"),
         ("Box 3", "Total HSA contributions for 2025", "8,300.00"),
         ("Box 5", "Fair market value of HSA", "31,908.22")],
    )

    # A deliberately inconsistent W-2 — Box 4 does not match 6.2% of Box 3.
    # Validators must flag it, which makes it a useful negative test.
    _form(
        OUT / "w2_inconsistent_2025.pdf",
        "Form W-2  Wage and Tax Statement",
        [("Employer", "Testcorp LLC"), ("Employer EIN", "99-8887777"),
         ("Employee", "Pat Taxpayer")],
        [("Box 1", "Wages, tips, other compensation", "95,000.00"),
         ("Box 3", "Social security wages", "95,000.00"),
         ("Box 4", "Social security tax withheld", "450.00"),
         ("Box 5", "Medicare wages and tips", "95,000.00")],
    )

    print("\nDone. Drop these into the app to exercise the pipeline.")


if __name__ == "__main__":
    main()

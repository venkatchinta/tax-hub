"""PDF rendering.

Four documents, all built on one shared layout so the packet reads as a set.
Figures are set in a monospaced face with tabular figures — these are columns of
numbers meant to be read against a screen and typed, not prose.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas

from models import schedule_e
from output.collect import SECTION_ORDER, SECTION_TITLES, transcription_lines

PAGE_W, PAGE_H = letter
MARGIN = 0.75 * inch
BODY = "Helvetica"
BOLD = "Helvetica-Bold"
MONO = "Courier"
MONO_BOLD = "Courier-Bold"

INK = colors.HexColor("#0F1B24")
MUTED = colors.HexColor("#5A6670")
RULE = colors.HexColor("#C9C4BA")
ALERT = colors.HexColor("#9B3226")


class Sheet:
    """A page with a running cursor, headers, and automatic page breaks."""

    def __init__(self, path: Path, title: str, subtitle: str):
        self.c = canvas.Canvas(str(path), pagesize=letter)
        self.c.setTitle(title)
        self.title = title
        self.subtitle = subtitle
        self.page = 0
        self._new_page()

    def _new_page(self):
        if self.page:
            self.c.showPage()
        self.page += 1
        self.y = PAGE_H - MARGIN

        self.c.setFont(BOLD, 13)
        self.c.setFillColor(INK)
        self.c.drawString(MARGIN, self.y, self.title)

        self.c.setFont(MONO, 8)
        self.c.setFillColor(MUTED)
        self.c.drawRightString(PAGE_W - MARGIN, self.y, f"page {self.page}")
        self.y -= 14

        self.c.setFont(BODY, 9)
        self.c.drawString(MARGIN, self.y, self.subtitle)
        self.y -= 10

        self.c.setStrokeColor(RULE)
        self.c.setLineWidth(0.6)
        self.c.line(MARGIN, self.y, PAGE_W - MARGIN, self.y)
        self.y -= 20

    def space(self, needed: float = 40):
        if self.y - needed < MARGIN + 24:
            self._new_page()

    def heading(self, text: str):
        self.space(52)
        self.y -= 6
        self.c.setFont(BOLD, 11)
        self.c.setFillColor(INK)
        self.c.drawString(MARGIN, self.y, text)
        self.y -= 6
        self.c.setStrokeColor(RULE)
        self.c.line(MARGIN, self.y, PAGE_W - MARGIN, self.y)
        self.y -= 14

    def subheading(self, text: str):
        self.space(30)
        self.c.setFont(BOLD, 9)
        self.c.setFillColor(INK)
        self.c.drawString(MARGIN, self.y, text)
        self.y -= 13

    def row(self, label: str, value: str, indent: float = 0, bold: bool = False):
        self.space(20)
        self.c.setFont(BOLD if bold else BODY, 9)
        self.c.setFillColor(INK)
        self.c.drawString(MARGIN + indent, self.y, label[:78])
        self.c.setFont(MONO_BOLD if bold else MONO, 9)
        self.c.drawRightString(PAGE_W - MARGIN, self.y, value)
        self.y -= 13

    def note(self, text: str, color=MUTED):
        self.space(24)
        self.c.setFont(BODY, 8.5)
        self.c.setFillColor(color)
        for line in _wrap(text, 108):
            self.c.drawString(MARGIN, self.y, line)
            self.y -= 11
        self.y -= 3

    def table(self, headers: list[str], widths: list[float], rows: list[list[str]],
              align_right: set[int] | None = None):
        align_right = align_right or set()
        usable = PAGE_W - 2 * MARGIN
        cols = [w * usable for w in widths]

        def header():
            self.space(30)
            self.c.setFont(MONO, 7.5)
            self.c.setFillColor(MUTED)
            x = MARGIN
            for i, head in enumerate(headers):
                if i in align_right:
                    self.c.drawRightString(x + cols[i] - 4, self.y, head.upper())
                else:
                    self.c.drawString(x, self.y, head.upper())
                x += cols[i]
            self.y -= 5
            self.c.setStrokeColor(RULE)
            self.c.line(MARGIN, self.y, PAGE_W - MARGIN, self.y)
            self.y -= 12

        header()
        for row in rows:
            if self.y - 14 < MARGIN + 24:
                self._new_page()
                header()
            self.c.setFillColor(INK)
            x = MARGIN
            for i, cell in enumerate(row):
                mono = i in align_right
                self.c.setFont(MONO if mono else BODY, 8.5)
                text = str(cell)
                limit = int(cols[i] / (4.9 if mono else 4.4))
                if len(text) > limit:
                    text = text[: limit - 1] + "…"
                if mono:
                    self.c.drawRightString(x + cols[i] - 4, self.y, text)
                else:
                    self.c.drawString(x, self.y, text)
                x += cols[i]
            self.y -= 13

    def checkbox_row(self, cells: list[str], widths: list[float]):
        self.space(20)
        usable = PAGE_W - 2 * MARGIN - 16
        cols = [w * usable for w in widths]

        self.c.setStrokeColor(RULE)
        self.c.setLineWidth(0.7)
        self.c.rect(MARGIN, self.y - 1.5, 8, 8, stroke=1, fill=0)

        x = MARGIN + 16
        self.c.setFillColor(INK)
        for i, cell in enumerate(cells):
            last = i == len(cells) - 1
            self.c.setFont(MONO if last else BODY, 8.5)
            text = str(cell)
            limit = int(cols[i] / (4.9 if last else 4.4))
            if len(text) > limit:
                text = text[: limit - 1] + "…"
            if last:
                self.c.drawRightString(x + cols[i] - 4, self.y, text)
            else:
                self.c.drawString(x, self.y, text)
            x += cols[i]
        self.y -= 15

    def save(self):
        self.c.setFont(BODY, 7.5)
        self.c.setFillColor(MUTED)
        self.c.drawString(
            MARGIN, MARGIN - 12,
            "Prepared locally by Tax Document Hub. Every figure was confirmed by you. "
            "Not a filed return.",
        )
        self.c.save()


def _wrap(text: str, width: int) -> list[str]:
    words, lines, current = text.split(), [], ""
    for word in words:
        if len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        lines.append(current)
    return lines


def _stamp(tax_year: int) -> str:
    now = datetime.now()
    hour = now.hour % 12 or 12
    return (
        f"Tax year {tax_year}  ·  generated "
        f"{now.strftime('%B')} {now.day}, {now.year} at {hour}:{now.strftime('%M %p')}"
    )


# =======================================================================
# 1. Tax Prep Summary
# =======================================================================

def summary_pdf(path: Path, data: dict) -> Path:
    year = data["tax_year"]
    sheet = Sheet(path, f"Tax Prep Summary — {year}", _stamp(year))
    readiness = data["readiness"]

    sheet.row("Documents confirmed",
              f"{readiness['documents']['verified']} of {readiness['documents']['expected']}")
    sheet.row("Outstanding blockers", str(readiness["blockers"]))
    sheet.row("Things worth a look", str(readiness["warnings"]))
    sheet.y -= 4

    if not readiness["ready"]:
        sheet.note(
            "This packet was generated before every check cleared. The outstanding items are "
            "listed at the end. Anything unconfirmed is missing from the figures below rather "
            "than estimated.",
            ALERT,
        )

    for section in SECTION_ORDER:
        blocks = data["sections"].get(section, [])
        if not blocks:
            continue
        sheet.heading(SECTION_TITLES[section])
        for block in blocks:
            sheet.subheading(block["label"])
            for label, value in block["entries"]:
                sheet.row(label, value, indent=10)
            sheet.y -= 4

    improvements = [
        (prop["property"]["label"], item)
        for prop in data["rental"]["properties"]
        for item in prop["improvements"]
    ]
    if improvements:
        sheet.heading("Capital improvements — not deducted this year")
        sheet.note(
            "These better or adapt the property rather than restoring it, so they are "
            "depreciated over time. They feed your depreciation schedule, which this app "
            "does not compute."
        )
        for label, item in improvements:
            sheet.row(
                f"{item['transaction_date']} — {item['vendor'] or item['description']} ({label})",
                f"${item['amount']:,.2f}",
                indent=10,
            )

    if data["open_issues"]:
        sheet.heading("Outstanding items")
        sheet.note("Resolve these before you file, or decide each one is fine as it stands.")
        for issue in data["open_issues"]:
            marker = "BLOCKER" if issue["severity"] == "blocker" else "CHECK"
            sheet.space(26)
            sheet.c.setFont(MONO, 7.5)
            sheet.c.setFillColor(ALERT if issue["severity"] == "blocker" else MUTED)
            sheet.c.drawString(MARGIN, sheet.y, marker)
            sheet.c.setFont(BODY, 8.5)
            sheet.c.setFillColor(INK)
            sheet.c.drawString(MARGIN + 52, sheet.y, issue["title"][:92])
            sheet.y -= 13

    sheet.save()
    return path


# =======================================================================
# 2. Transcription checklist
# =======================================================================

def checklist_pdf(path: Path, data: dict) -> Path:
    year = data["tax_year"]
    sheet = Sheet(path, f"Transcription Checklist — {year}", _stamp(year))
    sheet.note(
        "One line per figure, grouped by the TurboTax screen it belongs on. Tick each box as "
        "you enter it. Every value here was confirmed by you against its source document."
    )

    lines = transcription_lines(data)
    if not lines:
        sheet.note("Nothing to transcribe yet — no figures have been confirmed.")
        sheet.save()
        return path

    current_screen = None
    for line in lines:
        if line["screen"] != current_screen:
            current_screen = line["screen"]
            sheet.heading(current_screen)
        sheet.checkbox_row(
            [line["source"], line["field"], line["value"]],
            [0.26, 0.50, 0.24],
        )

    sheet.y -= 8
    sheet.note(
        f"{len(lines)} figures in total. Crypto and rental detail also ship as CSVs in this "
        "package — importing those is faster than typing them."
    )
    sheet.save()
    return path


# =======================================================================
# 3. Per-property Schedule E
# =======================================================================

def schedule_e_pdf(path: Path, tax_year: int, entry: dict) -> Path:
    label = entry["property"]["label"]
    summary = entry["summary"]
    sheet = Sheet(path, f"Schedule E — {label} — {tax_year}", _stamp(tax_year))

    if not summary["complete"]:
        sheet.note(
            f"{summary['unverified']['count']} transaction(s) worth "
            f"${summary['unverified']['total']:,.2f} are still unconfirmed and are not included "
            "in these totals.",
            ALERT,
        )

    sheet.heading("Expenses by Schedule E line")
    rows = [
        [str(line["line"]), line["label"], str(line["count"]), f"${line['total']:,.2f}"]
        for line in summary["lines"]
        if line["counts_toward_schedule_e"] and line["count"]
    ]
    if rows:
        sheet.table(
            ["Line", "Category", "Items", "Total"],
            [0.10, 0.56, 0.12, 0.22],
            rows,
            align_right={2, 3},
        )
        sheet.y -= 4
        sheet.row("Total deductible expenses", f"${summary['total_deductible']:,.2f}", bold=True)
    else:
        sheet.note("No confirmed expenses for this property.")

    if summary["capital_improvements"]["total"]:
        sheet.heading("Capital improvements — excluded from the totals above")
        sheet.note(
            "Improvements are depreciated rather than deducted. They are listed here so the "
            "difference between these totals and your bank statements is explainable."
        )
        sheet.table(
            ["Date", "Vendor", "Amount"],
            [0.18, 0.60, 0.22],
            [
                [item["transaction_date"], item["vendor"] or item["description"],
                 f"${item['amount']:,.2f}"]
                for item in entry["improvements"]
            ],
            align_right={2},
        )
        sheet.y -= 4
        sheet.row("Total capital improvements",
                  f"${summary['capital_improvements']['total']:,.2f}", bold=True)

    confirmed = [
        t for t in entry["transactions"]
        if t["user_verified"] and not t["excluded"]
    ]
    if confirmed:
        sheet.heading(f"Every confirmed transaction ({len(confirmed)})")
        sheet.table(
            ["Date", "Vendor", "Category", "Amount"],
            [0.15, 0.40, 0.27, 0.18],
            [
                [t["transaction_date"], t["vendor"] or t["description"] or "",
                 schedule_e.label(t["category"] or ""), f"${t['amount']:,.2f}"]
                for t in sorted(confirmed, key=lambda t: t["transaction_date"])
            ],
            align_right={3},
        )

    sheet.save()
    return path


# =======================================================================
# 4. Capital improvements log
# =======================================================================

def improvements_pdf(path: Path, data: dict) -> Path:
    year = data["tax_year"]
    sheet = Sheet(path, f"Capital Improvements — {year}", _stamp(year))
    sheet.note(
        "A repair restores original condition and deducts this year. A capital improvement "
        "betters, restores, or adapts the property, and is recovered through depreciation "
        "instead. This app records improvements but does not compute depreciation — carry "
        "these into your depreciation schedule."
    )

    rows, total = [], 0.0
    for prop in data["rental"]["properties"]:
        for item in prop["improvements"]:
            rows.append([
                item["transaction_date"],
                prop["property"]["label"],
                item["vendor"] or item["description"] or "",
                "yes" if item["user_verified"] else "not yet",
                f"${item['amount']:,.2f}",
            ])
            if item["user_verified"]:
                total += item["amount"]

    if not rows:
        sheet.note("No capital improvements were recorded for this year.")
        sheet.save()
        return path

    sheet.heading("Improvements recorded")
    sheet.table(
        ["Date", "Property", "Vendor", "Confirmed", "Amount"],
        [0.14, 0.18, 0.38, 0.13, 0.17],
        rows,
        align_right={4},
    )
    sheet.y -= 4
    sheet.row("Total confirmed improvements", f"${total:,.2f}", bold=True)
    sheet.save()
    return path

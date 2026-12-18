"""Generate docs/USER_GUIDE.pdf using ReportLab with standard core Helvetica fonts."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import (
    HRFlowable,
    Image,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from modules.common.branding import APP_NAME, MAIN_TITLE, VERSION_LABEL

OUTPUT_PATH = ROOT / "docs" / "USER_GUIDE.pdf"
SCREENSHOT_HOME = ROOT / "docs" / "screenshots" / "home_rc3.png"


def _add_footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#64748B"))
    canvas.drawString(36, 22, f"{APP_NAME} ({MAIN_TITLE}) {VERSION_LABEL} — User Guide")
    canvas.drawRightString(letter[0] - 36, 22, f"Page {doc.page}")
    canvas.restoreState()


def build_pdf() -> Path:
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(OUTPUT_PATH),
        pagesize=letter,
        leftMargin=36,
        rightMargin=36,
        topMargin=36,
        bottomMargin=36,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "DocTitle", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=18, leading=22, textColor=colors.HexColor("#1A2B4C")
    )
    subtitle_style = ParagraphStyle(
        "DocSubtitle", parent=styles["Normal"], fontName="Helvetica", fontSize=10, leading=14, textColor=colors.HexColor("#4A5568")
    )
    h1_style = ParagraphStyle(
        "Heading1_Custom", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=11.5, leading=15, textColor=colors.HexColor("#1A2B4C"), spaceBefore=8, spaceAfter=4
    )
    body_style = ParagraphStyle(
        "Body_Custom", parent=styles["Normal"], fontName="Helvetica", fontSize=8.5, leading=11.5, textColor=colors.HexColor("#2D3748")
    )
    bullet_style = ParagraphStyle(
        "Bullet_Custom", parent=styles["Normal"], fontName="Helvetica", fontSize=8.5, leading=11.5, leftIndent=12, textColor=colors.HexColor("#2D3748")
    )
    notice_style = ParagraphStyle(
        "Notice_Custom",
        parent=styles["Normal"],
        fontName="Helvetica-Oblique",
        fontSize=8,
        leading=10.5,
        textColor=colors.HexColor("#742A2A"),
        backColor=colors.HexColor("#FFF5F5"),
        borderColor=colors.HexColor("#FEB2B2"),
        borderWidth=1,
        borderPadding=6,
    )
    cell_style = ParagraphStyle("TableCell", parent=styles["Normal"], fontName="Helvetica", fontSize=8, leading=10.5, textColor=colors.HexColor("#2D3748"))
    cell_bold = ParagraphStyle("TableCellBold", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8, leading=10.5, textColor=colors.HexColor("#1A2B4C"))

    story = []

    # Page 1: Overview, Notice & Core Screening
    story.append(Paragraph(f"{APP_NAME} ({MAIN_TITLE}) — User Guide", title_style))
    story.append(Paragraph(f"Desktop Sanctions, Export-Control & Aviation Screening | {VERSION_LABEL}", subtitle_style))
    story.append(Spacer(1, 8))

    notice_text = (
        "<b>COMPLIANCE NOTICE:</b> This desktop application provides preliminary screening assistance and must NOT be "
        "solely relied upon for binding transaction or onboarding decisions. All potential matches must be verified "
        "against official government registers and escalated according to your organization's Sanctions Compliance Policy."
    )
    story.append(Paragraph(notice_text, notice_style))
    story.append(Spacer(1, 8))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#CBD5E0")))

    story.append(Paragraph("1. Name Check, Full Record & Consolidated Profiles", h1_style))
    story.append(Paragraph(
        "• <b>Name Check:</b> Enter a person, organisation, vessel, or aircraft name plus optional Date of Birth (DOB), "
        "Nationality, Country, or ID (Passport, IMO, Tail Number). Matches are graded into <b>Potential Match</b> (Red), "
        "<b>Possible Match — Review</b> (Orange), <b>Below Threshold / Info</b> (Grey), or <b>Clear</b> (Green).",
        bullet_style,
    ))
    story.append(Paragraph(
        "• <b>Consolidated Profiles & Full Record:</b> Hits across OFAC SDN, US CSL, UK CSL, EU CSL, and UN CSL are "
        "grouped into consolidated profiles using strict strong-identifier rules (own UN reference number, passport, IMO, "
        "registration number) with conflict guards on DOB and entity type. India MHA UAPA hits are kept separate and "
        "surfaced via 'possibly the same as' links. Click any profile to inspect all 13 structured record sections.",
        bullet_style,
    ))

    story.append(Paragraph("2. Text Search & Manual Check", h1_style))
    story.append(Paragraph(
        "• <b>Text Search:</b> Full-text search across raw sanctions records, remarks, addresses, and identifiers when you "
        "need to look up a partial fragment, vessel IMO, or address.",
        bullet_style,
    ))
    story.append(Paragraph(
        "• <b>Manual Check:</b> Screen ad-hoc identifiers and compare secondary fields (DOB, nationality, ID, country) "
        "with explicit Match / Partial / Conflict / Not available indicators.",
        bullet_style,
    ))

    if SCREENSHOT_HOME.is_file():
        story.append(Spacer(1, 6))
        story.append(Image(str(SCREENSHOT_HOME), width=520, height=342))
        story.append(Paragraph(f"<i>Figure 1: {APP_NAME} {VERSION_LABEL} desktop interface.</i>", body_style))

    story.append(PageBreak())

    # Page 2: Country, Ownership, Risk, Registries, Sources, Reports, Admin
    story.append(Paragraph("3. Country Check & Risk Rating", h1_style))
    story.append(Paragraph(
        "• <b>Country Check:</b> Evaluates jurisdictions against FATF Black List (Call for Action), FATF Grey List "
        "(Increased Monitoring), EU High-Risk Third Countries, and comprehensive sanctions programmes.",
        bullet_style,
    ))
    story.append(Paragraph(
        "• <b>Counterparty Risk Rating:</b> Combines inherent risk (country, entity type, sector) with screening findings "
        "and automatic overrides into an indicative risk band (Low / Medium / High / Critical) for review prioritisation.",
        bullet_style,
    ))

    story.append(Paragraph("4. Ownership Check & 04.11.2026 KYC Import", h1_style))
    story.append(Paragraph(
        "• <b>Ownership & Control (50% Rule):</b> Build or import corporate ownership graphs (including the <b>04.11.2026 "
        "KYC Import</b> Excel/CSV template) and record SOP control rights (board appointment, nominee, trust, contractual). "
        "The engine aggregates direct and indirect ownership stakes and flags entities >=50% owned or controlled by "
        "sanctioned parties.",
        bullet_style,
    ))

    story.append(Paragraph("5. Registry Corroboration, Sources Panel & Trackers", h1_style))
    story.append(Paragraph(
        "• <b>Registry Corroboration:</b> Optional cross-checks against India MCA, Zauba, and OpenCorporates to verify "
        "company registration numbers, directors, and status.",
        bullet_style,
    ))
    story.append(Paragraph(
        "• <b>Sources Panel & Trackers:</b> View bundled list freshness, record counts, and live tracker status for FATF "
        "statements and India e-Gazette UAPA notifications.",
        bullet_style,
    ))

    story.append(Paragraph("6. Reports & Admin Features", h1_style))
    rows = [
        [Paragraph("Area", cell_bold), Paragraph("Capabilities", cell_bold)],
        [Paragraph("PDF & Excel Reports", cell_style), Paragraph("One-click audit-ready PDF and multi-sheet Excel reports with match grades, consolidated profiles, risk rating, and versioned footers.", cell_style)],
        [Paragraph("Audit Log", cell_style), Paragraph("Append-only local SQLite log recording user, timestamp, query, list versions, acknowledgements, and review decisions.", cell_style)],
        [Paragraph("Admin & Self-Test", cell_style), Paragraph("Built-in 3-layer startup self-test (canary, sampled probes, named probes), offline source update manager, and regulatory notice acknowledgement.", cell_style)],
    ]
    tbl = Table(rows, colWidths=[130, 410])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E0")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(tbl)

    doc.build(story, onFirstPage=_add_footer, onLaterPages=_add_footer)
    return OUTPUT_PATH


if __name__ == "__main__":
    out = build_pdf()
    print(f"Generated {out} ({VERSION_LABEL})")

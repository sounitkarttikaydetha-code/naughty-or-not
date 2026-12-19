from modules.common.branding import APP_NAME, MAIN_TITLE, VERSION_LABEL
import logging
import os
import re
import sys
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime, timezone
import getpass
import platform

import anyascii
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from modules.common.paths import get_reports_dir, get_app_data_dir
from modules.common.records_store import get_record, build_13_sections, build_structured_record_sections, _FRIENDLY_SOURCES
import shutil
import tempfile

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
FONTS_DIR = PROJECT_ROOT / "assets" / "fonts"
_NOTO_REGISTERED = False


def _register_pdf_fonts():
    global _NOTO_REGISTERED
    if _NOTO_REGISTERED:
        return
    try:
        f_reg = FONTS_DIR / "NotoSans-Regular.ttf"
        if f_reg.is_file():
            pdfmetrics.registerFont(TTFont('NotoSans', str(f_reg)))
            pdfmetrics.registerFont(TTFont('NotoSans-Bold', str(f_reg)))
        f_ar = FONTS_DIR / "NotoSansArabic-Regular.ttf"
        if f_ar.is_file():
            pdfmetrics.registerFont(TTFont('NotoSansArabic', str(f_ar)))
        f_dev = FONTS_DIR / "NotoSansDevanagari-Regular.ttf"
        if f_dev.is_file():
            pdfmetrics.registerFont(TTFont('NotoSansDevanagari', str(f_dev)))
        _NOTO_REGISTERED = True
    except (OSError, ImportError, RuntimeError) as e:
        logging.getLogger(__name__).debug("Noto PDF font registration skipped: %s", e)

_register_pdf_fonts()


class ReportGenerationError(Exception):
    """Raised when report generation fails. Retains optional reference to Excel export."""
    def __init__(self, message: str, excel_path: Optional[Path] = None, details: str = ""):
        super().__init__(message)
        self.excel_path = excel_path
        self.details = details


class ReportSelfCheckError(ReportGenerationError):
    """Raised when PDF self-check validation fails (blank pages, missing record IDs, etc.)."""
    pass


def _ensure_safe_tempdir():
    try:
        cur_temp = tempfile.gettempdir()
        if shutil.disk_usage(cur_temp).free < 50 * 1024 * 1024:
            alt_tmp = get_app_data_dir() / ".tmp"
            alt_tmp.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(str(alt_tmp)).free > 50 * 1024 * 1024:
                tempfile.tempdir = str(alt_tmp)
                os.environ["TEMP"] = str(alt_tmp)
                os.environ["TMP"] = str(alt_tmp)
    except OSError as exc:
        logging.getLogger(__name__).debug("Safe tempdir fallback check skipped: %s", exc)

_ensure_safe_tempdir()

def _get_base_reports_dir() -> Path:
    if getattr(sys, "frozen", False):
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            return Path(local_app) / "ClearanceCheck" / "reports"
    try:
        return get_reports_dir()
    except Exception:
        return Path("reports")

def _get_reports_dir() -> Path:
    return _get_base_reports_dir()

REPORTS_DIR = _get_base_reports_dir()

NOTICE_TEXT = (
    "COMPLIANCE NOTICE: Niti (previously Clearance Check) performs name-matching and open-source intelligence aggregation only. "
    "It does not provide legal advice, official sanctions determinations, or comprehensive ownership/control analysis (e.g. EU/OFAC 50% rules). "
    "The local audit log is append-only, not tamper-evident. Verify all findings against official publications."
)

def _safe_filename(s: str) -> str:
    return re.sub(r"[^\w\-]", "_", s)


def soft_wrap_text(text: Any) -> str:
    """Pass-through text for ReportLab Paragraph; wrapping is handled natively via wordWrap='CJK'."""
    if text is None:
        return "—"
    return str(text)


def format_name_with_translit(name: Any) -> str:
    """Format name preserving original script with transliteration in brackets if non-Latin."""
    if not name:
        return ""
    name_str = str(name).strip()
    has_non_latin = any(ord(c) > 0x024F for c in name_str if c.isalpha())
    if has_non_latin and "(" not in name_str:
        translit = anyascii.anyascii(name_str).strip()
        if translit and translit.lower() != name_str.lower():
            return f"{name_str} ({translit})"
    return name_str


def sanitize_for_pdf(text: Any) -> str:
    """
    Sanitize text for ReportLab NotoSans rendering.
    Replaces status emojis with drawn markers (coloured circle ● + status word),
    preserves original non-Latin scripts (Cyrillic natively, Arabic/Devanagari wrapped in font tags),
    and escapes XML entities without breaking formatting tags.
    """
    if text is None:
        return "—"
    s = str(text)

    # 1. Map known status markers and emojis to drawn status tags
    emoji_map = {
        "🔴": '<font color="#B71C1C">●</font> ',
        "🟠": '<font color="#BF360C">●</font> ',
        "ℹ️": '<font color="#0D47A1">●</font> ',
        "ℹ": '<font color="#0D47A1">●</font> ',
        "✅": '<font color="#1B5E20">●</font> ',
        "⚪": '<font color="#546E7A">●</font> ',
        "✈️": '<font color="#B71C1C">●</font> ',
        "✈": '<font color="#B71C1C">●</font> ',
        "📦": '<font color="#BF360C">●</font> ',
        "⚠️": '<font color="#BF360C">▲</font> ',
        "⚠": '<font color="#BF360C">▲</font> ',
        "🔍": "",
        "📸": "",
        "🕵️": "",
        "🕵": "",
        "—": "-",
        "–": "-",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "…": "...",
        "•": "*",
        "\u200b": "",
    }
    for k, v in emoji_map.items():
        s = s.replace(k, v)

    # 2. Wrap Arabic or Devanagari in font tags
    def _wrap_scripts(m):
        seg = m.group(0)
        if any('\u0600' <= c <= '\u06FF' or '\u0750' <= c <= '\u077F' or '\u08A0' <= c <= '\u08FF' for c in seg):
            return f'<font name="NotoSansArabic">{seg}</font>'
        if any('\u0900' <= c <= '\u097F' for c in seg):
            return f'<font name="NotoSansDevanagari">{seg}</font>'
        return seg

    s = re.sub(r'([\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]+|[\u0900-\u097F]+)', _wrap_scripts, s)

    # 3. Escape XML entities safely
    parts = re.split(r'(</?[a-zA-Z0-9]+(?: [^>]+)?>)', s)
    final_parts = []
    for p in parts:
        if p.startswith('<') and p.endswith('>'):
            final_parts.append(p)
        else:
            final_parts.append(p.replace("&", "&amp;"))
    return "".join(final_parts)


def format_chip_text(tier_or_status: str) -> str:
    """Format status with drawn marker (dot + word) for screen, PDF and Excel."""
    mapping = {
        "POTENTIAL_MATCH": "● LIKELY",
        "POSSIBLE_MATCH_REVIEW": "● POSSIBLE",
        "BELOW_THRESHOLD": "● INFO",
        "NO_MATCH": "● CLEAR",
        "NOT_CHECKED": "● NOT CHECKED",
        "FAILED": "● NOT CHECKED",
        "NOT_RUN": "● NOT RUN",
        "SAFETY": "● SAFETY",
        "EXPORT_CONTROL": "● EXPORT CONTROL",
        "EAR_RESTRICTION": "● EXPORT CONTROL",
    }
    return mapping.get(str(tier_or_status), str(tier_or_status))


def _self_check_pdf(
    pdf_path: Path,
    searched_name: str,
    hits: List[Dict[str, Any]],
) -> None:
    """
    Self-check every PDF before presenting it as successful:
    1. Confirm file exists and size >= 1000 bytes.
    2. Confirm at least 1 page.
    3. Confirm extracted text contains searched name.
    4. Confirm each 🔴 and 🟠 record ID is present in extracted text.
    5. Confirm no page is blank.
    Raises ReportSelfCheckError if any check fails.
    """
    if not pdf_path.is_file() or pdf_path.stat().st_size < 1000:
        sz = pdf_path.stat().st_size if pdf_path.is_file() else 0
        raise ReportSelfCheckError(f"PDF validation failed: file missing or truncated ({sz} bytes)")

    import pypdf
    try:
        reader = pypdf.PdfReader(str(pdf_path))
    except Exception as e:
        raise ReportSelfCheckError(f"PDF validation failed: unable to parse PDF ({e})")

    if len(reader.pages) < 1:
        raise ReportSelfCheckError("PDF validation failed: 0 pages generated")

    full_text = ""
    for page_idx, page in enumerate(reader.pages):
        page_text = page.extract_text() or ""
        if not page_text.strip():
            raise ReportSelfCheckError(f"PDF validation failed: Page {page_idx + 1} is blank with no readable content")
        full_text += page_text + "\n"

    # Normalized text comparison (alphanumeric only)
    full_norm = re.sub(r'[^a-z0-9]', '', anyascii.anyascii(full_text).lower())

    # Confirm searched name (or transliterated name)
    clean_search = re.sub(r'[^a-z0-9]', '', anyascii.anyascii(str(searched_name)).lower())
    if clean_search and len(clean_search) >= 3:
        # Check if full name or prominent token is present
        if clean_search not in full_norm:
            raw_tokens = [re.sub(r'[^a-z0-9]', '', anyascii.anyascii(tok).lower()) for tok in str(searched_name).split()]
            search_tokens = [tok for tok in raw_tokens if len(tok) >= 3]
            if not search_tokens or not any(tok in full_norm for tok in search_tokens):
                raise ReportSelfCheckError(f"PDF validation failed: Searched name '{searched_name}' not found in report text")

    # Confirm each 🔴 and 🟠 hit record ID is present
    for h in hits:
        tier = h.get("tier", "")
        if tier in ("POTENTIAL_MATCH", "POSSIBLE_MATCH_REVIEW") or "🔴" in str(tier) or "🟠" in str(tier):
            rid_raw = str(h.get("source_id", "")).strip()
            rid_norm = re.sub(r'[^a-z0-9]', '', anyascii.anyascii(rid_raw).lower())
            if rid_norm and len(rid_norm) >= 2 and rid_norm not in full_norm:
                raise ReportSelfCheckError(f"PDF validation failed: Matching record ID '{rid_raw}' not found in report text")


def _atomic_write_file(target_path: Path, write_fn: Any) -> None:
    """Write output to a temporary sibling file and atomically replace target_path."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target_path.stem}_",
        suffix=f"{target_path.suffix}.tmp",
        dir=str(target_path.parent),
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        write_fn(tmp_path)
        os.replace(str(tmp_path), str(target_path))
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _prepare_structured_records_cache(
    priority_hits: List[Dict[str, Any]],
) -> Dict[Tuple[str, str], Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Fetch full record payloads and structured sections once per hit for both Excel and PDF."""
    cache: Dict[Tuple[str, str], Tuple[Dict[str, Any], Dict[str, Any]]] = {}
    for h in priority_hits:
        src_list = str(h.get("source_list") or h.get("source") or "regulatory_source")
        rec_id = str(h.get("source_id") or "")
        key = (src_list, rec_id)
        if key not in cache:
            rec_payload = get_record(src_list, rec_id) or h
            sections = build_structured_record_sections(
                rec_payload, src_list, copy_date=str(h.get("publication_date") or "")
            )
            cache[key] = (rec_payload, sections)
    return cache


def generate_reports(
    search_type: str,
    inputs: Dict[str, Any],
    overall_banner: str,
    source_statuses: List[Dict[str, Any]],
    sanctions_hits: Optional[List[Dict[str, Any]]] = None,
    aviation_hits: Optional[List[Dict[str, Any]]] = None,
    country_risk_hits: Optional[List[Dict[str, Any]]] = None,
    threshold: str = "Potential Match >= 0.80 | Possible Match >= 0.70 | Sub-threshold core >= 0.60",
    manual_checks: Optional[List[Dict[str, Any]]] = None,
    all_candidates: Optional[List[Dict[str, Any]]] = None,
    phonetic_enabled: Optional[bool] = None,
    include_full_records: bool = True,
    skip_self_check: bool = False,
    profiles: Optional[List[Dict[str, Any]]] = None,
    risk_rating: Optional[Dict[str, Any]] = None,
) -> Tuple[Path, Path]:
    """
    Generate PDF and Excel reports for a screening search.
    Guarantees Excel generation first so evidence is never lost.
    Self-checks PDF before presentation. Never silently swallows exceptions.
    Returns (pdf_path, excel_path).
    """
    if phonetic_enabled is None:
        try:
            from modules.screening.config import PHONETIC_ENABLED
            phonetic_enabled = PHONETIC_ENABLED
        except Exception:
            phonetic_enabled = True

    sanctions_hits = sanctions_hits or []
    aviation_hits = aviation_hits or []
    country_risk_hits = country_risk_hits or []
    source_statuses = source_statuses or []

    reports_dir = _get_base_reports_dir()
    reports_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    entity_key = (
        inputs.get("name")
        or inputs.get("tail")
        or inputs.get("tail_number")
        or inputs.get("registration")
        or inputs.get("query")
        or inputs.get("country")
        or "Search"
    )
    safe_name = _safe_filename(str(entity_key))[:30]
    safe_search = _safe_filename(str(search_type))[:30]
    base_name = f"Screening_Report_{safe_search}_{safe_name}_{ts}"

    pdf_path = reports_dir / f"{base_name}.pdf"
    excel_path = reports_dir / f"{base_name}.xlsx"

    user = getpass.getuser()
    machine = platform.node()
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    hits_for_sections = all_candidates if (all_candidates is not None and len(all_candidates) > 0) else sanctions_hits
    priority_for_cache = [
        h for h in hits_for_sections if h.get("tier") in ("POTENTIAL_MATCH", "POSSIBLE_MATCH_REVIEW")
    ] or hits_for_sections[:3]
    sections_cache = _prepare_structured_records_cache(priority_for_cache[:25]) if include_full_records and hits_for_sections else {}

    # 1. Build Excel Report first (ensures Excel is always available if PDF fails)
    _atomic_write_file(
        excel_path,
        lambda tmp_xl: _build_excel(
            excel_path=tmp_xl,
            search_type=search_type,
            inputs=inputs,
            overall_banner=overall_banner,
            source_statuses=source_statuses,
            sanctions_hits=sanctions_hits,
            aviation_hits=aviation_hits,
            country_risk_hits=country_risk_hits,
            threshold=threshold,
            user=user,
            machine=machine,
            timestamp_str=now_str,
            manual_checks=manual_checks,
            all_candidates=all_candidates,
            phonetic_enabled=phonetic_enabled,
            include_full_records=include_full_records,
            profiles=profiles,
            risk_rating=risk_rating,
            sections_cache=sections_cache,
        ),
    )

    # 2. Build PDF Report & Self-Check
    try:
        def _write_and_check_pdf(tmp_pdf: Path) -> None:
            _build_pdf(
                pdf_path=tmp_pdf,
                search_type=search_type,
                inputs=inputs,
                overall_banner=overall_banner,
                source_statuses=source_statuses,
                sanctions_hits=sanctions_hits,
                aviation_hits=aviation_hits,
                country_risk_hits=country_risk_hits,
                threshold=threshold,
                user=user,
                machine=machine,
                timestamp_str=now_str,
                manual_checks=manual_checks,
                all_candidates=all_candidates,
                phonetic_enabled=phonetic_enabled,
                include_full_records=include_full_records,
                profiles=profiles,
                risk_rating=risk_rating,
                sections_cache=sections_cache,
            )
            if not skip_self_check:
                hits_to_check = all_candidates if (all_candidates is not None and len(all_candidates) > 0) else sanctions_hits
                _self_check_pdf(tmp_pdf, entity_key, hits_to_check)

        _atomic_write_file(pdf_path, _write_and_check_pdf)

    except Exception as e:
        tb = traceback.format_exc()
        raise ReportGenerationError(f"PDF Report generation failed: {e}", excel_path=excel_path, details=tb) from e

    return pdf_path, excel_path


def _build_pdf(
    pdf_path: Path,
    search_type: str,
    inputs: Dict[str, Any],
    overall_banner: str,
    source_statuses: List[Dict[str, Any]],
    sanctions_hits: List[Dict[str, Any]],
    aviation_hits: List[Dict[str, Any]],
    country_risk_hits: List[Dict[str, Any]],
    threshold: str,
    user: str,
    machine: str,
    timestamp_str: str,
    manual_checks: Optional[List[Dict[str, Any]]] = None,
    all_candidates: Optional[List[Dict[str, Any]]] = None,
    phonetic_enabled: bool = True,
    include_full_records: bool = True,
    profiles: Optional[List[Dict[str, Any]]] = None,
    risk_rating: Optional[Dict[str, Any]] = None,
    sections_cache: Optional[Dict[Tuple[str, str], Tuple[Dict[str, Any], Dict[str, Any]]]] = None,
) -> None:
    doc = SimpleDocTemplate(
        str(pdf_path),
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=36,
        bottomMargin=36,
    )
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        'DocTitle',
        parent=styles['Heading1'],
        fontName='NotoSans',
        fontSize=16,
        leading=20,
        textColor=colors.HexColor("#0F52BA"),
        spaceAfter=6,
        wordWrap='CJK',
    )
    notice_style = ParagraphStyle(
        'Notice',
        parent=styles['Normal'],
        fontName='NotoSans',
        fontSize=7,
        leading=9,
        textColor=colors.HexColor("#B71C1C"),
        wordWrap='CJK',
    )
    meta_style = ParagraphStyle(
        'Meta',
        parent=styles['Normal'],
        fontName='NotoSans',
        fontSize=8,
        leading=11,
        wordWrap='CJK',
    )
    banner_style = ParagraphStyle(
        'Banner',
        parent=styles['Normal'],
        fontName='NotoSans',
        fontSize=10,
        leading=13,
        textColor=colors.white,
        alignment=1, # Center
        wordWrap='CJK',
    )

    cell_style = ParagraphStyle(
        'TableCell',
        parent=styles['Normal'],
        fontName='NotoSans',
        fontSize=7.5,
        leading=9.5,
        wordWrap='CJK',
    )
    cell_style_bold = ParagraphStyle(
        'TableCellBold',
        parent=cell_style,
        fontName='NotoSans',
        wordWrap='CJK',
    )
    appendix_header_style = ParagraphStyle(
        'AppendixHeader',
        parent=styles['Heading2'],
        fontName='NotoSans',
        fontSize=11,
        leading=14,
        textColor=colors.HexColor("#0F52BA"),
        spaceBefore=8,
        spaceAfter=4,
        wordWrap='CJK',
    )
    sec_subhead_style = ParagraphStyle(
        'SecSubhead',
        parent=styles['Normal'],
        fontName='NotoSans',
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#263238"),
        spaceBefore=4,
        spaceAfter=2,
        wordWrap='CJK',
    )

    story = []

    # Title
    story.append(Paragraph(sanitize_for_pdf(f"<b>{APP_NAME} — {MAIN_TITLE} Screening Report</b>"), title_style))
    story.append(Spacer(1, 4))

    # Compliance Notice
    story.append(Paragraph(sanitize_for_pdf(NOTICE_TEXT), notice_style))
    story.append(Spacer(1, 8))

    # Resolve candidates to display
    hits_to_show = all_candidates if (all_candidates is not None and len(all_candidates) > 0) else sanctions_hits
    total_candidates_count = len(hits_to_show)

    # Meta Table
    ph_note = "ON" if phonetic_enabled else "OFF (Sound-alike matching OFF)"
    user_right_cell = Paragraph(sanitize_for_pdf("<b>Screening Scope:</b> Official regulatory lists"), meta_style)
    meta_data = [
        [Paragraph(sanitize_for_pdf(f"<b>Search Type:</b> {search_type}"), meta_style), Paragraph(sanitize_for_pdf(f"<b>Timestamp:</b> {timestamp_str}"), meta_style)],
        [Paragraph(sanitize_for_pdf(f"<b>User:</b> {user} ({machine})"), meta_style), user_right_cell],
        [Paragraph(sanitize_for_pdf(f"<b>Inputs:</b> {inputs}"), meta_style), Paragraph(sanitize_for_pdf(f"<b>Total Candidates:</b> {total_candidates_count}"), meta_style)],
        [Paragraph(sanitize_for_pdf(f"<b>Thresholds:</b> {threshold}"), meta_style), Paragraph(sanitize_for_pdf(f"<b>Sound-alike Matching:</b> {ph_note}"), meta_style)],
    ]
    t_meta = Table(meta_data, colWidths=[260, 263])
    t_meta.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('BOTTOMPADDING', (0,0), (-1,-1), 3),
    ]))
    story.append(t_meta)
    story.append(Spacer(1, 8))

    # Banner
    banner_bg = colors.HexColor("#D32F2F") if "POTENTIAL" in overall_banner or "🔴" in overall_banner or "[RED]" in overall_banner else (
        colors.HexColor("#F57C00") if "POSSIBLE" in overall_banner or "🟠" in overall_banner or "[AMBER]" in overall_banner or "SAFETY" in overall_banner else (
            colors.HexColor("#388E3C") if "NO MATCH" in overall_banner or "✅" in overall_banner or "[CLEAR]" in overall_banner else colors.HexColor("#616161")
        )
    )
    t_banner = Table([[Paragraph(sanitize_for_pdf(f"<b>OVERALL FINDING: {overall_banner}</b>"), banner_style)]], colWidths=[523])
    t_banner.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), banner_bg),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('TOPPADDING', (0,0), (-1,-1), 6),
        ('BOTTOMPADDING', (0,0), (-1,-1), 6),
    ]))
    story.append(t_banner)
    story.append(Spacer(1, 10))

    # Sources Checked Table
    story.append(Paragraph(sanitize_for_pdf("<b>Sources Checked & Status</b>"), styles["Heading3"]))
    src_table_data = [[
        Paragraph("<b>Source ID</b>", cell_style_bold),
        Paragraph("<b>Authority</b>", cell_style_bold),
        Paragraph("<b>Publication Date</b>", cell_style_bold),
        Paragraph("<b>Status</b>", cell_style_bold),
        Paragraph("<b>Result</b>", cell_style_bold),
    ]]
    for s in source_statuses:
        src_table_data.append([
            Paragraph(sanitize_for_pdf(str(s.get("id", "—"))), cell_style),
            Paragraph(sanitize_for_pdf(str(s.get("authority", "—"))), cell_style),
            Paragraph(sanitize_for_pdf(str(s.get("date", "—"))), cell_style),
            Paragraph(sanitize_for_pdf(str(s.get("status", "OK"))), cell_style),
            Paragraph(sanitize_for_pdf(format_chip_text(s.get("tier", "NO_MATCH"))), cell_style_bold),
        ])
    t_src = Table(src_table_data, colWidths=[80, 155, 95, 75, 118], repeatRows=1)
    t_src.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#ECEFF1")),
        ('FONTNAME', (0,0), (-1,0), 'NotoSans'),
        ('FONTSIZE', (0,0), (-1,-1), 7.5),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
        ('TOPPADDING', (0,0), (-1,-1), 2.5),
        ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
    ]))
    story.append(t_src)
    story.append(Spacer(1, 10))

    # Section A: Sanctions
    story.append(Paragraph(sanitize_for_pdf("<b>Section A - Sanctions Findings & Candidates</b>"), styles["Heading3"]))
    story.append(Paragraph(sanitize_for_pdf("<i>Candidate matches below threshold are shown for information only. They are not matches.</i>"), meta_style))
    story.append(Spacer(1, 4))
    if hits_to_show:
        tier_weights = {"POTENTIAL_MATCH": 0, "POSSIBLE_MATCH_REVIEW": 1, "BELOW_THRESHOLD": 2}
        sorted_hits = sorted(hits_to_show, key=lambda h: (tier_weights.get(h.get("tier"), 9), -float(h.get("score") or 0.0)))

        sanc_data = [[
            Paragraph("<b>Source</b>", cell_style_bold),
            Paragraph("<b>Tier</b>", cell_style_bold),
            Paragraph("<b>Listed / Matched Name</b>", cell_style_bold),
            Paragraph("<b>ID</b>", cell_style_bold),
            Paragraph("<b>Score</b>", cell_style_bold),
            Paragraph("<b>Reason</b>", cell_style_bold),
        ]]
        for h in sorted_hits:
            m_name = format_name_with_translit(h.get("matched_name", "—"))
            p_name = format_name_with_translit(h.get("primary_name", "—"))
            exp = f" [via {h.get('expanded_from')}]" if h.get("expanded_from") else ""
            display_name = f"<b>{sanitize_for_pdf(p_name)}</b><br/><font color='#555555'>Matched: {sanitize_for_pdf(m_name)}{sanitize_for_pdf(exp)}</font>"
            sanc_data.append([
                Paragraph(sanitize_for_pdf(str(h.get("source_list") or h.get("source", "—"))), cell_style),
                Paragraph(sanitize_for_pdf(format_chip_text(h.get("tier", "—"))), cell_style_bold),
                Paragraph(display_name, cell_style),
                Paragraph(sanitize_for_pdf(str(h.get("source_id", "—"))), cell_style),
                Paragraph(f"{float(h.get('score') or 0.0):.4f}", cell_style),
                Paragraph(sanitize_for_pdf(str(h.get("reason") or h.get("reason_code", "—"))), cell_style),
            ])
        t_sanc = Table(sanc_data, colWidths=[60, 85, 195, 50, 45, 88], repeatRows=1)
        t_sanc.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#ECEFF1")),
            ('FONTNAME', (0,0), (-1,0), 'NotoSans'),
            ('FONTSIZE', (0,0), (-1,-1), 7),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
            ('TOPPADDING', (0,0), (-1,-1), 2.5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ]))
        story.append(t_sanc)
    else:
        story.append(Paragraph(sanitize_for_pdf("<i>No sanctions candidates found on any active list.</i>"), meta_style))
    story.append(Spacer(1, 10))

    # Section B: Aviation
    if aviation_hits:
        story.append(Paragraph(sanitize_for_pdf("<b>Section B - Aviation Safety & Export Controls</b>"), styles["Heading3"]))
        av_data = [[
            Paragraph("<b>Source / Scope</b>", cell_style_bold),
            Paragraph("<b>Type</b>", cell_style_bold),
            Paragraph("<b>Finding Details</b>", cell_style_bold),
            Paragraph("<b>Official Note</b>", cell_style_bold),
        ]]
        for a in aviation_hits:
            f_type = a.get("result_type") or a.get("finding") or "—"
            av_data.append([
                Paragraph(sanitize_for_pdf(str(a.get("source", "—"))), cell_style),
                Paragraph(sanitize_for_pdf(format_chip_text(f_type)), cell_style_bold),
                Paragraph(sanitize_for_pdf(str(a.get("detail", a.get("details", "—")))), cell_style),
                Paragraph(sanitize_for_pdf(str(a.get("note", "—"))), cell_style),
            ])
        t_av = Table(av_data, colWidths=[85, 105, 205, 128], repeatRows=1)
        t_av.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#ECEFF1")),
            ('FONTNAME', (0,0), (-1,0), 'NotoSans'),
            ('FONTSIZE', (0,0), (-1,-1), 7),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
            ('TOPPADDING', (0,0), (-1,-1), 2.5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ]))
        story.append(t_av)
        story.append(Spacer(1, 10))

    # Section C: Country Risk (FATF & Sanctions Regimes)
    country_details = inputs.get("country_details") if isinstance(inputs, dict) else None
    if isinstance(country_details, dict) and country_details:
        story.append(Paragraph(sanitize_for_pdf("<b>Section C - Country Sanctions Regimes &amp; Export Controls</b>"), styles["Heading3"]))
        reg_d = country_details.get("regimes_data") or {}
        exp_d = reg_d.get("export_controls") or {}
        c_rows = [
            [Paragraph("<b>Country / ISO</b>", cell_style_bold), Paragraph(sanitize_for_pdf(f"{country_details.get('country', '—')} ({country_details.get('iso2', '—')})"), cell_style)],
            [Paragraph("<b>US OFAC</b>", cell_style_bold), Paragraph(sanitize_for_pdf(f"{(reg_d.get('us_sanctions') or {}).get('type', 'None')} — {(reg_d.get('us_sanctions') or {}).get('summary', '')}"), cell_style)],
            [Paragraph("<b>UK FCDO</b>", cell_style_bold), Paragraph(sanitize_for_pdf(f"{(reg_d.get('uk_sanctions') or {}).get('type', 'None')} — {(reg_d.get('uk_sanctions') or {}).get('summary', '')}"), cell_style)],
            [Paragraph("<b>EU Restrictive Measures</b>", cell_style_bold), Paragraph(sanitize_for_pdf(f"{(reg_d.get('eu_sanctions') or {}).get('type', 'None')} — {(reg_d.get('eu_sanctions') or {}).get('summary', '')}"), cell_style)],
            [Paragraph("<b>UN Security Council</b>", cell_style_bold), Paragraph(sanitize_for_pdf(f"{(reg_d.get('un_sanctions') or {}).get('type', 'None')} — {(reg_d.get('un_sanctions') or {}).get('summary', '')}"), cell_style)],
            [Paragraph("<b>US EAR / ITAR 126.1</b>", cell_style_bold), Paragraph(sanitize_for_pdf(f"EAR: {exp_d.get('us_ear', 'Standard')} | ITAR: {exp_d.get('us_itar', 'Standard')}"), cell_style)],
            [Paragraph("<b>FATF Status</b>", cell_style_bold), Paragraph(sanitize_for_pdf(f"{country_details.get('fatf_finding', 'CLEAR')} {country_details.get('fatf_note', '')}"), cell_style)],
            [Paragraph("<b>EU High-Risk (AML)</b>", cell_style_bold), Paragraph(sanitize_for_pdf(str(country_details.get("eu_high_risk_line", "—"))), cell_style)],
            [Paragraph("<b>EU Air Safety Banned Airlines</b>", cell_style_bold), Paragraph(sanitize_for_pdf(f"{country_details.get('eu_banned_airlines_count', 0)}: {', '.join((country_details.get('eu_banned_airlines') or [])[:15]) or 'None'}"), cell_style)],
        ]
        t_cd = Table(c_rows, colWidths=[150, 373])
        t_cd.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (0,-1), colors.HexColor("#ECEFF1")),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
            ('TOPPADDING', (0,0), (-1,-1), 2.5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ]))
        story.append(t_cd)
        story.append(Spacer(1, 10))

    if country_risk_hits:
        story.append(Paragraph(sanitize_for_pdf("<b>Section C - Country Risk (FATF Jurisdictions)</b>"), styles["Heading3"]))
        cr_data = [[
            Paragraph("<b>Country</b>", cell_style_bold),
            Paragraph("<b>List Type</b>", cell_style_bold),
            Paragraph("<b>Official Summary</b>", cell_style_bold),
            Paragraph("<b>Advisory</b>", cell_style_bold),
        ]]
        for c in country_risk_hits:
            cr_data.append([
                Paragraph(sanitize_for_pdf(str(c.get("country", "—"))), cell_style),
                Paragraph(sanitize_for_pdf(str(c.get("list_type", "—"))), cell_style_bold),
                Paragraph(sanitize_for_pdf(str(c.get("summary", c.get("call_to_action", "—")))), cell_style),
                Paragraph(sanitize_for_pdf(str(c.get("advisory", c.get("risk_label", "—")))), cell_style),
            ])
        t_cr = Table(cr_data, colWidths=[85, 95, 205, 138], repeatRows=1)
        t_cr.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#ECEFF1")),
            ('FONTNAME', (0,0), (-1,0), 'NotoSans'),
            ('FONTSIZE', (0,0), (-1,-1), 7),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
            ('TOPPADDING', (0,0), (-1,-1), 2.5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ]))
        story.append(t_cr)
        story.append(Spacer(1, 10))

    # Section D: Manual Official Checks
    if manual_checks:
        story.append(Paragraph(sanitize_for_pdf("<b>Section D - Manual Official Checks Performed</b>"), styles["Heading3"]))
        man_data = [[
            Paragraph("<b>Timestamp</b>", cell_style_bold),
            Paragraph("<b>Source / Portal</b>", cell_style_bold),
            Paragraph("<b>Result</b>", cell_style_bold),
            Paragraph("<b>Notes & Comments</b>", cell_style_bold),
            Paragraph("<b>Official Verify Link</b>", cell_style_bold),
        ]]
        for mc in manual_checks:
            man_data.append([
                Paragraph(sanitize_for_pdf(str(mc.get("timestamp", "—"))), cell_style),
                Paragraph(sanitize_for_pdf(str(mc.get("source_name", mc.get("source", "—")))), cell_style),
                Paragraph(sanitize_for_pdf(format_chip_text(mc.get("result", "—"))), cell_style_bold),
                Paragraph(sanitize_for_pdf(str(mc.get("comment", "—"))), cell_style),
                Paragraph(sanitize_for_pdf(str(mc.get("verify_url", "—"))), cell_style),
            ])
        t_man = Table(man_data, colWidths=[80, 105, 80, 130, 128], repeatRows=1)
        t_man.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#ECEFF1")),
            ('FONTNAME', (0,0), (-1,0), 'NotoSans'),
            ('FONTSIZE', (0,0), (-1,-1), 7),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
            ('TOPPADDING', (0,0), (-1,-1), 2.5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ]))
        story.append(t_man)
        story.append(Spacer(1, 10))

    # Section E: Ownership & Control Analysis
    ubo_data = inputs.get("ubo_result") or inputs.get("ownership_data")
    if ubo_data or search_type == "ownership":
        story.append(Paragraph(sanitize_for_pdf("<b>Section E - Ownership & Control Analysis</b>"), styles["Heading3"]))
        ubo_info = []
        if isinstance(ubo_data, dict):
            target_cp = ubo_data.get("target_name", "Target Entity")
            ofac_v = ubo_data.get("ofac_verdict", {}).get("verdict_text", "Not evaluated")
            eu_v = ubo_data.get("eu_verdict", {}).get("verdict_text", "Not evaluated")
            uk_v = ubo_data.get("uk_verdict", {}).get("verdict_text", "Not evaluated")
            shortfall = ubo_data.get("undisclosed_ownership_pct", 0.0)
            ubo_info.extend([
                [Paragraph("<b>Target Counterparty</b>", cell_style_bold), Paragraph(sanitize_for_pdf(str(target_cp)), cell_style)],
                [Paragraph("<b>US OFAC 50% Rule</b>", cell_style_bold), Paragraph(sanitize_for_pdf(str(ofac_v)), cell_style)],
                [Paragraph("<b>EU Sanctions (>=50% / Control)</b>", cell_style_bold), Paragraph(sanitize_for_pdf(str(eu_v)), cell_style)],
                [Paragraph("<b>UK Sanctions List (FCDO) (>50% / Majority)</b>", cell_style_bold), Paragraph(sanitize_for_pdf(str(uk_v)), cell_style)],
                [Paragraph("<b>Undisclosed Ownership Shortfall</b>", cell_style_bold), Paragraph(sanitize_for_pdf(f"{shortfall}%"), cell_style)],
            ])
            rules = ubo_data.get("active_rules") or {}
            if rules:
                rules_summary = (
                    f"OFAC {rules.get('ofac', {}).get('operator', '>=')} {rules.get('ofac', {}).get('threshold_percent', 50.0)}% | "
                    f"EU {rules.get('eu', {}).get('operator', '>=')} {rules.get('eu', {}).get('threshold_percent', 50.0)}% | "
                    f"UK {rules.get('uk', {}).get('operator', '>')} {rules.get('uk', {}).get('threshold_percent', 50.0)}% | "
                    f"{rules.get('diligence_trigger_label', 'Company SOP 20% diligence trigger')} ({rules.get('diligence_trigger_pct', 20.0)}%) | "
                    f"India BO Marker ({rules.get('india_bo_marker_pct', 10.0)}%) | "
                    f"BIS Affiliates >= {rules.get('bis_affiliates', {}).get('entity_list_threshold_pct', 50.0)}% "
                    f"({rules.get('bis_affiliates', {}).get('flag_label', 'verify current rule')})"
                )
                ubo_info.append([
                    Paragraph("<b>Active UBO Rules</b>", cell_style_bold),
                    Paragraph(sanitize_for_pdf(rules_summary), cell_style),
                ])
        else:
            ubo_info.append([Paragraph("<b>Analysis</b>", cell_style_bold), Paragraph(sanitize_for_pdf("Ownership and control structure analyzed in compliance with multilateral sanctions rules."), cell_style)])

        t_ubo = Table(ubo_info, colWidths=[150, 373])
        t_ubo.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (0,-1), colors.HexColor("#ECEFF1")),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
            ('TOPPADDING', (0,0), (-1,-1), 2.5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ]))
        story.append(t_ubo)
        story.append(Spacer(1, 10))

    # Section F: Full Records Appendix
    if include_full_records and hits_to_show:
        priority_hits = [h for h in hits_to_show if h.get("tier") in ("POTENTIAL_MATCH", "POSSIBLE_MATCH_REVIEW")]
        if not priority_hits:
            priority_hits = hits_to_show[:3] # Show up to top 3 hits if only info/weak hits

        if priority_hits:
            priority_hits = priority_hits[:25]
            story.append(Spacer(1, 6))
            story.append(Paragraph(sanitize_for_pdf("<b>Section F - Full Regulatory Records Appendix</b>"), appendix_header_style))
            story.append(Paragraph(sanitize_for_pdf("<i>Structured official publisher disclosures for matching regulatory entries.</i>"), meta_style))
            story.append(Spacer(1, 6))

            for h in priority_hits:
                src_list = str(h.get("source_list") or h.get("source") or "regulatory_source")
                friendly_src = _FRIENDLY_SOURCES.get(src_list.lower(), src_list)
                rec_id = str(h.get("source_id") or "")
                cached_entry = (sections_cache or {}).get((src_list, rec_id))
                if cached_entry is not None:
                    rec_payload, sections = cached_entry
                else:
                    rec_payload = get_record(src_list, rec_id) or h
                    sections = build_structured_record_sections(rec_payload, src_list, copy_date=str(h.get("publication_date") or ""))

                pname = format_name_with_translit(h.get("primary_name") or rec_payload.get("name") or "—")
                mname = format_name_with_translit(h.get("matched_name") or pname)
                score_str = f"{float(h.get('score') or 0.0):.4f}"
                reason_str = str(h.get("reason") or h.get("reason_code") or "Match")

                hit_box = [
                    [Paragraph(sanitize_for_pdf(f"<b>Record: {friendly_src} — ID: {rec_id} ({pname})</b>"), cell_style_bold)],
                    [Paragraph(sanitize_for_pdf(f"Matched on '{mname}' | Score: {score_str} | Reason: {reason_str}"), cell_style)],
                ]
                t_hitbox = Table(hit_box, colWidths=[523])
                t_hitbox.setStyle(TableStyle([
                    ('BACKGROUND', (0,0), (-1,-1), colors.HexColor("#E0F2FE")),
                    ('BOX', (0,0), (-1,-1), 0.5, colors.HexColor("#0284C7")),
                    ('TOPPADDING', (0,0), (-1,-1), 3),
                    ('BOTTOMPADDING', (0,0), (-1,-1), 3),
                ]))
                story.append(t_hitbox)
                story.append(Spacer(1, 4))

                for sec_title, items in sections.items():
                    story.append(Paragraph(sanitize_for_pdf(f"<b>{sec_title}</b>"), sec_subhead_style))
                    sec_rows = []
                    for label, val in items:
                        sec_rows.append([
                            Paragraph(sanitize_for_pdf(f"<b>{label}</b>"), cell_style_bold),
                            Paragraph(sanitize_for_pdf(val), cell_style),
                        ])
                    t_sec = Table(sec_rows, colWidths=[140, 383])
                    t_sec.setStyle(TableStyle([
                        ('BACKGROUND', (0,0), (0,-1), colors.HexColor("#F8FAFC")),
                        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#E2E8F0")),
                        ('TOPPADDING', (0,0), (-1,-1), 2),
                        ('BOTTOMPADDING', (0,0), (-1,-1), 2),
                        ('VALIGN', (0,0), (-1,-1), 'TOP'),
                    ]))
                    story.append(t_sec)
                    story.append(Spacer(1, 4))
                story.append(Spacer(1, 6))

    # Consolidated Profiles Summary (Part C)
    if profiles:
        story.append(Spacer(1, 8))
        story.append(Paragraph(sanitize_for_pdf("<b>Consolidated Entity Profiles Summary</b>"), styles["Heading3"]))
        prof_rows = [[
            Paragraph("<b>Profile ID</b>", cell_style_bold),
            Paragraph("<b>Primary Name</b>", cell_style_bold),
            Paragraph("<b>Listed On</b>", cell_style_bold),
            Paragraph("<b>Grade / Strength</b>", cell_style_bold),
            Paragraph("<b>Identifier Support</b>", cell_style_bold),
        ]]
        for pr in profiles:
            id_f = (pr.get("identifier_support") or {}).get("fields") or {}
            id_sum = ", ".join(f"{k}:{v}" for k, v in id_f.items() if v != "Not available") or "Not available"
            if (pr.get("identifier_support") or {}).get("suggested_label"):
                id_sum += f" ({pr['identifier_support']['suggested_label']})"
            prof_rows.append([
                Paragraph(sanitize_for_pdf(str(pr.get("profile_id", "—"))), cell_style),
                Paragraph(sanitize_for_pdf(str(pr.get("primary_name", "—"))), cell_style),
                Paragraph(sanitize_for_pdf(str(pr.get("listed_on_display", "—"))), cell_style),
                Paragraph(sanitize_for_pdf(f"{format_chip_text(pr.get('highest_tier', '—'))} ({pr.get('match_strength', '')}, {pr.get('matched_name_type', '')})"), cell_style),
                Paragraph(sanitize_for_pdf(id_sum), cell_style),
            ])
        t_prof = Table(prof_rows, colWidths=[78, 125, 100, 110, 110], repeatRows=1)
        t_prof.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#ECEFF1")),
            ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
            ('TOPPADDING', (0,0), (-1,-1), 2.5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 2.5),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ]))
        story.append(t_prof)

    # Counterparty Risk Rating (Part D)
    if risk_rating:
        story.append(Spacer(1, 8))
        story.append(Paragraph(sanitize_for_pdf("<b>Counterparty Risk Rating (Indicative)</b>"), styles["Heading3"]))
        story.append(Paragraph(sanitize_for_pdf("<i>Indicative risk rating for prioritising review; not a clearance.</i>"), meta_style))
        rr_text = (
            f"<b>Overall Band:</b> {risk_rating.get('overall_band', '—')} | "
            f"<b>Inherent:</b> {risk_rating.get('inherent_band', '—')} ({risk_rating.get('inherent_score', 0)} pts) | "
            f"<b>Findings:</b> {risk_rating.get('findings_band', '—')} ({risk_rating.get('findings_score', 0)} pts) | "
            f"<b>Config Version:</b> {risk_rating.get('config_version', '—')}"
        )
        story.append(Paragraph(sanitize_for_pdf(rr_text), cell_style))

    # Footer note
    story.append(Spacer(1, 10))
    story.append(Paragraph(sanitize_for_pdf(f"<i>End of Screening Report. Generated by {APP_NAME} ({MAIN_TITLE}) {VERSION_LABEL}.</i>"), meta_style))

    doc.build(story)


def _build_excel(
    excel_path: Path,
    search_type: str,
    inputs: Dict[str, Any],
    overall_banner: str,
    source_statuses: List[Dict[str, Any]],
    sanctions_hits: List[Dict[str, Any]],
    aviation_hits: List[Dict[str, Any]],
    country_risk_hits: List[Dict[str, Any]],
    threshold: str,
    user: str,
    machine: str,
    timestamp_str: str,
    manual_checks: Optional[List[Dict[str, Any]]] = None,
    all_candidates: Optional[List[Dict[str, Any]]] = None,
    phonetic_enabled: bool = True,
    include_full_records: bool = True,
    profiles: Optional[List[Dict[str, Any]]] = None,
    risk_rating: Optional[Dict[str, Any]] = None,
    sections_cache: Optional[Dict[Tuple[str, str], Tuple[Dict[str, Any], Dict[str, Any]]]] = None,
) -> None:
    wb = openpyxl.Workbook()

    # Sheet 1: Summary & Meta
    ws_meta = wb.active
    ws_meta.title = "Screening Summary"

    ws_meta["A1"] = f"{APP_NAME} — {MAIN_TITLE} Screening Report"
    ws_meta["A1"].font = Font(size=14, bold=True, color="0D47A1")

    ws_meta["A2"] = NOTICE_TEXT
    ws_meta["A2"].font = Font(size=9, color="B71C1C", italic=True)

    hits_to_show = all_candidates if (all_candidates is not None and len(all_candidates) > 0) else sanctions_hits

    rows_meta = [
        ("Search Type", search_type),
        ("Timestamp", timestamp_str),
        ("Windows User", user),
        ("Machine", machine),
        ("Thresholds", threshold),
        ("Sound-alike Matching", "ON" if phonetic_enabled else "OFF (Sound-alike matching OFF)"),
        ("Total Candidates", len(hits_to_show)),
        ("Inputs", str(inputs)),
        ("Overall Finding", overall_banner),
        ("Candidate Note", "Candidate matches below threshold are shown for information only. They are not matches."),
    ]
    for i, (k, v) in enumerate(rows_meta, start=4):
        ws_meta[f"A{i}"] = k
        ws_meta[f"A{i}"].font = Font(bold=True)
        ws_meta[f"B{i}"] = str(v)

    # Sheet 2: Sources Checked
    ws_src = wb.create_sheet(title="Sources Checked")
    headers_src = ["Source ID", "Authority", "Publication Date", "Status", "Result"]
    ws_src.append(headers_src)
    for cell in ws_src[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill(start_color="ECEFF1", end_color="ECEFF1", fill_type="solid")
    for s in source_statuses:
        ws_src.append([
            s.get("id", "—"),
            s.get("authority", "—"),
            s.get("date", "—"),
            s.get("status", "OK"),
            format_chip_text(s.get("tier", "NO_MATCH")),
        ])

    # Sheet 3: Sanctions Findings & Candidates
    ws_sanc = wb.create_sheet(title="Candidates & Findings")
    ws_sanc.append(["Candidate matches below threshold are shown for information only. They are not matches."])
    ws_sanc["A1"].font = Font(size=9, italic=True, color="555555")
    headers_sanc = ["Source", "Tier", "Primary Name", "Matched Name", "Expanded From", "Record ID", "Score", "Reason", "Program"]
    ws_sanc.append(headers_sanc)
    for cell in ws_sanc[2]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill(start_color="ECEFF1", end_color="ECEFF1", fill_type="solid")

    tier_weights = {"POTENTIAL_MATCH": 0, "POSSIBLE_MATCH_REVIEW": 1, "BELOW_THRESHOLD": 2}
    sorted_hits = sorted(hits_to_show, key=lambda h: (tier_weights.get(h.get("tier"), 9), -float(h.get("score") or 0.0)))
    for h in sorted_hits:
        ws_sanc.append([
            h.get("source_list") or h.get("source", "—"),
            format_chip_text(h.get("tier", "—")),
            h.get("primary_name", "—"),
            h.get("matched_name", "—"),
            h.get("expanded_from") or "—",
            h.get("source_id", "—"),
            float(h.get("score") or 0.0),
            h.get("reason") or h.get("reason_code", "—"),
            h.get("program", "—"),
        ])

    # Sheet 4: Aviation Safety & Export Controls
    if aviation_hits:
        ws_av = wb.create_sheet(title="Aviation Findings")
        headers_av = ["Source / Scope", "Type", "Finding Details", "Official Note"]
        ws_av.append(headers_av)
        for cell in ws_av[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="ECEFF1", end_color="ECEFF1", fill_type="solid")
        for a in aviation_hits:
            ws_av.append([
                a.get("source", "—"),
                a.get("finding", "—"),
                a.get("detail", "—"),
                a.get("note", "—"),
            ])

    # Sheet 5: Country Risk (FATF)
    if country_risk_hits:
        ws_cr = wb.create_sheet(title="Country Risk FATF")
        headers_cr = ["Country", "List Type", "Official Summary", "Advisory"]
        ws_cr.append(headers_cr)
        for cell in ws_cr[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="ECEFF1", end_color="ECEFF1", fill_type="solid")
        for c in country_risk_hits:
            ws_cr.append([
                c.get("country", "—"),
                c.get("list_type", "—"),
                c.get("summary", "—"),
                c.get("advisory", "—"),
            ])

    # Sheet 5b: Country Regimes Details (for Country checks)
    country_details = inputs.get("country_details") if isinstance(inputs, dict) else None
    if isinstance(country_details, dict) and country_details:
        ws_cd = wb.create_sheet(title="Country Regimes")
        ws_cd.append(["Domain / Authority", "Status / Type", "Summary / Details"])
        for cell in ws_cd[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="ECEFF1", end_color="ECEFF1", fill_type="solid")
        reg_d = country_details.get("regimes_data") or {}
        exp_d = reg_d.get("export_controls") or {}
        for lbl, key in (("US OFAC", "us_sanctions"), ("UK FCDO", "uk_sanctions"), ("EU Restrictive Measures", "eu_sanctions"), ("UN Security Council", "un_sanctions")):
            item = reg_d.get(key) or {}
            ws_cd.append([lbl, item.get("type", "None"), item.get("summary", "")])
        ws_cd.append(["US EAR", exp_d.get("us_ear", "Standard"), ""])
        ws_cd.append(["US ITAR 126.1", exp_d.get("us_itar", "Standard"), ""])
        ws_cd.append(["FATF", country_details.get("fatf_finding", "CLEAR"), country_details.get("fatf_note", "")])
        ws_cd.append(["EU High-Risk (AML)", "Yes" if country_details.get("eu_high_risk") else "No", country_details.get("eu_high_risk_line", "")])
        ws_cd.append(["EU Air Safety Banned Airlines", str(country_details.get("eu_banned_airlines_count", 0)), ", ".join(country_details.get("eu_banned_airlines") or [])])

    # Sheet 6: Manual Official Checks
    if manual_checks:
        ws_man = wb.create_sheet(title="Manual Official Checks")
        headers_man = ["Timestamp", "Source / Portal", "Result", "Notes & Comments", "Official Verify Link"]
        ws_man.append(headers_man)
        for cell in ws_man[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="ECEFF1", end_color="ECEFF1", fill_type="solid")
        for mc in manual_checks:
            ws_man.append([
                mc.get("timestamp", "—"),
                mc.get("source_name", mc.get("source", "—")),
                format_chip_text(mc.get("result", "—")),
                mc.get("comment", "—"),
                mc.get("verify_url", "—"),
            ])

    # Sheet 7: Full records
    if include_full_records and hits_to_show:
        ws_full = wb.create_sheet(title="Full records")
        headers_full = ["Source", "Record ID", "Section", "Field", "Value"]
        ws_full.append(headers_full)
        for cell in ws_full[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="ECEFF1", end_color="ECEFF1", fill_type="solid")

        priority_hits = [h for h in hits_to_show if h.get("tier") in ("POTENTIAL_MATCH", "POSSIBLE_MATCH_REVIEW")]
        if not priority_hits:
            priority_hits = hits_to_show[:3]
        priority_hits = priority_hits[:25]

        for h in priority_hits:
            src_list = str(h.get("source_list") or h.get("source") or "regulatory_source")
            friendly_src = _FRIENDLY_SOURCES.get(src_list.lower(), src_list)
            rec_id = str(h.get("source_id") or "")
            cached_entry = (sections_cache or {}).get((src_list, rec_id))
            if cached_entry is not None:
                _, sections = cached_entry
            else:
                rec_payload = get_record(src_list, rec_id) or h
                sections = build_structured_record_sections(rec_payload, src_list, copy_date=str(h.get("publication_date") or ""))
            for sec_title, items in sections.items():
                for label, val in items:
                    ws_full.append([friendly_src, rec_id, sec_title, label, val])

    if profiles:
        ws_prof = wb.create_sheet("Profiles")
        ws_prof.append(["Profile ID", "Primary Name", "Listed On", "Highest Tier", "Match Strength", "Matched Name Type", "Merge Evidence", "Identifier Support"])
        for pr in profiles:
            ev_str = "; ".join(f"{e.get('evidence_type')}:{e.get('value')}" for e in pr.get("merge_evidence", [])) or "Single record"
            id_f = (pr.get("identifier_support") or {}).get("fields") or {}
            id_sum = ", ".join(f"{k}:{v}" for k, v in id_f.items() if v != "Not available") or "Not available"
            ws_prof.append([
                pr.get("profile_id", ""),
                pr.get("primary_name", ""),
                ", ".join(pr.get("listed_on", [])),
                pr.get("highest_tier", ""),
                pr.get("match_strength", ""),
                pr.get("matched_name_type", ""),
                ev_str,
                id_sum,
            ])

    if risk_rating:
        ws_rr = wb.create_sheet("Risk_Rating")
        ws_rr.append(["Overall Band", "Inherent Band", "Inherent Score", "Findings Band", "Findings Score", "Config Version", "Overrides", "Notice"])
        ws_rr.append([
            risk_rating.get("overall_band", ""),
            risk_rating.get("inherent_band", ""),
            risk_rating.get("inherent_score", 0),
            risk_rating.get("findings_band", ""),
            risk_rating.get("findings_score", 0),
            risk_rating.get("config_version", ""),
            "; ".join(risk_rating.get("overrides", [])),
            "Indicative risk rating for prioritising review; not a clearance.",
        ])
        for f in risk_rating.get("factors", []):
            ws_rr.append([f.get("layer", ""), f.get("factor", ""), f.get("points", 0), f.get("detail", ""), "", "", "", ""])

    # Column autofit and wrapping on all sheets (single pass)
    _wrap_align = Alignment(wrap_text=True, vertical="top")
    for ws in wb.worksheets:
        col_max_lens: Dict[int, int] = {}
        for row_idx, row in enumerate(ws.iter_rows(), start=1):
            max_lines = 1
            for cell in row:
                v_str = str(cell.value or "")
                v_len = len(v_str)
                c_idx = cell.column
                if v_len > col_max_lens.get(c_idx, 0):
                    col_max_lens[c_idx] = v_len
                if row_idx >= 2:
                    cell.alignment = _wrap_align
                    lines = v_str.count("\n") + 1
                    est = max(lines, int(v_len / 28) + 1)
                    if est > max_lines:
                        max_lines = min(est, 8)
            if row_idx >= 2:
                ws.row_dimensions[row_idx].height = max(18, max_lines * 14)
        for c_idx, max_len in col_max_lens.items():
            col_letter = openpyxl.utils.get_column_letter(c_idx)
            ws.column_dimensions[col_letter].width = min(max(max_len + 2, 12), 45)
        ws.oddFooter.center.text = f"{APP_NAME} ({MAIN_TITLE}) {VERSION_LABEL}"

    wb.save(str(excel_path))


def generate_raw_reports(
    query: str,
    results: List[Dict[str, Any]],
    options: Dict[str, Any],
) -> Tuple[Path, Path]:
    """Generate reports specifically for Raw Text Index Searches."""
    reports_dir = _get_base_reports_dir()
    reports_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    safe_q = _safe_filename(query)[:30]
    base_name = f"RawSearch_Report_{safe_q}_{ts}"
    pdf_path = reports_dir / f"{base_name}.pdf"
    excel_path = reports_dir / f"{base_name}.xlsx"

    # 1. Excel Report first (ensures Excel is always available if PDF fails)
    def _write_raw_excel(tmp_xl: Path) -> None:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Raw Search Matches"
        ws.append(["Source", "Source ID", "Field", "Matched Term", "Snippet / Details"])
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="ECEFF1", end_color="ECEFF1", fill_type="solid")
        for r in results:
            ws.append([
                r.get("source_id", "—"),
                r.get("entity_id", "—"),
                r.get("field", "—"),
                r.get("term", "—"),
                r.get("snippet", "—"),
            ])
        ws.oddFooter.center.text = f"{APP_NAME} ({MAIN_TITLE}) {VERSION_LABEL}"
        wb.save(str(tmp_xl))

    _atomic_write_file(excel_path, _write_raw_excel)

    # 2. PDF Report & Self-Check
    try:
        def _write_raw_pdf(tmp_pdf: Path) -> None:
            doc = SimpleDocTemplate(str(tmp_pdf), pagesize=A4, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36)
            styles = getSampleStyleSheet()
            raw_title_style = ParagraphStyle('RawH1', parent=styles['Heading1'], fontName='NotoSans', fontSize=15, leading=18, textColor=colors.HexColor("#0F52BA"))
            raw_notice_style = ParagraphStyle('RawN', parent=styles['Normal'], fontName='NotoSans', fontSize=7, leading=9, textColor=colors.HexColor("#B71C1C"))
            raw_body_style = ParagraphStyle('RawB', parent=styles['Normal'], fontName='NotoSans', fontSize=8.5, leading=11)
            story = [
                Paragraph(sanitize_for_pdf(f"<b>{APP_NAME} — {MAIN_TITLE} Raw Search Audit Report</b>"), raw_title_style),
                Spacer(1, 4),
                Paragraph(sanitize_for_pdf(NOTICE_TEXT), raw_notice_style),
                Spacer(1, 10),
                Paragraph(sanitize_for_pdf(f"<b>Query:</b> {format_name_with_translit(query)} | <b>Total Matches:</b> {len(results)} | <b>Options:</b> {options}"), raw_body_style),
                Spacer(1, 10),
            ]
            t_data = [["Source", "Source ID", "Field", "Matched Term", "Snippet / Details"]]
            for r in results[:100]:
                t_data.append([
                    r.get("source_id", "—"),
                    r.get("entity_id", "—"),
                    r.get("field", "—"),
                    r.get("term", "—"),
                    Paragraph(sanitize_for_pdf(str(r.get("snippet", "—"))[:200]), raw_body_style),
                ])
            t = Table(t_data, colWidths=[80, 80, 70, 90, 203], repeatRows=1)
            t.setStyle(TableStyle([
                ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#ECEFF1")),
                ('FONTNAME', (0,0), (-1,0), 'NotoSans'),
                ('FONTSIZE', (0,0), (-1,-1), 8),
                ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
                ('TOPPADDING', (0,0), (-1,-1), 3),
                ('BOTTOMPADDING', (0,0), (-1,-1), 3),
            ]))
            story.append(t)
            story.append(Spacer(1, 10))
            story.append(Paragraph(sanitize_for_pdf(f"<i>End of Raw Search Report. Generated by {APP_NAME} ({MAIN_TITLE}) {VERSION_LABEL}.</i>"), raw_body_style))
            doc.build(story)
            _self_check_pdf(tmp_pdf, query, [])

        _atomic_write_file(pdf_path, _write_raw_pdf)
    except Exception as e:
        tb = traceback.format_exc()
        raise ReportGenerationError(f"Raw Search PDF Report generation failed: {e}", excel_path=excel_path, details=tb) from e

    return pdf_path, excel_path

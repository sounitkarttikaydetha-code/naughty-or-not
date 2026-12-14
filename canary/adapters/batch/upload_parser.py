"""Safe batch upload parsing (.xlsx/.csv only, no macros, <= 5000 rows, <= 10 MB) and Excel export."""
import csv
import hashlib
import io
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

import openpyxl

MAX_BATCH_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_BATCH_ROWS = 5000


class BatchUploadValidationError(ValueError):
    """Raised when a batch screening upload violates format, macro, size, or row limits."""


def parse_batch_upload(raw_bytes: bytes, filename: str) -> Tuple[List[Dict[str, Any]], str]:
    """
    Validate and parse a .xlsx or .csv batch upload.
    Returns (rows, sha256_hex).
    """
    if not raw_bytes:
        raise BatchUploadValidationError("Uploaded file is empty.")
    if len(raw_bytes) > MAX_BATCH_BYTES:
        raise BatchUploadValidationError(f"Uploaded file exceeds 10 MB limit ({len(raw_bytes)} bytes).")

    ext = Path(filename or "").suffix.lower()
    if ext not in {".xlsx", ".csv"}:
        raise BatchUploadValidationError("Only .xlsx and .csv files are permitted (macro-enabled formats rejected).")

    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    rows_out: List[Dict[str, Any]] = []

    if ext == ".xlsx":
        # Reject macros / VBA projects inside ZIP container
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                names = [n.lower() for n in zf.namelist()]
        except zipfile.BadZipFile as exc:
            raise BatchUploadValidationError("Invalid .xlsx file archive.") from exc

        if any("vbaproject.bin" in n or n.endswith(".bin") and "vba" in n for n in names):
            raise BatchUploadValidationError("Macros (vbaProject.bin) are strictly prohibited in batch uploads.")

        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        try:
            ws = wb.active
            iter_rows = ws.iter_rows(values_only=True)
            header_raw = next(iter_rows, None)
            if not header_raw:
                raise BatchUploadValidationError("Spreadsheet contains no header row.")
            headers = [str(h or "").strip().lower() for h in header_raw]
            for raw_row in iter_rows:
                if not any(v is not None and str(v).strip() for v in raw_row):
                    continue
                if len(rows_out) >= MAX_BATCH_ROWS:
                    raise BatchUploadValidationError(f"Batch upload exceeds maximum of {MAX_BATCH_ROWS} rows.")
                rec = _normalize_row(dict(zip(headers, raw_row)))
                rows_out.append(rec)
        finally:
            wb.close()
    else:
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise BatchUploadValidationError("CSV file must be UTF-8 encoded.") from exc
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise BatchUploadValidationError("CSV file contains no header row.")
        for raw_dict in reader:
            norm_dict = {(k or "").strip().lower(): v for k, v in raw_dict.items()}
            if not any(v is not None and str(v).strip() for v in norm_dict.values()):
                continue
            if len(rows_out) >= MAX_BATCH_ROWS:
                raise BatchUploadValidationError(f"Batch upload exceeds maximum of {MAX_BATCH_ROWS} rows.")
            rows_out.append(_normalize_row(norm_dict))

    if not rows_out:
        raise BatchUploadValidationError("No data rows found in uploaded file.")
    return rows_out, file_hash


def _normalize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    name = str(
        row.get("name")
        or row.get("entity_name")
        or row.get("counterparty")
        or row.get("query")
        or ""
    ).strip()
    if not name:
        raise BatchUploadValidationError("Every row must contain a non-empty name.")
    if len(name) > 200:
        raise BatchUploadValidationError("Name length must not exceed 200 characters.")

    qtype = str(row.get("type") or row.get("query_type") or "organisation").strip().lower() or "organisation"
    ident_raw = str(row.get("identifiers") or row.get("identifier") or row.get("id") or row.get("imo") or "").strip()
    identifiers = [x.strip() for x in ident_raw.split(";") if x.strip()] if ident_raw else None
    return {
        "query": name,
        "query_type": qtype,
        "identifiers": identifiers,
        "country": str(row.get("country") or "").strip() or None,
        "dob": str(row.get("dob") or "").strip() or None,
    }


def build_batch_results_excel(batch_id: str, results: List[Dict[str, Any]]) -> bytes:
    """Export batch screening results as an Excel (.xlsx) workbook."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Batch Screening Results"
    ws.append([
        "Query",
        "Type",
        "Overall Tier",
        "Top Source",
        "Top Source ID",
        "Top Match Name",
        "Top Score",
        "Reason",
    ])
    for r in results:
        ws.append([
            r.get("query", ""),
            r.get("query_type", ""),
            r.get("overall_tier", "NO_MATCH"),
            r.get("top_source", ""),
            r.get("top_source_id", ""),
            r.get("top_name", ""),
            round(float(r.get("top_score") or 0.0), 4),
            r.get("reason", ""),
        ])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

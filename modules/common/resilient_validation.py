"""Resilient content-based format detection and update validation for regulatory lists."""

from __future__ import annotations

import csv
import io
import json
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Tuple
import zipfile

import defusedxml.ElementTree as DefusedET

logger = logging.getLogger(__name__)

DEFAULT_MAX_BYTES = 1024 * 1024 * 1024  # 1 GB safety ceiling
DEFAULT_MAX_COUNT_DROP_PCT = 10.0
DEFAULT_MAX_SIZE_DROP_PCT = 30.0
DEFAULT_MAX_REMOVAL_PCT = 5.0
DEFAULT_MAX_PARSE_ERROR_PCT = 1.0


def detect_format_by_content(path: Path) -> str:
    """Detect file format from magic bytes and content structure, never by extension."""
    raw = path.read_bytes()
    if not raw:
        return "unknown"

    head = raw[:4096]
    stripped = head.lstrip()
    low = stripped.lower()

    if head.startswith(b"%PDF"):
        return "pdf"

    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path, "r") as zf:
                names = [n.lower() for n in zf.namelist()]
                if any(n.endswith("xl/workbook.xml") or n == "xl/workbook.xml" for n in names):
                    return "excel"
            return "zip"
        except Exception:
            return "zip"

    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "excel"

    if low.startswith(b"<!doctype html") or low.startswith(b"<html") or b"<html" in low[:512]:
        return "html"

    if low.startswith(b"<?xml") or (stripped.startswith(b"<") and b">" in stripped[:256]):
        return "xml"

    if stripped.startswith((b"{", b"[")):
        try:
            json.loads(raw.decode("utf-8", errors="replace"))
            return "json"
        except Exception:
            pass

    # Distinguish TSV vs CSV from first non-empty lines
    text_sample = raw[:16384].decode("utf-8", errors="replace")
    lines = [ln for ln in text_sample.splitlines() if ln.strip()][:5]
    if lines:
        tabs = sum(ln.count("\t") for ln in lines)
        commas = sum(ln.count(",") for ln in lines)
        if tabs > 0 and tabs >= commas:
            return "tsv"
        if commas > 0 or len(lines) >= 2:
            return "csv"

    return "unknown"


def _match_field_name(col_name: str, target: str, aliases: Dict[str, List[str]]) -> bool:
    """Case-insensitive header/element match against target or configured aliases."""
    c_low = col_name.strip().lower()
    t_low = target.strip().lower()
    if c_low == t_low:
        return True
    for alias in aliases.get(target, []):
        if c_low == str(alias).strip().lower():
            return True
    return False


def _resolve_required_fields(
    available_names: Set[str],
    required_fields: List[str],
    aliases: Dict[str, List[str]],
) -> List[str]:
    """Return list of required_fields missing from available_names."""
    missing: List[str] = []
    for req in required_fields:
        if not any(_match_field_name(avail, req, aliases) for avail in available_names):
            missing.append(req)
    return missing


def _extract_csv_or_tsv(
    text: str,
    delimiter: str,
    required_fields: List[str],
    aliases: Dict[str, List[str]],
) -> Tuple[List[Dict[str, str]], Set[str], int, int]:
    """Parse CSV/TSV by header name (never column index). Returns (rows, headers, total, parse_errors)."""
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    header: Optional[List[str]] = None
    first_row: Optional[List[str]] = None
    for _ in range(10):
        row = next(reader, None)
        if not row:
            break
        if first_row is None:
            first_row = row
        row_set = {c.strip() for c in row if c and c.strip()}
        if not required_fields or any(
            any(_match_field_name(h, req, aliases) for h in row_set)
            for req in required_fields
        ):
            header = [c.strip() for c in row]
            break

    if not header:
        # Headerless OFAC SDN fallback (ent_num first column numeric, >=11 cols)
        if first_row and len(first_row) >= 11 and first_row[0].strip().isdigit():
            header = ["ent_num", "SDN_Name", "SDN_Type", "Program"] + [
                f"col_{i}" for i in range(4, len(first_row))
            ]
            # Rewind to include first_row as data
            reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        else:
            return [], set(), 0, 1

    header_set = {h for h in header if h}
    rows: List[Dict[str, str]] = []
    parse_errors = 0
    total = 0
    for row in reader:
        if not row or not any(c.strip() for c in row):
            continue
        if len(row) == 1 and row[0].strip().startswith("\x1a"):
            continue
        total += 1
        if len(row) < max(1, len(header) // 2):
            parse_errors += 1
            continue
        rec: Dict[str, str] = {}
        for idx, h in enumerate(header):
            if h:
                rec[h] = row[idx].strip() if idx < len(row) else ""
        rows.append(rec)

    return rows, header_set, total, parse_errors


def _extract_xml_records(raw: bytes) -> Tuple[List[Dict[str, str]], Set[str], int, int]:
    """Parse XML records by element names."""
    root = DefusedET.fromstring(raw)
    found_elems: Set[str] = {root.tag.split("}")[-1]}
    rows: List[Dict[str, str]] = []

    # Identify repeating record elements (OFAC, EU, UN, or generic <record>/<entry>/<row>)
    record_tags = {
        "sdnEntry", "sanctionEntity", "INDIVIDUAL", "ENTITY",
        "record", "entry", "row", "item",
    }
    candidates = [el for el in root.iter() if el.tag.split("}")[-1] in record_tags]
    if not candidates:
        # Fallback: direct children of root or grandchildren that have children
        for child in root:
            found_elems.add(child.tag.split("}")[-1])
            if list(child):
                candidates.append(child)

    for el in root.iter():
        found_elems.add(el.tag.split("}")[-1])

    for rec_el in candidates:
        rec: Dict[str, str] = {}
        for k, v in rec_el.attrib.items():
            rec[k] = str(v).strip()
            found_elems.add(k)
        for sub in rec_el.iter():
            tag = sub.tag.split("}")[-1]
            found_elems.add(tag)
            txt = (sub.text or "").strip()
            if txt:
                rec[tag] = f"{rec[tag]} {txt}".strip() if tag in rec else txt
            for ak, av in sub.attrib.items():
                found_elems.add(ak)
                if av and ak not in rec:
                    rec[ak] = str(av).strip()
        if rec:
            rows.append(rec)

    return rows, found_elems, len(rows), 0


def _extract_json_records(raw: bytes) -> Tuple[List[Dict[str, Any]], Set[str], int, int]:
    """Parse JSON records by key names."""
    jdata = json.loads(raw.decode("utf-8", errors="replace"))
    found_keys: Set[str] = set()
    rows_raw: List[Any] = []
    if isinstance(jdata, dict):
        found_keys.update(str(k) for k in jdata.keys())
        for container_key in ("results", "entities", "records", "items", "data"):
            if isinstance(jdata.get(container_key), list):
                rows_raw = jdata[container_key]
                break
        if not rows_raw and ("black_list" in jdata or "grey_list" in jdata):
            for c in jdata.get("black_list", []) + jdata.get("grey_list", []):
                rows_raw.append({"name": str(c), "id": str(c)})
    elif isinstance(jdata, list):
        rows_raw = jdata

    rows: List[Dict[str, Any]] = []
    parse_errors = 0
    for item in rows_raw:
        if isinstance(item, dict):
            found_keys.update(str(k) for k in item.keys())
            rows.append(item)
        else:
            parse_errors += 1
    return rows, found_keys, len(rows_raw), parse_errors


def _extract_excel_records(path: Path) -> Tuple[List[Dict[str, str]], Set[str], int, int]:
    """Parse Excel workbook first sheet by header names."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        it = ws.iter_rows(values_only=True)
        header_raw = next(it, None)
        if not header_raw:
            return [], set(), 0, 1
        header = [str(c).strip() if c is not None else "" for c in header_raw]
        header_set = {h for h in header if h}
        rows: List[Dict[str, str]] = []
        for r in it:
            if not r or not any(c is not None and str(c).strip() for c in r):
                continue
            rec = {
                h: (str(r[idx]).strip() if idx < len(r) and r[idx] is not None else "")
                for idx, h in enumerate(header) if h
            }
            rows.append(rec)
        return rows, header_set, len(rows), 0
    finally:
        wb.close()


def _extract_zip_inner_bytes(path: Path) -> Optional[Tuple[str, bytes]]:
    """Extract first data file inside a ZIP archive."""
    with zipfile.ZipFile(path, "r") as zf:
        for name in zf.namelist():
            low = name.lower()
            if low.endswith((".csv", ".tsv", ".xml", ".json", ".xlsx", ".pdf", ".txt")):
                return name, zf.read(name)
    return None


def _record_fingerprint_map(
    rows: List[Dict[str, Any]],
    aliases: Dict[str, List[str]],
) -> Dict[str, str]:
    """Build {record_id: serialized_row} for diffing added/removed/changed records."""
    id_candidates = (
        aliases.get("id", [])
        + ["ent_num", "Unique ID", "entity_number", "_id", "id", "uid", "DATAID", "euReferenceNumber", "logicalId"]
    )
    out: Dict[str, str] = {}
    for idx, r in enumerate(rows):
        rec_id = ""
        for cand in id_candidates:
            for k, v in r.items():
                if k.strip().lower() == cand.strip().lower() and v not in (None, ""):
                    rec_id = str(v).strip()
                    break
            if rec_id:
                break
        if not rec_id:
            rec_id = f"row_{idx}"
        out[rec_id] = json.dumps(r, sort_keys=True, ensure_ascii=False, default=str)
    return out


def validate_file_resilient(
    path: Path,
    spec: Dict[str, Any],
    prev_file: Optional[Path] = None,
    last_good_count: int = 0,
    last_good_size: int = 0,
    expected_sha256: Optional[str] = None,
    notice_confirmed: bool = False,
) -> Dict[str, Any]:
    """
    Part B resilient validation:
    - Detects format by content (including ZIP inspection)
    - Parses by header/element name (with configurable field_aliases)
    - Enforces checksum, required fields, count/size drop tolerances, safety ceiling,
      anchor entries, removal tolerance (unless notice/delta confirmed), and parse error tolerance.
    Returns dict with ok, hold, reject, reason, info_messages, detected_fmt, format_changed,
    record_count, size_bytes, parse_error_pct, added_count, removed_count, changed_count.
    """
    result: Dict[str, Any] = {
        "ok": False,
        "hold": False,
        "reject": False,
        "reason": "",
        "info_messages": [],
        "detected_fmt": "unknown",
        "format_changed": False,
        "record_count": 0,
        "size_bytes": 0,
        "parse_error_pct": 0.0,
        "added_count": 0,
        "removed_count": 0,
        "changed_count": 0,
    }

    if not path.is_file():
        result["reject"] = True
        result["reason"] = "File not found"
        return result

    size = path.stat().st_size
    result["size_bytes"] = size
    expected = spec.get("expected", {})
    min_bytes = int(expected.get("min_bytes", 100))
    max_bytes = int(expected.get("max_bytes", DEFAULT_MAX_BYTES))
    expected_fmt = str(expected.get("format", "")).lower()

    if size < min_bytes:
        result["reject"] = True
        result["reason"] = f"File size {size} bytes below minimum required {min_bytes} bytes"
        return result

    if size > max_bytes:
        result["hold"] = True
        result["reason"] = f"file unusually large: review ({size} bytes > {max_bytes} bytes ceiling)"
        return result

    # Publisher checksum check (strict reject on mismatch)
    if expected_sha256:
        import hashlib
        actual_sha = hashlib.sha256(path.read_bytes()).hexdigest().lower()
        if actual_sha != expected_sha256.strip().lower():
            result["reject"] = True
            result["reason"] = f"Publisher checksum mismatch: expected {expected_sha256}, got {actual_sha}"
            return result

    detected_fmt = detect_format_by_content(path)
    prev_fmt = detect_format_by_content(prev_file) if (prev_file and prev_file.is_file()) else ""
    format_changed_from_prev = bool(prev_fmt and detected_fmt and prev_fmt != detected_fmt)

    # Size decrease tolerance check (increases never hold; skip when format changed e.g. PDF -> HTML)
    max_size_drop_pct = float(expected.get("max_size_drop_pct", DEFAULT_MAX_SIZE_DROP_PCT))
    if last_good_size > 0 and not format_changed_from_prev:
        size_delta = size - last_good_size
        if size_delta > 0:
            result["info_messages"].append(f"+{size_delta} bytes")
        elif size_delta < 0:
            drop_pct = (abs(size_delta) / float(last_good_size)) * 100.0
            if drop_pct > max_size_drop_pct:
                result["hold"] = True
                result["reason"] = (
                    f"Update held for review: file size fell from {last_good_size} to {size} bytes (-{drop_pct:.1f}%)"
                )
                return result

    work_path = path
    temp_inner_bytes: Optional[bytes] = None
    if detected_fmt == "zip":
        inner = _extract_zip_inner_bytes(path)
        if not inner:
            result["hold"] = True
            result["reason"] = "ZIP archive contains no supported data file"
            return result
        _, temp_inner_bytes = inner
        # Write inner bytes to temporary sibling for content detection
        tmp_unpacked = path.with_suffix(".unzipped.tmp")
        tmp_unpacked.write_bytes(temp_inner_bytes)
        detected_fmt = detect_format_by_content(tmp_unpacked)
        work_path = tmp_unpacked

    try:
        result["detected_fmt"] = detected_fmt
        if expected_fmt and detected_fmt != "unknown" and detected_fmt != expected_fmt:
            result["format_changed"] = True

        aliases: Dict[str, List[str]] = expected.get("field_aliases", {})
        req_cols = list(expected.get("required_columns", []))
        req_elems = list(expected.get("required_elements", []))

        rows: List[Dict[str, Any]] = []
        available_names: Set[str] = set()
        total_rows = 0
        parse_errors = 0

        raw_bytes = work_path.read_bytes()
        if detected_fmt in ("csv", "tsv"):
            delim = "\t" if detected_fmt == "tsv" else ","
            rows, available_names, total_rows, parse_errors = _extract_csv_or_tsv(
                raw_bytes.decode("utf-8", errors="replace"),
                delim,
                req_cols or req_elems,
                aliases,
            )
            req_to_check = req_cols or req_elems
        elif detected_fmt == "xml":
            rows, available_names, total_rows, parse_errors = _extract_xml_records(raw_bytes)
            # If expected format was CSV (e.g., CSV replaced by XML), check req_cols via aliases
            req_to_check = req_elems if not result["format_changed"] else (req_cols or req_elems)
        elif detected_fmt == "json":
            rows, available_names, total_rows, parse_errors = _extract_json_records(raw_bytes)
            req_to_check = req_elems or req_cols
        elif detected_fmt == "excel":
            rows, available_names, total_rows, parse_errors = _extract_excel_records(work_path)
            req_to_check = req_cols or req_elems
        elif detected_fmt in ("pdf", "html"):
            # Delegate to existing format-specific count/anchor check
            from modules.common.source_manager import validate_file
            ok_legacy, msg_legacy, cnt_legacy = validate_file(work_path, spec, last_good_count=0)
            if not ok_legacy:
                result["hold"] = True
                result["reason"] = msg_legacy
                return result
            result["ok"] = True
            result["record_count"] = cnt_legacy
            if result["format_changed"]:
                result["info_messages"].append(
                    f"format changed: {expected_fmt.upper()} -> {detected_fmt.upper()}, read successfully"
                )
            return result
        else:
            result["reject"] = True
            result["reason"] = f"Unrecognized file format (expected {expected_fmt or 'structured data'})"
            return result

        # Check required fields
        missing = _resolve_required_fields(available_names, req_to_check, aliases)
        if missing:
            result["hold"] = True
            result["reason"] = f"Update held for review: missing required field(s): {', '.join(missing)}"
            return result

        # Parse error tolerance
        max_pe_pct = float(expected.get("max_parse_error_pct", DEFAULT_MAX_PARSE_ERROR_PCT))
        pe_pct = (parse_errors / float(max(1, total_rows))) * 100.0 if total_rows > 0 else 100.0
        result["parse_error_pct"] = round(pe_pct, 2)
        if pe_pct > max_pe_pct:
            result["hold"] = True
            result["reason"] = (
                f"Update held for review: parse errors {pe_pct:.1f}% exceed tolerance ({max_pe_pct:.1f}%)"
            )
            return result

        count = len(rows)
        result["record_count"] = count
        min_records = int(expected.get("min_records", 1))
        if count < min_records:
            result["hold"] = True
            result["reason"] = f"Update held for review: record count {count} below minimum expected {min_records}"
            return result

        # Record count decrease check (increases NEVER hold!)
        max_count_drop_pct = float(expected.get("max_count_drop_pct", DEFAULT_MAX_COUNT_DROP_PCT))
        if last_good_count > 0:
            delta_cnt = count - last_good_count
            if delta_cnt > 0:
                result["info_messages"].append(f"+{delta_cnt} records")
            elif delta_cnt < 0:
                drop_pct = (abs(delta_cnt) / float(last_good_count)) * 100.0
                if drop_pct > max_count_drop_pct:
                    result["hold"] = True
                    result["reason"] = (
                        f"Update held for review: record count fell from {last_good_count} to {count} (-{drop_pct:.1f}%)"
                    )
                    return result

        # Anchor entries check
        anchors = spec.get("anchor_entries") or expected.get("anchor_entries") or []
        if anchors:
            corpus_text = "\n".join(
                " ".join(str(v) for v in r.values() if v) for r in rows
            ).lower()
            for anchor in anchors:
                if str(anchor).strip().lower() not in corpus_text:
                    result["hold"] = True
                    result["reason"] = f"Update held for review: anchor entry '{anchor}' missing"
                    return result

        # Diff against prev_file (for removals check and delta summary)
        if prev_file and prev_file.is_file():
            try:
                prev_fmt = detect_format_by_content(prev_file)
                prev_rows: List[Dict[str, Any]] = []
                if prev_fmt in ("csv", "tsv"):
                    prev_rows, _, _, _ = _extract_csv_or_tsv(
                        prev_file.read_text(encoding="utf-8", errors="replace"),
                        "\t" if prev_fmt == "tsv" else ",",
                        req_cols or req_elems,
                        aliases,
                    )
                elif prev_fmt == "xml":
                    prev_rows, _, _, _ = _extract_xml_records(prev_file.read_bytes())
                elif prev_fmt == "json":
                    prev_rows, _, _, _ = _extract_json_records(prev_file.read_bytes())
                elif prev_fmt == "excel":
                    prev_rows, _, _, _ = _extract_excel_records(prev_file)

                if prev_rows:
                    old_map = _record_fingerprint_map(prev_rows, aliases)
                    new_map = _record_fingerprint_map(rows, aliases)
                    added_ids = set(new_map.keys()) - set(old_map.keys())
                    removed_ids = set(old_map.keys()) - set(new_map.keys())
                    changed_ids = {
                        k for k in (set(old_map.keys()) & set(new_map.keys()))
                        if old_map[k] != new_map[k]
                    }
                    result["added_count"] = len(added_ids)
                    result["removed_count"] = len(removed_ids)
                    result["changed_count"] = len(changed_ids)

                    max_rem_pct = float(expected.get("max_removal_pct", DEFAULT_MAX_REMOVAL_PCT))
                    rem_pct = (len(removed_ids) / float(len(old_map))) * 100.0
                    if rem_pct > max_rem_pct and not notice_confirmed:
                        result["hold"] = True
                        result["reason"] = (
                            f"Update held for review: {len(removed_ids)} records removed "
                            f"(-{rem_pct:.1f}%) without confirming notice or delta"
                        )
                        return result
            except Exception as exc:
                logger.debug("Previous file diff skipped: %s", exc)

        if result["format_changed"]:
            result["info_messages"].append(
                f"format changed: {expected_fmt.upper()} -> {detected_fmt.upper()}, read successfully"
            )
        result["ok"] = True
        return result
    finally:
        if work_path != path and work_path.is_file():
            try:
                work_path.unlink()
            except OSError:
                pass

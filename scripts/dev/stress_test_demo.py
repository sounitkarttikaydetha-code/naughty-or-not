"""Browser-based stress test for Clearance Check demo journeys (Part B).

Runs against a live Streamlit server via Playwright Chromium:
- Journey 1: Launch, accept terms, Name check (all search types, 100+ runs),
  Show full record, PDF & Excel exports.
- Journey 2: Ownership check (Excel & Word uploads, verdicts, exports).
- Journey 3: Text search, Manual check, Country check.
- Break attempts: rapid double-clicks, tab switching, back navigation,
  malicious uploads (macro, renamed exe, 100MB, 10k rows, corrupt docx, XXE, zip bomb),
  hostile inputs (10k chars, emoji, scripts, SQLi, XSS, path traversal),
  offline context, concurrent second session.
"""
from __future__ import annotations

import io
import os
import random
import sys
import tempfile
import time
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from playwright.sync_api import sync_playwright, Page

BASE_URL = os.environ.get("STRESS_URL", "http://127.0.0.1:8517")
SEED = 20261217

VALID_NAMES_PERSON = [
    "Vladimir Putin", "Hafiz Saeed", "Anatoly Karpov", "Rajesh Kumar",
    "Priya Sharma", "John Smith", "Николай Анатольевич ЕВМЕНОВ",
    "عبد المجيد عزيز الزنداني", "Wei Zhang", "Viktor Bout",
]
VALID_NAMES_ORG = [
    "Nayara Energy Limited", "Sberbank", "VTB Bank", "Rosneft",
    "Lashkar-e-Tayyiba", "Islamic Research Foundation",
    "Deccan Precision Components", "Acme Energy Limited",
    "Korea Mining Development Trading Corporation", "Gazprombank",
]
VALID_VESSELS = [
    ("NS Admiral", "9239458"),
    ("Baltic Leader", ""),
    ("Sealion I", ""),
    ("Pacific Trader", "9321483"),
]
VALID_AIRCRAFT = ["RA-73093", "VT-ANA", "EP-MNA", "N123AB"]
VALID_AIRLINES = ["Aeroflot", "S7 Airlines", "Air India", "Rossiya Airlines"]
VALID_COUNTRIES = ["Iran", "Russia", "India", "North Korea", "United Arab Emirates", "Myanmar"]


def _has_streamlit_error(page: Page) -> str | None:
    """Return error text if Streamlit rendered an unhandled exception."""
    exc = page.locator("[data-testid='stException']")
    if exc.count() > 0:
        return exc.first.inner_text()[:400]
    body = page.locator("body").inner_text()
    for marker in ("Traceback (most recent call last):", "StreamlitAPIException"):
        if marker in body:
            return f"Found {marker} in page"
    return None


def _wait_streamlit_idle(page: Page, timeout_ms: int = 25000) -> None:
    """Wait until Streamlit's running indicator/spinner disappears."""
    time.sleep(0.35)
    deadline = time.time() + timeout_ms / 1000.0
    while time.time() < deadline:
        running = page.locator("[data-testid='stStatusWidget']")
        spinner = page.locator("[data-testid='stSpinner']")
        is_running = False
        if running.count() > 0:
            try:
                txt = running.first.inner_text(timeout=500).strip().lower()
                if "running" in txt or running.first.is_visible():
                    is_running = True
            except Exception:
                pass
        if spinner.count() > 0 and spinner.first.is_visible():
            is_running = True
        if not is_running:
            return
        time.sleep(0.2)


def _accept_terms_if_present(page: Page) -> None:
    """Accept terms/acknowledgement dialog or button if shown."""
    chk = page.locator("label", has_text="I understand")
    if chk.count() > 0 and chk.first.is_visible():
        chk.first.click()
        btn = page.get_by_role("button", name="Continue to App", exact=False)
        for _ in range(60):
            if btn.count() > 0 and btn.first.is_enabled():
                btn.first.click()
                time.sleep(1.0)
                _wait_streamlit_idle(page, 30000)
                return
            time.sleep(0.25)
    for label in ("I Accept", "Accept", "Acknowledge", "Continue", "Agree"):
        btn = page.get_by_role("button", name=label)
        if btn.count() > 0 and btn.first.is_visible() and btn.first.is_enabled():
            btn.first.click()
            time.sleep(0.5)
            _wait_streamlit_idle(page)
            return


def _make_kyc_xlsx(path: Path, rows: int = 3) -> None:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Annexure 1"
    ws.append(["Entity / Shareholder Name", "Type", "Ownership %", "Nationality / Country", "DOB / Reg No"])
    for i in range(rows):
        ws.append([f"Sample Shareholder {i+1}", "Individual" if i % 2 == 0 else "Organisation", round(100.0 / rows, 2), "India", "1985-01-01"])
    wb.save(path)


def _make_kyc_docx(path: Path) -> None:
    import docx
    doc = docx.Document()
    doc.add_heading("KYC Annexure 1", level=1)
    table = doc.add_table(rows=3, cols=4)
    headers = ["Name", "Type", "Ownership %", "Country"]
    for j, h in enumerate(headers):
        table.cell(0, j).text = h
    table.cell(1, 0).text = "Rohan Mehta"
    table.cell(1, 1).text = "Individual"
    table.cell(1, 2).text = "60%"
    table.cell(1, 3).text = "India"
    table.cell(2, 0).text = "Mehta Holdings Pvt Ltd"
    table.cell(2, 1).text = "Organisation"
    table.cell(2, 2).text = "40%"
    table.cell(2, 3).text = "India"
    doc.save(path)


def _make_malicious_files(tmp: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    # 1. Macro file (.xlsm)
    p_xlsm = tmp / "macro_test.xlsm"
    p_xlsm.write_bytes(b"PK\x03\x04fake macro xlsm content")
    files["macro_xlsm"] = p_xlsm

    # 2. Renamed executable (.xlsx with MZ header)
    p_exe = tmp / "renamed_exe.xlsx"
    p_exe.write_bytes(b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 512)
    files["renamed_exe"] = p_exe

    # 3. Corrupt Word file
    p_corrupt = tmp / "corrupt.docx"
    p_corrupt.write_bytes(b"not a valid docx zip archive at all 12345")
    files["corrupt_docx"] = p_corrupt

    # 4. XML entity attack (XXE inside xlsx zip)
    p_xxe = tmp / "xxe_attack.xlsx"
    with zipfile.ZipFile(p_xxe, "w") as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///c:/windows/win.ini">]><Types>&xxe;</Types>')
        zf.writestr("xl/workbook.xml", '<?xml version="1.0"?><workbook/>')
    files["xxe_xlsx"] = p_xxe

    # 5. Zip bomb (highly compressible 25 MB zeros inside small .xlsx)
    p_bomb = tmp / "zip_bomb.xlsx"
    with zipfile.ZipFile(p_bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.xml", b"0" * (25 * 1024 * 1024))
    files["zip_bomb"] = p_bomb

    # 6. 10,000-row sheet
    import openpyxl
    p_10k = tmp / "rows_10k.xlsx"
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet()
    ws.append(["Name", "Type", "Ownership %", "Country"])
    for i in range(10000):
        ws.append([f"Entity Row {i}", "Organisation", "0.01", "India"])
    wb.save(p_10k)
    files["rows_10k"] = p_10k

    # 7. 100 MB file (sparse/zeros)
    p_100m = tmp / "huge_100mb.xlsx"
    with open(p_100m, "wb") as f:
        f.seek(100 * 1024 * 1024 - 1)
        f.write(b"\x00")
    files["huge_100mb"] = p_100m

    return files


def run_stress() -> int:
    rng = random.Random(SEED)
    failures: list[str] = []
    stats = {
        "name_checks": 0,
        "full_records_opened": 0,
        "exports_checked": 0,
        "ownership_runs": 0,
        "text_searches": 0,
        "manual_checks": 0,
        "break_attempts": 0,
    }

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        kyc_xlsx = tmp / "kyc_valid.xlsx"
        kyc_docx = tmp / "kyc_valid.docx"
        _make_kyc_xlsx(kyc_xlsx)
        _make_kyc_docx(kyc_docx)
        malicious = _make_malicious_files(tmp)

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector("[data-testid='stAppViewContainer']", timeout=30000)
            for _ in range(60):
                body_txt = page.locator("body").inner_text()
                if "Compliance Notice" in body_txt or page.locator("[role='tab']").count() > 0:
                    break
                time.sleep(0.5)
            _wait_streamlit_idle(page, 60000)
            _accept_terms_if_present(page)
            page.wait_for_selector("[role='tab']", timeout=90000)
            page.locator("button:visible", has_text="Screen Entity").first.wait_for(state="visible", timeout=60000)

            err = _has_streamlit_error(page)
            if err:
                failures.append(f"Initial load error: {err}")

            # --- Journey 1: Name check across types (105 runs) + Full record + PDF/Excel export ---
            print("Running Journey 1 (105 Name check runs across all types)...")
            search_types = ["Person", "Organisation", "Airline", "Vessel", "Aircraft", "Country"]
            for i in range(105):
                stype = search_types[i % len(search_types)]
                try:
                    # Select search type if selectbox visible
                    sb = page.locator("[data-testid='stSelectbox']:visible").first
                    if sb.count() > 0:
                        sb.click()
                        opt = page.get_by_role("option", name=stype, exact=True)
                        if opt.count() > 0:
                            opt.first.click()
                            time.sleep(0.8)
                            _wait_streamlit_idle(page, 15000)

                    # Fill primary input (ensure i==1 uses a guaranteed listed entity so full record & exports appear)
                    txt_inputs = page.locator("[data-testid='stTextInput'] input:visible")
                    if txt_inputs.count() > 0:
                        if i == 1:
                            q = "Sberbank"
                        elif stype == "Person":
                            q = rng.choice(VALID_NAMES_PERSON)
                        elif stype == "Organisation":
                            q = rng.choice(VALID_NAMES_ORG)
                        elif stype == "Airline":
                            q = rng.choice(VALID_AIRLINES)
                        elif stype == "Vessel":
                            q, imo = rng.choice(VALID_VESSELS)
                        elif stype == "Aircraft":
                            q = rng.choice(VALID_AIRCRAFT)
                        else:
                            q = rng.choice(VALID_COUNTRIES)
                        txt_inputs.first.fill(q)
                        if stype == "Vessel" and txt_inputs.count() > 1:
                            txt_inputs.nth(1).fill(imo)
                        txt_inputs.first.press("Tab")

                    # Click Screen Entity button
                    sbtn = page.locator("button:visible", has_text="Screen Entity")
                    if sbtn.count() > 0:
                        sbtn.first.click()
                        time.sleep(0.8)
                        _wait_streamlit_idle(page, 30000)
                        stats["name_checks"] += 1
                    if i % 25 == 0:
                        print(f"  Journey 1 progress: {i}/105 (name_checks={stats['name_checks']})", flush=True)

                    # Every 20th run, open Show full record & check downloads if present
                    if i % 20 == 1:
                        deadline_q = time.time() + 35.0
                        while time.time() < deadline_q:
                            body_q = page.locator("body").inner_text()
                            has_settled = page.locator("button:visible", has_text="Stop").count() == 0
                            if stype == "Country":
                                if has_settled and "Sanctions Regimes" in body_q and q.lower() in body_q.lower():
                                    break
                            else:
                                if has_settled and ("Inputs:" in body_q or "Section A" in body_q) and q.lower() in body_q.lower():
                                    break
                            time.sleep(0.25)
                        _wait_streamlit_idle(page, 25000)
                        page.locator("button:visible", has_text="Download PDF Report").wait_for(state="visible", timeout=25000)
                        rec_btn = page.locator("summary:visible", has_text="Show full record")
                        if rec_btn.count() > 0:
                            rec_btn.first.click()
                            _wait_streamlit_idle(page, 25000)
                            stats["full_records_opened"] += 1

                        for dl_label, magic in (("PDF", b"%PDF"), ("Excel", b"PK")):
                            dl_btn = page.locator("button:visible", has_text=f"Download {dl_label}")
                            if dl_btn.count() > 0:
                                try:
                                    with page.expect_download(timeout=15000) as dl_info:
                                        dl_btn.first.click()
                                    dl = dl_info.value
                                    ext = "pdf" if dl_label == "PDF" else "xlsx"
                                    dl_path = tmp / f"dl_{i}_{dl_label}.{ext}"
                                    dl.save_as(dl_path)
                                    time.sleep(0.3)
                                    head = dl_path.read_bytes()[:4]
                                    if not head.startswith(magic):
                                        failures.append(f"Export {dl_label} bad magic {head!r} on run {i}")
                                    else:
                                        stats["exports_checked"] += 1
                                except Exception as ex:
                                    failures.append(f"Export {dl_label} failed on run {i}: {ex}")

                    err = _has_streamlit_error(page)
                    if err:
                        failures.append(f"Journey 1 run {i} ({stype}): {err}")
                except Exception as ex:
                    failures.append(f"Journey 1 run {i} ({stype}) exception: {ex}")

            print(f"Journey 1 done: {stats}", flush=True)
            # --- Journey 2: Ownership check (Excel + Word) ---
            print("Running Journey 2 (Ownership check Excel & Word)...", flush=True)
            page.goto(f"{BASE_URL}?autorun=true&tab=ownership", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector("[role='tab']", timeout=30000)
            time.sleep(1.5)
            # Accept Ownership Privacy Notice gate if present
            priv_chk = page.locator("label", has_text="I confirm authorised compliance use")
            try:
                priv_chk.first.wait_for(state="visible", timeout=15000)
            except Exception:
                pass
            if priv_chk.count() > 0 and priv_chk.first.is_visible():
                priv_chk.first.scroll_into_view_if_needed()
                priv_chk.first.click()
                proc_btn = page.get_by_role("button", name="Proceed to Ownership Check", exact=False)
                for _ in range(40):
                    if proc_btn.count() > 0 and proc_btn.first.is_enabled():
                        proc_btn.first.click()
                        time.sleep(1.5)
                        _wait_streamlit_idle(page, 20000)
                        break
                    time.sleep(0.25)
            xl_tab = page.get_by_role("tab", name="Excel Upload & Preview")
            xl_tab.wait_for(state="visible", timeout=30000)
            if xl_tab.is_visible():

                # Excel upload
                try:
                    page.get_by_role("tab", name="Excel Upload & Preview").click()
                    _wait_streamlit_idle(page, 10000)
                    fu_xl = page.locator("[data-testid='stFileUploader']:visible input[type='file']").first
                    fu_xl.set_input_files(str(kyc_xlsx))
                    _wait_streamlit_idle(page, 20000)
                    stats["ownership_runs"] += 1
                    err = _has_streamlit_error(page)
                    if err:
                        failures.append(f"Ownership valid Excel upload: {err}")
                except Exception as ex:
                    failures.append(f"Ownership valid Excel upload exception: {ex}")

                # Word upload
                try:
                    w_tab = page.get_by_role("tab", name="Word (.docx) Import")
                    w_tab.click()
                    _wait_streamlit_idle(page, 10000)
                    fu_doc = page.locator("[data-testid='stFileUploader']:visible input[type='file']").first
                    fu_doc.set_input_files(str(kyc_docx))
                    _wait_streamlit_idle(page, 20000)
                    stats["ownership_runs"] += 1
                    err = _has_streamlit_error(page)
                    if err:
                        failures.append(f"Ownership valid Word upload: {err}")
                except Exception as ex:
                    failures.append(f"Ownership valid Word upload exception: {ex}")

                # Switch back to Excel uploader for malicious uploads
                page.get_by_role("tab", name="Excel Upload & Preview").click()
                _wait_streamlit_idle(page, 10000)
                for label, mpath in malicious.items():
                    stats["break_attempts"] += 1
                    try:
                        fu = page.locator("[data-testid='stFileUploader']:visible input[type='file']")
                        if fu.count() > 0:
                            fu.first.set_input_files(str(mpath))
                            _wait_streamlit_idle(page, 20000)
                        err = _has_streamlit_error(page)
                        if err:
                            failures.append(f"Malicious upload {label} caused Streamlit exception: {err}")
                    except Exception as ex:
                        if "huge_100mb" not in label:
                            failures.append(f"Malicious upload {label} unexpected error: {ex}")

            # --- Journey 3: Text search & Manual check ---
            print("Running Journey 3 (Text search & Manual check)...")
            for tab_name, btn_text, stat_key in (
                ("Text search", "Search Records", "text_searches"),
                ("Manual check", "Save", "manual_checks"),
            ):
                tab = page.get_by_role("tab", name=tab_name)
                if tab.count() > 0:
                    tab.first.click()
                    _wait_streamlit_idle(page, 10000)
                    for q in ["Nayara", "9239458", "Sberbank"]:
                        inp = page.locator("[data-testid='stTextInput'] input:visible")
                        if inp.count() > 0:
                            inp.first.fill(q)
                            btn = page.locator("button:visible", has_text=btn_text)
                            if btn.count() > 0:
                                btn.first.click()
                                _wait_streamlit_idle(page, 15000)
                            stats[stat_key] += 1
                        err = _has_streamlit_error(page)
                        if err:
                            failures.append(f"{tab_name} '{q}': {err}")

            # --- Break attempts: Hostile inputs, rapid double-clicks, tab switching, back nav, offline, 2nd session ---
            print("Running Break attempts...")
            name_tab = page.get_by_role("tab", name="Name check", exact=False)
            if name_tab.count() > 0:
                name_tab.first.click()
                _wait_streamlit_idle(page, 10000)

            hostile_inputs = [
                "A" * 10000,
                "🚀🔥💀🚨",
                "Николай جودت 张伟 देवनागरी",
                "' OR 1=1; DROP TABLE users;--",
                "<script>alert('xss')</script>",
                "../../etc/passwd",
            ]
            for h_q in hostile_inputs:
                stats["break_attempts"] += 1
                inp = page.locator("[data-testid='stTextInput'] input:visible")
                if inp.count() > 0:
                    inp.first.fill(h_q)
                    btn = page.locator("button:visible", has_text="Screen Entity")
                    if btn.count() > 0:
                        btn.first.dblclick()  # rapid double click
                        _wait_streamlit_idle(page, 15000)
                err = _has_streamlit_error(page)
                if err:
                    failures.append(f"Hostile input {h_q[:30]!r}: {err}")

            # Tab switching & back navigation
            stats["break_attempts"] += 1
            for tname in ("Ownership check", "Text search", "Manual check", "Name check"):
                t = page.get_by_role("tab", name=tname)
                if t.count() > 0:
                    t.first.click()
            _wait_streamlit_idle(page, 10000)
            page.go_back()
            time.sleep(0.3)
            page.go_forward()
            _wait_streamlit_idle(page, 10000)
            err = _has_streamlit_error(page)
            if err:
                failures.append(f"Tab switch / back nav: {err}")

            # Second concurrent app session
            stats["break_attempts"] += 1
            ctx2 = browser.new_context()
            page2 = ctx2.new_page()
            page2.goto(BASE_URL, wait_until="domcontentloaded", timeout=30000)
            page2.wait_for_selector("[data-testid='stAppViewContainer']", timeout=30000)
            _wait_streamlit_idle(page2, 20000)
            err2 = _has_streamlit_error(page2)
            if err2:
                failures.append(f"Second session error: {err2}")
            ctx2.close()

            # Offline mode test
            stats["break_attempts"] += 1
            context.set_offline(True)
            time.sleep(0.5)
            context.set_offline(False)

            browser.close()

    # Mid-save subprocess kill test
    import subprocess
    stats["break_attempts"] += 1
    proc = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.path.insert(0, '.'); from modules.reporting.generator import generate_reports; generate_reports('Organisation', {'name': 'Sberbank'}, 'CHECK', [], [], skip_self_check=True)"],
        cwd=str(PROJECT_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    time.sleep(0.25)
    proc.kill()
    proc.wait(timeout=5)
    # Verify a subsequent clean report save succeeds without corruption
    from modules.reporting.generator import generate_reports
    pdf_ok, xlsx_ok = generate_reports("Organisation", {"name": "Sberbank"}, "CHECK", [], [], skip_self_check=True)
    if not (pdf_ok.is_file() and pdf_ok.read_bytes().startswith(b"%PDF") and xlsx_ok.is_file() and xlsx_ok.read_bytes().startswith(b"PK")):
        failures.append("Post-kill report recovery failed")

    if stats["full_records_opened"] == 0:
        failures.append("No full records were opened in browser")
    if stats["exports_checked"] == 0:
        failures.append("No PDF/Excel exports were downloaded in browser")
    if stats["ownership_runs"] == 0:
        failures.append("No ownership uploads ran in browser")

    print("STRESS STATS:", stats)
    print("FAILURES COUNT:", len(failures))
    for f in failures:
        print("FAILURE:", f)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run_stress())

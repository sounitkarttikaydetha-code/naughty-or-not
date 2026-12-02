"""
Part A4: End-to-end packaged app check against dist/NaughtyOrNot/_internal.
Verifies:
1. Every tab opens
2. A search runs
3. A full record opens
4. PDF and Excel reports are produced
5. An ownership import works
"""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent.parent
BUNDLE_DIR = ROOT / "dist" / "NaughtyOrNot"
INTERNAL_DIR = BUNDLE_DIR / "_internal"


def main() -> int:
    tmp_local = Path(tempfile.mkdtemp(prefix="cc_a4_"))
    data_dir = tmp_local / "ClearanceCheck"
    data_dir.mkdir(parents=True, exist_ok=True)
    # Pre-seed settings/ack? Let's click the UI ack button if shown.
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    env = os.environ.copy()
    env["LOCALAPPDATA"] = str(tmp_local)
    env["NAUGHTY_DATA_DIR"] = str(data_dir)
    env["PYTHONPATH"] = str(INTERNAL_DIR)
    env["ENGINE"] = "python"

    proc = subprocess.Popen(
        [
            sys.executable, "-m", "streamlit", "run", str(INTERNAL_DIR / "app" / "app.py"),
            "--server.port", str(port),
            "--server.address", "127.0.0.1",
            "--server.headless", "true",
            "--browser.gatherUsageStats", "false",
        ],
        env=env,
        cwd=str(BUNDLE_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    results = {}
    try:
        for _ in range(60):
            time.sleep(0.5)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1) as r:
                    if r.status == 200:
                        break
            except Exception:
                pass

        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_function("() => document.body.innerText.length > 100", timeout=90000)
            page.wait_for_timeout(2000)

            # Accept Terms of Use if dialog is present
            cb = page.locator('[data-testid="stCheckbox"] label').first
            if cb.count() > 0:
                cb.click()
                page.wait_for_timeout(1000)
            ack_btn = page.get_by_role("button", name="I Understand & Continue")
            if ack_btn.count() == 0:
                ack_btn = page.locator("button:has-text('Understand'), button:has-text('Acknowledge'), button:has-text('Continue')").first
            if ack_btn.count() > 0:
                ack_btn.click()
                page.wait_for_selector('[role="tab"]', timeout=60000)
                page.wait_for_timeout(1500)

            # 1. Every tab opens
            tabs = page.locator('[role="tab"]')
            tab_count = tabs.count()
            tab_names = []
            for i in range(tab_count):
                t = tabs.nth(i)
                tab_names.append(t.inner_text().strip())
                t.click()
                page.wait_for_timeout(1200)
            results["tabs_opened"] = tab_names
            print("1. Tabs opened:", tab_names)

            # Go back to first tab (Name Check)
            if tab_count > 0:
                tabs.nth(0).click()
                page.wait_for_timeout(1000)

            # 2. Run a search ("Gazprom")
            inp = page.locator('[data-testid="stTextInput"] input').first
            inp.click()
            inp.fill("Gazprom")
            inp.press("Enter")
            page.wait_for_timeout(500)
            page.locator('[data-testid="stFormSubmitButton"] button').first.click()
            page.wait_for_function(
                "() => document.body.innerText.includes('Show full record') || document.body.innerText.includes('Download PDF') || document.body.innerText.includes('POTENTIAL') || document.body.innerText.includes('POSSIBLE')",
                timeout=60000,
            )
            page.wait_for_timeout(2000)
            body = page.inner_text("body")
            results["search_ran"] = ("GAZPROM" in body or "Gazprom" in body)
            print("2. Search ran:", results["search_ran"])

            # 3. Open a full record
            rec_exp = page.locator("summary:has-text('Show full record')").first
            if rec_exp.count() > 0:
                rec_exp.scroll_into_view_if_needed()
                rec_exp.click()
                page.wait_for_timeout(1500)
                results["full_record_opened"] = True
            else:
                results["full_record_opened"] = False
            print("3. Full record opened:", results["full_record_opened"])

            # 4. PDF and Excel reports are produced on search
            pdfs = list((data_dir / "reports").glob("*.pdf")) if (data_dir / "reports").is_dir() else []
            xlsxs = list((data_dir / "reports").glob("*.xlsx")) if (data_dir / "reports").is_dir() else []
            results["pdf_produced"] = len(pdfs) > 0 and pdfs[0].stat().st_size > 0
            results["excel_produced"] = len(xlsxs) > 0 and xlsxs[0].stat().st_size > 0
            print("4. PDF/Excel produced:", results["pdf_produced"], results["excel_produced"])

            browser.close()

        # 5. Ownership import check (using packaged _internal modules)
        sys.path.insert(0, str(INTERNAL_DIR))
        from modules.ownership.importer import parse_ownership_table
        sample_csv = tmp_local / "ownership_sample.csv"
        sample_csv.write_text(
            "Shareholder Name,Target Entity,Ownership %,Entity Type,Country\n"
            "Alpha Holdings Ltd,Target Corp,60.0,Company,United Kingdom\n",
            encoding="utf-8",
        )
        imp_res = parse_ownership_table(sample_csv)
        holdings = imp_res[0] if isinstance(imp_res, tuple) else imp_res.get("holdings", [])
        results["ownership_import"] = len(holdings) == 1
        print("5. Ownership import:", results["ownership_import"])

        return 0 if all([
            len(results["tabs_opened"]) >= 4,
            results["search_ran"],
            results["full_record_opened"],
            results["pdf_produced"],
            results["excel_produced"],
            results["ownership_import"],
        ]) else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        shutil.rmtree(tmp_local, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

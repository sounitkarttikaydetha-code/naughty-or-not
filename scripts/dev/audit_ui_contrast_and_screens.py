"""
Playwright UI Screenshot & WCAG AA Contrast Audit (T14 Section 1.4 & 1.6).
Measures computed foreground vs effective background contrast for every visible
text element across screens in both light and dark OS color schemes.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

CONTRAST_JS = r"""
() => {
  function parseColor(c) {
    if (!c || c === 'transparent' || c === 'rgba(0, 0, 0, 0)') return null;
    const m = c.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
    if (!m) return null;
    return { r: +m[1], g: +m[2], b: +m[3], a: m[4] !== undefined ? +m[4] : 1 };
  }
  function blend(fg, bg) {
    const a = fg.a;
    return {
      r: Math.round(fg.r * a + bg.r * (1 - a)),
      g: Math.round(fg.g * a + bg.g * (1 - a)),
      b: Math.round(fg.b * a + bg.b * (1 - a)),
      a: 1
    };
  }
  function effectiveBg(el) {
    const stack = [];
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const bg = parseColor(getComputedStyle(cur).backgroundColor);
      if (bg && bg.a > 0) stack.push(bg);
      cur = cur.parentElement;
    }
    let res = { r: 255, g: 255, b: 255, a: 1 };
    for (let i = stack.length - 1; i >= 0; i--) {
      res = blend(stack[i], res);
    }
    return res;
  }
  function relLum(c) {
    const ch = [c.r, c.g, c.b].map(v => {
      v /= 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
  }
  function ratio(c1, c2) {
    const l1 = relLum(c1), l2 = relLum(c2);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  }

  const results = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const txt = node.nodeValue.trim();
    if (!txt) continue;
    const el = node.parentElement;
    if (!el) continue;
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) continue;
    // Skip hidden off-screen or Streamlit internal svg/style tags
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG'].includes(el.tagName)) continue;

    let fg = parseColor(st.color);
    if (!fg) continue;
    const bg = effectiveBg(el);
    if (fg.a < 1) fg = blend(fg, bg);
    const cr = ratio(fg, bg);
    const fs = parseFloat(st.fontSize) || 14;
    const fw = parseInt(st.fontWeight, 10) || 400;
    const isLarge = fs >= 24 || (fs >= 18.66 && fw >= 700);
    const req = isLarge ? 3.0 : 4.5;
    results.push({
      text: txt.slice(0, 60),
      tag: el.tagName,
      cls: (el.className || '').toString().slice(0, 40),
      fg: `rgb(${fg.r},${fg.g},${fg.b})`,
      bg: `rgb(${bg.r},${bg.g},${bg.b})`,
      ratio: Number(cr.toFixed(2)),
      required: req,
      pass: cr >= req
    });
  }
  return results;
}
"""


def wait_for_server(port: int, timeout: float = 30.0):
    import urllib.request
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"Streamlit server did not start on port {port}")


def run_audit(out_dir: Path, port: int = 8599, fail_on_contrast: bool = False):
    out_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["STREAMLIT_SERVER_HEADLESS"] = "true"
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "streamlit", "run", str(PROJECT_ROOT / "app.py"),
            "--server.port", str(port),
            "--server.address", "127.0.0.1",
            "--server.headless", "true",
            "--browser.gatherUsageStats", "false",
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    all_findings = []
    try:
        wait_for_server(port, timeout=40.0)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for scheme in ("light", "dark"):
                ctx = browser.new_context(viewport={"width": 1366, "height": 900}, color_scheme=scheme)
                page = ctx.new_page()

                # 1. Name check (empty)
                page.goto(f"http://127.0.0.1:{port}/?autorun=true", wait_until="domcontentloaded")
                page.wait_for_selector("h1", timeout=20000)
                page.wait_for_timeout(1500)
                if scheme == "light":
                    page.screenshot(path=str(out_dir / "01_name_check_empty.png"), full_page=True)
                for item in page.evaluate(CONTRAST_JS):
                    all_findings.append({"screen": "name_check_empty", "scheme": scheme, **item})

                # 2. Source panel & About (expanders in sidebar)
                try:
                    sb = page.locator("[data-testid='stSidebar']")
                    if sb.count() > 0:
                        src_exp = sb.locator("[data-testid='stExpander'] summary")
                        if src_exp.count() > 0:
                            src_exp.first.click()
                            page.wait_for_timeout(500)
                        about_exp = sb.locator("summary:has-text('About')")
                        if about_exp.count() > 0:
                            about_exp.first.click()
                            page.wait_for_timeout(500)
                        if scheme == "light":
                            sb.screenshot(path=str(out_dir / "03_source_panel_and_about.png"))
                except Exception:
                    pass
                for item in page.evaluate(CONTRAST_JS):
                    all_findings.append({"screen": "sidebar_expanded", "scheme": scheme, **item})

                # 3. Name check with results + Full record
                page.goto(f"http://127.0.0.1:{port}/?autorun=true&q=Aeroflot&type=Airline", wait_until="domcontentloaded")
                page.wait_for_selector("h1", timeout=20000)
                page.wait_for_timeout(4500)
                if scheme == "light":
                    page.screenshot(path=str(out_dir / "02_name_check_results.png"), full_page=True)
                for item in page.evaluate(CONTRAST_JS):
                    all_findings.append({"screen": "name_check_results", "scheme": scheme, **item})

                try:
                    fr = page.locator("summary:has-text('Show full record')")
                    if fr.count() > 0:
                        fr.first.click()
                        page.wait_for_timeout(1200)
                        if scheme == "light":
                            page.screenshot(path=str(out_dir / "04_full_record.png"), full_page=True)
                        for item in page.evaluate(CONTRAST_JS):
                            all_findings.append({"screen": "full_record", "scheme": scheme, **item})
                except Exception:
                    pass

                # 4. Ownership check
                page.goto(f"http://127.0.0.1:{port}/?autorun=true&tab=ownership", wait_until="domcontentloaded")
                page.wait_for_selector("h1", timeout=20000)
                page.wait_for_timeout(1500)
                if scheme == "light":
                    page.screenshot(path=str(out_dir / "05_ownership_check.png"), full_page=True)
                for item in page.evaluate(CONTRAST_JS):
                    all_findings.append({"screen": "ownership_check", "scheme": scheme, **item})

                ctx.close()
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    failures = [f for f in all_findings if not f["pass"]]
    lowest = min(all_findings, key=lambda x: x["ratio"]) if all_findings else None
    summary = {
        "total_elements_checked": len(all_findings),
        "failures_count": len(failures),
        "lowest_ratio": lowest["ratio"] if lowest else None,
        "lowest_element": lowest,
        "sample_failures": failures[:20],
    }
    (out_dir / "contrast_report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Checked {len(all_findings)} elements. Failures: {len(failures)}. Lowest ratio: {summary['lowest_ratio']}")
    if failures:
        for f in failures[:8]:
            print(f"  FAIL [{f['scheme']}/{f['screen']}] {f['ratio']}:1 (<{f['required']}) fg={f['fg']} bg={f['bg']} '{f['text']}'")
    if fail_on_contrast and failures:
        sys.exit(1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(PROJECT_ROOT / "reviews" / "screens" / "t14_after"))
    ap.add_argument("--port", type=int, default=8599)
    ap.add_argument("--fail-on-contrast", action="store_true")
    args = ap.parse_args()
    run_audit(Path(args.out), port=args.port, fail_on_contrast=args.fail_on_contrast)

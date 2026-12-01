# Clearance Check — Release Notes

**Prepared by: Antigravity (AI assistant), for review by Sounit Karttikay**

## v1.2.4 (01 Dec 2026)
- **Records DB & Source Updates:** Synchronized records database, updated FATF October 2026 parser, and refined EU person mapping.
- **Root Layout & Release Assets:** Cleaned repository root layout and standardized release asset packaging.

### Known limitations
- Indian MHA list coverage in search and some false positives on common names are being corrected in the next update.

---

## v1.2.2 (30 Nov 2026)
- **Original Light UI Restored:** Restored the light theme across both light and dark Windows colour settings, fixed expander header contrast, removed duplicate banners and duplicate threshold legends, replaced status emojis with drawn status markers, and replaced wide copy boxes with compact Copy name / Copy ID buttons.
- **Clean Structured Full Records:** Full sanctions records now render in clean two-column sections with parsed date/place of birth, nationality, citizenship, and identity document details from OFAC remarks, friendly list and entity-type labels, and no raw HTML or technical dumps in the default view.
- **Optional OpenSanctions Setup Choice:** OpenSanctions is now an optional component during installation (unticked by default). Default installations contain no OpenSanctions prompts, sidebar status, checkboxes, or report entries.
- **Real Publisher List Dates:** Source Freshness, About, and reports now display the real publication or last-updated date from publisher content (or the HTTP Last-Modified header when not stated in content), along with download and last-checked timestamps.
- **Faster Startup & On-Demand Full Records:** Cached UI styles, source metadata, and the screening engine per process, and deferred full-record loading until opened.
- **Person Threshold Fix:** Fixed a rule ordering issue so Person candidates scoring below 0.60 always remain informational and never use company-terms wording.

---

## v1.2.1 (10 Nov 2026)
- **Visual & Brand Polish:** Updated typography to Windows system Segoe UI, standardized on the sapphire blue accent colour, introduced drawn status markers across screen, PDF, and Excel reports, and added the application icon.
- **Original Script Support in PDF Reports:** Embedded Unicode fonts so Cyrillic, Arabic, and Devanagari names print in their original script alongside transliterations.
- **Regulatory List Updates:** Updated the UK Sanctions List and verified all screening results against the baseline.
- **Report Error Handling:** Generated Excel reports first and added a plain-text IT details panel if PDF generation fails.

---

## v1.2.0 (10 Nov 2026 — Superseded by v1.2.1)
- Upgraded the desktop runtime to Python 3.14.
- Added full sanctions record appendices in PDF and Excel reports.
- Added multilateral 50% ownership and control checks.

---

## v1.1.3 (28 Oct 2026)
- Verified index freshness across regulatory sources with SHA-256 hash checks.
- Standardized the 0.50 candidate retrieval floor.
- Added ownership structure risk indicators.

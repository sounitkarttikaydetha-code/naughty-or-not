# User Guide — Clearance Check v1.2.15-rc4

Clearance Check helps legal and compliance teams screen counterparties, individuals, airlines, aircraft, vessels, and countries against official sanctions, export-control, and aviation safety lists on a local Windows workstation.

## 1. Getting Started
- Launch **Clearance Check** from the Start Menu or Desktop shortcut (or `ClearanceCheck.exe` in portable evaluation mode).
- On first launch, the application runs an automatic start-up self-test and displays the **Source Freshness** status in the sidebar.
- All screening logs and exported PDF/Excel reports are saved under `%LOCALAPPDATA%\ClearanceCheck\`.

## 2. Screening Tabs
1. **Name & Entity Check:** Enter an entity, person, airline, vessel, or aircraft name (plus optional Date of Birth, Nationality, or Identifiers such as Passport / IMO / Tail / MSN).
   - **POTENTIAL_MATCH (Red):** High-confidence or corroborated identifier match requiring immediate compliance escalation.
   - **POSSIBLE_MATCH_REVIEW (Orange):** Moderate or partial match requiring analyst review.
   - **BELOW_THRESHOLD (Info):** Phonetic or weak candidates surfaced for transparency.
   - **NO_MATCH (Green):** No matches found in loaded lists.
   - **NOT_CHECKED (Grey):** A source failed to load or is unavailable; the overall banner shows **Incomplete**.
   - Click **Show Full Record** on any hit to inspect structured publisher fields and copy names/IDs.
2. **Country Check:** Screen countries and territories against US OFAC, UK FCDO, EU DG FISMA, UN Security Council, US EAR/ITAR, FATF, and EU Air Safety regimes.
3. **Text Search:** Full-text keyword search across all 12 locally indexed regulatory sources (`raw_index.db`).
4. **Ownership Check:** Upload a 7-sheet Excel workbook (`templates/ownership_template.xlsx`) or Word document to evaluate US OFAC 50% Rule, EU >=50% / Control indicators, UK Sanctions List (FCDO) >50% multi-level look-through, UN/MHA flags, Company SOP 20% diligence triggers, and Indian 10% SBO markers. Exports a combined PDF + Excel compliance pack with an automatic `Prepared by <Windows user> at <time>` log line.
5. **Manual Check:** Structured verification links to official publisher portals.

## 3. Updating Lists
- Click **Update lists** in the sidebar to refresh official sources.
- If a publisher presents a bot challenge or login wall, click **Open official page** and import the downloaded file via **Import downloaded file**.

## 4. Exporting Reports
- Click **Download PDF Report** or **Download Excel Report** after any screening run to save a review-ready report with full regulatory record appendices.

# Niti — Release Notes

*(Previously Clearance Check)*

## v1.2.17 (19 Dec 2026)
Introduces the **Niti** display name, real-life illustrative ownership structures, plain-language screens, an offline ownership structure panel under organisation hits, and security audit fixes.

New & Improved
- **Real-life ownership examples:** Replaced the hypothetical Alpha Ground Services preload in the Ownership check tab with two illustrative public-information structures: **Sheremetyevo International Airport (Moscow)** (including undisclosed trust-split ranges and optional Domodedovo note) and the **Mahan Air network** (with linked general sales agents, OFAC reference numbers, and a `50.0%` vs `49.9%` what-if control).
- **Run ownership check from any hit:** Every organisation hit in Name check now includes a **Run ownership check** button that opens the Ownership tab pre-filled with the counterparty and any linked parties stated in the list record.
- **Plain language everywhere:** Centralised all source names, match labels, reason sentences, entity types, and statuses in `config/user_text.yaml`. Unknown codes show "Details unavailable" instead of raw codes. Technical details (source codes, numeric scores, record references) are tucked under collapsed **Technical details (for IT)** panels.
- **Product rename:** Display name updated to **Niti** (with `legacy_name: Clearance Check` and a "previously Clearance Check" line in About and the user guide). Your local data folder (`%LOCALAPPDATA%\ClearanceCheck`) is unchanged.
- **Offline ownership structure panel:** Organisation hits now include an **Ownership structure** expander showing linked parties from local list records, relationship stores, loaded registries, and saved checks (for information only; never changes match grades).
- **Security hardening:** Resolved all Bandit High/Medium findings in the local relationship store and migration helper (`B324` and `B608`).

Checksums: see `SHA256.txt` in the release assets.

---

## v1.2.15-rc4 (18 Dec 2026)
Upgrades the FollowTheMoney open-standard data layer from `3.5.9` to `4.13.0` with zero screening or profile-quality differences from `v1.2.15-rc3`.

New & Improved
- **FollowTheMoney 4.13.0 upgrade:** Upgraded `followthemoney` to `4.13.0` (MIT) using an `anyascii`-backed MIT/ISC `icu.Transliterator` shim on Windows, native 4.x `Statement` format (`statement_id`, `prop_type`, `external`, `origin`), and `Dataset` metadata (`ftm_datasets`).
- **Control & Territory/Risk schemas (4.11+):** Adopted the FtM `Control` schema for SOP control rights in ownership checks, and `Territory` + `Risk` entities for FATF black/grey, EU high-risk third countries, and comprehensive-sanctions territories.
- **Lossless 3.x → 4.x migration & rollback:** Added `migrate_ftm_store_3x_to_4x` and `rollback_ftm_store` with count/SHA-256 verification and automatic `.rc3.bak.db` backup.
- **CI canary & lockfile:** Pinned `followthemoney==4.13.0` with SHA-256 hashes in `requirements.lock` and added a non-blocking CI canary job for future FtM releases.

Checksums: see SHA256.txt in the assets.

---

## v1.2.15-rc3 (18 Dec 2026)
Demo build fixing cross-list profile merging, entity type mapping, official date-of-birth extraction, and version/documentation consistency.

New & Improved
- **Accurate profile merging:** UN reference numbers are now read strictly from each record's own UN reference field (never from remarks or linked-party text), with a consistency guard that splits any cluster with conflicting own-UN reference numbers or mixed person/organisation records (100.0% recall, 100.0% precision, 0 wrong merges, largest cluster reduced from 126 to 4).
- **Entity type mapping:** Mapped person, organisation, vessel, and aircraft types directly from each source's official type field (including UK `Designation Type` and US CSL `Aircraft`).
- **Official dates of birth:** Extracted DOBs strictly from each source's official DOB fields so listing or amendment years in remarks never cause false DOB conflicts.
- **Version & user guide consistency:** Unified the release version into a single `VERSION` source of truth across the UI, installer, reports, self-test, README, notices, and docs, and regenerated the 2-page PDF User Guide (`docs/USER_GUIDE.pdf`).

Checksums: see SHA256.txt in the assets.

---

## v1.2.15-rc2 (18 Dec 2026)
Full release candidate adding reliable PDF exports, FollowTheMoney open-standard storage with full source history, MCA/GLEIF/BODS/SEC/NSE-BSE corroboration, SEBI debarred entities, improved matching, and measured profile quality.

New & Improved
- **Reliable PDF reports:** Atomic report generation with progress feedback, pre-rendered download bytes, Country sanctions PDF support, and clear error/IT-details fallback with Excel always available (all demo searches generate PDFs in under 5 seconds).
- **Open-standard data layer (FollowTheMoney):** All sanctions lists, consolidated profiles, and ownership graphs are stored as FollowTheMoney entities and timestamped statements with full source provenance and listing history, plus admin-only JSON export.
- **Indian company checks (MCA Master Data):** Automatic CIN verification for Indian entities and corporate shareholders from bulk MCA data, reporting status (active, struck off, under liquidation, dormant, amalgamated) and shell indicators.
- **Parent & beneficial-owner corroboration:** Offline corroboration from GLEIF Level 1/2 (accounting parents and reporting exceptions) and Open Ownership BODS (natural-person beneficial owners), plus targeted on-demand SEC EDGAR (Exhibit 21, Schedule 13D/13G) and NSE/BSE shareholding links. Corroboration flags discrepancies without replacing KYC declarations.
- **SEBI debarred entities & updated KYC form:** Added SEBI debarred-entity screening and updated the default KYC import mapping to the 04.11.2026 Annexure 1 draft (keeping the October 2026 mapping selectable).
- **Improved matching:** Restored 296/296 variant recall, reduced generic sector-word false positives on clean Indian companies, flagged exact vessel names under other search types with a "type differs" note, and added MHA `"possibly the same as <profile>"` suggestions without merging on name alone.
- **Measured profile quality:** Independent cross-list evaluation measured 97.18% recall, 100.0% precision, 0 same-name/different-DOB merges, and 100.0% ID stability across refreshes.

Checksums: see SHA256.txt in the assets.

---

## v1.2.14-rc2 (17 Dec 2026)
Demo build adding consolidated entity profiles across lists, rule-based counterparty risk rating, and improved matching, identifier search, and Indian MHA details.

New & Improved
- **Indian MHA results show full details:** First Schedule, Fourth Schedule, and Section 3 hits and full records now display the entity name, aliases, schedule and entry number, individual details, notification/declaration/extension dates, official link, and copy date in the UI, PDF, and Excel reports.
- **Non-Latin script matching:** Better matching of names in Arabic, Cyrillic, and other scripts directly alongside transliterated forms, without treating multi-word non-Latin names as single generic words.
- **Exact alias matches and fewer generic-word false alarms:** Exact full-name matches on strong listed aliases are flagged as `LIKELY`, while matches sharing only generic or sector words do not trigger `POSSIBLE` or `LIKELY` for organisations.
- **OFAC passport numbers and listed IMO handling:** Passport and ID numbers in OFAC record remarks are searchable, and listed IMO numbers with check-digit errors are searched with a clear warning instead of being rejected.
- **Consolidated entity profiles:** One consolidated profile per sanctioned party across all lists (merged only on strong identifier or composite evidence), with alias quality tags, native-script names, linked parties, ownership links, append-only listing history, and change flags.
- **One result line per party:** Grouped results show `"Listed on: ..."`, per-list grades, match strength, matched name type, and a secondary-identifier support panel (flagging when all entered identifiers conflict without hiding the hit).
- **Indicative counterparty risk rating:** Rule-based two-layer rating (inherent risk and findings) with bands (`Low`, `Medium`, `High`, `Restricted` overrides), contributing factors, suggested review/re-screening steps, and config version auditing in reports.

Checksums: see SHA256.txt in the assets.

---

## v1.2.14-rc1 (17 Dec 2026)
Demo readiness update improving Indian MHA result details, non-Latin script matching, exact alias handling, generic-word precision, and identifier search coverage.

New & Improved
- **Indian MHA results show full details:** First Schedule, Fourth Schedule, and Section 3 hits and full records now display the entity name, aliases, schedule and entry number, individual details, notification/declaration/extension dates, official link, and copy date in the UI, PDF, and Excel reports.
- **Non-Latin script matching:** Names in Arabic, Cyrillic, and other non-Latin scripts are indexed and matched directly alongside transliterated forms, multi-word non-Latin names are no longer treated as single generic words, and non-Latin queries without a match retain the non-Latin warning.
- **Exact alias matches:** Exact full-name matches on strong listed aliases are flagged as `LIKELY`, while weak/low-quality aliases and partial matches remain capped.
- **Fewer false alarms from generic words:** Extended generic and sector descriptor words so matches sharing only generic terms do not trigger `POSSIBLE` or `LIKELY` for organisations.
- **Passport and IMO identifier search:** Passport and ID numbers held in OFAC record remarks are now searchable, and listed IMO numbers with check-digit errors are searched with a clear warning instead of being rejected.

Checksums: see SHA256.txt in the assets.

---

## v1.2.13-rc1 (17 Dec 2026)
Improves source resilience, official feed/delta tracking, administrator access controls, and start-up reliability.

New & Improved
- **Official feeds and backup mirrors:** Sources now use official API/feed routes where available with official mirrors and automatic moved-file discovery on allow-listed publisher domains.
- **Per-update change summaries:** Every list update computes and displays record changes since the previous copy (`+added, removed, amended`).
- **Faster OFAC updates with checksum verification:** Continuous OFAC delta sequences are applied when available and every OFAC file is verified against its published SHA-256 checksum.
- **More frequent update checks:** Confirmed official alert feeds (Federal Register, UK OFSI Atom, UN Press RSS, RBI, PIB) trigger immediate refreshes, while other sources use lightweight ETag/Last-Modified and section-hash checks.
- **Resilient format and size validation:** Format changes (such as CSV to XML) and reordered/aliased columns are handled automatically; suspicious drops, missing required fields, or missing anchor entries are held for administrator review while screening continues on the last good copy.
- **Administrator-only list imports:** Importing list files, approving held updates, managing routes, and assigning manual checks are restricted to administrators listed in read-only `config/admins.yaml`.
- **Scheduled manual checks:** Administrators can assign recurring manual checks for non-automated sources with due reminders and overdue/stale flagging.

Fixed
- **Start-up self-test and launcher:** Verified `canary_02_exact_alias` and `<2s` self-test execution; removed legacy container compose files from the root and cleaned the launcher script.

Security and code clean-up
- Eliminated remaining `B608` parameterized SQL pattern in `records_store.py`, enforced allow-listed HTTPS/redirect validation across helper scripts (`init_data.py`, `source_update_check.py`, `source_watch.py`), removed `shell=True` in deployment cleanup tests, and removed residual dead OpenSanctions scripts and attribution text outside `THIRD_PARTY_NOTICES.md`.

Checksums: see SHA256.txt in the assets.

---

## v1.2.12 (13 Dec 2026)
Improves regulatory list tracking, matching accuracy, identifier validation, and removes OpenSanctions.

New & Improved
- **MHA list dates:** Publication dates for India MHA lists are now read directly from the published files (or shown as "Not stated by publisher" when absent), with download dates tracked separately.
- **MHA notification tracker:** Coverage is now judged by whether the named organisation or person is present in the MHA list (for example, extensions of existing entries such as Islamic Research Foundation are marked covered), and user confirmations are remembered across runs so warnings do not repeat for already-checked notices.
- **FATF cross-checks:** Compares HM Treasury's primary notice against full official lists from IFSCA, RBI, and Singapore Ministry of Law using ISO country codes, reporting Verified, Pending, Not completed, or Differ: review without altering the list automatically.
- **UN, OFAC & UK update alerts and integrity checks:** Added early-signal trackers for UN Security Council press releases, OFAC Recent Actions, and the UK Sanctions List (GOV.UK Content API), plus SHA-256 integrity verification for downloaded OFAC SDN files.
- **Matching improvements:** Better handling of one-letter spelling mistakes on distinctive words (5+ letters), expanded generic/weak word filtering so generic-only overlaps do not trigger Possible matches, and exact identifier matches (such as CIN/registration numbers) now confirm a Likely match.
- **IMO number validation:** Mistyped IMO numbers in Vessel search and ID-only text search are now caught with a clear message and never treated as "no match" (recorded as "IMO not valid: not used").

Removed
- **OpenSanctions removed:** Removed the optional OpenSanctions integration, API key field, installer option, and related configuration. Existing local usage logs remain read-only.

Checksums: see SHA256.txt in the assets.

---

## v1.2.11 (07 Dec 2026)
Fixes local full-record display for India MHA sanctions hits in "Show full record".

Fixed
- **Local MHA Full-Record Display:** `get_record()` now resolves normalized `in_mha` (First Schedule, Fourth Schedule, Unlawful Associations) and `eu_air_safety` source IDs in `records.db`, with an in-memory `IndiaClient` fallback, so "Show full record" displays local identity, aliases, and schedule details instead of "Full record details not available locally".

Checksums: see SHA256.txt in the assets.

---

## v1.2.10 (03 Dec 2026)
Fixes the 6-route e-Gazette UAPA notification tracker and updates all UI/installer version labels.

Fixed
- **e-Gazette UAPA tracker:** Stopped exiting early when the primary `egazette.gov.in` route returns 0 notifications; switched the PIB route to the English MHA page (`AllRelease.aspx?reg=3&lang=1`) with monthly archive queries; added RBI `tableheader` date parsing so PIB and RBI extract dated UAPA notices (including the 13 Nov 2026 Islamic Research Foundation Section 3 extension, 16 Sep 2026 Shahzad Bhatti Network notice, and 15 Jul 2026 Fourth Schedule notice).
- **Tracker status & row display:** Enforced that `OK` is never reported unless at least one notification was parsed (otherwise reporting `NO_NOTIFICATIONS_READ` or `NOT_COMPLETED`), and displayed last checked time, route used, latest notification date/title, and MHA copy coverage on the row.
- **Version alignment (`v1.2.9` & `v1.2.10`):** Aligned UI header, report logger, Windows executable metadata, and installer version strings to match the release tag.

Checksums: see SHA256.txt in the assets.

---

## v1.2.8 (03 Dec 2026)
This update adds early warning for new Indian terrorism-list notifications and a second check on the FATF country lists.

New
- UAPA notification tracker: checks official Indian government sources (Gazette of India, MHA, PIB, NIA, RBI and FIU-India) for new notifications under the Unlawful Activities (Prevention) Act. If one is newer than your copy of the MHA lists, the lists show "Update due". If a site blocks automated access, the app asks you to check the page yourself.
- FATF cross-check: compares the FATF high-risk and monitored jurisdiction lists with other official publications and flags any difference for review.

Improved
- The FATF row now shows the plenary date and the notice date separately.

Known limitations
- This build is not code-signed, so Windows may show an "unknown publisher" warning. Check the SHA-256 in SHA256.txt.
- The tracker and the FATF cross-check depend on external websites and may ask for a manual check.
- Common names that exactly match a listed person (for example Li Na) show as likely. Add a date of birth or nationality to narrow them.
- Very large reports with many hits use significant memory.

Checksums: see SHA256.txt in the assets.

---

## v1.2.7 (02 Dec 2026)
- **Stricter Fail-Safe Error Reporting:** Errors while reading, normalizing, or checking any sanctions, Indian MHA, FATF, or ownership source now always report **Not Checked** with an **Incomplete** overall status instead of falling back silently.
- **Verified Release Checksums:** Automated release SHA-256 verification and added checksum validation tests.
- **Windows Code Signing Support:** Added support for Azure Artifact Signing (via OpenID Connect) and enterprise cloud-key signing for the desktop application, installer, and uninstaller. Unsigned builds are clearly labelled as unsigned builds.

### Known limitations
- Generating a 25-hit PDF report with full records from a cold start can reach ~995 MB peak working-set memory while loading the local sanctions lists and record cache.

---

## v1.2.6 (02 Dec 2026)
- **Consistent Tiering for Indian MHA Lists:** Routed Indian Ministry of Home Affairs (MHA) screening results through the same tiering and false-positive protection rules as international lists, resolving common-name false-likely matches while preserving cross-list typo variant recall.
- **Faster Search:** Cached normalized names, airline aliases, and pre-compiled matching patterns to speed up screening across all lists.
- **Data Folder Renamed to `ClearanceCheck`:** Per-user application data now lives in `%LOCALAPPDATA%\ClearanceCheck` with a one-time verified copy from the legacy folder (preserving the previous folder intact).
- **EU High-Risk Third Countries Flag:** Added a separate country-risk check for EU High-Risk Third Countries (AML), alongside FATF and aviation safety checks, without altering name-screening tiers.
- **Security Clean-Up:** Replaced XML parsing with `defusedxml`, standardized outbound HTTPS requests with domain allowlisting, parameterized raw-search queries, and replaced silent exception handlers with explicit logging.

---

## v1.2.5 (01 Dec 2026)
- **India MHA List Coverage in Search:** Integrated Indian MHA First Schedule, Fourth Schedule, and Unlawful Associations lists into the screening path and fixed substring-in-word matching.
- **False-Positive Caps on Clean Names:** Added one-word reverse partial cap, short-name review cap (`<= 3` chars), generic-word-only overlap cap, Person alias-only differing word-set cap, transliteration-only cap (`POSSIBLE` max), UK CSL ship/aircraft type mapping, and common-name date-of-birth notice.
- **Edge Input Hardening:** Rejected 1–2 character queries (except identifier/airline alias routes such as `S7`) and no-letter inputs (`*`, `%`, `..`), capped single generic words below `LIKELY`, enforced a 200-character limit, and preserved non-Latin warnings.
- **FATF Dates:** Separated statement date (`2026-10-30`) and notice date (`2026-11-11`).

### Known limitations
- Some common personal names may show a likely match against the Indian MHA lists; review the full record and date of birth before escalating. (Resolved in v1.2.6.)

---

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

# Clearance Check

**Offline Sanctions, Aviation & Beneficial Ownership Screening for Windows**

Clearance Check is a standalone Windows desktop application for screening individuals, companies, airlines, aircraft, vessels, and countries against official government sanctions, aviation safety, and high-risk jurisdiction lists.

![Clearance Check Screenshot](assets/screenshot_main.png)

---

## What Clearance Check Does
- **Local Sanctions Screening:** Screens names, dates of birth, nationalities, and identifiers (IMO numbers, aircraft tail numbers, passport/registration IDs) locally against official US OFAC, US Consolidated Screening List (CSL), UK Sanctions List (FCDO), EU Consolidated List, UN Security Council, and India MHA lists.
- **Aviation & Country Risk Checks:** Checks aircraft and airlines against US BIS, EU Air Safety List, and FAA IASA lists, and checks countries against FATF, EU High-Risk Third Countries, and territorial regime rules.
- **Ownership & Control Analysis:** Evaluates corporate ownership structures against US OFAC 50%, EU, and UK rules, company 20% diligence triggers, and India 10% beneficial ownership markers.
- **Compliance Reports:** Generates PDF and Excel screening reports with full regulatory record details and an append-only local activity log.

## What Clearance Check Does Not Do
- It **does not** provide legal advice or official regulatory determinations.
- It **does not** send your counterparty queries or screening logs to external servers (all core screening runs locally on your computer).
- It **does not** automatically clear or approve counterparties; every match must be reviewed by a compliance analyst against official publications.

---

## Install from the Latest Release
1. Open the **Releases** page on GitHub and download the latest release (`v1.2.7` or newer):
   - `ClearanceCheck_Setup_v1.2.7.exe` (Windows installer), or `ClearanceCheck_v1.2.7_Portable.zip` (portable folder)
   - `SHA256.txt`
2. Before running the installer, check its SHA-256 checksum in PowerShell:
   ```powershell
   Get-FileHash -Algorithm SHA256 .\ClearanceCheck_Setup_v1.2.7.exe
   ```
   Confirm the hash matches the value in `SHA256.txt`.
3. **Company laptops:** Obtain IT approval before installing if your organization restricts unsigned or newly downloaded executables.
4. Double-click `ClearanceCheck_Setup_v1.2.7.exe` and follow the setup wizard.
   - *(Optional)* OpenSanctions integration is **off by default** during installation and requires your own OpenSanctions API key if enabled.

---

## System Requirements
- **Operating System:** Windows 10 or Windows 11 (64-bit)
- **Web Runtime:** Microsoft Edge WebView2 Runtime (pre-installed on Windows 11; prompt provided if missing on Windows 10)
- **RAM:** 4 GB minimum (8 GB recommended)
- **Disk Space:** ~500 MB free space for the application and local sanctions lists
- **Network:** Only needed to download official list updates; screening works offline

---

## How List Updates Work
- **Automatic Check:** On startup, Clearance Check checks whether any official list is more than 24 hours old and refreshes changed lists from official government domains only.
- **Manual Update:** Click **Update lists** in the sidebar at any time to check for newer official publications.
- **Browser Import:** If a government portal blocks automated downloads or presents a browser check, click **Open official page** in Source Freshness, download the file in your browser, and import it directly using **Import downloaded file**.
- **Safe Failure:** If a source cannot be checked or fails validation, Clearance Check displays **Not Checked** and marks the overall screening result **Incomplete** rather than reporting Clear.

---

## Running from Source (Optional)
For developers building or testing from source:
```powershell
python scripts/init_data.py
python app/desktop_launcher.py
```

---

## Compliance & Governance (Privacy, Support, Licence & Notices)
- **Privacy:** Queries and screening logs stay in your local application folder (`%LOCALAPPDATA%\ClearanceCheck\logs\screening.db` and `reports\`, with a one-time verified copy from the legacy `NaughtyOrNot` folder). See [docs/PRIVACY_NOTICE.md](docs/PRIVACY_NOTICE.md).
- **Support:** Raise issues or questions on the GitHub repository Issues tab.
- **Licence & Notices:** Licensed under the terms in [LICENSE.md](LICENSE.md). Third-party open-source notices are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and [docs/NOTICE.md](docs/NOTICE.md).

<!-- Easter Egg: Keep scrolling -->
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>W</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>H</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>Y</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>A</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>R</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>E</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>Y</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>O</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>U</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>S</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>T</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>I</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>L</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>L</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>S</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>C</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>R</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>O</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>L</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>L</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>I</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>N</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<p align="center"><b>G</b></p>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
<br>
> You actually scrolled all the way down here? Gotcha. Now smile for the camera. 📸. The developer got bored, you got curious and now we're even. Now go screen something. 🕵️ — Naughty or not, a brainchild of Sounit Karttikay (and the blood, sweat and tokens of Antigravity and Opus, no AIs were sanctioned in the making of this tool)

# Clearance Check

Clearance Check is a Windows desktop application for compliance teams to screen counterparties, airlines, aircraft, vessels, and countries against official sanctions, export-control, and aviation safety lists on a local workstation.

![Clearance Check](docs/screenshots/clearance_check.png)

## What It Checks

- **US Treasury (OFAC):** Specially Designated Nationals and Blocked Persons (SDN) list
- **US International Trade Administration (ITA):** Consolidated Screening List (CSL)
- **UK Foreign, Commonwealth & Development Office (FCDO):** UK Sanctions List
- **European Commission (DG FISMA):** EU Consolidated Financial Sanctions List
- **United Nations Security Council (UNSC):** Consolidated Sanctions List
- **Ministry of Home Affairs, Government of India (MHA):** UAPA First Schedule, Fourth Schedule, and Unlawful Associations
- **US Bureau of Industry and Security (BIS):** Aircraft List and Temporary Denial Orders
- **European Commission (DG MOVE):** EU Air Safety List
- **US Federal Aviation Administration (FAA):** International Aviation Safety Assessment (IASA) Country Categories
- **Financial Action Task Force (FATF):** High-Risk and Monitored Jurisdictions (via HM Treasury Advisory Notice)

## Compliance & Governance

- **Not a legal determination:** Screening hits require human compliance review and verification on the official publisher website.
- **No automatic discovery of undeclared owners:** Ownership & Control checks evaluate the ownership structure you enter or import; they do not search external corporate registries for undisclosed shareholders.

## Install

1. Download the Windows installer (`ClearanceCheck_Setup_v1.2.2.exe`) and `SHA256.txt` from the [Releases](https://github.com/sounitkarttikaydetha-code/naughty-or-not/releases) page.
2. Verify the installer checksum before running:
   ```powershell
   Get-FileHash .\ClearanceCheck_Setup_v1.2.2.exe -Algorithm SHA256
   ```
3. Run the per-user installer (no administrator rights required). On company-managed laptops, obtain IT approval before installing.

> **For testing:** A portable ZIP archive is also published on Releases for isolated evaluation. The standard per-user installer is recommended for regular use. Developers running from source can initialize data with `python scripts/init_data.py`.

## System Requirements & Updates

- **Operating System:** Windows 10 or Windows 11 (64-bit)
- **List Updates:** The application checks for list updates daily and supports manual refresh via **Update lists** in the sidebar.
- **Data Storage:** Screening logs, reports, and downloaded lists are stored per user under `%LOCALAPPDATA%\ClearanceCheck`.

## Documentation & Notices

- [Privacy Notice](docs/PRIVACY_NOTICE.md)
- [Licence](LICENSE.md)
- [Third-Party Notices](THIRD_PARTY_NOTICES.md)
- **Support:** Contact your internal IT or Compliance Engineering team.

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

# Deployment & Verification Guide — Clearance Check v1.2.3

Clearance Check is packaged as a standalone Windows desktop application (per-user installer recommended for regular use; portable ZIP archive also available for isolated testing).

## 1. Per-User Windows Installer (Recommended)
1. Download `ClearanceCheck_Setup_v1.2.3.exe` and `SHA256.txt` from the GitHub Releases page.
2. Verify the SHA-256 checksum in PowerShell before running:
   ```powershell
   Get-FileHash .\ClearanceCheck_Setup_v1.2.3.exe -Algorithm SHA256
   ```
3. Run `ClearanceCheck_Setup_v1.2.3.exe`. It installs to `%LOCALAPPDATA%\Programs\ClearanceCheck` without administrator rights.
4. During setup, **OpenSanctions integration is optional and unchecked by default**. Leave it unchecked unless your compliance team requires OpenSanctions enrichment.
5. Runtime data, downloaded lists, audit logs (`screening.db`), and reports are stored per user under `%LOCALAPPDATA%\ClearanceCheck\`.

## 2. Portable ZIP Archive (For Evaluation)
1. Download `ClearanceCheck_v1.2.3_Portable.zip` and verify its SHA-256 checksum against `SHA256.txt`.
2. Extract the archive and launch `ClearanceCheck.exe`.
3. To keep logs and reports inside the extracted folder instead of `%LOCALAPPDATA%\ClearanceCheck`, create an empty `.portable` file next to `ClearanceCheck.exe`.

## 3. Running from Source (Developers)
- Requires **Python 3.14** (64-bit) on Windows 10/11.
- Install hash-pinned dependencies in a virtual environment:
  ```powershell
  python -m venv .venv314
  .\.venv314\Scripts\pip.exe install --require-hashes -r requirements.lock
  ```
- Initialize data and FTS5 index: `.\.venv314\Scripts\python.exe scripts/init_data.py`
- Launch desktop app: `.\.venv314\Scripts\python.exe desktop_launcher.py`

## 4. Network & Freshness Policy
- Screening queries, beneficial ownership calculations, and PDF/Excel exports run locally on your workstation.
- The application checks official regulatory publisher endpoints on the configured allow-list (`config/sources.yaml`) daily and on manual **Update lists** clicks.
- Honest `ClearanceCheck/1.2.3 (+compliance contact)` User-Agent is sent first; if an allow-listed publisher returns HTTP 403, one fallback retry with a standard browser User-Agent is logged. Bot challenges/CAPTCHAs are never bypassed and instead prompt user-assisted import.

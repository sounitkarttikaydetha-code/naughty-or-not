# Windows Authenticode Code Signing Guide

Clearance Check is ready for Windows Authenticode signing in CI as soon as a code-signing certificate is provisioned by Group IT or Finance.

## 1. What Gets Signed
- **Desktop binary:** `dist/NaughtyOrNot/Clearance Check.exe` (includes embedded `VSVersionInfo` metadata from `installer/version_info.txt`).
- **Uninstaller:** Embedded Inno Setup uninstaller (`SignedUninstaller=yes` in `installer/setup.iss` when `ENABLE_SIGNING` is defined).
- **Installer package:** `ClearanceCheck_Setup_v<version>.exe`.

## 2. Supported Certificate Options
1. **Organization Validation (OV) or Extended Validation (EV) Authenticode certificate** exported as a password-protected `.pfx` (base64-encoded for CI), or via HSM/KMS-backed `signtool.exe`.
2. **Azure Trusted Signing** (recommended for GitHub Actions without managing `.pfx` files) or **Enterprise Internal PKI / AD CS** (if deployed only to domain-joined machines that trust the internal root CA).

## 3. GitHub Actions Configuration
Add the following repository/environment secrets in GitHub (**Settings → Secrets and variables → Actions**):

| Name | Kind | Purpose |
|---|---|---|
| `WINDOWS_SIGNING_CERT_B64` | Secret | Base64-encoded `.pfx` code-signing certificate |
| `WINDOWS_SIGNING_CERT_PASSWORD` | Secret | Password protecting the `.pfx` file |
| `WINDOWS_TIMESTAMP_URL` | Variable (optional) | RFC 3161 timestamp server (defaults to `http://timestamp.digicert.com`) |

### Workflow Behaviour
- **When `WINDOWS_SIGNING_CERT_B64` is set:**
  1. `.github/workflows/build-windows.yml` decodes the certificate to `$RUNNER_TEMP\codesign.pfx`.
  2. Signs `Clearance Check.exe` with `signtool sign /fd SHA256 /tr <timestamp_url> /td SHA256` and verifies with `signtool verify /pa /v`.
  3. Passes `/DENABLE_SIGNING=1` and `/Ssigntool=...` to Inno Setup (`ISCC.exe`) so both the uninstaller and `ClearanceCheck_Setup_v*.exe` are signed.
  4. Verifies `ClearanceCheck_Setup_v*.exe` with `signtool verify /pa /v`.
  5. Deletes the temporary `.pfx` in a `finally` block.
- **When `WINDOWS_SIGNING_CERT_B64` is not set:**
  - The workflow logs `"Signing secret WINDOWS_SIGNING_CERT_B64 not configured; proceeding with unsigned build."` and builds the unsigned installer and portable zip without failing.

## 4. Manual Verification Command
```powershell
signtool verify /pa /v "Clearance Check.exe"
signtool verify /pa /v "ClearanceCheck_Setup_v1.2.6.exe"
```

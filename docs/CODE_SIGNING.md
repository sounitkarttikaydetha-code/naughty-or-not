# Windows Code Signing

Clearance Check supports Windows Authenticode signing for official releases using cloud-hosted keys, with no certificate files or passwords stored in GitHub Secrets.

## What Gets Signed
When signing is enabled on an official release tag:
1. The desktop application (`Clearance Check.exe`)
2. The Windows installer (`ClearanceCheck_Setup_v<version>.exe`)
3. The embedded uninstaller (`SignedUninstaller=yes` in `installer/setup.iss`)

Every signature includes an RFC 3161 trusted timestamp so signatures remain valid after the certificate expires, and is checked with `signtool verify /pa /v` before publishing.

## When Signing Runs
- Signing runs **only** on pushed release tags (`v*`) in the owner's repository.
- Pull requests and forks **never** receive signing permissions and always produce unsigned builds.
- If no signing provider is configured, the build succeeds and the release notes label the assets as an **unsigned build**.

## Option 1: Azure Artifact Signing (Recommended — OpenID Connect)
Uses the official `azure/login@v2` and `azure/artifact-signing-action@v1` GitHub Actions with OpenID Connect (OIDC) federated identity—no stored secrets required.

Configure these GitHub repository **Variables** (**Settings → Secrets and variables → Actions → Variables**):

| Variable | Purpose |
|---|---|
| `AZURE_CLIENT_ID` | Entra ID application (client) ID federated to the repository |
| `AZURE_TENANT_ID` | Microsoft Entra tenant ID |
| `AZURE_SUBSCRIPTION_ID` | Azure subscription ID |
| `AZURE_SIGNING_ENDPOINT` | Azure Artifact Signing endpoint URL |
| `AZURE_SIGNING_ACCOUNT` | Azure Artifact Signing account name |
| `AZURE_SIGNING_CERT_PROFILE` | Certificate profile name |

## Option 2: CA Cloud Key / HSM
For organizations using another cloud key vault or HSM-backed `signtool` command (such as DigiCert KeyLocker or AWS KMS), set the GitHub variable `CLOUD_SIGNING_CMD` with `{file}` as the placeholder for the file path, for example:

```text
signtool.exe sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /csp "DigiCert Signing Manager KSP" /kc "<key-alias>" {file}
```

## Manual Verification
Users and IT teams can verify a signed download in PowerShell:

```powershell
signtool verify /pa /v "ClearanceCheck_Setup_v1.2.15-rc3.exe"
```

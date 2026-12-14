# IT Requests for Group Hosting & Entra ID Integration

This document lists the configuration items Group IT needs to provision before Clearance Check v2 can run as a Group-hosted service with Microsoft Entra ID sign-in.

---

## 1. Microsoft Entra ID App Registration

Please create a single App Registration for Clearance Check (non-production / production as applicable) and provide:

1. **Tenant ID** (`<ENTRA_TENANT_ID>`)
2. **Application (Client) ID** (`<ENTRA_APP_CLIENT_ID>`)
3. **API Application ID URI** (for example `api://<ENTRA_APP_CLIENT_ID>`) with one delegated scope:
   - `access_as_user` — Access Clearance Check screening API as signed-in user
4. **Redirect URIs** (Web / SPA depending on frontend hosting):
   - Production / UAT: `https://<APP_HOST>/auth/callback`
   - Local development (optional): `http://localhost:8501/auth/callback`
5. **Token Configuration:**
   - Enable ID tokens and Access tokens (`v2.0` endpoint).
   - Include `preferred_username` and `groups` (Security groups) or `roles` (App Roles) claims in the token.

---

## 2. Entra ID Security Groups (4 Roles)

Please create four Entra ID security groups (or assign four App Roles) and share their Object IDs so they can be mapped in `config/identity.entra.yaml`:

| Role | Purpose | Access Level |
| :--- | :--- | :--- |
| **Screener** | Operations & legal analysts running checks | Screen entities & countries, create ownership checks, save manual checks, run text search, generate PDF/Excel reports. Cannot refresh/import system lists or change admin settings. |
| **Compliance** | Sanctions compliance officers | All Screener capabilities, plus source refresh/import, cross-check confirmations, index reload, monitoring rules, and case dispositions. |
| **Administrator** | Group IT / application support | All Compliance capabilities plus system configuration, feature flags, and administrative endpoints. |
| **Auditor** | Internal audit / external reviewers | Strictly **read-only**: view sources, records, text search, saved ownership checks, cases, reports, and `/metrics`. Blocked (`403`) from running new screens or modifying state. |

---

## 3. Configuration Delivery

Once Group IT provides the values above, deploy them via environment variables or a mounted `config/identity.entra.yaml` based on `config/identity.entra.example.yaml`. No secrets or real tenant identifiers are stored in the source repository.

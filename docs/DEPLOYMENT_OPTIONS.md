# Deployment Options & Group IT Prerequisites

Clearance Check supports three deployment models. In all Group-hosted models, data remains in **Central India** (`centralindia`) by default and no company data is embedded in container images.

---

## Option 1: Standalone Windows Desktop (v1.2.12 / Canary Side-by-Side)

| Item | Details |
| :--- | :--- |
| **Runtime** | Windows 10/11 (x64) + Edge WebView2 Evergreen Runtime |
| **API / UI** | Streamlit thin client calls FastAPI `/api/v1` in-process (zero network port required externally) |
| **Identity** | Windows user (`windows_fallback`, clearly labelled) |
| **Storage** | Local SQLite (`%LOCALAPPDATA%\ClearanceCheck` or `ClearanceCheckCanary`) |
| **IT Inputs Needed** | Code-signing certificate / Azure Artifact Signing profile for installer EXE; outbound HTTPS allowlist for official list refresh URLs |

---

## Option 2: Azure Container Apps + Managed PostgreSQL (`infra/terraform/`)

Recommended for Group-hosted multi-user deployment.

| Component | Details |
| :--- | :--- |
| **Compute** | Azure Container Apps (`internal_load_balancer_enabled = true`, 4 Uvicorn workers per replica, read-only rootfs) |
| **Database** | Azure Database for PostgreSQL Flexible Server 16 (private VNet delegation, 35-day backup) |
| **Secrets** | Azure Key Vault (private endpoint, RBAC authorization) |
| **Observability** | Log Analytics Workspace + Application Insights (structured JSON stdout logs, zero PII) |
| **Central Refresh** | Scheduled Container App Job running `python -m canary.workers.central_refresh` writing to shared Azure Files / volume mounted `:ro` by API workers |
| **IT Inputs Needed** | Subscription & Resource Group, VNet/subnet CIDRs, ACR image path, Entra Tenant ID & App Client ID, Entra security group Object IDs (`Screener`, `Compliance`, `Administrator`, `Auditor`), private DNS/VPN routing, Key Vault DB credentials |

---

## Option 3: Group Linux VM (`compose.canary.yml`)

Suitable if Group IT prefers a dedicated single-VM or VM-pair hosting model inside the corporate VNet.

| Component | Details |
| :--- | :--- |
| **Compute** | Ubuntu/RHEL Linux VM with Docker Engine + Docker Compose (`compose.canary.yml`) |
| **Services** | `api` (4 workers, `--read-only`), `refresh-worker` (central list download & atomic index swap), `postgres` (or Group managed PostgreSQL) |
| **Reverse Proxy** | Corporate Nginx/IIS/Application Gateway terminating TLS and forwarding to `127.0.0.1:8000` |
| **IT Inputs Needed** | VM provisioning + disk encryption, TLS certificate for internal hostname, Entra ID App Registration + redirect URI, SMTP relay host (if email alerts enabled), scheduled VM/PostgreSQL backup policy |

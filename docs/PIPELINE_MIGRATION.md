# Group GitLab CI/CD Pipeline Migration Guide

This repository contains `.gitlab-ci.yml` mapping the GitHub Actions CI/CD workflow (`canary.yml` and `build-windows.yml`) to Group GitLab.

## 1. Stage-by-Stage Parity with GitHub Actions

| GitLab Stage & Job | GitHub Actions Equivalent | Purpose |
|---|---|---|
| `test` / `layered_architecture_and_signature` | `layered_architecture_lint`, `signature_integrity` | Enforce clean-architecture imports, thin-client UI lint, author signature hash, and secret/confidentiality scan. |
| `test` / `full_suite_and_postgres_integration` | `database_migrations`, `roles_and_auth`, `api_contract_tests` | Run API, RBAC, monitoring, batch, case, SAP/Ariba mock, Alembic, and append-only tests against PostgreSQL 16 service. |
| `test` / `golden_regression_and_parity` | `results_parity_job` | Verify golden regression set and fast-check parity against v1.2.12 baseline. |
| `test` / `failsafe_and_mutation_checks` | `test_and_build` (fail-safe & mutation steps) | Execute fail-safe matrix (`run_failsafe_matrix.py`) and mutation checks (`run_mutation_check.py`). |
| `test` / `iac_template_validation` | Terraform validation | Verify `infra/terraform/` formatting and schema validity locally without touching Azure. |
| `build` / `build_container_image` | `container_build_and_test` | Build `Dockerfile.canary` multi-stage non-root image and verify read-only `/health` smoke check. |
| `build` / `build_windows_desktop_package` | `canary_release` / `build-windows.yml` | Optional manual/tagged PyInstaller desktop bundle job for Windows runners. |
| `security_scan` / `dependency_vulnerability_scan` | `dependency_and_image_scan` (`pip-audit`) | Scan pinned Python packages for known vulnerabilities and verify `pip check`. |
| `security_scan` / `container_image_trivy_scan` | `dependency_and_image_scan` (Trivy) | Scan built container image tar for CRITICAL/HIGH OS and library vulnerabilities. |
| `sbom` / `generate_sbom` | SBOM archival | Generate CycloneDX JSON SBOMs (`sbom-container.cdx.json`, `sbom-repo.cdx.json`) via Trivy. |
| `release` / `publish_canary_release` | `canary_release` | Tag-triggered pre-release labelled *"Canary: not for screening decisions"* (never replaces latest stable). |

## 2. What Group IT Must Supply

### Runners
1. **Linux Docker / Kubernetes Runner:**
   - Supports privileged Docker-in-Docker (`docker:27.3-dind`) or rootless Kaniko/Buildah if DinD is disallowed by Group security policy.
   - Network access allowed to the internal Group mirror for PyPI (`pip`), Docker Hub / internal base image proxy, and Terraform providers (or pre-warmed air-gapped cache).
2. **Optional Windows Runner (tag: `windows-shared`):**
   - Required only if Group IT builds the Windows desktop `.exe`/installer via GitLab; otherwise Windows desktop packaging stays separate.

### Container Registry
- Enable GitLab Container Registry (or provide Azure Container Registry hostname + credentials):
  - Placeholder Registry URL: `<GROUP_CONTAINER_REGISTRY>.azurecr.io` or `$CI_REGISTRY_IMAGE`
  - Service Principal / Robot Push Account with least-privilege `AcrPush` (for CI) and `AcrPull` (for ACA managed identity).

### CI/CD Variables & Secrets (GitLab Project / Group Settings)
Do not commit any secret into the repository. Configure all of the following as **Protected** and **Masked** CI/CD variables in GitLab:

| Variable Name | Description |
|---|---|
| `PIP_INDEX_URL` | Internal Group PyPI proxy URL (optional if air-gapped) |
| `REGISTRY_URL` | Target Group ACR / GitLab registry URL |
| `REGISTRY_USERNAME` | Registry robot/SP client ID (`<PLACEHOLDER>`) |
| `REGISTRY_PASSWORD` | Registry robot/SP secret (`<PLACEHOLDER>`) |
| `AZURE_OIDC_CLIENT_ID` | Federated workload identity client ID (for future non-canary deploy stage) |
| `AZURE_TENANT_ID` | Group Entra ID tenant GUID (`<ENTRA_TENANT_ID>`) |
| `AZURE_SUBSCRIPTION_ID` | Target Azure subscription GUID (`<AZURE_SUBSCRIPTION_ID>`) |
| `CODE_SIGNING_PROFILE` | Windows Authenticode / Azure Trusted Signing profile if Windows runner enabled |

## 3. Local Validation Only (Current Status)
- `.gitlab-ci.yml` has been validated locally for YAML structure, stage ordering, job dependencies (`needs:`), artifact paths, and coverage of all required checks.
- It has **not** been pushed to any Group GitLab instance.

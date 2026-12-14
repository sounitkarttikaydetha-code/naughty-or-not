"""Validation tests for Azure IaC Terraform templates (offline static checks)."""
from pathlib import Path
import re

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TF_DIR = PROJECT_ROOT / "infra" / "terraform"


def test_terraform_templates_present_and_parameterized():
    for fname in ("versions.tf", "variables.tf", "main.tf", "outputs.tf", "terraform.tfvars.example"):
        assert (TF_DIR / fname).is_file(), f"Missing {fname}"

    vars_txt = (TF_DIR / "variables.tf").read_text(encoding="utf-8")
    main_txt = (TF_DIR / "main.tf").read_text(encoding="utf-8")
    assert 'default     = "centralindia"' in vars_txt

    for resource_type in (
        "azurerm_container_app_environment",
        "azurerm_container_app",
        "azurerm_postgresql_flexible_server",
        "azurerm_key_vault",
        "azurerm_log_analytics_workspace",
        "azurerm_application_insights",
        "azurerm_virtual_network",
        "azurerm_private_endpoint",
    ):
        assert resource_type in main_txt, f"Missing resource {resource_type}"

    # Zero real Azure subscription/tenant UUIDs in IaC files
    uuid_pat = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
    for tf_file in TF_DIR.iterdir():
        if tf_file.is_file():
            assert not uuid_pat.findall(tf_file.read_text(encoding="utf-8")), f"Unexpected UUID in {tf_file.name}"

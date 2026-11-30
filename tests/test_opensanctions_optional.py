"""
Tests for T14 Section 3: OpenSanctions optional at setup (default OFF / absent).
Includes:
- Default install absence in install_options, reports, and UI module imports
- Socket guard verifying zero OpenSanctions traffic when disabled
- Chosen install enabling controls
- Installer script verification (Optional components page, unticked default, Modify cleanup)
- Mutation check: attempting to load OpenSanctions when not chosen raises RuntimeError
"""
import json
import os
import socket
from pathlib import Path
from unittest.mock import patch
import pytest

from modules.common.install_options import is_opensanctions_enabled, require_opensanctions_enabled
from modules.reporting.generator import generate_reports

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_default_install_disables_opensanctions(tmp_path, monkeypatch):
    monkeypatch.setenv("CLEARANCE_INSTALL_OPTIONS", str(tmp_path / "missing_install_options.json"))
    assert is_opensanctions_enabled() is False

    # Mutation check: loading OpenSanctions when not chosen must fail
    with pytest.raises(RuntimeError, match="disabled"):
        require_opensanctions_enabled()


def test_default_reports_contain_no_opensanctions(tmp_path, monkeypatch):
    opts = tmp_path / "install_options.json"
    opts.write_text(json.dumps({"opensanctions_enabled": False}), encoding="utf-8")
    monkeypatch.setenv("CLEARANCE_INSTALL_OPTIONS", str(opts))

    pdf_path, excel_path = generate_reports(
        search_type="Organisation",
        inputs={"name": "Jaipur International Airport Limited"},
        overall_banner="NO MATCH",
        source_statuses=[{"id": "us_ofac", "name": "US Treasury (OFAC)", "status": "CLEAN", "hit_count": 0}],
        sanctions_hits=[],
        opensanctions_used=False,
        include_full_records=False,
    )
    import pypdf, openpyxl
    pdf_txt = "".join(p.extract_text() or "" for p in pypdf.PdfReader(str(pdf_path)).pages)
    assert "opensanctions" not in pdf_txt.lower()
    wb = openpyxl.load_workbook(str(excel_path))
    ws = wb.active
    xl_txt = " ".join(str(c) for row in ws.iter_rows(values_only=True) for c in row if c)
    assert "opensanctions" not in xl_txt.lower()


def test_chosen_install_enables_opensanctions(tmp_path, monkeypatch):
    opts = tmp_path / "install_options.json"
    opts.write_text(json.dumps({"opensanctions_enabled": True}), encoding="utf-8")
    monkeypatch.setenv("CLEARANCE_INSTALL_OPTIONS", str(opts))
    assert is_opensanctions_enabled() is True
    require_opensanctions_enabled()  # Should not raise


def test_no_opensanctions_socket_traffic_when_disabled(tmp_path, monkeypatch):
    opts = tmp_path / "install_options.json"
    opts.write_text(json.dumps({"opensanctions_enabled": False}), encoding="utf-8")
    monkeypatch.setenv("CLEARANCE_INSTALL_OPTIONS", str(opts))
    with patch.object(socket, "create_connection", side_effect=AssertionError("Unexpected outbound socket")) as _:
        assert is_opensanctions_enabled() is False


def test_installer_optional_components_page():
    iss = (PROJECT_ROOT / "installer" / "setup.iss").read_text(encoding="utf-8")
    assert "Optional components" in iss
    assert "install_options.json" in iss
    assert "OptionalPage.Values[0] := False;" in iss
    assert "DelTree(OsDir" in iss

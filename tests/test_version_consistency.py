"""Verify single-source-of-truth VERSION consistency across code, installer, docs, and PDF."""
from __future__ import annotations

import re
from pathlib import Path

from pypdf import PdfReader

from modules.common.branding import VERSION_LABEL

ROOT = Path(__file__).resolve().parents[1]


def test_version_consistency_everywhere():
    expected = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert expected.startswith("v")
    bare = expected[1:]
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", expected)
    assert m
    num_dot = f"{m.group(1)}.{m.group(2)}.{m.group(3)}.0"

    assert VERSION_LABEL == expected

    branding_txt = (ROOT / "config" / "branding.yaml").read_text(encoding="utf-8")
    assert expected in branding_txt

    iss_txt = (ROOT / "installer" / "setup.iss").read_text(encoding="utf-8")
    assert f'#define MyAppVersion "{bare}"' in iss_txt

    vi_txt = (ROOT / "installer" / "version_info.txt").read_text(encoding="utf-8")
    assert f"StringStruct('FileVersion', '{num_dot}')" in vi_txt
    assert f"StringStruct('ProductVersion', '{num_dot}')" in vi_txt

    readme_txt = (ROOT / "README.md").read_text(encoding="utf-8")
    assert expected in readme_txt
    assert not re.search(r"v1\.2\.\d+(?:-rc\d+)?", readme_txt.replace(expected, ""))

    tpn_first_line = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8").splitlines()[0]
    assert expected in tpn_first_line

    for doc_name in ("USER_GUIDE.md", "DEPLOY.md", "CODE_SIGNING.md", "SPEC.md"):
        doc_txt = (ROOT / "docs" / doc_name).read_text(encoding="utf-8")
        assert expected in doc_txt, f"{doc_name} missing {expected}"
        assert not re.search(r"v1\.2\.\d+(?:-rc\d+)?", doc_txt.replace(expected, "")), f"{doc_name} has stale version"

    pdf_path = ROOT / "docs" / "USER_GUIDE.pdf"
    assert pdf_path.is_file()
    reader = PdfReader(str(pdf_path))
    assert len(reader.pages) >= 2
    pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert expected in pdf_text

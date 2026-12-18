"""Sync the single-source-of-truth VERSION file across config, installer, and docs."""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _numeric_tuple(tag: str) -> str:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", tag)
    if not m:
        return "1, 0, 0, 0"
    return f"{m.group(1)}, {m.group(2)}, {m.group(3)}, 0"


def _numeric_dot(tag: str) -> str:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", tag)
    if not m:
        return "1.0.0.0"
    return f"{m.group(1)}.{m.group(2)}.{m.group(3)}.0"


def sync_version(version_tag: str) -> None:
    tag = version_tag.strip()
    if not tag.startswith("v"):
        tag = f"v{tag}"
    bare = tag[1:]
    num_tuple = _numeric_tuple(tag)
    num_dot = _numeric_dot(tag)

    (ROOT / "VERSION").write_text(f"{tag}\n", encoding="utf-8")

    # 1. config/branding.yaml
    branding_p = ROOT / "config" / "branding.yaml"
    if branding_p.is_file():
        txt = branding_p.read_text(encoding="utf-8")
        txt = re.sub(r'(version_label:\s*["\']?)[^"\'\r\n]+(["\']?)', rf"\g<1>{tag}\g<2>", txt)
        branding_p.write_text(txt, encoding="utf-8")

    # 2. installer/version_info.txt
    vi_p = ROOT / "installer" / "version_info.txt"
    if vi_p.is_file():
        txt = vi_p.read_text(encoding="utf-8")
        txt = re.sub(r"filevers=\([^)]+\)", f"filevers=({num_tuple})", txt)
        txt = re.sub(r"prodvers=\([^)]+\)", f"prodvers=({num_tuple})", txt)
        txt = re.sub(r"StringStruct\('FileVersion',\s*'[^']+'\)", f"StringStruct('FileVersion', '{num_dot}')", txt)
        txt = re.sub(r"StringStruct\('ProductVersion',\s*'[^']+'\)", f"StringStruct('ProductVersion', '{num_dot}')", txt)
        vi_p.write_text(txt, encoding="utf-8")

    # 3. installer/setup.iss
    iss_p = ROOT / "installer" / "setup.iss"
    if iss_p.is_file():
        txt = iss_p.read_text(encoding="utf-8")
        txt = re.sub(r'(#define\s+MyAppVersion\s+")[^"]+(")', rf"\g<1>{bare}\g<2>", txt)
        iss_p.write_text(txt, encoding="utf-8")

    # 4. README.md
    readme_p = ROOT / "README.md"
    if readme_p.is_file():
        txt = readme_p.read_text(encoding="utf-8")
        txt = re.sub(r"v1\.2\.\d+(?:-rc\d+)?", tag, txt)
        readme_p.write_text(txt, encoding="utf-8")

    # 5. THIRD_PARTY_NOTICES.md header
    tpn_p = ROOT / "THIRD_PARTY_NOTICES.md"
    if tpn_p.is_file():
        txt = tpn_p.read_text(encoding="utf-8")
        txt = re.sub(r"^(#\s+Third-Party Notices\s+—\s+Clearance Check\s+)v[^\r\n]+", rf"\g<1>{tag}", txt, flags=re.MULTILINE)
        tpn_p.write_text(txt, encoding="utf-8")

    # 6. docs/ front pages
    for doc_name in ("USER_GUIDE.md", "DEPLOY.md", "CODE_SIGNING.md", "SPEC.md"):
        dp = ROOT / "docs" / doc_name
        if dp.is_file():
            txt = dp.read_text(encoding="utf-8")
            txt = re.sub(r"v1\.2\.\d+(?:-rc\d+)?", tag, txt)
            dp.write_text(txt, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync VERSION across repo files")
    parser.add_argument("--version", default=None, help="Explicit version tag (defaults to VERSION file)")
    args = parser.parse_args()
    tag = args.version or (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    sync_version(tag)
    print(f"Synced version {tag} across config, installer, and docs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

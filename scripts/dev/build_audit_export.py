"""
Build and round-trip verify audit_export/ Word documents (T14 Section 9).
"""
import hashlib
import os
from pathlib import Path
import sys
from typing import List, Tuple

from docx import Document
from docx.shared import Pt

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
OUT_DIR = PROJECT_ROOT / "audit_export"


def get_git_ref_info() -> Tuple[str, str]:
    head = (PROJECT_ROOT / ".git" / "HEAD").read_text(encoding="utf-8").strip()
    if head.startswith("ref: "):
        ref_path = PROJECT_ROOT / ".git" / head[5:]
        sha = ref_path.read_text(encoding="utf-8").strip() if ref_path.is_file() else "unknown"
    else:
        sha = head
    tag = "v1.2.2-rc1"
    return sha, tag


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build_docx(out_path: Path, title: str, rel_paths: List[str], commit_sha: str, tag: str) -> List[Tuple[str, int, str]]:
    doc = Document()
    doc.add_heading(title, level=1)
    doc.add_paragraph(f"Commit SHA: {commit_sha} | Tag: {tag}")
    doc.add_paragraph("Prepared by: Antigravity (AI assistant), for review by Sounit Karttikay")

    meta_rows: List[Tuple[str, int, str]] = []
    valid_files: List[Tuple[str, Path, List[str], str]] = []
    for rp in rel_paths:
        fp = PROJECT_ROOT / rp
        if not fp.is_file():
            continue
        raw_txt = fp.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        lines = raw_txt.split("\n")
        h = sha256_file(fp)
        meta_rows.append((rp, len(lines), h))
        valid_files.append((rp, fp, lines, h))

    # Summary table at start
    tbl = doc.add_table(rows=1, cols=3)
    tbl.style = "Table Grid"
    hdr = tbl.rows[0].cells
    hdr[0].text = "File Path"
    hdr[1].text = "Lines"
    hdr[2].text = "SHA-256"
    for rp, nlines, h in meta_rows:
        row = tbl.add_row().cells
        row[0].text = rp
        row[1].text = str(nlines)
        row[2].text = h

    # Verbatim code sections
    for rp, fp, lines, h in valid_files:
        doc.add_heading(rp, level=2)
        doc.add_paragraph(f"Commit: {commit_sha} | Tag: {tag} | SHA-256: {h}")
        numbered = [f"{i:04d}: {line.replace(chr(9), '    ')}" for i, line in enumerate(lines, 1)]
        # Chunk paragraphs so python-docx handles large files cleanly
        chunk_size = 200
        for start in range(0, len(numbered), chunk_size):
            p = doc.add_paragraph()
            run = p.add_run("\n".join(numbered[start:start + chunk_size]))
            run.font.name = "Consolas"
            run.font.size = Pt(9)

    doc.save(str(out_path))
    return meta_rows


def verify_docx_roundtrip(docx_path: Path, rel_paths: List[str]) -> List[str]:
    doc = Document(str(docx_path))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    extracted_lines = all_text.split("\n")

    diffs: List[str] = []
    for rp in rel_paths:
        fp = PROJECT_ROOT / rp
        if not fp.is_file():
            continue
        orig_lines = fp.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n").split("\n")
        orig_expanded = [ln.replace("\t", "    ") for ln in orig_lines]

        # Find heading rp in extracted_lines
        try:
            idx = extracted_lines.index(rp)
        except ValueError:
            diffs.append(f"{docx_path.name}: missing heading {rp}")
            continue

        # Collect numbered lines until next heading or EOF
        got_lines = []
        for ln in extracted_lines[idx + 2:]:
            if len(ln) >= 6 and ln[:4].isdigit() and ln[4:6] == ": ":
                got_lines.append(ln[6:])
            elif ln in rel_paths:
                break
        if got_lines != orig_expanded:
            diffs.append(f"{docx_path.name} -> {rp}: line count {len(got_lines)} vs {len(orig_expanded)}")
    return diffs


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    sha, tag = get_git_ref_info()

    groups = {
        "01_TIERING_AND_BANNER.docx": [
            "modules/screening/tiering.py",
            "modules/screening/config.py",
            "modules/common/alias_splitter.py",
            "modules/common/reasons.py",
            "modules/common/identifiers.py",
            "modules/common/transliteration.py",
            "config/tiering_config.json",
            "config/identifier_rules.yaml",
            "config/name_variants.yaml",
            "config/status_markers.yaml",
        ],
        "02_ENGINE_CURRENT.docx": [
            "modules/engine/engine.py",
            "modules/engine/scoring.py",
            "modules/engine/loader.py",
            "modules/engine/name_prep.py",
        ],
        "03_TESTS_MATCHING.docx": [
            "tests/test_tiering.py",
            "tests/test_alias_safety.py",
            "tests/test_phonetic.py",
            "tests/test_phonetic_validation.py",
            "tests/test_identifiers_and_translit.py",
            "tests/test_short_and_non_latin.py",
            "tests/test_threshold_floor.py",
            "tests/test_section7_review_findings.py",
            "tests/test_watchman_client.py",
        ],
        "04_TESTS_GOLDEN_FAILSAFE_MUTATION.docx": [
            "tests/test_golden.py",
            "tests/golden_set.json",
            "tests/test_b9_verification.py",
            "tests/test_self_test.py",
        ],
        "05_TESTS_LOADERS_AND_FIXTURES.docx": [
            "tests/test_uk_source.py",
            "tests/test_source_refresh.py",
            "tests/test_source_updates.py",
            "tests/test_source_updates_advanced.py",
            "tests/test_list_dates.py",
            "tests/fixtures/canary/canary_records.yaml",
            "tests/fixtures/signature.txt",
        ],
    }

    manifest_lines = [
        f"Commit SHA: {sha}",
        f"Tag: {tag}",
        "Prepared by: Antigravity (AI assistant), for review by Sounit Karttikay",
        "",
        "Exported Files:",
    ]
    all_diffs: List[str] = []

    for doc_name, paths in groups.items():
        out_p = OUT_DIR / doc_name
        rows = build_docx(out_p, doc_name.replace(".docx", ""), paths, sha, tag)
        manifest_lines.append(f"\n[{doc_name}]")
        for rp, nlines, h in rows:
            manifest_lines.append(f"  {rp} | lines={nlines} | sha256={h}")
        diffs = verify_docx_roundtrip(out_p, paths)
        all_diffs.extend(diffs)

    manifest_lines.extend([
        "",
        "Deliberately Not Exported (Reason):",
        "  - .env, secrets, API keys (sensitive credentials)",
        "  - logs/, reports/, cache/, lists/, data/raw/ (large runtime/regulatory data and binaries)",
        "  - assets/*.ico, assets/*.png, assets/fonts/*.ttf (binary assets)",
        "",
        f"Round-trip verification diffs: {len(all_diffs)}",
    ])
    (OUT_DIR / "MANIFEST.txt").write_text("\n".join(manifest_lines), encoding="utf-8")
    print(f"Exported {len(groups)} documents to {OUT_DIR}. Round-trip diffs: {len(all_diffs)}")
    if all_diffs:
        for d in all_diffs:
            print("  DIFF:", d)
        sys.exit(1)


if __name__ == "__main__":
    main()

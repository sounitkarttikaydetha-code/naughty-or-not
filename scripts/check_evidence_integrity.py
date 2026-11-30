"""
CI Evidence Integrity Checker (Section 0.2).
Fails if any script under scripts/ that writes into reviews/ or deliverables/
contains:
1. A literal status ("PASS", "Yes", "OK", "100%") assigned unconditionally
   (without a computed condition / ternary / comparison).
2. A literal YYYY-MM-DD date assigned to a source.
"""

import ast
import re
import sys
from pathlib import Path
from typing import List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_LITERALS = {"PASS", "Yes", "OK", "100%"}
DATE_LITERAL_RE = re.compile(r"^202\d-\d{2}-\d{2}$")


def _writes_evidence(text: str) -> bool:
    return ("reviews/" in text or "reviews\\" in text or '"reviews"' in text
            or "deliverables/" in text or "deliverables\\" in text or '"deliverables"' in text)


def check_file(path: Path) -> List[Tuple[int, str]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if not _writes_evidence(text):
        return []
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError:
        return []

    violations: List[Tuple[int, str]] = []
    for node in ast.walk(tree):
        # 1. Unconditional assignment: x = "PASS" / "Yes" / "OK" / "100%" or "2026-10-18"
        if isinstance(node, ast.Assign):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                val = node.value.value.strip()
                if val in FORBIDDEN_LITERALS:
                    violations.append((node.lineno, f"Unconditional literal status {val!r} assigned"))
                elif DATE_LITERAL_RE.match(val):
                    violations.append((node.lineno, f"Literal date {val!r} assigned"))
        # 2. Dict literal with literal status or date value: {"status": "PASS", ...} or {"us_ofac": "2026-10-18"}
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    val = v.value.strip()
                    key_str = k.value if isinstance(k, ast.Constant) else ""
                    if val in FORBIDDEN_LITERALS and str(key_str).lower() in ("status", "result", "stored", "shown_on_screen", "in_pdf", "in_excel", "verified", "handled"):
                        violations.append((v.lineno, f"Literal status {val!r} in dict key {key_str!r}"))
                    elif DATE_LITERAL_RE.match(val):
                        violations.append((v.lineno, f"Literal date {val!r} in dict key {key_str!r}"))
    return violations


def main() -> int:
    scripts_dir = PROJECT_ROOT / "scripts"
    all_violations: List[str] = []
    checked = 0
    for py_file in sorted(scripts_dir.rglob("*.py")):
        if py_file.resolve() == Path(__file__).resolve():
            continue
        checked += 1
        for lineno, msg in check_file(py_file):
            rel = py_file.relative_to(PROJECT_ROOT)
            all_violations.append(f"{rel}:{lineno}: {msg}")

    if all_violations:
        print(f"EVIDENCE INTEGRITY FAILED ({len(all_violations)} violation(s) across {checked} scripts):")
        for v in all_violations:
            print(f"  - {v}")
        return 1

    print(f"EVIDENCE INTEGRITY PASSED: {checked} scripts checked, 0 hardcoded status/date violations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""
Finish Audit Script (Computed from Git Tags vs Working Tree).
Measures before (from v1.1.3 / v1.2.1 git tag) and after (current working tree)
without hardcoded statuses or conclusions.
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _find_git() -> str:
    found = shutil.which("git")
    if found:
        return found
    winget_git = Path(
        r"C:\Users\souni\AppData\Local\Microsoft\WinGet\Packages\Git.MinGit_Microsoft.Winget.Source_8wekyb3d8bbwe\cmd\git.exe"
    )
    if winget_git.is_file():
        return str(winget_git)
    return "git"


def _git_show(git_exe: str, tag: str, rel_path: str) -> str:
    proc = subprocess.run(
        [git_exe, "show", f"{tag}:{rel_path}"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout if proc.returncode == 0 else ""


def _measure_text_metrics(files: Dict[str, str]) -> Dict[str, int]:
    dark_media = 0
    hardcoded_dates = 0
    pickle_refs = 0
    four_eyes_refs = 0
    for _, content in files.items():
        dark_media += len(re.findall(r"prefers-color-scheme:\s*dark", content))
        hardcoded_dates += len(re.findall(r'"2026-10-(?:18|27)"', content))
        pickle_refs += len(re.findall(r"\bpickle\.", content))
        four_eyes_refs += len(re.findall(r"FourEyesReview|Save Four-Eyes", content))
    return {
        "dark_mode_media_queries": dark_media,
        "hardcoded_seed_dates": hardcoded_dates,
        "pickle_calls": pickle_refs,
        "four_eyes_references": four_eyes_refs,
    }


def main() -> int:
    git_exe = _find_git()
    baseline_tag = "v1.2.1"
    tracked_files = [
        "app/app.py",
        "app/static/theme.css",
        "modules/engine/engine.py",
        "modules/common/source_manager.py",
        "modules/ownership/models.py",
        "modules/ownership/ui.py",
        "config/country_regimes.yaml",
    ]

    before_contents = {f: _git_show(git_exe, baseline_tag, f) for f in tracked_files}
    after_contents = {
        f: (PROJECT_ROOT / f).read_text(encoding="utf-8", errors="replace")
        if (PROJECT_ROOT / f).is_file()
        else ""
        for f in tracked_files
    }

    before_metrics = _measure_text_metrics(before_contents)
    after_metrics = _measure_text_metrics(after_contents)

    lines: List[str] = [
        f"# Finish Audit ({baseline_tag} vs Working Tree)",
        "",
        "| Metric | Before (`" + baseline_tag + "`) | After (Working Tree) | Delta |",
        "|---|---|---|---|",
    ]
    for k in before_metrics:
        b = before_metrics[k]
        a = after_metrics[k]
        lines.append(f"| `{k}` | {b} | {a} | {a - b:+d} |")

    out_md = PROJECT_ROOT / "reviews" / "finish_audit.md"
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_json = PROJECT_ROOT / "reviews" / "finish_audit.json"
    out_json.write_text(json.dumps({"baseline_tag": baseline_tag, "before": before_metrics, "after": after_metrics}, indent=2), encoding="utf-8")
    print(f"Finish audit computed ({baseline_tag} -> working tree): {after_metrics}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

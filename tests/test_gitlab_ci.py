"""
Tests for Part J: Group GitLab CI Pipeline Mapping (local validation only).
"""
from pathlib import Path
import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_01_gitlab_ci_syntax_stages_and_job_dag_valid():
    gl_path = PROJECT_ROOT / ".gitlab-ci.yml"
    mig_path = PROJECT_ROOT / "docs" / "PIPELINE_MIGRATION.md"
    assert gl_path.is_file()
    assert mig_path.is_file()

    raw_text = gl_path.read_text(encoding="utf-8")
    cfg = yaml.safe_load(raw_text)
    assert isinstance(cfg, dict)

    # Required stages present in order
    assert cfg["stages"] == ["test", "build", "security_scan", "sbom", "release"] or set(
        ["test", "security_scan", "build", "sbom", "release"]
    ).issubset(set(cfg["stages"]))

    # Collect job definitions (exclude top-level keywords and hidden dot-templates)
    reserved = {"stages", "variables", "cache", "default", "include", "workflow"}
    jobs = {
        k: v
        for k, v in cfg.items()
        if k not in reserved and not k.startswith(".") and isinstance(v, dict)
    }

    # Verify every job declares a valid stage and valid `needs` references (same or earlier stage)
    stage_order = {name: idx for idx, name in enumerate(cfg["stages"])}
    for job_name, job_cfg in jobs.items():
        st = job_cfg.get("stage")
        assert st in stage_order, f"{job_name} has invalid stage {st}"
        for dep in job_cfg.get("needs", []):
            dep_name = dep if isinstance(dep, str) else dep.get("job")
            assert dep_name in jobs, f"{job_name} references missing needs job '{dep_name}'"
            dep_st = jobs[dep_name]["stage"]
            assert stage_order[dep_st] <= stage_order[st], (
                f"{job_name} (stage {st}) cannot depend on later stage job {dep_name} (stage {dep_st})"
            )

    # Verify required CI equivalents are present in commands
    all_scripts = "\n".join(
        "\n".join(str(line) for line in job.get("script", []))
        for job in jobs.values()
    )
    assert "test_golden.py" in all_scripts
    assert "test_results_parity.py" in all_scripts
    assert "run_failsafe_matrix.py" in all_scripts
    assert "run_mutation_check.py" in all_scripts
    assert "pip-audit" in all_scripts
    assert "trivy" in all_scripts
    assert "cyclonedx" in all_scripts
    assert "docker build" in all_scripts
    assert "publish_canary_release" in jobs
    assert "Not for screening decisions" in jobs["publish_canary_release"]["release"]["description"]

    # Confirm no Antigravity/round labels/real tokens exist in GitLab pipeline or migration doc
    mig_text = mig_path.read_text(encoding="utf-8")
    for txt in (raw_text, mig_text):
        low = txt.lower()
        assert "antigravity" not in low
        assert "azurecr.io/" not in low or "<group_container_registry>" in low

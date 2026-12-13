"""Generate docs/api/openapi.yaml directly from the FastAPI application."""
from pathlib import Path
import yaml

from canary.interfaces.api.app import app

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
OUT_PATH = PROJECT_ROOT / "docs" / "api" / "openapi.yaml"


def export_openapi_yaml(target_path: Path = OUT_PATH) -> Path:
    spec = app.openapi()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(
        yaml.safe_dump(spec, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return target_path


if __name__ == "__main__":
    p = export_openapi_yaml()
    print(f"Exported OpenAPI spec to {p}")

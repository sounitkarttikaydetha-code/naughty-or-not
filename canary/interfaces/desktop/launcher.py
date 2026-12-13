"""Desktop launcher entry point for Clearance Check Canary."""
import os
import sys
import uvicorn

from canary.interfaces.desktop.import_stable import get_canary_data_dir


def main() -> None:
    data_dir = get_canary_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("CANARY_DATA_DIR", str(data_dir))
    os.environ.setdefault("CLEARANCE_CHECK_DATA_DIR", str(data_dir))
    uvicorn.run("canary.interfaces.api.app:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    sys.exit(main())

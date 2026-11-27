"""Download a catalog model through the original installer entry point."""

from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness.config import MODELS
from harness.runtime import download_model


def main():
    for key, details in MODELS.items():
        print(f"{key:10} {details[0]}")
    key = (sys.argv[1] if len(sys.argv) > 1 else input("Model ID: ")).strip()
    try:
        print(f"Saved to {download_model(key)}")
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

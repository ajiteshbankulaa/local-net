from pathlib import Path
from uuid import uuid4
import json
import time


def atomic_text(path: Path, text):
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        for delay in (0.005, 0.012, 0.025, 0.05, 0.10):
            try:
                temporary.replace(path)
                return
            except PermissionError:
                # Windows readers can briefly block replacement of an open file.
                time.sleep(delay)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2))


def read_json(path: Path):
    for delay in (0.005, 0.012, 0.025, 0.05):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:
            time.sleep(delay)
    return json.loads(path.read_text(encoding="utf-8"))

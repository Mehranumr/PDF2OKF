"""Write schemas/pdf2okf-data.schema.json from the Pydantic models. ``--check`` only compares."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from pdf2okf.validation.schema import build_schema  # noqa: E402

TARGET = ROOT / "schemas" / "pdf2okf-data.schema.json"


def main() -> int:
    text = json.dumps(build_schema(), indent=2, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        if not TARGET.exists() or TARGET.read_text(encoding="utf-8") != text:
            print("schemas/pdf2okf-data.schema.json is out of date: run python scripts/generate_schema.py")
            return 1
        return 0
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

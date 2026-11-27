#!/usr/bin/env python3
"""Выгружает OpenAPI-спецификации в docs/openapi/*.json (по одной на сервис + объединённая от gateway).

Поднимает систему в памяти (как в тестах) и забирает /openapi.json у каждого сервиса:
    python scripts/export_openapi.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.harness import SERVICE_NAMES, Stack  # noqa: E402


def main() -> None:
    out = ROOT / "docs" / "openapi"
    out.mkdir(parents=True, exist_ok=True)
    with Stack("memory") as st:
        targets = {"gateway": st.urls["gateway"], **{n: st.urls[n] for n in SERVICE_NAMES}}
        for name, url in targets.items():
            spec = st.http.get(url + "/openapi.json", timeout=10).json()
            fname = "gateway-merged.json" if name == "gateway" else f"{name}.json"
            (out / fname).write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"{fname:28s} {len(spec['paths']):3d} путей")


if __name__ == "__main__":
    main()

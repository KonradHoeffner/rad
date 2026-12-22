from __future__ import annotations

import json
from pathlib import Path

import yaml


def write_bikes(root: Path, config: dict) -> None:
    (root / "bikes.yaml").write_text(
        yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def standard_bikes() -> dict:
    return {
        "bikes": {
            "city": {
                "name": "City bike",
                "type": "city",
                "aliases": ["City bike", "Stadtrad"],
            },
            "road": {
                "name": "Road bike",
                "type": "road",
                "aliases": ["Road bike"],
            },
        },
        "default_bike": "road",
        "rules": [
            {
                "id": "short-timeline",
                "bike": "city",
                "when": {"source": "timeline", "max_distance_km": 6},
            }
        ],
    }


def make_repo(root: Path, bikes: dict | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    write_bikes(root, bikes if bikes is not None else standard_bikes())
    return root


def write_json(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path

"""Discovery and validation for modular YAML scenario packs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

DEFAULT_SCENARIOS_DIR = Path(__file__).resolve().parent / "scenarios"


def discover_scenario_files(scenarios_dir: Path | None = None) -> list[Path]:
    """Return all *.yaml / *.yml scenario pack files in deterministic sorted order."""
    directory = scenarios_dir or DEFAULT_SCENARIOS_DIR
    if not directory.is_dir():
        msg = f"Scenarios directory not found: {directory}"
        raise FileNotFoundError(msg)
    files = sorted(p for p in directory.iterdir() if p.is_file() and p.suffix in {".yaml", ".yml"})
    return files


def load_scenario_packs(scenarios_dir: Path | None = None) -> list[dict[str, Any]]:
    """Load every YAML pack from scenarios_dir so new packs register automatically."""
    packs: list[dict[str, Any]] = []
    for path in discover_scenario_files(scenarios_dir):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            msg = f"Scenario pack must be a YAML mapping: {path}"
            raise ValueError(msg)
        raw.setdefault("pack_name", path.stem)
        raw["_source_file"] = path.name
        packs.append(raw)
    return packs

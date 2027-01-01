"""Numeric thresholds of the engine rules, shipped as package data (`thresholds.json`)."""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any


@lru_cache(maxsize=1)
def _raw() -> dict[str, dict[str, Any]]:
    return json.loads(resources.files(__package__).joinpath("thresholds.json").read_text(encoding="utf-8"))


def thresholds(section: str) -> dict[str, Any]:
    return dict(_raw().get(section, {}))

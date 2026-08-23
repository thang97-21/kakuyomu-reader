"""config.yaml is the deploy-time default; a live override lives in DynamoDB
and is merged on top per-request, never written back to disk. See
PLAN.md's 'Model configuration and per-series manifest' section for why."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_default_config() -> dict[str, Any]:
    with (ROOT / "config.yaml").open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


DEFAULT_CONFIG: dict[str, Any] = load_default_config()


def deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """overlay wins field-by-field; a None in overlay leaves base's value alone
    (used so a partial PATCH body only touches the keys it actually sets)."""
    result = copy.deepcopy(base)
    for key, value in overlay.items():
        if value is None:
            continue
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def effective_config(stored_override: dict[str, Any] | None) -> dict[str, Any]:
    return deep_merge(DEFAULT_CONFIG, stored_override or {})

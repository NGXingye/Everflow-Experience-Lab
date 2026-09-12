"""Validate the declared stage graph; content compilation belongs to task_run."""
from __future__ import annotations

import re
from pathlib import Path

from contract_schema import read_json


def load_pipeline(root: Path, schema: dict) -> dict:
    """Read the stage catalog through the schema's sole path definition."""
    return read_json(root / schema["pipeline"]["path"])


def pipeline_errors(pipeline: dict, schema: dict, registry: dict) -> list[str]:
    """Return stage-definition errors without side effects or fallback stages."""
    spec = schema["pipeline"]
    if set(pipeline) != set(spec["required"]) or pipeline.get("schema") != spec["schema_value"]:
        return ["pipeline: unknown keys or version"]
    stages = pipeline.get("stages")
    if not isinstance(stages, list) or not 1 <= len(stages) <= schema["limits"]["pipeline_stages"]:
        return ["pipeline: stage count/shape"]
    assets = {item["path"]: item for item in registry["managed_assets"]}
    families = {item["id"]: item for item in registry["families"]}
    errors, seen = [], set()
    for row in stages:
        if not isinstance(row, dict) or set(row) != set(spec["stage_required"]) or any(not isinstance(value, str) or not value for value in row.values()):
            errors.append("pipeline: stage fields must be declared nonempty strings")
            continue
        if not re.fullmatch(schema["naming"]["slug_pattern"], row["id"]) or row["id"] in seen or row["id"] == spec["control_stage"]:
            errors.append("pipeline: invalid or duplicate stage identity")
        seen.add(row["id"])
        if assets.get(row["contract"], {}).get("type") != "stage" or row["content_type"] not in schema["types"]:
            errors.append("pipeline: unregistered contract/type")
        for key in ("entry_family", "write_family"):
            if row[key] not in families:
                errors.append(f"pipeline: unknown {key}")
        if row["write_family"] in families and families[row["write_family"]]["type"] != row["content_type"]:
            errors.append("pipeline: write family/type mismatch")
    for row in stages:
        if isinstance(row, dict) and isinstance(row.get("next"), str) and row["next"] not in seen | {spec["none_token"]}:
            errors.append("pipeline: next stage is not registered")
    return errors

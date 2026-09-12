"""Compatibility task gate: prepare, gate and apply one authorized task write."""
from __future__ import annotations

import json
import re
from pathlib import Path

from contract_schema import header_pattern, read_json
from durable import atomic_json, digest, locked, snapshot
from hygiene import filled_unit, markdown_errors


def record_path(root: Path, schema: dict, current: dict) -> Path:
    """Use a deterministic stage/unit record so repeated prepare cannot reset attempts."""
    unit = current.get("unit_id")
    if not isinstance(unit, str) or not re.fullmatch(schema["naming"]["slug_pattern"], unit) or unit == schema["pipeline"]["none_token"]:
        raise ValueError("missing_unit_id")
    stage = current.get("stage")
    if not isinstance(stage, str) or not re.fullmatch(schema["naming"]["slug_pattern"], stage):
        raise ValueError("invalid stage")
    return root / schema["run"]["path_pattern"].replace("{stage}", stage).replace("{unit_id}", unit)


def compile_pack(root: Path, registry: dict, schema: dict, assets: dict, current: dict, pipeline: dict) -> dict:
    """Compile approved input text and slot boundaries; never include control manuals."""
    base = {"result": "NEEDS_INPUT", "code": "not_production_stage", "apply": False, "write_set": [], "read_pack": []}
    if current["stage"] == schema["pipeline"]["control_stage"]:
        return base
    stage = next((row for row in pipeline["stages"] if row["id"] == current["stage"]), None)
    if stage is None or current["blocker"] is not None or current["status"] != "in_progress":
        return dict(base, result="BLOCKED", code="stage_not_authorized")
    unit = current["unit_id"]
    if unit == schema["pipeline"]["none_token"]:
        return dict(base, code="missing_unit_id")
    if not re.fullmatch(schema["naming"]["slug_pattern"], unit):
        return dict(base, result="BLOCKED", code="invalid_unit_id")
    families = {row["id"]: row for row in registry["families"]}
    entry = families[stage["entry_family"]]
    output = families[stage["write_family"]]
    design_path = entry["path_pattern"].replace("{slug}", unit).replace("{unit_id}", unit)
    write_path = output["path_pattern"].replace("{unit_id}", unit)
    design, slot = assets.get(design_path), assets.get(write_path)
    if not design or design["authority"] != "formal" or design["lifecycle"] != "accepted" or design["type"] != entry["type"] or not (root / design_path).is_file():
        return dict(base, code="input_missing_or_unapproved")
    if not slot or slot["type"] != stage["content_type"] or slot["authority"] != "provisional" or not (root / write_path).is_file():
        return dict(base, code="slot_missing_or_wrong_identity")
    source = (root / design_path).read_text(encoding="utf-8")
    target = (root / write_path).read_text(encoding="utf-8")
    if design["type"] == "unit":
        try:
            filled_unit(schema, source)
        except ValueError as exc:
            return dict(base, result="BLOCKED", code=str(exc))
    errors = markdown_errors(design_path, source, design, schema, root) + markdown_errors(write_path, target, slot, schema, root)
    if errors:
        return dict(base, result="BLOCKED", code="input_structure", errors=errors)
    source_body = source[header_pattern(schema).match(source).end():]
    headings = schema["types"][stage["content_type"]]["headings"]["required_h2"]
    target_body = target[header_pattern(schema).match(target).end():]
    sections = re.split(r"^## (.+)\n", target_body, flags=re.M)
    slot_values = dict(zip(sections[1::2], sections[2::2]))
    pack = {"result": "PACK_READY", "code": "pack_ready", "apply": False, "role": stage["role"], "write_set": [write_path], "read_pack": [{"source": design_path, "content": source_body}], "slots": [{"heading": heading, "content": slot_values.get(heading, "")} for heading in headings], "boundary": "只填指定文件的必需节正文；不改版头、标题、控制字段或包外文件。缺输入退回；不补设定。"}
    if len(pack["read_pack"]) + len(pack["write_set"]) > schema["run"]["pack_files"] or len(json.dumps(pack, ensure_ascii=False)) > schema["run"]["pack_chars"]:
        return dict(base, result="BLOCKED", code="pack_limit_split_or_return")
    return pack


def load_record(path: Path, schema: dict) -> dict:
    """Validate the exact small runtime record shape and state domains."""
    if path.stat().st_size > schema["run"]["max_bytes"]:
        raise ValueError("run record size cap")
    record = read_json(path)
    if set(record) != set(schema["run"]["required"]) or record["schema"] != schema["run"]["schema_value"] or record["status"] not in schema["run"]["statuses"] or type(record["attempts"]) is not int or not 0 <= record["attempts"] <= schema["limits"]["repair_limit_max"]:
        raise ValueError("run record shape/status/attempts")
    if not isinstance(record["baseline"], dict) or len(record["baseline"]) > schema["run"]["max_tracked_files"] or any(not isinstance(key, str) or not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value) for key, value in record["baseline"].items()):
        raise ValueError("run baseline invalid")
    return record


def prepare(root: Path, registry: dict, schema: dict, assets: dict, current: dict, pipeline: dict) -> dict:
    """Persist one immutable run identity, reusing existing attempts without reset."""
    pack = compile_pack(root, registry, schema, assets, current, pipeline)
    if pack["result"] != "PACK_READY":
        return pack
    path = record_path(root, schema, current)
    write_path = pack["write_set"][0]
    with locked(root, schema):
        if path.exists():
            record = load_record(path, schema)
            if record["status"] in {"stopped", "applied"} or snapshot(root, schema, write_path) != record["baseline"]:
                raise ValueError("existing run stopped, complete or stale; cannot reset")
            return {"result": "PACK_READY", "pack_id": record["pack_id"], "attempts": record["attempts"]}
        if len(list(path.parent.glob("*.json"))) >= schema["run"]["max_records"]:
            raise ValueError("run record count cap; archive via explicit maintenance")
        text = (root / write_path).read_text(encoding="utf-8")
        header = header_pattern(schema).match(text).group(0)
        baseline = snapshot(root, schema, write_path)
        pack_id = digest(json.dumps([current["stage"], current["unit_id"], baseline, text], sort_keys=True).encode())
        record = dict(schema=schema["run"]["schema_value"], pack_id=pack_id, stage=current["stage"], unit_id=current["unit_id"], write_path=write_path, header=header, baseline=baseline, initial_hash=digest(text.encode()), candidate_hash=None, attempts=0, status="prepared")
        if len(json.dumps(record, ensure_ascii=False).encode()) > schema["run"]["max_bytes"]:
            raise ValueError("run record size cap")
        atomic_json(path, record)
        return {"result": "PACK_READY", "pack_id": pack_id, "attempts": 0}


def gate(root: Path, schema: dict, assets: dict, current: dict, record: dict) -> list[str]:
    """Check exact run identity, unchanged inputs, immutable header and filled content slots."""
    if record["stage"] != current["stage"] or record["unit_id"] != current["unit_id"] or current["status"] != "in_progress" or current["blocker"] is not None:
        return ["run/current identity or authorization changed"]
    name = record["write_path"]
    if name not in assets or snapshot(root, schema, name) != record["baseline"]:
        return ["input, control or outside-write-set file changed"]
    text = (root / name).read_text(encoding="utf-8")
    if not text.startswith(record["header"]):
        return ["immutable header changed"]
    errors = markdown_errors(name, text, assets[name], schema, root)
    headings = schema["types"][assets[name]["type"]]["headings"]["required_h2"]
    body = text[len(record["header"]):]
    parts = re.split(r"^## (.+)\n", body, flags=re.M)
    if parts[0].strip() or parts[1::2] != headings:
        errors.append("only declared content slots may be filled")
    for content in parts[2::2]:
        if not content.strip() or "〔填写" in content:
            errors.append("unfilled slot")
    if digest(text.encode()) == record["initial_hash"]:
        errors.append("unchanged skeleton")
    return errors


def act(root: Path, schema: dict, assets: dict, current: dict, action: str, pack_id: str | None) -> dict:
    """Check, submit or finish the exact run; only explicit submit mutates retry count."""
    path = record_path(root, schema, current)
    if action == "check":
        record = load_record(path, schema)
        errors = gate(root, schema, assets, current, record)
        return {"result": "GATE_REJECT" if errors or record["status"] == "stopped" else "GATE_PASS", "errors": errors, "literary_acceptance": False}
    with locked(root, schema):
        record = load_record(path, schema)
        if not pack_id or pack_id != record["pack_id"]:
            raise ValueError("explicit exact pack_id required")
        errors = gate(root, schema, assets, current, record)
        candidate_hash = digest((root / record["write_path"]).read_text(encoding="utf-8").encode())
        if action == "apply":
            if errors or record["status"] not in {"submitted", "applied"} or candidate_hash != record["candidate_hash"]:
                raise ValueError("apply refused: stale or unsubmitted candidate")
            if record["status"] != "applied":
                record["status"] = "applied"
                atomic_json(path, record)
            return {"result": "APPLIED", "terminal": "awaiting_user_review", "current_write": False, "literary_acceptance": False}
        if record["status"] in {"stopped", "applied"}:
            raise ValueError("run terminal; no restart or resubmission")
        if not errors and record["status"] == "submitted" and record["candidate_hash"] == candidate_hash:
            return {"result": "SUBMITTED", "attempts": record["attempts"], "idempotent": True}
        if record["status"] == "submitted":
            raise ValueError("submitted candidate changed; return to owner")
        record["attempts"] += 1
        if errors:
            fatal = any(error in {"run/current identity or authorization changed", "input, control or outside-write-set file changed", "immutable header changed"} for error in errors)
            record["status"] = "stopped" if record["attempts"] >= schema["limits"]["repair_limit_max"] or fatal else "prepared"
        else:
            record["status"] = "submitted"
            record["candidate_hash"] = candidate_hash
        atomic_json(path, record)
        return {"result": "GATE_REJECT" if errors else "SUBMITTED", "errors": errors, "attempts": record["attempts"], "status": record["status"]}

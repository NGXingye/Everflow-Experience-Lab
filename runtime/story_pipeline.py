"""Bounded, unit-sized story-production records and read packages.

This module deliberately does not write prose, promote chapters, change current, or
interpret a reviewer's prose.  It only binds explicit, small JSON decisions to the
exact files that a caller has already placed in the catalogue.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

try:  # Supports both ``python runtime/...`` and package test discovery.
    from .durable import atomic_json, locked
    from .contract_schema import read_json
    from .hygiene import filled_slots, header_pattern, markdown_errors
except ImportError:  # pragma: no cover - direct CLI-style execution
    from durable import atomic_json, locked
    from contract_schema import read_json
    from hygiene import filled_slots, header_pattern, markdown_errors


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _story(schema: dict) -> dict:
    value = schema.get("story")
    if not isinstance(value, dict):
        raise ValueError("story_schema_missing")
    return value


def _setting(spec: dict, key: str) -> Any:
    """Read an explicit schema business setting; runtime code supplies no policy default."""
    if key not in spec:
        raise ValueError(f"story_schema_missing:{key}")
    return spec[key]


def _relative(root: Path, name: str) -> Path:
    """Resolve one catalogue-relative file and reject traversal and links outside root."""
    if not isinstance(name, str) or not name or Path(name).is_absolute() or "\\" in name or ":" in name or ".." in Path(name).parts:
        raise ValueError("unsafe_path")
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("unsafe_path")
    return path


def _read(root: Path, name: str) -> tuple[str, str]:
    path = _relative(root, name)
    if not path.is_file():
        raise ValueError(f"missing_file:{name}")
    raw = path.read_bytes()
    return raw.decode("utf-8"), _hash(raw)


def _identity(registry: dict, identity_id: str, role: str) -> None:
    """Require an explicit catalogued identity and its permitted role."""
    if not isinstance(registry, dict) or "identities" not in registry or "instances" not in registry or "assets" not in registry:
        raise ValueError("registry_or_actors_missing")
    rows = registry["identities"]
    if isinstance(rows, dict):
        item = rows.get(identity_id)
        roles = item.get("roles", []) if isinstance(item, dict) else []
    else:
        item = next((row for row in rows if isinstance(row, dict) and row.get("id") == identity_id), None)
        roles = item.get("roles", []) if item else []
    if not isinstance(identity_id, str) or not item or role not in roles:
        raise ValueError(f"identity_not_authorized:{role}")


def _approved_reference(registry: dict, name: str) -> None:
    """When the caller supplied asset identities, require formal accepted design inputs."""
    if not isinstance(registry, dict) or "assets" not in registry:
        raise ValueError("approved_assets_missing")
    assets = registry["assets"]
    row = assets.get(name) if isinstance(assets, dict) else next((x for x in assets if isinstance(x, dict) and x.get("path") == name), None)
    if not isinstance(row, dict) or row.get("authority") != "formal" or row.get("lifecycle") != "accepted":
        raise ValueError("reference_not_formal_accepted")


def _plan_path(root: Path, spec: dict, unit_id: str) -> Path:
    pattern = _setting(spec, "plan_path")
    return _relative(root, pattern.replace("{unit_id}", unit_id))


def _checkpoint_path(root: Path, schema: dict, unit_id: str, batch_index: int) -> Path:
    """Place batch checkpoints with other process records, not beside catalogued plans."""
    name = schema["execution"]["checkpoint_path"].replace("{unit_id}", unit_id).replace("{batch_index}", str(batch_index))
    path = _relative(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _load_plan(root: Path, schema: dict, unit_id: str, registry: dict) -> dict:
    path = _plan_path(root, _story(schema), unit_id)
    if not path.is_file():
        raise ValueError("plan_missing")
    if path.stat().st_size > _setting(_story(schema), "process_max_bytes"):
        raise ValueError("plan_too_large")
    try:
        plan = read_json(path)
    except ValueError:
        raise
    _validate_plan(root, schema, registry, plan)
    return plan


def _validate_plan(root: Path, schema: dict, registry: dict, plan: dict) -> None:
    spec = _story(schema)
    required = set(_setting(spec, "plan_required"))
    if not isinstance(plan, dict) or set(plan) != required or plan.get("schema") != _setting(spec, "plan_schema"):
        raise ValueError("plan_shape")
    unit = plan.get("unit_id")
    if not isinstance(unit, str) or not re.fullmatch(schema["naming"]["slug_pattern"], unit):
        raise ValueError("unit_id_invalid")
    order, paths, batches = plan["chapter_order"], plan["chapter_paths"], plan["batch_groups"]
    max_chapters = _setting(spec, "unit_max_chapters")
    if not isinstance(order, list) or not 1 <= len(order) <= max_chapters or any(not isinstance(x, str) or not re.fullmatch(schema["naming"]["slug_pattern"], x) for x in order) or len(order) != len(set(order)):
        raise ValueError("chapter_order_invalid")
    if not isinstance(paths, dict) or set(paths) != set(order) or any(not isinstance(x, str) for x in paths.values()) or len(set(paths.values())) != len(paths):
        raise ValueError("chapter_paths_invalid")
    allowed_roots = tuple(_setting(spec, "chapter_roots"))
    family = next((row for row in registry.get("families", []) if row.get("id") == "work.unit.candidate"), None)
    if not isinstance(family, dict) or not isinstance(family.get("path_pattern"), str):
        raise ValueError("candidate_family_missing")
    for chapter in order:
        name = paths[chapter]
        expected = family["path_pattern"].replace("{unit_id}", unit).replace("{chapter_id}", chapter).replace("{chapter}", chapter)
        if not isinstance(name, str) or not name.endswith(".md") or not name.startswith(allowed_roots) or name != expected:
            raise ValueError("chapter_path_not_allowed")
        _relative(root, name)
    if not isinstance(batches, list) or not batches:
        raise ValueError("batch_groups_missing")
    flattened: list[str] = []
    for group in batches:
        if not isinstance(group, list) or not 1 <= len(group) <= _setting(spec, "batch_max_chapters") or any(not isinstance(x, str) for x in group):
            raise ValueError("batch_size_invalid")
        flattened.extend(group)
    if flattened != order:
        raise ValueError("batch_order_or_coverage_invalid")
    if not isinstance(plan["continuity_read_set"], list) or len(plan["continuity_read_set"]) > _setting(spec, "continuity_max_files"):
        raise ValueError("continuity_read_set_invalid")
    for name in [plan["volume_ref"], plan["unit_design_ref"], *plan["continuity_read_set"]]:
        if not isinstance(name, str):
            raise ValueError("reference_invalid")
        _read(root, name)
    _approved_reference(registry, plan["volume_ref"])
    _approved_reference(registry, plan["unit_design_ref"])
    for name in plan["continuity_read_set"]:
        _approved_reference(registry, name)
    sources = [plan["volume_ref"], plan["unit_design_ref"], *plan["continuity_read_set"]]
    hashes = plan.get("source_hashes")
    if not isinstance(hashes, dict) or set(hashes) != set(sources) or any(hashes[name] != _read(root, name)[1] for name in sources):
        raise ValueError("source_hashes_stale_or_incomplete")
    filled_slots(schema, "volume", _read(root, plan["volume_ref"])[0])
    filled_slots(schema, "unit", _read(root, plan["unit_design_ref"])[0])
    if len(json.dumps(plan, ensure_ascii=False).encode()) > spec["process_max_bytes"]:
        raise ValueError("plan_too_large")
    _identity(registry, plan["writer_id"], "writer")
    _identity(registry, plan["reviewer_id"], "reviewer")
    if not isinstance(plan["writer_id"], str) or not isinstance(plan["reviewer_id"], str) or plan["writer_id"] == plan["reviewer_id"]:
        raise ValueError("writer_reviewer_separation")


def create_unit_plan(root: Path, registry: dict, schema: dict, plan: dict) -> dict:
    """Validate and atomically create one immutable unit plan JSON; no story text is made."""
    _validate_plan(root, schema, registry, plan)
    path = _plan_path(root, _story(schema), plan["unit_id"])
    with locked(root, schema):
        if path.exists():
            raise ValueError("plan_exists_no_overwrite")
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(path, plan)
    return {"result": "PLAN_READY", "plan_path": path.relative_to(root).as_posix()}


def _chapter(root: Path, registry: dict, schema: dict, name: str, filled: bool) -> tuple[str, str, str]:
    text, digest = _read(root, name)
    item = registry["assets"].get(name)
    if not item or item.get("type") != "candidate" or item.get("authority") != "provisional":
        raise ValueError("candidate_identity")
    errors = markdown_errors(name, text.replace("\r\n", "\n"), item, schema, root)
    match = header_pattern(schema).match(text.replace("\r\n", "\n"))
    body = text.replace("\r\n", "\n")[match.end():] if match else ""
    if errors or (filled and (not body.strip() or "〔填写" in body)):
        raise ValueError("candidate_structure_or_empty:" + ";".join(errors))
    return text, digest, body


def _checkpoint(root: Path, registry: dict, schema: dict, plan: dict, batch_index: int, complete: bool) -> dict:
    path = _checkpoint_path(root, schema, plan["unit_id"], batch_index)
    if not path.exists():
        if complete:
            raise ValueError("unit_incomplete_no_review:checkpoint_missing")
        return {}
    if path.stat().st_size > schema["story"]["process_max_bytes"]:
        raise ValueError("checkpoint_too_large")
    saved = read_json(path)
    if set(saved) != set(schema["execution"]["checkpoint_required"]) or saved["schema"] != schema["execution"]["checkpoint_schema"] or saved["unit_id"] != plan["unit_id"] or saved["batch_index"] != batch_index or not isinstance(saved["completed"], dict):
        raise ValueError("checkpoint_invalid")
    completed = saved["completed"]
    group = plan["batch_groups"][batch_index]
    if set(completed) != set(group[:len(completed)]) or (complete and len(completed) != len(group)):
        raise ValueError("unit_incomplete_no_review:checkpoint_not_consecutive")
    for chapter, digest in completed.items():
        if _chapter(root, registry, schema, plan["chapter_paths"][chapter], True)[1] != digest:
            raise ValueError("completed_chapter_rewrite_refused")
    return completed


def _entry_context(root: Path, registry: dict, schema: dict, plan: dict) -> list[dict]:
    if plan["predecessor_unit_id"] is None:
        return []
    previous = plan["predecessor_unit_id"]
    spec = schema["publication"]
    marker = read_json(_relative(root, spec["commit_marker_path_pattern"].replace("{unit_id}", previous)))
    catalog = read_json(_relative(root, spec["catalog_path"]))
    entry = max((row for row in catalog["entries"] if row["chapter_id"] in marker["chapter_hashes"]), key=lambda row: row["order"])
    text, digest = _read(root, entry["path"])
    return [{"chapter_id": entry["chapter_id"], "hash": digest, "tail": text[-schema["story"]["tail_chars"]:]}]


def compile_writer_batch(root: Path, registry: dict, schema: dict, unit_id: str, batch_index: int, *, trial: bool = False) -> dict:
    """Compile a bounded consecutive batch, with hashes locking its already-completed prefix."""
    plan = _load_plan(root, schema, unit_id, registry)
    _validate_plan(root, schema, registry, plan)
    if type(batch_index) is not int or not 0 <= batch_index < len(plan["batch_groups"]):
        raise ValueError("batch_index_invalid")
    chapters = plan["batch_groups"][batch_index]
    position = sum(len(x) for x in plan["batch_groups"][:batch_index])
    prefix: list[dict] = []
    for prior_index in range(batch_index):
        _checkpoint(root, registry, schema, plan, prior_index, True)
    for chapter in plan["chapter_order"][:position]:
        text, digest = _read(root, plan["chapter_paths"][chapter])
        if not text.strip():
            raise ValueError("completed_prefix_missing")
        prefix.append({"chapter_id": chapter, "hash": digest, "tail": text[-_setting(_story(schema), "tail_chars"): ]})
    continuity = []
    for name in plan["continuity_read_set"]:
        text, digest = _read(root, name)
        continuity.append({"path": name, "hash": digest, "content": text})
    volume, volume_hash = _read(root, plan["volume_ref"])
    design, design_hash = _read(root, plan["unit_design_ref"])
    completed = [] if trial else _checkpoint(root, registry, schema, plan, batch_index, False)
    for chapter in chapters[:len(completed)]:
        text, digest = _read(root, plan["chapter_paths"][chapter])
        prefix.append({"chapter_id": chapter, "hash": digest, "tail": text[-schema["story"]["tail_chars"]:]})
    beats = []
    for chapter in chapters:
        if chapter in completed:
            continue
        name = plan["chapter_paths"][chapter]
        existing, existing_hash, body = _chapter(root, registry, schema, name, False)
        if trial:
            beats.append({"chapter_id": chapter, "title": existing.splitlines()[0].removeprefix("# ")})
            continue
        if body.strip():
            raise ValueError("batch_chapter_already_completed:checkpoint_required")
        beats.append({"chapter_id": chapter, "path": name, "existing_hash": existing_hash, "immutable_prefix": existing})
    pack = {"result": "PACK_READY", "role": "writer", "unit_id": unit_id, "batch_index": batch_index,
            "writer_id": plan["writer_id"], "unit_outline": {"path": plan["unit_design_ref"], "hash": design_hash, "content": design},
            "style_standard": schema["story"]["style_standard"],
            "volume_route": {"path": plan["volume_ref"], "hash": volume_hash, "content": volume},
            "chapters": beats, "completed_prefix": prefix, "batch_completed": completed, "continuity": continuity, "entry_context": _entry_context(root, registry, schema, plan),
            "boundary": "Complete every listed chapter consecutively in this batch. Checkpoints record progress only; do not request per-chapter approval."}
    if trial:
        pack.update(role="trial_writer", write_set=[], boundary="仅在答复中交付本批试写。依次按章名写作，只消费本包，候选文件与检查点由生产流程管理。")
    if len(json.dumps(pack, ensure_ascii=False)) > _setting(_story(schema), "writer_pack_chars"):
        raise ValueError("pack_budget_exceeded")
    return pack


def checkpoint_batch(root: Path, registry: dict, schema: dict, unit_id: str, batch_index: int, completed_ids: list[str]) -> dict:
    """Persist progress hashes without granting permission to replace any completed chapter."""
    plan = _load_plan(root, schema, unit_id, registry)
    if type(batch_index) is not int or not 0 <= batch_index < len(plan["batch_groups"]):
        raise ValueError("batch_index_invalid")
    expected = plan["batch_groups"][batch_index]
    if completed_ids != expected[:len(completed_ids)] or not completed_ids:
        raise ValueError("checkpoint_not_consecutive")
    hashes = {}
    for chapter in completed_ids:
        text, digest, body = _chapter(root, registry, schema, plan["chapter_paths"][chapter], True)
        hashes[chapter] = digest
    path = _checkpoint_path(root, schema, unit_id, batch_index)
    record = {"schema": schema["execution"]["checkpoint_schema"], "unit_id": unit_id, "batch_index": batch_index, "completed": hashes}
    with locked(root, schema):
        old_completed = _checkpoint(root, registry, schema, plan, batch_index, False)
        if not set(old_completed) <= set(hashes):
            raise ValueError("checkpoint_cannot_shrink")
        if path.exists():
            old = read_json(path)
            for chapter, digest in old.get("completed", {}).items():
                if hashes.get(chapter, digest) != digest or _read(root, plan["chapter_paths"][chapter])[1] != digest:
                    raise ValueError("completed_chapter_rewrite_refused")
        atomic_json(path, record)
    return {"result": "CHECKPOINTED", "completed": completed_ids}


def build_unit_review_package(root: Path, registry: dict, schema: dict, unit_id: str) -> dict:
    """Build cold and verification readings only after every planned chapter exists."""
    plan = _load_plan(root, schema, unit_id, registry)
    _validate_plan(root, schema, registry, plan)
    chapters = []
    for batch_index in range(len(plan["batch_groups"])):
        _checkpoint(root, registry, schema, plan, batch_index, True)
    for chapter in plan["chapter_order"]:
        if not _relative(root, plan["chapter_paths"][chapter]).is_file():
            raise ValueError("unit_incomplete_no_review")
        text, digest, body = _chapter(root, registry, schema, plan["chapter_paths"][chapter], True)
        chapters.append({"chapter_id": chapter, "path": plan["chapter_paths"][chapter], "hash": digest, "content": text})
    body_hash = _hash("".join(row["hash"] for row in chapters).encode())
    design, design_hash = _read(root, plan["unit_design_ref"])
    continuity = [{"path": p, "hash": _read(root, p)[1], "content": _read(root, p)[0]} for p in plan["continuity_read_set"]]
    package = {"result": "REVIEW_READY", "unit_id": unit_id, "reviewer_id": plan["reviewer_id"], "writer_id": plan["writer_id"], "body_hash": body_hash, "design_hash": design_hash,
            "cold_read": {"chapters": chapters, "entry_context": _entry_context(root, registry, schema, plan), "prompts": list(_setting(_story(schema), "cold_prompts"))},
            "verify_read": {"style_standard": schema["story"]["style_standard"], "body_hash": body_hash, "chapter_hashes": [{"chapter_id": row["chapter_id"], "hash": row["hash"]} for row in chapters], "unit_design": {"hash": design_hash, "content": design}, "continuity": continuity, "prompts": list(_setting(_story(schema), "verify_prompts"))}}
    if max(len(json.dumps(package["cold_read"], ensure_ascii=False)), len(json.dumps(package["verify_read"], ensure_ascii=False))) > _setting(_story(schema), "review_pack_chars"):
        raise ValueError("review_pack_budget_exceeded")
    return package


def validate_review_decision(package: dict, decision: dict, registry: dict, schema: dict) -> dict:
    """Verify a controlled external decision, never infer acceptance from markdown prose."""
    spec = _story(schema)
    required = set(_setting(spec, "review_decision_required"))
    if not isinstance(decision, dict) or set(decision) != required or decision.get("schema") != _setting(spec, "review_decision_schema"):
        raise ValueError("review_decision_shape")
    if decision["unit_id"] != package["unit_id"] or decision["body_hash"] != package["body_hash"]:
        raise ValueError("review_stale_body")
    if decision["reviewer_id"] != package["reviewer_id"] or decision["reviewer_id"] == package["writer_id"]:
        raise ValueError("reviewer_identity_invalid")
    if not isinstance(decision["reviewer_instance_id"], str) or not decision["reviewer_instance_id"]:
        raise ValueError("reviewer_instance_declaration_missing")
    _identity(registry, decision["reviewer_id"], "reviewer")
    instances = registry["instances"]
    row = next((x for x in instances if isinstance(x, dict) and x.get("id") == decision["reviewer_instance_id"]), None)
    if not row or row.get("identity_id") != decision["reviewer_id"] or row.get("role") != "reviewer":
        raise ValueError("reviewer_instance_not_independent")
    if decision["outcome"] not in schema["execution"]["review_outcomes"]:
        raise ValueError("review_outcome_invalid")
    ids = {row["chapter_id"] for row in package["cold_read"]["chapters"]}
    evidence = decision["evidence"]
    evidence_keys = set(_setting(spec, "review_evidence_required"))
    severities = set(_setting(spec, "review_severity_values"))
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("review_evidence_incomplete")
    blocking = 0
    for row in evidence:
        if not isinstance(row, dict) or set(row) != evidence_keys or row["chapter_id"] not in ids:
            raise ValueError("review_evidence_incomplete")
        if any(not isinstance(row[key], str) or not row[key].strip() for key in ("location", "impact", "action")):
            raise ValueError("review_evidence_incomplete")
        if row["severity"] not in severities:
            raise ValueError("review_evidence_incomplete")
        if row["severity"] == "blocking":
            blocking += 1
    if not isinstance(decision["return_scope"], str) or not isinstance(decision["preserve"], str):
        raise ValueError("review_return_fields_invalid")
    if decision["outcome"] == "accept":
        if blocking or decision["return_scope"] != "" or decision["preserve"] != "":
            raise ValueError("accept_forbids_blocking_or_return_scope")
    elif not blocking or not decision["return_scope"].strip() or not decision["preserve"].strip():
        raise ValueError("return_requires_blocking_scope_and_preserve")
    return {"result": "REVIEW_ACCEPT" if decision["outcome"] == "accept" else "REVIEW_RETURN", "outcome": decision["outcome"], "body_hash": package["body_hash"]}


def prepare_acceptance(package: dict, decision: dict, user_explicit_confirmation: bool, continuity_delta: dict, registry: dict, schema: dict) -> dict:
    """Return an exact promotion proposal only for explicit user acceptance of this body hash."""
    validate_review_decision(package, decision, registry, schema)
    if user_explicit_confirmation is not True or decision["outcome"] != "accept":
        raise ValueError("acceptance_requires_user_and_review_accept")
    if not isinstance(continuity_delta, dict):
        raise ValueError("continuity_delta_required")
    return {"result": "JOURNAL_PROPOSAL", "unit_id": package["unit_id"], "body_hash": package["body_hash"],
            "candidate_chapters": [{"path": row["path"], "candidate_hash": row["hash"]} for row in package["cold_read"]["chapters"]],
            "continuity_delta": continuity_delta, "reviewer_id": decision["reviewer_id"], "reviewer_instance_id": decision["reviewer_instance_id"], "promotion": "parent_must_commit"}


def _thread_ids(rows: object, required: set[str], states: set[str]) -> set[str]:
    """Parse bounded continuity threads; literary worth is not decided here."""
    if not isinstance(rows, list):
        raise ValueError("continuity_fields_invalid")
    ids: list[str] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != required:
            raise ValueError("continuity_thread_shape")
        if row.get("state") not in states or any(not isinstance(row.get(key), str) or not str(row[key]).strip() for key in ("id", "summary", "source_unit_id")):
            raise ValueError("continuity_thread_fields")
        ids.append(row["id"])
    if len(ids) != len(set(ids)):
        raise ValueError("continuity_thread_duplicate")
    return set(ids)


def build_continuity_manifest(root: Path, registry: dict, schema: dict, acceptance: dict, delta: dict) -> dict:
    """Bind next-unit continuity facts to exact accepted chapter anchors, without promoting files."""
    if acceptance.get("result") != "JOURNAL_PROPOSAL":
        raise ValueError("continuity_requires_accepted_state")
    spec = _story(schema)
    required = set(_setting(spec, "continuity_delta_required"))
    if not isinstance(delta, dict) or set(delta) != required or delta["schema"] != _setting(spec, "continuity_schema") or delta["unit_id"] != acceptance["unit_id"] or delta["body_hash"] != acceptance["body_hash"]:
        raise ValueError("continuity_shape_or_binding")
    if not isinstance(delta["facts"], list) or not isinstance(delta["status"], dict) or not isinstance(delta["consumer"], str):
        raise ValueError("continuity_fields_invalid")
    proposal = {row["path"]: row["candidate_hash"] for row in acceptance["candidate_chapters"]}
    if not isinstance(registry, dict) or "assets" not in registry:
        raise ValueError("approved_assets_missing")
    _identity(registry, acceptance.get("reviewer_id"), "reviewer")
    instance = next((row for row in registry["instances"] if isinstance(row, dict) and row.get("id") == acceptance.get("reviewer_instance_id")), None)
    if not instance or instance.get("identity_id") != acceptance["reviewer_id"] or instance.get("role") != "reviewer":
        raise ValueError("reviewer_instance_not_independent")
    thread_keys = set(_setting(spec, "continuity_thread_required"))
    open_ids = _thread_ids(delta["open_threads"], thread_keys, set(_setting(spec, "continuity_open_states")))
    closed_ids = _thread_ids(delta["closed_threads"], thread_keys, set(_setting(spec, "continuity_closed_states")))
    if open_ids & closed_ids:
        raise ValueError("continuity_thread_open_and_closed")
    if len(delta["facts"]) + len(delta["open_threads"]) + len(delta["closed_threads"]) > _setting(spec, "continuity_max_entries"):
        raise ValueError("continuity_entry_limit")
    for fact in delta["facts"]:
        if not isinstance(fact, dict) or set(fact) != {"chapter_path", "chapter_hash", "anchor", "character_knowledge", "fact"}:
            raise ValueError("continuity_fact_shape")
        text, digest = _read(root, fact["chapter_path"])
        if proposal.get(fact["chapter_path"]) != fact["chapter_hash"] or digest != fact["chapter_hash"] or not isinstance(fact["anchor"], str) or fact["anchor"] not in text or not isinstance(fact["character_knowledge"], dict):
            raise ValueError("continuity_anchor_or_knowledge_invalid")
    plan_path = schema["story"]["plan_path"].replace("{unit_id}", delta["unit_id"])
    if Path(plan_path).is_absolute() or ".." in Path(plan_path).parts:
        raise ValueError("unsafe_path")
    plan_file = root / plan_path
    if plan_file.is_file():
        plan = read_json(plan_file)
        previous = plan.get("predecessor_unit_id")
        if previous:
            previous_name = schema["publication"]["continuity_path_pattern"].replace("{unit_id}", previous)
            previous_snapshot = read_json(_relative(root, previous_name))
            previous_open = _thread_ids(previous_snapshot.get("open_threads", []), thread_keys, set(_setting(spec, "continuity_open_states")))
            if not previous_open <= (open_ids | closed_ids):
                raise ValueError("open_thread_dropped")
            previous_status = previous_snapshot.get("status") if isinstance(previous_snapshot.get("status"), dict) else {}
            dropped_status = set(previous_status) - set(delta["status"])
            if not dropped_status <= closed_ids:
                raise ValueError("status_dropped_without_exit")
    return dict(delta, result="CONTINUITY_READY")

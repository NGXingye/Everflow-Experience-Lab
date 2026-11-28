"""Parent-facing story operations: authorization, bounded roles and durable gate records."""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from catalogs import append_instance, prepare_instance, resolve
from contract_schema import header_pattern, read_json
from durable import json_text, atomic_json, digest, locked, snapshot
from hygiene import filled_slots, markdown_errors, safe_path, template
from publication import publish_unit, read_published_context, recover_publication
from story_pipeline import (_plan_path, _story, _validate_plan, build_unit_review_package,
                            checkpoint_batch, compile_writer_batch, validate_review_decision)


def _path(root: Path, name: str) -> Path:
    if not safe_path(root, name):
        raise ValueError("story_unsafe_path")
    return root / name


def _record(root: Path, schema: dict, unit: str, slot: str) -> Path:
    return _path(root, schema["execution"]["guard_path"].replace("{unit_id}", unit).replace("{slot}", slot))


def _small(path: Path, schema: dict) -> dict:
    if path.stat().st_size > schema["story"]["process_max_bytes"]:
        raise ValueError("process_size_limit")
    return read_json(path)


def _save(path: Path, schema: dict, record: dict) -> None:
    if len(json.dumps(record, ensure_ascii=False).encode()) > schema["story"]["process_max_bytes"]:
        raise ValueError("process_size_limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() and len(list(path.parent.glob("*.json"))) >= schema["run"]["max_records"]:
        raise ValueError("process_count_limit_archive_or_stop")
    atomic_json(path, record)


def _actors(root: Path, registry: dict, schema: dict, assets: dict, unit: str) -> dict:
    name = schema["story"]["actors_path"].replace("{unit_id}", unit)
    actors = _small(_path(root, name), schema)
    if set(actors) != {"identities", "instances"}:
        raise ValueError("actors_shape")
    for key in ("identities", "instances"):
        if not isinstance(actors[key], list) or not 1 <= len(actors[key]) <= schema["execution"]["actor_max_entries"]:
            raise ValueError("actors_count")
        rows = actors[key]
        if any(not isinstance(row, dict) or not isinstance(row.get("id"), str) for row in rows) or len({row["id"] for row in rows}) != len(rows):
            raise ValueError("actors_duplicate_or_missing_id")
    identities = {row["id"]: row for row in actors["identities"]}
    for row in identities.values():
        if set(row) != {"id", "roles"} or not isinstance(row["roles"], list) or not row["roles"] or not set(row["roles"]) <= {"writer", "reviewer"}:
            raise ValueError("actor_roles")
    for row in actors["instances"]:
        if set(row) != {"id", "identity_id", "role"} or row["identity_id"] not in identities or row["role"] not in identities[row["identity_id"]]["roles"]:
            raise ValueError("instance_role")
    return dict(registry, **actors, assets=assets)


def _baseline(root: Path, schema: dict, writes: list[str]) -> dict:
    return {name: value for name, value in snapshot(root, schema, "").items() if name not in writes}


def _guard_start(root: Path, schema: dict, unit: str, slot: str, writes: list[str]) -> dict:
    path = _record(root, schema, unit, slot)
    if path.exists():
        record = _small(path, schema)
        _guard_check(root, schema, record, [])
        return record
    headers = {}
    for name in writes:
        text = _path(root, name).read_text(encoding="utf-8")
        match = header_pattern(schema).match(text)
        if not match:
            raise ValueError("missing_slot_header")
        headers[name] = match.group(0)
    baseline = _baseline(root, schema, writes)
    record = {"unit_id": unit, "slot": slot, "writes": writes, "headers": headers,
              "baseline": baseline, "status": "writing"}
    record["pack_id"] = digest(json.dumps(record, sort_keys=True).encode())
    with locked(root, schema):
        if path.exists():
            raise ValueError("guard_concurrent_create")
        _save(path, schema, record)
    return record


def _guard_check(root: Path, schema: dict, record: dict, filled: list[str]) -> None:
    if set(record) != set(schema["execution"]["guard_required"]) or record["status"] not in {"writing", "complete"}:
        raise ValueError("guard_shape")
    if _baseline(root, schema, record["writes"]) != record["baseline"]:
        raise ValueError("outside_write_set_or_input_changed")
    for name in record["writes"]:
        text = _path(root, name).read_text(encoding="utf-8")
        if not text.startswith(record["headers"][name]):
            raise ValueError("immutable_header_changed")
        if name in filled and (not text[len(record["headers"][name]):].strip() or "〔填写" in text):
            raise ValueError("content_slot_unfilled")


def _design(root: Path, registry: dict, schema: dict, assets: dict, unit: str, request: dict) -> dict:
    if set(request) != {"read_set", "write_path"}:
        raise ValueError("design_request_shape")
    names, target = request["read_set"], request["write_path"]
    if not isinstance(names, list) or not names or len(names) > schema["execution"]["design_pack_files"] or any(not isinstance(name, str) for name in names) or len(names) != len(set(names)):
        raise ValueError("design_read_set_limit")
    item = assets.get(target, {})
    kind = item.get("type")
    required_types = schema["execution"]["design_types"].get(kind)
    if not required_types or item.get("authority") != "provisional":
        raise ValueError("design_slot_identity")
    if not set(required_types) <= {assets.get(name, {}).get("type") for name in names}:
        raise ValueError("design_requires_approved_upstream")
    inputs = []
    for name in names:
        source = assets.get(name, {})
        if source.get("authority") != "formal" or source.get("lifecycle") != "accepted":
            raise ValueError("design_source_unapproved")
        text = _path(root, name).read_text(encoding="utf-8")
        if source["type"] not in {"core", "route", "volume", "setting", "character", "continuity", "machine_process"}:
            raise ValueError("design_source_not_content")
        if name.endswith(".md"):
            issues = markdown_errors(name, text, source, schema, root)
            if issues:
                raise ValueError(";".join(issues))
            if "〔填写" in text:
                raise ValueError("design_source_unfilled")
            if source["type"] in schema["execution"]["design_types"]:
                filled_slots(schema, source["type"], text)
        inputs.append({"path": name, "hash": digest(_path(root, name).read_bytes()), "content": text})
    target_text = _path(root, target).read_text(encoding="utf-8")
    issues = markdown_errors(target, target_text, item, schema, root)
    if issues:
        raise ValueError(";".join(issues))
    spec = schema["types"][kind]
    boundaries = {
        "route": "只填长线内容槽；近期给足展开，远期保留弹性；不写成逐章硬排程，不填控制字段。完成内容替换整个占位。",
        "volume": "只填卷纲内容槽；承接已发生事实与长线任务，不机械覆盖已接受正文，不填控制字段。完成内容替换整个占位。",
        "unit": "只填单元设计内容槽；覆盖完整事件链和章节展开，不填控制字段。完成内容替换整个占位。",
    }
    pack = {"result": "PACK_READY", "role": "designer", "unit_id": unit, "design_type": kind, "read_pack": inputs,
            "write_set": [target], "slot_document": target_text,
            "slot_prompts": spec["slot_prompts"],
            "human_acceptance": spec["human_acceptance"],
            "boundary": boundaries[kind]}
    if len(json.dumps(pack, ensure_ascii=False)) > schema["execution"]["design_pack_chars"]:
        raise ValueError("design_pack_limit_split_or_return")
    record = _guard_start(root, schema, unit, kind, [target])
    return dict(pack, pack_id=record["pack_id"])


def _design_record(root: Path, schema: dict, unit: str, pack_id: str) -> dict:
    for kind in schema["execution"]["design_types"]:
        path = _record(root, schema, unit, kind)
        if path.exists():
            record = _small(path, schema)
            if record.get("pack_id") == pack_id:
                return record
    raise ValueError("wrong_pack_id")


def _plan_entry(path: str) -> dict:
    """Build the catalog identity that must commit with the plan file."""
    return {"path": path, "type": "machine_process", "owner": path.replace("/", "_"),
            "level": "L2", "authority": "reference", "lifecycle": "active", "purpose": "单元写作计划"}


def _commit_unit_plan(root: Path, registry: dict, schema: dict, assets: dict, plan: dict) -> dict:
    """Preflight, then commit plan file and catalog under one lock with fingerprint rollback."""
    _validate_plan(root, schema, registry, plan)
    path = _plan_path(root, _story(schema), plan["unit_id"])
    relative = path.relative_to(root).as_posix()
    item = _plan_entry(relative)
    intended = digest((json.dumps(plan, ensure_ascii=False, sort_keys=True) + "\n").encode())
    with locked(root, schema):
        prepare_instance(root, registry, schema, assets, item)
        if path.exists():
            if digest(path.read_bytes()) != intended:
                raise ValueError("plan_exists_no_overwrite")
            append_instance(root, registry, schema, assets, item)
            return {"result": "PLAN_READY", "plan_path": relative}
        atomic_json(path, plan)
        written = digest(path.read_bytes())
        try:
            append_instance(root, registry, schema, assets, item)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if path.is_file() and digest(path.read_bytes()) == written:
                path.unlink()
            else:
                raise ValueError("plan_commit_interrupted_fingerprint_mismatch") from exc
            raise
    return {"result": "PLAN_READY", "plan_path": relative}


def _init_chapters(root: Path, registry: dict, schema: dict, unit: str, request: dict) -> dict:
    """Prepare ordered empty candidate slots, preserving existing IDs on retry."""
    if set(request) != {"unit_design_ref", "titles"}:
        raise ValueError("chapter_init_request_shape")
    titles = request["titles"]
    if not isinstance(titles, list) or not 1 <= len(titles) <= schema["story"]["unit_max_chapters"]:
        raise ValueError("chapter_init_count")
    if any(not isinstance(t, str) or not t or t != t.strip() or t.splitlines() != [t] for t in titles):
        raise ValueError("chapter_title_invalid")
    family = next(row for row in registry["families"] if row["id"] == "work.unit.candidate")
    pattern = family["path_pattern"].replace("{unit_id}", unit)
    directory = _path(root, str(Path(pattern).parent.as_posix()))
    with locked(root, schema):
        assets, _ = resolve(root, registry, schema)
        design = assets.get(request["unit_design_ref"], {})
        if (design.get("type"), design.get("authority"), design.get("lifecycle")) != ("unit", "formal", "accepted"):
            raise ValueError("accepted_unit_design_required")
        existing = [name for name in assets if (root / name).parent == directory]
        if existing and len(existing) != len(titles):
            raise ValueError("existing_chapter_count_conflict")
        shell = template(schema, "candidate").split("\n", 1)[1]
        catalog_name = registry["catalogs"][family["catalog"]]
        catalog = read_json(root / catalog_name)
        paths = {}
        pending = {}
        for index, title in enumerate(titles):
            chapter = Path(existing[index]).stem if existing else "ch_" + uuid.uuid5(uuid.NAMESPACE_URL, f"everflow/{unit}/{index}").hex
            name = pattern.replace("{chapter_id}", chapter)
            path = _path(root, name)
            text = f"# {title}\n{shell}"
            item = {"path": name, "type": "candidate", "level": family["level"], "owner": chapter,
                    "authority": "provisional", "lifecycle": "active", "purpose": f"第{index + 1}章候选稿"}
            if path.exists():
                content = path.read_text(encoding="utf-8")
                header = header_pattern(schema).match(content)
                if not header or content[header.end():].strip() or content.splitlines()[0] != f"# {title}":
                    raise ValueError("existing_chapter_title_or_body_conflict")
            elif existing:
                raise ValueError("registered_chapter_slot_missing")
            else:
                pending[path] = text
            if existing:
                if name != existing[index] or assets[name]["type"] != "candidate" or assets[name]["authority"] != "provisional":
                    raise ValueError("existing_chapter_identity_conflict")
            else:
                # Validate against other domains and the accumulated catalog before writing.
                prepare_instance(root, registry, schema, assets, item)
                if chapter in {row["owner"] for row in assets.values()}:
                    raise ValueError("chapter_owner_conflict")
                catalog["entries"].append(item)
            paths[chapter] = name
        limit = assets[catalog_name].get("max_chars", schema["types"][assets[catalog_name]["type"]]["max_chars"])
        if len(catalog["entries"]) > schema["domain"]["max_entries"] or len(json_text(catalog)) > limit:
            raise ValueError("chapter_catalog_capacity")
        for path, text in pending.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
        if not existing:
            atomic_json(root / catalog_name, catalog)
    return {"result": "CHAPTER_SLOTS_READY", "chapter_order": list(paths), "chapter_paths": paths}


def _previous(root: Path, registry: dict, schema: dict, plan: dict) -> None:
    catalog = read_json(_path(root, schema["publication"]["catalog_path"]))
    previous = plan["predecessor_unit_id"]
    if not catalog["entries"]:
        if previous is not None:
            raise ValueError("first_unit_predecessor_must_be_null")
        return
    if not isinstance(previous, str) or not re.fullmatch(schema["naming"]["slug_pattern"], previous):
        raise ValueError("previous_accepted_unit_required")
    read_published_context(root, registry, schema, previous)
    marker = read_json(_path(root, schema["publication"]["commit_marker_path_pattern"].replace("{unit_id}", previous)))
    if max(catalog["entries"], key=lambda row: row["order"])["chapter_id"] not in marker["chapter_hashes"]:
        raise ValueError("predecessor_not_current_book_tail")
    name = schema["publication"]["continuity_path_pattern"].replace("{unit_id}", previous)
    if name not in plan["continuity_read_set"]:
        raise ValueError("latest_continuity_missing_from_plan")


def dispatch(root: Path, registry: dict, schema: dict, assets: dict, current: dict, action: str, request: dict) -> dict:
    """Run one explicitly selected parent operation; never writes current or invents content."""
    allowed = schema["execution"]["action_stages"]
    if action not in allowed or current["stage"] not in allowed[action] or current["status"] != "in_progress" or current["blocker"] is not None:
        raise ValueError("story_action_not_authorized_by_current")
    unit = current["unit_id"]
    if not isinstance(unit, str) or not re.fullmatch(schema["naming"]["slug_pattern"], unit) or unit == schema["pipeline"]["none_token"]:
        raise ValueError("story_unit_required")
    if not isinstance(request, dict):
        raise ValueError("story_request_object_required")
    if action == "design":
        return _design(root, registry, schema, assets, unit, request)
    if action == "init_chapters":
        return _init_chapters(root, registry, schema, unit, request)
    if action == "design_check":
        if set(request) != {"pack_id"}:
            raise ValueError("design_check_request_shape")
        record = _design_record(root, schema, unit, request["pack_id"])
        _guard_check(root, schema, record, record["writes"])
        acceptance = None
        for name in record["writes"]:
            text = _path(root, name).read_text(encoding="utf-8")
            kind = assets[name]["type"]
            filled_slots(schema, kind, text)
            issues = markdown_errors(name, text, assets[name], schema, root)
            if issues:
                raise ValueError(";".join(issues))
            acceptance = schema["types"][kind]["human_acceptance"]
        return {"result": "DESIGN_READY_FOR_USER", "literary_acceptance": False, "current_write": False,
                "human_acceptance": acceptance}
    if action == "next":
        if set(request) != {"source_unit_id"}:
            raise ValueError("next_request_shape")
        return read_published_context(root, registry, schema, request["source_unit_id"])
    if action == "recover":
        if request:
            raise ValueError("recover_request_must_be_empty")
        return recover_publication(root, registry, schema, assets, unit)
    actors = _actors(root, registry, schema, assets, unit)
    if action == "plan":
        if request.get("unit_id") != unit:
            raise ValueError("plan_current_unit_mismatch")
        _previous(root, registry, schema, request)
        for name, kind in ((request["volume_ref"], "volume"), (request["unit_design_ref"], "unit")):
            if assets.get(name, {}).get("type") != kind:
                raise ValueError("plan_design_type")
            text = _path(root, name).read_text(encoding="utf-8")
            if markdown_errors(name, text, assets[name], schema, root):
                raise ValueError("plan_design_unfilled_or_malformed")
            try:
                filled_slots(schema, kind, text)
            except ValueError:
                raise ValueError("plan_design_unfilled_or_malformed") from None
        for name in request["chapter_paths"].values():
            item = assets.get(name, {})
            if item.get("type") != "candidate" or item.get("authority") != "provisional":
                raise ValueError("plan_requires_registered_candidate_slots")
        return _commit_unit_plan(root, actors, schema, assets, request)
    plan = _small(_path(root, schema["story"]["plan_path"].replace("{unit_id}", unit)), schema)
    if plan["predecessor_unit_id"] is not None:
        read_published_context(root, registry, schema, plan["predecessor_unit_id"])
    if action in {"writer", "trial_writer"}:
        if set(request) != {"batch_index"}:
            raise ValueError("writer_request_shape")
        batch = request["batch_index"]
        if action == "trial_writer":
            return compile_writer_batch(root, actors, schema, unit, batch, trial=True)
        pack = compile_writer_batch(root, actors, schema, unit, batch)
        record = _guard_start(root, schema, unit, str(batch), [plan["chapter_paths"][chapter] for chapter in plan["batch_groups"][batch]])
        return dict(pack, pack_id=record["pack_id"])
    if action == "checkpoint":
        if set(request) != {"batch_index", "completed_ids", "pack_id"}:
            raise ValueError("checkpoint_request_shape")
        batch = request["batch_index"]
        record_path = _record(root, schema, unit, str(batch))
        record = _small(record_path, schema)
        if request["pack_id"] != record["pack_id"]:
            raise ValueError("wrong_pack_id")
        filled = [plan["chapter_paths"][chapter] for chapter in request["completed_ids"]]
        _guard_check(root, schema, record, filled)
        result = checkpoint_batch(root, actors, schema, unit, batch, request["completed_ids"])
        record["baseline"] = _baseline(root, schema, record["writes"])
        if request["completed_ids"] == plan["batch_groups"][batch]:
            record["status"] = "complete"
        _save(record_path, schema, record)
        return result
    package = build_unit_review_package(root, actors, schema, unit)
    review_path = _path(root, schema["execution"]["review_path"].replace("{unit_id}", unit))
    actor_hash = digest(json.dumps({"identities": actors["identities"], "instances": actors["instances"]}, sort_keys=True).encode())
    if action == "cold":
        if request:
            raise ValueError("cold_request_must_be_empty")
        if review_path.exists():
            record = _small(review_path, schema)
            if record["body_hash"] != package["body_hash"] or record["actor_hash"] != actor_hash or record.get("design_hash") != package["design_hash"]:
                raise ValueError("review_stale_requires_return")
        else:
            record = {"unit_id": unit, "body_hash": package["body_hash"], "actor_hash": actor_hash,
                      "design_hash": package["design_hash"], "status": "cold", "cold_observations": [], "decision": None}
            _save(review_path, schema, record)
        return {"result": "COLD_READ_READY", "body_hash": package["body_hash"], "unit_id": unit,
                "reviewer_id": package["reviewer_id"], **package["cold_read"]}
    record = _small(review_path, schema)
    if record["body_hash"] != package["body_hash"] or record["actor_hash"] != actor_hash or record.get("design_hash") != package["design_hash"]:
        raise ValueError("review_stale_requires_return")
    if action == "verify":
        if set(request) != {"body_hash", "cold_observations"} or request["body_hash"] != record["body_hash"] or not isinstance(request["cold_observations"], list) or not request["cold_observations"]:
            raise ValueError("cold_observations_required")
        if record["status"] not in {"cold", "verified"}:
            raise ValueError("review_already_decided")
        if record["status"] == "verified" and request["cold_observations"] != record["cold_observations"]:
            raise ValueError("cold_observations_immutable")
        record.update(status="verified", cold_observations=request["cold_observations"])
        _save(review_path, schema, record)
        return {"result": "VERIFY_READ_READY", **package["verify_read"]}
    if action == "decision":
        if record["status"] not in {"verified", "decided"}:
            raise ValueError("verification_required_before_decision")
        if request.get("outcome") not in schema["execution"]["review_outcomes"]:
            raise ValueError("review_outcome_invalid")
        result = validate_review_decision(package, request, actors, schema)
        if record["status"] == "decided" and record["decision"] != request:
            raise ValueError("decision_immutable")
        record.update(status="decided", decision=request)
        _save(review_path, schema, record)
        return result
    if action == "publish":
        if set(request) != {"confirm_body_hash", "delta"} or request["confirm_body_hash"] != package["body_hash"] or record["status"] != "decided":
            raise ValueError("explicit_current_body_acceptance_required")
        return publish_unit(root, actors, schema, assets, package, record["decision"], True, request["delta"])
    raise ValueError("unsupported_story_action")

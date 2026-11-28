"""Strict machine-contract grammar and instance validation; no file writes."""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path


def read_json(path: Path) -> dict:
    """Read one object, rejecting duplicate keys, non-finite numbers and malformed JSON."""
    return parse_json(path.read_text(encoding="utf-8"))


def parse_json(text: str) -> dict:
    """Parse one JSON object using the same strict grammar for files and CLI requests."""
    def pairs(rows: list) -> dict:
        """Preserve unique key identity rather than silently taking the last value."""
        result = {}
        for key, value in rows:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result
    def bad_constant(value: str) -> None:
        """Reject non-standard JSON numeric constants."""
        raise ValueError(f"invalid JSON constant: {value}")
    value = json.loads(text, object_pairs_hook=pairs, parse_constant=bad_constant)
    if not isinstance(value, dict):
        raise ValueError("JSON root must be object")
    return value


def family_regex(pattern: str) -> re.Pattern:
    """Compile stable lowercase file-family placeholders; the stem index is reserved."""
    return re.compile(re.sub(r"\\\{[a-z_]+\\\}", r"(?!index(?:[./]|$))([a-z][a-z0-9_]*)", re.escape(pattern)))


def _object(value: object, keys: set, required: set | None = None) -> dict:
    if not isinstance(value, dict) or set(value) - keys or (keys if required is None else required) - set(value):
        raise ValueError(f"unknown or missing object keys; expected {sorted(keys)}")
    return value


def _strings(value: object, empty: bool = False) -> list:
    if not isinstance(value, list) or (not empty and not value) or any(not isinstance(item, str) or not item for item in value) or len(value) != len(set(value)):
        raise ValueError("expected unique nonempty strings")
    return value


def _positive(value: object) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError("expected positive integer")


def validate_current(current: dict, schema: dict) -> None:
    """Validate the pointer and its optional, unit-bound parent handoff."""
    spec = schema["current"]
    required = set(spec["required"])
    _object(current, required | {"author_revision"}, required)
    if current["schema"] != spec["schema_value"] or current["status"] not in spec["status_values"]:
        raise ValueError("current schema mismatch")
    revision = current.get("author_revision")
    if revision is None:
        return
    limits = spec["author_revision_limits"]
    _object(revision, set(limits) | {"unit_id"})
    unit = current["unit_id"]
    if (revision["unit_id"] != unit or not isinstance(unit, str)
            or not re.fullmatch(schema["naming"]["slug_pattern"], unit)
            or unit == schema["pipeline"]["none_token"]
            or current["stage"] != "write" or current["status"] != "awaiting_user_review"
            or current["entry"] != f"work/units/{unit}/task.md"):
        raise ValueError("author_revision requires the current unit's author-read work order")
    for field, limit in limits.items():
        text = revision[field]
        if not isinstance(text, str) or not text.strip() or len(text) > limit or not text.isprintable():
            raise ValueError(f"author_revision.{field}: expected one nonempty line within {limit} characters")


def validate_schema(schema: dict) -> None:
    """Validate every supported schema branch; unsupported extensions fail closed."""
    _object(schema, {"schema", "markdown", "types", "registry", "catalog", "naming", "current", "pipeline", "limits", "domain", "run", "story", "execution", "publication", "files", "git"})
    if schema["schema"] != "experience_lab.document_schema.v2":
        raise ValueError("unsupported schema version")
    md = _object(schema["markdown"], {"header", "heading"})
    header = _object(md["header"], {"order", "required", "optional", "types", "labels", "level_pattern", "status_values"})
    if header["order"] != ["version_level", "updated", "status"] or header["required"] != header["order"] or header["optional"] != [] or header["types"] != {"version_level":"version_level", "updated":"date", "status":"status"}:
        raise ValueError("unsupported header protocol")
    _object(header["labels"], set(header["order"]))
    if any(not isinstance(value, str) or not value for value in header["labels"].values()) or header["level_pattern"] != "L[0-3]":
        raise ValueError("invalid header labels/levels")
    if "draft" not in _strings(header["status_values"]):
        raise ValueError("draft template status missing")
    heading = _object(md["heading"], {"one_h1", "blank_after_heading", "ignore_fenced_code"})
    if any(value is not True for value in heading.values()):
        raise ValueError("required heading protections cannot be disabled")
    if not isinstance(schema["types"], dict) or not schema["types"]:
        raise ValueError("missing types")
    for kind, spec in schema["types"].items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*", kind):
            raise ValueError("invalid type identifier")
        keys = {"markdown", "max_chars", "default_level", "template_title", "headings"}
        if isinstance(spec, dict) and ("slot_prompts" in spec or "human_acceptance" in spec):
            keys |= {"slot_prompts", "human_acceptance"}
        _object(spec, keys, {"markdown", "max_chars"})
        _positive(spec["max_chars"])
        if type(spec["markdown"]) is not bool:
            raise ValueError("markdown must be boolean")
        if not spec["markdown"]:
            if set(spec) != {"markdown", "max_chars"}:
                raise ValueError("non-Markdown type has unused fields")
            continue
        if set(spec) != keys or spec["default_level"] not in {"L0","L1","L2","L3"} or not isinstance(spec["template_title"], str) or not spec["template_title"]:
            raise ValueError("invalid template")
        rules = _object(spec["headings"], {"h2_min","h2_max","h3_max","max_depth","required_h2"}, {"h2_min","h2_max","h3_max","max_depth"})
        if any(type(rules[key]) is not int or rules[key] < 0 for key in {"h2_min","h2_max","h3_max","max_depth"}) or rules["h2_min"] > rules["h2_max"] or not 1 <= rules["max_depth"] <= 3:
            raise ValueError("invalid heading bounds")
        if "required_h2" in rules and len(_strings(rules["required_h2"])) > rules["h2_max"]:
            raise ValueError("required headings exceed cap")
        if "slot_prompts" in spec:
            required = set(rules.get("required_h2") or [])
            _object(spec["slot_prompts"], required)
            acceptance = spec["human_acceptance"]
            if not isinstance(acceptance, dict) or len(acceptance) != 4:
                raise ValueError("human_acceptance must have four items")
            if kind == "unit":
                _object(acceptance, {"想读", "能写", "人物成立", "接得上"})
            for key in acceptance:
                if not isinstance(key, str) or not key.strip() or any(char in key for char in "\n\r〔〕"):
                    raise ValueError("invalid acceptance key")
            for value in [*spec["slot_prompts"].values(), *acceptance.values()]:
                if not isinstance(value, str) or not value.strip() or any(char in value for char in "\n\r〔〕"):
                    raise ValueError("invalid semantic prompt")
    reg = _object(schema["registry"], {"required","asset_required","asset_optional","family_required","family_optional","index_required","read_group_required","executable_required","required_singletons"})
    for value in reg.values():
        _strings(value)
    catalog = _object(schema["catalog"], {"required","entry_required","path_pattern"})
    _strings(catalog["required"]); _strings(catalog["entry_required"])
    if not isinstance(catalog["path_pattern"], str):
        raise ValueError("catalog pattern must be text")
    naming = _object(schema["naming"], {"slug_pattern","python_stem_pattern","fixed_names","python_types"})
    for key in ("slug_pattern", "python_stem_pattern"):
        if naming[key] != "^[a-z][a-z0-9_]*$":
            raise ValueError("unsupported safe naming grammar")
    _strings(naming["fixed_names"]); _strings(naming["python_types"])
    current = _object(schema["current"], {"schema_value","required","status_values","author_revision_limits"})
    for limit in _object(current["author_revision_limits"], {"scope", "change", "acceptance"}).values():
        _positive(limit)
    _strings(current["required"]); _strings(current["status_values"])
    if current["schema_value"] != "experience_lab.current.v2":
        raise ValueError("unsupported current version")
    pipe = _object(schema["pipeline"], {"schema_value","path","control_stage","none_token","required","stage_required"})
    _strings(pipe["required"]); _strings(pipe["stage_required"])
    if any(not isinstance(pipe[key], str) or not pipe[key] for key in ("schema_value","path","control_stage","none_token")):
        raise ValueError("invalid pipeline constants")
    limits = _object(schema["limits"], {"managed_assets","families","read_groups","indexes","executables","pipeline_stages","repair_limit_max"})
    domain = _object(schema["domain"], {"schema_value","max_domains","max_entries","max_shards","max_depth"})
    run = _object(schema["run"], {"schema_value","directory","path_pattern","max_records","max_bytes","max_tracked_files","pack_files","pack_chars","statuses","required"})
    for values in (limits, {key:value for key,value in domain.items() if key != "schema_value"}, {key:value for key,value in run.items() if key.startswith("max_") or key in {"pack_files","pack_chars"}}):
        for value in values.values():
            _positive(value)
    _strings(run["statuses"]); _strings(run["required"])
    if not isinstance(run["path_pattern"], str) or not run["path_pattern"].startswith(run["directory"] + "/"):
        raise ValueError("run path must live in the process directory")
    story = _object(schema["story"], {"plan_schema", "plan_path", "actors_path", "plan_required", "chapter_roots", "unit_path_prefix", "unit_max_chapters", "batch_max_chapters", "writer_pack_chars", "review_pack_chars", "tail_chars", "continuity_max_entries", "continuity_max_files", "process_max_bytes", "review_decision_schema", "continuity_schema", "accepted_status", "style_standard", "cold_prompts", "verify_prompts", "review_evidence_required", "review_severity_values", "review_decision_required", "continuity_delta_required", "continuity_thread_required", "continuity_open_states", "continuity_closed_states"})
    _strings(story["plan_required"]); _strings(story["chapter_roots"])
    _strings(story["style_standard"])
    _strings(story["cold_prompts"]); _strings(story["verify_prompts"])
    _strings(story["review_evidence_required"]); _strings(story["review_severity_values"])
    _strings(story["review_decision_required"]); _strings(story["continuity_delta_required"])
    _strings(story["continuity_thread_required"]); _strings(story["continuity_open_states"]); _strings(story["continuity_closed_states"])
    if len(story["cold_prompts"]) != 4 or len(story["verify_prompts"]) != 4:
        raise ValueError("review prompts must be four items each")
    if story["review_severity_values"] != ["blocking", "advice"]:
        raise ValueError("unsupported review severity")
    if set(story["review_evidence_required"]) != {"chapter_id", "location", "impact", "action", "severity"}:
        raise ValueError("unsupported review evidence")
    if set(story["review_decision_required"]) != {"schema", "unit_id", "reviewer_id", "reviewer_instance_id", "body_hash", "outcome", "evidence", "return_scope", "preserve"}:
        raise ValueError("unsupported review decision")
    if set(story["continuity_delta_required"]) != {"schema", "unit_id", "body_hash", "facts", "open_threads", "closed_threads", "status", "consumer"}:
        raise ValueError("unsupported continuity delta")
    if set(story["continuity_thread_required"]) != {"id", "state", "summary", "source_unit_id"}:
        raise ValueError("unsupported continuity thread")
    if set(story["continuity_open_states"]) != {"open", "carried"} or set(story["continuity_closed_states"]) != {"resolved", "exited"}:
        raise ValueError("unsupported continuity thread states")
    story_lists = {"plan_required", "chapter_roots", "style_standard", "cold_prompts", "verify_prompts", "review_evidence_required", "review_severity_values", "review_decision_required", "continuity_delta_required", "continuity_thread_required", "continuity_open_states", "continuity_closed_states"}
    for key, value in story.items():
        if key.endswith(("_chapters", "_chars", "_entries", "_files", "_bytes")):
            _positive(value)
        elif key not in story_lists and (not isinstance(value, str) or not value):
            raise ValueError("invalid story constant")
    if story["batch_max_chapters"] > story["unit_max_chapters"]:
        raise ValueError("batch exceeds unit cap")
    execution = _object(schema["execution"], {"guard_path", "review_path", "checkpoint_path", "guard_required", "review_record_required", "checkpoint_required", "checkpoint_schema", "action_stages", "design_pack_chars", "design_pack_files", "actor_max_entries", "review_outcomes", "design_types"})
    _strings(execution["review_outcomes"]); _strings(execution["guard_required"]); _strings(execution["review_record_required"]); _strings(execution["checkpoint_required"])
    for key in ("design_pack_chars", "design_pack_files", "actor_max_entries"):
        _positive(execution[key])
    for path_key in ("guard_path", "review_path", "checkpoint_path"):
        if not isinstance(execution[path_key], str) or not execution[path_key].startswith(run["directory"] + "/"):
            raise ValueError("invalid execution process path")
    if not isinstance(execution["checkpoint_schema"], str) or not execution["checkpoint_schema"]:
        raise ValueError("invalid checkpoint schema")
    if not isinstance(execution["action_stages"], dict) or not execution["action_stages"]:
        raise ValueError("missing execution actions")
    for stages in execution["action_stages"].values():
        _strings(stages)
    design_types = execution["design_types"]
    if not isinstance(design_types, dict) or set(design_types) != {"route", "volume", "unit"}:
        raise ValueError("design_types must cover route, volume and unit")
    for kind, required in design_types.items():
        _strings(required)
        if kind not in schema["types"] or "slot_prompts" not in schema["types"][kind]:
            raise ValueError("design type missing slot prompts")
        if any(name not in schema["types"] for name in required):
            raise ValueError("unknown design source type")
    publication = _object(schema["publication"], {"journal_schema", "commit_schema", "journal_directory", "journal_path_pattern", "commit_marker_path_pattern", "continuity_path_pattern", "catalog_path", "chapter_family", "max_journal_bytes", "max_catalog_entries", "journal_required", "commit_required"})
    for key, value in publication.items():
        if key.startswith("max_"):
            _positive(value)
        elif key.endswith("_required"):
            _strings(value)
        elif not isinstance(value, str) or not value or ":" in value or ".." in value.split("/"):
            raise ValueError("invalid publication constant")
    if run["directory"] != "runtime/runs" or run["schema_value"] != "experience_lab.run.v1" or domain["schema_value"] != "experience_lab.assets.v1":
        raise ValueError("unsupported domain/run format")
    files = _object(schema["files"], {"code_directory","test_directory","process_directory","recovery_directory","test_prefix","domain_catalog_name","code_type","test_type","schema_type","domain_catalog_type","identity_catalog_type","managed_suffixes","content_types","control_types","collection_index_policy","human_review","path_types"})
    for key in ("code_directory","test_directory","process_directory","recovery_directory","test_prefix","domain_catalog_name","code_type","test_type","schema_type","domain_catalog_type","identity_catalog_type"):
        if not isinstance(files[key], str) or not files[key] or ":" in files[key] or ".." in files[key].split("/"):
            raise ValueError("invalid files constant")
    _strings(files["managed_suffixes"]); _strings(files["content_types"]); _strings(files["control_types"]); _strings(files["human_review"])
    if files["collection_index_policy"] != "opt_in":
        raise ValueError("collection indexes are opt-in, neither required nor forbidden")
    if files["process_directory"] != run["directory"] or files["recovery_directory"] != publication["journal_directory"]:
        raise ValueError("process/recovery directories must match run and publication constants")
    if files["test_directory"] != files["code_directory"] + "/tests" or files["test_prefix"] != "test_" or files["domain_catalog_name"] != "assets.json":
        raise ValueError("unsupported test or catalog placement")
    if files["code_type"] not in schema["types"] or files["test_type"] not in schema["types"]:
        raise ValueError("code/test types missing")
    path_types = files["path_types"]
    if not isinstance(path_types, dict) or not path_types:
        raise ValueError("missing path type bindings")
    for path, kind in path_types.items():
        if not isinstance(path, str) or not isinstance(kind, str) or kind not in schema["types"] or ".." in path.split("/"):
            raise ValueError("invalid path type binding")
    git = _object(schema["git"], {"trunk", "foundation_branch", "lab_module", "remote_name", "remote_url", "actions", "modules", "ignore", "commit_required", "snapshot_required", "push_required", "secret_names", "message_max_chars"})
    if git["trunk"] == git["foundation_branch"] or not re.fullmatch(schema["naming"]["slug_pattern"], git["trunk"]) or not re.fullmatch(schema["naming"]["slug_pattern"], git["foundation_branch"]):
        raise ValueError("git trunk/foundation must be distinct slugs")
    if git["remote_name"] != "origin":
        raise ValueError("git remote name must be origin")
    if not isinstance(git["remote_url"], str) or not re.fullmatch(r"(?:https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git|file:///.+)", git["remote_url"]):
        raise ValueError("git remote url must be the declared GitHub repository or a local file remote")
    if git["actions"] != ["status", "init", "commit", "snapshot", "remote", "push"]:
        raise ValueError("unsupported git actions")
    if git["commit_required"] != ["module", "message", "author_name", "author_email"]:
        raise ValueError("unsupported git commit request")
    if git["snapshot_required"] != ["branch"] or git["push_required"] != ["branch"]:
        raise ValueError("unsupported git snapshot or push request")
    _strings(git["ignore"]); _strings(git["secret_names"])
    _positive(git["message_max_chars"])
    modules = git["modules"]
    if not isinstance(modules, dict) or git["lab_module"] not in modules:
        raise ValueError("git lab module missing")
    for name, spec in modules.items():
        if not re.fullmatch(schema["naming"]["slug_pattern"], name):
            raise ValueError("invalid git module id")
        item = _object(spec, {"paths", "purpose"})
        paths = _strings(item["paths"])
        if not isinstance(item["purpose"], str) or not item["purpose"].strip() or any(char in item["purpose"] for char in "\n\r"):
            raise ValueError("invalid git module purpose")
        if name == git["lab_module"]:
            if paths != ["."]:
                raise ValueError("lab module must cover the workspace root")
        elif any(not path or path.startswith("/") or "\\" in path or ":" in path or ".." in path.split("/") for path in paths):
            raise ValueError("unsafe git module path")


def validate_registry(registry: dict, schema: dict) -> list[str]:
    """Check root shapes, cardinality and identity; return issues rather than mutate."""
    errors = []
    try:
        rules = schema["registry"]
        _object(registry, set(rules["required"]))
        if registry["schema"] != "experience_lab.registry.v3" or not isinstance(registry["levels"], dict):
            raise ValueError("registry version or levels")
        _strings(registry["authority_values"])
        for collection, key in (("managed_assets","asset_required"),("families","family_required"),("indexes","index_required"),("executables","executable_required")):
            rows = registry[collection]
            if not isinstance(rows, list) or len(rows) > schema["limits"][collection]:
                raise ValueError(f"{collection}: count cap; split/return/stop")
            seen = set()
            for row in rows:
                optional = set(rules["asset_optional"]) if collection == "managed_assets" else (set(rules["family_optional"]) if collection == "families" else set())
                allowed = set(rules[key]) | optional
                _object(row, allowed, set(rules[key]))
                for field in rules[key]:
                    if field in {"children","consumers","inputs","outputs","write_set","tests"}:
                        _strings(row[field], empty=field in {"children","write_set"})
                    elif not isinstance(row[field], str) or not row[field]:
                        raise ValueError(f"{collection}.{field}: expected nonempty string")
                identity = row.get("path", row.get("id"))
                if identity in seen:
                    raise ValueError(f"duplicate {collection} identity")
                seen.add(identity)
                if collection == "managed_assets":
                    if row["type"] not in schema["types"] or row["level"] not in registry["levels"] or row["authority"] not in registry["authority_values"]:
                        raise ValueError("unknown asset identity")
                    if "max_chars" in row and (type(row["max_chars"]) is not int or not 0 < row["max_chars"] <= schema["types"][row["type"]]["max_chars"] or not row.get("budget_reason")):
                        raise ValueError("budget expansion is forbidden")
                if collection == "families":
                    for field in schema["registry"]["family_optional"]:
                        if field in row and (not isinstance(row[field], str) or not row[field]):
                            raise ValueError(f"family.{field}: expected nonempty string")
                    if "index" not in row and "catalog" not in row:
                        raise ValueError(f"family {row['id']} needs index or catalog")
                    if "catalog" in row:
                        if row["catalog"] not in registry["catalogs"] or not row["path_pattern"].startswith(row["catalog"] + "/"):
                            raise ValueError(f"family catalog/domain mismatch: {row['id']}")
                    if row["type"] in schema["files"]["content_types"] and "catalog" not in row:
                        raise ValueError(f"content family needs catalog: {row['id']}")
                    if "index" in row and row["index"] not in {item["path"] for item in registry["indexes"]}:
                        raise ValueError(f"family index missing: {row['id']}")
        owners = [row["owner"] for row in registry["managed_assets"]]
        if len(owners) != len(set(owners)):
            raise ValueError("duplicate root owner identity")
        if not isinstance(registry["read_groups"], dict) or len(registry["read_groups"]) > schema["limits"]["read_groups"]:
            raise ValueError("read group cap/shape")
        for group in registry["read_groups"].values():
            _object(group, set(rules["read_group_required"]))
            _strings(group["members"])
            if type(group["control_max_chars"]) is not int or group["control_max_chars"] < 0:
                raise ValueError("invalid group cap")
        if not isinstance(registry["catalogs"], dict) or len(registry["catalogs"]) > schema["domain"]["max_domains"]:
            raise ValueError("domain routing cap")
        for domain, path in registry["catalogs"].items():
            if not re.fullmatch(schema["naming"]["slug_pattern"], domain) or not isinstance(path, str) or path != domain + "/assets.json":
                raise ValueError("domain route must name its canonical entry")
        for name in rules["required_singletons"]:
            if name not in {row["path"] for row in registry["managed_assets"]}:
                raise ValueError(f"required singleton missing: {name}")
    except (ValueError, KeyError, TypeError) as exc:
        errors.append(str(exc))
    return errors


def header_pattern(schema: dict) -> re.Pattern:
    """Build the sole versioned header grammar using schema labels and enums."""
    header = schema["markdown"]["header"]
    labels = header["labels"]
    statuses = "|".join(re.escape(value) for value in header["status_values"])
    return re.compile(r"^# .+\n\n> " + re.escape(labels["version_level"]) + r"：(?P<version>v\d+\.\d+\.\d+) · 等级：(?P<level>" + header["level_pattern"] + r")\n> " + re.escape(labels["updated"]) + r"：(?P<updated>\d{4}-\d{2}-\d{2})\n> " + re.escape(labels["status"]) + r"：(?P<status>" + statuses + r")\n\n---\n")


def render_header(schema: dict, level: str, version: str, updated: str, status: str) -> str:
    """Render validated identity metadata, not process-control fields."""
    header = schema["markdown"]["header"]
    if not re.fullmatch(header["level_pattern"], level) or not re.fullmatch(r"v\d+\.\d+\.\d+", version) or status not in header["status_values"]:
        raise ValueError("invalid header identity")
    date.fromisoformat(updated)
    labels = header["labels"]
    return f"> {labels['version_level']}：{version} · 等级：{level}\n> {labels['updated']}：{updated}\n> {labels['status']}：{status}"

"""Read-only document, code, and identity checks; generation stays in memory."""
from __future__ import annotations

import ast
import hashlib
import re
import sys
from datetime import date
from pathlib import Path

from contract_schema import family_regex, header_pattern, read_json, render_header
from pipeline import load_pipeline, pipeline_errors

MARKERS = ("<!-- GENERATED_FILE_LIST:START -->", "<!-- GENERATED_FILE_LIST:END -->")
FAMILY_MARKERS = ("<!-- GENERATED_FAMILY_LIST:START -->", "<!-- GENERATED_FAMILY_LIST:END -->")


def template(schema: dict, kind: str) -> str:
    """Generate a Markdown skeleton from the sole type definition."""
    spec = schema["types"][kind]
    if not spec["markdown"]:
        raise ValueError("not a Markdown type")
    parts = [f"# {spec['template_title']}", render_header(schema, spec["default_level"], "v0.1.0", date.today().isoformat(), "draft"), "---"]
    headings = list(spec["headings"].get("required_h2", []))
    while len(headings) < spec["headings"]["h2_min"]:
        headings.append(f"待命名节{len(headings) + 1}")
    for heading in headings:
        prompt = spec.get("slot_prompts", {}).get(heading)
        parts.extend([f"## {heading}", f"〔填写：{prompt}〕" if prompt else "〔填写本任务的必要信息〕"])
    return "\n\n".join(parts) + "\n"


def filled_slots(schema: dict, kind: str, text: str) -> None:
    """Reject unfilled type slots; this is structural, never literary acceptance."""
    headings = schema["types"][kind]["headings"].get("required_h2", [])
    values = {}
    current, fence = None, None
    for line in re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines():
        marker = re.match(r"^(`{3,}|~{3,})(.*)$", line)
        if marker:
            token, language = marker.groups()
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and not language.strip():
                fence = None
            continue
        if not fence and line.startswith("## "):
            current = line[3:]
            values[current] = []
        elif current and line.strip() and not re.match(r"^#{1,6} ", line):
            values[current].append(line)
    if "〔填写" in text or any(not values.get(heading) for heading in headings):
        raise ValueError("content_slot_unfilled")


def filled_unit(schema: dict, text: str) -> None:
    """Reject unfilled unit slots; this is structural, never literary acceptance."""
    filled_slots(schema, "unit", text)


def safe_path(root: Path, name: str) -> bool:
    """Validate a relative POSIX path including its resolved containment."""
    return isinstance(name, str) and bool(name) and not name.startswith("/") and ":" not in name and "\\" not in name and ".." not in name.split("/") and (root / name).resolve().is_relative_to(root.resolve())


def index_proposals(registry: dict, assets: dict, texts: dict) -> dict[str, str]:
    """Render bounded direct indexes, refusing missing or duplicated boundaries."""
    proposals = {}
    for index in registry["indexes"]:
        path = index["path"]
        text = texts[path]
        prefix = index["directory"] + "/"
        rows = [(name, item["purpose"]) for name, item in assets.items() if name != path and name.startswith(prefix) and "/" not in name[len(prefix):]]
        rows += [(name, assets[name]["purpose"]) for name in index["children"]]
        listings = [(MARKERS, "\n".join(f"- [{name.rsplit('/', 1)[-1]}]({name[len(prefix):]})：{purpose}" for name, purpose in sorted(rows)))]
        families = [item for item in registry["families"] if item.get("index") == path]
        if families or any(marker in text for marker in FAMILY_MARKERS):
            listings.append((FAMILY_MARKERS, "\n".join(f"- `{item['path_pattern']}`（{item['type']} / {item['level']}）：{item['initialization_condition']}。" for item in families)))
        for (start, end), listing in listings:
            if text.count(start) != 1 or text.count(end) != 1 or text.index(start) >= text.index(end):
                raise ValueError(f"{path}: invalid generated boundaries")
            text = re.sub(re.escape(start) + r".*?" + re.escape(end), lambda match: f"{start}\n{listing}\n{end}", text, flags=re.S)
        proposals[path] = text
    return proposals


def markdown_errors(name: str, text: str, item: dict, schema: dict, root: Path) -> list[str]:
    """Validate metadata, protected body, headings, budgets and local links."""
    errors = []
    spec = schema["types"][item["type"]]
    if len(text) > item.get("max_chars", spec["max_chars"]):
        errors.append(f"{name}: character limit; split or return")
    match = header_pattern(schema).match(text)
    if not match or match.group("level") != item["level"]:
        errors.append(f"{name}: invalid identity header")
    else:
        try:
            date.fromisoformat(match.group("updated"))
        except ValueError:
            errors.append(f"{name}: invalid calendar date")
    if "body_sha256" in item:
        body = text.split("---\n", 1)[-1]
        if hashlib.sha256(body.encode()).hexdigest() != item["body_sha256"]:
            errors.append(f"{name}: protected body changed")
    if "\t" in text or re.search(r"[ \t]+$", text, re.M) or "\n\n\n" in text or not text.endswith("\n"):
        errors.append(f"{name}: whitespace")
    headings, titles = [], []
    fence = None
    visible = []
    lines = text.splitlines()
    for number, line in enumerate(lines):
        marker = re.match(r"^(`{3,}|~{3,})(.*)$", line)
        if marker:
            token, language = marker.groups()
            if fence is None:
                fence = token
                if not language.strip():
                    errors.append(f"{name}:{number + 1}: fence language missing")
            elif token[0] == fence[0] and len(token) >= len(fence) and not language.strip():
                fence = None
            continue
        if fence:
            continue
        visible.append(line)
        heading = re.match(r"^(#{1,6}) (.+)$", line)
        if not heading:
            continue
        level = len(heading[1])
        if headings and level > headings[-1] + 1:
            errors.append(f"{name}: skipped heading level")
        if number + 1 >= len(lines) or lines[number + 1] != "":
            errors.append(f"{name}: missing blank after heading")
        headings.append(level)
        if level == 2:
            titles.append(heading[2])
    rules = spec["headings"]
    required = rules.get("required_h2", [])
    if fence or headings.count(1) != 1 or max(headings, default=0) > rules["max_depth"]:
        errors.append(f"{name}: heading depth or unclosed fence")
    if not rules["h2_min"] <= len(titles) <= rules["h2_max"] or headings.count(3) > rules["h3_max"]:
        errors.append(f"{name}: heading count")
    if len(titles) != len(set(titles)) or [title for title in titles if title in required] != required:
        errors.append(f"{name}: required heading order or duplicate heading")
    for target in re.findall(r"\]\(([^)#]+)(?:#[^)]+)?\)", "\n".join(visible)):
        if re.match(r"[a-z]+://", target):
            continue
        linked = (root / name).parent / target
        if not linked.resolve().is_relative_to(root.resolve()) or not linked.is_file():
            errors.append(f"{name}: broken or outside link {target}")
    return errors


def _record_regex(pattern: str) -> re.Pattern:
    """Compile a schema path pattern into a full-match regex for process records."""
    escaped = re.escape(pattern)
    escaped = escaped.replace(r"\{batch_index\}", r"[0-9]+")
    escaped = escaped.replace(r"\{slot\}", r"[a-z0-9_]+")
    escaped = re.sub(r"\\\{[a-z_]+\\\}", r"[a-z][a-z0-9_]*", escaped)
    return re.compile("^" + escaped + "$")


def _record_kinds(schema: dict) -> list[tuple[str, re.Pattern, int, set[str], str | None]]:
    """Describe recognized process and recovery records: kind, path, size cap, keys, schema value."""
    run, execution, publication = schema["run"], schema["execution"], schema["publication"]
    return [
        ("checkpoint", _record_regex(execution["checkpoint_path"]), schema["story"]["process_max_bytes"], set(execution["checkpoint_required"]), execution["checkpoint_schema"]),
        ("guard", _record_regex(execution["guard_path"]), schema["story"]["process_max_bytes"], set(execution["guard_required"]), None),
        ("review", _record_regex(execution["review_path"]), schema["story"]["process_max_bytes"], set(execution["review_record_required"]), None),
        ("journal", _record_regex(publication["journal_path_pattern"]), publication["max_journal_bytes"], set(publication["journal_required"]), publication["journal_schema"]),
        ("commit", _record_regex(publication["commit_marker_path_pattern"]), publication["max_journal_bytes"], set(publication["commit_required"]), publication["commit_schema"]),
        ("run", _record_regex(run["path_pattern"]), run["max_bytes"], set(run["required"]), run["schema_value"]),
    ]


def _process_record_errors(root: Path, schema: dict, assets: dict, actual: set[str]) -> tuple[list[str], set[str]]:
    """Accept only declared record paths and shapes; process directories are not a free zone."""
    errors, recognized = [], set()
    rules = schema["files"]
    process_dir, recovery_dir = rules["process_directory"], rules["recovery_directory"]
    kinds = _record_kinds(schema)
    scoped = {name for name in actual if name.startswith(process_dir + "/") or name.startswith(recovery_dir + "/")}
    process_json = [name for name in scoped if name.startswith(process_dir + "/") and name.endswith(".json")]
    if len(process_json) > schema["run"]["max_records"]:
        errors.append("runtime/runs: process record count cap; archive via explicit maintenance")
    for name in sorted(scoped):
        if name in assets:
            errors.append(f"{name}: process/recovery records must not enter root or domain catalogs")
        if not name.endswith(".json"):
            errors.append(f"{name}: process directory only accepts declared JSON records")
            recognized.add(name)
            continue
        matches = [(kind, limit, keys, value) for kind, pattern, limit, keys, value in kinds if pattern.fullmatch(name)]
        if not matches:
            errors.append(f"{name}: undeclared process record path")
            recognized.add(name)
            continue
        recognized.add(name)
        path = root / name
        if path.stat().st_size > min(limit for _, limit, _, _ in matches):
            errors.append(f"{name}: process record size cap")
            continue
        try:
            record = read_json(path)
        except (OSError, ValueError, TypeError, KeyError):
            errors.append(f"{name}: process record is not strict JSON")
            continue
        if not any(set(record) == keys and (value is None or record.get("schema") == value) for _, _, keys, value in matches):
            errors.append(f"{name}: process record shape")
        elif "run" in {kind for kind, _, _, _ in matches} and all(kind == "run" for kind, _, _, _ in matches):
            if record.get("status") not in schema["run"]["statuses"] or type(record.get("attempts")) is not int or not 0 <= record["attempts"] <= schema["limits"]["repair_limit_max"]:
                errors.append(f"{name}: run record status/attempts")
            elif not isinstance(record.get("baseline"), dict) or len(record["baseline"]) > schema["run"]["max_tracked_files"]:
                errors.append(f"{name}: run baseline invalid")
    return errors, recognized


def placement_errors(root: Path, registry: dict, schema: dict, assets: dict) -> list[str]:
    """Reject legal names in the wrong class, directory, or registration plane."""
    errors = []
    rules = schema["files"]
    code_dir, test_dir = rules["code_directory"], rules["test_directory"]
    suffixes = tuple(rules["managed_suffixes"])
    actual = {path.relative_to(root).as_posix() for suffix in ("*" + item for item in suffixes) for path in root.rglob(suffix) if path.is_file() and ".git" not in path.parts}
    protocol_errors, recognized = _process_record_errors(root, schema, assets, actual)
    errors.extend(protocol_errors)
    registered = {name for name in assets if name.endswith(suffixes)}
    if actual - recognized != registered:
        errors.append(f"registry: unregistered or missing managed file {sorted((actual - recognized) ^ registered)}")
    path_types = rules["path_types"]
    for name, kind in path_types.items():
        if assets.get(name, {}).get("type") != kind:
            errors.append(f"{name}: bound type must be {kind}")
    bound = {kind: {path for path, item in path_types.items() if item == kind} for kind in set(path_types.values())}
    root_paths = {row["path"] for row in registry["managed_assets"]}
    for domain, path in registry["catalogs"].items():
        if assets.get(path, {}).get("type") != rules["domain_catalog_type"] or path != f"{domain}/{rules['domain_catalog_name']}":
            errors.append(f"{path}: domain catalog type/path mismatch")
    for name, item in assets.items():
        kind = item["type"]
        stem = Path(name).stem
        if kind in bound and name not in bound[kind]:
            errors.append(f"{name}: type {kind} is reserved for {sorted(bound[kind])}")
        if kind == rules["code_type"]:
            if not name.startswith(code_dir + "/") or name.startswith(test_dir + "/") or stem.startswith(rules["test_prefix"]):
                errors.append(f"{name}: production module must live in {code_dir}/ and not use the test prefix")
        elif kind == rules["test_type"]:
            if not name.startswith(test_dir + "/") or not stem.startswith(rules["test_prefix"]):
                errors.append(f"{name}: test module must live in {test_dir}/ and start with {rules['test_prefix']}")
        elif kind in rules["content_types"] and name.split("/")[0] not in registry["catalogs"]:
            errors.append(f"{name}: content instance outside a catalogued domain")
        if kind in rules["content_types"] and stem == "index":
            errors.append(f"{name}: content instance cannot use the index stem")
        families = [row for row in registry["families"] if family_regex(row["path_pattern"]).fullmatch(name)]
        if len(families) == 1 and families[0]["type"] == kind and "catalog" in families[0]:
            catalog = families[0]["catalog"]
            if name in root_paths:
                errors.append(f"{name}: family instance belongs in {catalog}/assets.json, not the root registry")
            elif not name.startswith(catalog + "/"):
                errors.append(f"{name}: family/domain mismatch")
    return errors


def check(root: Path, registry: dict, schema: dict, assets: dict, overrides: dict | None = None) -> list[str]:
    """Validate an actual workspace or a proposed generated-index view, without writes."""
    errors, texts = [], {}
    errors.extend(placement_errors(root, registry, schema, assets))
    python_paths = {name for name in assets if name.endswith(".py")}
    modules = {Path(name).stem for name in python_paths}
    entry_paths = [item["path"] for item in registry["executables"]]
    if len(entry_paths) != len(set(entry_paths)):
        errors.append("registry: duplicate executable")
    for executable in registry["executables"]:
        if executable["path"] not in python_paths or any(path not in python_paths or assets[path]["type"] != "test" for path in executable["tests"]):
            errors.append("registry: invalid executable/test reference")
    for name, item in assets.items():
        if not safe_path(root, name) or not (root / name).is_file():
            errors.append(f"{name}: missing or unsafe path")
            continue
        text = overrides[name] if overrides and name in overrides else (root / name).read_text(encoding="utf-8")
        texts[name] = text
        if item["type"] not in schema["types"] or item["level"] not in registry["levels"] or item["authority"] not in registry["authority_values"]:
            errors.append(f"{name}: unknown type or identity")
            continue
        spec = schema["types"][item["type"]]
        if "max_chars" in item and (not item.get("budget_reason") or item["max_chars"] > spec["max_chars"]):
            errors.append(f"{name}: budget override cannot increase type limit")
        if name.endswith(".md"):
            errors.extend(markdown_errors(name, text, item, schema, root))
        elif len(text) > spec["max_chars"]:
            errors.append(f"{name}: character limit")
        if name.endswith(".py"):
            try:
                tree = ast.parse(text, filename=name)
                if not re.fullmatch(schema["naming"]["python_stem_pattern"], Path(name).stem):
                    errors.append(f"{name}: invalid Python filename")
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
                        args = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
                        if node.name != "setUp" and not re.fullmatch(schema["naming"]["python_stem_pattern"], node.name):
                            errors.append(f"{name}:{node.lineno}: invalid function name")
                        if node.returns is None or not ast.get_docstring(node) or any(arg.annotation is None for arg in args if arg.arg not in {"self", "cls"}):
                            errors.append(f"{name}:{node.lineno}: public interface lacks types/docstring")
                    imports = [alias.name.split('.')[0] for alias in node.names] if isinstance(node, ast.Import) else [(node.module or '').split('.')[0]] if isinstance(node, ast.ImportFrom) else []
                    if any(module not in sys.stdlib_module_names and module not in modules for module in imports):
                        errors.append(f"{name}: undeclared dependency")
                if any(isinstance(node, ast.If) and "__name__" in ast.unparse(node.test) for node in tree.body) and name not in entry_paths:
                    errors.append(f"{name}: unregistered executable")
            except SyntaxError:
                errors.append(f"{name}: invalid Python syntax")
        family_types = set(schema["files"]["content_types"]) | {"stage", "machine_process"}
        if item["type"] in family_types and not name.startswith("experiments/"):
            families = [row for row in registry["families"] if family_regex(row["path_pattern"]).fullmatch(name)]
            if len(families) != 1 or families[0]["type"] != item["type"] or families[0]["level"] != item["level"]:
                errors.append(f"{name}: file family identity mismatch")
    for name, group in registry["read_groups"].items():
        if any(path not in assets for path in group["members"]):
            errors.append(f"{name}: unknown read group member")
        elif sum(len(texts.get(path, "")) for path in group["members"] if assets[path]["type"] not in {"prose", "candidate"}) > group["control_max_chars"]:
            errors.append(f"{name}: read group budget")
    current = read_json(root / "current.json")
    if set(current) != set(schema["current"]["required"]) or current.get("schema") != schema["current"]["schema_value"] or current.get("status") not in schema["current"]["status_values"]:
        errors.append("current.json: schema mismatch")
    elif current["entry"] not in assets or current["read_group"] not in registry["read_groups"] or (current["status"] == "blocked") != (current["blocker"] is not None):
        errors.append("current.json: invalid entry or blocker")
    pipeline = load_pipeline(root, schema)
    expanded = dict(registry, managed_assets=list(assets.values()))
    errors.extend(pipeline_errors(pipeline, schema, expanded))
    stage_ids = {row["id"] for row in pipeline["stages"]}
    if current.get("stage") not in {schema["pipeline"]["control_stage"], *stage_ids} or (current.get("stage") == schema["pipeline"]["control_stage"] and current.get("unit_id") != schema["pipeline"]["none_token"]):
        errors.append("current.json: stage/unit mismatch")
    catalog = read_json(root / "book/catalog.json")
    if set(catalog) != set(schema["catalog"]["required"]) or catalog.get("schema") != "experience_lab.book_catalog.v1" or not isinstance(catalog.get("entries"), list):
        errors.append("book/catalog.json: invalid catalog")
    else:
        seen_ids, seen_orders, seen_paths = set(), set(), set()
        for row in catalog["entries"]:
            if not isinstance(row, dict) or set(row) != set(schema["catalog"]["entry_required"]) or not isinstance(row.get("chapter_id"), str) or type(row.get("order")) is not int or row["order"] < 1 or not isinstance(row.get("path"), str):
                errors.append("book/catalog.json: invalid entry")
                continue
            if row["chapter_id"] in seen_ids or row["order"] in seen_orders or row["path"] in seen_paths or assets.get(row["path"], {}).get("authority") != "formal" or row["path"] != schema["catalog"]["path_pattern"].replace("{chapter_id}", row["chapter_id"]):
                errors.append("book/catalog.json: duplicate or unregistered identity")
            seen_ids.add(row["chapter_id"]); seen_orders.add(row["order"]); seen_paths.add(row["path"])
    index_paths = {row["path"] for row in registry["indexes"]}
    if index_paths != {name for name, item in assets.items() if item["type"] == "index"}:
        errors.append("registry: index registration mismatch")
    for index in registry["indexes"]:
        if str(Path(index["path"]).parent).replace("\\", "/") != index["directory"] or any(str(Path(child).parent.parent).replace("\\", "/") != index["directory"] or child not in index_paths for child in index["children"]):
            errors.append(f"{index['path']}: invalid direct-child index")
    try:
        proposals = index_proposals(registry, assets, texts)
        errors.extend(f"{name}: stale generated index" for name, text in proposals.items() if texts[name] != text)
    except (KeyError, ValueError) as exc:
        errors.append(str(exc))
    return errors

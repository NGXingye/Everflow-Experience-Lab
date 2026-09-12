"""Public runtime entry: strict loading, bounded task operations and explicit writes."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from catalogs import resolve
from contract_schema import parse_json, read_json, validate_registry, validate_schema
from durable import snapshot
from hygiene import check, index_proposals, safe_path, template
from pipeline import load_pipeline, pipeline_errors
from task_run import act, compile_pack, load_record, prepare, record_path
from story_run import dispatch
from git_run import dispatch as git_dispatch

ROOT = Path(__file__).resolve().parents[1]


def report(code: str, path: str, location: str, action: str) -> None:
    """Emit one structured error without mutating any control state."""
    print(json.dumps(dict(code=code, path=path, location=location, action=action), ensure_ascii=False))


def load(root: Path) -> tuple[dict, dict, dict, dict, dict]:
    """Load authorities and resolved domain assets, refusing invalid registry shapes."""
    registry = read_json(root / "registry.json")
    if not safe_path(root, registry.get("document_schema")):
        raise ValueError("unsafe or missing schema")
    schema = read_json(root / registry["document_schema"])
    validate_schema(schema)
    issues = validate_registry(registry, schema)
    if issues:
        raise RuntimeError("; ".join(issues))
    assets, _ = resolve(root, registry, schema)
    current = read_json(root / "current.json")
    if set(current) != set(schema["current"]["required"]) or current.get("schema") != schema["current"]["schema_value"] or current.get("status") not in schema["current"]["status_values"]:
        raise ValueError("current schema mismatch")
    if (current["status"] == "blocked") != (current["blocker"] is not None):
        raise ValueError("current blocker/status mismatch")
    pipeline = load_pipeline(root, schema)
    errors = pipeline_errors(pipeline, schema, dict(registry, managed_assets=list(assets.values())))
    if errors:
        raise RuntimeError("; ".join(errors))
    return registry, schema, assets, current, pipeline


def replace_bytes(path: Path, value: bytes) -> None:
    """Replace one file through a same-directory temporary with cleanup on failure."""
    descriptor, temporary = tempfile.mkstemp(prefix=".index_", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(value)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def sync(root: Path, registry: dict, schema: dict, assets: dict) -> None:
    """Preflight the complete proposed view; rollback owned writes on an ordinary failure."""
    texts, originals = {}, {}
    for index in registry["indexes"]:
        name = index["path"]
        if not safe_path(root, name):
            raise ValueError("unsafe index")
        originals[name] = (root / name).read_bytes()
        texts[name] = originals[name].decode("utf-8").replace("\r\n", "\n")
    proposals = index_proposals(registry, assets, texts)
    errors = check(root, registry, schema, assets, proposals)
    if errors:
        raise ValueError("; ".join(errors))
    written = []
    try:
        for name, text in proposals.items():
            if (root / name).read_bytes() != originals[name]:
                raise ValueError("concurrent index change")
            if text != texts[name]:
                replace_bytes(root / name, text.encode())
                written.append(name)
    except (OSError, ValueError) as exc:
        recovery = []
        for name in reversed(written):
            try:
                if (root / name).read_bytes() != proposals[name].encode():
                    recovery.append(f"{name}: concurrent edit retained")
                else:
                    replace_bytes(root / name, originals[name])
                    recovery.append(f"{name}: restored")
            except OSError:
                recovery.append(f"{name}: manual recovery required")
        raise ValueError(f"sync stopped: {exc}; {recovery}") from exc


def main() -> int:
    """Dispatch read-only commands or explicitly requested runtime mutations."""
    parser = argparse.ArgumentParser()
    commands = parser.add_mutually_exclusive_group()
    for name in ("signal", "check-stage", "sync-indexes", "prepare", "submit", "apply"):
        commands.add_argument("--" + name, action="store_true")
    commands.add_argument("--show-template")
    commands.add_argument("--lookup")
    commands.add_argument("--group")
    commands.add_argument("--story-action", help="parent story operation; stage is authorized by current")
    commands.add_argument("--git-action", help="parent git operation; classified module commit, never config or push")
    parser.add_argument("--request-json", help="bounded parent-controlled JSON object; writer never fills these fields")
    parser.add_argument("--pack-id", help="exact identity returned by prepare; required for submit/apply")
    args = parser.parse_args()
    writing = args.sync_indexes or args.prepare or args.submit or args.apply or bool(args.story_action) or args.git_action in {"init", "commit", "snapshot"}
    try:
        registry, schema, assets, current, pipeline = load(ROOT)
        if args.git_action:
            if args.git_action in {"commit", "snapshot"}:
                if args.request_json is None or len(args.request_json.encode()) > schema["story"]["process_max_bytes"]:
                    raise ValueError("bounded explicit request JSON required")
                request = parse_json(args.request_json)
            elif args.request_json:
                request = parse_json(args.request_json)
                if len(args.request_json.encode()) > schema["story"]["process_max_bytes"]:
                    raise ValueError("bounded explicit request JSON required")
            else:
                request = {}
            payload = git_dispatch(ROOT, schema, args.git_action, request)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        if args.story_action:
            if args.request_json is None or len(args.request_json.encode()) > schema["story"]["process_max_bytes"]:
                raise ValueError("bounded explicit request JSON required")
            request = parse_json(args.request_json)
            payload = dispatch(ROOT, registry, schema, assets, current, args.story_action, request)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        if args.sync_indexes:
            sync(ROOT, registry, schema, assets)
            print("HYGIENE: PASS; READER_VERDICT: NOT_ASSESSED")
            return 0
        if args.show_template:
            print(template(schema, args.show_template), end="")
            return 0
        if args.lookup or args.group:
            value = assets.get(args.lookup) if args.lookup else registry["read_groups"].get(args.group)
            if value is None and args.lookup:
                value = next((row for row in registry["families"] if row["id"] == args.lookup), None)
            if value is None:
                raise ValueError("unknown lookup/group")
            print(json.dumps(value, ensure_ascii=False, indent=2))
            return 0
        if args.prepare:
            issues = check(ROOT, registry, schema, assets)
            if issues:
                raise ValueError("; ".join(issues))
            payload = prepare(ROOT, registry, schema, assets, current, pipeline)
        elif args.submit or args.apply:
            if current["stage"] == schema["pipeline"]["control_stage"]:
                raise ValueError("not a production stage; zero pointer writes")
            payload = act(ROOT, schema, assets, current, "submit" if args.submit else "apply", args.pack_id)
        elif args.signal or args.check_stage:
            if current["stage"] not in {"task", schema["pipeline"]["control_stage"]}:
                print(json.dumps({"result": "NEEDS_INPUT", "code": "story_operation_required", "stage": current["stage"], "unit_id": current["unit_id"], "parent_actions": [key for key, stages in schema["execution"]["action_stages"].items() if current["stage"] in stages], "write_set": []}, ensure_ascii=False))
                return 0
            payload = compile_pack(ROOT, registry, schema, assets, current, pipeline)
            if payload["result"] == "PACK_READY":
                path = record_path(ROOT, schema, current)
                if path.exists():
                    record = load_record(path, schema)
                    if record["status"] in {"applied", "stopped"} or snapshot(ROOT, schema, record["write_path"]) != record["baseline"]:
                        raise ValueError("run is terminal or stale; cannot silently rebox")
                    if args.check_stage:
                        payload = act(ROOT, schema, assets, current, "check", None)
                elif args.check_stage:
                    payload = {"result": "NEEDS_INPUT", "code": "prepare_required", "write_set": []}
        else:
            errors = check(ROOT, registry, schema, assets)
            for error in errors:
                name, _, detail = error.partition(":")
                report("validation_error", name, "structure", detail or error)
            print("HYGIENE:", "FAIL" if errors else "PASS", "; READER_VERDICT: NOT_ASSESSED")
            return 3 if errors else 0
        if payload["result"] in {"BLOCKED", "GATE_REJECT"}:
            payload.setdefault("code", "gate_rejected")
            payload.setdefault("path", "workspace")
            payload.setdefault("location", "task_gate")
            payload.setdefault("action", "退回问题所属方；只在授权写集内修复，次数用尽停止")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return (4 if writing else 3) if payload["result"] in {"BLOCKED", "GATE_REJECT"} else 0
    except RuntimeError as exc:
        report("registry_contract", "registry.json", "fields", str(exc))
        return 4 if writing else 3
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        report("input_contract", "workspace", "runtime", f"停止；明确修复，不加预算或默认值：{exc}")
        return 4 if writing else 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())

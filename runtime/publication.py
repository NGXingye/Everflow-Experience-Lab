"""Durable, explicitly authorized promotion of reviewed candidate chapters."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path

import story_pipeline
from contract_schema import family_regex, parse_json, read_json
from hygiene import markdown_errors
from durable import atomic_json, locked
from catalogs import resolve


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _spec(schema: dict) -> dict:
    """Return the complete publication contract; policy is never defaulted in code."""
    value = schema.get("publication")
    required = {"journal_directory", "journal_path_pattern", "commit_marker_path_pattern",
                "continuity_path_pattern", "catalog_path", "chapter_family", "max_journal_bytes",
                "max_catalog_entries", "journal_schema", "commit_schema",
                "journal_required", "commit_required"}
    if not isinstance(value, dict) or not required <= set(value):
        raise ValueError("publication_schema_missing")
    return value


def _relative(root: Path, name: str) -> Path:
    """Resolve a contract-relative path while rejecting traversal and absolute names."""
    if not isinstance(name, str) or not name or Path(name).is_absolute() or "\\" in name or ":" in name or ".." in Path(name).parts:
        raise ValueError("publication_unsafe_path")
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("publication_unsafe_path")
    return path


def _path(root: Path, pattern: str, unit_id: str) -> Path:
    return _relative(root, pattern.replace("{unit_id}", unit_id))


def _read_json(path: Path) -> dict:
    try:
        value = read_json(path)
    except (OSError, ValueError) as exc:
        raise ValueError(f"publication_json_invalid:{path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"publication_json_invalid:{path}")
    return value


def _atomic_bytes(path: Path, value: bytes) -> None:
    """Atomically replace one byte file after its parent has been explicitly selected."""
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".publication_", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _catalog_entry(chapter_id: str, order: int, path: str) -> dict:
    return {"chapter_id": chapter_id, "order": order, "path": path}


def _asset_entry(family: dict, chapter_id: str, path: str) -> dict:
    return {"path": path, "type": family["type"], "owner": f"{family['owner_role']}__{chapter_id}",
            "level": family["level"], "authority": "formal", "lifecycle": "accepted",
            "purpose": family["purpose"]}


def _json_bytes(value: dict, maximum: int) -> bytes:
    """Encode a generated JSON object and reject its declared machine-file budget before writing."""
    result = (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    if len(result.decode("utf-8")) > maximum:
        raise ValueError("publication_json_budget")
    return result


def _encoded(value: bytes | None) -> str | None:
    return None if value is None else base64.b64encode(value).decode("ascii")


def _targets(root: Path, changes: list[tuple[Path, bytes]]) -> list[dict]:
    result = []
    for path, after in changes:
        before = path.read_bytes() if path.exists() else None
        result.append({"path": path.relative_to(root).as_posix(), "before_b64": _encoded(before),
                       "after_b64": _encoded(after), "after_hash": _digest(after)})
    return result


def _validate_journal(root: Path, registry: dict, schema: dict, spec: dict, journal: dict) -> None:
    if set(journal) != set(spec["journal_required"]) or journal.get("schema") != spec["journal_schema"]:
        raise ValueError("publication_journal_shape")
    if journal.get("state") not in {"prepared", "applying", "recovered", "committed"} or not isinstance(journal.get("targets"), list):
        raise ValueError("publication_journal_state")
    if journal.get("unit_id") is None or not isinstance(journal.get("unit_id"), str):
        raise ValueError("publication_journal_unit")
    names = set()
    decoded = {}
    for target in journal["targets"]:
        if not isinstance(target, dict) or set(target) != {"path", "before_b64", "after_b64", "after_hash"}:
            raise ValueError("publication_journal_target")
        path = _relative(root, target["path"])
        if target["path"] in names or not isinstance(target["after_hash"], str):
            raise ValueError("publication_journal_duplicate")
        names.add(target["path"])
        try:
            after = base64.b64decode(target["after_b64"], validate=True)
            before = None if target["before_b64"] is None else base64.b64decode(target["before_b64"], validate=True)
        except (TypeError, ValueError) as exc:
            raise ValueError("publication_journal_base64") from exc
        if _digest(after) != target["after_hash"]:
            raise ValueError("publication_journal_hash")
        decoded[target["path"]] = (before, after)
    catalog_name = spec["catalog_path"]
    book_name, continuity_name = registry["catalogs"]["book"], registry["catalogs"]["continuity"]
    continuity_path = _path(root, spec["continuity_path_pattern"], journal["unit_id"]).relative_to(root).as_posix()
    if {catalog_name, book_name, continuity_name, continuity_path} - names:
        raise ValueError("publication_journal_missing_target")
    catalog_before, catalog_after = decoded[catalog_name]
    if catalog_before is None:
        raise ValueError("publication_journal_catalog_preimage")
    before_entries = _read_json_bytes(catalog_before).get("entries")
    after_entries = _read_json_bytes(catalog_after).get("entries")
    if not isinstance(before_entries, list) or not isinstance(after_entries, list) or after_entries[:len(before_entries)] != before_entries:
        raise ValueError("publication_journal_catalog_append")
    family = next((row for row in registry["families"] if row.get("id") == spec["chapter_family"]), None)
    expected = {row.get("path") for row in after_entries[len(before_entries):] if isinstance(row, dict)}
    if not isinstance(family, dict) or not expected or any(not isinstance(name, str) or _relative(root, name).relative_to(root).as_posix() != name or not family_regex(family["path_pattern"]).fullmatch(name) for name in expected):
        raise ValueError("publication_journal_chapter_route")
    if names != {catalog_name, book_name, continuity_name, continuity_path, *expected}:
        raise ValueError("publication_journal_target_scope")


def _read_json_bytes(value: bytes) -> dict:
    """Parse journal-contained JSON with the same strict duplicate-key grammar as files."""
    return parse_json(value.decode("utf-8"))


def _preflight(root: Path, targets: list[dict]) -> None:
    """Reject an entire operation before writes when any target contains unknown user content."""
    for target in targets:
        path = _relative(root, target["path"])
        actual = path.read_bytes() if path.exists() else None
        before = None if target["before_b64"] is None else base64.b64decode(target["before_b64"])
        after = base64.b64decode(target["after_b64"])
        if actual not in {before, after}:
            raise ValueError("publication_concurrent_change_no_write")


def _restore(root: Path, journal: dict) -> None:
    """Restore all journaled preimages, including deletion of newly-created targets."""
    _preflight(root, journal["targets"])
    for target in reversed(journal["targets"]):
        _preflight(root, [target])
        path = _relative(root, target["path"])
        before = target["before_b64"]
        current = path.read_bytes() if path.exists() else None
        if before is None:
            if current is not None:
                path.unlink()
        elif current != base64.b64decode(before):
            _atomic_bytes(path, base64.b64decode(before))


def _commit_matches(root: Path, journal: dict) -> bool:
    return all((path := _relative(root, row["path"])).is_file() and _digest(path.read_bytes()) == row["after_hash"] for row in journal["targets"])


def _publication_paths(root: Path, registry: dict, schema: dict, unit_id: str) -> tuple[dict, Path, Path]:
    spec = _spec(schema)
    journal = _path(root, spec["journal_path_pattern"], unit_id)
    marker = _path(root, spec["commit_marker_path_pattern"], unit_id)
    expected_directory = _relative(root, spec["journal_directory"])
    if journal.parent != expected_directory or marker.parent != expected_directory:
        raise ValueError("publication_journal_route")
    if not isinstance(registry.get("catalogs", {}).get("book"), str) or not isinstance(registry.get("catalogs", {}).get("continuity"), str):
        raise ValueError("publication_catalog_route")
    return spec, journal, marker


def _build_changes(root: Path, registry: dict, schema: dict, assets: dict, package: dict, acceptance: dict, manifest: dict) -> list[tuple[Path, bytes]]:
    spec = _spec(schema)
    chapters = package.get("cold_read", {}).get("chapters")
    if not isinstance(chapters, list) or not 1 <= len(chapters) <= schema["story"]["unit_max_chapters"]:
        raise ValueError("publication_chapter_count")
    family = next((row for row in registry.get("families", []) if row.get("id") == spec["chapter_family"]), None)
    continuity_family = next((row for row in registry.get("families", []) if row.get("id") == "continuity.snapshot"), None)
    if not isinstance(family, dict) or family.get("type") != "prose" or not isinstance(continuity_family, dict) or continuity_family.get("path_pattern") != spec["continuity_path_pattern"]:
        raise ValueError("publication_chapter_family")
    candidates = acceptance["candidate_chapters"]
    if [row.get("path") for row in chapters] != [row.get("path") for row in candidates]:
        raise ValueError("publication_candidate_order")
    catalog_path = _relative(root, spec["catalog_path"])
    catalog = _read_json(catalog_path)
    if set(catalog) != set(schema["catalog"]["required"]) or catalog.get("schema") != "experience_lab.book_catalog.v1" or not isinstance(catalog.get("entries"), list):
        raise ValueError("publication_catalog_shape")
    book_path = _relative(root, registry["catalogs"]["book"])
    continuity_assets_path = _relative(root, registry["catalogs"]["continuity"])
    book_assets, continuity_assets = _read_json(book_path), _read_json(continuity_assets_path)
    domain_schema = schema["domain"]["schema_value"]
    if book_assets.get("schema") != domain_schema or book_assets.get("domain") != "book" or not isinstance(book_assets.get("entries"), list) or not isinstance(book_assets.get("shards"), list):
        raise ValueError("publication_book_assets_shape")
    if continuity_assets.get("schema") != domain_schema or continuity_assets.get("domain") != "continuity" or not isinstance(continuity_assets.get("entries"), list) or not isinstance(continuity_assets.get("shards"), list):
        raise ValueError("publication_continuity_assets_shape")
    if len(catalog["entries"]) + len(chapters) > spec["max_catalog_entries"] or len(book_assets["entries"]) + len(chapters) > schema["domain"]["max_entries"]:
        raise ValueError("publication_capacity_split_or_archive")
    changes: list[tuple[Path, bytes]] = []
    new_catalog, new_book = list(catalog["entries"]), list(book_assets["entries"])
    seen = {row.get("chapter_id") for row in catalog["entries"]} | {row.get("path") for row in catalog["entries"]}
    formal_by_candidate: dict[str, str] = {}
    for offset, (chapter, candidate) in enumerate(zip(chapters, candidates), start=1):
        chapter_id, source, candidate_hash = chapter.get("chapter_id"), chapter.get("path"), candidate.get("candidate_hash")
        if not isinstance(chapter_id, str) or not isinstance(source, str) or not isinstance(candidate_hash, str) or chapter.get("hash") != candidate_hash:
            raise ValueError("publication_candidate_binding")
        source_path = _relative(root, source)
        source_bytes = source_path.read_bytes()
        if _digest(source_bytes) != candidate_hash or len(source_bytes.decode("utf-8")) > schema["types"]["prose"]["max_chars"]:
            raise ValueError("publication_candidate_stale_or_limit")
        source_asset = assets.get(source)
        if not isinstance(source_asset, dict) or markdown_errors(source, source_bytes.decode("utf-8").replace("\r\n", "\n"), source_asset, schema, root):
            raise ValueError("publication_candidate_markdown")
        formal_name = family["path_pattern"].replace("{chapter_id}", chapter_id)
        formal_path = _relative(root, formal_name)
        if formal_path.exists() or chapter_id in seen or formal_name in seen:
            raise ValueError("publication_formal_chapter_exists")
        seen.update({chapter_id, formal_name})
        formal_by_candidate[source] = formal_name
        changes.append((formal_path, source_bytes))
        if markdown_errors(formal_name, source_bytes.decode("utf-8").replace("\r\n", "\n"), _asset_entry(family, chapter_id, formal_name), schema, root):
            raise ValueError("publication_formal_markdown")
        new_catalog.append(_catalog_entry(chapter_id, len(catalog["entries"]) + offset, formal_name))
        new_book.append(_asset_entry(family, chapter_id, formal_name))
    continuity_path = _path(root, spec["continuity_path_pattern"], acceptance["unit_id"])
    if continuity_path.exists() or len(continuity_assets["entries"]) >= schema["domain"]["max_entries"]:
        raise ValueError("publication_continuity_exists_or_capacity")
    snapshot = dict(manifest, publication_body_hash=acceptance["body_hash"])
    snapshot["facts"] = [dict(fact, chapter_path=formal_by_candidate.get(fact["chapter_path"], fact["chapter_path"])) for fact in manifest["facts"]]
    if any(fact["chapter_path"] not in formal_by_candidate.values() for fact in snapshot["facts"]):
        raise ValueError("publication_continuity_not_formal")
    new_continuity = list(continuity_assets["entries"])
    new_continuity.append(_asset_entry(continuity_family, acceptance["unit_id"], continuity_path.relative_to(root).as_posix()))
    catalog_limit = assets.get(spec["catalog_path"], {}).get("max_chars", schema["types"][assets[spec["catalog_path"]]["type"]]["max_chars"])
    book_limit = assets.get(registry["catalogs"]["book"], {}).get("max_chars", schema["types"][assets[registry["catalogs"]["book"]]["type"]]["max_chars"])
    continuity_limit = assets.get(registry["catalogs"]["continuity"], {}).get("max_chars", schema["types"][assets[registry["catalogs"]["continuity"]]["type"]]["max_chars"])
    changes.extend([(catalog_path, _json_bytes(dict(catalog, entries=new_catalog), catalog_limit)),
                    (book_path, _json_bytes(dict(book_assets, entries=new_book), book_limit)),
                    (continuity_path, _json_bytes(snapshot, schema["types"][continuity_family["type"]]["max_chars"])),
                    (continuity_assets_path, _json_bytes(dict(continuity_assets, entries=new_continuity), continuity_limit))])
    return changes


def recover_publication(root: Path, registry: dict, schema: dict, assets: dict, unit_id: str) -> dict:
    """Explicitly restore a noncommitted publication journal after a crash; never guesses a retry."""
    spec, journal_path, marker_path = _publication_paths(root, registry, schema, unit_id)
    with locked(root, schema):
        if not journal_path.is_file():
            raise ValueError("publication_journal_missing")
        if journal_path.stat().st_size > spec["max_journal_bytes"]:
            raise ValueError("publication_journal_capacity")
        journal = _read_json(journal_path)
        if journal.get("unit_id") != unit_id:
            raise ValueError("publication_journal_unit_mismatch")
        _validate_journal(root, registry, schema, spec, journal)
        if journal["state"] == "committed":
            read_published_context(root, registry, schema, unit_id)
            return {"result": "PUBLISHED", "unit_id": unit_id, "recovered": False}
        if marker_path.is_file() and _commit_matches(root, journal):
            journal["state"] = "committed"
            atomic_json(journal_path, journal)
            read_published_context(root, registry, schema, unit_id)
            return {"result": "PUBLISHED", "unit_id": unit_id, "recovered": False}
        if marker_path.exists():
            raise ValueError("publication_unknown_marker_requires_manual_review")
        _restore(root, journal)
        journal["state"] = "recovered"
        atomic_json(journal_path, journal)
        if marker_path.exists():
            marker_path.unlink()
        return {"result": "RECOVERED", "unit_id": unit_id, "recovered": True}


def publish_unit(root: Path, registry: dict, schema: dict, assets: dict, package: dict, decision: dict, confirmation: bool, delta: dict) -> dict:
    """Atomically journal and publish an accepted unit without changing ``current`` or permitting overwrite."""
    acceptance = story_pipeline.prepare_acceptance(package, decision, confirmation, delta, registry, schema)
    manifest = story_pipeline.build_continuity_manifest(root, registry, schema, acceptance, delta)
    unit_id = acceptance["unit_id"]
    spec, journal_path, marker_path = _publication_paths(root, registry, schema, unit_id)
    with locked(root, schema):
        changes = _build_changes(root, registry, schema, assets, package, acceptance, manifest)
        journal = {"schema": spec["journal_schema"], "unit_id": unit_id, "body_hash": acceptance["body_hash"], "state": "prepared", "targets": _targets(root, changes), "created_at": "explicit_runtime_call"}
        _validate_journal(root, registry, schema, spec, journal)
        if len(json.dumps(journal, ensure_ascii=False).encode()) > spec["max_journal_bytes"]:
            raise ValueError("publication_journal_capacity")
        marker = {"schema": spec["commit_schema"], "unit_id": unit_id, "body_hash": acceptance["body_hash"], "catalog_hash": _digest(next(data for path, data in changes if path == _relative(root, spec["catalog_path"]))), "assets_hash": _digest(next(data for path, data in changes if path == _relative(root, registry["catalogs"]["book"]))), "continuity_hash": _digest(next(data for path, data in changes if path == _path(root, spec["continuity_path_pattern"], unit_id))), "chapter_hashes": {chapter["chapter_id"]: candidate["candidate_hash"] for chapter, candidate in zip(package["cold_read"]["chapters"], acceptance["candidate_chapters"])}}
        if set(marker) != set(spec["commit_required"]):
            raise ValueError("publication_commit_shape")
        if marker_path.is_file():
            existing = _read_json(marker_path)
            if existing == marker and _commit_matches(root, {"targets": _targets(root, changes)}):
                return {"result": "PUBLISHED", "unit_id": unit_id, "idempotent": True}
            raise ValueError("publication_marker_exists")
        if journal_path.exists():
            old = _read_json(journal_path)
            _validate_journal(root, registry, schema, spec, old)
            if old.get("state") != "recovered" or old.get("unit_id") != unit_id or old.get("body_hash") != acceptance["body_hash"]:
                raise ValueError("publication_recover_required")
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(journal_path, journal)
        journal["state"] = "applying"
        atomic_json(journal_path, journal)
        try:
            _preflight(root, journal["targets"])
            for target in journal["targets"]:
                path = _relative(root, target["path"])
                before = None if target["before_b64"] is None else base64.b64decode(target["before_b64"])
                actual = path.read_bytes() if path.exists() else None
                if actual != before:
                    raise ValueError("publication_compare_and_swap")
                _atomic_bytes(path, base64.b64decode(target["after_b64"]))
            atomic_json(marker_path, marker)
            journal["state"] = "committed"
            atomic_json(journal_path, journal)
        except Exception as exc:
            try:
                _restore(root, journal)
                journal["state"] = "recovered"
                atomic_json(journal_path, journal)
            except Exception as rollback:
                raise RuntimeError("publication_rollback_failed_preserved_for_recovery") from rollback
            if marker_path.exists() and _read_json(marker_path) == marker:
                marker_path.unlink()
            raise exc
    return {"result": "PUBLISHED", "unit_id": unit_id, "body_hash": acceptance["body_hash"], "current_write": False}


def read_published_context(root: Path, registry: dict, schema: dict, unit_id: str) -> dict:
    """Read a committed, hash-verified snapshot for a next unit; never accepts a proposal or partial sync."""
    spec, journal_path, marker_path = _publication_paths(root, registry, schema, unit_id)
    if not journal_path.is_file() or not marker_path.is_file():
        raise ValueError("published_context_missing_commit")
    if journal_path.stat().st_size > spec["max_journal_bytes"]:
        raise ValueError("publication_journal_capacity")
    journal, marker = _read_json(journal_path), _read_json(marker_path)
    _validate_journal(root, registry, schema, spec, journal)
    if journal.get("state") != "committed" or set(marker) != set(spec["commit_required"]) or marker.get("schema") != spec["commit_schema"] or marker.get("unit_id") != unit_id or marker.get("body_hash") != journal.get("body_hash"):
        raise ValueError("published_context_not_synchronized")
    catalog = _read_json(_relative(root, spec["catalog_path"]))
    family = next((row for row in registry.get("families", []) if row.get("id") == spec["chapter_family"]), None)
    if not isinstance(family, dict) or not isinstance(marker.get("chapter_hashes"), dict):
        raise ValueError("published_context_identity")
    entries = {row.get("chapter_id"): row for row in catalog.get("entries", []) if isinstance(row, dict)}
    catalog_target = next(row for row in journal["targets"] if row["path"] == spec["catalog_path"])
    recorded_entries = _read_json_bytes(base64.b64decode(catalog_target["after_b64"]))["entries"]
    if catalog["entries"][:len(recorded_entries)] != recorded_entries:
        raise ValueError("published_context_catalog_history_changed")
    formal_assets, _ = resolve(root, registry, schema, {"book", "continuity"})
    for chapter_id, digest in marker["chapter_hashes"].items():
        path = family["path_pattern"].replace("{chapter_id}", chapter_id)
        if entries.get(chapter_id, {}).get("path") != path or formal_assets.get(path, {}).get("authority") != "formal" or formal_assets.get(path, {}).get("lifecycle") != "accepted" or not _relative(root, path).is_file() or _digest(_relative(root, path).read_bytes()) != digest:
            raise ValueError("published_context_chapter_changed")
    continuity_path = _path(root, spec["continuity_path_pattern"], unit_id)
    continuity_name = continuity_path.relative_to(root).as_posix()
    if formal_assets.get(continuity_name, {}).get("authority") != "formal" or formal_assets.get(continuity_name, {}).get("lifecycle") != "accepted" or not continuity_path.is_file() or _digest(continuity_path.read_bytes()) != marker.get("continuity_hash"):
        raise ValueError("published_context_continuity_changed")
    snapshot = _read_json(continuity_path)
    if snapshot.get("result") != "CONTINUITY_READY" or snapshot.get("body_hash") != marker["body_hash"]:
        raise ValueError("published_context_continuity_invalid")
    return {"result": "NEXT_CONTEXT_READY", "unit_id": unit_id, "body_hash": marker["body_hash"], "continuity": snapshot}

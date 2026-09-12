"""Resolve bounded domain catalogs; root routing does not grow with content instances."""
from __future__ import annotations

import json
from pathlib import Path

from contract_schema import read_json
from durable import atomic_json


def resolve(root: Path, registry: dict, schema: dict, domains: set[str] | None = None) -> tuple[dict, list[str]]:
    """Resolve explicit routes and bounded shards, rejecting conflicts before use."""
    assets = {item["path"]: item for item in registry["managed_assets"]}
    visited, catalog_paths = set(), []
    spec = schema["domain"]
    owners = {item["owner"] for item in assets.values()}

    def visit(path: str, domain: str, depth: int) -> None:
        """Load one declared shard; never discover routes by recursive scanning."""
        target = root / path
        if depth > spec["max_depth"] or path in visited or not target.resolve().is_relative_to((root / domain).resolve()) or ".." in Path(path).parts:
            raise ValueError(f"invalid catalog route/depth: {path}")
        visited.add(path)
        catalog_paths.append(path)
        data = read_json(target)
        if set(data) != {"schema", "domain", "entries", "shards"} or data["schema"] != spec["schema_value"] or data["domain"] != domain:
            raise ValueError(f"invalid catalog identity: {path}")
        if not isinstance(data["entries"], list) or len(data["entries"]) > spec["max_entries"] or not isinstance(data["shards"], list) or len(data["shards"]) > spec["max_shards"]:
            raise ValueError(f"catalog cap: {path}; split, return or stop")
        keys = set(schema["registry"]["asset_required"])
        allowed = keys | set(schema["registry"]["asset_optional"])
        for item in data["entries"]:
            if not isinstance(item, dict) or not keys <= set(item) or set(item) - allowed or any(not isinstance(item.get(key), str) or not item[key] for key in keys):
                raise ValueError(f"invalid catalog entry: {path}")
            name = item["path"]
            if not name.startswith(domain + "/") or not (root / name).resolve().is_relative_to((root / domain).resolve()) or ":" in name or "\\" in name or ".." in name.split("/"):
                raise ValueError(f"catalog outside domain: {name}")
            if name in assets or item["owner"] in owners or item["type"] not in schema["types"] or item["level"] not in registry["levels"] or item["authority"] not in registry["authority_values"]:
                raise ValueError(f"catalog duplicate/unknown identity: {name}")
            if "max_chars" in item and (type(item["max_chars"]) is not int or item["max_chars"] <= 0 or item["max_chars"] > schema["types"][item["type"]]["max_chars"] or not item.get("budget_reason")):
                raise ValueError(f"catalog budget override rejected: {name}")
            owners.add(item["owner"])
            assets[name] = item
        for shard in data["shards"]:
            if not isinstance(shard, str):
                raise ValueError("catalog shard path must be text")
            visit(shard, domain, depth + 1)

    routes = registry["catalogs"]
    if not isinstance(routes, dict) or len(routes) > spec["max_domains"]:
        raise ValueError("root domain route limit")
    for domain, path in routes.items():
        if domains is None or domain in domains:
            visit(path, domain, 0)
    return assets, catalog_paths


def prepare_instance(root: Path, registry: dict, schema: dict, assets: dict, item: dict) -> tuple[str, dict]:
    """Preflight one domain append without writing; refuse duplicates, unknown fields and cap overflows."""
    required = set(schema["registry"]["asset_required"])
    allowed = required | set(schema["registry"]["asset_optional"])
    if not isinstance(item, dict) or not required <= set(item) or set(item) - allowed:
        raise ValueError("invalid catalog entry")
    name = item["path"]
    domain = name.split("/")[0]
    catalog_name = registry["catalogs"].get(domain)
    if not isinstance(catalog_name, str) or not name.startswith(domain + "/") or name in assets:
        raise ValueError(f"catalog duplicate/unknown identity: {name}")
    data = read_json(root / catalog_name)
    if any(row.get("path") == name or row.get("owner") == item["owner"] for row in data["entries"]):
        raise ValueError(f"catalog duplicate/unknown identity: {name}")
    if len(data["entries"]) >= schema["domain"]["max_entries"]:
        raise ValueError(f"catalog cap: {catalog_name}; split, return or stop")
    updated = dict(data, entries=[*data["entries"], item])
    encoded = json.dumps(updated, ensure_ascii=False, sort_keys=True) + "\n"
    limit = assets[catalog_name].get("max_chars", schema["types"][assets[catalog_name]["type"]]["max_chars"])
    if len(encoded) > limit:
        raise ValueError(f"{catalog_name}: character limit")
    return catalog_name, updated


def append_instance(root: Path, registry: dict, schema: dict, assets: dict, item: dict) -> None:
    """Append one domain instance after the same preflight used by joint commits."""
    catalog_name, data = prepare_instance(root, registry, schema, assets, item)
    atomic_json(root / catalog_name, data)

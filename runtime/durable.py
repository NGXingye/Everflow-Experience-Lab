"""Sole atomic JSON write, process lock and workspace snapshot primitives."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


def digest(value: bytes) -> str:
    """Hash immutable bytes for input and candidate binding."""
    return hashlib.sha256(value).hexdigest()


def json_text(data: dict, *, pretty: bool = False) -> str:
    """统一资产清单的落盘格式与容量计算。"""
    indent = 2 if pretty or data.get("schema") == "experience_lab.assets.v1" else None
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=indent) + "\n"


def atomic_json(path: Path, data: dict) -> None:
    """Replace one JSON record atomically; no multi-file transaction is implied."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".commit_", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json_text(data, pretty=path.name == "current.json"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def locked(root: Path, schema: dict) -> Iterator[None]:
    """Serialize runtime mutations; a crash-held lock requires explicit human recovery."""
    directory = root / schema["run"]["directory"]
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / ".lock"
    descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.close(descriptor)
        yield
    finally:
        lock.unlink()


def snapshot(root: Path, schema: dict, write_path: str) -> dict[str, str]:
    """Capture all non-run files, including unregistered additions, with a hard count cap."""
    result = {}
    prefix = schema["run"]["directory"] + "/"
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        name = path.relative_to(root).as_posix()
        if name == write_path or name.startswith(prefix) or "__pycache__" in path.parts or ".git" in path.parts:
            continue
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("outside workspace link")
        result[name] = digest(path.read_bytes())
        if len(result) > schema["run"]["max_tracked_files"]:
            raise ValueError("tracked file cap; split workspace or stop")
    return result

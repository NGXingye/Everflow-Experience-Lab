"""Bounded git gate: classified commits, schema origin, and non-forced branch push."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from durable import locked


def gitignore_text(schema: dict) -> str:
    """Render the sole ignore list from schema; no second ignore body is stored."""
    return "\n".join(schema["git"]["ignore"]) + "\n"


def _git(root: Path, args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run one non-interactive git command inside the workspace."""
    if shutil.which("git") is None:
        raise ValueError("git_missing")
    merged = os.environ.copy()
    if env:
        merged.update(env)
    merged["GIT_TERMINAL_PROMPT"] = "0"
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", env=merged)
    return result


def _require_ok(result: subprocess.CompletedProcess[str], code: str) -> None:
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        raise ValueError(f"{code}:{(detail[-1] if detail else 'git_failed')}")


def _initialized(root: Path) -> bool:
    return (root / ".git").is_dir()


def _branch(root: Path) -> str:
    result = _git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    _require_ok(result, "git_branch_unreadable")
    name = result.stdout.strip()
    if not name or name == "HEAD":
        raise ValueError("git_detached_or_unborn")
    return name


def _safe_rel(root: Path, name: str) -> str:
    if not isinstance(name, str) or not name or name.startswith("/") or "\\" in name or ":" in name or ".." in name.split("/"):
        raise ValueError("git_unsafe_path")
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("git_unsafe_path")
    return name.replace("\\", "/")


def _in_module(name: str, paths: list[str]) -> bool:
    posix = name.replace("\\", "/")
    for item in paths:
        if item == ".":
            return True
        if item.endswith("/"):
            if posix.startswith(item) or posix == item[:-1]:
                return True
        elif posix == item or posix.startswith(item + "/"):
            return True
    return False


def _secret(name: str, secrets: list[str]) -> bool:
    stem = name.replace("\\", "/").rsplit("/", 1)[-1]
    return stem in secrets or name.replace("\\", "/") in secrets


def _unstage(root: Path) -> None:
    """Drop the index only; never discard worktree files."""
    restored = _git(root, ["restore", "--staged", "."])
    if restored.returncode != 0:
        _git(root, ["rm", "-r", "--cached", "-q", "-f", "."])


def _identity(request: dict) -> dict[str, str]:
    name, email = request["author_name"], request["author_email"]
    if not isinstance(name, str) or not isinstance(email, str) or not name.strip() or not email.strip():
        raise ValueError("git_author_required")
    if any(char in name or char in email for char in "\n\r") or name.startswith("-") or email.startswith("-"):
        raise ValueError("git_author_invalid")
    if "@" not in email or " " in email:
        raise ValueError("git_author_invalid")
    return {"GIT_AUTHOR_NAME": name.strip(), "GIT_AUTHOR_EMAIL": email.strip(),
            "GIT_COMMITTER_NAME": name.strip(), "GIT_COMMITTER_EMAIL": email.strip()}


def _sync_gitignore(root: Path, schema: dict, write: bool) -> None:
    text = gitignore_text(schema)
    path = root / ".gitignore"
    if path.exists():
        existing = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if existing != text:
            raise ValueError("gitignore_stale_does_not_match_schema")
        return
    if not write:
        raise ValueError("gitignore_missing_run_init")
    path.write_text(text, encoding="utf-8", newline="\n")


def _porcelain(root: Path) -> list[str]:
    result = _git(root, ["status", "--porcelain", "-uall"])
    _require_ok(result, "git_status_failed")
    names = []
    for line in result.stdout.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:]
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1]
        names.append(_safe_rel(root, raw.strip().strip('"')))
    return names


def _remote_url(spec: dict) -> str:
    """Accept only the schema remote; callers cannot substitute another address."""
    url = spec["remote_url"]
    if not isinstance(url, str) or not re.fullmatch(r"(?:https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git|file:///.+)", url):
        raise ValueError("git_remote_url_invalid")
    return url


def _remote_actual(root: Path, name: str) -> str | None:
    listed = _git(root, ["remote"])
    _require_ok(listed, "git_remote_unreadable")
    if name not in listed.stdout.split():
        return None
    current = _git(root, ["remote", "get-url", name])
    _require_ok(current, "git_remote_unreadable")
    return current.stdout.strip()


def _status(root: Path, schema: dict) -> dict:
    spec = schema["git"]
    expected = _remote_url(spec)
    if not _initialized(root):
        return {"result": "GIT_STATUS", "initialized": False, "branch": None, "trunk": spec["trunk"],
                "foundation_branch": spec["foundation_branch"], "remote_name": spec["remote_name"],
                "remote_url": expected, "remote_matches": False, "modules": {}, "current_write": False}
    branch = None
    try:
        branch = _branch(root)
    except ValueError:
        symbolic = _git(root, ["symbolic-ref", "--short", "HEAD"])
        if symbolic.returncode == 0:
            branch = symbolic.stdout.strip() or None
    dirty = _porcelain(root) if (root / ".git").exists() else []
    modules = {}
    for name, item in spec["modules"].items():
        modules[name] = "dirty" if any(_in_module(path, item["paths"]) for path in dirty) else "clean"
    actual = _remote_actual(root, spec["remote_name"])
    return {"result": "GIT_STATUS", "initialized": True, "branch": branch, "trunk": spec["trunk"],
            "foundation_branch": spec["foundation_branch"], "remote_name": spec["remote_name"],
            "remote_url": expected, "remote_matches": actual == expected, "modules": modules, "current_write": False}


def _init(root: Path, schema: dict) -> dict:
    if _initialized(root):
        raise ValueError("git_already_initialized")
    spec = schema["git"]
    _sync_gitignore(root, schema, True)
    with locked(root, schema):
        result = _git(root, ["init"])
        _require_ok(result, "git_init_failed")
        pointed = _git(root, ["symbolic-ref", "HEAD", f"refs/heads/{spec['trunk']}"])
        _require_ok(pointed, "git_trunk_failed")
    return {"result": "GIT_READY", "branch": spec["trunk"], "initialized": True, "current_write": False}


def _commit(root: Path, schema: dict, request: dict) -> dict:
    spec = schema["git"]
    if set(request) != set(spec["commit_required"]):
        raise ValueError("git_commit_request_shape")
    if not _initialized(root):
        raise ValueError("git_not_initialized")
    _sync_gitignore(root, schema, False)
    module = request["module"]
    if module not in spec["modules"]:
        raise ValueError("git_unknown_module")
    message = request["message"]
    if not isinstance(message, str) or not message.strip() or message.startswith("-") or any(char in message for char in "\n\r"):
        raise ValueError("git_message_invalid")
    if len(message) > spec["message_max_chars"]:
        raise ValueError("git_message_limit")
    env = _identity(request)
    branch_result = _git(root, ["symbolic-ref", "--short", "HEAD"])
    _require_ok(branch_result, "git_branch_unreadable")
    branch = branch_result.stdout.strip()
    if branch == spec["foundation_branch"]:
        raise ValueError("foundation_branch_read_only")
    paths = spec["modules"][module]["paths"]
    add_args = ["add", "-A"] if module == spec["lab_module"] else ["add", "--", *paths]
    with locked(root, schema):
        added = _git(root, add_args)
        _require_ok(added, "git_add_failed")
        staged = _git(root, ["diff", "--cached", "--name-only", "-z"])
        _require_ok(staged, "git_staged_unreadable")
        names = [item for item in staged.stdout.split("\0") if item]
        if not names:
            raise ValueError("git_module_clean_nothing_to_commit")
        if any(_secret(name, spec["secret_names"]) for name in names):
            _unstage(root)
            raise ValueError("git_secret_path_refused")
        if module != spec["lab_module"] and any(not _in_module(name, paths) for name in names):
            _unstage(root)
            raise ValueError("git_path_outside_module")
        committed = _git(root, ["commit", "-m", message.strip()], env)
        _require_ok(committed, "git_commit_failed")
        digest = _git(root, ["rev-parse", "HEAD"])
        _require_ok(digest, "git_head_unreadable")
    return {"result": "GIT_COMMITTED", "branch": branch, "module": module, "commit": digest.stdout.strip(),
            "files": names, "current_write": False}


def _snapshot(root: Path, schema: dict, request: dict) -> dict:
    spec = schema["git"]
    if set(request) != set(spec["snapshot_required"]):
        raise ValueError("git_snapshot_request_shape")
    if not _initialized(root):
        raise ValueError("git_not_initialized")
    branch = request["branch"]
    if not isinstance(branch, str) or not re.fullmatch(schema["naming"]["slug_pattern"], branch):
        raise ValueError("git_branch_invalid")
    if branch == spec["trunk"]:
        raise ValueError("git_snapshot_cannot_be_trunk")
    head = _git(root, ["rev-parse", "--verify", "HEAD"])
    if head.returncode != 0:
        raise ValueError("git_snapshot_requires_commit")
    existing = _git(root, ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"])
    if existing.returncode == 0:
        raise ValueError("git_snapshot_branch_exists")
    with locked(root, schema):
        created = _git(root, ["branch", branch])
        _require_ok(created, "git_snapshot_failed")
    current = _git(root, ["symbolic-ref", "--short", "HEAD"])
    _require_ok(current, "git_branch_unreadable")
    return {"result": "GIT_SNAPSHOT", "branch": branch, "from_commit": head.stdout.strip(),
            "checkout": current.stdout.strip(), "current_write": False}


def _bind_remote(root: Path, schema: dict) -> dict:
    """Point origin at the schema URL. Identity settings are never written."""
    if not _initialized(root):
        raise ValueError("git_not_initialized")
    spec = schema["git"]
    name, url = spec["remote_name"], _remote_url(spec)
    if name != "origin":
        raise ValueError("git_remote_name_invalid")
    actual = _remote_actual(root, name)
    with locked(root, schema):
        if actual is None:
            added = _git(root, ["remote", "add", name, url])
            _require_ok(added, "git_remote_add_failed")
            created = True
        elif actual != url:
            raise ValueError("git_remote_url_mismatch")
        else:
            created = False
    return {"result": "GIT_REMOTE_READY", "remote": name, "url": url, "created": created, "current_write": False}


def _push(root: Path, schema: dict, request: dict) -> dict:
    """Push one allowed branch to the schema origin without force or history rewrite."""
    spec = schema["git"]
    if set(request) != set(spec["push_required"]):
        raise ValueError("git_push_request_shape")
    branch = request["branch"]
    if branch not in {spec["trunk"], spec["foundation_branch"]}:
        raise ValueError("git_push_branch_not_allowed")
    if not _initialized(root):
        raise ValueError("git_not_initialized")
    exists = _git(root, ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"])
    if exists.returncode != 0:
        raise ValueError("git_push_branch_missing")
    if _remote_actual(root, spec["remote_name"]) != _remote_url(spec):
        raise ValueError("git_remote_not_bound")
    if branch == _branch(root) and _porcelain(root):
        raise ValueError("git_push_refused_dirty_worktree")
    with locked(root, schema):
        pushed = _git(root, ["push", "--set-upstream", spec["remote_name"], f"{branch}:{branch}"])
        _require_ok(pushed, "git_push_failed")
    return {"result": "GIT_PUSHED", "remote": spec["remote_name"], "branch": branch, "url": spec["remote_url"], "current_write": False}


def dispatch(root: Path, schema: dict, action: str, request: dict) -> dict:
    """Run one parent git operation; never writes current, user identity, or rewritten history."""
    if action not in schema["git"]["actions"]:
        raise ValueError("git_action_invalid")
    if not isinstance(request, dict):
        raise ValueError("git_request_object_required")
    if action == "status":
        if request:
            raise ValueError("git_status_request_must_be_empty")
        return _status(root, schema)
    if action == "init":
        if request:
            raise ValueError("git_init_request_must_be_empty")
        return _init(root, schema)
    if action == "commit":
        return _commit(root, schema, request)
    if action == "remote":
        if request:
            raise ValueError("git_remote_request_must_be_empty")
        return _bind_remote(root, schema)
    if action == "push":
        return _push(root, schema, request)
    return _snapshot(root, schema, request)

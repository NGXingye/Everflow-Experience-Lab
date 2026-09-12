"""Focused publication durability tests using an isolated, real-shaped workspace."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

import sys

_RUNTIME = Path(__file__).resolve().parents[1]
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))
SOURCE = _RUNTIME.parent

from contract_schema import read_json
from hygiene import template

import publication


class PublicationTests(unittest.TestCase):
    """Exercise acceptance binding and rollback without touching the actual workspace."""

    def setUp(self) -> None:
        """Create one accepted candidate and the minimal real catalog shapes."""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.schema = read_json(SOURCE / "control/schema.json")
        self.registry = read_json(SOURCE / "registry.json")
        self.registry.update(identities=[{"id": "reviewer", "roles": ["reviewer"]}],
                             instances=[{"id": "reviewer_1", "identity_id": "reviewer", "role": "reviewer"}], assets={})
        self.assets = {name: row for row in self.registry["managed_assets"] for name in [row["path"]]}
        self.assets["work/units/u/drafts/c1.md"] = {"type": "candidate", "level": "L3", "authority": "provisional"}
        for name, data in {"book/catalog.json": {"schema": "experience_lab.book_catalog.v1", "purpose": "test", "entries": []}, "book/assets.json": {"schema": "experience_lab.assets.v1", "domain": "book", "entries": [], "shards": []}, "continuity/assets.json": {"schema": "experience_lab.assets.v1", "domain": "continuity", "entries": [], "shards": []}, "work/units/u/drafts/c1.md": template(self.schema, "candidate") + "candidate\n"}.items():
            path = self.root / name; path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data) if isinstance(data, dict) else data, encoding="utf-8")
        digest = hashlib.sha256((self.root / "work/units/u/drafts/c1.md").read_bytes()).hexdigest()
        self.package = {"unit_id": "u", "reviewer_id": "reviewer", "writer_id": "writer", "body_hash": digest, "cold_read": {"chapters": [{"chapter_id": "c1", "path": "work/units/u/drafts/c1.md", "hash": digest}]}}
        self.decision = {"schema": "story.review_decision.v1", "unit_id": "u", "reviewer_id": "reviewer", "reviewer_instance_id": "reviewer_1", "body_hash": digest, "outcome": "accept", "evidence": [{"chapter_id": "c1", "location": "1", "impact": "收录判断", "action": "accepted", "severity": "advice"}], "return_scope": "", "preserve": ""}
        self.delta = {"schema": "story.continuity.v1", "unit_id": "u", "body_hash": digest, "facts": [], "open_threads": [], "closed_threads": [], "status": {}, "consumer": "next"}

    def test_publish_writes_formal_and_never_current(self) -> None:
        """Publish copies the reviewed hash, synchronizes catalogs, and leaves current absent."""
        result = publication.publish_unit(self.root, self.registry, self.schema, self.assets, self.package, self.decision, True, self.delta)
        self.assertEqual(result["result"], "PUBLISHED")
        self.assertEqual((self.root / "book/chapters/c1.md").read_bytes(), (self.root / "work/units/u/drafts/c1.md").read_bytes())
        self.assertFalse((self.root / "current.json").exists())
        self.assertEqual(publication.read_published_context(self.root, self.registry, self.schema, "u")["result"], "NEXT_CONTEXT_READY")

    def test_failure_restores_targets_and_requires_explicit_recovery_after_crash(self) -> None:
        """A write fault restores ordinary failures; a retained journal is repaired only explicitly."""
        original = publication._atomic_bytes
        calls = 0
        def _fail_once(path: Path, value: bytes) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected")
            original(path, value)
        with self.assertRaises(OSError), patch.object(publication, "_atomic_bytes", _fail_once):
            publication.publish_unit(self.root, self.registry, self.schema, self.assets, self.package, self.decision, True, self.delta)
        self.assertFalse((self.root / "book/chapters/c1.md").exists())
        journal = self.root / "runtime/publication_journal/u.json"
        record = json.loads(journal.read_text(encoding="utf-8")); record["state"] = "applying"; journal.write_text(json.dumps(record), encoding="utf-8")
        self.assertEqual(publication.recover_publication(self.root, self.registry, self.schema, {}, "u")["result"], "RECOVERED")

    def test_recovery_refuses_concurrent_content_without_writing(self) -> None:
        """Recovery leaves every target untouched when a user changed one target outside journal states."""
        original = publication._atomic_bytes
        calls = 0
        def _fail_once(path: Path, value: bytes) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected")
            original(path, value)
        with self.assertRaises(OSError), patch.object(publication, "_atomic_bytes", _fail_once):
            publication.publish_unit(self.root, self.registry, self.schema, self.assets, self.package, self.decision, True, self.delta)
        journal = self.root / "runtime/publication_journal/u.json"
        record = json.loads(journal.read_text(encoding="utf-8")); record["state"] = "applying"; journal.write_text(json.dumps(record), encoding="utf-8")
        catalog = self.root / "book/catalog.json"; catalog.write_text('{"user":"changed"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "concurrent_change"):
            publication.recover_publication(self.root, self.registry, self.schema, self.assets, "u")
        self.assertEqual(catalog.read_text(encoding="utf-8"), '{"user":"changed"}')

    def test_malformed_journal_is_rejected_without_writing(self) -> None:
        """A path-injection journal is rejected before it can replay or delete an unrelated file."""
        journal = self.root / "runtime/publication_journal/u.json"; journal.parent.mkdir(parents=True)
        journal.write_text(json.dumps({"schema": "publication.journal.v1", "unit_id": "u", "body_hash": "x", "state": "applying", "targets": [{"path": "current.json", "before_b64": None, "after_b64": "e30=", "after_hash": hashlib.sha256(b"{}").hexdigest()}], "created_at": "x"}), encoding="utf-8")
        protected = self.root / "current.json"; protected.write_text("user", encoding="utf-8")
        with self.assertRaises(ValueError):
            publication.recover_publication(self.root, self.registry, self.schema, self.assets, "u")
        self.assertEqual(protected.read_text(encoding="utf-8"), "user")

"""Exercise the public runtime CLI in disposable workspaces."""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Callable

_RUNTIME = Path(__file__).resolve().parents[1]
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))
SOURCE = _RUNTIME.parent


class WorkspaceCheckTests(unittest.TestCase):
    """Production files are never modified by these cases."""

    def setUp(self) -> None:
        """Allocate an isolated workspace and register cleanup."""
        temporary = tempfile.TemporaryDirectory(prefix="experience_contract_test_")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "lab"
        shutil.copytree(SOURCE, self.root, ignore=shutil.ignore_patterns("__pycache__", ".git"))

    def run_check(self, *args: str) -> subprocess.CompletedProcess:
        """Run the CLI with explicit UTF-8 and this interpreter."""
        return subprocess.run(
            [sys.executable, "-B", "runtime/cli.py", *args], cwd=self.root,
            text=True, encoding="utf-8", capture_output=True, timeout=30, check=False,
        )

    def rewrite_json(self, name: str, change: Callable[[dict], object]) -> None:
        """Mutate one disposable JSON fixture."""
        path = self.root / name
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def add_root_asset(self, path: str, kind: str, owner: str, level: str = "L1") -> None:
        """Register one extra root asset only in this disposable copy."""
        row = dict(path=path, type=kind, owner=owner, level=level, authority="reference", lifecycle="active", purpose="隔离错位夹具")
        self.rewrite_json("registry.json", lambda data, row=row: data["managed_assets"].append(row))

    def assert_rejected(self, result: subprocess.CompletedProcess, code: int) -> None:
        """Require structured rejection without a traceback."""
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertIn('"code"', result.stdout)

    def test_baseline(self) -> None:
        """The checked-in skeleton is valid."""
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_all_templates(self) -> None:
        """All Markdown templates satisfy declared section bounds."""
        schema = json.loads((self.root / "control/schema.json").read_text(encoding="utf-8"))
        for kind, spec in schema["types"].items():
            if not spec.get("markdown"):
                continue
            with self.subTest(kind=kind):
                result = self.run_check("--show-template", kind)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                headings = re.findall(r"^## (.+)$", result.stdout, re.M)
                rules = spec["headings"]
                self.assertLessEqual(rules["h2_min"], len(headings))
                self.assertLessEqual(len(headings), rules["h2_max"])
                self.assertTrue(set(rules.get("required_h2", [])) <= set(headings))

    def test_bad_json(self) -> None:
        """Malformed input cannot produce a traceback or pass."""
        (self.root / "registry.json").write_text("{", encoding="utf-8")
        self.assert_rejected(self.run_check(), 2)

    def test_missing_schema(self) -> None:
        """Missing authority cannot fall back to defaults."""
        (self.root / "control/schema.json").unlink()
        self.assert_rejected(self.run_check(), 2)

    def test_unknown_schema_key(self) -> None:
        """Unknown schema rules are not silently ignored."""
        self.rewrite_json("control/schema.json", lambda data: data.update(unknown_rule=True))
        self.assert_rejected(self.run_check(), 2)

    def test_unknown_registry_key(self) -> None:
        """Unknown instance keys fail closed."""
        self.rewrite_json("registry.json", lambda data: data.update(surprise=1))
        self.assert_rejected(self.run_check(), 3)

    def test_unregistered_python(self) -> None:
        """Executable files cannot bypass registration."""
        (self.root / "runtime/orphan.py").write_text("pass\n", encoding="utf-8")
        self.assert_rejected(self.run_check(), 3)

    def test_invalid_metadata(self) -> None:
        """Reject unknown values, duplicate fields, and unknown fields."""
        path = self.root / "README.md"
        original = path.read_text(encoding="utf-8")
        for replacement in [
            "> 状态：invented_status", "> 状态：skeleton_ready\n> 状态：active",
            "> 状态：skeleton_ready\n> 意外：值", "> 状态：",
        ]:
            with self.subTest(replacement=replacement):
                path.write_text(original.replace("> 状态：skeleton_ready", replacement), encoding="utf-8")
                self.assert_rejected(self.run_check(), 3)

    def test_prose_kv_is_not_metadata(self) -> None:
        """Body KV text does not become executable metadata."""
        path = self.root / "README.md"
        path.write_text(path.read_text(encoding="utf-8") + "状态：invented_status\n", encoding="utf-8")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def protected_sample(self) -> Path:
        """在隔离副本给已有样本加正文指纹，避免依赖临时对照目录。"""
        name = "experiments/reference/anchors.md"
        path = self.root / name
        body = path.read_text(encoding="utf-8").split("---\n", 1)[1]
        fingerprint = hashlib.sha256(body.encode()).hexdigest()
        self.rewrite_json("experiments/assets.json", lambda data: next(
            row for row in data["entries"] if row["path"] == name).update(body_sha256=fingerprint))
        return path

    def test_protected_change_prevents_sync(self) -> None:
        """Failed preflight leaves all files byte-identical."""
        index = self.root / "control/index.md"
        index.write_text(index.read_text(encoding="utf-8").replace("Markdown", "STALE"), encoding="utf-8")
        sample = self.protected_sample()
        sample.write_text(sample.read_text(encoding="utf-8") + "未授权改动\n", encoding="utf-8")
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assert_rejected(self.run_check("--sync-indexes"), 4)
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_broken_markers_prevent_sync(self) -> None:
        """Missing boundaries are not guessed or reconstructed."""
        path = self.root / "control/index.md"
        path.write_text(path.read_text(encoding="utf-8").replace("GENERATED_FILE_LIST:END", "BROKEN"), encoding="utf-8")
        before = path.read_bytes()
        self.assert_rejected(self.run_check("--sync-indexes"), 4)
        self.assertEqual(before, path.read_bytes())

    def test_sync_preserves_protected_files(self) -> None:
        """Mechanical synchronization never edits protected assets."""
        names = ["sources.json", "current.json", self.protected_sample().relative_to(self.root).as_posix()]
        before = {name: (self.root / name).read_bytes() for name in names}
        result = self.run_check("--sync-indexes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(before, {name: (self.root / name).read_bytes() for name in names})

    def test_revision_handoff_is_bounded_and_unit_scoped(self) -> None:
        """A confirmed handoff survives a cold read without opening a writer action."""
        pointer = json.loads((self.root / "current.json").read_text(encoding="utf-8"))
        unit = pointer["unit_id"]
        revision = dict(unit_id=unit, scope="boat scene", change="clarify the voice",
                        acceptance="the listener can locate the speaker")
        def _set(value: dict) -> None:
            self.rewrite_json("current.json", lambda data: data.update(
                stage="write", status="awaiting_user_review", entry=f"work/units/{unit}/task.md",
                author_revision=value))
        _set(revision)
        payload = json.loads(self.run_check("--signal").stdout)
        self.assertEqual(payload["code"], "author_revision_pending")
        self.assertEqual(payload["author_revision"], revision)
        self.assertEqual(payload["write_set"], [])
        for invalid in (dict(unit_id="other"), dict(scope=" "), dict(change="x" * 161),
                        dict(acceptance="line\nline"), dict(extra="unknown")):
            _set(dict(revision, **invalid))
            self.assert_rejected(self.run_check("--signal"), 2)
        self.rewrite_json("current.json", lambda data: data.pop("author_revision"))
        self.assertEqual(json.loads(self.run_check("--signal").stdout)["code"], "author_read_pending")

    def test_author_read_pauses_writing(self) -> None:
        """An author read returns the decision entry and offers no writer action."""
        self.rewrite_json("current.json", lambda data: data.update(stage="write", status="awaiting_user_review"))
        for flag in ("--signal", "--check-stage"):
            result = self.run_check(flag)
            self.assertEqual(result.returncode, 0, result.stdout)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["code"], "author_read_pending")
            self.assertEqual(payload["parent_actions"], [])
            self.assertEqual(payload["write_set"], [])

    def test_signal_control_stage(self) -> None:
        """Control-plane pointer yields a pack, not a production write set."""
        self.rewrite_json("current.json", lambda data: data.update(stage="control", unit_id="none", status="in_progress"))
        result = self.run_check("--signal")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["result"], "NEEDS_INPUT")
        self.assertEqual(payload["code"], "not_production_stage")
        self.assertEqual(payload["write_set"], [])
        self.assertFalse(payload["apply"])

    def test_apply_writes_nothing(self) -> None:
        """Apply is fail-closed and must not mutate the workspace."""
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        result = self.run_check("--apply")
        self.assert_rejected(result, 4)
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_unknown_pipeline_key(self) -> None:
        """Pipeline catalog rejects unknown fields."""
        self.rewrite_json("control/pipeline.json", lambda data: data.update(surprise=1))
        self.assert_rejected(self.run_check(), 3)

    def test_task_stage_without_unit(self) -> None:
        """A production pointer without unit_id cannot become READY."""
        self.rewrite_json("current.json", lambda data: data.update(stage="task", status="in_progress", unit_id="none"))
        result = self.run_check("--check-stage")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["result"], "NEEDS_INPUT")
        self.assertEqual(payload["code"], "missing_unit_id")
        self.assertEqual(payload["write_set"], [])

    def task_fixture(self) -> tuple[Path, Path]:
        """Create a neutral task fixture only in this isolated test copy."""
        design = self.root / "design/units/probe.md"
        target = self.root / "work/units/probe/task.md"
        target.parent.mkdir(parents=True)
        design_template = self.run_check("--show-template", "unit")
        self.assertEqual(design_template.returncode, 0, design_template.stdout)
        design.write_text(re.sub(r"〔填写[^〕]*〕", "测试目标；仅验证结构。", design_template.stdout), encoding="utf-8")
        result = self.run_check("--show-template", "task")
        self.assertEqual(result.returncode, 0, result.stdout)
        target.write_text(result.stdout, encoding="utf-8")
        for domain, path, kind, authority, lifecycle in [
            ("design", "design/units/probe.md", "unit", "formal", "accepted"),
            ("work", "work/units/probe/task.md", "task", "provisional", "draft"),
        ]:
            row = dict(path=path, type=kind, owner=f"{domain}_probe", level="L2", authority=authority, lifecycle=lifecycle, purpose="隔离结构夹具")
            self.rewrite_json(f"{domain}/assets.json", lambda data, row=row: data["entries"].append(row))
        self.rewrite_json("current.json", lambda data: data.update(stage="task", unit_id="probe", status="in_progress", entry="control/stages/task.md", blocker=None))
        result = self.run_check("--sync-indexes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return design, target

    def prepared_fixture(self) -> tuple[Path, Path, str]:
        """Prepare one durable identity without modifying production files."""
        design, target = self.task_fixture()
        result = self.run_check("--prepare")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return design, target, json.loads(result.stdout)["pack_id"]

    def fill_task(self, target: Path) -> None:
        """Fill only the declared test content slots, preserving identity metadata."""
        target.write_text(target.read_text(encoding="utf-8").replace("〔填写本任务的必要信息〕", "结构测试内容。"), encoding="utf-8")

    def test_positive_single_commit_and_idempotency(self) -> None:
        """Prepare, fill, gate, submit and apply are a complete task-only loop."""
        _, target, identity = self.prepared_fixture()
        pointer = (self.root / "current.json").read_bytes()
        self.fill_task(target)
        gate_result = self.run_check("--check-stage")
        self.assertEqual(json.loads(gate_result.stdout)["result"], "GATE_PASS")
        for action in ("--submit", "--submit", "--apply", "--apply"):
            result = self.run_check(action, "--pack-id", identity)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        record = json.loads((self.root / "runtime/runs/task__probe.json").read_text(encoding="utf-8"))
        self.assertEqual(record["attempts"], 1)
        self.assertEqual(record["status"], "applied")
        self.assertEqual(pointer, (self.root / "current.json").read_bytes())

    def test_compiled_pack_has_content_not_manuals(self) -> None:
        """A writer sees approved content and slots, not control-file read paths."""
        self.task_fixture()
        payload = json.loads(self.run_check("--signal").stdout)
        self.assertEqual(payload["result"], "PACK_READY")
        self.assertIn("测试目标", payload["read_pack"][0]["content"])
        for forbidden in ("current.json", "pipeline.json", "control/stages", "> 版本"):
            self.assertNotIn(forbidden, json.dumps(payload, ensure_ascii=False))

    def test_domain_instance_does_not_grow_root(self) -> None:
        """Adding a task/design instance modifies only domain catalogs."""
        before = (self.root / "registry.json").read_bytes()
        self.task_fixture()
        self.assertEqual(before, (self.root / "registry.json").read_bytes())

    def test_missing_or_unapproved_design_not_ready(self) -> None:
        """Catalog presence is not treated as existence or approval."""
        design, _ = self.task_fixture()
        self.rewrite_json("design/assets.json", lambda data: next(row for row in data["entries"] if row["path"] == design.relative_to(self.root).as_posix()).update(authority="provisional"))
        self.assertNotEqual(json.loads(self.run_check("--signal").stdout)["result"], "PACK_READY")
        design.unlink()
        self.assertNotEqual(json.loads(self.run_check("--signal").stdout)["result"], "PACK_READY")

    def test_upstream_change_invalidates_old_run(self) -> None:
        """A changed approved input invalidates both submit and repeated prepare."""
        design, target, identity = self.prepared_fixture()
        self.fill_task(target)
        design.write_text(design.read_text(encoding="utf-8") + "输入已变化。\n", encoding="utf-8")
        self.assert_rejected(self.run_check("--submit", "--pack-id", identity), 4)
        self.assert_rejected(self.run_check("--prepare"), 4)

    def test_outside_write_set_and_header_rejected(self) -> None:
        """The gate rejects a control identity edit even when its value is legal."""
        _, target, identity = self.prepared_fixture()
        self.fill_task(target)
        target.write_text(target.read_text(encoding="utf-8").replace("v0.1.0", "v0.2.0"), encoding="utf-8")
        self.assert_rejected(self.run_check("--submit", "--pack-id", identity), 4)

    def test_added_outside_file_rejected(self) -> None:
        """An unregistered addition is detected by the run baseline."""
        _, target, identity = self.prepared_fixture()
        self.fill_task(target)
        (self.root / "unexpected.txt").write_text("outside", encoding="utf-8")
        self.assert_rejected(self.run_check("--submit", "--pack-id", identity), 4)

    def test_retry_budget_survives_prepare(self) -> None:
        """Repeated prepare neither rekeys nor resets failed submission attempts."""
        _, _, identity = self.prepared_fixture()
        for number in range(1, 4):
            result = self.run_check("--submit", "--pack-id", identity)
            self.assertEqual(result.returncode, 4, result.stdout)
            self.assertEqual(json.loads(result.stdout)["attempts"], number)
            if number < 3:
                prepared = json.loads(self.run_check("--prepare").stdout)
                self.assertEqual(prepared["pack_id"], identity)
                self.assertEqual(prepared["attempts"], number)
        self.assert_rejected(self.run_check("--prepare"), 4)

    def test_pack_budget_is_aggregate(self) -> None:
        """Envelope plus compiled contents must obey one bounded package budget."""
        self.task_fixture()
        self.rewrite_json("control/schema.json", lambda data: data["run"].update(pack_chars=100))
        result = self.run_check("--signal")
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertEqual(json.loads(result.stdout)["code"], "pack_limit_split_or_return")

    def test_unknown_nested_schema_is_rejected(self) -> None:
        """Nested typos cannot silently turn into ineffective rules."""
        self.rewrite_json("control/schema.json", lambda data: data["types"]["task"]["headings"].update(unknown_rule=True))
        self.assert_rejected(self.run_check(), 2)

    def test_index_stem_is_not_a_family_instance(self) -> None:
        """The reserved index stem cannot satisfy a content family placeholder."""
        from contract_schema import family_regex
        pattern = family_regex("continuity/{record_id}.md")
        self.assertIsNone(pattern.fullmatch("continuity/index.md"))
        self.assertIsNotNone(pattern.fullmatch("continuity/bridge_state.md"))

    def test_unregistered_json_is_rejected(self) -> None:
        """Managed JSON outside declared record paths must be registered."""
        (self.root / "runtime/orphan.json").write_text("{}\n", encoding="utf-8")
        self.assert_rejected(self.run_check(), 3)

    def test_undeclared_process_json_is_rejected(self) -> None:
        """A process directory is not a free zone for arbitrary JSON."""
        path = self.root / "runtime/runs/orphan_record.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n", encoding="utf-8")
        self.assert_rejected(self.run_check(), 3)
        self.assertTrue(path.is_file())

    def test_process_directory_rejects_code_and_markdown(self) -> None:
        """Only declared JSON records may live under the process directory."""
        directory = self.root / "runtime/runs"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "orphan.py").write_text("pass\n", encoding="utf-8")
        (directory / "notes.md").write_text("# x\n", encoding="utf-8")
        self.assert_rejected(self.run_check(), 3)

    def test_valid_run_record_stays_unregistered(self) -> None:
        """A protocol-valid run record is not entered into the asset catalogs."""
        path = self.root / "runtime/runs/task__probe.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "schema": "experience_lab.run.v1", "pack_id": "fixture", "stage": "task", "unit_id": "probe",
            "write_path": "work/units/probe/task.md", "header": "x", "baseline": {}, "initial_hash": "x",
            "candidate_hash": None, "attempts": 0, "status": "prepared",
        }
        path.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_test_module_outside_test_dir_rejected(self) -> None:
        """A legal test_ name still fails when it is not in the test directory."""
        (self.root / "runtime/test_orphan.py").write_text('"""Isolation fixture."""\n', encoding="utf-8")
        self.add_root_asset("runtime/test_orphan.py", "test", "misplaced_test_probe")
        self.assert_rejected(self.run_check(), 3)

    def test_production_module_in_test_dir_rejected(self) -> None:
        """A legal production stem still fails when placed among tests."""
        (self.root / "runtime/tests/helper.py").write_text('"""Isolation fixture."""\n', encoding="utf-8")
        self.add_root_asset("runtime/tests/helper.py", "runtime", "misplaced_runtime_probe")
        self.assert_rejected(self.run_check(), 3)

    def test_duplicate_root_identity_rejected(self) -> None:
        """Duplicate registered paths fail closed."""
        self.rewrite_json("registry.json", lambda data: data["managed_assets"].append(dict(data["managed_assets"][0], owner="duplicate_root_probe")))
        self.assert_rejected(self.run_check(), 3)

    def test_stale_family_index_rejected(self) -> None:
        """Family discovery cannot keep pointing at a removed index path."""
        self.rewrite_json("registry.json", lambda data: next(row for row in data["families"] if row["id"] == "canon.characters.character").update(index="canon/characters/index.md"))
        self.assert_rejected(self.run_check(), 3)

    def test_unknown_domain_catalog_field_rejected(self) -> None:
        """Domain catalogs reject unknown fields."""
        self.rewrite_json("canon/assets.json", lambda data: data.update(surprise=1))
        self.assert_rejected(self.run_check(), 2)

    def test_catalog_only_family_index_is_optional(self) -> None:
        """A content family with catalog and no index remains syncable."""
        def _drop_index(data: dict) -> None:
            next(row for row in data["families"] if row["id"] == "canon.characters.character").pop("index")
        self.rewrite_json("registry.json", _drop_index)
        result = self.run_check("--sync-indexes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lookup = self.run_check("--lookup", "canon.characters.character")
        self.assertEqual(lookup.returncode, 0, lookup.stdout)
        self.assertNotIn("index", json.loads(lookup.stdout))
        self.assertEqual(json.loads(lookup.stdout)["catalog"], "canon")

    def test_registered_collection_index_is_opt_in(self) -> None:
        """A collection directory may host a registered index when it has a reading boundary."""
        target = self.root / "canon/characters/index.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# 人物设定\n\n> 版本：v0.1.0 · 等级：L1\n> 更新：2026-09-12\n> 状态：draft\n\n---\n\n## 本级文件\n\n<!-- GENERATED_FILE_LIST:START -->\n\n<!-- GENERATED_FILE_LIST:END -->\n", encoding="utf-8")
        self.add_root_asset("canon/characters/index.md", "index", "character_index_probe")
        self.rewrite_json("registry.json", lambda data: data["indexes"].append({"path": "canon/characters/index.md", "directory": "canon/characters", "children": []}))
        self.assertEqual(self.run_check("--sync-indexes").returncode, 0)
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_content_instance_in_root_rejected(self) -> None:
        """Content instances cannot be smuggled into the root registry."""
        result = self.run_check("--show-template", "setting")
        self.assertEqual(result.returncode, 0, result.stdout)
        (self.root / "canon/world.md").write_text(result.stdout, encoding="utf-8")
        self.rewrite_json("canon/assets.json", lambda data: data.update(entries=[row for row in data["entries"] if row["path"] != "canon/world.md"]))
        self.add_root_asset("canon/world.md", "setting", "root_world_probe", "L3")
        self.assert_rejected(self.run_check(), 3)

    def test_lookup_and_template_after_layout(self) -> None:
        """Renames must leave family lookup, templates and index sync usable."""
        lookup = self.run_check("--lookup", "work.unit.task")
        self.assertEqual(lookup.returncode, 0, lookup.stdout + lookup.stderr)
        self.assertEqual(json.loads(lookup.stdout)["path_pattern"], "work/units/{unit_id}/task.md")
        template_result = self.run_check("--show-template", "task")
        self.assertEqual(template_result.returncode, 0, template_result.stdout)
        sync = self.run_check("--sync-indexes")
        self.assertEqual(sync.returncode, 0, sync.stdout + sync.stderr)

    def test_retracted_families_are_unknown(self) -> None:
        """Unused decision and delta families are no longer a second authority."""
        for family in ("work.unit.decision", "work.unit.delta"):
            with self.subTest(family=family):
                self.assert_rejected(self.run_check("--lookup", family), 2)



if __name__ == "__main__":
    unittest.main()

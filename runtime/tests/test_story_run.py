"""CLI integration tests for full units; production fixtures never touch the source workspace."""
from __future__ import annotations

import re
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_RUNTIME = Path(__file__).resolve().parents[1]
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))
SOURCE = _RUNTIME.parent

from contract_schema import read_json
from hygiene import template
from durable import digest


class StoryRunTests(unittest.TestCase):
    def setUp(self) -> None:
        """Copy the workspace and create neutral, catalogued content slots."""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "lab"
        shutil.copytree(SOURCE, self.root, ignore=shutil.ignore_patterns("__pycache__", "publication_journal", "runs", ".git"))
        self.schema = read_json(self.root / "control/schema.json")
        self.current = read_json(self.root / "current.json")
        self.shell = template(self.schema, "candidate")
        self.order = ["chapter_c", "chapter_a", "chapter_b"]
        self.paths = {chapter: f"work/units/unit_a/drafts/{chapter}.md" for chapter in self.order}
        for name, kind, level in (("core/promise.md", "core", "L1"), ("design/route.md", "route", "L2"),
                                  ("design/volumes/volume_a.md", "volume", "L2"), ("design/units/unit_a.md", "unit", "L2")):
            self.write(name, re.sub(r"〔填写[^〕]*〕", "测试：完整体验与接续。", template(self.schema, kind)))
            self.register(name, kind, level, "formal", "accepted")
        for name in self.paths.values():
            self.write(name, self.shell)
            self.register(name, "candidate", "L3", "provisional", "active")
        actors = {"identities": [{"id": "writer", "roles": ["writer"]}, {"id": "reviewer", "roles": ["reviewer"]}],
                  "instances": [{"id": "writer_instance", "identity_id": "writer", "role": "writer"},
                                {"id": "review_instance", "identity_id": "reviewer", "role": "reviewer"}]}
        self.write("work/units/unit_a/actors.json", json.dumps(actors))
        self.register("work/units/unit_a/actors.json", "machine_process", "L2", "reference", "active")
        self.set_stage("unit_design")
        result = self.command("--sync-indexes")
        self.assertEqual(result.returncode, 0, result.stdout)
        sources = ["design/volumes/volume_a.md", "design/units/unit_a.md"]
        self.plan = {"schema": self.schema["story"]["plan_schema"], "unit_id": "unit_a", "volume_ref": sources[0],
                     "unit_design_ref": sources[1], "chapter_order": self.order, "chapter_paths": self.paths,
                     "batch_groups": [self.order], "continuity_read_set": [],
                     "source_hashes": {name: digest((self.root / name).read_bytes()) for name in sources},
                     "writer_id": "writer", "reviewer_id": "reviewer", "predecessor_unit_id": None}

    def write(self, name: str, value: str) -> None:
        """Write only temporary fixtures using deterministic newlines."""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8", newline="\n")

    def register(self, name: str, kind: str, level: str, authority: str, lifecycle: str) -> None:
        """Register a fixture in its own domain rather than growing root instance lists."""
        path = name.split("/")[0] + "/assets.json"
        catalog = read_json(self.root / path)
        catalog["entries"] = [entry for entry in catalog["entries"] if entry["path"] != name]
        catalog["entries"].append({"path": name, "type": kind, "level": level, "owner": name.replace("/", "_"),
                                   "authority": authority, "lifecycle": lifecycle, "purpose": "neutral test fixture"})
        self.write(path, json.dumps(catalog, ensure_ascii=False))

    def set_stage(self, stage: str, unit: str = "unit_a") -> None:
        """Simulate an explicit parent-authorized stage change."""
        self.current.update(stage=stage, unit_id=unit, status="in_progress", blocker=None,
                            entry="control/production_flow.md", read_group="production_review")
        self.write("current.json", json.dumps(self.current, ensure_ascii=False))

    def evidence(self, note: str = "neutral acceptance evidence", severity: str = "advice") -> list[dict]:
        """Build one schema-shaped review evidence row against the first planned chapter."""
        return [{"chapter_id": self.order[0], "location": "anchor", "impact": "整单元阅读判断",
                 "action": note, "severity": severity}]

    def decision(self, body_hash: str, outcome: str = "accept", severity: str = "advice",
                 return_scope: str = "", preserve: str = "") -> dict:
        """Build one independent review decision bound to the current unit."""
        return {"schema": "story.review_decision.v1", "unit_id": self.current["unit_id"], "reviewer_id": "reviewer",
                "reviewer_instance_id": "review_instance", "body_hash": body_hash, "outcome": outcome,
                "evidence": self.evidence(severity=severity), "return_scope": return_scope, "preserve": preserve}

    def command(self, *args: str) -> subprocess.CompletedProcess:
        """Invoke the real public CLI in the temporary copy."""
        return subprocess.run([sys.executable, "-B", "-X", "utf8", str(self.root / "runtime/cli.py"), *args],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8")

    def action(self, action: str, request: dict, success: bool = True) -> dict:
        """Assert command success or refusal and return its structured output."""
        result = self.command("--story-action", action, "--request-json", json.dumps(request, ensure_ascii=False))
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return json.loads(result.stdout)

    def test_trial_replays_locked_batch_without_exposing_answer(self) -> None:
        """Compare pack inputs and keep completed text and mutation authority out of the trial."""
        original = self.draft_unit()
        trial = self.action("trial_writer", {"batch_index": 0})
        for key in ("unit_outline", "volume_route", "continuity", "entry_context", "style_standard"):
            self.assertEqual(original[key], trial[key])
        self.assertEqual(trial["write_set"], [])
        self.assertNotIn("pack_id", trial)
        self.assertEqual([row["chapter_id"] for row in trial["chapters"]], self.order)
        self.assertTrue(all(set(row) == {"chapter_id", "title"} for row in trial["chapters"]))
        self.set_stage("review", self.plan["unit_id"])
        cold = self.action("cold", {})
        self.assertNotIn("style_standard", cold)
        verify = self.action("verify", {"body_hash": cold["body_hash"], "cold_observations": ["first impression"]})
        self.assertEqual(verify["style_standard"], trial["style_standard"])

    def test_init_chapters_reuses_ids_and_refuses_conflicting_titles(self) -> None:
        """Exercise fresh slots and retries through the public CLI."""
        self.set_stage("unit_design", "fresh_slots")
        request = {"unit_design_ref": self.plan["unit_design_ref"], "titles": ["Arrival", "Departure"]}
        slots = self.action("init_chapters", request)
        self.assertEqual(len(set(slots["chapter_order"])), 2)
        self.assertEqual(slots, self.action("init_chapters", request))
        self.action("init_chapters", dict(request, titles=["Other", "Departure"]), False)
        for chapter, title in zip(slots["chapter_order"], request["titles"]):
            path = self.root / slots["chapter_paths"][chapter]
            self.assertEqual(path.read_text(encoding="utf-8").splitlines()[0], "# " + title)

    def draft_unit(self) -> dict:
        """Produce one whole neutral batch without any per-chapter user handoff."""
        self.action("plan", self.plan)
        self.set_stage("write", self.plan["unit_id"])
        pack = self.action("writer", {"batch_index": 0})
        self.assertEqual([row["chapter_id"] for row in pack["chapters"]], self.order)
        for chapter, name in self.paths.items():
            self.write(name, self.shell + f"neutral {chapter} anchor.\n")
        self.action("checkpoint", {"batch_index": 0, "completed_ids": self.order, "pack_id": pack["pack_id"]})
        return pack

    def accept_unit(self, open_threads: list | None = None) -> dict:
        """Cold-read, verify and explicitly accept the same full-unit hash."""
        if open_threads is None:
            open_threads = []
        self.draft_unit()
        self.set_stage("review", self.plan["unit_id"])
        cold = self.action("cold", {})
        self.assertNotIn("verify_read", cold)
        self.assertNotIn("unit_design", cold)
        self.assertEqual(cold["prompts"], self.schema["story"]["cold_prompts"])
        self.assertEqual([row["chapter_id"] for row in cold["chapters"]], self.order)
        verify = self.action("verify", {"body_hash": cold["body_hash"], "cold_observations": ["neutral reading observation"]})
        self.assertEqual(verify["prompts"], self.schema["story"]["verify_prompts"])
        self.action("decision", self.decision(cold["body_hash"]))
        self.set_stage("accept", self.plan["unit_id"])
        name = self.paths[self.order[0]]
        delta = {"schema": "story.continuity.v1", "unit_id": self.current["unit_id"], "body_hash": cold["body_hash"],
                 "facts": [{"chapter_path": name, "chapter_hash": digest((self.root / name).read_bytes()),
                            "anchor": "neutral", "character_knowledge": {}, "fact": "neutral fact"}],
                 "open_threads": list(open_threads), "closed_threads": [], "status": {}, "consumer": "next_unit"}
        before = (self.root / "current.json").read_bytes()
        result = self.action("publish", {"confirm_body_hash": cold["body_hash"], "delta": delta})
        self.assertEqual(before, (self.root / "current.json").read_bytes())
        return result

    def test_whole_unit_publication_and_next_context(self) -> None:
        """Full CLI path preserves story order and feeds only committed formal continuity."""
        self.assertEqual(self.accept_unit()["result"], "PUBLISHED")
        rows = read_json(self.root / "book/catalog.json")["entries"]
        self.assertEqual([row["chapter_id"] for row in rows], self.order)
        next_context = self.action("next", {"source_unit_id": "unit_a"})
        self.assertEqual(next_context["result"], "NEXT_CONTEXT_READY")
        self.assertEqual(next_context["continuity"]["facts"][0]["chapter_path"], f"book/chapters/{self.order[0]}.md")
        check = self.command()
        self.assertEqual(check.returncode, 0, check.stdout)
        self.write(f"book/chapters/{self.order[0]}.md", "tampered formal")
        self.action("next", {"source_unit_id": "unit_a"}, False)

    def test_wrong_identity_and_outside_write_set_are_rejected(self) -> None:
        """Wrong pack IDs and control edits cannot be hidden by a valid-looking chapter."""
        self.action("plan", self.plan)
        self.set_stage("write")
        pack = self.action("writer", {"batch_index": 0})
        first = self.order[0]
        self.write(self.paths[first], self.shell + "neutral body.\n")
        self.action("checkpoint", {"batch_index": 0, "completed_ids": [first], "pack_id": "wrong"}, False)
        self.write("control/unexpected.json", "{}")
        result = self.action("checkpoint", {"batch_index": 0, "completed_ids": [first], "pack_id": pack["pack_id"]}, False)
        self.assertIn("outside_write_set", result["action"])

    def test_unfinished_unit_and_unverified_decision_are_rejected(self) -> None:
        """Partial bodies and missing cold/verify gates do not grant acceptance."""
        self.action("writer", {"batch_index": 0}, False)
        self.draft_unit()
        self.set_stage("review", self.plan["unit_id"])
        cold = self.action("cold", {})
        self.action("decision", self.decision(cold["body_hash"]), False)
        self.action("verify", {"body_hash": "stale", "cold_observations": ["test"]}, False)

    def test_design_has_full_outline_inputs_and_content_only_gate(self) -> None:
        """Unit design comes from the approved promise, longline and volume, with six slots."""
        catalog = read_json(self.root / "design/assets.json")
        next(row for row in catalog["entries"] if row["path"] == "design/units/unit_a.md")["authority"] = "provisional"
        self.write("design/assets.json", json.dumps(catalog))
        self.write("design/units/unit_a.md", template(self.schema, "unit"))
        pack = self.action("design", {"read_set": ["core/promise.md", "design/route.md", "design/volumes/volume_a.md"],
                                      "write_path": "design/units/unit_a.md"})
        self.assertEqual(len(self.schema["types"]["unit"]["headings"]["required_h2"]), 6)
        self.assertEqual(pack["slot_prompts"], self.schema["types"]["unit"]["slot_prompts"])
        self.assertEqual(pack["human_acceptance"], self.schema["types"]["unit"]["human_acceptance"])
        for prompt in pack["slot_prompts"].values():
            self.assertIn(f"〔填写：{prompt}〕", pack["slot_document"])
        self.action("design_check", {"pack_id": pack["pack_id"]}, False)
        blank = re.sub(r"〔填写[^〕]*〕", "", template(self.schema, "unit"))
        self.write("design/units/unit_a.md", blank)
        self.action("design_check", {"pack_id": pack["pack_id"]}, False)
        partial = blank.replace("## 目标\n", "## 目标\n\n一个非空节，不能代替其余五节。\n")
        self.write("design/units/unit_a.md", partial)
        self.action("design_check", {"pack_id": pack["pack_id"]}, False)
        self.write("design/units/unit_a.md", re.sub(r"〔填写[^〕]*〕", "完整的中性设计内容。", template(self.schema, "unit")))
        result = self.action("design_check", {"pack_id": pack["pack_id"]})
        self.assertEqual(result["result"], "DESIGN_READY_FOR_USER")
        self.assertFalse(result["literary_acceptance"])
        self.assertEqual(result["human_acceptance"], pack["human_acceptance"])

    def test_unit_semantic_fields_fail_closed(self) -> None:
        """Unknown slot, missing acceptance item and unsupported prompt fields are refused."""
        import copy
        from contract_schema import validate_schema
        for field in ("slot_prompts", "human_acceptance"):
            modified = copy.deepcopy(self.schema)
            modified["types"]["unit"][field]["未知字段"] = "not supported"
            with self.assertRaises(ValueError):
                validate_schema(modified)
        modified = copy.deepcopy(self.schema)
        del modified["types"]["unit"]["human_acceptance"]["能写"]
        with self.assertRaises(ValueError):
            validate_schema(modified)
        modified = copy.deepcopy(self.schema)
        modified["types"]["unit"]["prompt_override"] = "not supported"
        with self.assertRaises(ValueError):
            validate_schema(modified)

    def test_filled_unit_handles_line_endings_and_fenced_headings(self) -> None:
        """Real sections, not fenced examples or comments, determine slot completion."""
        from hygiene import filled_unit
        complete = re.sub(r"〔填写[^〕]*〕", "中性内容。", template(self.schema, "unit"))
        filled_unit(self.schema, complete.replace("\n", "\r\n"))
        filled_unit(self.schema, complete.replace("## 边界", "```text\n## 目标\n```\n\n## 边界"))
        blank = re.sub(r"〔填写[^〕]*〕", "<!-- 待填 -->\n\n### 只有标题", template(self.schema, "unit"))
        with self.assertRaisesRegex(ValueError, "content_slot_unfilled"):
            filled_unit(self.schema, blank)

    def test_approved_placeholder_cannot_enter_writer(self) -> None:
        """An approval label alone cannot promote template instructions into author input."""
        path = "design/units/unit_a.md"
        self.write(path, template(self.schema, "unit"))
        self.plan["source_hashes"][path] = digest((self.root / path).read_bytes())
        result = self.action("plan", self.plan, False)
        self.assertIn("plan_design_unfilled_or_malformed", result["action"])

    def test_writer_sees_completed_design_not_designer_prompts(self) -> None:
        """Writer compilation does not attach the designer rubric or slot instructions."""
        self.action("plan", self.plan)
        self.set_stage("write")
        pack = self.action("writer", {"batch_index": 0})
        encoded = json.dumps(pack, ensure_ascii=False)
        self.assertNotIn("〔填写", encoded)
        self.assertNotIn("slot_prompts", pack)
        self.assertNotIn("human_acceptance", pack)

    def loaded(self) -> tuple[dict, dict, dict, dict]:
        """Load the temporary workspace the same way the CLI resolves catalogs."""
        from catalogs import resolve
        registry = read_json(self.root / "registry.json")
        schema = read_json(self.root / "control/schema.json")
        assets, _ = resolve(self.root, registry, schema)
        return registry, schema, assets, read_json(self.root / "current.json")

    def test_plan_preflight_failure_writes_nothing(self) -> None:
        """Catalog refusal happens before a plan file is created."""
        import story_run
        registry, schema, assets, current = self.loaded()
        with patch("story_run.prepare_instance", side_effect=ValueError("catalog_fail")):
            with self.assertRaisesRegex(ValueError, "catalog_fail"):
                story_run.dispatch(self.root, registry, schema, assets, current, "plan", self.plan)
        self.assertFalse((self.root / "work/units/unit_a/plan.json").exists())

    def test_plan_append_failure_rolls_back_own_file(self) -> None:
        """A failed catalog append deletes only this commit's plan bytes."""
        import story_run
        registry, schema, assets, current = self.loaded()
        with patch("story_run.append_instance", side_effect=ValueError("catalog_fail")):
            with self.assertRaisesRegex(ValueError, "catalog_fail"):
                story_run.dispatch(self.root, registry, schema, assets, current, "plan", self.plan)
        self.assertFalse((self.root / "work/units/unit_a/plan.json").exists())

    def test_plan_rollback_keeps_foreign_bytes(self) -> None:
        """Rollback must not delete a plan whose fingerprint no longer matches this write."""
        import story_run
        registry, schema, assets, current = self.loaded()
        target = self.root / "work/units/unit_a/plan.json"

        def _boom(*args: object, **kwargs: object) -> None:
            target.write_text("tampered-plan\n", encoding="utf-8")
            raise ValueError("catalog_fail")

        with patch("story_run.append_instance", side_effect=_boom):
            with self.assertRaisesRegex(ValueError, "plan_commit_interrupted_fingerprint_mismatch"):
                story_run.dispatch(self.root, registry, schema, assets, current, "plan", self.plan)
        self.assertEqual(target.read_text(encoding="utf-8"), "tampered-plan\n")

    def test_plan_recovers_matching_interrupted_file(self) -> None:
        """A matching plan file with a missing catalog row completes the joint commit."""
        from durable import atomic_json
        atomic_json(self.root / "work/units/unit_a/plan.json", self.plan)
        payload = self.action("plan", self.plan)
        self.assertEqual(payload["result"], "PLAN_READY")
        rows = read_json(self.root / "work/assets.json")["entries"]
        self.assertTrue(any(row["path"] == "work/units/unit_a/plan.json" for row in rows))

    def provision_unit(self, unit: str, chapters: list[str], predecessor: str | None) -> None:
        """Register a follow-on unit against the same approved volume without rewriting old drafts."""
        design = f"design/units/{unit}.md"
        self.write(design, re.sub(r"〔填写[^〕]*〕", "测试：完整体验与接续。", template(self.schema, "unit")))
        self.register(design, "unit", "L2", "formal", "accepted")
        self.order = chapters
        self.paths = {chapter: f"work/units/{unit}/drafts/{chapter}.md" for chapter in chapters}
        for name in self.paths.values():
            self.write(name, self.shell)
            self.register(name, "candidate", "L3", "provisional", "active")
        actors = {"identities": [{"id": "writer", "roles": ["writer"]}, {"id": "reviewer", "roles": ["reviewer"]}],
                  "instances": [{"id": "writer_instance", "identity_id": "writer", "role": "writer"},
                                {"id": "review_instance", "identity_id": "reviewer", "role": "reviewer"}]}
        self.write(f"work/units/{unit}/actors.json", json.dumps(actors))
        self.register(f"work/units/{unit}/actors.json", "machine_process", "L2", "reference", "active")
        sources = ["design/volumes/volume_a.md", design]
        continuity = [f"continuity/units/{predecessor}.json"] if predecessor else []
        self.plan = {"schema": self.schema["story"]["plan_schema"], "unit_id": unit, "volume_ref": sources[0],
                     "unit_design_ref": sources[1], "chapter_order": chapters, "chapter_paths": self.paths,
                     "batch_groups": [chapters], "continuity_read_set": continuity,
                     "source_hashes": {name: digest((self.root / name).read_bytes()) for name in [*sources, *continuity]},
                     "writer_id": "writer", "reviewer_id": "reviewer", "predecessor_unit_id": predecessor}
        self.set_stage("unit_design", unit)
        result = self.command("--sync-indexes")
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_route_and_volume_use_design_path(self) -> None:
        """Longline and volume are created through the same design gate from approved upstream files."""
        catalog = read_json(self.root / "design/assets.json")
        for row in catalog["entries"]:
            if row["path"] in {"design/route.md", "design/volumes/volume_a.md"}:
                row["authority"] = "provisional"
                row["lifecycle"] = "active"
        self.write("design/assets.json", json.dumps(catalog))
        self.write("design/route.md", template(self.schema, "route"))
        self.action("design", {"read_set": ["core/promise.md"], "write_path": "design/volumes/volume_a.md"}, False)
        pack = self.action("design", {"read_set": ["core/promise.md"], "write_path": "design/route.md"})
        self.assertEqual(pack["design_type"], "route")
        self.assertEqual(pack["slot_prompts"], self.schema["types"]["route"]["slot_prompts"])
        for prompt in pack["slot_prompts"].values():
            self.assertIn(f"〔填写：{prompt}〕", pack["slot_document"])
        self.action("design_check", {"pack_id": pack["pack_id"]}, False)
        self.write("design/route.md", re.sub(r"〔填写[^〕]*〕", "完整的中性长线。", template(self.schema, "route")))
        ready = self.action("design_check", {"pack_id": pack["pack_id"]})
        self.assertEqual(ready["result"], "DESIGN_READY_FOR_USER")
        self.assertEqual(ready["human_acceptance"], self.schema["types"]["route"]["human_acceptance"])
        catalog = read_json(self.root / "design/assets.json")
        next(row for row in catalog["entries"] if row["path"] == "design/route.md").update(authority="formal", lifecycle="accepted")
        self.write("design/assets.json", json.dumps(catalog))
        self.write("design/volumes/volume_a.md", template(self.schema, "volume"))
        self.action("design", {"read_set": ["core/promise.md"], "write_path": "design/volumes/volume_a.md"}, False)
        volume = self.action("design", {"read_set": ["core/promise.md", "design/route.md"], "write_path": "design/volumes/volume_a.md"})
        self.assertEqual(volume["design_type"], "volume")
        self.assertEqual(volume["slot_prompts"], self.schema["types"]["volume"]["slot_prompts"])
        self.write("design/volumes/volume_a.md", re.sub(r"〔填写[^〕]*〕", "完整的中性卷纲。", template(self.schema, "volume")))
        checked = self.action("design_check", {"pack_id": volume["pack_id"]})
        self.assertFalse(checked["literary_acceptance"])

    def test_return_requires_blocking_evidence_not_preference(self) -> None:
        """Advice cannot force a return; accept cannot carry blocking issues."""
        self.draft_unit()
        self.set_stage("review", self.plan["unit_id"])
        cold = self.action("cold", {})
        self.action("verify", {"body_hash": cold["body_hash"], "cold_observations": ["neutral reading observation"]})
        self.action("decision", self.decision(cold["body_hash"], outcome="prose_return", severity="advice",
                                              return_scope="表达", preserve="已写事件"), False)
        self.action("decision", self.decision(cold["body_hash"], severity="blocking"), False)
        returned = self.action("decision", self.decision(cold["body_hash"], outcome="prose_return", severity="blocking",
                                                         return_scope="仅回表达", preserve="已完成事件与人物关系"))
        self.assertEqual(returned["result"], "REVIEW_RETURN")

    def test_open_thread_survives_latest_increment_only(self) -> None:
        """A still-open prior thread cannot vanish when the next unit only reads the latest snapshot."""
        thread = {"id": "old_promise", "state": "open", "summary": "仍有效的旧承诺", "source_unit_id": "unit_a"}
        self.assertEqual(self.accept_unit(open_threads=[thread])["result"], "PUBLISHED")
        first = self.action("next", {"source_unit_id": "unit_a"})
        self.assertEqual(first["continuity"]["open_threads"][0]["id"], "old_promise")
        self.provision_unit("unit_b", ["chapter_d", "chapter_e", "chapter_f"], "unit_a")
        self.draft_unit()
        self.set_stage("review", "unit_b")
        cold = self.action("cold", {})
        self.action("verify", {"body_hash": cold["body_hash"], "cold_observations": ["second unit observation"]})
        self.action("decision", self.decision(cold["body_hash"]))
        self.set_stage("accept", "unit_b")
        name = self.paths[self.order[0]]
        base = {"schema": "story.continuity.v1", "unit_id": "unit_b", "body_hash": cold["body_hash"],
                "facts": [{"chapter_path": name, "chapter_hash": digest((self.root / name).read_bytes()),
                           "anchor": "neutral", "character_knowledge": {}, "fact": "unit b fact"}],
                "closed_threads": [], "status": {}, "consumer": "next_unit"}
        dropped = self.action("publish", {"confirm_body_hash": cold["body_hash"], "delta": dict(base, open_threads=[])}, False)
        self.assertIn("open_thread_dropped", json.dumps(dropped, ensure_ascii=False))
        carried = [{"id": "old_promise", "state": "carried", "summary": "仍有效的旧承诺", "source_unit_id": "unit_a"}]
        self.assertEqual(self.action("publish", {"confirm_body_hash": cold["body_hash"], "delta": dict(base, open_threads=carried)})["result"], "PUBLISHED")
        latest = self.action("next", {"source_unit_id": "unit_b"})
        self.assertEqual([row["id"] for row in latest["continuity"]["open_threads"]], ["old_promise"])
        self.provision_unit("unit_c", ["chapter_g", "chapter_h", "chapter_i"], "unit_b")
        self.action("plan", self.plan)
        self.set_stage("write", "unit_c")
        pack = self.action("writer", {"batch_index": 0})
        encoded = json.dumps(pack["continuity"], ensure_ascii=False)
        self.assertIn("old_promise", encoded)
        self.assertEqual(len(pack["continuity"]), 1)
        self.assertTrue(pack["continuity"][0]["path"].endswith("unit_b.json"))


if __name__ == "__main__":
    unittest.main()

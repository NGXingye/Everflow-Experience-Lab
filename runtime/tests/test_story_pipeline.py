"""Neutral temporary fixtures for whole-unit writing and independent reading gates."""
from __future__ import annotations

import re
import copy
import sys
import tempfile
import unittest
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1]
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))
SOURCE = _RUNTIME.parent

import story_pipeline as pipeline
from publication import read_published_context
from contract_schema import read_json
from hygiene import template


class StoryPipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        """Build three empty, registered chapter slots against the real contract."""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.schema = read_json(SOURCE / "control/schema.json")
        self.registry = read_json(SOURCE / "registry.json")
        self.registry.update(identities=[{"id": "writer_a", "roles": ["writer"]}, {"id": "reviewer_b", "roles": ["reviewer"]}],
                             instances=[{"id": "writer_instance", "identity_id": "writer_a", "role": "writer"},
                                        {"id": "review_instance", "identity_id": "reviewer_b", "role": "reviewer"}], assets={})
        self.write("design/volumes/volume_a.md", re.sub(r"〔填写[^〕]*〕", "测试卷目标。", template(self.schema, "volume")))
        self.write("design/units/unit_a.md", re.sub(r"〔填写[^〕]*〕", "测试完整单元。", template(self.schema, "unit")))
        for name, kind in (("design/volumes/volume_a.md", "volume"), ("design/units/unit_a.md", "unit")):
            self.registry["assets"][name] = {"type": kind, "level": "L2", "authority": "formal", "lifecycle": "accepted"}
        self.shell = template(self.schema, "candidate")
        order = ["chapter_c", "chapter_a", "chapter_b"]
        paths = {chapter: f"work/units/unit_a/drafts/{chapter}.md" for chapter in order}
        for name in paths.values():
            self.write(name, self.shell)
            self.registry["assets"][name] = {"type": "candidate", "level": "L3", "authority": "provisional", "lifecycle": "active"}
        sources = ["design/volumes/volume_a.md", "design/units/unit_a.md"]
        self.plan = {"schema": self.schema["story"]["plan_schema"], "unit_id": "unit_a", "volume_ref": sources[0],
                     "unit_design_ref": sources[1], "chapter_order": order, "chapter_paths": paths,
                     "batch_groups": [order], "continuity_read_set": [],
                     "source_hashes": {name: pipeline._hash((self.root / name).read_bytes()) for name in sources},
                     "predecessor_unit_id": None, "writer_id": "writer_a", "reviewer_id": "reviewer_b"}
        pipeline.create_unit_plan(self.root, self.registry, self.schema, self.plan)

    def write(self, name: str, text: str) -> None:
        """Write neutral test data only under the temporary root."""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def complete(self) -> None:
        """Persist and checkpoint every chapter in explicit story order."""
        for chapter, name in self.plan["chapter_paths"].items():
            self.write(name, self.shell + f"neutral {chapter} anchor.\n")
        pipeline.checkpoint_batch(self.root, self.registry, self.schema, "unit_a", 0, self.plan["chapter_order"])

    def test_continuous_batch_checkpoint_and_rewrite_refusal(self) -> None:
        """One pack contains three ordered chapters; resume protects its completed prefix."""
        pack = pipeline.compile_writer_batch(self.root, self.registry, self.schema, "unit_a", 0)
        self.assertEqual([row["chapter_id"] for row in pack["chapters"]], self.plan["chapter_order"])
        first = self.plan["chapter_order"][0]
        name = self.plan["chapter_paths"][first]
        self.write(name, self.shell + "neutral completed chapter.\n")
        pipeline.checkpoint_batch(self.root, self.registry, self.schema, "unit_a", 0, [first])
        resumed = pipeline.compile_writer_batch(self.root, self.registry, self.schema, "unit_a", 0)
        self.assertEqual(self.plan["chapter_order"][1:], [row["chapter_id"] for row in resumed["chapters"]])
        self.assertIn("neutral completed", resumed["completed_prefix"][-1]["tail"])
        self.write(name, self.shell + "changed old chapter.\n")
        with self.assertRaisesRegex(ValueError, "rewrite"):
            pipeline.checkpoint_batch(self.root, self.registry, self.schema, "unit_a", 0, [first])

    def test_review_and_acceptance_bind_exact_full_body(self) -> None:
        """A partial unit cannot be reviewed and the author cannot approve it."""
        with self.assertRaisesRegex(ValueError, "incomplete"):
            pipeline.build_unit_review_package(self.root, self.registry, self.schema, "unit_a")
        self.complete()
        package = pipeline.build_unit_review_package(self.root, self.registry, self.schema, "unit_a")
        decision = {"schema": "story.review_decision.v1", "unit_id": "unit_a", "reviewer_id": "writer_a",
                    "reviewer_instance_id": "review_instance", "body_hash": package["body_hash"], "outcome": "accept",
                    "evidence": [{"chapter_id": self.plan["chapter_order"][0], "location": "neutral", "impact": "阅读判断",
                                  "action": "ok", "severity": "advice"}], "return_scope": "", "preserve": ""}
        with self.assertRaisesRegex(ValueError, "identity"):
            pipeline.validate_review_decision(package, decision, self.registry, self.schema)
        decision.update(reviewer_id="reviewer_b", body_hash="stale")
        with self.assertRaisesRegex(ValueError, "stale"):
            pipeline.validate_review_decision(package, decision, self.registry, self.schema)
        name = next(iter(self.plan["chapter_paths"].values()))
        self.write(name, self.shell + "changed.\n")
        with self.assertRaisesRegex(ValueError, "rewrite"):
            pipeline.build_unit_review_package(self.root, self.registry, self.schema, "unit_a")

    def test_unapproved_or_changed_source_rejected(self) -> None:
        """Every read rechecks source authority and immutable input fingerprints."""
        self.registry["assets"][self.plan["volume_ref"]]["authority"] = "provisional"
        with self.assertRaisesRegex(ValueError, "formal"):
            pipeline.compile_writer_batch(self.root, self.registry, self.schema, "unit_a", 0)
        self.registry["assets"][self.plan["volume_ref"]]["authority"] = "formal"
        self.write(self.plan["volume_ref"], "changed")
        with self.assertRaisesRegex(ValueError, "source_hashes"):
            pipeline.compile_writer_batch(self.root, self.registry, self.schema, "unit_a", 0)

    def test_paths_json_and_missing_actors_fail_closed(self) -> None:
        """Reject traversal, duplicate JSON keys, NaN and actor bypass."""
        for name in ("work/../plan.json", "x:y", "../x"):
            with self.assertRaises(ValueError):
                pipeline._relative(self.root, name)
        for value in ('{"a":1,"a":2}', '{"a":NaN}'):
            self.write("bad.json", value)
            with self.assertRaises(ValueError):
                read_json(self.root / "bad.json")
        with self.assertRaisesRegex(ValueError, "actors"):
            pipeline.compile_writer_batch(self.root, {key: value for key, value in self.registry.items() if key != "identities"}, self.schema, "unit_a", 0)

    def test_checkpoint_cannot_shrink_or_skip_batches(self) -> None:
        """Progress cannot retreat and later batches require a completed predecessor."""
        self.complete()
        with self.assertRaisesRegex(ValueError, "shrink"):
            pipeline.checkpoint_batch(self.root, self.registry, self.schema, "unit_a", 0, self.plan["chapter_order"][:1])
        plan = copy.deepcopy(self.plan)
        plan["unit_id"] = "unit_next"
        plan["chapter_paths"] = {chapter: name.replace("unit_a/", "unit_next/") for chapter, name in plan["chapter_paths"].items()}
        plan["batch_groups"] = [[self.plan["chapter_order"][0]], self.plan["chapter_order"][1:]]
        for name in plan["chapter_paths"].values():
            self.write(name, self.shell)
            self.registry["assets"][name] = {"type": "candidate", "level": "L3", "authority": "provisional"}
        pipeline.create_unit_plan(self.root, self.registry, self.schema, plan)
        with self.assertRaisesRegex(ValueError, "checkpoint_missing"):
            pipeline.compile_writer_batch(self.root, self.registry, self.schema, "unit_next", 1)

    def test_next_context_requires_synchronized_continuity(self) -> None:
        """A missing snapshot is not a usable next-unit context."""
        with self.assertRaisesRegex(ValueError, "missing_commit"):
            read_published_context(self.root, self.registry, self.schema, "unit_a")


if __name__ == "__main__":
    unittest.main()

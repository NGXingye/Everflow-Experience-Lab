"""Isolated git-gate tests; never touch the source workspace repository."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1]
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))
SOURCE = _RUNTIME.parent

from contract_schema import read_json
from git_run import dispatch, gitignore_text


class GitRunTests(unittest.TestCase):
    def setUp(self) -> None:
        """Copy the lab without any existing git history."""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "lab"
        shutil.copytree(SOURCE, self.root, ignore=shutil.ignore_patterns("__pycache__", ".git", "publication_journal", "runs"))
        self.schema = read_json(self.root / "control/schema.json")
        self.author = {"author_name": "Lab Test", "author_email": "labtest@example.invalid"}

    def command(self, *args: str) -> subprocess.CompletedProcess:
        """Invoke the public CLI inside the temporary copy."""
        return subprocess.run([sys.executable, "-B", "-X", "utf8", str(self.root / "runtime/cli.py"), *args],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8")

    def action(self, action: str, request: dict | None = None, success: bool = True) -> dict:
        """Run one git action and return its JSON payload."""
        args = ["--git-action", action]
        if request is not None:
            args.extend(["--request-json", json.dumps(request, ensure_ascii=False)])
        result = self.command(*args)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return json.loads(result.stdout)

    def test_init_commit_snapshot_and_module_commit(self) -> None:
        """Main holds production; framework is a copy; later commits stay classified."""
        self.assertFalse(self.action("status")["initialized"])
        ready = self.action("init")
        self.assertEqual(ready["branch"], "main")
        self.assertEqual((self.root / ".gitignore").read_text(encoding="utf-8").replace("\r\n", "\n"), gitignore_text(self.schema))
        self.action("init", {}, False)
        lab = self.action("commit", {"module": "lab", "message": "Record the reusable lab skeleton.", **self.author})
        self.assertEqual(lab["result"], "GIT_COMMITTED")
        self.assertEqual(lab["branch"], "main")
        snap = self.action("snapshot", {"branch": "framework"})
        self.assertEqual(snap["checkout"], "main")
        self.assertEqual(snap["from_commit"], lab["commit"])
        self.action("snapshot", {"branch": "framework"}, False)
        self.action("snapshot", {"branch": "main"}, False)
        status = self.action("status")
        self.assertEqual(status["branch"], "main")
        self.assertEqual(status["modules"]["runtime"], "clean")
        runtime_file = self.root / "runtime/git_run.py"
        runtime_file.write_text(runtime_file.read_text(encoding="utf-8") + "# classified\n", encoding="utf-8")
        readme = self.root / "README.md"
        original_readme = readme.read_text(encoding="utf-8")
        readme.write_text(original_readme + "\n", encoding="utf-8")
        classified = self.action("commit", {"module": "runtime", "message": "Keep runtime changes in their module.", **self.author})
        self.assertTrue(all(name.startswith("runtime/") for name in classified["files"]))
        self.assertNotIn("README.md", classified["files"])
        self.assertEqual(self.action("status")["modules"]["control"], "dirty")

    def test_secret_and_foundation_branch_are_refused(self) -> None:
        """Secrets cannot enter a commit and the snapshot branch cannot receive new commits."""
        dispatch(self.root, self.schema, "init", {})
        dispatch(self.root, self.schema, "commit", {"module": "lab", "message": "Baseline for refusal cases.", **self.author})
        dispatch(self.root, self.schema, "snapshot", {"branch": "framework"})
        (self.root / ".env").write_text("token=secret\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "git_secret_path_refused|git_module_clean"):
            dispatch(self.root, self.schema, "commit", {"module": "lab", "message": "Must not record secrets.", **self.author})
        subprocess.run(["git", "checkout", "framework"], cwd=self.root, check=True, capture_output=True, text=True)
        with self.assertRaisesRegex(ValueError, "foundation_branch_read_only"):
            dispatch(self.root, self.schema, "commit", {"module": "lab", "message": "Framework is a copy only.", **self.author})

    def test_remote_and_push_follow_schema_url(self) -> None:
        """Origin and push use the schema address; another URL or a dirty tree is refused."""
        bare = Path(self.temp.name) / "origin.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True, text=True)
        self.schema["git"]["remote_url"] = bare.resolve().as_uri()
        (self.root / "control/schema.json").write_text(json.dumps(self.schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.action("init")
        self.action("commit", {"module": "lab", "message": "Record a local baseline.", **self.author})
        self.action("snapshot", {"branch": "framework"})
        bound = self.action("remote")
        self.assertEqual(bound["url"], self.schema["git"]["remote_url"])
        self.assertFalse(self.action("remote")["created"])
        self.assertTrue(self.action("status")["remote_matches"])
        pushed = self.action("push", {"branch": "main"})
        self.assertEqual(pushed["result"], "GIT_PUSHED")
        self.action("push", {"branch": "framework"})
        heads = subprocess.run(["git", "ls-remote", "--heads", str(bare)], cwd=self.root, capture_output=True, text=True, check=True)
        self.assertIn("refs/heads/main", heads.stdout)
        self.assertIn("refs/heads/framework", heads.stdout)
        self.schema["git"]["remote_url"] = "https://github.com/NGXingye/Everflow-Experience-Lab.git"
        (self.root / "control/schema.json").write_text(json.dumps(self.schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.action("remote", None, False)
        self.action("push", {"branch": "other"}, False)
        (self.root / "README.md").write_text((self.root / "README.md").read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.schema["git"]["remote_url"] = bare.resolve().as_uri()
        (self.root / "control/schema.json").write_text(json.dumps(self.schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.action("push", {"branch": "main"}, False)


if __name__ == "__main__":
    unittest.main()

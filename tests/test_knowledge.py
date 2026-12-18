"""CLI의 설정 탐색 범위와 중앙 연결 검증을 확인합니다."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project"
        self.central = self.root / "central"
        for folder in (self.project, self.central):
            (folder / ".jal-knowledge").mkdir(parents=True)
            (folder / "docs").mkdir()
            (folder / "docs" / "note.md").write_text(f"# Sample {folder.name}", encoding="utf-8")
        self.config = self.project / ".jal-knowledge/config.toml"
        self.config.write_text('schema=1\nrole="project"\nknowledge="docs"\n', encoding="utf-8")
        (self.central / ".jal-knowledge/config.toml").write_text(
            'schema=1\nrole="central"\nknowledge="docs"\nrepository="wiki"\n', encoding="utf-8")

    def cli(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "jalsearch", "--cache-dir", str(self.root / "cache"), *args],
            cwd=self.project / "docs", env=dict(os.environ, JAL_KNOWLEDGE_HOME=str(self.root)),
            capture_output=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def test_nested_search_and_explicit_override(self):
        self.assertIn("project ok", self.cli("search", "Sample").stderr)
        with self.config.open("a", encoding="utf-8") as stream:
            stream.write('[central]\nrepository="wiki"\n')
        self.assertIn("locations.json", self.cli("map", code=2).stderr)
        self.assertIn("manual ok", self.cli("--source", "manual=.", "map").stderr)
        locations = self.root / "locations.json"
        locations.write_text(json.dumps({"wiki": str(self.project)}), encoding="utf-8")
        self.cli("map", code=2)
        locations.write_text(json.dumps({"wiki": str(self.central)}), encoding="utf-8")
        result = self.cli("search", "Sample")
        self.assertIn("Sample central", result.stdout)
        self.assertIn("Sample project", result.stdout)

    def test_boundary_and_invalid_configuration(self):
        boundary = self.project / "docs/.git"
        boundary.touch()
        self.assertIn("--source", self.cli("map", code=2).stderr)
        boundary.unlink()
        self.config.write_text('schema=1\nrole="project"\nknowledge="../central/docs"', encoding="utf-8")
        self.cli("map", code=2)
        self.config.write_text("schema = ", encoding="utf-8")
        self.cli("map", code=2)

    def test_curation_history_and_selection(self):
        from hashlib import sha256
        project = self.project / "docs"
        central = self.central / "docs"
        with self.config.open("a", encoding="utf-8") as stream:
            stream.write('[central]\nrepository="wiki"\n')
        (self.root / "locations.json").write_text(json.dumps({"wiki": str(self.central)}), encoding="utf-8")
        body = b"# Sample shared\n\n[proof](proof.txt)\n"
        digest = sha256(body).hexdigest()
        for folder in (project, central):
            (folder / "proof.txt").write_bytes(folder.parent.name.encode())
            (folder / "main.md").write_bytes(body)
        (central / "duplicate.md").write_bytes(body.replace(b"\n", b"\r\n"))
        (project / "old.md").write_bytes(body)
        (project / "waiting.md").write_bytes(body)
        (project / "independent.md").write_bytes(body)
        curated = dict(status="curated", sha256=digest)
        central_book = dict(schema=1, entries={
            "main.md": curated,
            "duplicate.md": dict(status="alias", representative="main.md", sha256=digest),
        })
        project_book = dict(schema=1, entries={
            "main.md": curated,
            "old.md": dict(status="retired", sha256=digest),
            "waiting.md": dict(status="pending", sha256=digest),
        }, central_repository="wiki", central_copies=[
            dict(project="main.md", central="main.md", sha256=digest),
        ])
        (central / ".jal-curation.json").write_text(json.dumps(central_book), encoding="utf-8")
        ledger = project / ".jal-curation.json"
        ledger.write_text(json.dumps(project_book), encoding="utf-8")
        for args in [("map",), ("search", "Sample")]:
            result = self.cli(*args).stdout
            self.assertNotIn("(central) main.md", result)
            self.assertNotIn("duplicate.md", result)
            self.assertNotIn("old.md", result)
            self.assertLess(result.index("(project) main.md"), result.index("independent.md"))
            self.assertGreater(result.index("waiting.md"), result.index("independent.md"))
            history = self.cli("--include-history", *args).stdout
            self.assertIn("old.md", history)
            self.assertIn("duplicate.md", history)
            self.assertIn("(central) main.md", history)
        self.assertIn("Sample shared", self.cli("search", "Sample", "--open", "1").stdout)
        self.assertIn(sha256(b"project").hexdigest(), self.cli("verify-attachment", "1:1:1").stdout)
        self.assertIn("old.md", self.cli("--source", "project=.", "map").stdout)
        project_book["central_repository"] = "other"
        ledger.write_text(json.dumps(project_book), encoding="utf-8")
        self.assertIn("(central) main.md", self.cli("map").stdout)
        (central / "main.md").write_bytes(b"# New\n")
        (project / "old.md").write_bytes(b"# Sample changed\n")
        result = self.cli("search", "Sample").stdout
        self.assertIn("duplicate.md", result)
        self.assertIn("old.md", result)
        ledger.write_text("{", encoding="utf-8")
        self.assertIn("정류", self.cli("map").stderr)

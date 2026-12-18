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

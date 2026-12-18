import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from jalsearch import Index


SYMPTOM = "원래 선택이 풀린다"
CANCEL = "취소하면 원래 선택을 복원한다."
SUCCESS = "성공하면 내보낸 객체의 새 선택을 유지한다."
TITLE = "익스포터 상태 관리"
APPLIES_WHEN = "샘플 데이터 내보내기 도구"
MARKDOWN_HEADING = "대체 도구 사례"


class IndexTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "cache"
        self.library = self.root / "library"
        self.exporter = self.root / "exporter"
        self.sources = {"library": self.library, "exporter": self.exporter}
        for source in self.sources.values():
            source.mkdir()
        self.index = Index(self.cache)

    def write(self, root, relative_path, text):
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def git(self, root, *args):
        return subprocess.check_output(
            ["git", "-C", str(root), *args], text=True
        ).strip()

    def hit_for(self, hits, source, heading):
        self.assertIsInstance(hits, list)
        matches = [
            hit for hit in hits if hit["source"] == source and hit["heading"] == heading
        ]
        self.assertEqual(len(matches), 1, hits)
        self.assertIsInstance(matches[0], dict)
        return matches[0]

    def test_finds_body_symptom_and_opens_only_the_matching_section(self):
        self.write(
            self.library,
            "cases/selection.md",
            f"---\ntype: Case\ntitle: {TITLE}\n"
            "description: 종료 경로별 선택 정책\n"
            f"applies_when: {APPLIES_WHEN}\n---\n\n"
            f"## 취소 경로\n취소하면 {SYMPTOM}.\n{CANCEL}\n\n"
            f"## 성공 경로\n{SUCCESS}\n",
        )
        self.write(
            self.exporter,
            "notes.md",
            f"# {TITLE}\n\n## {MARKDOWN_HEADING}\n대체 도구에서 {SYMPTOM}.\n",
        )
        self.git(self.library, "init", "--quiet")
        self.git(self.library, "add", "--", "cases/selection.md")
        self.git(
            self.library, "-c", "user.name=JalSearch Test",
            "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
            "commit", "--quiet", "-m", "검색 사례",
        )
        revision = self.git(self.library, "rev-parse", "HEAD")

        hits = self.index.search(SYMPTOM, self.sources)
        case = self.hit_for(hits, "library", "취소 경로")
        markdown = self.hit_for(hits, "exporter", MARKDOWN_HEADING)
        self.assertEqual(case["title"], TITLE)
        self.assertEqual(markdown["title"], TITLE)
        self.assertEqual(case["type"], "Case")
        self.assertEqual(case["description"], "종료 경로별 선택 정책")
        self.assertEqual(case["applies_when"], APPLIES_WHEN)
        self.assertEqual(Path(case["path"]).parts[-2:], ("cases", "selection.md"))
        self.assertTrue(case["version"])
        self.assertTrue(revision.startswith(str(case["version"])), case)

        section = self.index.open(case, self.sources)
        self.assertIsInstance(section, str)
        self.assertIn(SYMPTOM, section)
        self.assertIn(CANCEL, section)
        self.assertNotIn(SUCCESS, section)
        self.assertIn(SYMPTOM, self.index.open(markdown, self.sources))
        success = self.hit_for(
            self.index.search("새 선택", self.sources), "library", "성공 경로"
        )
        success_section = self.index.open(success, self.sources)
        self.assertIn(SUCCESS, success_section)
        self.assertNotIn(CANCEL, success_section)

        entries = self.index.map(self.sources)
        self.assertIsInstance(entries, list)
        for hit in (case, markdown):
            with self.subTest(source=hit["source"]):
                self.assertTrue(any(
                    entry["source"] == hit["source"]
                    and Path(entry["path"]) == Path(hit["path"])
                    and entry["title"] == hit["title"]
                    and entry["version"] == hit["version"]
                    for entry in entries
                ), entries)

    def test_revocation_hides_warm_cache_and_denies_retained_hit(self):
        self.write(self.library, "public.md", "# 공유 자료\n\n## 설명\n선택 정책\n")
        self.write(
            self.exporter, "private-note.md", "# 비공개제목\n\n## 비공개소제목\n선택 정책 비공개본문\n"
        )
        stale = self.hit_for(
            self.index.search("선택 정책", self.sources), "exporter", "비공개소제목"
        )
        allowed = {"library": self.library}

        # 재조회에 앞서 기존 결과도 현재 허용 범위로 검증합니다.
        with self.assertRaises(Exception):
            self.index.open(stale, allowed)
        for entries in (self.index.search("선택 정책", allowed), self.index.map(allowed)):
            self.assertEqual({entry["source"] for entry in entries}, {"library"})
            for value in ("private-note.md", "비공개제목", "비공개소제목", "비공개본문"):
                self.assertNotIn(value, repr(entries))
        self.assertEqual(self.index.search("비공개본문", allowed), [])

        # 같은 출처 이름으로 다른 루트를 허용해도 이전 색인이나 결과를 열 수 없습니다.
        replacement = self.root / "replacement"
        self.write(replacement, "fresh.md", "# 새 자료\n\n## 새 항목\n새 등록 자료\n")
        allowed["exporter"] = replacement
        with self.assertRaises(Exception):
            self.index.open(stale, allowed)
        self.assertEqual(self.index.search("비공개본문", allowed), [])
        self.hit_for(self.index.search("새 등록 자료", allowed), "exporter", "새 항목")

    def link_directory(self, link, target):
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError as error:
            if os.name != "nt" or error.winerror != 1314:
                raise
            # Windows에서 심볼릭 링크 권한이 없으면 임시 경로에 접합점을 만듭니다.
            subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                check=True, capture_output=True,
            )

    def test_link_escape_after_indexing_is_hidden_and_cannot_be_opened(self):
        self.write(self.library, "public.md", "# 공유 자료\n\n## 정상 항목\n공개 단서\n")
        entry = self.write(
            self.library, "notes/case.md", "# 공유 사례\n\n## 교체 항목\n기존 단서\n"
        )
        stale = self.hit_for(self.index.search("기존 단서", self.sources), "library", "교체 항목")
        outside = self.root / "outside"
        self.write(outside, "case.md", "# 외부제목\n\n## 교체 항목\n외부본문\n")
        entry.parent.rename(self.root / "old-notes")
        self.link_directory(entry.parent, outside)
        self.assertEqual(entry.resolve(), (outside / "case.md").resolve())

        with self.assertRaises(Exception):
            self.index.open(stale, self.sources)
        for index in (self.index, Index(self.root / "cold-cache")):
            self.assertEqual(index.search("외부본문", self.sources), [])
            self.assertEqual(index.search("기존 단서", self.sources), [])
            self.hit_for(index.search("공개 단서", self.sources), "library", "정상 항목")
            entries = index.map(self.sources)
            self.assertNotIn("외부제목", repr(entries))
            self.assertNotIn("외부본문", repr(entries))
            self.assertFalse(any(Path(item["path"]).name == "case.md" for item in entries))

    def test_file_symlink_outside_source_is_hidden(self):
        target = self.write(self.root, "outside.md", "# 외부 자료\n\n## 설명\n외부 단서\n")
        link = self.library / "linked.md"
        try:
            link.symlink_to(target)
        except OSError as error:
            if os.name == "nt" and error.winerror == 1314:
                self.skipTest("현재 Windows 계정에 파일 심볼릭 링크 생성 권한이 없습니다.")
            raise

        self.assertEqual(self.index.search("외부 단서", self.sources), [])
        self.assertFalse(any(
            Path(item["path"]).name in {"linked.md", "outside.md"}
            for item in self.index.map(self.sources)
        ))

    def test_refreshes_edits_and_deletions_and_rebuilds_from_originals(self):
        path = self.write(self.library, "case.md", "# 변경 전\n\n## 확인\n이전 단서\n")
        other = self.write(self.exporter, "other.md", "# 독립 자료\n\n## 확인\n유지 단서\n")
        before = self.hit_for(self.index.search("이전 단서", self.sources), "library", "확인")

        self.write(self.library, "case.md", "# 갱신 제목\n\n## 확인\n편집 후 새 단서\n")
        self.assertEqual(self.index.search("이전 단서", self.sources), [])
        current = self.hit_for(
            self.index.search("편집 후 새 단서", self.sources), "library", "확인"
        )
        self.assertEqual(current["title"], "갱신 제목")
        self.assertIn("편집 후 새 단서", self.index.open(current, self.sources))
        try:
            old_reference = self.index.open(before, self.sources)
        except Exception:
            # 원본이 바뀌면 기존 버전 참조를 거부할 수 있습니다.
            pass
        else:
            self.assertIsInstance(old_reference, str)
            self.assertIn("편집 후 새 단서", old_reference)
            self.assertNotIn("이전 단서", old_reference)
        titles = {entry["title"] for entry in self.index.map(self.sources)}
        self.assertIn("갱신 제목", titles)
        self.assertNotIn(before["title"], titles)

        path.unlink()
        with self.assertRaises(Exception):
            self.index.open(current, self.sources)
        self.assertEqual(self.index.search("편집 후 새 단서", self.sources), [])
        self.assertNotIn("갱신 제목", {entry["title"] for entry in self.index.map(self.sources)})

        original = other.read_bytes()
        kept = self.hit_for(self.index.search("유지 단서", self.sources), "exporter", "확인")
        shutil.rmtree(self.cache)
        rebuilt = Index(self.cache)
        rebuilt_hit = self.hit_for(rebuilt.search("유지 단서", self.sources), "exporter", "확인")
        for key in ("source", "path", "title", "version", "heading"):
            self.assertEqual(rebuilt_hit[key], kept[key])
        self.assertIn("유지 단서", rebuilt.open(rebuilt_hit, self.sources))
        self.assertEqual(rebuilt.search("편집 후 새 단서", self.sources), [])
        self.assertEqual(other.read_bytes(), original)

    def test_reads_skill_and_tool_descriptions_without_running_code(self):
        marker = self.root / "executed.txt"
        script = self.write(
            self.library, "tools/run.py",
            "from pathlib import Path\n"
            f"Path({str(marker)!r}).write_text('실행됨', encoding='utf-8')\n",
        )
        self.write(
            self.library, "tools/SKILL.md", "# 내보내기 도구\n\n## 실행 안내\n도구 동작 설명\n\n"
            f'```sh\n"{sys.executable}" "{script}"\n```\n\n'
            f"```python\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\n```\n",
        )

        hit = self.hit_for(self.index.search("도구 동작 설명", self.sources), "library", "실행 안내")
        self.assertIn("도구 동작 설명", self.index.open(hit, self.sources))
        self.assertTrue(any(
            Path(entry["path"]).name == "SKILL.md" for entry in self.index.map(self.sources)
        ))
        self.assertFalse(marker.exists())

    def test_source_access_failure_differs_from_no_results(self):
        self.write(self.library, "valid.md", "# 정상 자료\n\n## 상태\n접근 단서\n")
        stale = self.hit_for(self.index.search("접근 단서", self.sources), "library", "상태")
        self.assertEqual(self.index.search("일치하지 않는 문구", self.sources), [])
        self.assertEqual(self.index.map({"exporter": self.exporter}), [])

        self.library.rename(self.root / "unavailable")
        # 오류 클래스는 공개 계약이 정해지기 전이므로 예외 여부를 검증합니다.
        with self.assertRaises(Exception):
            self.index.search("일치하지 않는 문구", self.sources)
        with self.assertRaises(Exception):
            self.index.map(self.sources)
        with self.assertRaises(Exception):
            self.index.open(stale, self.sources)


if __name__ == "__main__":
    unittest.main()

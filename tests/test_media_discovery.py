"""합성 Markdown으로 문서 탐색과 근거 접근의 공개 계약을 확인합니다."""

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from jalsearch import Index


@dataclass(frozen=True)
class Evidence:
    document: dict
    section: dict
    attachment: dict


class DiscoveryFixture(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.library = self.root / "library"
        self.project = self.root / "project-private-location"
        self.sources = {"library": self.library, "project": self.project}
        for source in self.sources.values():
            source.mkdir()
        self.cache = self.root / "cache"
        self.index = Index(self.cache)

    def write(self, root, relative_path, content):
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        path.write_bytes(data)
        return path

    def cli(self, *arguments):
        command = [sys.executable, "-B", "-X", "utf8", "-m", "jalsearch", "--cache-dir", str(self.cache)]
        for name, root in self.sources.items():
            command.extend(("--source", f"{name}={root}"))
        return subprocess.run(
            [*command, *arguments], capture_output=True, encoding="utf-8", timeout=15,
        )

    def get_document(self, result, source, relative_path):
        matches = [
            document for document in result["documents"]
            if (document["source"], document["relative_path"]) == (source, relative_path)
        ]
        self.assertEqual(len(matches), 1, result)
        return matches[0]

    def get_section(self, document, heading):
        matches = [section for section in document["toc"] if section["heading"] == heading]
        self.assertEqual(len(matches), 1, document["toc"])
        return matches[0]

    def assert_hidden(self, response, *values):
        rendered = str(response) if isinstance(response, (str, Exception)) else repr(response)
        for value in values:
            with self.subTest(hidden=value):
                self.assertNotIn(value, rendered)


class DocumentDiscoveryTest(DiscoveryFixture):
    def write_two_sources(self):
        self.write(self.library, "work.md", "# 공개 작업표\n\n## 정상 점검\ncalibrationProbe_v4\n")
        self.write(self.project, "trace-hidden.md", "# 보호 경로 표식\n\n## 프로젝트 확인\ncalibrationProbe_v4\n")

    def test_two_healthy_sources_and_no_match_in_both_input_orders(self):
        self.write_two_sources()
        for sources in (self.sources, dict(reversed(list(self.sources.items())))):
            with self.subTest(order=list(sources)):
                for result in (
                    self.index.map_documents(sources),
                    self.index.search_documents("calibrationProbe_v4", sources),
                ):
                    self.assertEqual(result["status"], "ok")
                    self.assertEqual(result["sources"], {"library": "ok", "project": "ok"})
                    self.assertEqual(len(result["documents"]), 2)
                    self.get_document(result, "library", "work.md")
                    self.get_document(result, "project", "trace-hidden.md")

                no_match = self.index.search_documents("absentProbe_v99", sources)
                self.assertEqual(no_match["status"], "ok")
                self.assertEqual(no_match["sources"], {"library": "ok", "project": "ok"})
                self.assertEqual(no_match["documents"], [])

    def test_source_failure_distinguishes_partial_and_failed_without_warm_cache_leaks(self):
        self.write_two_sources()
        # 기존 공개 API로 캐시를 먼저 채워 둡니다.
        self.assertEqual(len(self.index.map(self.sources)), 2)
        self.project.rename(self.root / "project-offline")

        for sources in (self.sources, dict(reversed(list(self.sources.items())))):
            with self.subTest(order=list(sources)):
                for result in (
                    self.index.map_documents(sources),
                    self.index.search_documents("calibrationProbe_v4", sources),
                ):
                    self.assertEqual(result["status"], "partial")
                    self.assertEqual(result["sources"], {"library": "ok", "project": "unavailable"})
                    self.assertEqual(len(result["documents"]), 1)
                    self.get_document(result, "library", "work.md")
                    self.assert_hidden(result, self.project.name, "trace-hidden.md", "보호 경로 표식")

                no_match = self.index.search_documents("absentProbe_v99", sources)
                self.assertEqual(no_match["status"], "partial")
                self.assertEqual(no_match["documents"], [])
                self.assert_hidden(no_match, self.project.name)

        self.library.rename(self.root / "library-offline")
        for result in (
            self.index.map_documents(self.sources),
            self.index.search_documents("calibrationProbe_v4", self.sources),
        ):
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["sources"], {"library": "unavailable", "project": "unavailable"})
            self.assertEqual(result["documents"], [])
            self.assert_hidden(result, self.root.name, "trace-hidden.md", "work.md", "FileNotFoundError")

    def test_source_with_unreadable_markdown_does_not_expose_exception_detail(self):
        self.write_two_sources()
        self.assertEqual(len(self.index.map(self.sources)), 2)
        self.write(self.project, "decode-private-note.md", b"# \xff\xfe\xfd\n")

        for result in (
            self.index.map_documents(self.sources),
            self.index.search_documents("calibrationProbe_v4", self.sources),
        ):
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["sources"], {"library": "ok", "project": "unavailable"})
            self.assertEqual(len(result["documents"]), 1)
            self.get_document(result, "library", "work.md")
            self.assert_hidden(result, "decode-private-note.md", "UnicodeDecodeError", "invalid start byte")

    def test_grouped_metadata_hierarchy_and_selection_of_a_nonmatching_section(self):
        title = "연속 전송 점검"
        description = "프레임별 입력 격리 안내"
        relative = "전송/연속 요청.md"
        case = self.write(
            self.library, relative,
            f"---\ntype: Case\ntitle: {title}\ndescription: {description}\n"
            "applies_when: 검토 모드\ndomain: 전송\n---\n"
            "# 요청 분리 절차\n\n"
            "## 현재 요청\nframeProbe_v4 값으로 입력 경계를 검사합니다.\n\n"
            "### 다음 요청\nframeProbe_v4 값이 새 요청으로 이어지지 않습니다.\n\n"
            "### 독립 검증\n서로 다른 두 요청에서 두 번째 기록의 파일 수를 확인합니다.\n\n"
            "## 예외\n이전 화면의 미리보기는 과거 기록에 남습니다.\n",
        )
        self.write(
            self.project, relative,
            f"# {title}\n\n## 단일 요청\nframeProbe_v4 값으로 새 요청을 확인합니다.\n",
        )
        result = self.index.search_documents("frameProbe_v4", self.sources)
        self.assertEqual(len(result["documents"]), 2)
        document = self.get_document(result, "library", relative)
        same_title = self.get_document(result, "project", relative)
        self.assertEqual(document["title"], same_title["title"])
        self.assertNotEqual(document["path"], same_title["path"])
        self.assertEqual(Path(document["path"]), case)
        self.assertTrue(document["version"])
        self.assertEqual(document["type"], "Case")
        self.assertEqual(document["description"], description)
        self.assertEqual(document["applies_when"], "검토 모드")
        self.assertEqual(document["domain"], "전송")

        expected = [("요청 분리 절차", 1), ("현재 요청", 2), ("다음 요청", 3), ("독립 검증", 3), ("예외", 2)]
        self.assertEqual([(item["heading"], item["level"]) for item in document["toc"]], expected)
        lines = case.read_text(encoding="utf-8").splitlines()
        for section in document["toc"]:
            self.assertEqual(lines[section["line"] - 1], "#" * section["level"] + " " + section["heading"])
            self.assertTrue(section["reference"])
            self.assertIsInstance(section["attachments"], list)
            self.assertFalse({"title", "type", "description", "applies_when", "domain", "path", "version"} & section.keys())
        self.assertCountEqual(document["matches"], [10, 13])
        self.assertEqual(same_title["matches"], [3])
        chosen = self.get_section(document, "독립 검증")
        self.assertNotIn(chosen["line"], document["matches"])
        body = self.index.open_section(document, chosen, self.sources)
        self.assertIsInstance(body, str)
        self.assertIn("두 번째 기록의 파일 수", body)
        self.assertNotIn("frameProbe_v4", body)
        self.assertNotIn("미리보기", body)

        title_only = self.index.search_documents(description, self.sources)
        self.assertEqual(len(title_only["documents"]), 1)
        self.assertEqual(self.get_document(title_only, "library", relative)["matches"], [])

    def test_okf_markdown_and_skill_are_searchable_together(self):
        self.write(
            self.library, "rules.md",
            "---\ntype: Principle\ntitle: 프레임 규칙\n"
            "description: filmGate_v8\napplies_when: 정지 촬영\n---\n# 원칙\n렌즈를 점검합니다.\n",
        )
        self.write(self.project, "notes.markdown", "# 촬영 노트\nfilmGate_v8 준비 사항입니다.\n")
        self.write(
            self.project, "tools/SKILL.md",
            "---\nname: 촬영 준비 기술\ndescription: filmGate_v8\n---\n# 순서\n조명을 확인합니다.\n",
        )
        for result in (
            self.index.map_documents(self.sources),
            self.index.search_documents("filmGate_v8", self.sources),
        ):
            self.assertEqual(len(result["documents"]), 3)
            for source, relative, kind, title in (
                ("library", "rules.md", "Principle", "프레임 규칙"),
                ("project", "notes.markdown", "Markdown", "촬영 노트"),
                ("project", "tools/SKILL.md", "Skill", "촬영 준비 기술"),
            ):
                with self.subTest(relative=relative):
                    document = self.get_document(result, source, relative)
                    self.assertEqual((document["type"], document["title"]), (kind, title))

    def test_relevance_keeps_opposite_policies_and_identifier_boundaries(self):
        positive = "기록용 필름을 봉인해야 한다."
        negative = "기록용 필름을 봉인하지 않는다."
        for relative, title, body in (
            ("z-rules.md", "보관 절차", f"filmLatch_v2\n{positive}"),
            ("a-exception.md", "재촬영 예외", negative),
            ("b-legacy.md", "이전 장비", "filmLatch_v20은 점검용 표시기다."),
        ):
            self.write(self.library, relative, f"# {title}\n\n## 정책\n{body}\n")

        exact = self.index.search_documents("filmLatch_v2", self.sources)
        self.assertEqual([item["relative_path"] for item in exact["documents"]], ["z-rules.md"])
        for query, preferred_path, body in (
            (positive.rstrip("."), "z-rules.md", positive),
            (negative.rstrip("."), "a-exception.md", negative),
        ):
            with self.subTest(query=query):
                result = self.index.search_documents(query, self.sources)
                self.assertTrue(result["documents"], result)
                preferred = result["documents"][0]
                self.assertEqual(preferred["relative_path"], preferred_path)
                self.assertEqual(preferred["matches"], [3])
                section = self.get_section(preferred, "정책")
                self.assertIn(body, self.index.open_section(preferred, section, self.sources))

    def test_short_korean_queries_and_separate_document_clues(self):
        self.write(self.library, "standard.md", "# 표준 절차\n\n## 취소\n노출값을 복원한다. 은박지 기록.\n")
        self.write(self.project, "exception.md", "# 지연 처리\n\n## 성공\n노출값을 복원하지 않는다. 청자색 화면.\n")
        for query, paths in (("복원", ["standard.md", "exception.md"]), ("복원하", ["exception.md"])):
            with self.subTest(query=query):
                result = self.index.search_documents(query, self.sources)
                self.assertEqual(result["status"], "ok")
                self.assertCountEqual([item["relative_path"] for item in result["documents"]], paths)
                for item in result["documents"]:
                    self.assertEqual(item["matches"], [3])
        split = self.index.search_documents("은박지 청자색", self.sources)
        self.assertEqual(split["status"], "ok")
        self.assertFalse(any(item["matches"] for item in split["documents"]), split)

    def test_cli_distinguishes_no_match_partial_and_failed_without_leaking_paths(self):
        self.write_two_sources()
        normal = self.cli("search", "absentProbe_v99")
        self.assertEqual(normal.returncode, 0, normal)
        self.assertNotIn("공개 작업표", normal.stdout)
        self.assertEqual(self.cli("map").returncode, 0)
        observed = []
        self.project.rename(self.root / "project-offline")
        for arguments in (("map",), ("search", "calibrationProbe_v4")):
            observed.append((arguments, "partial", self.cli(*arguments)))
        self.library.rename(self.root / "library-offline")
        for arguments in (("map",), ("search", "calibrationProbe_v4")):
            observed.append((arguments, "failed", self.cli(*arguments)))

        for arguments, state, completed in observed:
            with self.subTest(command=arguments[0], state=state):
                output = completed.stdout + completed.stderr
                self.assert_hidden(output, self.project.name, "trace-hidden.md", "보호 경로 표식", "FileNotFoundError")
                self.assertEqual(completed.returncode, 3 if state == "partial" else 1, completed)
                self.assertIn("project", output)
                if state == "partial":
                    self.assertIn("공개 작업표", completed.stdout)
                else:
                    self.assertIn("library", output)
                    self.assert_hidden(output, self.root.name, "공개 작업표")

    def test_cli_lists_toc_and_attachment_and_opens_the_displayed_section(self):
        self.write(self.library, "frame.png", b"frame")
        self.write(
            self.library, "work.md",
            "---\ntitle: 촬영 작업표\n---\n# 점검 개요\n\n## 현재 요청\nviewProbe_v2 입력을 확인합니다.\n\n"
            "## 추가 검증\n두 번째 입력의 범위를 확인합니다.\n![점검 그림](frame.png)\n"
            "[누락 근거 표식](missing-private-evidence.png)\n",
        )
        for arguments in (("map",), ("search", "viewProbe_v2")):
            with self.subTest(command=arguments[0], action="목차"):
                listing = self.cli(*arguments)
                self.assertEqual(listing.returncode, 0, listing)
                for value in ("촬영 작업표", "점검 개요", "현재 요청", "추가 검증", "점검 그림", "frame.png"):
                    self.assertIn(value, listing.stdout)
                self.assert_hidden(listing.stdout + listing.stderr, "누락 근거 표식", "missing-private-evidence.png")
            with self.subTest(command=arguments[0], action="열기"):
                opened = self.cli(*arguments, "--open", "1:3")
                self.assertEqual(opened.returncode, 0, opened)
                self.assertIn("두 번째 입력의 범위를", opened.stdout)
                self.assertNotIn("viewProbe_v2", opened.stdout)
                self.assert_hidden(opened.stdout + opened.stderr, "누락 근거 표식", "missing-private-evidence.png")

    def test_cli_legacy_hit_selection_stays_openable(self):
        self.write_two_sources()
        opened = self.cli("search", "calibrationProbe_v4", "--open", "1")
        self.assertEqual(opened.returncode, 0, opened)
        self.assertIn("calibrationProbe_v4", opened.stdout)


class AttachmentDiscoveryTest(DiscoveryFixture):
    evidence_path = "자료/검증 영상.mp4"
    report_path = "절차/check.md"
    evidence_bytes = b"sample media bytes"

    def write_evidence(self):
        target = self.write(self.library, self.evidence_path, self.evidence_bytes)
        report = self.write(
            self.library, self.report_path,
            "# 촬영 절차\n\n## 독립 확인\n검증 시점은 00:04입니다.\n"
            "[촬영 표본](<../자료/검증 영상.mp4>)\n",
        )
        return report, target

    def mapped_evidence(self):
        result = self.index.map_documents(self.sources)
        document = self.get_document(result, "library", self.report_path)
        section = self.get_section(document, "독립 확인")
        self.assertEqual(len(section["attachments"]), 1, section)
        return Evidence(document, section, section["attachments"][0])

    def verify(self, evidence, sources=None):
        return self.index.verify_attachment(
            evidence.document, evidence.section, evidence.attachment,
            self.sources if sources is None else sources,
        )

    def assert_unavailable(self, evidence, *hidden):
        self.assertEqual(evidence.attachment["status"], "unavailable")
        with self.assertRaises(Exception) as error:
            self.verify(evidence)
        self.assert_hidden(error.exception, *hidden)
        self.assert_hidden(evidence.attachment, *hidden)

    def assert_no_backlinks(self, source, path, sources, *hidden):
        backlinks = self.index.backlinks
        try:
            links = backlinks(source, path, sources)
        except Exception as error:
            self.assert_hidden(error, *hidden)
        else:
            self.assertEqual(links, [])

    def test_media_links_are_scoped_to_the_section_and_have_source_relative_paths(self):
        paths = (
            ("자료/붉은 천.png", "image", "진홍색 의상 표본", 4),
            (self.evidence_path, "video", "시간대 확인", 7),
            ("자료/เสียง.wav", "audio", "음향 비교", 8),
            ("자료/촬영 장면.max", "scene", "장면 원본", 9),
            ("자료/측정값.csv", "file", "광량계 교정표", 10),
            ("자료/공정.md", "reference", "촬영 규칙", 11),
        )
        for relative, _, _, _ in paths:
            content = "# 공정 기록\n셔터를 확인합니다.\n" if relative.endswith(".md") else b"binaryOnlyToken_v77"
            self.write(self.library, relative, content)
        self.write(self.library, "자료/예시.png", b"existing code sample")
        self.write(self.library, "자료/미참조.png", b"unlinked file")
        self.write(
            self.library, self.report_path,
            "# 촬영 기록\n\n## 재현\n![진홍색 의상 표본](<../자료/붉은 천.png>)\n\n"
            "## 반례\n00:04부터 [시간대 확인][clip]을 봅니다.\n"
            "[음향 비교](../자료/เสียง.wav)\n[장면 원본](<../자료/촬영 장면.max>)\n"
            "[광량계 교정표](../자료/측정값.csv)\n[촬영 규칙](../자료/공정.md)\n\n"
            "```markdown\n## 가상 소제목\n![가상 첨부](../자료/예시.png)\n```\n\n"
            "`![인라인 예시](../자료/예시.png)`\n\n"
            "[clip]: <../자료/검증 영상.mp4>\n",
        )

        for query, heading in (("진홍색 의상 표본", "재현"), ("광량계 교정표", "반례")):
            with self.subTest(query=query):
                result = self.index.search_documents(query, self.sources)
                self.assertEqual(len(result["documents"]), 1, result)
                document = self.get_document(result, "library", self.report_path)
                chosen = self.get_section(document, heading)
                self.assertEqual(document["matches"], [chosen["line"]])
                if heading == "재현":
                    counter = self.get_section(document, "반례")
                    self.assertNotIn(counter["line"], document["matches"])
                    self.assertIn("00:04", self.index.open_section(document, counter, self.sources))

        result = self.index.map_documents(self.sources)
        self.assertEqual(len(result["documents"]), 2)
        document = self.get_document(result, "library", self.report_path)
        self.get_document(result, "library", "자료/공정.md")
        sections = (self.get_section(document, "재현"), self.get_section(document, "반례"))
        self.assertTrue(all(item["heading"] != "가상 소제목" for item in document["toc"]))
        for section, expected_links in zip(sections, (paths[:1], paths[1:])):
            self.assertEqual(len(section["attachments"]), len(expected_links), section)
            attachments = {attachment["relative_path"]: attachment for attachment in section["attachments"]}
            for relative, kind, label, line in expected_links:
                with self.subTest(relative=relative):
                    attachment = attachments[relative]
                    self.assertEqual(attachment["status"], "available")
                    self.assertEqual(attachment["kind"], kind)
                    self.assertEqual(attachment["label"], label)
                    self.assertEqual(attachment["line"], line)
                    self.assertTrue(attachment["reference"])
                    self.assertNotIn("sha256", attachment)

        self.assertEqual(self.index.search_documents("binaryOnlyToken_v77", self.sources)["documents"], [])

    def test_external_links_never_open_a_socket_or_resolve_a_host(self):
        self.write(
            self.library, "remote.md",
            "# 원격 표본\n\n## 검증\nlocalScopeProbe_v3\n"
            "![원격 그림](https://example.invalid/image.png)\n"
            "[원격 영상][remote]\n\n[remote]: https://example.invalid/clip.mp4\n",
        )
        with patch("socket.socket", side_effect=AssertionError("자동 소켓 연결")) as sock, patch(
            "socket.getaddrinfo", side_effect=AssertionError("자동 호스트 조회"),
        ) as resolve:
            result = self.index.search_documents("localScopeProbe_v3", self.sources)
            document = self.get_document(result, "library", "remote.md")
            section = self.get_section(document, "검증")
            self.assertIn("localScopeProbe_v3", self.index.open_section(document, section, self.sources))
            for attachment in section["attachments"]:
                self.assertNotEqual(attachment["status"], "available")
                with self.assertRaises(Exception):
                    self.verify(Evidence(document, section, attachment))
            sock.assert_not_called()
            resolve.assert_not_called()

    def test_backlinks_follow_current_allowed_references_without_hashes(self):
        self.write_evidence()
        second = self.write(
            self.library, "followup.md",
            "# 후속 점검\n\n## 재검토\n[같은 표본](<자료/검증 영상.mp4>)\n",
        )
        self.write(
            self.project, "private-reverse.md",
            "# 보호 역참조\n\n## 내부 기록\n[같은 이름](<자료/검증 영상.mp4>)\n",
        )
        self.write(self.project, self.evidence_path, b"independent target")
        self.index.map_documents(self.sources)
        allowed = {"library": self.library}
        for sources in (self.sources, allowed):
            links = self.index.backlinks("library", self.evidence_path, sources)
            self.assertCountEqual(
                [(link["document"]["source"], link["document"]["relative_path"], link["section"]["heading"]) for link in links],
                [("library", self.report_path, "독립 확인"), ("library", "followup.md", "재검토")],
            )
            for link in links:
                attachment = link["attachment"]
                self.assertEqual(attachment["relative_path"], self.evidence_path)
                self.assertEqual(attachment["status"], "available")
                self.assertNotIn("sha256", attachment)
                self.assertIn(attachment["label"], self.index.open_section(link["document"], link["section"], sources))
            self.assert_hidden(links, "private-reverse.md", "보호 역참조")

        self.assert_no_backlinks("project", self.evidence_path, allowed, "private-reverse.md", "보호 역참조")
        second.write_text("# 후속 점검\n\n## 재검토\n참조가 교체되었습니다.\n", encoding="utf-8")
        fresh = self.index.backlinks("library", self.evidence_path, allowed)
        self.assertEqual([link["document"]["relative_path"] for link in fresh], [self.report_path])

    def test_verify_attachment_rechecks_the_target_after_in_place_edit(self):
        _, target = self.write_evidence()
        evidence = self.mapped_evidence()
        self.assertNotIn("sha256", evidence.attachment)
        verified = self.verify(evidence)
        self.assertEqual(verified["kind"], "video")
        self.assertEqual(verified["relative_path"], self.evidence_path)
        self.assertEqual(verified["sha256"], sha256(self.evidence_bytes).hexdigest())

        changed = b"edited media bytes"
        self.assertEqual(len(changed), len(self.evidence_bytes))
        info = target.stat()
        target.write_bytes(changed)
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        with self.assertRaises(Exception):
            self.verify(evidence)
        current = self.mapped_evidence()
        self.assertNotIn("sha256", current.attachment)
        self.assertEqual(self.verify(current)["sha256"], sha256(changed).hexdigest())

    def test_attachment_replacement_and_deletion_invalidate_earlier_references(self):
        _, target = self.write_evidence()
        evidence = self.mapped_evidence()
        self.verify(evidence)
        replacement_bytes = b"replacement media"
        replacement = self.write(self.library, "자료/replacement.mp4", replacement_bytes)
        replacement.replace(target)

        with self.assertRaises(Exception):
            self.verify(evidence)
        current = self.mapped_evidence()
        self.assertEqual(self.verify(current)["sha256"], sha256(replacement_bytes).hexdigest())
        target.unlink()
        with self.assertRaises(Exception):
            self.verify(current)
        self.assert_no_backlinks("library", self.evidence_path, self.sources, self.evidence_path, "촬영 표본")
        missing = self.mapped_evidence()
        self.assert_unavailable(missing, self.evidence_path, "촬영 표본")
        body = self.index.open_section(missing.document, missing.section, self.sources)
        self.assertIn("00:04", body)
        self.assert_hidden(body, "촬영 표본", "검증 영상.mp4")

    def test_open_and_verify_reject_forgery_revocation_and_stale_document_versions(self):
        report, _ = self.write_evidence()
        evidence = self.mapped_evidence()
        self.assertIn("00:04", self.index.open_section(evidence.document, evidence.section, self.sources))
        self.verify(evidence)

        forged_section = {**evidence.section, "reference": "forged-section-reference"}
        forged_attachment = {**evidence.attachment, "reference": "forged-attachment-reference"}
        forged_path = {**evidence.attachment, "relative_path": "자료/대체.mp4"}
        self.write(self.library, "자료/대체.mp4", b"other allowed file")
        with self.assertRaises(Exception):
            self.index.open_section(evidence.document, forged_section, self.sources)
        for section, attachment in (
            (forged_section, evidence.attachment), (evidence.section, forged_attachment),
            (evidence.section, forged_path),
        ):
            with self.assertRaises(Exception):
                self.verify(Evidence(evidence.document, section, attachment))

        allowed = {"project": self.project}
        for action in (
            lambda: self.index.open_section(evidence.document, evidence.section, allowed),
            lambda: self.verify(evidence, allowed),
        ):
            with self.assertRaises(Exception) as error:
                action()
            self.assert_hidden(error.exception, self.report_path, "촬영 표본", self.evidence_path)
        self.assert_no_backlinks("library", self.evidence_path, allowed, self.report_path, "촬영 표본")
        for result in (
            self.index.map_documents(allowed),
            self.index.search_documents("검증 시점", allowed),
        ):
            self.assertEqual(result["sources"], {"project": "ok"})
            self.assertEqual(result["documents"], [])

        report.write_text(report.read_text(encoding="utf-8").replace("00:04", "00:12"), encoding="utf-8")
        for action in (
            lambda: self.index.open_section(evidence.document, evidence.section, self.sources),
            lambda: self.verify(evidence),
        ):
            with self.assertRaises(Exception):
                action()
        current = self.mapped_evidence()
        self.assertNotEqual(current.document["version"], evidence.document["version"])
        self.assertIn("00:12", self.index.open_section(current.document, current.section, self.sources))
        self.verify(current)

        report.unlink()
        with self.assertRaises(Exception):
            self.index.open_section(current.document, current.section, self.sources)
        with self.assertRaises(Exception):
            self.verify(current)
        self.assertEqual(self.index.map_documents(self.sources)["documents"], [])
        self.assertEqual(self.index.backlinks("library", self.evidence_path, self.sources), [])

    def test_attachment_directory_replaced_by_an_outside_link_is_hidden(self):
        _, target = self.write_evidence()
        evidence = self.mapped_evidence()
        self.verify(evidence)
        outside = self.root / "outside-media"
        hidden_target = self.write(outside, target.name, b"outside media")
        target.parent.rename(self.root / "old-asset-directory")
        if os.name == "nt":
            subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(target.parent), str(outside)],
                check=True, capture_output=True, timeout=15,
            )
        else:
            target.parent.symlink_to(outside, target_is_directory=True)
        self.addCleanup(target.parent.rmdir if os.name == "nt" else target.parent.unlink)
        self.assertEqual(target.resolve(), hidden_target)

        with self.assertRaises(Exception) as error:
            self.verify(evidence)
        self.assert_hidden(error.exception, outside.name, self.evidence_path, "촬영 표본")
        current = self.mapped_evidence()
        self.assert_unavailable(current, outside.name, target.name, "촬영 표본")
        body = self.index.open_section(current.document, current.section, self.sources)
        self.assertIn("00:04", body)
        self.assert_hidden(body, outside.name, target.name, "촬영 표본")
        self.assert_no_backlinks("library", self.evidence_path, self.sources, outside.name, "촬영 표본")

    def write_private_and_broken_links(self):
        self.write(self.project, "notes-restricted.md", "# 외부 원본\n비공개 내용입니다.\n")
        private_path = "../../project-private-location/notes-restricted.md"
        self.write(
            self.library, self.report_path,
            "# 공개 보고서\n\n## 공개 확인\npublicAnchor_v6 데이터를 확인합니다.\n"
            "[privateCaption_v6][outside]\n![missingCaption_v6](never-created.png)\n\n"
            f"[outside]: {private_path}\n",
        )
        return ("privateCaption_v6", "missingCaption_v6", "never-created.png", "notes-restricted.md", self.project.name)

    def test_restricted_and_broken_links_hide_labels_paths_and_search_hits(self):
        hidden = self.write_private_and_broken_links()
        allowed = {"library": self.library}
        for result in (
            self.index.map_documents(allowed),
            self.index.search_documents("publicAnchor_v6", allowed),
        ):
            document = self.get_document(result, "library", self.report_path)
            section = self.get_section(document, "공개 확인")
            self.assertCountEqual([item["status"] for item in section["attachments"]], ["unavailable", "unavailable"])
            self.assert_hidden(result, *hidden)
            body = self.index.open_section(document, section, allowed)
            self.assertIn("publicAnchor_v6", body)
            self.assert_hidden(body, *hidden)
        for query in hidden[:2]:
            result = self.index.search_documents(query, allowed)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["documents"], [])

    def test_legacy_search_and_open_keep_public_text_and_hide_restricted_link_text(self):
        hidden = self.write_private_and_broken_links()
        allowed = {"library": self.library}
        hits = self.index.search("publicAnchor_v6", allowed)
        self.assertEqual(len(hits), 1)
        body = self.index.open(hits[0], allowed)
        self.assertIn("publicAnchor_v6", body)
        self.assert_hidden(body, *hidden)
        for query in hidden[:2]:
            with self.subTest(query=query):
                self.assertEqual(self.index.search(query, allowed), [])
        self.assert_hidden(self.index.map(allowed), *hidden)

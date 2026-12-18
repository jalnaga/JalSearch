"""합성 프로젝트에서 명시적으로 허용한 외부 근거의 공개 계약을 검사합니다."""

import errno
from hashlib import sha256
import os
import stat
import subprocess

from jalsearch import Index
from test_media_discovery import DiscoveryFixture, Evidence


class EvidenceRootsFixture(DiscoveryFixture):
    report = "check.md"
    heading = "근거 확인"
    anchor = "publicEvidenceAnchor_v1"
    code_path = "../../src/proof.py"
    test_path = "../../tests/proof_case.py"
    markdown_path = "../../src/external-evidence-notes.md"
    code_label = "codeProofCaption_v1"
    test_label = "testProofCaption_v1"
    markdown_label = "externalNoteCaption_v1"
    code_bytes = b'# codeEvidencePayload_v1\n'
    test_bytes = b'# testEvidencePayload_v1\n'
    markdown_title = "외부근거문서표식"
    markdown_token = "externalMarkdownPayload_v1"
    internal_path = "assets/control.png"
    internal_label = "내부 첨부 표식"

    def setUp(self):
        super().setUp()
        workspace = self.root / "synthetic"
        self.library = workspace / "docs" / "knowledge"
        self.project = workspace / "docs" / "other"
        self.library.mkdir(parents=True)
        self.project.mkdir()
        self.sources = {"library": self.library, "project": self.project}
        self.src = workspace / "src"
        self.tests = workspace / "tests"
        self.code_file = self.write(self.src, "proof.py", self.code_bytes)
        self.write(self.tests, "proof_case.py", self.test_bytes)
        self.write(self.src, "external-evidence-notes.md", f"# {self.markdown_title}\n{self.markdown_token}\n")
        self.write(self.library, self.internal_path, b"synthetic internal image")
        self.roots = {"library": [self.src, self.tests]}

    def write_report(self, *extra_links, source=None):
        return self.write(
            self.library if source is None else source, self.report,
            f"# 합성 점검표\n\n## {self.heading}\n{self.anchor}\n"
            f"[{self.code_label}]({self.code_path})\n"
            f"[{self.test_label}]({self.test_path})\n"
            f"[{self.markdown_label}]({self.markdown_path})\n"
            f"![{self.internal_label}]({self.internal_path})\n"
            + "".join(f"[{label}](<{target}>)\n" for label, target in extra_links),
        )

    def report_section(self, result, source="library"):
        self.assertEqual(result["status"], "ok", result)
        document = self.get_document(result, source, self.report)
        return document, self.get_section(document, self.heading)

    def evidence(self, document, section, relative_path, label):
        matches = [item for item in section["attachments"] if item.get("relative_path") == relative_path]
        self.assertEqual(len(matches), 1, section)
        attachment = matches[0]
        self.assertEqual(attachment["status"], "available")
        self.assertEqual(attachment["label"], label)
        return Evidence(document, section, attachment)

    def verify(self, evidence, **options):
        return self.index.verify_attachment(
            evidence.document, evidence.section, evidence.attachment, self.sources, **options,
        )

    def assert_denied(self, action, *hidden):
        with self.assertRaises((OSError, ValueError)) as error:
            action()
        self.assert_hidden(error.exception, *hidden)

    def assert_no_backlinks(self, source, path, *hidden, **options):
        try:
            links = self.index.backlinks(source, path, self.sources, **options)
        except (OSError, ValueError) as error:
            self.assert_hidden(error, *hidden)
        else:
            self.assertEqual(links, [])

    def assert_no_hits(self, *queries, **options):
        for query in queries:
            with self.subTest(query=query):
                grouped = self.index.search_documents(query, self.sources, **options)
                self.assertEqual(grouped["status"], "ok", grouped)
                self.assertEqual(grouped["documents"], [])
                self.assertEqual(self.index.search(query, self.sources, **options), [])

    def assert_cache_hidden(self, *markers):
        # 파일 이름이나 SQLite 스키마에 의존하지 않고 저널을 포함한 지속 파일을 검사합니다.
        for path in self.cache.rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                for marker in markers:
                    for encoding in ("utf-8", "utf-16-le", "utf-16-be"):
                        self.assertFalse(marker.encode(encoding) in data, (path.name, marker, encoding))

    def assert_public_views(self, *hidden, **options):
        mapped = self.index.map_documents(self.sources, **options)
        grouped = self.index.search_documents(self.anchor, self.sources, **options)
        for result in (mapped, grouped):
            document, section = self.report_section(result)
            self.evidence(document, section, self.internal_path, self.internal_label)
            body = self.index.open_section(document, section, self.sources, **options)
            self.assertIn(self.anchor, body)
            self.assert_hidden(result, *hidden)
            self.assert_hidden(body, *hidden)
        hits = self.index.search(self.anchor, self.sources, **options)
        self.assertTrue(hits)
        body = self.index.open(hits[0], self.sources, **options)
        self.assertIn(self.anchor, body)
        self.assert_hidden(hits, *hidden)
        self.assert_hidden(body, *hidden)
        self.assert_hidden(self.index.map(self.sources, **options), *hidden)


class DefaultEvidenceBoundaryTest(EvidenceRootsFixture):
    def test_default_hides_external_evidence_and_keeps_internal_attachment(self):
        self.write_report()
        hidden = (self.code_label, self.test_label, self.markdown_label, self.code_path,
                  self.test_path, self.markdown_path, self.markdown_title)
        self.assert_public_views(*hidden)
        self.assert_no_hits(self.code_label, self.test_label, self.markdown_label, self.markdown_token)
        for path in (self.code_path, self.test_path, self.markdown_path):
            self.assert_no_backlinks("library", path, *hidden)
        document, section = self.report_section(self.index.map_documents(self.sources))
        internal = self.evidence(document, section, self.internal_path, self.internal_label)
        self.assertEqual(self.verify(internal)["sha256"], sha256(b"synthetic internal image").hexdigest())
        self.assert_cache_hidden(*hidden, "codeEvidencePayload_v1", "testEvidencePayload_v1", self.markdown_token)


class ExternalEvidenceTest(EvidenceRootsFixture):
    def test_allowed_code_and_test_references_round_trip_by_source_relative_path(self):
        self.write_report()
        options = {"evidence_roots": self.roots}
        second_report = "follow-up.md"
        self.write(self.library, second_report, f"# 후속 확인\n[{self.code_label}]({self.code_path})\n")
        listed, toc = self.report_section(self.index.map_documents(self.sources, **options))
        for path, label, data, reports in (
            (self.code_path, self.code_label, self.code_bytes, [self.report, second_report]),
            (self.test_path, self.test_label, self.test_bytes, [self.report]),
        ):
            with self.subTest(path=path):
                grouped = self.index.search_documents(label, self.sources, **options)
                document, section = self.report_section(grouped)
                self.assertIn(section["line"], document["matches"])
                link = self.evidence(listed, toc, path, label)
                self.evidence(document, section, path, label)
                hits = self.index.search(label, self.sources, **options)
                hit, = [item for item in hits if item["relative_path"] == self.report]
                for body in (
                    self.index.open_section(document, section, self.sources, **options),
                    self.index.open(hit, self.sources, **options),
                ):
                    self.assertIn(label, body)
                    self.assertIn(path, body)
                verified = self.verify(link, **options)
                self.assertEqual(verified["relative_path"], path)
                self.assertEqual(verified["sha256"], sha256(data).hexdigest())
                backlinks = self.index.backlinks("library", path, self.sources, **options)
                self.assertCountEqual([item["document"]["relative_path"] for item in backlinks], reports)
                for item in backlinks:
                    self.assertEqual(item["document"]["source"], "library")
                    self.assertEqual(item["attachment"]["relative_path"], path)
                    backref = Evidence(item["document"], item["section"], item["attachment"])
                    self.assertEqual(self.verify(backref, **options)["sha256"], sha256(data).hexdigest())

        for call, args in (
            (self.index.map, (self.sources,)),
            (self.index.map_documents, (self.sources,)),
            (self.index.search, (self.anchor, self.sources)),
            (self.index.search_documents, (self.anchor, self.sources)),
            (self.index.open, (hit, self.sources)),
            (self.index.open_section, (listed, toc, self.sources)),
            (self.index.verify_attachment, (link.document, link.section, link.attachment, self.sources)),
            (self.index.backlinks, ("library", self.code_path, self.sources)),
        ):
            with self.subTest(method=call.__name__), self.assertRaises(TypeError):
                call(*args, self.roots)

    def test_evidence_roots_do_not_add_search_roots_or_persist_evidence(self):
        self.write_report()
        self.write(self.library, "plain.md", "# 공개 대조표\nplainCacheAnchor_v1\n")
        options = {"evidence_roots": self.roots}
        mapped = self.index.map_documents(self.sources, **options)
        self.assertCountEqual([(item["source"], item["relative_path"]) for item in mapped["documents"]],
                              [("library", self.report), ("library", "plain.md")])
        legacy = self.index.map(self.sources, **options)
        self.assertCountEqual([item["relative_path"] for item in legacy], [self.report, "plain.md"])
        document, section = self.report_section(mapped)
        payloads = ("codeEvidencePayload_v1", "testEvidencePayload_v1", self.markdown_token)
        for path, label in ((self.code_path, self.code_label), (self.test_path, self.test_label)):
            self.verify(self.evidence(document, section, path, label), **options)
        self.assert_no_hits(*payloads, self.markdown_title, **options)
        self.assert_cache_hidden(
            *payloads, self.markdown_title, self.code_label, self.test_label, self.markdown_label,
            self.code_path, self.test_path, self.markdown_path,
        )

    def test_grants_are_scoped_to_the_named_source(self):
        self.write_report()
        self.write_report(source=self.project)
        options = {"evidence_roots": self.roots}
        for result in (self.index.map_documents(self.sources, **options),
                       self.index.search_documents(self.anchor, self.sources, **options)):
            allowed, allowed_section = self.report_section(result)
            denied, denied_section = self.report_section(result, "project")
            self.evidence(allowed, allowed_section, self.code_path, self.code_label)
            body = self.index.open_section(denied, denied_section, self.sources, **options)
            self.assertIn(self.anchor, body)
            for response in (denied, body):
                self.assert_hidden(response, self.code_label, self.test_label, self.code_path, self.test_path)
        for path in (self.code_path, self.test_path):
            self.assert_no_backlinks("project", path, self.code_label, self.test_label, path, **options)
        hits = self.index.search(self.code_label, self.sources, **options)
        self.assertEqual({hit["source"] for hit in hits}, {"library"})

    def test_narrowing_and_revocation_hide_evidence_on_warm_and_reopened_cache(self):
        self.write_report()
        options = {"evidence_roots": self.roots}
        document, section = self.report_section(self.index.map_documents(self.sources, **options))
        code = self.evidence(document, section, self.code_path, self.code_label)
        test = self.evidence(document, section, self.test_path, self.test_label)
        hit, = self.index.search(self.test_label, self.sources, **options)
        for evidence in (code, test):
            self.verify(evidence, **options)

        for state, current, blocked in (
            ("축소", {"evidence_roots": {"library": [self.src]}}, [test]),
            ("기본", {}, [code, test]),
            ("회수", {"evidence_roots": {}}, [code, test]),
        ):
            with self.subTest(state=state):
                hidden = tuple(item.attachment[key] for item in blocked for key in ("label", "relative_path"))
                if len(blocked) == 2:
                    hidden += (self.markdown_label, self.markdown_path)
                for open_retained in (
                    lambda: self.index.open_section(document, section, self.sources, **current),
                    lambda: self.index.open(hit, self.sources, **current),
                ):
                    try:
                        response = open_retained()
                    except (OSError, ValueError) as error:
                        response = error
                    self.assert_hidden(response, *hidden)
                for evidence in blocked:
                    path, label = (evidence.attachment[key] for key in ("relative_path", "label"))
                    self.assert_denied(lambda: self.verify(evidence, **current), *hidden)
                    self.assert_no_backlinks("library", path, *hidden, **current)
                    self.assert_no_hits(label, **current)
                self.assert_public_views(*hidden, **current)
                self.assert_cache_hidden(*hidden)
                self.index = Index(self.cache)
                self.assert_public_views(*hidden, **current)
                if state == "축소":
                    fresh = self.report_section(self.index.map_documents(self.sources, **current))
                    self.verify(self.evidence(*fresh, self.code_path, self.code_label), **current)

    def test_unapproved_relative_and_absolute_paths_stay_hidden_with_a_grant(self):
        denied_root = self.src.with_name("src-denied")
        denied_file = self.write(denied_root, "denied-proof.py", b"deniedProofPayload_v1")
        outside = "../../src-denied/denied-proof.py"
        labels = ("outsideRelativeCaption_v1", "outsideAbsoluteCaption_v1", "insideAbsoluteCaption_v1")
        paths = (outside, denied_file.as_posix(), self.code_file.as_posix())
        self.write_report(*zip(labels, paths))
        options = {"evidence_roots": self.roots}
        hidden = (*labels, *paths, denied_file.name)
        self.assert_public_views(*hidden, **options)
        self.assert_no_hits(*labels, **options)
        for path in paths:
            self.assert_no_backlinks("library", path, *hidden, **options)
        document, section = self.report_section(self.index.map_documents(self.sources, **options))
        self.verify(self.evidence(document, section, self.code_path, self.code_label), **options)
        self.assert_cache_hidden(*hidden, "deniedProofPayload_v1")

    def test_forged_and_changed_evidence_cannot_be_verified(self):
        report = self.write_report()
        options = {"evidence_roots": self.roots}
        document, section = self.report_section(self.index.map_documents(self.sources, **options))
        code = self.evidence(document, section, self.code_path, self.code_label)
        replacement = Evidence(document, section, {**code.attachment, "relative_path": self.test_path})
        forged = Evidence(document, section, {**code.attachment, "reference": "forged-evidence"})
        forged_section = Evidence(document, {**section, "reference": "forged-section"}, code.attachment)
        hidden = (self.code_path, self.test_path, self.code_label, self.test_label, str(self.code_file))
        self.verify(code, **options)
        for evidence in (replacement, forged, forged_section):
            self.assert_denied(lambda: self.verify(evidence, **options), *hidden)

        # 파일 크기와 수정 시각이 같아도 이전 검증 참조를 사용하지 못해야 합니다.
        changed = self.code_bytes.replace(b"_v1", b"_v2")
        info = self.code_file.stat()
        self.code_file.write_bytes(changed)
        os.utime(self.code_file, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assert_denied(lambda: self.verify(code, **options), *hidden)
        fresh = self.report_section(self.index.map_documents(self.sources, **options))
        updated = self.evidence(*fresh, self.code_path, self.code_label)
        self.assertEqual(self.verify(updated, **options)["sha256"], sha256(changed).hexdigest())
        report.write_bytes(report.read_bytes().replace(self.anchor.encode(), b"editedEvidenceAnchor_v2"))
        self.assert_denied(lambda: self.verify(updated, **options), *hidden)
        self.assert_denied(lambda: self.index.open_section(*fresh, self.sources, **options), *hidden)


class EvidenceRedirectTest(EvidenceRootsFixture):
    def create_redirect(self, link, target, *, directory):
        if os.name == "nt" and directory:
            result = subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True, timeout=15,
            )
            if result.returncode:
                detail = (result.stdout + result.stderr).decode("oem", errors="replace").strip()
                self.skipTest(f"Windows 디렉터리 접합점을 만들 수 없습니다. 종료 코드 {result.returncode}. {detail}")
            self.addCleanup(link.rmdir)
            self.assertTrue(link.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        else:
            try:
                link.symlink_to(target, target_is_directory=directory)
            except NotImplementedError:
                self.skipTest("현재 플랫폼에서 심볼릭 링크를 지원하지 않습니다.")
            except OSError as error:
                code = getattr(error, "winerror", None)
                if code == 1314:
                    self.skipTest("Windows 파일 심볼릭 링크를 만들 권한이 없습니다. WinError 1314.")
                if error.errno in {errno.EACCES, errno.EPERM, errno.ENOSYS, errno.ENOTSUP}:
                    self.skipTest(f"현재 플랫폼에서 심볼릭 링크를 만들 수 없습니다. errno {error.errno}.")
                raise
            self.addCleanup(link.unlink)
            self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), target.resolve())

    def test_reparse_directory_and_parent_segments_cannot_cross_the_boundary(self):
        outside = self.root / "redirect-target"
        target = self.write(outside, "redirect-proof.py", b"redirectProofPayload_v1")
        redirect = self.src / "redirected"
        self.create_redirect(redirect, outside, directory=True)
        direct = "../../src/redirected/redirect-proof.py"
        parent = "../../src/redirected/../proof.py"
        self.write_report(("redirectProofCaption_v1", direct), ("redirectParentCaption_v1", parent))
        options = {"evidence_roots": self.roots}
        hidden = ("redirectProofCaption_v1", "redirectParentCaption_v1", redirect.name, target.name, outside.name)
        self.assert_public_views(*hidden, **options)
        self.assert_no_hits(*hidden[:2], **options)
        for path in (direct, parent):
            self.assert_no_backlinks("library", path, *hidden, **options)
        document, section = self.report_section(self.index.map_documents(self.sources, **options))
        self.verify(self.evidence(document, section, self.code_path, self.code_label), **options)

    def test_evidence_grant_does_not_follow_a_replaced_root(self):
        self.write_report()
        outside = self.root / "replaced-root-target"
        self.write(outside, self.code_file.name, b"replacedRootPayload_v1")
        options = {"evidence_roots": self.roots}
        document, section = self.report_section(self.index.map_documents(self.sources, **options))
        code = self.evidence(document, section, self.code_path, self.code_label)
        self.verify(code, **options)
        self.src.rename(self.root / "previous-src")
        self.create_redirect(self.src, outside, directory=True)
        hidden = (self.code_path, self.code_label, outside.name, "replacedRootPayload_v1")
        self.assert_denied(lambda: self.verify(code, **options), *hidden)
        self.assert_no_backlinks("library", self.code_path, *hidden, **options)
        self.assert_no_hits(self.code_label, **options)
        self.assert_public_views(*hidden, **options)
        current = self.report_section(self.index.map_documents(self.sources, **options))
        self.verify(self.evidence(*current, self.test_path, self.test_label), **options)

    def test_file_symlink_inside_evidence_root_is_hidden(self):
        target = self.write(self.root / "symlink-target", "symlink-proof.py", b"symlinkProofPayload_v1")
        alias = self.src / "alias-proof.py"
        self.create_redirect(alias, target, directory=False)
        path, label = "../../src/alias-proof.py", "symlinkProofCaption_v1"
        self.write_report((label, path))
        options = {"evidence_roots": self.roots}
        hidden = (label, path, target.name, target.parent.name)
        self.assert_public_views(*hidden, **options)
        self.assert_no_hits(label, **options)
        self.assert_no_backlinks("library", path, *hidden, **options)


class EvidenceRootsCliTest(EvidenceRootsFixture):
    def cli_ok(self, *arguments):
        result = self.cli(*arguments)
        self.assertEqual(result.returncode, 0, result)
        return result

    def test_repeated_global_grants_apply_to_search_map_open_verify_and_backlinks(self):
        self.write_report()
        code_option = ("--evidence-root", f"library={self.src}")
        test_option = ("--evidence-root", f"library={self.tests}")
        options = (*code_option, *test_option)
        for command in (("map",), ("search", self.anchor)):
            listing = self.cli_ok(*options, *command)
            opened = self.cli_ok(*options, *command, "--open", "1:2")
            for result in (listing, opened):
                for value in (self.code_label, self.code_path, self.test_label, self.test_path):
                    self.assertIn(value, result.stdout)
        flat = self.cli_ok(*options, "search", self.test_label, "--open", "1")
        self.assertIn(self.test_path, flat.stdout)
        for number, path, label, data in (
            (1, self.code_path, self.code_label, self.code_bytes),
            (2, self.test_path, self.test_label, self.test_bytes),
        ):
            selection = self.cli_ok(*options, "verify-attachment", f"1:2:{number}")
            self.assertIn(path, selection.stdout)
            self.assertIn(sha256(data).hexdigest(), selection.stdout)
            links = self.cli_ok(*options, "backlinks", "library", path)
            self.assertIn(self.report, links.stdout)
            self.assertIn(label, links.stdout)

        for current in (code_option, ()):
            with self.subTest(options=current):
                hidden = (self.test_label, self.test_path)
                if not current:
                    hidden += (self.code_label, self.code_path)
                for command in (("map",), ("search", self.anchor)):
                    listing = self.cli_ok(*current, *command)
                    body = self.cli_ok(*current, *command, "--open", "1:2")
                    self.assertIn(self.anchor, body.stdout)
                    for result in (listing, body):
                        self.assertIn(self.internal_label, result.stdout)
                        self.assert_hidden(result.stdout + result.stderr, *hidden)
                failed = self.cli(*current, "verify-attachment", "1:2:2")
                self.assertNotEqual(failed.returncode, 0, failed)
                self.assert_hidden(failed.stdout + failed.stderr, *hidden, sha256(self.test_bytes).hexdigest())
                links = self.cli_ok(*current, "backlinks", "library", self.test_path)
                self.assert_hidden(links.stdout + links.stderr, *hidden, self.report)

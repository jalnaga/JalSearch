"""합성 문서로 검색 관련도와 절 열람의 공개 계약을 검증합니다."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from jalsearch import Index


SELECTION_PATH = "cases/selection.md"
SELECTION_TITLE = "익스포트 도중 취소하면 원래 선택이 풀린다"
SELECTION_DESCRIPTION = f"‘{SELECTION_TITLE}’ 사례의 취소 시 복원 기준을 기록합니다."
SELECTION_APPLIES = "샘플 익스포터가 같은 장면의 객체 선택을 바꿀 때"
SELECTION_SECTION = "증상과 적용 조건"
CANCEL = "취소하면 원래 선택을 복원한다."
SUCCESS = "성공하면 내보낸 객체의 새 선택을 유지한다."


class RelevanceTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sources = {name: self.root / name for name in ("library", "exporter")}
        for source in self.sources.values():
            source.mkdir()
        self.index = Index(self.root / "cache")

    def write(self, root, relative_path, text):
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def write_selection_case(self):
        return self.write(
            self.sources["library"], SELECTION_PATH,
            f"---\ntype: Case\ntitle: {SELECTION_TITLE}\n"
            f"description: {SELECTION_DESCRIPTION}\napplies_when: {SELECTION_APPLIES}\n---\n\n"
            f"## {SELECTION_SECTION}\n"
            f"{SELECTION_TITLE}.\n같은 장면에서 내보낼 객체로 바꾼 경우에 적용한다.\n{CANCEL}\n\n"
            "## 최소 재현\n샘플 장면을 연 뒤 내보내기 대화상자를 띄운다.\n\n"
            f"## 성공 경로\n{SUCCESS}\n\n"
            "## 기록할 항목\n도구 버전과 장면 이름을 기록한다.\n",
        )

    def section_keys(self, hits):
        return [(hit["source"], hit["relative_path"], hit["heading"]) for hit in hits]

    def test_exact_body_section_precedes_document_metadata_without_repeated_sections(self):
        self.write_selection_case()
        self.write(
            self.sources["exporter"], "triage.md",
            f"---\ntitle: {SELECTION_TITLE}\ndescription: {SELECTION_DESCRIPTION}\n---\n\n"
            "## 접수\n보고 날짜를 적는다.\n\n## 기록\n재현 환경을 보관한다.\n",
        )

        hits = self.index.search(SELECTION_TITLE, self.sources)
        # 제목이나 설명의 일치가 본문 근거가 없는 절마다 반복되지 않아야 합니다.
        self.assertEqual(
            self.section_keys(hits)[:1], [("library", SELECTION_PATH, SELECTION_SECTION)]
        )
        self.assertCountEqual(
            [(hit["source"], hit["relative_path"]) for hit in hits],
            [("library", SELECTION_PATH), ("exporter", "triage.md")],
        )
        section = self.index.open(hits[0], self.sources)
        self.assertIn(CANCEL, section)
        self.assertNotIn(SUCCESS, section)

    def test_title_only_search_returns_one_openable_result_per_document(self):
        title = "야간 점검 절차"
        case = self.write(
            self.sources["library"], "schedule.md",
            f"---\ntype: Case\ntitle: {title}\n---\n\n"
            "## 담당자\n연락처를 확인한다.\n\n## 처리 기록\n완료 시각을 표에 적는다.\n",
        )
        notes = self.write(
            self.sources["library"], "notes.md",
            f"# {title}\n\n## 준비물\n빈 양식을 꺼낸다.\n\n## 보관\n양식을 보관함에 넣는다.\n",
        )

        hits = self.index.search(title, self.sources)
        self.assertCountEqual(
            [(hit["source"], Path(hit["path"])) for hit in hits],
            [("library", case), ("library", notes)],
        )
        # 대표 절의 선택은 검색 구현에 맡기고 받은 참조를 열 수 있는지 확인합니다.
        for hit in hits:
            with self.subTest(path=hit["path"]):
                self.assertTrue(self.index.open(hit, self.sources).strip())

    def test_conversational_selection_query_finds_cancel_evidence(self):
        case = self.write_selection_case()

        hits = self.index.search("익스포터 선택이 풀려요", self.sources)
        self.assertEqual(self.section_keys(hits), [("library", SELECTION_PATH, SELECTION_SECTION)])
        hit = hits[0]
        self.assertEqual(Path(hit["path"]), case)
        self.assertEqual(hit["title"], SELECTION_TITLE)
        self.assertEqual(hit["type"], "Case")
        self.assertEqual(hit["description"], SELECTION_DESCRIPTION)
        self.assertEqual(hit["applies_when"], SELECTION_APPLIES)
        self.assertTrue(hit["version"])
        section = self.index.open(hit, self.sources)
        self.assertIn(CANCEL, section)
        self.assertNotIn(SUCCESS, section)

    def test_matching_sections_in_one_document_and_across_sources_are_preserved(self):
        path = "binding.md"
        sections = {
            ("library", path, "캐시 갱신"): "재바인딩 실패 뒤 참조 캐시를 갱신한다.",
            ("library", path, "파일 재열기"): "재바인딩 실패 뒤 장면 파일을 다시 연다.",
            ("exporter", path, "캐시 갱신"): "재바인딩 실패를 작업 로그에 남긴다.",
        }
        for source in self.sources:
            text = "# 참조 복구\n\n" + "\n".join(
                f"## {heading}\n{body}\n"
                for (owner, _, heading), body in sections.items() if owner == source
            )
            self.write(self.sources[source], path, text)

        hits = self.index.search("재바인딩 실패", self.sources)
        keys = self.section_keys(hits)
        self.assertCountEqual(keys, list(sections))
        for key, hit in zip(keys, hits):
            with self.subTest(section=key):
                body = self.index.open(hit, self.sources)
                self.assertIn(sections[key], body)
                for other in set(sections) - {key}:
                    self.assertNotIn(sections[other], body)

    def test_other_conversational_symptom_excludes_related_terms_without_evidence(self):
        heading = "미리보기 중단"
        body = "렌더링을 시작하면 미리보기가 멈춘다. 저장한 장면을 다시 연다."
        self.write(self.sources["library"], "preview.md", f"# 화면 증상\n\n## {heading}\n{body}\n")
        self.write(
            self.sources["exporter"], "settings.md",
            "# 렌더링 미리보기\n\n## 화면 설정\n렌더링 미리보기의 배율과 밝기를 조절한다.\n",
        )
        self.write(
            self.sources["exporter"], "upload.md",
            "# 자료 전송\n\n## 접속 장애\n연결이 끊기면 파일 업로드가 멈춘다.\n",
        )

        hits = self.index.search("렌더링 미리보기가 멈춰요", self.sources)
        self.assertEqual(self.section_keys(hits), [("library", "preview.md", heading)])
        self.assertIn(body, self.index.open(hits[0], self.sources))

    def test_revoked_source_and_empty_results_after_indexing(self):
        private = self.root / "private"
        full_scope = {**self.sources, "private": private}
        exact_query = "렌더링 미리보기가 멈춘다"
        self.write(
            self.sources["library"], "preview.md",
            f"# 공개 사례\n\n## 증상\n{exact_query}.\n",
        )
        self.write(
            private, "private-marker.md",
            f"# 비공개제목\n\n## 비공개소제목\n{exact_query}. 비공개본문표식\n",
        )
        private_hits = [
            hit for hit in self.index.search(exact_query, full_scope) if hit["source"] == "private"
        ]
        self.assertEqual(len(private_hits), 1, private_hits)
        private_hit = private_hits[0]
        self.assertIn("비공개본문표식", self.index.open(private_hit, full_scope))

        with self.assertRaises(Exception):
            self.index.open(private_hit, self.sources)
        exact_hits = self.index.search(exact_query, self.sources)
        self.assertEqual(self.section_keys(exact_hits), [("library", "preview.md", "증상")])
        for entries in (
            exact_hits,
            self.index.search("렌더링 미리보기가 멈춰요", self.sources),
            self.index.map(self.sources),
        ):
            self.assertTrue(all(entry["source"] in self.sources for entry in entries), entries)
            for marker in ("private-marker.md", "비공개제목", "비공개소제목", "비공개본문표식"):
                self.assertNotIn(marker, repr(entries))
        for query in ("", " \t\n", "비공개본문표식", "물류 송장 바코드"):
            with self.subTest(query=query):
                self.assertEqual(self.index.search(query, self.sources), [])

    def test_finds_untracked_line_ending_conflict_and_opens_preservation_section(self):
        path = "intake.md"
        heading = "양쪽 사본 보존 기준"
        rule = (
            "두 입력의 줄바꿈이 다르고 원시 SHA-256도 서로 다르면 "
            "양쪽 사본을 보존한 뒤 충돌로 검토한다."
        )
        comparison = "원시 해시와 LF 정규화 뒤에 계산한 해시를 대조한다."
        document = self.write(
            self.sources["library"], path,
            "---\ntitle: 미추적 자료의 줄바꿈 충돌\n"
            "description: 원시 바이트가 달라진 사본의 처리 기준\n---\n\n"
            f"## {heading}\n{rule}\n\n"
            f"## 비교 방법\n{comparison}\n",
        )

        hits = self.index.search("미추적 두 입력 줄바꿈 원시 해시 충돌", self.sources)
        matching = [
            hit for hit in hits
            if (hit["source"], hit["relative_path"], hit["heading"]) == ("library", path, heading)
        ]
        self.assertEqual(len(matching), 1, self.section_keys(hits))
        self.assertEqual(Path(matching[0]["path"]), document)
        section = self.index.open(matching[0], self.sources)
        self.assertIn(rule, section)
        self.assertNotIn(comparison, section)

    def test_finds_evidence_retention_section_after_candidate_submission(self):
        path = "handoff.md"
        heading = "제출 이후 열람"
        rule = "후보를 제출한 뒤에도 검토에 사용한 근거를 보존하고 같은 경로에서 다시 열 수 있게 한다."
        comparison = "원본 커밋을 기록하고 저장한 자료를 원본 바이트와 대조한다."
        document = self.write(
            self.sources["exporter"], path,
            "# 제출 상태와 근거 접근성\n\n"
            f"## {heading}\n{rule}\n\n"
            f"## 무결성 확인\n{comparison}\n",
        )

        hits = self.index.search("후보 제출하고 원본 근거가 남는지", self.sources)
        matching = [
            hit for hit in hits
            if (hit["source"], hit["relative_path"], hit["heading"]) == ("exporter", path, heading)
        ]
        self.assertEqual(len(matching), 1, self.section_keys(hits))
        self.assertEqual(Path(matching[0]["path"]), document)
        section = self.index.open(matching[0], self.sources)
        self.assertIn(rule, section)
        self.assertNotIn(comparison, section)

    def test_weak_clues_across_documents_and_sources_do_not_create_a_match(self):
        self.write(
            self.sources["library"], "notes.md",
            "# 미추적 자료 정리\n\n## 편집기 설정\n"
            "두 입력의 줄바꿈을 편집기에서 맞추고 원시 사본은 샘플로 남긴다.\n",
        )
        self.write(
            self.sources["library"], "transfer.md",
            "# 전송 점검\n\n## 해시 기록\n내려받은 파일의 해시를 작업 일지에 적는다.\n",
        )
        self.write(
            self.sources["exporter"], "notes.md",
            "# 일정 관리\n\n## 충돌 알림\n업로드 예약 시간이 겹치면 알림을 띄운다.\n",
        )

        hits = self.index.search("미추적 두 입력 줄바꿈 원시 해시 충돌", self.sources)
        self.assertEqual(self.section_keys(hits), [])

    def test_voucher_query_ranks_the_retention_section_above_weaker_evidence(self):
        rule = "전표 승인할 때 서명 근거를 보존해야 한다. 절차는 운영 지침을 따른다."
        copy_note = "원본 문서를 기록한다."
        self.write(
            self.sources["library"], "positive.md",
            f"# 전표 승인 안내\n\n## 증거 보관\n{rule}\n\n## 사본\n{copy_note}\n",
        )
        self.write(
            self.sources["library"], "opposite.md",
            "# 전표 승인 안내\n\n## 증거 폐기\n"
            "전표 승인할 때 서명 근거 보존 절차에 따라 해당 근거를 보존하지 않는다.\n\n"
            "## 사본\n원본 문서를 반환한다.\n",
        )
        self.write(
            self.sources["library"], "unrelated.md",
            "# 전표 안내\n\n## 공급업체\n"
            "전표 승인할 때 배송용 라벨을 교체한다. 서명 근거 보존 절차는 별도 차량 점검에 적용된다.\n\n"
            "## 기록\n원본 문서를 주문처로 반송한다.\n",
        )

        hits = self.index.search("전표 승인할 때 원본 서명 근거 보존 절차", self.sources)
        keys = self.section_keys(hits)
        self.assertEqual(keys[:1], [("library", "positive.md", "증거 보관")], keys)
        section = self.index.open(hits[0], self.sources)
        self.assertIn(rule, section)
        self.assertNotIn(copy_note, section)

    def test_transport_queries_rank_the_requested_policy_across_file_orders(self):
        affirmative = (
            "연결 해제",
            "야간 운송 시작할 때 배터리를 분리해야 한다. 절차는 운송 지침을 따른다.",
        )
        negative = (
            "연결 유지",
            "야간 운송 시작할 때 배터리 분리 절차에 따라 배터리를 분리하지 않는다.",
        )
        unrelated = (
            "적재 확인",
            "야간 운송 시작할 때 적재함을 잠근다. 배터리 분리 절차는 별도 정비 작업에 적용한다.",
        )
        sections = (affirmative, negative, unrelated)
        layouts = (("a.md", "c.md", "b.md"), ("c.md", "a.md", "b.md"))
        for layout, paths in enumerate(layouts):
            sources = {"library": self.root / f"layout-{layout}"}
            for path, (heading, body) in sorted(zip(paths, sections)):
                self.write(
                    sources["library"], path,
                    f"# 장비 안내\n\n## {heading}\n{body}\n\n## 장비 목록\n예비 장비를 기록한다.\n",
                )

            for query, path, (heading, body) in (
                ("야간 운송 시작할 때 예비 배터리 분리 절차", paths[0], affirmative),
                ("야간 운송 시작할 때 예비 배터리 분리하지 않는다", paths[1], negative),
            ):
                with self.subTest(query=query, expected_path=path):
                    hits = self.index.search(query, sources)
                    keys = self.section_keys(hits)
                    self.assertEqual(keys[:1], [("library", path, heading)], keys)
                    self.assertIn(body, self.index.open(hits[0], sources))


if __name__ == "__main__":
    unittest.main()

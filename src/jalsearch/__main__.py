"""명령줄에서 문서와 절을 찾고 원본 근거를 검증합니다."""

import argparse
from collections import defaultdict
import os
from pathlib import Path
import re
import sys

from . import Index
from ._curation import curate
from ._knowledge import discover_sources


def _named_directory(value):
    name, separator, directory = value.partition("=")
    if not separator or not name or not directory:
        raise argparse.ArgumentTypeError("이름=디렉터리 형식으로 지정해 주세요.")
    return name, directory


def _choose(items, number):
    # 숫자 변환 한도와 관계없이 현재 화면에 있는 번호만 처리합니다.
    if not re.fullmatch(r"[0-9]+", number):
        raise ValueError
    digits = number.lstrip("0")
    if not digits or len(digits) > len(str(len(items))) or int(digits) > len(items):
        raise ValueError
    return items[int(digits) - 1]


def _select_section(documents, document_number, section_number):
    document = _choose(documents, document_number)
    return document, _choose(document["toc"], section_number)


def _print_attachment(number, attachment, indent):
    status = attachment["status"]
    if status == "available":
        print(f"{indent}{number}. [{attachment['kind']}] {attachment['label']} "
              f"({attachment['relative_path']}, 줄 {attachment['line']})")
    else:
        print(f"{indent}{number}. {status}")


def _print_documents(result, hits):
    labels = {"direct": "적중", "corroborated": "보강", "metadata": "메타데이터"}
    by_section = {
        (hit["source"], hit["relative_path"], hit["line"]): f"{labels[kind]} {number}"
        for number, (hit, kind) in enumerate(hits, 1)
    }
    for number, document in enumerate(result["documents"], 1):
        source, path = document["source"], document["relative_path"]
        print(f"{number}. [{document['type']}] {document['title']} ({source}) {path}")
        print(f"   분야 {document['domain']}  버전 {document['version']}")
        if document["description"]:
            print(f"   {document['description']}")
        if document["applies_when"]:
            print(f"   적용 조건 {document['applies_when']}")
        for position, section in enumerate(document["toc"], 1):
            line = section["line"]
            mark = by_section.get((source, path, line))
            suffix = f" [{mark}]" if mark else ""
            indent = "  " * max(1, section["level"])
            heading = section["heading"] if section["heading"] != document["title"] else "문서 제목"
            print(f"{indent}{number}:{position} {heading} (줄 {line}){suffix}")
            for attachment_number, attachment in enumerate(section["attachments"], 1):
                _print_attachment(attachment_number, attachment, indent + "  ")


def _status(result):
    for name, status in result["sources"].items():
        print(f"{name} {status}", file=sys.stderr)
    return {"ok": 0, "partial": 3, "failed": 1}[result["status"]]


def main():
    cache_base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_CACHE_HOME")
    cache_dir = (Path(cache_base) if cache_base else Path.home() / ".cache") / "jalsearch"
    parser = argparse.ArgumentParser(description="로컬 Markdown 지도와 검색")
    parser.add_argument("--cache-dir", type=Path, default=cache_dir, help="SQLite 캐시 디렉터리")
    parser.add_argument("--source", type=_named_directory, action="append", default=[],
                        help="허용 출처 이름=디렉터리 (생략하면 JalKnowledge 설정 사용)")
    parser.add_argument("--evidence-root", type=_named_directory, action="append", default=[],
                        help="첨부에 허용할 출처 이름=디렉터리 (반복 지정 가능)")
    parser.add_argument("--include-history", action="store_true", help="정류 전 원본 목록과 순위 사용")
    commands = parser.add_subparsers(dest="command", required=True)
    mapping = commands.add_parser("map", help="문서와 목차를 표시합니다.")
    mapping.add_argument("--open", metavar="문서:절", help="목차에서 선택한 절을 엽니다.")
    search = commands.add_parser("search", help="일치한 문서와 목차를 표시합니다.")
    search.add_argument("query")
    search.add_argument("--open", metavar="번호 또는 문서:절", help="검색 결과나 목차에서 선택한 절을 엽니다.")
    backlinks = commands.add_parser("backlinks", help="허용된 첨부를 참조하는 절을 찾습니다.")
    backlinks.add_argument("source_name", metavar="출처")
    backlinks.add_argument("relative_path", metavar="상대경로")
    verify = commands.add_parser("verify-attachment", help="지도에서 선택한 첨부를 다시 검증합니다.")
    verify.add_argument("selection", metavar="문서:절:첨부")
    args = parser.parse_args()
    sources = dict(args.source)
    if len(sources) != len(args.source):
        parser.error("출처 이름을 한 번씩만 지정해 주세요.")
    if not sources:
        try:
            sources, central_repository = discover_sources()
        except ValueError as error:
            parser.error(str(error))
    evidence_roots = defaultdict(list)
    for name, directory in args.evidence_root:
        evidence_roots[name].append(directory)
    options = {"evidence_roots": evidence_roots}
    index = Index(args.cache_dir)

    if args.command == "backlinks":
        links = index.backlinks(args.source_name, args.relative_path, sources, **options)
        for link in links:
            document, section = link["document"], link["section"]
            print(f"{document['relative_path']}:{section['line']} {section['heading']}")
            _print_attachment(1, link["attachment"], "  ")
        if not links:
            print("확인 가능한 역참조가 없습니다.")
        return 0

    if args.command == "search":
        result, hits = index._search(args.query, sources, grouped=True, partial=True, **options)
    else:
        result, hits = index.map_documents(sources, **options), []
    if not args.source and not args.include_history:
        hits = curate(result, hits, sources, central_repository)
    code = _status(result)
    if code == 1:
        return code
    try:
        if args.command == "verify-attachment":
            document_number, section_number, attachment_number = args.selection.split(":")
            document, section = _select_section(result["documents"], document_number, section_number)
            attachment = _choose(section["attachments"], attachment_number)
            current = index.verify_attachment(document, section, attachment, sources, **options)
            print(f"[{current['kind']}] {current['relative_path']}  SHA-256 {current['sha256']}")
        elif args.open is None:
            _print_documents(result, hits)
            if not result["documents"]:
                print("검색 결과가 없습니다." if args.command == "search" else "등록된 출처에 Markdown 문서가 없습니다.")
        elif args.command == "search" and ":" not in args.open:
            hit, _ = _choose(hits, args.open)
            print(index.open(hit, sources, **options))
        else:
            document, section = _select_section(result["documents"], *args.open.split(":"))
            print(index.open_section(document, section, sources, **options))
    except (OSError, ValueError, TypeError):
        print("현재 결과에서 선택한 원문이나 첨부를 확인할 수 없습니다.", file=sys.stderr)
        return 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())

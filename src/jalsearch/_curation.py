"""JalKnowledge가 명시한 정류 상태를 현재 CLI 결과에만 적용합니다."""

from hashlib import sha256
import json
import sys

from . import _section_entry
from ._sources import Source


def _ledger(source):
    try:
        with source.open_attachment(".jal-curation.json") as (stream, _):
            data = json.load(stream)
    except FileNotFoundError:
        return {}
    if (not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1
            or not isinstance(data.get("entries"), dict) or not isinstance(data.get("central_copies", []), list)):
        raise ValueError
    return data


def _current(source, document, record):
    if not isinstance(record, dict) or not document["toc"]:
        return False
    # 경로는 장부에서 가져오지 않고 허용 범위 내 검색 결과로 제한합니다.
    try:
        with source.open_document(document["relative_path"]) as (stream, _):
            data = stream.read()
    except (OSError, ValueError):
        return False
    section = document["toc"][0]
    current = _section_entry(document, source, section["line"], section["heading"], sha256(data).hexdigest())
    return (current["reference"] == section["reference"]
            and sha256(data.replace(b"\r\n", b"\n")).hexdigest() == record.get("sha256"))


def _key(item):
    return item["source"], item["relative_path"]


def _hidden(records, copies):
    hidden = set()
    curated = {key: value["sha256"] for key, value in records.items() if value.get("status") == "curated"}
    for key, entry in records.items():
        status = entry.get("status")
        representative = entry.get("representative")
        if status == "retired":
            hidden.add(key)
        elif status == "alias" and isinstance(representative, str):
            if curated.get((key[0], representative)) == entry["sha256"]:
                hidden.add(key)

    # 중앙 대표가 프로젝트 원본으로 대체돼도 이미 연결된 중앙 사본은 계속 접습니다.
    for copy in copies:
        if not isinstance(copy, dict) or not all(isinstance(copy.get(k), str) for k in ("project", "central", "sha256")):
            continue
        target = ("central", copy["central"])
        if curated.get(("project", copy["project"])) == copy["sha256"] == curated.get(target):
            hidden.add(target)
    return hidden


def curate(result, hits, sources, central_repository):
    """대표 문서가 유효할 때만 사본을 접고 문서와 적중의 순서를 함께 조정합니다."""
    records = {}
    copies = []
    for name, root in sources.items():
        if result["sources"].get(name) != "ok":
            continue
        try:
            source = Source(name, root)
            ledger = _ledger(source)
        except (OSError, ValueError, RecursionError):
            print(f"{name} 정류 정보를 확인할 수 없어 전체 결과를 사용합니다.", file=sys.stderr)
            continue
        if name == "project" and central_repository and ledger.get("central_repository") == central_repository:
            copies = ledger.get("central_copies", [])
        entries = ledger.get("entries", {})
        for document in result["documents"]:
            if document["source"] == name:
                record = entries.get(document["relative_path"])
                if _current(source, document, record):
                    records[_key(document)] = record
    hidden = _hidden(records, copies)

    def priority(item):
        status = records.get(_key(item), {}).get("status")
        if status == "curated":
            return 0
        if status == "pending":
            return 2
        return 1

    documents = [doc for doc in result["documents"] if _key(doc) not in hidden]
    result["documents"] = sorted(documents, key=priority)
    visible = [pair for pair in hits if _key(pair[0]) not in hidden]
    return sorted(visible, key=lambda pair: priority(pair[0]))

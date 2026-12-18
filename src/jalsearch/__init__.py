"""허용된 로컬 출처에서 Markdown 문서를 찾고 선택한 근거를 확인합니다."""

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

from ._attachments import inspect_markdown
from ._index import METADATA, candidates, updated
from ._relevance import Query
from ._sources import Source, content_ids, version_for


__all__ = ["Index"]

_SOURCE_ERRORS = (OSError, ValueError, TypeError, sqlite3.Error)
_SELECTION_ERRORS = (*_SOURCE_ERRORS, KeyError, AttributeError)


def _proof(*parts):
    return sha256(json.dumps(parts).encode("ascii")).hexdigest()


def _document_entry(source, relative, metadata, version):
    return {
        "source": source.name,
        "path": str(source.path(relative)),
        "relative_path": relative,
        "version": version,
        **metadata,
    }


def _section_entry(entry, source, line, heading, digest):
    reference = _proof(source.cache_key, source.identity, entry["relative_path"], entry["version"], digest, line)
    return {"heading": heading, "line": line, "reference": reference}


def _attachment_reference(section, position, path, fingerprint):
    return _proof(section["reference"], position, path, fingerprint)


def _attachment_entry(section, link, position):
    if link["status"] != "available":
        return {"status": link["status"]}
    return {
        **{key: value for key, value in link.items() if key != "fingerprint"},
        "reference": _attachment_reference(section, position, link["relative_path"], link["fingerprint"]),
    }


def _from_row(source, row, revision, blobs):
    relative = row["path"]
    version = version_for(relative, row["digest"], row["objects"], revision, blobs)
    return _document_entry(source, relative, {key: row[key] for key in METADATA}, version)


def _rank_sections(query, context, sections, *, stems):
    metadata = query.matching_terms(context)
    found = compatible = False
    document = set()
    anchors, word_starts = [], []
    for row in sections:
        rank, terms = query.section_match(
            row["heading_text"], row["body_text"], metadata, corroborate=not compatible,
        )
        if rank is not None:
            found = True
            compatible = compatible or rank[0] == 0
            yield rank, row, "direct"
            # 반대 근거도 반환하고 같은 문서에서 질의 방향에 맞는 절을 계속 찾습니다.
            if not compatible:
                section = f"{row['heading_text']} {row['body_text']}"
                document.update(query.matching_terms(section, contextual=True))
        elif not compatible:
            document.update(terms)
            if query.has_anchor(terms):
                anchors.append((row, terms))
        if rank is None and stems and query.matches_word_start(row["heading_text"], row["body_text"]):
            word_starts.append(row)
    if compatible:
        return
    best = None
    if anchors:
        context_terms = query.matching_terms(context, contextual=True)
        for row, terms in anchors:
            rank = query.corroborated_rank(row["body_text"], terms, context_terms, document)
            if rank is not None and (best is None or rank < best[0]):
                best = (rank, row, "corroborated")
    if best is not None and (not found or best[0][0] == 0):
        yield best
    elif not found and metadata == query.indices:
        yield (2, 5), None, "metadata"
    elif not found:
        for row in word_starts:
            yield (3, 0), row, "direct"


def _candidate_sections(db, schema, path, lines):
    lines = sorted(lines - {0})
    for first in range(0, len(lines), 500):
        batch = lines[first:first + 500]
        placeholders = ", ".join("?" for _ in batch)
        yield from db.execute(
            f"""SELECT * FROM {schema}.section
                WHERE path = ? AND line IN ({placeholders}) ORDER BY line""",
            (path, *batch),
        )


def _ranked(db, schema, query, *, stems):
    for path, lines in candidates(db, schema, query.index_terms(stems=stems)).items():
        document = db.execute(f"SELECT * FROM {schema}.document WHERE path = ?", (path,)).fetchone()
        context = " ".join((path, *(document[key] for key in METADATA)))
        sections = _candidate_sections(db, schema, path, lines)
        for rank, row, kind in _rank_sections(query, context, sections, stems=stems):
            if row is None:
                row = db.execute(
                    f"SELECT * FROM {schema}.section WHERE path = ? AND line = ?",
                    (path, document["representative"]),
                ).fetchone()
            yield rank, document, row, kind


def _with_toc(db, schema, entry, source, digest, links):
    toc = []
    for row in db.execute(
        f"SELECT heading, line, level FROM {schema}.section WHERE path = ? ORDER BY line",
        (entry["relative_path"],),
    ):
        line = row["line"]
        section = _section_entry(entry, source, line, row["heading"], digest)
        section["level"] = row["level"]
        section["attachments"] = [
            _attachment_entry(section, link, position)
            for position, link in enumerate(links.get(line, ()))
        ]
        toc.append(section)
    return {**entry, "toc": toc, "matches": []}


def _map_key(entry):
    return entry["domain"], entry["source"], entry["relative_path"]


def _search_key(result):
    rank, hit, _ = result
    return rank, hit["source"], hit["relative_path"], hit["line"]


def _matches_entry(supplied, expected):
    return all(supplied.get(key) == value for key, value in expected.items())


def _result(statuses, documents):
    available = sum(status == "ok" for status in statuses.values())
    status = "ok" if available == len(statuses) else "partial" if available else "failed"
    return {"status": status, "sources": statuses, "documents": documents}


class Index:
    """호출마다 전달받은 출처만 조회하는 로컬 SQLite 색인입니다."""

    def __init__(self, cache_dir):
        self.cache_dir = Path(os.path.abspath(cache_dir))

    def _sources(self, sources, read, *, partial, evidence_roots):
        statuses, results = {}, []
        for name, root in sources.items():
            try:
                result = read(Source(name, root, evidence_roots=(evidence_roots or {}).get(name, ())))
            except _SOURCE_ERRORS:
                if not partial:
                    raise
                statuses[name] = "unavailable"
            else:
                statuses[name] = "ok"
                results.append(result)
        return statuses, results

    def _search_source(self, source, query, grouped):
        hits, documents = [], {}
        with updated(self.cache_dir, source) as (db, links):
            if not query.terms:
                return hits, documents
            revision, blobs = source.git_versions()
            schemas = ("main", "live") if links else ("main",)
            for schema in schemas:
                for rank, row, section, kind in _ranked(db, schema, query, stems=grouped and len(query.terms) == 1):
                    path = row["path"]
                    entry = _from_row(source, row, revision, blobs)
                    proof = _section_entry(entry, source, section["line"], section["heading"], row["digest"])
                    hits.append((rank, {**entry, **proof}, kind))
                    if grouped:
                        if path not in documents:
                            documents[path] = _with_toc(db, schema, entry, source, row["digest"], links.get(path, {}))
                        if kind == "direct":
                            documents[path]["matches"].append(section["line"])
        return hits, documents

    def _search(self, query, sources, *, grouped, partial, evidence_roots=None):
        query = Query(query)
        statuses, results = self._sources(
            sources, lambda source: self._search_source(source, query, grouped),
            partial=partial, evidence_roots=evidence_roots,
        )
        hits = sorted((hit for source_hits, _ in results for hit in source_hits), key=_search_key)
        documents = {
            (document["source"], document["relative_path"]): document
            for _, entries in results for document in entries.values()
        }
        ordered = []
        if grouped:
            for _, hit, _ in hits:
                document = documents.pop((hit["source"], hit["relative_path"]), None)
                if document is not None:
                    document["matches"].sort()
                    ordered.append(document)
        return _result(statuses, ordered), [(hit, kind) for _, hit, kind in hits]

    def search(self, query, sources, *, evidence_roots=None):
        """질의에 일치하는 절의 메타데이터와 원문 참조를 반환합니다."""
        _, hits = self._search(query, sources, grouped=False, partial=False, evidence_roots=evidence_roots)
        return [hit for hit, _ in hits]

    def search_documents(self, query, sources, *, evidence_roots=None):
        """질의에 해당하는 문서, 직접 일치 줄, 목차와 출처별 상태를 반환합니다."""
        result, _ = self._search(query, sources, grouped=True, partial=True, evidence_roots=evidence_roots)
        return result

    def _map_source(self, source, grouped):
        entries = []
        with updated(self.cache_dir, source) as (db, links):
            revision, blobs = source.git_versions()
            schemas = ("main", "live") if links else ("main",)
            for schema in schemas:
                for row in db.execute(f"SELECT * FROM {schema}.document"):
                    entry = _from_row(source, row, revision, blobs)
                    if grouped:
                        entry = _with_toc(db, schema, entry, source, row["digest"], links.get(row["path"], {}))
                    entries.append(entry)
        return entries

    def map(self, sources, *, evidence_roots=None):
        """분야별로 묶어 볼 수 있는 문서 항목을 반환합니다."""
        _, results = self._sources(
            sources, lambda source: self._map_source(source, False), partial=False, evidence_roots=evidence_roots,
        )
        return sorted((entry for entries in results for entry in entries), key=_map_key)

    def map_documents(self, sources, *, evidence_roots=None):
        """허용된 문서의 목차와 출처별 상태를 반환합니다."""
        statuses, results = self._sources(
            sources, lambda source: self._map_source(source, True), partial=True, evidence_roots=evidence_roots,
        )
        return _result(statuses, sorted((entry for entries in results for entry in entries), key=_map_key))

    @contextmanager
    def _current_section(self, document, selection, sources, *, legacy=False, evidence_roots):
        name = document.get("source")
        if name not in sources:
            raise PermissionError("현재 허용된 출처에서만 원문을 열 수 있습니다.")
        source = Source(name, sources[name], evidence_roots=(evidence_roots or {}).get(name, ()))
        relative = document["relative_path"]
        if document.get("path") != str(source.path(relative)):
            raise ValueError("검색 결과의 원문 경로가 일치하지 않습니다.")
        revision, blobs = source.git_versions()
        with source.open_document(relative) as (file, _):
            data = file.read()
            digest, objects = content_ids(data)
            version = version_for(relative, digest, objects, revision, blobs)
            if document.get("version") != version:
                raise ValueError("원문 버전이 변경되었습니다. 다시 검색해 주세요.")
            metadata, sections, links = inspect_markdown(data.decode("utf-8-sig"), relative, source)
            entry = _document_entry(source, relative, metadata, version)
            if _matches_entry(document, entry):
                for section in sections:
                    if section.line != selection.get("line"):
                        continue
                    expected = _section_entry(entry, source, section.line, section.heading, digest)
                    if not legacy:
                        expected["level"] = section.level
                    if _matches_entry(selection, expected):
                        yield source, section, expected, links[section.line]
                        return
                    break
            raise ValueError("원문 참조가 일치하지 않습니다. 다시 검색해 주세요.")

    def open(self, hit, sources, *, evidence_roots=None):
        """현재 허용 범위와 버전을 확인하고 검색 결과의 절을 원본에서 읽습니다."""
        with self._current_section(hit, hit, sources, legacy=True, evidence_roots=evidence_roots) as (_, section, _, _):
            return section.body

    def open_section(self, document, section, sources, *, evidence_roots=None):
        """현재 허용된 원문에서 선택한 목차 절의 텍스트를 반환합니다."""
        try:
            with self._current_section(document, section, sources, evidence_roots=evidence_roots) as (_, current, _, _):
                return current.body
        except _SELECTION_ERRORS:
            raise ValueError("현재 허용된 원문 절을 열 수 없습니다. 다시 조회해 주세요.") from None

    def verify_attachment(self, document, section, attachment, sources, *, evidence_roots=None):
        """선택한 참조와 대상의 현재 상태를 검증한 뒤 SHA-256을 반환합니다."""
        try:
            with self._current_section(document, section, sources, evidence_roots=evidence_roots) as (source, _, proof, links):
                for position, link in enumerate(links):
                    candidate = _attachment_entry(proof, link, position)
                    if candidate["status"] != "available" or not _matches_entry(attachment, candidate):
                        continue
                    with source.open_attachment(candidate["relative_path"]) as (file, fingerprint):
                        if fingerprint != link["fingerprint"]:
                            break
                        digest = sha256()
                        for chunk in iter(lambda: file.read(1024 * 1024), b""):
                            digest.update(chunk)
                    return {**candidate, "sha256": digest.hexdigest()}
        except _SELECTION_ERRORS:
            pass
        raise ValueError("현재 허용된 첨부를 검증할 수 없습니다. 다시 조회해 주세요.") from None

    def backlinks(self, source, relative_path, sources, *, evidence_roots=None):
        """현재 허용된 대상에 연결된 같은 출처의 문서와 절을 반환합니다."""
        try:
            current = Source(source, sources[source], evidence_roots=(evidence_roots or {}).get(source, ()))
            with current.open_attachment(relative_path) as (_, fingerprint):
                entries = self._map_source(current, True)
                with current.open_attachment(relative_path) as (_, checked):
                    if fingerprint != checked:
                        return []
                return [
                    {"document": document, "section": section, "attachment": attachment}
                    for document in sorted(entries, key=_map_key)
                    for section in document["toc"]
                    for position, attachment in enumerate(section["attachments"])
                    if attachment.get("relative_path") == relative_path
                    and attachment["reference"] == _attachment_reference(section, position, relative_path, checked)
                ]
        except _SELECTION_ERRORS:
            return []

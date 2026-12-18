"""안전한 원문 보기로 SQLite 색인을 갱신하고 질의 후보를 고릅니다."""

from contextlib import closing, contextmanager
import sqlite3

from ._attachments import inspect_markdown
from ._markdown import normalize
from ._relevance import index_terms
from ._sources import content_ids


METADATA = ("title", "type", "description", "applies_when", "domain")
_DOCUMENT = """
    CREATE TABLE IF NOT EXISTS {schema}.document (
        path TEXT PRIMARY KEY,
        fingerprint TEXT NOT NULL,
        digest TEXT NOT NULL,
        objects TEXT NOT NULL,
        representative INTEGER NOT NULL,
        title TEXT NOT NULL,
        type TEXT NOT NULL,
        description TEXT NOT NULL,
        applies_when TEXT NOT NULL,
        domain TEXT NOT NULL
    )
"""
_SECTION = """
    CREATE TABLE IF NOT EXISTS {schema}.section (
        path TEXT NOT NULL REFERENCES document(path) ON DELETE CASCADE,
        line INTEGER NOT NULL,
        level INTEGER NOT NULL,
        heading TEXT NOT NULL,
        heading_text TEXT NOT NULL,
        body_text TEXT NOT NULL,
        PRIMARY KEY (path, line)
    )
"""
_FTS = """
    CREATE VIRTUAL TABLE IF NOT EXISTS {schema}.terms USING fts5(
        tokens, detail=none, columnsize=0, content=''
    )
"""
_POSTINGS = """
    CREATE TABLE IF NOT EXISTS {schema}.postings (
        id INTEGER PRIMARY KEY,
        path TEXT NOT NULL REFERENCES document(path) ON DELETE CASCADE,
        line INTEGER NOT NULL,
        tokens TEXT NOT NULL,
        UNIQUE (path, line)
    )
"""


def _create(db, schema):
    for statement in (_DOCUMENT, _SECTION, _POSTINGS, _FTS):
        db.execute(statement.format(schema=schema))


def _insert_terms(db, schema, path, line, tokens):
    row = db.execute(f"INSERT INTO {schema}.postings(path, line, tokens) VALUES (?, ?, ?)", (path, line, tokens))
    db.execute(f"INSERT INTO {schema}.terms(rowid, tokens) VALUES (?, ?)", (row.lastrowid, tokens))


def _delete(db, path):
    db.execute(
        "INSERT INTO terms(terms, rowid, tokens) SELECT 'delete', id, tokens FROM postings WHERE path = ?", (path,),
    )
    db.execute("DELETE FROM document WHERE path = ?", (path,))


def _insert(db, schema, path, fingerprint, data, metadata, sections):
    digest, objects = content_ids(data)
    representative = next((section.line for section in sections if normalize(section.content)), sections[0].line)
    db.execute(
        f"INSERT INTO {schema}.document VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (path, fingerprint, digest, objects, representative, *(metadata[key] for key in METADATA)),
    )
    context = " ".join((path, *(metadata[key] for key in METADATA)))
    _insert_terms(db, schema, path, 0, index_terms(context))
    title = normalize(metadata["title"])
    for section in sections:
        heading, body = normalize(section.heading), normalize(section.content)
        heading = "" if heading == title else heading
        db.execute(
            f"INSERT INTO {schema}.section VALUES (?, ?, ?, ?, ?, ?)",
            (path, section.line, section.level, section.heading, heading, body),
        )
        _insert_terms(db, schema, path, section.line, index_terms(f"{heading} {body}"))


def _update(db, source):
    remaining = dict(db.execute("SELECT path, fingerprint FROM document"))
    links = {}
    for relative in source.documents():
        existing = remaining.pop(relative, None)
        # 열린 핸들로 현재 접근과 변경 여부를 확인한 뒤 이전 색인을 재사용합니다.
        with source.open_document(relative) as (file, current):
            if existing == current:
                continue
            data = file.read()
            metadata, sections, attachments = inspect_markdown(data.decode("utf-8-sig"), relative, source)
        if existing is not None:
            _delete(db, relative)
        schema = "main"
        if any(attachments.values()):
            # 링크 문구와 대상 정보가 있는 문서는 호출이 끝나면 함께 폐기합니다.
            if not links:
                db.execute("ATTACH DATABASE ':memory:' AS live")
                _create(db, "live")
            schema = "live"
            links[relative] = attachments
        _insert(db, schema, relative, current, data, metadata, sections)
    for path in remaining:
        _delete(db, path)
    return links


@contextmanager
def updated(cache_dir, source):
    cache_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(cache_dir / f"v3-{source.cache_key}.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA temp_store = MEMORY")
        with db:
            db.execute("BEGIN IMMEDIATE")
            _create(db, "main")
            yield db, _update(db, source)


def candidates(db, schema, terms):
    """전문 색인으로 걸러낸 메타데이터와 절의 줄 번호를 반환합니다."""
    rows = {}
    # 긴 질의도 SQLite 표현식 깊이에 의존하지 않도록 작은 묶음으로 처리합니다.
    for first in range(0, len(terms), 64):
        expression = " OR ".join(terms[first:first + 64])
        for path, line in db.execute(
            f"""SELECT path, line FROM {schema}.terms
                CROSS JOIN {schema}.postings ON postings.id = terms.rowid
                WHERE terms MATCH ?""", (expression,),
        ):
            rows.setdefault(path, set()).add(line)
    return rows

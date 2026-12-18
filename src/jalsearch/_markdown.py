"""검색에 사용하는 Markdown 메타데이터와 절을 읽습니다."""

from dataclasses import dataclass
import json
from pathlib import PurePosixPath
import re
from textwrap import dedent
import unicodedata


_FIELD = re.compile(r"([a-z_]+):[ \t]*(.*)")
_FIELDS = {"type", "title", "name", "description", "applies_when", "domain"}
_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?)|[ \t]*)$")
_SETEXT = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


@dataclass(frozen=True)
class Section:
    line: int
    heading: str
    body: str
    content: str
    level: int = 0


def normalize(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def _scalar(value):
    value = value.strip()
    if value.startswith('"'):
        try:
            decoded, _ = json.JSONDecoder().raw_decode(value)
            return decoded
        except ValueError:
            return value
    if value.startswith("'"):
        quoted = re.match(r"^'((?:[^']|'')*)'", value)
        if quoted:
            return quoted[1].replace("''", "'")
    return re.split(r"[ \t]+#", value, maxsplit=1)[0].strip()


def _frontmatter(lines, inspect=None):
    if not lines or lines[0].strip() != "---":
        return {}, 0
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() in {"---", "..."}), None)
    if end is None:
        return {}, 0
    if not any(_FIELD.match(line) for line in lines[1:end]):
        return {}, 0
    fields = {}
    i = 1
    while i < end:
        field = _FIELD.fullmatch(lines[i].rstrip("\r\n"))
        i += 1
        if not field or field[1] not in _FIELDS:
            continue
        key, value = field.groups()
        if re.fullmatch(r"[|>][-+]?", value.strip()):
            first = i + 1
            block = []
            while i < end and (lines[i][0].isspace() or not lines[i].strip()):
                block.append(lines[i].rstrip("\r\n"))
                i += 1
            separator = "\n" if value.startswith("|") else " "
            if inspect is not None:
                block = inspect(dedent("\n".join(block)), first, len(block)).split("\n")
            fields[key] = separator.join(line.strip() for line in block).strip()
        else:
            scalar = _scalar(value)
            safe = inspect(scalar, i, 1) if inspect is not None else scalar
            fields[key] = safe.strip() if safe != scalar else scalar
    return fields, end + 1


def _heading_name(line, level):
    line = line.rstrip("\r\n")
    heading = _ATX.fullmatch(line)
    if heading and len(heading[1]) == level:
        return re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", heading[2] or "").strip()
    return line.strip()


def _headings(lines, start, blocked=()):
    fence = None
    previous = None
    for i in range(start, len(lines)):
        if i in blocked:
            previous = None
            continue
        line = lines[i].rstrip("\r\n")
        delimiter = _FENCE.match(line)
        if fence:
            if delimiter and delimiter[1].startswith(fence) and not delimiter[2].strip():
                fence = None
            continue
        if delimiter and (delimiter[1][0] == "~" or "`" not in delimiter[2]):
            fence = delimiter[1]
            previous = None
            continue
        heading = _ATX.fullmatch(line)
        if heading:
            yield i, i + 1, len(heading[1])
            previous = None
        elif previous is not None and (underline := _SETEXT.fullmatch(line)):
            yield i - 1, i + 1, 1 if underline[0].lstrip().startswith("=") else 2
            previous = None
        else:
            previous = line.strip() if not re.match(r"^(?: {4}|\t| {0,3}(?:>|[-+*] |\d+[.)] ))", line) else None
            previous = previous or None


def read_markdown(text, relative_path, source):
    lines = text.splitlines(keepends=True)
    fields, start = _frontmatter(lines)
    return _build_sections(lines, lines, relative_path, source, fields, start, list(_headings(lines, start)))


def _build_sections(lines, safe_lines, relative_path, source, fields, start, layout):
    path = PurePosixPath(relative_path)
    headings = []
    for line, content, level in layout:
        safe = safe_lines[line]
        heading = _heading_name(safe, level) if content == line + 1 else safe.strip()
        headings.append((line, content, heading, level))
    title = fields.get("title") or fields.get("name") or (headings[0][2] if headings else "") or path.stem

    if path.name.casefold() == "skill.md":
        default_type = "Skill"
    elif "tools" in (part.casefold() for part in path.parts[:-1]):
        default_type = "Tool"
    else:
        default_type = "Markdown"

    metadata = {
        "title": title,
        "type": fields.get("type") or default_type,
        "description": fields.get("description", ""),
        "applies_when": fields.get("applies_when", ""),
        "domain": fields.get("domain") or (path.parts[0] if len(path.parts) > 1 else source),
    }
    if not headings or any(line.strip() for line in lines[start:headings[0][0]]):
        headings.insert(0, (start, start, title, 0))
    end_lines = [line for line, _, _, _ in headings[1:]] + [len(lines)]
    sections = [
        Section(
            line + 1,
            heading or title,
            "".join(safe_lines[line:end]).rstrip("\r\n"),
            "".join(safe_lines[content:end]),
            level,
        )
        for (line, content, heading, level), end in zip(headings, end_lines)
    ]
    return metadata, sections

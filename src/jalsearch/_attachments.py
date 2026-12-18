"""Markdown 참조의 접근 상태와 검색에 사용할 안전한 원문을 구합니다."""

from bisect import bisect_right
from html import unescape
from pathlib import PurePosixPath
import re
from string import punctuation
from urllib.parse import unquote

from ._markdown import _FENCE, _build_sections, _frontmatter, _headings, normalize


_ESCAPE = re.compile(r"\\([" + re.escape(punctuation) + r"])")
_BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
_LINE_TEXT = re.compile(r"[^\n\r\v\f\x1c-\x1e\x85\u2028\u2029]+")
_TICKS = re.compile(r"`+")
_QUOTES = re.compile(r"(?: {0,3}>[ \t]?)*")
_LIST = re.compile(r" {0,3}(?:[-+*]|\d{1,9}[.)])[ \t]+")
_DEFINITION = re.compile(r"(?: {0,3}>[ \t]?)* {0,3}\[((?:\\[^\r\n]|[^\[\]\\]){1,999})\]:[ \t]*")
_TITLE = r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\))"""
_INLINE_TITLE = re.compile(r"\s+" + _TITLE + r"\s*\)")
_NEXT_TITLE = re.compile(r"[ \t]*" + _TITLE + r"[ \t]*(?=\r?$|\r?\n)")
_WHITESPACE = re.compile(r"\s*")
_LINK_SUFFIX = re.compile(r"\]\s*[\[(]")
_BLOCK_END = re.compile(r" {0,3}(?:#{1,6}(?:[ \t]|$)|(?:[-*_][ \t]*){3,}$|=+[ \t]*$)")
_ANGLE = re.compile(r"<((?:\\.|[^<>\\\r\n])*)>")
_SCHEME = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*):")
_EMAIL = re.compile(r"[^<>\s@]+@[^<>\s@]+\.[^<>\s@]+")
_HTML_MEDIA = re.compile(r"<(a|img|image|picture|source|video|audio|iframe|embed|object|link|track|script)\b(?=[\s/>])", re.I)
_TAG_END = re.compile(r"""(?:[^"'<>]|"[^"]*"|'[^']*')*>""")
_SUFFIXES = {
    "image": "apng avif bmp gif heic heif ico jpeg jpg png svg tif tiff webp",
    "video": "avi m4v mkv mov mp4 mpeg mpg webm wmv",
    "audio": "aac aif aiff flac m4a mp3 oga ogg opus wav wma",
    "scene": "blend c4d dae fbx glb gltf hip hipnc ma max mb obj stl usd usda usdc usdz",
    "reference": "md markdown",
}
_KINDS = {f".{suffix}": kind for kind, suffixes in _SUFFIXES.items() for suffix in suffixes.split()}


def _decoded(text):
    return unescape(_ESCAPE.sub(r"\1", text))


def _redact(text):
    # 절 번호와 뒤에 오는 링크의 실제 줄 번호는 원문을 따릅니다.
    return _LINE_TEXT.sub(" ", text)


def _replace(text, edits):
    chunks = []
    previous = 0
    for start, end, replacement in edits:
        chunks.extend((text[previous:start], replacement))
        previous = end
    chunks.append(text[previous:])
    return "".join(chunks)


def _code_lines(lines, start):
    blocked = set()
    fence = None
    list_indent = 0
    previous_quote = 0
    paragraph = False
    for i in range(start, len(lines)):
        line = lines[i].rstrip("\r\n")
        prefix = _QUOTES.match(line)[0]
        quote = prefix.count(">")
        line = line[len(prefix):]
        if quote != previous_quote:
            list_indent = 0
            fence = None
            previous_quote = quote
            paragraph = False
        expanded = line.expandtabs(4)
        if list_indent:
            if expanded.startswith(" " * list_indent):
                line = expanded[list_indent:]
            elif line.strip():
                if fence:
                    fence = None
                list_indent = 0
        marker = _LIST.match(line.expandtabs(4))
        if marker and not fence:
            prefix_end = len(marker[0].rstrip())
            indent = marker.end() if marker.end() - prefix_end <= 4 else prefix_end + 1
            list_indent += indent
            line = line.expandtabs(4)[indent:]
            paragraph = False
        delimiter = _FENCE.fullmatch(line)
        if fence:
            blocked.add(i)
            if delimiter and delimiter[1].startswith(fence) and not delimiter[2].strip():
                fence = None
            paragraph = False
        elif delimiter and (delimiter[1][0] == "~" or "`" not in delimiter[2]):
            fence = delimiter[1]
            blocked.add(i)
            paragraph = False
        elif not paragraph and line.expandtabs(4).startswith("    "):
            blocked.add(i)
        else:
            paragraph = bool(line.strip() and not (_BLOCK_END.match(line) or _DEFINITION.match(line)))
    return blocked


def _blocks(lines, start, blocked, layout):
    boundaries = {position for line, content, _ in layout for position in (line, content)}
    first = start
    for i in range(start, len(lines)):
        skip = i in blocked or not _QUOTES.sub("", lines[i], count=1).strip()
        if skip or i in boundaries:
            if first < i:
                yield first, i
            first = i + skip
    if first < len(lines):
        yield first, len(lines)


def _inline_code(text):
    # 백틱 수가 같은 다음 묶음만 코드 끝이 될 수 있습니다.
    ends = {}
    previous = {}
    for match in reversed(list(_TICKS.finditer(text))):
        width = len(match[0])
        if width in previous:
            ends[match.start()] = previous[width] + width
        previous[width] = match.start()
    return ends


def _brackets(text, code):
    stack = []
    pairs = {}
    i = 0
    while i < len(text):
        escaped = _ESCAPE.match(text, i)
        if escaped:
            i = escaped.end()
        elif i in code:
            i = code[i]
        else:
            if text[i] == "[":
                stack.append(i)
            elif text[i] == "]" and stack:
                pairs[stack.pop()] = i
            i += 1
    return pairs


def _target(raw):
    raw = raw.strip()
    if raw.startswith("<"):
        angle = _ANGLE.match(raw)
        if angle and (not raw[angle.end():].strip() or re.fullmatch(r"\s+" + _TITLE, raw[angle.end():])):
            return angle[1]
        return None
    title = re.search(r"\s+" + _TITLE + r"$", raw)
    if title:
        raw = raw[:title.start()]
    if not _BREAK.search(raw) and "<" not in raw and ">" not in raw:
        return raw
    return None


def _definitions(text, definitions):
    if "]:" not in text:
        return text
    edits = []
    code = _inline_code(text)
    covered = code_end = 0
    for start in [0, *(match.end() for match in _BREAK.finditer(text))]:
        if start < covered:
            continue
        # 줄 중간에서 시작한 코드 안의 정의 예시는 그대로 둡니다.
        for token in _TICKS.finditer(text, covered, start):
            if token.start() >= code_end and not _escaped_at(text, token.start()):
                code_end = code.get(token.start(), code_end)
        covered = start
        match = _DEFINITION.match(text, start)
        if not match or match[1].startswith("^") or start < code_end:
            continue
        end_of_line = _BREAK.search(text, match.end())
        end = end_of_line.start() if end_of_line else len(text)
        raw = text[match.end():end]
        if not raw.strip() and end_of_line:
            following = _BREAK.search(text, end_of_line.end())
            end = following.start() if following else len(text)
            raw = text[end_of_line.end():end]
            end_of_line = following
        if end_of_line:
            title = _NEXT_TITLE.match(text, end_of_line.end())
            if title:
                raw += "\n" + title[0]
                end = title.end()
        definitions.setdefault(normalize(_decoded(match[1])), _target(raw))
        edits.append((start, end, _redact(text[start:end])))
        covered = end
    return _replace(text, edits)


def _escaped_at(text, i):
    end = i
    while i > 0 and text[i - 1] == "\\":
        i -= 1
    return (end - i) % 2


def _prepared_blocks(lines, start, blocked, layout, definitions):
    return [
        (first, end, _definitions("".join(lines[first:end]), definitions))
        for first, end in _blocks(lines, start, blocked, layout)
    ]


def _inline_target(text, start):
    first = _WHITESPACE.match(text, start + 1).end()
    angle = _ANGLE.match(text, first)
    if text[first:first + 1] == "<" and not angle:
        return len(text), None
    i = angle.end() if angle else first
    depth = 0
    while i < len(text):
        if text[i].isspace():
            title = _INLINE_TITLE.match(text, i) if depth == 0 else None
            if title:
                end = title.end()
                return end, _target(text[start + 1:end - 1])
            i = _WHITESPACE.match(text, i).end()
            if depth == 0 and text[i:i + 1] in {'"', "'"}:
                return len(text), None
            continue
        escaped = _ESCAPE.match(text, i)
        if escaped:
            i = escaped.end()
            continue
        if text[i] == ")":
            if depth == 0:
                return i + 1, _target(text[start + 1:i])
            depth -= 1
        elif text[i] == "(":
            depth += 1
        i += 1
    return len(text), None


def _bracket_link(text, start, opening, pairs, definitions, last_suffix):
    end_label = pairs.get(opening)
    if end_label is None:
        if opening > start or opening < last_suffix:
            return len(text), "", None, False
        return None
    end = end_label + 1
    label = text[opening + 1:end_label]
    if text[end:end + 1] == "(":
        end, target = _inline_target(text, end)
        return end, label, target, False
    if text[end:end + 1] == "[":
        ref_end = pairs.get(end)
        if ref_end is None:
            return len(text), label, None, True
        ref = text[end + 1:ref_end] or label
        end = ref_end + 1
        if text[end:end + 1] == "(":
            end, _ = _inline_target(text, end)
            return end, label, None, True
        return end, label, definitions.get(normalize(_decoded(ref))), True
    key = normalize(_decoded(label))
    if key in definitions or opening > start:
        return end, label, definitions.get(key), True
    return None


def _safe_inline(text, definitions, classify):
    if "[" not in text and "<" not in text:
        return text, []
    code = _inline_code(text)
    pairs = _brackets(text, code)
    last_suffix = max((match.start() for match in _LINK_SUFFIX.finditer(text)), default=-1)
    edits = []
    links = []
    i = 0
    while i < len(text):
        escaped = _ESCAPE.match(text, i)
        if escaped or i in code:
            i = escaped.end() if escaped else code[i]
            continue
        if text[i] == "<":
            html = _HTML_MEDIA.match(text, i)
            if html:
                closing = _TAG_END.match(text, html.end())
                end = closing.end() if closing else len(text)
                if html[1].lower() in {"a", "audio", "video", "object", "picture", "iframe", "script"}:
                    close = re.search(r"</" + html[1] + r"\s*>", text[end:], re.I)
                    end = end + close.end() if close else len(text)
                edits.append((i, end, _redact(text[i:end])))
                links.append((i, {"status": "unavailable"}))
                i = end
                continue
            autolink = _ANGLE.match(text, i)
            if autolink and (_SCHEME.match(_decoded(autolink[1])) or _EMAIL.fullmatch(autolink[1])):
                status = classify(autolink[1], "", False)["status"] if ":" in autolink[1] else "external"
                edits.append((i, autolink.end(), _redact(autolink[0])))
                links.append((i, {"status": status}))
                i = autolink.end()
                continue
        image = text.startswith("![", i)
        if image or text[i] == "[":
            opening = i + image
            parsed = _bracket_link(text, i, opening, pairs, definitions, last_suffix)
            if parsed:
                end, label, target, reference = parsed
                # 중첩 참조의 문구와 목적지를 독립적으로 분리할 수 없으면 함께 가립니다.
                if "[" in label or "<" in label:
                    target = None
                link = classify(target, " ".join(_decoded(label).split()), image)
                raw = text[i:end]
                if link["status"] != "available":
                    edits.append((i, end, _redact(raw)))
                elif reference:
                    close = pairs[opening] + 1
                    destination = target if any(char in target for char in "<>") else f"<{target}>"
                    breaks = "".join(_BREAK.findall(text[close:end]))
                    replacement = text[i:close] + f"({destination})"
                    if breaks:
                        replacement += breaks + " "
                    edits.append((i, end, replacement))
                links.append((i, link))
                i = end
                continue
        i += 1
    return _replace(text, edits), links


def _classify(target, label, image, source, relative, cache):
    if target is None:
        return {"status": "unavailable"}
    decoded = _decoded(target)
    scheme = _SCHEME.match(decoded)
    if scheme:
        status = "external" if scheme[1].lower() in {"http", "https", "mailto", "ftp"} else "unavailable"
        return {"status": status}
    if decoded.startswith(("/", "\\")) or any(ord(char) < 32 or ord(char) == 127 for char in decoded):
        return {"status": "unavailable"}
    raw_path = re.split(r"[?#]", decoded, maxsplit=1)[0]
    if not raw_path and decoded[:1] not in {"#", "?"}:
        return {"status": "unavailable"}
    try:
        if raw_path not in cache:
            path = source.attachment_relative(relative, unquote(raw_path, errors="strict")) if raw_path else relative
            with source.open_attachment(path) as (_, fingerprint):
                pass
            cache[raw_path] = path, fingerprint
        path, fingerprint = cache[raw_path]
    except (OSError, ValueError):
        return {"status": "unavailable"}
    kind = _KINDS.get(PurePosixPath(path).suffix.casefold(), "image" if image else "file")
    return {"status": "available", "kind": kind, "label": label, "relative_path": path, "fingerprint": fingerprint}


def inspect_markdown(text, relative, source):
    """안전한 메타데이터, 절, 절 시작 줄별 원문 순서의 참조를 반환합니다."""
    lines = text.splitlines(keepends=True)
    _, start = _frontmatter(lines)
    blocked = _code_lines(lines, start)
    layout = list(_headings(lines, start, blocked))
    definitions = {}
    blocks = _prepared_blocks(lines, start, blocked, layout, definitions)

    cache = {}
    found = []

    def classify(target, label, image):
        return _classify(target, label, image, source, relative, cache)

    def inspect(value, line, count, scoped_definitions):
        safe, links = _safe_inline(value, scoped_definitions, classify)
        starts = [0, *(match.end() for match in _BREAK.finditer(value))]
        for offset, link in links:
            actual = line + min(bisect_right(starts, offset), count) - 1
            found.append((actual, link))
        return safe

    def inspect_field(value, line, count):
        field_lines = value.splitlines(keepends=True)
        local = {}
        field_blocks = _prepared_blocks(field_lines, 0, _code_lines(field_lines, 0), (), local)
        # 메타데이터에 적힌 정의는 문서 본문의 참조에 영향을 주지 않습니다.
        scoped = {**definitions, **dict.fromkeys(local)} if local else definitions
        for first, end, block in field_blocks:
            actual = line + min(first, count - 1)
            limit = min(end - first, line + count - actual)
            field_lines[first:end] = inspect(block, actual, limit, scoped).splitlines(keepends=True)
        return "".join(field_lines)

    fields, _ = _frontmatter(lines, inspect_field)
    safe_lines = lines.copy()
    for first, end, block in blocks:
        safe = inspect(block, first + 1, end - first, definitions)
        safe_lines[first:end] = safe.splitlines(keepends=True)
    metadata, sections = _build_sections(lines, safe_lines, relative, source.name, fields, start, layout)
    starts = [section.line for section in sections]
    links = {line: [] for line in starts}
    for line, link in found:
        section = starts[max(0, bisect_right(starts, line) - 1)]
        if link["status"] == "available":
            link["line"] = line
        links[section].append(link)
    return metadata, sections, links

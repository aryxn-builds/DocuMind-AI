"""Repair recognizable Markdown layout and validate model-proposed evidence labels."""

import re
from collections.abc import Collection

PROTECTED = re.compile(
    r"(?ms)(^```[^\n]*\n.*?(?:^```[^\n]*$|\Z)|^~~~[^\n]*\n.*?(?:^~~~[^\n]*$|\Z)"
    r"|(`+)[^\n]*?\2|\$\$.*?\$\$|(?<!\$)\$[^\n$]+\$)"
)
SOURCE = re.compile(r"(?<![\\\[])\[Source(?:\s*:\s*|\s+)(\d+)\](?![\[\](])", re.IGNORECASE)
SOURCE_LIKE = re.compile(r"\[{1,2}\s*sources?\b[^\n\]]*\]?", re.IGNORECASE)
FOREIGN_CITATION = re.compile(r"\u3010[^\u3011\n]{1,100}\u2020[^\u3011\n]{1,100}\u3011")
HTML_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
SEPARATOR = re.compile(r":?-{3,}:?")
ROW_BOUNDARY = re.compile(r"(?<=\|)\s+(?=\|)")
MARKDOWN_SEPARATOR = re.compile(r"\\?\|")


def _cells(line: str) -> list[str]:
    return re.split(r"(?<!\\)\|", line.strip().strip("|"))


def _separator(line: str) -> bool:
    cells = _cells(line)
    return len(cells) >= 2 and all(SEPARATOR.fullmatch(cell.strip()) for cell in cells)


def _table_rows(line: str) -> list[str] | None:
    """Recognize model-escaped or flattened tables only when rows are rectangular."""
    stripped = line.strip()
    if not re.match(r"^\\?\|", stripped):
        return None
    candidate = MARKDOWN_SEPARATOR.sub("|", stripped) if stripped.startswith(r"\|") else stripped
    rows = ROW_BOUNDARY.split(candidate)
    if len(rows) < 2 or not _separator(rows[1]):
        return None
    width = len(_cells(rows[1]))
    if not all(len(_cells(row)) == width for row in rows):
        return None
    return rows


def _repair_text(text: str) -> str:
    lines = text.split("\n")
    output = []
    for index, line in enumerate(lines):
        flattened = _table_rows(line)
        if flattened:
            output.extend(HTML_BREAK.sub(" ", row) for row in flattened)
            continue
        # Only unescape a vertical bar in a run of escaped table rows with a
        # matching separator. Proper GFM escaped cell contents are untouched.
        if line.lstrip().startswith(r"\|"):
            tail = index
            while tail and lines[tail - 1].lstrip().startswith(r"\|"):
                tail -= 1
            header_rule = tail + 1
            if header_rule < len(lines):
                rule = lines[header_rule]
                if rule.lstrip().startswith(r"\|") and _separator(rule.replace(r"\|", "|")):
                    line = line.replace(r"\|", "|")
        is_table_row = line.lstrip().startswith("|") and line.rstrip().endswith("|")
        output.append(HTML_BREAK.sub(" " if is_table_row else "\n\n", line))
    return "\n".join(output)


def _segments(text: str):
    start = 0
    for match in PROTECTED.finditer(text):
        yield False, text[start:match.start()]
        yield True, match.group()
        start = match.end()
    yield False, text[start:]


def markdown_complete(text: str) -> bool:
    fence = ""
    for line in text.splitlines():
        if fence:
            if re.fullmatch(r" {0,3}" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}\s*", line):
                fence = ""
        else:
            opening = re.match(r" {0,3}(`{3,}|~{3,})", line)
            if opening:
                fence = opening[1]
    if fence:
        return False
    return not any(re.search(r"</?[A-Za-z][\w-]*(?:\s+[^<>]*)?\s*/?>", HTML_BREAK.sub("", part))
                   for protected, part in _segments(text) if not protected)


def format_answer(text: str, verified_labels: Collection[str]) -> tuple[str, list[str]]:
    """Return cleaned text and the surviving labels in their displayed order.

    An unknown label invalidates the proposed answer. The caller can display a
    verified excerpt instead of retaining factual prose with a broken reference.
    """
    parts = []
    labels = []
    for protected, segment in _segments(text):
        if not protected:
            if FOREIGN_CITATION.search(segment) or SOURCE_LIKE.search(SOURCE.sub("", segment)):
                return "", []
            segment = _repair_text(segment)
            for match in SOURCE.finditer(segment):
                label = match.group(1)
                if label not in verified_labels:
                    return "", []
                if label not in labels:
                    labels.append(label)
        parts.append(segment)
    if not labels:
        return "", []
    positions = {label: index for index, label in enumerate(labels, start=1)}
    cleaned = "".join(
        segment if protected else SOURCE.sub(lambda match: f"[Source: {positions[match.group(1)]}]", segment)
        for protected, segment in _segments("".join(parts))
    )
    return cleaned.strip(), labels


def citation_failure(text: str) -> str:
    for protected, segment in _segments(text):
        if not protected and (SOURCE_LIKE.search(segment) or FOREIGN_CITATION.search(segment)):
            return "invalid_citation"
    return "missing_citation"

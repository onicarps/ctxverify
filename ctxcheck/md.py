"""Markdown parsing for context manifests.

A context manifest is prose written by people: an entry file, a routing table, and
per-stage CONTEXT.md files that declare what they load. This module turns those
files into references (paths, sections, tables) without imposing a grammar on them.
"""

from __future__ import annotations

import re

FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
TABLE_ROW_RE = re.compile(r"^\s*\|(.*)\|\s*$")
LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(\s*([^)\s]+?)(?:\s+\"[^\"]*\")?\s*\)")
IMPORT_RE = re.compile(r"^\s{0,3}@(?:import\s+)?([^\s`]+)\s*$")
QUOTED_SECTION_IN_RE = re.compile(r"[\"\u201c]([^\"\u201d]{2,120})[\"\u201d]\s+in\s+`([^`]+)`")
SIGN_SECTION_RE = re.compile(r"`([^`]+)`\s*\u00a7\s*[\"\u201c]([^\"\u201d]{2,120})[\"\u201d]")
OUTPUT_LINE_RE = re.compile(r"(?im)^\s*(?:\*\*)?(?:output|outputs|produces|writes)(?:\*\*)?\s*[:\-]\s*(.+?)\s*$")

EMOJI_RANGES = (
    (0x1F300, 0x1FAFF),
    (0x1F000, 0x1F2FF),
    (0x2600, 0x27BF),
    (0x2B00, 0x2BFF),
    (0xFE0F, 0xFE0F),
    (0x200D, 0x200D),
)


def is_emoji(ch: str) -> bool:
    code = ord(ch)
    for lo, hi in EMOJI_RANGES:
        if lo <= code <= hi:
            return True
    return False


def normalize(text: str) -> str:
    """Reduce a heading or a section reference to comparable words.

    Case, punctuation, emoji and spacing stop mattering, so a reference survives
    reflowing but not renaming. "Pattern 3: One-Way Cross-References" and
    "pattern 3 one way references" do not match, which is the point.
    """
    out = []
    for ch in text.lower():
        if is_emoji(ch):
            out.append(" ")
        elif ch.isalnum() or ch.isspace():
            out.append(ch)
        else:
            out.append(" ")
    return " ".join("".join(out).split())


def slugify(text: str) -> str:
    """GitHub-style anchor for a heading."""
    return "-".join(normalize(text).split())


def code_spans(line: str):
    """Every `backticked` span on a line, in order."""
    spans = []
    i, n = 0, len(line)
    while i < n:
        if line[i] != "`":
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        ticks = line[i:j]
        end = line.find(ticks, j)
        if end == -1:
            break
        spans.append(line[j:end])
        i = end + len(ticks)
    return spans


def is_separator_row(line: str) -> bool:
    stripped = line.strip()
    if not stripped.startswith("|") or "-" not in stripped:
        return False
    return all(ch in "|-: \t" for ch in stripped)


def split_row(line: str):
    m = TABLE_ROW_RE.match(line)
    if not m:
        return None
    body = m.group(1)
    cells = [c.strip() for c in body.split("|")]
    return cells


class Heading:
    __slots__ = ("level", "text", "line")

    def __init__(self, level: int, text: str, line: int):
        self.level = level
        self.text = text
        self.line = line

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "Heading(%d, %r, %d)" % (self.level, self.text, self.line)


class Table:
    def __init__(self, start_line: int, headers, rows, heading=""):
        self.start_line = start_line
        self.headers = headers
        self.rows = rows  # list of (line_number, cells)
        self.heading = heading

    def column(self, names):
        """Index of the first column matching, in the caller's priority order."""
        index = {normalize(header): i for i, header in enumerate(self.headers)}
        for name in names:
            key = normalize(name)
            if key in index:
                return index[key]
        return None


class Document:
    """One markdown file, parsed into the references a manifest check needs."""

    def __init__(self, path: str, text: str):
        self.path = path
        self.text = text
        self.lines = text.splitlines()
        self.frontmatter = {}
        self.headings = []
        self.sections = []  # (Heading, start_line, end_line)
        self.tables = []
        self.code_spans = []  # (content, line)
        self.links = []  # (text, target, line)
        self.imports = []  # (target, line)
        self._parse()

    # -- parsing ---------------------------------------------------------
    def _parse(self):
        start = 0
        if self.lines and self.lines[0].strip() == "---":
            for i in range(1, len(self.lines)):
                if self.lines[i].strip() in ("---", "..."):
                    self.frontmatter = parse_frontmatter(self.lines[1:i])
                    start = i + 1
                    break

        in_fence = False
        fence_char = ""
        for idx in range(start, len(self.lines)):
            line = self.lines[idx]
            lineno = idx + 1
            fm = FENCE_RE.match(line)
            if fm:
                char = fm.group(1)[0]
                if not in_fence:
                    in_fence, fence_char = True, char
                elif char == fence_char:
                    in_fence = False
                continue
            if in_fence:
                continue
            hm = HEADING_RE.match(line)
            if hm:
                self.headings.append(Heading(len(hm.group(1)), hm.group(2).strip(), lineno))
            for span in code_spans(line):
                self.code_spans.append((span, lineno))
            for lm in LINK_RE.finditer(line):
                self.links.append((lm.group(1), lm.group(2), lineno))
            im = IMPORT_RE.match(line)
            if im:
                self.imports.append((im.group(1), lineno))

        self._build_sections()
        self._build_tables(start)

    def _build_sections(self):
        for i, heading in enumerate(self.headings):
            end = len(self.lines)
            for nxt in self.headings[i + 1:]:
                if nxt.level <= heading.level:
                    end = nxt.line - 1
                    break
            self.sections.append((heading, heading.line, end))

    def _build_tables(self, start: int):
        in_fence = False
        fence_char = ""
        block = []
        for idx in range(start, len(self.lines)):
            line = self.lines[idx]
            lineno = idx + 1
            fm = FENCE_RE.match(line)
            if fm:
                char = fm.group(1)[0]
                if not in_fence:
                    in_fence, fence_char = True, char
                elif char == fence_char:
                    in_fence = False
                block = []
                continue
            if in_fence:
                continue
            if TABLE_ROW_RE.match(line):
                block.append((lineno, line))
                continue
            if block:
                self._flush_table(block)
                block = []
        if block:
            self._flush_table(block)

    def _flush_table(self, block):
        if len(block) < 2:
            return
        headers = split_row(block[0][1]) or []
        heading = ""
        for candidate in self.headings:
            if candidate.line < block[0][0]:
                heading = candidate.text
        body = block[1:]
        if body and is_separator_row(body[0][1]):
            body = body[1:]
        rows = []
        for lineno, line in block[1:]:
            if is_separator_row(line):
                continue
            cells = split_row(line)
            if cells:
                rows.append((lineno, cells))
        self.tables.append(Table(block[0][0], headers, rows, heading))

    # -- queries ---------------------------------------------------------
    def heading_titles(self):
        return [h.text for h in self.headings]

    def normalized_headings(self):
        return {normalize(h.text): h for h in self.headings}

    def slugs(self):
        return {slugify(h.text): h for h in self.headings}

    def words(self) -> int:
        return len(re.findall(r"\S+", self.text))

    def find_heading(self, name: str):
        """Match a section reference to a heading, tolerating punctuation only."""
        want = normalize(name)
        if not want:
            return None
        exact = self.normalized_headings()
        if want in exact:
            return exact[want]
        slug = slugify(name)
        by_slug = self.slugs()
        if slug in by_slug:
            return by_slug[slug]
        # A partial title still finds its heading: "Pattern 2: Stage Handoffs"
        # against "Pattern 2: Stage Handoffs via Output Folders". A rename is not
        # a substring, so this does not excuse one.
        if len(want) >= 8:
            for heading in self.headings:
                other = normalize(heading.text)
                if want in other or (len(other) >= 8 and other in want):
                    return heading
        return None

    def inputs_pairs(self):
        """(path, section, line) from Inputs tables, not from every table.

        A table counts as an Inputs table when it sits under an Inputs-style
        heading, or when it uses the convention's own column names. Without that,
        any table with a "Source" or "File" column would be read as a manifest.
        """
        pairs = []
        for table in self.tables:
            if not is_inputs_table(table):
                continue
            path_col = table.column(("file/location", "file", "files", "location", "path", "source file", "input", "inputs", "source"))
            sec_col = table.column(("section/scope", "section", "sections", "scope", "parts", "anchor", "load"))
            if path_col is None and sec_col is None:
                continue
            for lineno, cells in table.rows:
                if path_col is not None and path_col < len(cells):
                    path_cell = cells[path_col]
                else:
                    path_cell = ""
                sec_cell = cells[sec_col] if (sec_col is not None and sec_col < len(cells)) else ""
                paths = [s for s in code_spans(path_cell)] or ([path_cell.strip()] if path_cell.strip() else [])
                for path in paths:
                    for section in quoted_names(sec_cell):
                        pairs.append((path, section, lineno))
                    if not quoted_names(sec_cell):
                        pairs.append((path, None, lineno))
        return pairs

    def declared_outputs(self):
        """Paths this file says it produces."""
        outs = []
        fm = self.frontmatter
        for key in ("produces", "output", "outputs", "writes"):
            for item in as_list(fm.get(key)):
                outs.append(item)
        for match in OUTPUT_LINE_RE.finditer(self.text):
            value = match.group(1).strip()
            spans = code_spans(value)
            outs.extend(spans if spans else [value])
        for table in self.tables:
            loc_col = table.column(("location", "output", "path", "file/location", "file"))
            art_col = table.column(("artifact", "artefact", "output", "outputs"))
            if loc_col is None:
                continue
            if art_col is None and normalize(table.headers[loc_col] if loc_col < len(table.headers) else "") not in ("location", "output", "path"):
                continue
            for lineno, cells in table.rows:
                if loc_col >= len(cells):
                    continue
                for span in code_spans(cells[loc_col]) or [cells[loc_col].strip()]:
                    if span:
                        outs.append(span)
        return outs


INPUTS_HEADINGS = {
    "inputs", "input", "context inputs", "sources", "source", "what to load",
    "loads", "required inputs", "inputs and scope", "context to load",
    "what this stage loads", "inputs this stage loads",
}

CONVENTION_HEADERS = {"file/location", "section/scope"}


def is_inputs_table(table: "Table") -> bool:
    if normalize(table.heading) in INPUTS_HEADINGS:
        return True
    headers = {normalize(h) for h in table.headers}
    return bool(headers & CONVENTION_HEADERS) and bool(headers & {"section/scope", "file/location", "scope", "section"})


def quoted_names(cell: str):
    """Section names quoted in a table cell: "Audience" and "Content Mission"."""
    names = re.findall(r"[\"\u201c]([^\"\u201d]{2,120})[\"\u201d]", cell)
    if names:
        return [n.strip() for n in names if n.strip()]
    return []


def parse_frontmatter(lines):
    """A small YAML subset: scalars, inline lists and block lists."""
    data = {}
    key = None
    for raw in lines:
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.lstrip().startswith("- ") and key:
            data.setdefault(key, [])
            if isinstance(data[key], list):
                data[key].append(line.lstrip()[2:].strip().strip("'\""))
            continue
        if ":" in line and not line.startswith(" "):
            key, _, value = line.partition(":")
            key = key.strip()
            value = value.strip()
            if value.startswith("[") and value.endswith("]"):
                data[key] = [v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()]
            elif value:
                data[key] = value.strip("'\"")
            else:
                data[key] = []
    return data


def as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    text = str(value).strip()
    if not text:
        return []
    if "," in text:
        return [part.strip() for part in text.split(",") if part.strip()]
    return [text]

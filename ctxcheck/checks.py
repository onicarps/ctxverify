"""The checks: paths, sections, budgets, stage discipline, and manifest output."""

from __future__ import annotations

import difflib
import hashlib
import os
import re

from . import md
from .config import ignored, severity_for
from .model import Finding, Result

PATH_EXT = {
    ".md", ".markdown", ".txt", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".sh", ".bash", ".zsh", ".csv", ".tsv",
    ".xml", ".html", ".css", ".sql", ".env", ".pdf", ".png", ".jpg", ".svg", ".mp4",
}

URL_PREFIXES = ("http://", "https://", "mailto:", "tel:", "data:", "ftp://", "www.", "//")

BUDGET_RE = re.compile(
    r"(?i)(?:token\s+budget|context\s+budget|budget)\s*[:\-\u2014]?\s*(?:~|about\s+|approx\.?\s+)?([0-9][0-9,\.]*)\s*(k\b)?"
)
BUDGET_RE_ALT = re.compile(
    r"(?i)([0-9][0-9,\.]*)\s*(k\b)?\s*tokens?\s*(?:budget|max(?:imum)?|limit|cap|ceiling)"
)
CHECK_DECL_RE = re.compile(r"(?im)^\s*(?:\*\*)?(?:check|verdict)(?:\*\*)?\s*[:\-]\s*(\S.*?)\s*$")
VERDICT_RE = re.compile(
    r"(?im)^\s*(?:\*\*)?(?:verdict|status|result|outcome)(?:\*\*)?\s*[:\-]\s*\**\s*(pass(?:ed)?|ok|success|green|fail(?:ed)?|error|red)\b"
)
VERDICT_BARE_RE = re.compile(r"(?m)^\s*(?:\*\*)?(PASS|FAIL)(?:\*\*)?\s*$")

OUTPUT_DIR_NAMES = ("output", "outputs", "out", "artifacts", "artefacts")


def looks_like_path(text: str) -> bool:
    s = (text or "").strip()
    if not s or len(s) > 200:
        return False
    if s.startswith("~"):
        return False
    low = s.lower()
    for prefix in URL_PREFIXES:
        if low.startswith(prefix):
            return False
    if any(ch in s for ch in "<>{}*$|\\\"'`"):
        return False
    if "[" in s and "]" in s:  # template slot: output/[topic-slug]-brief.md
        return False
    if re.search(r"\{\{|\$\{|\$\w+", s):
        return False
    if re.search(r"(^|/)path/to(/|$)", s, re.I) or re.search(r"(^|/)0[nN][-/]", s):
        return False  # template placeholder, not a real path
    if " " in s:
        return False
    raw = s.split("#")[0]
    trailing_slash = raw.endswith("/")
    base = raw.rstrip("/")
    if not base or base in (".", ".."):
        return False
    ext = os.path.splitext(base)[1].lower()
    if ext in PATH_EXT:
        return True
    if trailing_slash:
        return True
    if base.startswith("./") or base.startswith("../") or base.startswith("/"):
        return True
    if "/" in base:
        segments = [seg for seg in base.split("/") if seg]
        for seg in segments:
            if "." in seg or "_" in seg or "-" in seg:
                return True
        if len(segments) >= 2 and segments[0].lower() in ("stages", "shared", "skills", "references", "brand-vault", "_core", "docs"):
            return True
    return False


def resolve(root: str, doc_rel: str, target: str):
    """Resolve a declared path from the document that declares it.

    Returns (relpath or None, how) where how is self, root, ancestor, or missing.
    A path is resolved the way the tool's own reader would resolve it: relative to
    the declaring file first, then the root, then any folder above.
    """
    raw = (target or "").split("#")[0]
    if not raw.strip():
        return None, "anchor"
    root_absolute = raw.startswith("/")
    clean = raw.lstrip("/") if root_absolute else raw
    clean = clean.rstrip("/")
    if not clean:
        return None, "missing"
    doc_dir = os.path.dirname(doc_rel)
    candidates = []
    if root_absolute:
        candidates.append((clean, "root"))
    else:
        candidates.append((os.path.normpath(os.path.join(doc_dir, clean)), "self"))
        candidates.append((os.path.normpath(clean), "root"))
        parent = doc_dir
        while parent not in ("", ".", "/"):
            parent = os.path.dirname(parent)
            candidates.append((os.path.normpath(os.path.join(parent, clean)), "ancestor"))
    for cand, how in candidates:
        if cand.startswith(".."):
            continue
        full = os.path.join(root, cand.replace("/", os.sep))
        if os.path.isfile(full) or os.path.isdir(full):
            return cand.replace(os.sep, "/"), how
    return None, "missing"


def is_output_location(target: str) -> bool:
    parts = [p for p in (target or "").split("#")[0].split("/") if p]
    for part in parts[:-1]:
        if part.lower() in OUTPUT_DIR_NAMES:
            return True
    if parts and parts[-1].lower() in OUTPUT_DIR_NAMES:
        return True
    return False


class Context:
    def __init__(self, root: str, config: dict):
        self.root = root
        self.config = config
        self.result = Result(root)
        self.docs = {}
        self.markdown_files = 0
        self.other_files = 0

    def sev(self, code: str) -> str:
        return severity_for(self.config, code)

    def collect(self):
        patterns = self.config.get("ignore", [])
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".git"))
            for name in sorted(filenames):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, self.root).replace(os.sep, "/")
                if ignored(rel, patterns):
                    continue
                if not name.lower().endswith((".md", ".markdown")):
                    self.other_files += 1
                    continue
                try:
                    with open(full, "r", encoding="utf-8", errors="replace") as handle:
                        text = handle.read()
                except OSError:
                    continue
                self.docs[rel] = md.Document(rel, text)
                self.markdown_files += 1
        return self.docs


# -- check 1: paths ------------------------------------------------------
def is_template(rel: str) -> bool:
    """Templates contain placeholder paths by definition, so they are not checked."""
    low = rel.lower()
    base = os.path.basename(low)
    if "/templates/" in "/" + low:
        return True
    if base.endswith(("template.md", "-template.md", "_template.md")):
        return True
    return False


MANIFEST_NAMES = ("claude.md", "context.md", "agents.md", "gemini.md")


def is_manifest_file(rel: str, doc: md.Document) -> bool:
    """A file an agent reads to decide what to load.

    Backticked paths in prose are only treated as declared references here. In a
    spec, a blog post or a skill definition a backticked path is usually a mention,
    and flagging those turns the tool into a prose linter nobody keeps running.
    """
    base = os.path.basename(rel).lower()
    if base in MANIFEST_NAMES:
        return True
    return is_stage(rel, doc)
def references(doc: md.Document):
    """Every path a document refers to: code spans, links, imports, frontmatter."""
    refs = []
    seen = set()

    def push(target, line, kind):
        target = (target or "").strip()
        if not looks_like_path(target):
            return
        key = (target, line)
        if key in seen:
            return
        seen.add(key)
        refs.append((target, line, kind))

    for path, _section, line in doc.inputs_pairs():
        push(path, line, "inputs table")
    for span, line in doc.code_spans:
        push(span, line, "code")
    for _text, target, line in doc.links:
        target = (target or "").strip()
        if not target or target.startswith("#"):
            continue
        low = target.lower()
        if any(low.startswith(prefix) for prefix in URL_PREFIXES):
            continue
        key = (target, line)
        if key in seen:
            continue
        seen.add(key)
        refs.append((target, line, "link"))
    for target, line in doc.imports:
        push(target, line, "import")
    for key in ("consumes", "inputs", "imports", "produces", "output", "outputs"):
        for item in md.as_list(doc.frontmatter.get(key)):
            push(item, 1, "frontmatter")
    return refs


def check_paths(ctx: Context):
    skipped = 0
    for rel, doc in sorted(ctx.docs.items()):
        if is_template(rel):
            skipped += 1
            continue
        manifest = is_manifest_file(rel, doc)
        for target, line, kind in references(doc):
            if kind == "code" and not manifest:
                continue
            resolved, how = resolve(ctx.root, rel, target)
            if resolved is not None:
                if how == "root":
                    absolute = target.startswith("/")
                    code = "path.root-absolute" if absolute else "path.root-relative"
                    ctx.result.add(Finding(
                        code,
                        ctx.sev(code),
                        "`%s` only resolves from the repository root, so it breaks when the folder is used from anywhere else" % target,
                        rel, line,
                        detail="kind: %s; resolved as %s" % (kind, resolved),
                        subject=target,
                    ))
                elif how == "ancestor":
                    ctx.result.add(Finding(
                        "path.relative-to-ancestor",
                        ctx.sev("path.relative-to-ancestor"),
                        "`%s` resolves only from a folder above this file" % target,
                        rel, line,
                        detail="resolved as %s" % resolved,
                        subject=target,
                    ))
                continue
            if is_output_location(target):
                ctx.result.add(Finding(
                    "stage.output-missing",
                    ctx.sev("stage.output-missing"),
                    "`%s` is an output location that does not exist yet" % target,
                    rel, line,
                    detail="output locations are usually created at run time",
                    subject=target,
                ))
                continue
            code = "path.prose-missing" if kind == "code" else "path.missing"
            ctx.result.add(Finding(
                code,
                ctx.sev(code),
                "`%s` does not exist from here, from the root, or from any folder above" % target,
                rel, line,
                detail="kind: %s" % kind,
                subject=target,
            ))
    ctx.result.coverage["templates_skipped"] = skipped


# -- check 2: sections ---------------------------------------------------
def section_references(doc: md.Document):
    """(path, section, line, form) for every section a document says it loads."""
    refs = []
    for path, section, line in doc.inputs_pairs():
        if section:
            refs.append((path, section, line, "inputs table"))
    for _text, target, line in doc.links:
        if "#" in target and not target.startswith("#"):
            path, _, anchor = target.partition("#")
            if path and anchor:
                refs.append((path, anchor, line, "link anchor"))
    for number, line in enumerate(doc.lines, 1):
        for match in md.QUOTED_SECTION_IN_RE.finditer(line):
            refs.append((match.group(2), match.group(1), number, "prose"))
        for match in md.SIGN_SECTION_RE.finditer(line):
            refs.append((match.group(1), match.group(2), number, "prose"))
    return refs


def nearest_heading(doc: md.Document, name: str):
    titles = doc.heading_titles()
    if not titles:
        return None
    wanted = md.normalize(name)
    lookup = {md.normalize(t): t for t in titles}
    matches = difflib.get_close_matches(wanted, list(lookup), n=1, cutoff=0.55)
    if matches:
        return lookup[matches[0]]
    return None


def check_sections(ctx: Context):
    for rel, doc in sorted(ctx.docs.items()):
        for target, section, line, form in section_references(doc):
            resolved, _how = resolve(ctx.root, rel, target)
            if not resolved:
                continue  # the path check already reports it
            target_doc = ctx.docs.get(resolved)
            if target_doc is None:
                continue  # a section reference into a non-markdown file
            if target_doc.find_heading(section):
                continue
            near = nearest_heading(target_doc, section)
            detail = "form: %s" % form
            if near:
                detail += '; nearest heading in %s: "%s"' % (resolved, near)
            ctx.result.add(Finding(
                "section.missing",
                ctx.sev("section.missing"),
                'section "%s" is not a heading in %s' % (section, resolved),
                rel, line,
                detail=detail,
                subject="%s#%s" % (resolved, md.normalize(section)),
            ))


# -- check 3: budgets ----------------------------------------------------
def find_budget(doc: md.Document):
    for key in ("budget", "token_budget", "context_budget"):
        value = doc.frontmatter.get(key)
        if value is None:
            continue
        number = parse_number(str(value))
        if number:
            return number
    for regex in (BUDGET_RE, BUDGET_RE_ALT):
        match = regex.search(doc.text)
        if match:
            number = parse_number(match.group(1), match.group(2))
            if number:
                return number
    return None


def parse_number(text: str, suffix=None):
    cleaned = (text or "").replace(",", "").strip()
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if suffix and suffix.lower().startswith("k"):
        value *= 1000
    if value <= 0:
        return None
    return int(value)


def declared_load(ctx: Context, rel: str, doc: md.Document):
    """Words and files a document declares it will load."""
    words = 0
    counted = 0
    seen = set()
    for path, _section, _line in doc.inputs_pairs():
        resolved, _how = resolve(ctx.root, rel, path)
        if not resolved or resolved in seen:
            continue
        seen.add(resolved)
        target_doc = ctx.docs.get(resolved)
        if target_doc is not None:
            words += target_doc.words()
            counted += 1
            continue
        full = os.path.join(ctx.root, resolved.replace("/", os.sep))
        if os.path.isfile(full):
            try:
                words += max(1, os.path.getsize(full) // 6)
                counted += 1
            except OSError:
                pass
    return words, counted


def check_budget(ctx: Context):
    default_budget = ctx.config.get("budget_tokens")
    rate = float(ctx.config.get("tokens_per_word", 1.3) or 1.3)
    for rel, doc in sorted(ctx.docs.items()):
        budget = find_budget(doc) or default_budget
        if not budget:
            continue
        words, counted = declared_load(ctx, rel, doc)
        if not counted:
            ctx.result.add(Finding(
                "budget.unmeasured",
                ctx.sev("budget.unmeasured"),
                "declares a %s token budget but no declared input could be measured" % format_int(budget),
                rel, None,
                detail="add an Inputs table with resolvable paths to measure this stage",
                subject=str(budget),
            ))
            continue
        tokens = int(round(words * rate))
        if tokens <= budget:
            continue
        over = (tokens - budget) / float(budget) * 100.0
        ctx.result.add(Finding(
            "budget.over",
            ctx.sev("budget.over"),
            "declares a %s token budget but its declared inputs measure about %s (+%d%%)"
            % (format_int(budget), format_int(tokens), round(over)),
            rel, None,
            detail="%d input files, %d words, %.1f tokens per word" % (counted, words, rate),
            subject=str(budget),
        ))


# -- check 4: stage discipline ------------------------------------------
def is_stage(rel: str, doc: md.Document) -> bool:
    """A file that presents itself as a stage, rather than a router or a note.

    The conventions put stage context in stages/*/CONTEXT.md. A file elsewhere is
    treated as a stage only when it declares both what it loads and what it
    produces (or a budget), so a routing table is not mistaken for a stage.
    """
    base = os.path.basename(rel).lower()
    lower = rel.lower()
    in_stages = "/stages/" in "/" + lower
    if base == "stage.md" or base.startswith("stage-") or base.startswith("stage_"):
        return True
    if base == "context.md" and in_stages:
        return True
    if doc.inputs_pairs() and (doc.declared_outputs() or find_budget(doc)):
        return True
    return False


def declared_check_path(doc: md.Document):
    match = CHECK_DECL_RE.search(doc.text)
    if not match:
        return None
    candidate = match.group(1).strip().strip("`")
    if not looks_like_path(candidate):
        return None
    return candidate


def has_verdict(text: str) -> bool:
    return bool(VERDICT_RE.search(text) or VERDICT_BARE_RE.search(text))


def check_stages(ctx: Context):
    for rel, doc in sorted(ctx.docs.items()):
        if is_template(rel) or not is_stage(rel, doc):
            continue
        outputs = doc.declared_outputs()
        usable = [o for o in outputs if looks_like_path(o)]
        if not usable:
            ctx.result.add(Finding(
                "stage.no-output",
                ctx.sev("stage.no-output"),
                "stage declares no output location",
                rel, None,
                detail="add an Outputs table with a Location column, or produces: in frontmatter",
                subject="no-output",
            ))
            continue
        for output in usable:
            if is_output_location(output):
                continue
            resolved, _how = resolve(ctx.root, rel, output)
            if resolved is None:
                ctx.result.add(Finding(
                    "stage.output-missing",
                    ctx.sev("stage.output-missing"),
                    "declared output `%s` does not exist yet" % output,
                    rel, None,
                    detail="fine before the first run; an error if this stage has already run",
                    subject=output,
                ))
        check_path = declared_check_path(doc)
        if not check_path:
            continue
        resolved, _how = resolve(ctx.root, rel, check_path)
        if resolved is None:
            ctx.result.add(Finding(
                "stage.check-missing",
                ctx.sev("stage.check-missing"),
                "declared check file `%s` does not exist yet" % check_path,
                rel, None,
                subject=check_path,
            ))
            continue
        full = os.path.join(ctx.root, resolved.replace("/", os.sep))
        try:
            with open(full, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            continue
        if not has_verdict(text):
            ctx.result.add(Finding(
                "stage.no-verdict",
                ctx.sev("stage.no-verdict"),
                "check file `%s` carries no parseable verdict line" % check_path,
                rel, None,
                detail='expected a line like "VERDICT: PASS" or "Status: fail"',
                subject=check_path,
            ))


# -- manifest output -----------------------------------------------------
def build_manifest(ctx: Context, manifest_paths=None):
    rate = float(ctx.config.get("tokens_per_word", 1.3) or 1.3)
    files = []
    for rel, doc in sorted(ctx.docs.items()):
        data = doc.text.encode("utf-8")
        files.append({
            "path": rel,
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            "words": doc.words(),
            "est_tokens": int(round(doc.words() * rate)),
        })
    inputs = []
    for rel, doc in sorted(ctx.docs.items()):
        for path, section, line in doc.inputs_pairs():
            resolved, how = resolve(ctx.root, rel, path)
            entry = {
                "declared_by": rel,
                "declared": path,
                "resolved": resolved,
                "resolution": how,
                "section": section,
                "line": line,
            }
            if resolved:
                full = os.path.join(ctx.root, resolved.replace("/", os.sep))
                if os.path.isfile(full):
                    try:
                        with open(full, "rb") as handle:
                            data = handle.read()
                        entry["sha256"] = hashlib.sha256(data).hexdigest()
                        entry["bytes"] = len(data)
                    except OSError:
                        pass
            inputs.append(entry)
    return {
        "root": ctx.root,
        "files": files,
        "inputs": inputs,
        "counts": {
            "files": len(files),
            "inputs": len(inputs),
            "unresolved_inputs": sum(1 for i in inputs if not i["resolved"]),
        },
    }


def format_int(value):
    return "{:,}".format(int(value))


# -- driver --------------------------------------------------------------
def run_all(ctx: Context):
    check_paths(ctx)
    check_sections(ctx)
    check_budget(ctx)
    check_stages(ctx)
    inputs_tables = sum(1 for d in ctx.docs.values() if d.inputs_pairs())
    stages = sum(1 for rel, d in ctx.docs.items() if is_stage(rel, d))
    budgets = sum(1 for d in ctx.docs.values() if find_budget(d))
    ctx.result.coverage = {
        "markdown_files": ctx.markdown_files,
        "other_files": ctx.other_files,
        "inputs_tables": inputs_tables,
        "stages": stages,
        "budgets": budgets,
        "checks": ["paths", "sections", "budgets", "stage-discipline"],
    }
    return ctx.result

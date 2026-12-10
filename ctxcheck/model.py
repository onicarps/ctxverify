"""Findings, results and their stable fingerprints."""

from __future__ import annotations

import hashlib

SEVERITIES = ("error", "warning", "info")
RANK = {"error": 3, "warning": 2, "info": 1}


class Finding:
    __slots__ = ("code", "severity", "message", "path", "line", "detail", "subject")

    def __init__(self, code, severity, message, path=None, line=None, detail=None, subject=None):
        self.code = code
        self.severity = severity
        self.message = message
        self.path = path
        self.line = line
        self.detail = detail
        self.subject = subject if subject is not None else message

    @property
    def where(self):
        if self.path and self.line:
            return "%s:%d" % (self.path, self.line)
        return self.path or ""

    def fingerprint(self):
        key = "\x00".join([self.code, self.path or "", self.subject or ""])
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]

    def as_dict(self):
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "path": self.path,
            "line": self.line,
            "where": self.where,
            "detail": self.detail,
            "fingerprint": self.fingerprint(),
        }

    def __repr__(self):  # pragma: no cover - debugging aid
        return "Finding(%s, %s, %s)" % (self.code, self.severity, self.where)


class Result:
    def __init__(self, root):
        self.root = root
        self.findings = []
        self.baselined = []
        self.coverage = {}
        self.manifest = None
        self.fatal = None

    def add(self, finding):
        self.findings.append(finding)
        return finding

    def counts(self):
        counts = {s: 0 for s in SEVERITIES}
        for finding in self.findings:
            counts[finding.severity] = counts.get(finding.severity, 0) + 1
        return counts

    def sorted_findings(self):
        return sorted(
            self.findings,
            key=lambda f: (-RANK.get(f.severity, 0), f.code, f.path or "", f.line or 0),
        )

    def as_dict(self):
        return {
            "root": self.root,
            "fatal": self.fatal,
            "counts": self.counts(),
            "baselined": len(self.baselined),
            "coverage": self.coverage,
            "findings": [f.as_dict() for f in self.sorted_findings()],
        }

"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import checks, report
from .config import CONFIG_NAME, load, write_starter

VERSION = "0.1.0"

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_FATAL = 2


def build_parser():
    parser = argparse.ArgumentParser(
        prog="ctxverify",
        description="Verify that a context manifest actually resolves: declared inputs exist, "
                    "referenced sections still exist, budgets hold.",
    )
    parser.add_argument("path", nargs="?", default=".", help="folder to verify (default: .)")
    parser.add_argument("--json", action="store_true", help="print the JSON report instead of the summary")
    parser.add_argument("--json-out", metavar="PATH", help="also write the JSON report to PATH")
    parser.add_argument("--markdown-out", metavar="PATH", help="write a job-summary style markdown report to PATH")
    parser.add_argument("--manifest-out", metavar="PATH",
                        help="write every declared input with a content hash to PATH")
    parser.add_argument("--baseline", metavar="PATH",
                        help="suppress findings recorded in this baseline file")
    parser.add_argument("--write-baseline", action="store_true",
                        help="write the current findings to --baseline (adopt an existing repo)")
    parser.add_argument("--fail-on", choices=("error", "warning", "never"),
                        help="lowest severity that makes the command exit 1 (default: error)")
    parser.add_argument("--budget-tokens", type=int, metavar="N",
                        help="apply this token budget to every stage that does not declare one")
    parser.add_argument("--config", metavar="PATH", help="path to a .ctxverify.json to use instead of the default")
    parser.add_argument("--init", action="store_true", help="write a starter .ctxverify.json and exit")
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    return parser


def load_baseline(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    entries = data.get("findings", []) if isinstance(data, dict) else data
    fingerprints = {}
    for entry in entries:
        if isinstance(entry, dict) and entry.get("fingerprint"):
            fingerprints[entry["fingerprint"]] = entry
    return fingerprints


def write_baseline(path, result):
    payload = {
        "tool": "ctxverify",
        "version": VERSION,
        "root": result.root,
        "findings": [f.as_dict() for f in result.sorted_findings()],
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")


def apply_baseline(result, fingerprints):
    if not fingerprints:
        return
    kept = []
    for finding in result.findings:
        if finding.fingerprint() in fingerprints:
            result.baselined.append(finding)
        else:
            kept.append(finding)
    result.findings = kept


def exit_code(result, fail_on):
    counts = result.counts()
    if fail_on == "never":
        return EXIT_OK
    if fail_on == "warning":
        return EXIT_FINDINGS if (counts.get("error") or counts.get("warning")) else EXIT_OK
    return EXIT_FINDINGS if counts.get("error") else EXIT_OK


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.version:
        print(VERSION)
        return EXIT_OK

    root = os.path.abspath(args.path)
    if not os.path.isdir(root):
        print("ctxverify: %s is not a folder" % args.path, file=sys.stderr)
        return EXIT_FATAL

    if args.init:
        target, created = write_starter(root, args.config)
        if created:
            print("wrote %s" % target)
        else:
            print("%s already exists; left unchanged" % target)
        return EXIT_OK

    config, config_path = load(root, args.config)
    if args.fail_on:
        config["fail_on"] = args.fail_on
    if args.budget_tokens is not None:
        config["budget_tokens"] = args.budget_tokens

    ctx = checks.Context(root, config)
    ctx.collect()

    if not ctx.docs:
        message = "no markdown files found under %s" % root
        print("ctxverify: %s" % message, file=sys.stderr)
        print("ctxverify: refusing to report success on an empty tree - check the path", file=sys.stderr)
        payload = {"root": root, "fatal": message, "counts": {"error": 0, "warning": 0, "info": 0},
                   "coverage": {}, "findings": [], "baselined": 0}
        if args.json:
            print(json.dumps(payload, indent=2))
        if args.json_out:
            with open(args.json_out, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
        return EXIT_FATAL

    result = checks.run_all(ctx)

    if args.baseline and not args.write_baseline:
        apply_baseline(result, load_baseline(args.baseline))

    if args.manifest_out:
        manifest = checks.build_manifest(ctx)
        with open(args.manifest_out, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, indent=2, sort_keys=True)
            handle.write("\n")

    if args.write_baseline:
        if not args.baseline:
            print("ctxverify: --write-baseline needs --baseline PATH", file=sys.stderr)
            return EXIT_FATAL
        write_baseline(args.baseline, result)

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(result.as_dict(), handle, indent=2, sort_keys=True)
            handle.write("\n")

    if args.markdown_out:
        with open(args.markdown_out, "w", encoding="utf-8") as handle:
            handle.write(report.markdown(result, VERSION))

    if args.json:
        print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
    else:
        print(report.human(result, VERSION, config, config_path))

    return exit_code(result, config.get("fail_on", "error"))

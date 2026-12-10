"""Tests for ctxverify.

Run with: python3 -m unittest discover -s tests -v
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ctxverify import checks, md  # noqa: E402
from ctxverify.cli import main  # noqa: E402


def write(root, rel, text):
    path = os.path.join(root, rel)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="ctxverify-test-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def run_cli(self, *args):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
            code = main(list(args))
        return code, buffer.getvalue()

    def run_json(self, *args):
        code, out = self.run_cli(*(args + ("--json",)))
        return code, json.loads(out)

    def codes(self, data):
        return sorted({f["code"] for f in data["findings"]})


class PathTests(Base):
    def test_missing_declared_input_is_an_error(self):
        write(
            self.root,
            "CONTEXT.md",
            "## Inputs\n\n| Source | File/Location | Section/Scope | Why |\n"
            "|---|---|---|---|\n| Ref | `references/gone.md` | Full file | Needed |\n",
        )
        code, data = self.run_json(self.root)
        self.assertEqual(code, 1)
        self.assertIn("path.missing", self.codes(data))
        finding = [f for f in data["findings"] if f["code"] == "path.missing"][0]
        self.assertEqual(finding["line"], 5)
        self.assertEqual(finding["severity"], "error")

    def test_missing_prose_mention_is_not_an_error(self):
        write(self.root, "CONTEXT.md", "Read `references/gone.md` before you start.\n")
        code, data = self.run_json(self.root)
        self.assertEqual(code, 0)
        self.assertIn("path.prose-missing", self.codes(data))
        self.assertEqual(data["findings"][0]["severity"], "info")

    def test_dead_link_without_an_extension_is_an_error(self):
        write(self.root, "README.md", "See [the paper](link-to-paper).\n")
        code, data = self.run_json(self.root)
        self.assertEqual(code, 1)
        self.assertIn("path.missing", self.codes(data))

    def test_existing_path_is_clean(self):
        write(self.root, "CONTEXT.md", "Read `references/here.md` before you start.\n")
        write(self.root, "references/here.md", "# Here\n")
        code, data = self.run_json(self.root)
        self.assertEqual(code, 0)
        self.assertEqual(data["findings"], [])

    def test_path_relative_to_declaring_file(self):
        write(self.root, "stages/one/CONTEXT.md", "Load `references/rules.md`.\n")
        write(self.root, "stages/one/references/rules.md", "# Rules\n")
        code, data = self.run_json(self.root)
        self.assertNotIn("path.missing", self.codes(data))
        self.assertNotIn("path.root-relative", self.codes(data))

    def test_root_absolute_path_is_flagged(self):
        write(self.root, "workspaces/w/CONTEXT.md", "See `/_core/CONVENTIONS.md` for the rules.\n")
        write(self.root, "_core/CONVENTIONS.md", "# Conventions\n")
        code, data = self.run_json(self.root)
        self.assertIn("path.root-absolute", self.codes(data))
        self.assertEqual(code, 0)  # a warning, not an error

    def test_path_resolving_only_from_the_root_is_noted(self):
        write(self.root, "a/b/CONTEXT.md", "Load `shared/x.md`.\n")
        write(self.root, "shared/x.md", "# Shared\n")
        code, data = self.run_json(self.root)
        self.assertIn("path.root-relative", self.codes(data))

    def test_path_resolving_only_from_an_ancestor_is_noted(self):
        write(self.root, "a/b/CONTEXT.md", "Load `d/x.md`.\n")
        write(self.root, "a/d/x.md", "# Deep\n")
        code, data = self.run_json(self.root)
        self.assertIn("path.relative-to-ancestor", self.codes(data))

    def test_template_and_glob_paths_are_skipped(self):
        write(self.root, "CONTEXT.md", "Write `output/[topic]-brief.md` and `_core/templates/*`.\n")
        code, data = self.run_json(self.root)
        self.assertEqual(data["findings"], [])

    def test_urls_are_skipped(self):
        write(self.root, "CONTEXT.md", "See [docs](https://example.com/x/y) and `https://a.b/c`.\n")
        code, data = self.run_json(self.root)
        self.assertEqual(data["findings"], [])

    def test_import_directive_is_checked(self):
        write(self.root, "CLAUDE.md", "@references/missing.md\n")
        code, data = self.run_json(self.root)
        self.assertIn("path.missing", self.codes(data))

    def test_frontmatter_consumes_is_checked(self):
        write(self.root, "stage.md", "---\nconsumes:\n  - shared/nope.md\n---\n\n# Stage\n")
        code, data = self.run_json(self.root)
        self.assertIn("path.missing", self.codes(data))

    def test_markdown_link_is_checked(self):
        write(self.root, "README.md", "See [the spec](docs/spec.md).\n")
        code, data = self.run_json(self.root)
        self.assertIn("path.missing", self.codes(data))

    def test_output_location_missing_is_not_an_error(self):
        write(self.root, "stages/one/CONTEXT.md", "Write to `output/brief.md`.\n")
        code, data = self.run_json(self.root)
        self.assertNotIn("path.missing", self.codes(data))
        self.assertIn("stage.output-missing", self.codes(data))
        self.assertEqual(code, 0)


class SectionTests(Base):
    def test_section_in_inputs_table_resolves(self):
        write(self.root, "_core/patterns.md", "# Patterns\n\n## Pattern 1: Stage Contracts\n\nText.\n")
        write(
            self.root,
            "CONTEXT.md",
            "## Inputs\n\n| Source | File/Location | Section/Scope | Why |\n"
            "|---|---|---|---|\n| Spec | `_core/patterns.md` | \"Pattern 1: Stage Contracts\" | Rules |\n",
        )
        code, data = self.run_json(self.root)
        self.assertEqual(data["findings"], [])

    def test_renamed_heading_is_caught_with_the_nearest_heading(self):
        write(self.root, "_core/patterns.md", "# Patterns\n\n## Pattern 3: One-Way References\n\nText.\n")
        write(
            self.root,
            "notes.md",
            'See "Pattern 3: One-Way Cross-References" in `_core/patterns.md`.\n',
        )
        code, data = self.run_json(self.root)
        self.assertEqual(code, 1)
        self.assertIn("section.missing", self.codes(data))
        finding = [f for f in data["findings"] if f["code"] == "section.missing"][0]
        self.assertIn("One-Way References", finding["detail"])

    def test_missing_section_in_inputs_table(self):
        write(self.root, "_core/voice.md", "# Voice\n\n## Tone\n\nText.\n")
        write(
            self.root,
            "stages/one/CONTEXT.md",
            "## Inputs\n\n| Source | File/Location | Section/Scope | Why |\n"
            "|---|---|---|---|\n| Voice | `../../_core/voice.md` | \"Audience\" and \"Tone\" | Know them |\n",
        )
        code, data = self.run_json(self.root)
        missing = [f for f in data["findings"] if f["code"] == "section.missing"]
        self.assertEqual(len(missing), 1)
        self.assertIn("Audience", missing[0]["message"])

    def test_full_file_scope_is_not_a_section(self):
        write(self.root, "_core/voice.md", "# Voice\n")
        write(
            self.root,
            "stages/one/CONTEXT.md",
            "## Inputs\n\n| Source | File/Location | Section/Scope | Why |\n"
            "|---|---|---|---|\n| Voice | `../../_core/voice.md` | Full file | All of it |\n",
        )
        code, data = self.run_json(self.root)
        self.assertNotIn("section.missing", self.codes(data))

    def test_link_anchor_is_checked(self):
        write(self.root, "docs/spec.md", "# Spec\n\n## Budgets\n")
        write(self.root, "README.md", "See [budgets](docs/spec.md#budget).\n")
        code, data = self.run_json(self.root)
        self.assertIn("section.missing", self.codes(data))

    def test_emoji_and_punctuation_in_heading_are_tolerated(self):
        write(self.root, "docs/spec.md", "# Spec\n\n## Audience: who reads this? 🎯\n")
        write(self.root, "README.md", 'See "Audience: Who Reads This" in `docs/spec.md`.\n')
        code, data = self.run_json(self.root)
        self.assertEqual(data["findings"], [])

    def test_heading_inside_a_code_fence_is_not_a_heading(self):
        write(self.root, "docs/spec.md", "# Spec\n\n```\n## Ghost Section\n```\n")
        write(self.root, "README.md", 'See "Ghost Section" in `docs/spec.md`.\n')
        code, data = self.run_json(self.root)
        self.assertIn("section.missing", self.codes(data))


class BudgetTests(Base):
    def test_budget_over_is_reported_with_a_percentage(self):
        write(self.root, "shared/big.md", "word " * 8000)
        write(
            self.root,
            "stages/one/CONTEXT.md",
            "Budget: 8,000 tokens\n\n## Inputs\n\n| Source | File/Location | Section/Scope | Why |\n"
            "|---|---|---|---|\n| Big | `../../shared/big.md` | Full file | Everything |\n",
        )
        code, data = self.run_json(self.root)
        over = [f for f in data["findings"] if f["code"] == "budget.over"]
        self.assertEqual(len(over), 1)
        self.assertIn("+", over[0]["message"])

    def test_budget_within_limit_is_quiet(self):
        write(self.root, "shared/small.md", "word " * 100)
        write(
            self.root,
            "stages/one/CONTEXT.md",
            "Token budget: 8,000 tokens\n\n## Inputs\n\n| Source | File/Location | Section/Scope | Why |\n"
            "|---|---|---|---|\n| Small | `../../shared/small.md` | Full file | All |\n",
        )
        code, data = self.run_json(self.root)
        self.assertNotIn("budget.over", self.codes(data))

    def test_budget_with_nothing_measurable(self):
        write(self.root, "stages/one/CONTEXT.md", "Budget: 8000 tokens\n\nNo table here.\n")
        code, data = self.run_json(self.root)
        self.assertIn("budget.unmeasured", self.codes(data))

    def test_project_wide_budget_from_the_command_line(self):
        write(self.root, "shared/big.md", "word " * 8000)
        write(
            self.root,
            "stages/one/CONTEXT.md",
            "## Inputs\n\n| Source | File/Location | Section/Scope | Why |\n"
            "|---|---|---|---|\n| Big | `../../shared/big.md` | Full file | All |\n",
        )
        code, data = self.run_json(self.root, "--budget-tokens", "8000")
        self.assertIn("budget.over", self.codes(data))

    def test_prose_about_budgets_is_not_a_declaration(self):
        write(self.root, "docs/notes.md", "Budget the word count from the duration target.\n")
        code, data = self.run_json(self.root)
        self.assertNotIn("budget.over", self.codes(data))


class StageTests(Base):
    def test_stage_without_output(self):
        write(self.root, "stages/one/CONTEXT.md", "# Stage 01\n\n## Process\n\nDo the thing.\n")
        code, data = self.run_json(self.root)
        self.assertIn("stage.no-output", self.codes(data))

    def test_stage_with_outputs_table(self):
        write(self.root, "stages/one/CONTEXT.md",
              "# Stage 01\n\n## Outputs\n\n| Artifact | Location | Format |\n|---|---|---|\n"
              "| Brief | `brief.md` | Markdown |\n")
        write(self.root, "stages/one/brief.md", "# Brief\n")
        code, data = self.run_json(self.root)
        self.assertNotIn("stage.no-output", self.codes(data))

    def test_declared_check_file_without_a_verdict(self):
        write(self.root, "stages/one/CONTEXT.md",
              "# Stage 01\n\nOutput: `brief.md`\nCheck: `check.md`\n")
        write(self.root, "stages/one/brief.md", "# Brief\n")
        write(self.root, "stages/one/check.md", "Looks fine to me.\n")
        code, data = self.run_json(self.root)
        self.assertIn("stage.no-verdict", self.codes(data))

    def test_declared_check_file_with_a_verdict(self):
        write(self.root, "stages/one/CONTEXT.md",
              "# Stage 01\n\nOutput: `brief.md`\nCheck: `check.md`\n")
        write(self.root, "stages/one/brief.md", "# Brief\n")
        write(self.root, "stages/one/check.md", "VERDICT: PASS\n")
        code, data = self.run_json(self.root)
        self.assertNotIn("stage.no-verdict", self.codes(data))


class CliTests(Base):
    def test_empty_folder_fails_loudly(self):
        code, out = self.run_cli(self.root)
        self.assertEqual(code, 2)

    def test_wrong_root_does_not_report_success(self):
        os.makedirs(os.path.join(self.root, "src"), exist_ok=True)
        write(self.root, "src/main.py", "print('hi')\n")
        code, out = self.run_cli(self.root)
        self.assertEqual(code, 2)

    def test_clean_tree_exits_zero(self):
        write(self.root, "CONTEXT.md", "# Context\n\nNothing declared.\n")
        code, out = self.run_cli(self.root)
        self.assertEqual(code, 0)
        self.assertIn("no problems found", out)

    def test_fail_on_never(self):
        write(self.root, "CONTEXT.md", "See [the spec](gone.md).\n")
        code, out = self.run_cli(self.root, "--fail-on", "never")
        self.assertEqual(code, 0)

    def test_fail_on_warning(self):
        write(self.root, "CONTEXT.md", "See `/_core/x.md`.\n")
        write(self.root, "_core/x.md", "# X\n")
        code, out = self.run_cli(self.root, "--fail-on", "warning")
        self.assertEqual(code, 1)

    def test_json_shape(self):
        write(self.root, "CONTEXT.md", "## Inputs\n\n| File/Location | Section/Scope |\n|---|---|\n| `gone.md` | Full file |\n")
        code, data = self.run_json(self.root)
        for key in ("root", "counts", "coverage", "findings"):
            self.assertIn(key, data)
        self.assertEqual(data["counts"]["error"], 1)
        self.assertEqual(data["coverage"]["markdown_files"], 1)

    def test_manifest_out_hashes_every_declared_input(self):
        write(self.root, "_core/a.md", "# A\n")
        write(self.root, "CONTEXT.md",
              "## Inputs\n\n| Source | File/Location | Section/Scope | Why |\n|---|---|---|---|\n"
              "| A | `_core/a.md` | Full file | All |\n")
        out = os.path.join(self.root, "manifest.json")
        code, _ = self.run_cli(self.root, "--manifest-out", out)
        with open(out, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        self.assertEqual(manifest["counts"]["inputs"], 1)
        entry = manifest["inputs"][0]
        self.assertEqual(entry["resolved"], "_core/a.md")
        self.assertEqual(len(entry["sha256"]), 64)

    def test_baseline_suppresses_known_findings(self):
        write(self.root, "CONTEXT.md", "See [the spec](gone.md).\n")
        baseline = os.path.join(self.root, "baseline.json")
        self.run_cli(self.root, "--baseline", baseline, "--write-baseline")
        code, data = self.run_json(self.root, "--baseline", baseline)
        self.assertEqual(code, 0)
        self.assertEqual(data["findings"], [])
        self.assertEqual(data["baselined"], 1)

    def test_init_writes_a_starter_and_does_not_clobber(self):
        write(self.root, "CONTEXT.md", "# Context\n")
        code, out = self.run_cli(self.root, "--init")
        self.assertEqual(code, 0)
        path = os.path.join(self.root, ".ctxverify.json")
        self.assertTrue(os.path.isfile(path))
        first = open(path, "r", encoding="utf-8").read()
        code, out = self.run_cli(self.root, "--init")
        self.assertIn("already exists", out)
        self.assertEqual(first, open(path, "r", encoding="utf-8").read())

    def test_severity_override_makes_an_error_an_info(self):
        write(self.root, "CONTEXT.md", "## Inputs\n\n| File/Location | Section/Scope |\n|---|---|\n| `gone.md` | Full file |\n")
        write(self.root, ".ctxverify.json", json.dumps({"severity": {"path.missing": "info"}}))
        code, data = self.run_json(self.root)
        self.assertEqual(code, 0)
        self.assertEqual(data["findings"][0]["severity"], "info")

    def test_json_and_markdown_reports_are_written(self):
        write(self.root, "CONTEXT.md", "See [the spec](gone.md).\n")
        json_out = os.path.join(self.root, "r.json")
        md_out = os.path.join(self.root, "r.md")
        self.run_cli(self.root, "--json-out", json_out, "--markdown-out", md_out)
        self.assertTrue(os.path.isfile(json_out))
        text = open(md_out, "r", encoding="utf-8").read()
        self.assertIn("| Severity | Code | Location | Finding |", text)


class ParserTests(unittest.TestCase):
    def test_normalize_ignores_case_and_punctuation(self):
        self.assertEqual(md.normalize("Pattern 3: One-Way Cross-References"),
                         md.normalize("pattern 3  one way cross references"))

    def test_normalize_keeps_a_real_rename_apart(self):
        self.assertNotEqual(md.normalize("Pattern 3: One-Way Cross-References"),
                            md.normalize("Pattern 3: One-Way References"))

    def test_frontmatter_is_parsed(self):
        doc = md.Document("x.md", "---\nbudget: 8000\nconsumes:\n  - a.md\n  - b.md\n---\n\n# T\n")
        self.assertEqual(doc.frontmatter["budget"], "8000")
        self.assertEqual(doc.frontmatter["consumes"], ["a.md", "b.md"])

    def test_tables_are_parsed_with_rows(self):
        doc = md.Document("x.md", "| A | B |\n|---|---|\n| 1 | 2 |\n")
        self.assertEqual(len(doc.tables), 1)
        self.assertEqual(doc.tables[0].headers, ["A", "B"])
        self.assertEqual(doc.tables[0].rows[0][1], ["1", "2"])

    def test_resolution_prefers_the_declaring_folder(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        write(root, "a/x.md", "# X\n")
        write(root, "x.md", "# Root X\n")
        resolved, how = checks.resolve(root, "a/doc.md", "x.md")
        self.assertEqual((resolved, how), ("a/x.md", "self"))


if __name__ == "__main__":
    unittest.main()

# ctxcheck

A context manifest is a promise: this stage loads these files, these sections, within this budget. Nothing checks that the promise still holds. Rename a heading and the routing quietly loads nothing. Move a file and the stage runs on half its context. Nobody notices until the output is wrong and the reason is invisible.

`ctxcheck` reads a folder of markdown and tells you whether the manifest resolves.

```
$ ctxcheck .

ctxcheck 0.1.0
root: /path/to/workspace
scanned: 127 markdown files (81 other files skipped)
conventions found: 19 Inputs tables, 19 stages, 0 declared budgets

ERRORS (1)
  path.missing  README.md:254
      `link-to-paper` does not exist from here, from the root, or from any folder above
      kind: link

WARNINGS (22)
  path.root-absolute  workspaces/workspace-builder/CLAUDE.md:59
      `/_core/placeholder-syntax.md` only resolves from the repository root, so it breaks
      when the folder is used from anywhere else
      kind: code; resolved as _core/placeholder-syntax.md
  ...

SUMMARY: 1 error(s), 22 warning(s), 55 info
```

That is a real run against [RinDig/Interpretable-Context-Methodology](https://github.com/RinDig/Interpretable-Context-Methodology) (December 2026), with the truncation marked.

## What it catches

- **A section reference that no longer points at a heading.** `"Pattern 3: One-Way Cross-References" in _core/CONVENTIONS.md` fails if that heading was renamed. The report names the file, the line, and the nearest heading it found instead, so the fix is obvious.
- **A declared input that does not resolve.** Inputs-table paths, markdown links, `@import` lines and frontmatter `consumes:` are resolved the way a reader would resolve them: from the declaring file, then the root, then any folder above. Paths that only work from the repository root are called out separately, because a workspace copied anywhere else breaks on them.
- **A stage that blows its own budget.** When a stage declares a token budget, the declared inputs are measured against it and drift is reported with the percentage.
- **A stage with no output, or a check file with no verdict.** The discipline a stage contract is supposed to carry.
- **A wrong path passed to the tool.** Zero markdown files is a fatal error, exit 2. It never reports success on an empty tree.

## Install

No dependencies. Python 3.8 or newer.

```
pip install ctxcheck
```

Or run it straight from a checkout, with nothing installed:

```
python3 -m ctxcheck /path/to/workspace
```

The PyPI package and the command are both `ctxcheck`. The repository is `onicarps/ctxverify`, which is also how the GitHub Action is referenced.

## Use

```
ctxcheck [path]                 # verify a folder (default: .)
ctxcheck . --json               # machine-readable report
ctxcheck . --fail-on warning    # fail on warnings too
ctxcheck . --init               # write a starter .ctxcheck.json
ctxcheck . --manifest-out manifest.json
ctxcheck . --baseline .ctxcheck-baseline.json
```

Exit codes: `0` nothing at or above the fail-on level, `1` findings at or above it, `2` fatal (bad path, no markdown).

## The checks

| Check | What it verifies | Default severity |
| --- | --- | --- |
| `path.missing` | A declared input, link, import or frontmatter path resolves nowhere | error |
| `path.root-absolute` | A path only resolves from the repository root | warning |
| `path.root-relative` | Same, written without a leading slash | warning |
| `path.relative-to-ancestor` | A path only resolves from a folder above the declaring file | info |
| `path.prose-missing` | A backticked path in prose does not exist | info |
| `section.missing` | A referenced section is not a heading in the file it points at | error |
| `budget.over` | Declared inputs exceed the stage's declared token budget | warning |
| `budget.unmeasured` | A budget is declared but nothing measurable is loaded | info |
| `stage.no-output` | A stage declares no output location | warning |
| `stage.output-missing` | A declared output does not exist yet | info |
| `stage.no-verdict` | A declared check file has no parseable verdict line | warning |

Every severity can be changed per code in `.ctxcheck.json`.

### What counts as a declared reference

- **Inputs tables.** A table is an Inputs table when it sits under an Inputs-style heading, or when it uses the convention's own column names (`File/Location` with `Section/Scope`). Any other table is ignored, so a design doc with a `Source` column is not read as a manifest.
- **Markdown links, `@import` lines, and frontmatter `consumes:` / `produces:`.** Checked everywhere except templates.
- **Backticked paths in prose.** Checked in files an agent reads to decide what to load (routing files, stage contexts), reported as `path.prose-missing` at info level. In a spec, a README or a skill definition a backticked path is usually a mention, not a load, and flagging those turns the tool into a prose linter nobody keeps running.
- **Templates are skipped.** A file under a `templates/` folder or named `*-template.md` is full of placeholder paths by definition. Placeholders (`path/to/x.md`, `stages/0N-name/`, `output/[topic]-brief.md`, `{{VAR}}`) are never treated as paths.

### Section matching

Headings and references are compared after dropping case, punctuation, emoji and spacing. `"Audience: Who Reads This"` matches `## Audience: who reads this? 🎯`. A partial title also matches its longer heading: `"Pattern 2: Stage Handoffs"` finds `## Pattern 2: Stage Handoffs via Output Folders`. A rename does not match, which is the case the check exists for.

## GitHub Action

Runs on every push, writes a summary table to the job page, and fails the job on errors.

```yaml
name: context manifest
on: [push, pull_request]

jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: onicarps/ctxverify@main
        with:
          path: .
          fail-on: error
```

| Input | Default | Meaning |
| --- | --- | --- |
| `path` | `.` | Folder to verify, relative to the workspace |
| `fail-on` | `error` | Lowest severity that fails the job: `error`, `warning`, `never` |
| `args` | | Extra arguments, such as `--baseline .ctxcheck-baseline.json` |
| `python` | `python3` | Interpreter to use |

Outputs: `errors`, `warnings`, `findings`, `json` (report path), `markdown` (summary path).

The action installs nothing. It puts the action's own checkout on `PYTHONPATH` and runs `python -m ctxcheck`.

## Adopting it on an existing repo

A repo with four hundred existing findings will not get fixed before lunch, so do not start there.

```
ctxcheck . --baseline .ctxcheck-baseline.json --write-baseline   # record today's state
ctxcheck . --baseline .ctxcheck-baseline.json                    # fail only on new findings
```

Baseline entries are keyed by a fingerprint of the code, the file and the subject, so moving a line does not resurrect a suppressed finding. Delete the file and start fresh whenever you like.

`--manifest-out` writes every declared input with a sha256 of its current content. That is the artifact a record layer or a lockfile would build on.

## Configuration

`.ctxcheck.json`, created with `--init`:

```json
{
  "fail_on": "error",
  "budget_tokens": null,
  "ignore": ["node_modules/**", "**/.git/**"],
  "severity": { "path.root-absolute": "error" }
}
```

`budget_tokens` applies a token budget to every stage that does not declare one, which is useful when a method states a ceiling but individual stages do not repeat it.

## What it does not check

- **Whether the content is any good.** It checks that what the manifest promises resolves, not that loading it produces good work.
- **Paths created at run time.** Output locations are reported at info level, because a stage that has not run yet has no output.
- **Prose in docs, specs and skill definitions.** Mentions there are not loads.
- **Non-markdown files.** A `.md` link into a `.py` file is checked for existence only.
- **Nothing is auto-fixed.** A rename can be wrong in both directions, and a tool that guesses is worse than one that reports.

## Findings on real repos

Run across 18 public repositories built with the method (December 2026): 12 had at least one error, 6 were clean. The two heaviest are documentation dumps where thousands of relative links point at files that are not there, which is true and also not the audience for this tool. On repos that are actual workspaces the counts are small and specific: a dead link in a README, an inputs table pointing at a file from someone's laptop, section references that drifted from their headings.

## License

MIT.

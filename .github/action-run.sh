#!/usr/bin/env bash
# Runs ctxverify the way the action runs it: no install, PYTHONPATH pointed at the
# action's own checkout, reports written next to the runner's temp folder.
set -uo pipefail

target="${INPUT_PATH:-.}"
fail_on="${INPUT_FAIL_ON:-error}"
python_bin="${INPUT_PYTHON:-python3}"
action_path="${GITHUB_ACTION_PATH:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
tmp="${RUNNER_TEMP:-/tmp}"
json_out="${tmp}/ctxverify-report.json"
md_out="${tmp}/ctxverify-summary.md"

export PYTHONPATH="${action_path}${PYTHONPATH:+:$PYTHONPATH}"

echo "ctxverify: checking '${target}' from ${action_path} (fail-on: ${fail_on})"

# shellcheck disable=SC2086
"${python_bin}" -m ctxverify "${target}" --fail-on "${fail_on}" \
  --json-out "${json_out}" --markdown-out "${md_out}" ${INPUT_ARGS:-}
status=$?

if [ -f "${md_out}" ]; then
  cat "${md_out}" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
fi

errors=0
warnings=0
findings=0
if [ -f "${json_out}" ]; then
  read -r errors warnings findings < <("${python_bin}" - "${json_out}" <<'PY'
import json
import sys

with open(sys.argv[1], "r", encoding="utf-8") as handle:
    data = json.load(handle)
counts = data.get("counts", {})
print(counts.get("error", 0), counts.get("warning", 0), len(data.get("findings", [])))
PY
)
fi

{
  echo "errors=${errors}"
  echo "warnings=${warnings}"
  echo "findings=${findings}"
  echo "json=${json_out}"
  echo "markdown=${md_out}"
} >> "${GITHUB_OUTPUT:-/dev/stdout}"

exit "${status}"

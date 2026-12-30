#!/usr/bin/env bash
# Local offline governance entrypoint mirroring .github/workflows/governance.yml.
#
# Scope: bash + Python standard library only. No network calls, no package
# installs, no secrets, no deployment jobs or alternate release routes.
# Evidence is bound to an exact 40-hex candidate SHA; missing evidence is
# reported as NOT_RUN/FAIL by tools/ci_governance.py, never fabricated PASS.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CODE_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

usage() {
  cat <<'USAGE'
Usage: scripts/run_governance_local.sh <command> [options]

Commands:
  validate   Validate governance workflow/script structure (read-only, stdlib)
  collect    Collect exact-SHA evidence (coverage, validators, targeted-tests)
  evaluate   Evaluate Fast MR / Full QA / Release ledgers from existing evidence
  all        Run collect then evaluate

Options:
  --repo-root PATH       Repository under governance (default: this repository)
  --evidence-dir PATH    Evidence directory (required for collect/evaluate/all)
  --ledger-dir PATH      Ledger output directory (default: <evidence-dir>-ledgers)
  --candidate-sha SHA    Exact 40-hex candidate SHA (default: git HEAD)
  --baseline-sha SHA     Optional 40-hex baseline SHA (for diff/baseline gates)
  --observed-at TS       UTC YYYY-MM-DDTHH:MM:SSZ (default: evidence timestamp or now)
  --profile PROFILE      fast-mr | full-qa | release | all (default: all)
  --python CMD           Python interpreter/command with pytest+coverage
                         (default: $PYTHON or python3; may contain arguments)
  --config PATH          Optional ci-governance config JSON
  --pipeline-id ID       Pipeline/local run identifier (default: local-v7-a04)
  --review-bundle-dir DIR
                         Optional external review bundle (independent-review.json
                         and bom.json); imported only after strict verification
  --implementer-id ID    Implementer identity excluded from reviewer role
                         (repeatable; used by import-review)
  --collect-release-evidence
                         Opt-in release runtime-identity (docker build+inspect)
                         and release-route checks (default: OFF)
  --release-route ROUTE  Release route for release-route (default: tag:alphadev-release-*)
  --api-repo OWNER/REPO  Optional owner/repo for read-only gh api ruleset lookup
  --protection-evidence FILE
                         Exported GitHub ruleset/protection JSON (repeatable)
  -h, --help             Show this help

This script only writes inside --evidence-dir/--ledger-dir and never deploys.
USAGE
}

die() {
  printf 'run_governance_local.sh: %s\n' "$*" >&2
  exit 2
}

is_sha40() {
  [[ "${1:-}" =~ ^[0-9a-f]{40}$ ]]
}

COMMAND=""
TARGET_ROOT="$CODE_ROOT"
EVIDENCE_DIR=""
LEDGER_DIR=""
CANDIDATE_SHA=""
BASELINE_SHA=""
OBSERVED_AT=""
PROFILE="all"
PYTHON_CMD="${PYTHON:-python3}"
CONFIG_PATH=""
PIPELINE_ID="local-v7-a04"
COV_TMP=""
REVIEW_BUNDLE_DIR=""
IMPLEMENTER_IDS=()
COLLECT_RELEASE_EVIDENCE=0
RELEASE_ROUTE=""
API_REPO=""
PROTECTION_EVIDENCE_FILES=()
OBSERVED_AT_EXPLICIT=0

cleanup_cov_tmp() {
  if [ -n "${COV_TMP:-}" ]; then
    rm -rf "$COV_TMP"
    COV_TMP=""
  fi
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    validate|collect|evaluate|all)
      if [ -n "$COMMAND" ]; then die "multiple commands specified"; fi
      COMMAND="$1"; shift ;;
    --repo-root) TARGET_ROOT="${2:?missing value for --repo-root}"; shift 2 ;;
    --evidence-dir) EVIDENCE_DIR="${2:?missing value for --evidence-dir}"; shift 2 ;;
    --ledger-dir) LEDGER_DIR="${2:?missing value for --ledger-dir}"; shift 2 ;;
    --candidate-sha) CANDIDATE_SHA="${2:?missing value for --candidate-sha}"; shift 2 ;;
    --baseline-sha) BASELINE_SHA="${2:?missing value for --baseline-sha}"; shift 2 ;;
    --observed-at) OBSERVED_AT="${2:?missing value for --observed-at}"; OBSERVED_AT_EXPLICIT=1; shift 2 ;;
    --profile) PROFILE="${2:?missing value for --profile}"; shift 2 ;;
    --python) PYTHON_CMD="${2:?missing value for --python}"; shift 2 ;;
    --config) CONFIG_PATH="${2:?missing value for --config}"; shift 2 ;;
    --pipeline-id) PIPELINE_ID="${2:?missing value for --pipeline-id}"; shift 2 ;;
    --review-bundle-dir) REVIEW_BUNDLE_DIR="${2:?missing value for --review-bundle-dir}"; shift 2 ;;
    --implementer-id) IMPLEMENTER_IDS+=("${2:?missing value for --implementer-id}"); shift 2 ;;
    --collect-release-evidence) COLLECT_RELEASE_EVIDENCE=1; shift ;;
    --release-route) RELEASE_ROUTE="${2:?missing value for --release-route}"; shift 2 ;;
    --api-repo) API_REPO="${2:?missing value for --api-repo}"; shift 2 ;;
    --protection-evidence) PROTECTION_EVIDENCE_FILES+=("${2:?missing value for --protection-evidence}"); shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument: $1 (try --help)" ;;
  esac
done

[ -n "$COMMAND" ] || { usage >&2; exit 2; }
[ -d "$TARGET_ROOT" ] || die "repository root does not exist: $TARGET_ROOT"
TARGET_ROOT="$(cd "$TARGET_ROOT" && pwd)"

# Split the configured Python command into words (supports 'uv run python').
# shellcheck disable=SC2206
PY_CMD=(${PYTHON_CMD})
[ "${#PY_CMD[@]}" -gt 0 ] || die "empty --python command"

case "$PROFILE" in
  fast-mr|full-qa|release|all) ;;
  *) die "invalid profile: $PROFILE" ;;
esac

validate_structure() {
  GOV_CODE_ROOT="$CODE_ROOT" GOV_TARGET_ROOT="$TARGET_ROOT" "${PY_CMD[@]}" - <<'PY'
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

root = Path(os.environ["GOV_CODE_ROOT"])
target = Path(os.environ["GOV_TARGET_ROOT"])
workflow = root / ".github/workflows/governance.yml"
script = root / "scripts/run_governance_local.sh"
policy = root / "quality/coverage-policy.json"
readme = root / "ci/README.md"
plugin_ci = root / ".github/workflows/plugin-ci.yml"
pages = root / ".github/workflows/pages.yml"

checks = {}
errors = []

def check(name, condition, detail=""):
    ok = bool(condition)
    checks[name] = ok
    if not ok:
        errors.append(f"{name}: {detail}" if detail else name)

check("workflow_exists", workflow.is_file(), str(workflow))
check("script_exists", script.is_file(), str(script))
check("script_executable", script.is_file() and os.access(script, os.X_OK), "scripts/run_governance_local.sh")
check("policy_exists", policy.is_file(), "quality/coverage-policy.json")
check("readme_exists", readme.is_file(), "ci/README.md")

text = workflow.read_text(encoding="utf-8") if workflow.is_file() else ""
check("workflow_yaml_nonempty", bool(text.strip()))
for trigger in ("pull_request:", "push:", "schedule:", "workflow_dispatch:"):
    check(f"trigger:{trigger.rstrip(':')}", trigger in text)
for job in ("collect-evidence:", "governance-fast-mr:", "governance-full-qa:", "governance-release:"):
    check(f"job:{job.rstrip(':')}", job in text)
check("no_environment_block", not re.search(r"(?m)^\s*environment:\s*", text))
check("no_secrets_reference", "secrets." not in text)
check("no_deploy_job", not re.search(r"(?m)^\s{2}[A-Za-z0-9_-]*deploy[A-Za-z0-9_-]*:\s*$", text))
check("no_duplicate_deploy_route", "deployment" not in text.lower() or "no deployment" in text.lower() or "no duplicate deployment" in text.lower())
check("permissions_contents_read", bool(re.search(r"(?ms)^permissions:\s*\n\s+contents:\s*read\s*$", text)))
check("checkout_credentials_not_persisted", text.count("persist-credentials: false") >= text.count("actions/checkout@"))
for module in (
    "tools.coverage_governance",
    "tools.canon_registry",
    "tools.module_architecture",
    "tools.architecture_governance",
    "tools.data_boundaries",
    "tools.ci_governance",
    "tools.release_evidence",
):
    check(f"real_command:{module}", module in text)
for marker in (
    "tools.release_evidence invariants",
    "tools.release_evidence contract-tests",
    "tools.release_evidence import-review",
    "critical-invariants.json",
    "contract-tests.json",
    "imported-review",
    "review_bundle_run_id",
    "review_bundle_artifact_name",
):
    check(f"workflow_producer_marker:{marker}", marker in text, marker)
check("workflow_real_command:coverage_governance_source_sha", "tools.coverage_governance" in text and '--source-sha "$CANDIDATE_SHA"' in text)
check("workflow_real_command:targeted_tests_evidence", "targeted-tests.json" in text)
check("workflow_fast_mr_profile", "--profile fast-mr" in text)
check("workflow_full_qa_profile", "--profile full-qa" in text)
check("workflow_release_profile", "--profile release" in text)
check("workflow_targeted_tests_artifact", '"targeted-tests.json"' in text or "targeted-tests.json" in text)
check("workflow_uploads_evidence_always", "if: always()" in text and "governance-evidence" in text)
for marker in (
    "COVERAGE_PROCESS_START",
    "sitecustomize.py",
    "coverage.process_startup()",
    "parallel = True",
    "relative_files = True",
    "coverage combine",
    "trap cleanup_cov_tmp EXIT",
):
    check(f"workflow_subprocess_coverage:{marker}", marker in text, marker)

for module in (
    "coverage_governance",
    "canon_registry",
    "module_architecture",
    "architecture_governance",
    "data_boundaries",
    "ci_governance",
    "release_evidence",
):
    check(f"module_file:{module}", (root / "tools" / f"{module}.py").is_file(), f"tools/{module}.py")

if plugin_ci.is_file() and pages.is_file():
    ptext = plugin_ci.read_text(encoding="utf-8")
    pgtext = pages.read_text(encoding="utf-8")
    check("plugin_ci_lane_preserved", "name: plugin-ci" in ptext and "tools.ci_governance" not in ptext)
    check("pages_lane_preserved", "pages" in pgtext.lower() and "tools.ci_governance" not in pgtext)
else:
    check("existing_workflows_present", False, "plugin-ci.yml/pages.yml")

# Extract GitHub Actions `run: |` blocks by indentation and bash -n each one.
run_blocks = []
lines = text.splitlines()
i = 0
while i < len(lines):
    m = re.match(r"^(\s*)run:\s*\|\s*$", lines[i])
    if m:
        indent = len(m.group(1))
        i += 1
        block = []
        while i < len(lines):
            line = lines[i]
            if line.strip() == "":
                block.append("")
                i += 1
                continue
            current = len(line) - len(line.lstrip(" "))
            if current <= indent:
                break
            block.append(line[indent + 2:] if len(line) >= indent + 2 else line.lstrip())
            i += 1
        run_blocks.append("\n".join(block) + "\n")
        continue
    i += 1
check("run_blocks_found", len(run_blocks) >= 5, str(len(run_blocks)))
bash_failures = []
for index, block in enumerate(run_blocks):
    proc = subprocess.run(["bash", "-n"], input=block, capture_output=True, text=True)
    if proc.returncode != 0:
        bash_failures.append({"index": index, "stderr": proc.stderr.strip()})
check("bash_syntax_all_run_blocks", not bash_failures, json.dumps(bash_failures))

# Parse the embedded Python heredoc in collect-evidence (targeted-tests receipt).
heredocs = re.findall(r"<<'PY'\n(.*?)\n\s*PY\n", text, flags=re.DOTALL)
python_parse_errors = []
for src in heredocs:
    dedented = "\n".join(line[10:] if line.startswith(" " * 10) else line.strip() for line in src.splitlines())
    try:
        ast.parse(dedented)
    except SyntaxError as exc:
        python_parse_errors.append(str(exc))
check("python_heredoc_parse", bool(heredocs) and not python_parse_errors, json.dumps(python_parse_errors))

if script.is_file():
    proc = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    check("script_bash_syntax", proc.returncode == 0, proc.stderr.strip())
    stext = script.read_text(encoding="utf-8")
    for needle in (
        "tools.coverage_governance",
        "tools.canon_registry",
        "tools.module_architecture",
        "tools.architecture_governance",
        "tools.data_boundaries",
        "tools.ci_governance",
        "--policy",
        "quality/coverage-policy.json",
    ):
        check(f"script_real_command:{needle}", needle in stext)
    for marker in (
        "COVERAGE_PROCESS_START",
        "sitecustomize.py",
        "coverage.process_startup()",
        "parallel = True",
        "relative_files = True",
        "coverage combine",
        "trap cleanup_cov_tmp EXIT",
    ):
        check(f"script_subprocess_coverage:{marker}", marker in stext, marker)
    for marker in (
        "tools.release_evidence invariants",
        "tools.release_evidence contract-tests",
        "tools.release_evidence import-review",
        "critical-invariants.json",
        "contract-tests.json",
        "--review-bundle-dir",
        "--collect-release-evidence",
    ):
        check(f"script_producer_marker:{marker}", marker in stext, marker)

def _file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None

result = {
    "schema": "alphadev.governance-workflow-validation/1",
    "valid": not errors,
    "errors": errors,
    "checks": checks,
    "run_blocks": len(run_blocks),
    "workflow_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None,
    "script_sha256": hashlib.sha256(script.read_bytes()).hexdigest() if script.is_file() else None,
    "policy_sha256": hashlib.sha256(policy.read_bytes()).hexdigest() if policy.is_file() else None,
    "existing_workflows_sha256": {
        ".github/workflows/governance.yml": _file_sha(workflow),
        ".github/workflows/plugin-ci.yml": _file_sha(plugin_ci),
        ".github/workflows/pages.yml": _file_sha(pages),
    },
    "hosted_ci_run": "NOT_RUN (structural/local validation only)",
}
print(json.dumps(result, indent=2, sort_keys=True))
sys.exit(0 if result["valid"] else 1)
PY
}

resolve_common() {
  if [ -z "$CANDIDATE_SHA" ]; then
    CANDIDATE_SHA="$(git -C "$TARGET_ROOT" rev-parse HEAD 2>/dev/null)" || die "cannot resolve git HEAD in $TARGET_ROOT"
  fi
  is_sha40 "$CANDIDATE_SHA" || die "candidate SHA must be an exact 40-hex lowercase commit SHA"
  local head
  head="$(git -C "$TARGET_ROOT" rev-parse HEAD 2>/dev/null || true)"
  if [ -n "$head" ] && [ "$head" != "$CANDIDATE_SHA" ]; then
    die "candidate SHA $CANDIDATE_SHA does not match repository HEAD $head"
  fi
  if [ -n "$BASELINE_SHA" ]; then
    is_sha40 "$BASELINE_SHA" || die "baseline SHA must be an exact 40-hex lowercase commit SHA"
  fi
  if [ -n "$EVIDENCE_DIR" ]; then
    mkdir -p "$EVIDENCE_DIR"
    EVIDENCE_DIR="$(cd "$EVIDENCE_DIR" && pwd)"
  fi
  if [ -z "$LEDGER_DIR" ] && [ -n "$EVIDENCE_DIR" ]; then
    LEDGER_DIR="${EVIDENCE_DIR%/}-ledgers"
  fi
  if [ -n "$LEDGER_DIR" ]; then
    mkdir -p "$LEDGER_DIR"
    LEDGER_DIR="$(cd "$LEDGER_DIR" && pwd)"
  fi
  if [ -z "$OBSERVED_AT" ] && [ -n "$EVIDENCE_DIR" ] && [ -f "$EVIDENCE_DIR/observed-at.txt" ]; then
    OBSERVED_AT="$(tr -d '\n' < "$EVIDENCE_DIR/observed-at.txt")"
  fi
  if [ -z "$OBSERVED_AT" ]; then
    OBSERVED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  fi
  [[ "$OBSERVED_AT" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]] || die "observed-at must be UTC YYYY-MM-DDTHH:MM:SSZ"
}

collect_evidence() {
  [ -n "$EVIDENCE_DIR" ] || die "--evidence-dir is required for collect"
  mkdir -p "$EVIDENCE_DIR"
  local py_path="$CODE_ROOT${PYTHONPATH:+:$PYTHONPATH}"
  printf '%s\n' "$OBSERVED_AT" > "$EVIDENCE_DIR/observed-at.txt"
  printf '%s\n' "$CANDIDATE_SHA" > "$EVIDENCE_DIR/candidate-sha.txt"
  if [ -n "$BASELINE_SHA" ]; then printf '%s\n' "$BASELINE_SHA" > "$EVIDENCE_DIR/baseline-sha.txt"; fi

  echo "[collect] native coverage + pytest (candidate $CANDIDATE_SHA)"
  local test_rc combine_rc coverage_json_rc
  rm -f "$EVIDENCE_DIR/.coverage" "$EVIDENCE_DIR"/.coverage.*
  COV_TMP="$(mktemp -d "${TMPDIR:-/tmp}/ad03d-coverage.XXXXXX")"
  trap cleanup_cov_tmp EXIT
  mkdir -p "$COV_TMP/hook" "$COV_TMP/plugin"
  printf 'import coverage\ncoverage.process_startup()\n' > "$COV_TMP/hook/sitecustomize.py"
  cat > "$COV_TMP/plugin/coverage_subprocess_plugin.py" <<'PY'
import os

hook = os.environ.get("COVERAGE_SUBPROCESS_HOOK")
rcfile = os.environ.get("COVERAGE_SUBPROCESS_RC")
if rcfile:
    os.environ["COVERAGE_PROCESS_START"] = rcfile
if hook:
    existing = os.environ.get("PYTHONPATH", "")
    parts = [part for part in existing.split(os.pathsep) if part]
    if hook not in parts:
        os.environ["PYTHONPATH"] = os.pathsep.join([hook, *parts])
PY
  cat > "$COV_TMP/coveragerc" <<EOF
[run]
branch = True
source =
    tools
    scripts
omit =
    tests/*
parallel = True
relative_files = True
data_file = $EVIDENCE_DIR/.coverage
EOF
  set +e
  ( cd "$TARGET_ROOT" && TZ=UTC PYTHONDONTWRITEBYTECODE=1 \
      COVERAGE_FILE="$EVIDENCE_DIR/.coverage" \
      COVERAGE_RCFILE="$COV_TMP/coveragerc" \
      COVERAGE_SUBPROCESS_RC="$COV_TMP/coveragerc" \
      COVERAGE_SUBPROCESS_HOOK="$COV_TMP/hook" \
      PYTHONPATH="$COV_TMP/plugin${PYTHONPATH:+:$PYTHONPATH}" \
      "${PY_CMD[@]}" -m coverage run --branch --source=tools,scripts --omit='tests/*' \
      -m pytest -q -p no:cacheprovider -p coverage_subprocess_plugin ) > "$EVIDENCE_DIR/pytest.log" 2>&1
  test_rc=$?
  printf '%s\n' "$test_rc" > "$EVIDENCE_DIR/test-exit-code.txt"
  ( cd "$TARGET_ROOT" && COVERAGE_FILE="$EVIDENCE_DIR/.coverage" \
      "${PY_CMD[@]}" -m coverage combine --rcfile="$COV_TMP/coveragerc" ) \
      > "$EVIDENCE_DIR/coverage-combine.log" 2>&1
  combine_rc=$?
  if [ "$combine_rc" -eq 0 ]; then
    ( cd "$TARGET_ROOT" && COVERAGE_FILE="$EVIDENCE_DIR/.coverage" \
        "${PY_CMD[@]}" -m coverage json --rcfile="$COV_TMP/coveragerc" -o "$EVIDENCE_DIR/coverage.json" ) \
        > "$EVIDENCE_DIR/coverage-json.stdout" 2> "$EVIDENCE_DIR/coverage-json.stderr"
    coverage_json_rc=$?
  else
    coverage_json_rc=$combine_rc
  fi
  set -e
  rm -f "$EVIDENCE_DIR"/.coverage.*
  printf '%s\n' "$combine_rc" > "$EVIDENCE_DIR/coverage-combine.exit"
  printf '%s\n' "$coverage_json_rc" > "$EVIDENCE_DIR/coverage-json.exit"
  cleanup_cov_tmp
  trap - EXIT

  if [ "$coverage_json_rc" -eq 0 ] && [ -f "$EVIDENCE_DIR/coverage.json" ]; then
    local cov_args=(
      --report coverage.json
      --project-id alpha-wiki-creator
      --repository-id alpha-wiki-creator
      --source-sha "$CANDIDATE_SHA"
      --pipeline-id "$PIPELINE_ID"
      --test-suite pytest-full
      --observed-at "$OBSERVED_AT"
      --policy "$CODE_ROOT/quality/coverage-policy.json"
      --artifact-ref coverage.json
      --evidence-ref coverage-receipt.json
      --output coverage-receipt.json
    )
    if [ -n "$BASELINE_SHA" ] && git -C "$TARGET_ROOT" cat-file -e "${BASELINE_SHA}^{commit}" 2>/dev/null; then
      : > "$EVIDENCE_DIR/changed-source.diff"
      git -C "$TARGET_ROOT" diff --unified=0 --no-color --no-ext-diff --no-renames "$BASELINE_SHA" "$CANDIDATE_SHA" -- ':(glob)tools/**/*.py' ':(glob)scripts/**/*.py' > "$EVIDENCE_DIR/changed-source.diff" || true
      cov_args+=(--unified-diff changed-source.diff)
    fi
    set +e
    ( cd "$EVIDENCE_DIR" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.coverage_governance "${cov_args[@]}" ) \
      > "$EVIDENCE_DIR/coverage-receipt.stdout" 2> "$EVIDENCE_DIR/coverage-receipt.stderr"
    printf '%s\n' "$?" > "$EVIDENCE_DIR/coverage-receipt.exit"
    set -e
  fi

  echo "[collect] real validators"
  local canon_args=(validate --repo "$TARGET_ROOT" --project-id alpha-wiki-creator --repository-id alpha-wiki-creator --observed-at "$OBSERVED_AT")
  local arch_args=(validate --repo "$TARGET_ROOT" --observed-at "$OBSERVED_AT" --out "$EVIDENCE_DIR/architecture.json")
  local arch_profile="$TARGET_ROOT/architecture/profile.json"
  if [ ! -f "$arch_profile" ]; then
    arch_profile="$CODE_ROOT/tests/fixtures/architecture_governance/alphadev-profile.json"
  fi
  arch_args+=(--profile "$arch_profile")
  if [ -n "$BASELINE_SHA" ] && git -C "$TARGET_ROOT" cat-file -e "${BASELINE_SHA}^{commit}" 2>/dev/null; then
    canon_args+=(--baseline-sha "$BASELINE_SHA")
    arch_args+=(--baseline-sha "$BASELINE_SHA")
  fi
  local db_baseline="${BASELINE_SHA:-$CANDIDATE_SHA}"
  set +e
  ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.canon_registry "${canon_args[@]}" ) \
    > "$EVIDENCE_DIR/canon.json" 2> "$EVIDENCE_DIR/canon.stderr"; echo $? > "$EVIDENCE_DIR/canon.exit"
  ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.module_architecture check \
      --root "$TARGET_ROOT" --policy "$TARGET_ROOT/architecture/module-boundaries.json" \
      --baseline "$TARGET_ROOT/architecture/dependency-baseline.json" \
      --observed-at "$OBSERVED_AT" --json --receipt-out "$EVIDENCE_DIR/module.json" ) \
    > "$EVIDENCE_DIR/module.stdout" 2> "$EVIDENCE_DIR/module.stderr"; echo $? > "$EVIDENCE_DIR/module.exit"
  ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.architecture_governance "${arch_args[@]}" ) \
    > "$EVIDENCE_DIR/architecture.stdout" 2> "$EVIDENCE_DIR/architecture.stderr"; echo $? > "$EVIDENCE_DIR/architecture.exit"
  ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.data_boundaries validate \
      --root "$TARGET_ROOT" --source-sha "$CANDIDATE_SHA" --baseline-sha "$db_baseline" \
      --output "$EVIDENCE_DIR/data-boundaries.json" ) \
    > "$EVIDENCE_DIR/data-boundaries.stdout" 2> "$EVIDENCE_DIR/data-boundaries.stderr"; echo $? > "$EVIDENCE_DIR/data-boundaries.exit"
  if [ -n "$BASELINE_SHA" ] && git -C "$TARGET_ROOT" cat-file -e "${BASELINE_SHA}^{commit}" 2>/dev/null; then
    rm -f "$EVIDENCE_DIR/.contract-compatibility.json.tmp"
    ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.canon_registry diff-repo \
        --repo "$TARGET_ROOT" --baseline-sha "$BASELINE_SHA" --candidate-sha "$CANDIDATE_SHA" \
        --project-id alpha-wiki-creator --repository-id alpha-wiki-creator \
        --observed-at "$OBSERVED_AT" --environment ci \
        --output "$EVIDENCE_DIR/.contract-compatibility.json.tmp" ) \
      > "$EVIDENCE_DIR/contract-compatibility.stdout" 2> "$EVIDENCE_DIR/contract-compatibility.stderr"
    echo $? > "$EVIDENCE_DIR/contract-compatibility.exit"
    if [ -s "$EVIDENCE_DIR/.contract-compatibility.json.tmp" ]; then
      mv "$EVIDENCE_DIR/.contract-compatibility.json.tmp" "$EVIDENCE_DIR/contract-compatibility.json"
    else
      rm -f "$EVIDENCE_DIR/.contract-compatibility.json.tmp"
    fi
  fi
  set -e

  # Curated offline critical-invariant and contract pytest producers (parity
  # with governance.yml). test-exit-code.txt keeps the full pytest run code.
  echo "[collect] curated invariant and contract producers"
  local -a producer_ts_args=()
  if [ "$OBSERVED_AT_EXPLICIT" -eq 1 ]; then producer_ts_args=(--observed-at "$OBSERVED_AT"); fi
  set +e
  ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.release_evidence invariants \
      --repo-root "$TARGET_ROOT" --source-sha "$CANDIDATE_SHA" --candidate-sha "$CANDIDATE_SHA" \
      --python "$PYTHON_CMD" ${producer_ts_args[@]+"${producer_ts_args[@]}"} \
      --output "$EVIDENCE_DIR/critical-invariants.json" ) \
    > "$EVIDENCE_DIR/critical-invariants.stdout" 2> "$EVIDENCE_DIR/critical-invariants.stderr"
  printf '%s\n' "$?" > "$EVIDENCE_DIR/critical-invariants.exit"
  ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.release_evidence contract-tests \
      --repo-root "$TARGET_ROOT" --source-sha "$CANDIDATE_SHA" --candidate-sha "$CANDIDATE_SHA" \
      --python "$PYTHON_CMD" ${producer_ts_args[@]+"${producer_ts_args[@]}"} \
      --output "$EVIDENCE_DIR/contract-tests.json" ) \
    > "$EVIDENCE_DIR/contract-tests.stdout" 2> "$EVIDENCE_DIR/contract-tests.stderr"
  printf '%s\n' "$?" > "$EVIDENCE_DIR/contract-tests.exit"

  # External review bundle import (verify-then-copy; nothing self-signed).
  if [ -n "$REVIEW_BUNDLE_DIR" ]; then
    local -a impl_args=()
    local iid
    for iid in ${IMPLEMENTER_IDS[@]+"${IMPLEMENTER_IDS[@]}"}; do impl_args+=(--implementer-id "$iid"); done
    ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.release_evidence import-review \
        --bundle-dir "$REVIEW_BUNDLE_DIR" --repo-root "$TARGET_ROOT" --candidate-sha "$CANDIDATE_SHA" \
        --dest-dir "$EVIDENCE_DIR/imported-review" \
        --rejection-report "$LEDGER_DIR/review-import-rejection.json" \
        ${impl_args[@]+"${impl_args[@]}"} ${producer_ts_args[@]+"${producer_ts_args[@]}"} ) \
      > "$LEDGER_DIR/import-review.stdout" 2> "$LEDGER_DIR/import-review.stderr"
    local import_rc=$?
    printf '%s\n' "$import_rc" > "$LEDGER_DIR/import-review.exit"
    printf '[collect] import-review exit=%s (rejections: %s)\n' "$import_rc" "$LEDGER_DIR/review-import-rejection.json"
  fi

  # Opt-in release-only producers (local default OFF).
  if [ "$COLLECT_RELEASE_EVIDENCE" -eq 1 ]; then
    local image_ref="agent-factory-candidate:$CANDIDATE_SHA"
    local build_image_rc image_digest route_name
    ( cd "$TARGET_ROOT" && docker build \
        --build-arg "SOURCE_SHA=$CANDIDATE_SHA" \
        --label "org.opencontainers.image.revision=$CANDIDATE_SHA" \
        -t "$image_ref" -f factory/Dockerfile . ) \
      > "$EVIDENCE_DIR/runtime-image-build.log" 2>&1
    build_image_rc=$?
    printf '%s\n' "$build_image_rc" > "$EVIDENCE_DIR/runtime-image-build.exit"
    image_digest=""
    if [ "$build_image_rc" -eq 0 ]; then
      image_digest="$(docker image inspect --format '{{.Id}}' "$image_ref" 2>/dev/null || true)"
    fi
    ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.release_evidence runtime-identity \
        --repo-root "$TARGET_ROOT" --candidate-sha "$CANDIDATE_SHA" \
        --image "$image_ref" --digest "${image_digest:-UNAVAILABLE}" \
        --provenance local_ci_build --build-label-sha "$CANDIDATE_SHA" \
        --output "$EVIDENCE_DIR/runtime-identity.json" ) \
      > "$EVIDENCE_DIR/runtime-identity.stdout" 2> "$EVIDENCE_DIR/runtime-identity.stderr"
    printf '%s\n' "$?" > "$EVIDENCE_DIR/runtime-identity.exit"
    route_name="${RELEASE_ROUTE:-tag:alphadev-release-*}"
    local -a route_args=(
      --repo-root "$TARGET_ROOT" --candidate-sha "$CANDIDATE_SHA" --route "$route_name"
      --output "$EVIDENCE_DIR/release-route.json"
    )
    if [ -n "$API_REPO" ]; then route_args+=(--api-repo "$API_REPO"); fi
    local pe
    for pe in ${PROTECTION_EVIDENCE_FILES[@]+"${PROTECTION_EVIDENCE_FILES[@]}"}; do route_args+=(--protection-evidence "$pe"); done
    ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.release_evidence release-route "${route_args[@]}" ) \
      > "$EVIDENCE_DIR/release-route.stdout" 2> "$EVIDENCE_DIR/release-route.stderr"
    printf '%s\n' "$?" > "$EVIDENCE_DIR/release-route.exit"
  fi
  set -e

  # Refresh observed-at.txt AFTER producers so no receipt timestamp exceeds
  # ledger --observed-at (unless caller pinned an explicit --observed-at above).
  if [ "$OBSERVED_AT_EXPLICIT" -eq 0 ]; then
    OBSERVED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  fi
  printf '%s\n' "$OBSERVED_AT" > "$EVIDENCE_DIR/observed-at.txt"

  TEST_RC="$test_rc" OBSERVED_AT="$OBSERVED_AT" CANDIDATE_SHA="$CANDIDATE_SHA" BASELINE_SHA="${BASELINE_SHA:-}" \
    EVIDENCE_DIR="$EVIDENCE_DIR" "${PY_CMD[@]}" - <<'PY'
import json
import os
from pathlib import Path

status = "PASS" if os.environ["TEST_RC"] == "0" else "FAIL"
payload = {
    "schema": "alphadev.ci-evidence/1",
    "gate_id": "targeted-tests",
    "status": status,
    "source_sha": os.environ["CANDIDATE_SHA"],
    "observed_at_utc": os.environ["OBSERVED_AT"],
    "environment": "ci",
    "evidence_refs": ["coverage-receipt.json"],
    "checks": [
        {
            "id": "pytest-full",
            "status": status,
            "exit_code": int(os.environ["TEST_RC"]),
        }
    ],
}
if os.environ.get("BASELINE_SHA"):
    payload["baseline_sha"] = os.environ["BASELINE_SHA"]
Path(os.environ["EVIDENCE_DIR"], "targeted-tests.json").write_text(
    json.dumps(payload, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)
PY
  printf '[collect] wrote evidence to %s\n' "$EVIDENCE_DIR"
}

evaluate_profiles() {
  [ -n "$EVIDENCE_DIR" ] || die "--evidence-dir is required for evaluate"
  local py_path="$CODE_ROOT${PYTHONPATH:+:$PYTHONPATH}"
  local profiles=()
  case "$PROFILE" in
    all) profiles=(fast-mr full-qa release) ;;
    *) profiles=("$PROFILE") ;;
  esac
  local overall_rc=0
  for prof in "${profiles[@]}"; do
    local out="$LEDGER_DIR/$prof-ledger.json"
    local args=(
      --repo-root "$TARGET_ROOT"
      --profile "$prof"
      --environment ci
      --candidate-sha "$CANDIDATE_SHA"
      --observed-at "$OBSERVED_AT"
      --evidence "$EVIDENCE_DIR"
      --output "$out"
    )
    if [ -n "$BASELINE_SHA" ]; then
      args+=(--baseline-sha "$BASELINE_SHA")
    fi
    if [ -n "$CONFIG_PATH" ]; then
      args+=(--config "$CONFIG_PATH")
    elif [ -f "$TARGET_ROOT/ci/governance-gates.json" ]; then
      args+=(--config "$TARGET_ROOT/ci/governance-gates.json")
    fi
    if [ "$prof" = "release" ]; then
      local prior
      for prior in "$LEDGER_DIR/fast-mr-ledger.json" "$LEDGER_DIR/full-qa-ledger.json"; do
        if [ -f "$prior" ]; then
          args+=(--prior-ledger "$prior")
        fi
      done
    fi
    local rc
    set +e
    ( cd "$CODE_ROOT" && PYTHONPATH="$py_path" "${PY_CMD[@]}" -m tools.ci_governance evaluate "${args[@]}" ) \
      > "$LEDGER_DIR/$prof-evaluate.stdout" 2> "$LEDGER_DIR/$prof-evaluate.stderr"
    rc=$?
    set -e
    if [ "$rc" -ne 0 ]; then overall_rc=1; fi
    if [ -f "$out" ]; then
      GOV_LEDGER="$out" GOV_PROFILE="$prof" GOV_RC="$rc" "${PY_CMD[@]}" - <<'PY'
import json
import os
from pathlib import Path

ledger = json.loads(Path(os.environ["GOV_LEDGER"]).read_text(encoding="utf-8"))
summary = ledger.get("summary", {})
print(
    f"[evaluate] {os.environ['GOV_PROFILE']}: verdict={ledger.get('verdict')} "
    f"exit={os.environ['GOV_RC']} "
    f"required={summary.get('required_passed', 0)}/{summary.get('required_total', 0)} PASS, "
    f"failed={summary.get('required_failed', 0)}, not_run={summary.get('required_not_run', 0)}, "
    f"reused={summary.get('reused_gates', 0)} -> {os.environ['GOV_LEDGER']}"
)
PY
    else
      echo "[evaluate] $prof: no ledger written (exit $rc)" >&2
    fi
  done
  return "$overall_rc"
}

case "$COMMAND" in
  validate)
    validate_structure
    ;;
  collect)
    resolve_common
    collect_evidence
    ;;
  evaluate)
    resolve_common
    evaluate_profiles
    ;;
  all)
    resolve_common
    collect_evidence
    evaluate_profiles
    ;;
esac

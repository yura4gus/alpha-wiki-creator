# AD-08A Independent QA Review — R1 Package Release Candidate

## Verdict: `REJECTED`

**Candidate `1b00dcd09a507060e85b76c981d2ad42205dad69` is NOT approved for R1 package release/tag at this SHA.**

Independent verification confirmed three separate, reproducible high-severity blocking defects (F-AD08A-001, F-AD08A-002, F-AD08A-003):

1. **Stale prompt-registry pin after `0.9.0` version bump** (`references/prompts/registry.json` still pins pre-bump `pyproject.toml` sha256): `tools.prompt_library verify` exits **1** (`FAIL`), full root pytest fails **4 tests** from this cause, and Factory context builder marks the `test` stage prompt bundle `verification='FAIL'` (`status='INVALID'`, stale provenance).
2. **Python 3.12 test monkeypatch defect causes pytest `INTERNALERROR`**: `test_catalog_self_check_errors_and_scan_edges` monkeypatches global `pathlib.Path.stat` with an incompatible lambda. It passes on local Python 3.14.4 only because Python 3.14 `Path.is_file` bypasses `Path.stat`, but on Python 3.12 (`requires-python >=3.12` and `plugin-ci` Python `3.12`) it fails inside the test (`AttributeError` on `st_mode`) and then triggers `INTERNALERROR` (`TypeError` on `follow_symlinks`) that aborts the session before fixture teardown. **Hosted CI run `52856363517` on exact candidate `1b00dcd` already FAILED (`conclusion: failure`) for this exact reason** in job `test` (jobs `factory` and `openflowkit` succeeded).
3. **Hardcoded wall-clock timestamp time-bomb in `ImportReviewTests`**: `OBSERVED = '2026-12-30T12:00:00Z'` is checked against real `datetime.now(utc)` with 24h `max_age_seconds` because `test_happy_path...` omits `now`/`--now`. From `2026-12-31T12:00:00Z` onward it deterministically fails (`review-report-freshness` stale). Observed both in full root run and in isolated `ImportReviewTests` run.

Fixing only what hosted CI shows (F-AD08A-002) is NOT sufficient: CI aborts at test index **274** and never reaches `test_factory_context_integration.py` (~index 1057), `test_prompt_library.py` or `test_release_evidence.py`, which fail for F-AD08A-001 and F-AD08A-003 regardless of Python version. All three must be fixed in a **new commit (new candidate SHA)**, followed by full local + hosted CI verification and a **new independent QA review on that new SHA**.

---

## Review Identity and Scope

- **Verdict:** `REJECTED`
- **Candidate SHA (tested HEAD, unchanged):** `1b00dcd09a507060e85b76c981d2ad42205dad69`
- **Source SHA:** `1b00dcd09a507060e85b76c981d2ad42205dad69`
- **Release scope:** `R1_PACKAGE_RELEASE_CANDIDATE` — Alpha-Wiki plugin `0.9.0`, `agent-factory` `0.2.0` (`temporal-agent-kit[ui]==0.17.0`)
- **Reviewer:** `ad08a-independent-qa-ses_d36d81272ffe`
- **Reviewer session ID:** `ses_d36d81272ffe3T5VJugcYy3v65`
- **Independent (`independent`):** `true` (fresh session, detached review worktree, no code edits/commits/pushes/tags/X-Plan writes; implementer session IDs listed in JSON and disjoint from reviewer)
- **Observed at (UTC):** `2026-12-31T12:18:30Z`
- **CONTROLLED_OPERATIONAL_READY:** `false`

## Explicit Non-Claims

- R2 Railway deployed runtime NOT certified (image 4a7d018 unchanged)
- Platform release profile (alphadev-release-* tag gates, rulesets and release-bom) NOT certified by R1 review
- R3 operational acceptance / CONTROLLED_OPERATIONAL_READY NOT achieved (Harness2 Vault auth, benchmark model runs, live DSN, accepted real tasks open)
- CONTROLLED_OPERATIONAL_READY = false
- GitHub tag push / release publication NOT performed

## Blocking Findings (Release Blockers)

### F-AD08A-001 — Stale prompt-registry SHA-256 pin for pyproject.toml after 0.9.0 version bump breaks prompt verification, Factory test-stage context binding, and 4 root tests

- **Severity / blocking / resolved:** `high` / `true` / `false`
- **Requirement:** Candidate release scope requires full root pytest exit_code == 0 with failures == 0 and errors == 0, and deterministic prompt registry source pins matching pinned files (prompt_library verify).
- **Observed failure (measured):** Commit db608bc bumped pyproject.toml version 0.8.2 -> 0.9.0, changing pyproject.toml sha256 from 93b1d06c18633021080ca2bdf55b279ddf4968bb3169047268b5d7b909b695ef to 189e2ee39ac4b21df71d3e9c303b740e5da3fffafb0e74000bfb733e2746f523, without updating the support pin in references/prompts/registry.json:360 (stage 'test' supports entry for pyproject.toml). 1) Deterministic CLI `python -m tools.prompt_library verify` exits 1 with status=FAIL (stages_ok=7/8, stage 'test' FAIL: 'support pyproject.toml: CHANGED (expected 93b1d06c..., actual 189e2ee...)', detail 'source hash differs from registry (stale provenance)'). 2) Full root pytest at 1b00dcd exits 1 (5 failed, 1580 passed, 2 skipped overall); 4 of the 5 failures are caused by this stale pin: tests/unit/test_factory_context_integration.py::FactoryContextIntegrationTests::test_real_current_repo_binding_and_build_context_record_every_surface (line 383; also reproduced in isolated file run rc=1, 1 failed 4 passed), tests/unit/test_prompt_library.py::test_all_registry_sources_verify_and_hashes_match (line 112), tests/unit/test_prompt_library.py::test_no_secrets_or_absolute_paths_in_metadata_and_output (line 300), tests/unit/test_prompt_library.py::test_stale_source_detection_and_resolve_rejection (baseline assert at line 323 fails before test mutation). 3) Functional (non-test-only) impact: factory/src/agent_factory/governance_context.py _prompt_source_ref compares pinned blob sha256 to registry expected sha256 (lines 559-566) and marks support:pyproject.toml status='INVALID', freshness='STALE', authoritative=False, so the 'test' stage prompt bundle is built with status='INVALID' and verification='FAIL' (lines 765-775) for candidate base SHA.
- **Affected step:** Root full pytest; prompt_library verify; Factory build_context prompt registry verification for test stage at candidate SHA; full-coverage / targeted-tests governance gates on re-run.
- **Corrective action:** Update references/prompts/registry.json test-stage support entry for pyproject.toml sha256 from 93b1d06c18633021080ca2bdf55b279ddf4968bb3169047268b5d7b909b695ef to the actual new pyproject.toml sha256 189e2ee39ac4b21df71d3e9c303b740e5da3fffafb0e74000bfb733e2746f523 (1-line data pin refresh; do NOT edit frozen tests/unit/test_prompt_library.py, which passes unchanged once the pin is current). Exact change is included in remediation_simulation.patch_text. Commit on a new commit (changes candidate SHA), then re-run prompt_library verify and full root pytest and obtain a fresh independent review bound to the new SHA. Note: if any later commit touches pyproject.toml again (or any other registry-pinned file such as governance.yml/AGENTS.md/docs), re-verify `python -m tools.prompt_library verify` before tagging.
- **Repo evidence refs:** `references/prompts/registry.json`, `pyproject.toml`, `tests/unit/test_prompt_library.py`, `tests/unit/test_factory_context_integration.py`, `factory/src/agent_factory/governance_context.py`

### F-AD08A-002 — Python 3.12 incompatibility in test_catalog_self_check_errors_and_scan_edges Path.stat monkeypatch aborts root pytest with INTERNALERROR (hosted plugin-ci test job FAILED)

- **Severity / blocking / resolved:** `high` / `true` / `false`
- **Requirement:** pyproject.toml declares requires-python >=3.12 and .github/workflows/plugin-ci.yml test job runs on Python 3.12 (`uv run pytest --cov=tools --cov=scripts --cov-report=term-missing`); candidate must pass its CI Python test suite.
- **Observed failure (measured):** tests/unit/test_ad03c_wave2_service_topology.py:1346 monkeypatches global pathlib.Path.stat (st.Path is pathlib.Path) with `lambda self: SimpleNamespace(st_size=2 * 1024 * 1024) if self.name == "big.py" else original_stat(self)` (accepts no keyword args and returns SimpleNamespace lacking st_mode). On Python 3.12, Path.is_file() executes `S_ISREG(self.stat().st_mode)` (lib/python3.12/pathlib.py line 892), raising `AttributeError: 'types.SimpleNamespace' object has no attribute 'st_mode'` at tools/service_topology.py:985 (`if not path.is_file()` in _factory_contract_ids) from test line 1354 (confirmed by direct isolated test-body invocation on Python 3.12.13). Pytest then crashes with INTERNALERROR while formatting the failure report because Path.exists() calls `self.stat(follow_symlinks=follow_symlinks)` against the lambda -> `TypeError: <lambda>() got an unexpected keyword argument 'follow_symlinks'`. Because makereport aborts before fixture teardown, Path.stat remains monkeypatched and pytest_sessionfinish (cleanup_dead_symlinks -> is_symlink -> lstat -> self.stat(follow_symlinks=False)) raises TypeError again, exiting 1. Independent local repro on Python 3.12.13 (factory/.venv interpreter): exit_code=1, INTERNALERROR (py312-catalog-monkeypatch-repro). The same test PASSES on Python 3.14.4 only because Python 3.14 Path.is_file uses `os.path.isfile(self)` (bypassing Path.stat) — verified by direct test-body run on 3.14.4 ('TEST BODY PASSED on 3.14.4'). Hosted CI confirmation: run 52856363517 at headSha 1b00dcd09a507060e85b76c981d2ad42205dad69 completed with status='completed', conclusion='failure'. Job 'test' (Python 3.12.16, ubuntu-latest) failed with IDENTICAL TypeError follow_symlinks traces in _format_failed_longrepr and cleanup_dead_symlinks/cleanup_numbered_dir after exactly 274 passing dots (72+72+72+58 = 274, test indices 0..273), aborting at 0-based index 274 = test_catalog_self_check_errors_and_scan_edges. Jobs 'factory' and 'openflowkit' succeeded (conclusion='success'). Critical sequencing note: because Python 3.12 CI aborts at index 274, hosted CI never executed test_factory_context_integration.py (index ~1057), test_prompt_library.py or test_release_evidence.py — F-AD08A-001 and F-AD08A-003 still fail independently once F-AD08A-002 is fixed.
- **Affected step:** Hosted plugin-ci job `test` (Python 3.12); any root pytest / coverage run on Python 3.12 (supported minimum Python and CI interpreter).
- **Corrective action:** In non-frozen test file tests/unit/test_ad03c_wave2_service_topology.py (introduced in 1a238e5, NOT among the 71 frozen tests of dbbcb71), replace the lambda at line 1346 with a signature- and contract-compatible fake that accepts (*args, **kwargs), delegates to original_stat(self, *args, **kwargs) and returns an object that also preserves st_mode (SimpleNamespace(st_size=2 * 1024 * 1024, st_mode=real.st_mode) for big.py, real stat result otherwise). Exact replacement in remediation_simulation.patch_text. Verified on Python 3.12.13 (full file test_ad03c_wave2_service_topology.py passes, exit 0) and Python 3.14.4. Push to a new commit and confirm hosted plugin-ci job `test` completes without INTERNALERROR (and reaches test_release_evidence / test_factory_context_integration green after F-AD08A-001 and F-AD08A-003 are fixed too).
- **Repo evidence refs:** `tests/unit/test_ad03c_wave2_service_topology.py`, `tools/service_topology.py`, `.github/workflows/plugin-ci.yml`

### F-AD08A-003 — Wall-clock time-bomb fixture in ImportReviewTests expired at 2026-12-31T12:00:00Z (hardcoded OBSERVED checked against real wall clock)

- **Severity / blocking / resolved:** `high` / `true` / `false`
- **Requirement:** Root pytest suite must pass deterministically with failures == 0 and errors == 0 regardless of wall-clock execution date/time.
- **Observed failure (measured):** tests/unit/test_release_evidence.py:35 hardcodes `OBSERVED = "2026-12-30T12:00:00Z"`, which _make_bom_and_review (line 154) writes as review report `observed_at`. `ImportReviewTests.test_happy_path_writes_exact_two_verified_receipts_and_passes_ci_governance` calls `self._run_import()` without `now` (line 605) and calls `release_evidence.main(['import-review', ...])` without `--now` (line 654). In tools/release_evidence.py (lines 838-839), verify_review_bundle checks review report observed_at freshness with `now_dt = _parse_ts(now) if now is not None else datetime.now(timezone.utc)` and `max_age_seconds=86400` (24h). Therefore from real UTC time 2026-12-31T12:00:00Z onward this committed test ALWAYS fails deterministically with `review-report-freshness: review report timestamp missing/stale/future: '2026-12-30T12:00:00Z'` (at reproduction clock 2026-12-31T12:10:44Z diff was 87044.0s > 86400s). It failed in full root pytest at 1b00dcd (1 of the 5 failures) AND in an isolated ImportReviewTests run at current clock (`1 failed, 6 passed, 19 deselected, 17 subtests passed in 4.45s`, exit_code=1, JUnit tests=24 failures=1 errors=0 skipped=0 session time 4.452s; -k selects 7 test methods + subtests). This is NOT merely a transient artifact of the host laptop sleeping during our full root run: host clock is genuinely at 2026-12-31 >12:00 UTC and any run after that timestamp fails. Other 6 ImportReviewTests methods already pass `now` explicitly (e.g. line 926 `now=OBSERVED`) or otherwise pass; file was added in 4e5a3b4 and is NOT among the 71 frozen dbbcb71 tests.
- **Affected step:** Root full pytest (tests/unit/test_release_evidence.py) and local full-coverage / test gates on any run after 2026-12-31T12:00:00Z; also blocks CI once Python 3.12 INTERNALERROR (F-AD08A-002) is fixed.
- **Corrective action:** In non-frozen tests/unit/test_release_evidence.py bind the fixture clock for non-expiry cases: (a) add `now=OBSERVED` to default kwargs dict in `ImportReviewTests._run_import` (placed before `kwargs.update(overrides)` so explicit `now=...` overrides in boundary tests still win); (b) add `"--now", OBSERVED` to the `release_evidence.main([...])` `import-review` argv in `test_happy_path...`. Exact diff in remediation_simulation.patch_text. Verified on scratch copy: full tests/unit/test_release_evidence.py passes at real clock 2026-12-31T12:2xZ on both Python 3.14.4 and Python 3.12.13.
- **Repo evidence refs:** `tests/unit/test_release_evidence.py`, `tools/release_evidence.py`

## Test & Gate Results (Independent Runs at Exact `1b00dcd`)

Path legend: `<rw>` = review worktree `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/ad08a-review-worktree`, `<tmp>` = scratch directory `/private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/ad08a-review-tmp`. Commands used `PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`, `FACTORY_LIVE_*` unset, explicit `PYTHONPATH` into `<rw>`, and `--junitxml`/`--work-dir`/`--json-output` outside `<rw>`. Note: FAIL rows below are real failures of the candidate and intentionally have `status: FAIL` on a `REJECTED` verdict.

| Check ID | Exit | Duration (s) | Status | Measured result (summary) |
|---|---:|---:|---|---|
| `provenance-git-integrity` | 0 | 1.189 | PASS | HEAD 1b00dcd09a507060e85b76c981d2ad42205dad69, clean porcelain, ancestors ['efa2b3fb79935739cbaf6d86c0ff22e5fb4ebc8b', '2d94ce064b3f5f3fef48493a1ed96112dd07e4bf'], remote integration=1b00dcd09a507060e85b76c981d2ad42205dad69, PR#10 branch=2d94ce064b3f5f3fef48493a1ed96112dd07e4bf, tag v0.9.0 absent |
| `no-threshold-exclusion-test-weakening` | 0 | 0.331 | PASS | frozen 71 tests missing=[] changed=[]; coverage policy unchanged since 97b37ad; thresholds {'branch_minimum': 75, 'changed_lines_minimum': 90, 'line_minimum': 80, 'regression_allowed': False}; critical {'branch_minimum': 85, 'changed_lines_minimum': 95, 'line_minimum': 90, 'regression_allowed': False}; ci_governance/acceptance diff empty; gates 7/9/12; governance release tags ['alphadev-release-*'] |
| `version-metadata-changelog-readme` | 0 | 0.038 | PASS | plugin 0.9.0, marketplace ['0.9.0'], factory 0.2.0, harness ['temporal-agent-kit[ui]==0.17.0'], CHANGELOG 0.9.0 + history OK, README no dead tag link |
| `uv-lock-check-root` | 0 | 0.097 | PASS | [stderr] Using CPython 3.14.4 Resolved 14 packages in 19ms |
| `uv-lock-check-factory` | 0 | 0.024 | PASS | [stderr] Using CPython 3.14.4 Resolved 71 packages in 5ms |
| `document-worker-check` | 0 | 0.319 | PASS | PASS document governance |
| `document-worker-check-base-head3` | 0 | 0.189 | PASS | PASS document governance |
| `module-architecture-check` | 0 | 4.283 | PASS | {"status": "PASS", "violations": [], "summary": {"baseline_violation_count": 0, "context_cycle_count": 0, "entrypoint_count": 69, "external_dependency_count": 14, "external_import_occurrences": 99, "file_count": 118, "internal_import_occurrences": 607, "module_count": 118, "module_cycle_count": 0, "module_edge_count": 200, "new_violation_count": 0, "package_count": 5, "resolved_violation_count": 0, "scope_roots": ["tools", "scripts", "factory/src"], "stdlib_dependency_count": 49, "total_lines": 108004, "unchanged_violation_count": 0, "unresolved_internal_import_count": 0, "violation_count":... |
| `architecture-governance-validate` | 0 | 1.51 | PASS | {"status": "PASS", "violations": []} |
| `solid-governance-check` | 0 | 3.102 | PASS | {"status": "PASS", "checks": [{"detail": "source_sha=1b00dcd09a507060e85b76c981d2ad42205dad69 state=clean dirty_entry_count=0", "id": "provenance", "status": "PASS"}, {"detail": "architecture_governance raw status=PASS; 0 new errors; 0 baselined debt item(s)", "id": "architecture_policy", "status": "PASS"}, {"detail": "no Python Protocol/ABC port interface classes found in configured port layer", "id": "solid_isp_interfaces", "status": "SKIPPED"}, {"detail": "no Python port interfaces found; adapter registration/coverage not applicable", "id": "solid_adapter_contracts_static", "status": "SK... |
| `project-standard-validate` | 0 | 0.253 | PASS | {"status": "PASS", "manifest_status": "MATCH", "findings": 0, "warnings": 0} |
| `claude-plugin-validate` | 0 | 0.932 | PASS | Validating marketplace manifest: /private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/ad08a-review-worktree/.claude-plugin/marketplace.json  Plugin directory checks for /private/var/folders/y8/615f29r920b7rjkmk6lz6lfh0000gn/T/opencode/ad08a-review-worktree. The plugin directory is the catalog that plugins are submitted to; this is a subset of what it runs.  ⚠ Found 1 plugin directory warning:    ❯ .claude-plugin/plugin.json icon: No icon (ICON_MISSING). No icon found in the plugin. The validator looked for `icon` in plugin.json and for a file at .claude-plugin/icon.png or .svg,... |
| `release-audit` | 0 | 0.135 | PASS | # Alpha-Wiki Release Audit  - Verdict: READY - Pass: 8 - Warn: 0 - Fail: 0  ## Gates  - PASS `skill-command-surface`: 16 skills and commands present - PASS `deterministic-tools`: 25 release-critical tools present - PASS `release-docs`: core release docs and compatibility matrix exist - PASS `packaging`: quickstart and changelog exist - PASS `fresh-install-smoke`: recorded in docs/release-smoke-2026-12-30.md (version 0.9.0; Source SHA db608bc7dedf8f3c7f5ff512dca0c5380162b84e verified as commit object and ancestor of HEAD) - PASS `version-metadata`: version 0.9.0 metadata and changelog are al... |
| `factory-sod-cancel-replay-suites` | 0 | 179.767 | PASS | JUnit tests=74 failures=0 errors=0 skipped=1; exit=0; tail: .............................................................s.......... [ 97%] ..                                                                       [100%] 73 passed, 1 skipped in 178.90s (0:02:58) |
| `factory-full-offline-suite` | 0 | 225.437 | PASS | JUnit tests=280 failures=0 errors=0 skipped=16; summary='264 passed, 16 skipped in 223.85s (0:03:43)' (expected 264 passed, 16 skipped matched) |
| `factory-sod-source-spotcheck` | 0 | 0.044 | PASS | {"workflow_ast_file_io_calls": [], "author_identity_fields": ["agent_id", "session_id", "run_id"], "role_id_excluded_from_author_keys": true, "policy_loaded_via_execute_activity_load_role_policy_activity": true, "sod_patch_id": "ad04b-sod-enforcement-v1", "v8_role_mode_requires_session_or_non_adapter_actor": true, "decision_exact_candidate_sha_and_author_independence": true, "single_use_decision_enforced": true, "candidate_change_invalidation_enforced": true, "audit_receipts": ["review_audit", "approval_audit"]} |
| `root-full-pytest-offline` | 1 | 1108.423 | FAIL | JUnit tests=1701 failures=5 errors=0 skipped=2; terminal: 5 failed, 1580 passed, 2 skipped, 1 warning, 114 subtests passed in 1108.53s (0:18:28) |
| `prompt-library-verify` | 1 | 0.071 | FAIL | {"status": "FAIL", "ok": false, "issues": ["test: support pyproject.toml: CHANGED (expected 93b1d06c18633021080ca2bdf55b279ddf4968bb3169047268b5d7b909b695ef, actual 189e2ee39ac4b21df71d3e9c303b740e5da3fffafb0e74000bfb733e2746f523)"], "stages_ok": 7, "stages_total": 8} |
| `fci-prompt-registry-repro-isolated` | 1 | 54.24 | FAIL | Isolated repro on clean review worktree (no test-order dependence): JUnit tests=5 failures=1 errors=0 skipped=0; FAIL tests/unit/test_factory_context_integration.py::FactoryContextIntegrationTests::test_real_current_repo_binding_and_build_context_record_every_surface at line 383 assertTrue(verified['ok'], verified['issues']) -> ['test: support pyproject.toml: CHANGED (expected 93b1d06c18633021080ca2bdf55b279ddf4968bb3169047268b5d7b909b695ef, actual 189e2ee39ac4b21df71d3e9c303b740e5da3fffafb0e74000bfb733e2746f523)'] |
| `py312-catalog-monkeypatch-repro` | 1 | 1.009 | FAIL | {"python_version": "3.12.13 (factory/.venv interpreter)", "rc": 1, "internalerror": true, "key_traceback_lines": ["INTERNALERROR>     self.stat(follow_symlinks=follow_symlinks)", "INTERNALERROR> TypeError: test_catalog_self_check_errors_and_scan_edges.<locals>.<lambda>() got an unexpected keyword argument 'follow_symlinks'", "File \"/Users/yuragus/.local/share/uv/python/cpython-3.12.13-macos-aarch64-none/lib/python3.12/pathlib.py\", line 914, in is_symlink", "File \"/Users/yuragus/.local/share/uv/python/cpython-3.12.13-macos-aarch64-none/lib/python3.12/pathlib.py\", line 847, in lstat", "re... |
| `import-review-timebomb-repro` | 1 | 4.452 | FAIL | Isolated ImportReviewTests at real clock 2026-12-31T12:11Z (after permanent 24h expiry of hardcoded OBSERVED=2026-12-30T12:00:00Z): terminal summary '1 failed, 6 passed, 19 deselected, 17 subtests passed in 4.45s' (7 test methods selected by -k, 6 passed + 1 failed; JUnit tests=24 includes 17 subtests as testcases, failures=1, errors=0, skipped=0, session time=4.452s); failing test: test_happy_path_writes_exact_two_verified_receipts_and_passes_ci_governance -> AssertionError review-report-freshness stale '2026-12-30T12:00:00Z' |
| `coverage-receipt-and-code-identity-audit` | 0 | 0.166 | PASS | receipt PASS/VERIFIED at d0e4818 (line 93.32, branch 87.16, changed 94.22, excl 0); tools/scripts tree SHAs identical to HEAD; local fast-mr PASS (7/7), full-qa 7/9 PASS + 2 NOT_RUN |
| `artifact-smoke-clean-wheel-sdist-venv` | 0 | 13.137 | PASS | status=PASS plugin=0.9.0 factory=0.2.0 dirty=False checks 17/17 PASS harness_extra=True reviewer_rehash_all_4_match=True |
| `lifecycle-smoke-strict-clean-source` | 0 | 1.642 | PASS | version=0.9.0 status=PASS source_sha=1b00dcd09a507060e85b76c981d2ad42205dad69 worktree_dirty=False checks=4 |
| `worktree-clean-at-end` | 0 | 0.143 | PASS | {"head": "1b00dcd09a507060e85b76c981d2ad42205dad69", "porcelain_empty": true, "ignored_entries": []} |

### Exact Full Root Pytest Result (`1b00dcd`, Python 3.14.4)

- Terminal summary: `5 failed, 1580 passed, 2 skipped, 1 warning, 114 subtests passed in 1108.53s (0:18:28)`
- JUnit XML `<testsuite>` attributes: `tests=1701`, `failures=5`, `errors=0`, `skipped=2`, `time=1108.423` (includes 114 subtests as testcases; top-level = 1580 passed + 2 skipped + 5 failed = 1587 items). Exit code `1`.
- Duration note: JUnit session time `1108.423s` (terminal `1108.53s` = `0:18:28`) is recorded as `duration_seconds`; wrapper epoch wall delta `47198.861s` included a ~12.8h host sleep/clock jump and is not used as test duration.
- Failed tests (5):
  - `tests.unit.test_factory_context_integration.FactoryContextIntegrationTests::test_real_current_repo_binding_and_build_context_record_every_surface` — failure: AssertionError: False is not true : ['test: support pyproject.toml: CHANGED (expected 93b1d06c18633021080ca2bdf55b279ddf4968bb3169047268b5d7b909b695ef, actual 189e2ee39ac4b21df71d3e9c303b740e5da3fffafb0e74000bfb733e2746f523)']
  - `tests.unit.test_prompt_library::test_all_registry_sources_verify_and_hashes_match` — failure: assert (False is True)
  - `tests.unit.test_prompt_library::test_no_secrets_or_absolute_paths_in_metadata_and_output` — failure: assert False is True
  - `tests.unit.test_prompt_library::test_stale_source_detection_and_resolve_rejection` — failure: assert False is True
  - `tests.unit.test_release_evidence.ImportReviewTests::test_happy_path_writes_exact_two_verified_receipts_and_passes_ci_governance` — failure: AssertionError: Tuples differ: (1, ["review-report-freshness: review repo[55 chars]Z'"]) != (0, [])

First differing element 0:
1
0

+ (0, [])
- (1,
-  ['review-report-freshness: review report timestamp missing/stale/future: '
-   "'2026-12-30T12:00:00Z'"])

## Coverage Evidence Audit, Artifact Smoke and SoD (What Passed vs Why Verdict Still Fails)

- **Committed coverage receipt** `docs/operations/evidence/factory-v1-completion-20261230/exact-sha-d0e48188422a/coverage-receipt.json` (sha256 `0ae7cc16ad01a08ee624b9e639ed7a6750a1a4c97b1a857f62b0e9a2b00c438e`): `status=PASS`, `gate_status=PASS`, `verification=VERIFIED`, line `93.32%`, branch `87.16%`, changed `94.22%`, exclusions `0`. Measured at `d0e4818`; `tools` and `scripts` git tree SHAs are identical to `HEAD` (`9c53954ace21a9f573f63da0c95f59c4e9dffed3`, `25569fce12835452a855a259d5d981f031de012d`), and coverage policy is unchanged. Local (non-hosted) ledgers at `d0e4818`: `fast-mr` 7/7 PASS; `full-qa` **7/9 PASS + 2 `NOT_RUN`** (`independent-evidence`, `release-bom`). Hosted Actions coverage was not part of that local run.
- **Prior coverage does not prove `1b00dcd` passes tests:** `d0e4818` predates version-bump commit `db608bc` (which broke the `pyproject.toml` prompt pin) and all of the committed tests currently fail as measured above at `1b00dcd`.
- **Independent clean package smoke (`tools.release_smoke artifacts`):** fresh wheel+sdist build for plugin `0.9.0` and factory `0.2.0`, 3 isolated clean venvs (plugin wheel, factory base, factory `[harness]` extra with `temporal-agent-kit[ui]==0.17.0`) — **17/17 checks PASS**, exit `0`, `worktree_dirty=False`, `source_sha=1b00dcd...`, `offline_fallback_used=False`. Reviewer independently re-hashed all 4 built artifacts and confirmed exact SHA-256 match with receipt. Receipt `not_run` entries (Railway deploy smoke, live Temporal Cloud workflow, paid model calls) are informational and outside R1 package scope.
- **Lifecycle smoke `--strict-clean-source`:** exit `0`, `version=0.9.0`, `status=PASS`, `source_sha=1b00dcd...`, `worktree_dirty=False`.
- **Other passing gates:** `release_audit` `READY` (8 PASS / 0 WARN / 0 FAIL), `claude plugin validate .` exit `0` (note: non-blocking icon info only), `uv lock --check` exit `0` in root and `factory/`, `document_worker check` and `--base HEAD~3` exit `0`, `module_architecture check` (0 violations), `architecture_governance validate` PASS, `solid_governance check` PASS, `project_standard validate` PASS/manifest MATCH.
- **No threshold/test weakening:** 71 frozen tests from `dbbcb71` byte-identical (`missing=[]`, `changed=[]`); `tools/ci_governance.py` and `agent_factory/acceptance.py` byte-identical to `2d94ce0` (`FAST_MR_GATES=7`, `FULL_QA_REQUIRED=9`, `RELEASE_REQUIRED=12`); `quality/coverage-policy.json` never modified since introduction in `97b37ad` (thresholds 80/75/90, critical 90/85/95, 0 approved exclusions — note `98154928` predates creation of this file so literal diff vs `98154928` is file addition only); `governance.yml` `push.tags == ['alphadev-release-*']` and `governance-release` `if` uses `refs/tags/alphadev-release-` without `refs/tags/v`.
- **Provenance & remotes:** HEAD and remote branch `codex/factory-v1-wave-a-integration-20261230` both `1b00dcd...`; PR #10 branch `codex/v8-operational-recovery-20261228` untouched at `2d94ce0...`; `refs/tags/v0.9.0` does not exist; ancestors `efa2b3f...` and `2d94ce0...` confirmed; integration commits present via cherry-picks (`git log` verified).
- **SoD / cancellation / Factory offline suites:** targeted 7 files `73 passed, 1 skipped` exit `0`; full Factory offline `264 passed, 16 skipped` exit `0` (0 failed). Source spot-check verified `_author_identities` (`agent_id`/`session_id`/`run_id`, never `role_id`), role policy loaded via `load_role_policy_activity` activity (`workflows.py:423`), V8 role mode reviewer session/non-adapter actor + role validation (`140-210`), exact `candidate_sha` and independent approver checks (`212-251`), single-use decision (`364-365`, `377-378`), post-approval invalidation (`558-566`), `workflow.patched('ad04b-sod-enforcement-v1')` replay protection (`416`), `review_audit`/`approval_audit` receipts, and zero direct file-IO calls in workflow AST.

## Verified Minimal Remediation (Scratch Copy Only — NOT Applied to Candidate)

- Status: `VERIFIED_ON_SCRATCH_COPY_ONLY`; applies to candidate `1b00dcd`: **false**. Tested only on a throwaway clone at exact `1b00dcd` outside review worktree.
- Files changed: `references/prompts/registry.json, tests/unit/test_ad03c_wave2_service_topology.py, tests/unit/test_release_evidence.py`; **frozen 71 test files modified: 0**; canonical docs modified: 0 (`document_worker check` PASS, exit `0`).
- After patch: `prompt_library verify` exit `0` PASS; `project_standard validate` `PASS (exit 0, manifest MATCH, 0 findings)`; 4 affected test files (`test_prompt_library.py`, `test_release_evidence.py`, `test_factory_context_integration.py`, `test_ad03c_wave2_service_topology.py`) passed on **Python 3.14.4** (`65 passed, 1 warning, 19 subtests passed in 50.01s`, exit `0`) **and** on **Python 3.12.13** (`65 passed, 1 warning, 19 subtests passed in 51.10s`, exit `0`).
- Patch sha256: `54a57bf317683c0b495dc433a61cd93dbd8fca075a6c9451fa802f615665b654`. Full patch text is embedded in `independent-review.json` at `remediation_simulation.patch_text`.

```diff
diff --git a/references/prompts/registry.json b/references/prompts/registry.json
index 95b5dfb..bd294c4 100644
--- a/references/prompts/registry.json
+++ b/references/prompts/registry.json
@@ -357,7 +357,7 @@
         },
         {
           "path": "pyproject.toml",
-          "sha256": "93b1d06c18633021080ca2bdf55b279ddf4968bb3169047268b5d7b909b695ef",
+          "sha256": "189e2ee39ac4b21df71d3e9c303b740e5da3fffafb0e74000bfb733e2746f523",
           "source_type": "config",
           "description": "Package test configuration and repository test entrypoint"
         },
diff --git a/tests/unit/test_ad03c_wave2_service_topology.py b/tests/unit/test_ad03c_wave2_service_topology.py
index 52f1408..1dfc178 100644
--- a/tests/unit/test_ad03c_wave2_service_topology.py
+++ b/tests/unit/test_ad03c_wave2_service_topology.py
@@ -1343,7 +1343,13 @@ def test_catalog_self_check_errors_and_scan_edges(monkeypatch, tmp_path) -> None
     (factory / "bad.toml").write_text("agent-factory.bad/toml", encoding="utf-8")
     (factory / "good.md").write_text("agent-factory.good/doc", encoding="utf-8")
     original_stat = Path.stat
-    monkeypatch.setattr(st.Path, "stat", lambda self: SimpleNamespace(st_size=2 * 1024 * 1024) if self.name == "big.py" else original_stat(self))
+    def fake_stat(self, *args, **kwargs):
+        real = original_stat(self, *args, **kwargs)
+        if self.name == "big.py":
+            return SimpleNamespace(st_size=2 * 1024 * 1024, st_mode=real.st_mode)
+        return real
+
+    monkeypatch.setattr(st.Path, "stat", fake_stat)
 
     def flaky_factory_read(self, *args, **kwargs):
         if self.name == "bad.toml":
diff --git a/tests/unit/test_release_evidence.py b/tests/unit/test_release_evidence.py
index aebeae4..7693af7 100644
--- a/tests/unit/test_release_evidence.py
+++ b/tests/unit/test_release_evidence.py
@@ -588,6 +588,7 @@ class ImportReviewTests(unittest.TestCase):
             candidate_sha=cand,
             repo_root=self.repo,
             observed_at=OBSERVED,
+            now=OBSERVED,
             artifact_root=ARTIFACTS_DIR,
             implementer_ids=["implementer-sess-01"],
             rejection_report=self.rejection,
@@ -664,6 +665,8 @@ class ImportReviewTests(unittest.TestCase):
                 self.candidate,
                 "--observed-at",
                 OBSERVED,
+                "--now",
+                OBSERVED,
                 "--artifact-root",
                 str(ARTIFACTS_DIR),
                 "--implementer-id",
```

## Hosted CI Snapshot (Informational — Outside `checks`)

- Run [`52856363517`](https://github.com/yura4gus/alpha-wiki-creator/actions/runs/52856363517): `status=completed`, `conclusion=failure`, `headSha=1b00dcd09a507060e85b76c981d2ad42205dad69`.
  - Job `openflowkit`: `status=completed`, `conclusion=success`
  - Job `test`: `status=completed`, `conclusion=failure`
  - Job `factory`: `status=completed`, `conclusion=success`
- Hosted CI result claimed: **`false`** (`hosted_ci_result_claimed=false`). Hosted CI run 52856363517 completed with status=completed conclusion=failure at headSha=1b00dcd09a507060e85b76c981d2ad42205dad69. Its result is NOT claimed as PASS (conclusion != 'success'); hosted 'test' job failed on Python 3.12 with the test_catalog_self_check_errors_and_scan_edges Path.stat monkeypatch TypeError, independently reproduced locally on Python 3.12.13.

## Remaining Gates to Actual Release / Tag / Publish

1. **Do NOT import this REJECTED review and do NOT tag `v0.9.0` at `1b00dcd`.** `import-review` will (correctly) refuse this bundle, and controller must not edit `verdict`/`status` or falsify `checks`.
2. Land fixes for **all three** root causes (F-AD08A-001, F-AD08A-002, F-AD08A-003 — verified minimal patch recipe above or equivalent) on a **new commit SHA** on `codex/factory-v1-wave-a-integration-20261230`. Keep 71 frozen tests byte-identical, keep coverage policy unchanged, preserve `pyproject.toml` 0.9.0 / factory 0.2.0 versions and lockfiles (`uv lock --check`); run `document_worker check` (and update `wiki/log.md` only if a canonical document is touched).
3. On the **new candidate SHA** (clean worktree, `FACTORY_LIVE_*` unset):
   - Run `python -m tools.prompt_library verify` (exit 0).
   - Run full root pytest on **both Python 3.12 (CI interpreter) and Python 3.14** (or CI-equivalent 3.12 run plus green hosted `plugin-ci`) requiring `exit_code == 0`, `failures == 0`, `errors == 0` — ensure run finishes without host sleep interruption and record JUnit XML.
   - Re-run Factory offline suite and SoD targeted suites (expect 264/16 and 73/1 green) and clean artifact smoke for new SHA (`source_sha` must equal new SHA; note committed artifact-smoke evidence at `docs/...` referencing `1b00dcd` would become stale for `source_sha` binding in `release_audit` / smoke gates — re-generate provenance-bound smoke docs via proper document/canon workflow if those checks require source_sha match!).
   - Verify fresh coverage/full-qa receipts bound to the new SHA as required by release policy (prior `d0e4818` coverage applies to identical `tools`/`scripts` trees but full-qa ledger still needs real external review + BOM receipts at new SHA).
4. Verify hosted `plugin-ci` completes `conclusion == success` at the **exact new commit SHA** (job `test` on Python 3.12, `factory`, `openflowkit` all green).
5. Spawn a **new independent AD-08A QA review session** pinned to the **new SHA**; only a genuine PASS at exact SHA can be imported via `tools.release_evidence import-review` together with controller-built release-candidate BOM (`release-bom` gate).
6. Owner release authorization (`OD-*`), plugin tag lane check (plugin `v0.9.0` tag stays on plugin release lane while platform `governance:release` stays on `alphadev-release-*` per OD-1 — verify `plugin-ci`/release workflow tag trigger publishes GitHub release as intended before pushing `v0.9.0` tag), fresh release notes and `SHA256SUMS` from verified artifacts. R2 Railway rollout (image `4a7d018` unchanged) and R3 `CONTROLLED_OPERATIONAL_READY` remain separate, unachieved gates (`CONTROLLED_OPERATIONAL_READY = false`).
